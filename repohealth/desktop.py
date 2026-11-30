"""Single-page desktop interface for RepoHealth."""

import ctypes
import queue
import re
import sys
import threading
import tkinter as tk
import webbrowser
from ctypes import wintypes
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .github import GitHubError
from .hardware import UNKNOWN, detect_hardware
from .installer import SourceBuildRequired, install_dependencies
from .next_steps import github_evidence_url, next_steps, option_name, preferred_option
from .recheck import compare_reports, option_key
from .run_plan import tools_for_option
from .session import available_pythons, inspect_python, inspect_target, local_python, managed_pythons, recheck_ffmpeg

BG = "#F2F5F2"
PAPER = "#FFFFFF"
INK = "#152820"
MUTED = "#4B6459"
ACCENT = "#17634E"
EDGE = "#D7E1DA"
MAC = sys.platform == "darwin"
FONT = "Helvetica Neue" if MAC else "Segoe UI"
SHELL = "终端" if MAC else "PowerShell"
STATES = {
    "checks_passed": ("检查通过", "#E6F3EA", "#24613D"),
    "blocked": ("有阻碍", "#FCEDE7", "#8B3926"),
    "needs_verification": ("待核对", "#FFF4DC", "#76541B"),
}
PORTABLE_STATES = {
    "vendor_match": ("显卡匹配", "#E6F3EA", "#24613D"),
    "platform_match": ("系统匹配", "#E6F3EA", "#24613D"),
    "cpu_documented": ("备选", "#E8EFEA", "#4B6459"),
    "not_detected": ("未匹配显卡", "#ECEFEC", "#4B6459"),
}
CONFIRMED_PORTABLE = {"vendor_match", "cpu_documented", "platform_match"}


def enable_windows_dpi():
    if sys.platform != "win32":
        return 96
    user32 = ctypes.windll.user32
    try:
        set_awareness = user32.SetProcessDpiAwarenessContext
        set_awareness.argtypes = [ctypes.c_void_p]
        set_awareness.restype = wintypes.BOOL
        # The packaged app already declares this in its manifest.
        set_awareness(ctypes.c_void_p(-2))
        return user32.GetDpiForSystem() or 96
    except AttributeError:
        user32.SetProcessDPIAware()
        return 96


def size_window(window, scale, preferred, minimum):
    left, top = 0, 0
    right, bottom = window.winfo_screenwidth(), window.winfo_screenheight()
    if sys.platform == "win32":
        available = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(available), 0):
            left, top, right, bottom = available.left, available.top, available.right, available.bottom
    area_width = right - left
    area_height = bottom - top
    width = min(round(preferred[0] * scale), round(area_width * 0.93))
    height = min(round(preferred[1] * scale), round(area_height * 0.88))
    x = left + (area_width - width) // 2
    y = top + (area_height - height) // 2
    window.geometry(f"{width}x{height}+{x}+{y}")
    window.minsize(min(width, round(minimum[0] * scale)), min(height, round(minimum[1] * scale)))


def project_summary(option):
    if option is None:
        return "运行条件还需确认", "项目文档中没有可显示的运行方案。"
    if option.get("kind") == "python_script":
        if option["script_entry"]:
            return "已识别 Python 脚本入口", f"启动脚本为 {option['name']}。"
        return "已识别 Python 脚本", "检查范围为仓库根目录和安装说明中列出的脚本。"
    if option["kind"] in {"unidentified", "unsupported"}:
        return ("没有识别到运行入口" if option["kind"] == "unidentified" else f"已识别 {option['name']} 项目",
                option["pending"][0]["reason"])
    if option["kind"] in {"docker", "node"}:
        name = option["name"]
        if option["blockers"]:
            return f"{name} 环境有阻碍", option["blockers"][0]["reason"]
        if option["pending"]:
            return f"{name} 部分条件未能判断", option["pending"][0]["reason"]
        return f"{name} 本机工具检查通过", "下方显示已验证的工具和检测范围。"
    if option["status"] == "blocked":
        return "当前方案有运行阻碍", "先看检查结果，再按解决方法处理。"
    if option["status"] == "checks_passed":
        if (option.get("dependency_source") or {}).get("verified"):
            return "当前环境已通过依赖检查", "项目实际启动尚未验证。"
        return "当前方案通过检查", "已纳入的检查通过，可以按项目说明验证启动。"
    return "当前方案还需核对", "展开当前方案可查看待核对事项和原始说明。"


def option_order(option):
    if option.get("portable", {}).get("adapter_match") in CONFIRMED_PORTABLE:
        return 0
    if option["status"] == "checks_passed":
        return 1
    return 2


def option_status(option):
    if option.get("kind") == "python_script":
        return ("入口已识别" if option["script_entry"] else "入口未确认", *STATES["needs_verification"][1:])
    if option.get("kind") in {"unidentified", "unsupported"}:
        return ("缺少运行入口" if option["kind"] == "unidentified" else "暂不支持", *STATES["needs_verification"][1:])
    match = option.get("portable", {}).get("adapter_match")
    return PORTABLE_STATES.get(match, STATES[option["status"]])


def split_options(options):
    relevant, unmatched = [], []
    for option in options:
        group = unmatched if option.get("portable", {}).get("adapter_match") == "not_detected" else relevant
        group.append(option)
    return relevant, unmatched


def readable_gib(value):
    return "未确认" if value == UNKNOWN else f"{value / 2**30:.1f} GiB"


def finding_text(finding, report, *, blocked=False):
    kind, reason = finding["kind"], finding["reason"]
    if kind == "python" and blocked:
        python = report["python"]
        return f"当前 Python 是 {python['current_version']}，项目要求 {python['requires_python']}。"
    if kind == "python":
        if report["python"]["current_version"] == UNKNOWN:
            return "未找到可检查的本机 Python。"
        if report["python"].get("declaration_status") == "conflicting":
            return reason
        if report["python"].get("manifest_status") in {"missing", "not_declared", "read"}:
            return "已识别 Python 项目，但没有读到可用于比较的版本要求。"
    missing_package = re.fullmatch(r"(.+) is missing from the current Python environment\.", reason)
    if kind == "dependency" and missing_package:
        return f"当前 Python 环境缺少 {missing_package[1]}。"
    phrases = {
        "Windows reported a graphics adapter from the listed vendor.": "本机检测到了对应厂商的显卡。",
        "The project lists a standalone macOS executable for this system architecture.": "项目提供适合本机架构的 Mac 独立版。",
        "The documentation describes CPU-only execution.": "官方说明提供了只用 CPU 的方式。",
        "Windows did not report a matching graphics adapter.": "本机没有检测到对应厂商的显卡。",
        "Windows graphics adapters could not be confirmed.": "暂时无法确认本机显卡。",
        "Verify the build, driver requirements, and launch on this computer.": "需要确认这台电脑的驱动是否适用，以及程序能否实际启动。",
        "Verify that CPU execution launches on this computer.": "需要验证 CPU 方案能否在这台电脑上启动。",
        "Verify that this release launches on your computer.": "需要验证这个版本能否在本机启动。",
        "Required command ffmpeg was not found on the current PATH.": "项目需要 FFmpeg，目前找不到可用的 ffmpeg 命令。",
        "Found ffmpeg, but the version command did not complete successfully.": "找到了 FFmpeg，但版本检查未通过。",
        "FFmpeg was found, but its version could not be verified.": "找到了 FFmpeg，暂时无法确认版本。",
        "Dedicated VRAM on non-NVIDIA adapters could not be verified.": "暂时无法核对其他显卡的独立显存。",
        "NVIDIA GPU data could not be verified.": "暂时无法确认 NVIDIA 显卡信息。",
        "CUDA Toolkit version could not be verified.": "暂时无法确认本机 CUDA Toolkit 版本。",
        "Confirm which README hardware statements apply to this option.": "安装说明中的部分硬件要求还需要人工核对。",
    }
    return phrases.get(reason, reason)


def finding_groups(findings, report, *, blocked=False):
    grouped = {}
    for finding in findings:
        kind = finding["kind"]
        if finding.get("missing_package"):
            key = ("missing_packages", "")
        elif kind == "dependency_source":
            key = ("installation", "")
        else:
            key = (kind, finding_text(finding, report, blocked=blocked))
        grouped.setdefault(key, []).append(finding)
    result = []
    for (category, text), items in grouped.items():
        if category == "missing_packages":
            packages = list(dict.fromkeys(item["missing_package"] for item in items))
            examples = "、".join(packages[:4])
            suffix = "等" if len(packages) > 4 else ""
            text = f"当前 Python 环境缺少 {len(packages)} 项依赖（{examples}{suffix}）。"
        elif category == "installation":
            text = "安装方式需要确认。"
        result.append({"text": text, "findings": items})
    return result


def relevant_pending(option):
    confirmed_match = option.get("portable", {}).get("adapter_match") in CONFIRMED_PORTABLE
    return [
        finding for finding in option["pending"]
        if not (confirmed_match and finding["kind"] == "portable")
    ]


def short_blocker_name(item):
    return item.get("package") or item.get("missing_package") or {
        "python": "Python 版本", "system_tool": "FFmpeg",
        "node": "Node.js", "docker": "Docker", "docker_compose": "Docker Compose", "docker_engine": "Docker 引擎",
        "nvidia_vram": "独立显存", "driver_cuda": "驱动 CUDA", "cuda_toolkit": "CUDA Toolkit",
    }.get(item["kind"], "项目要求")


def github_diagnostic_text(diagnostic):
    stage = {"repository discovery": "读取仓库版本", "file retrieval": "下载项目说明或依赖清单"}
    guidance = {
        "dns_error": "无法解析域名。请确认当前网络能打开该域名。",
        "timeout": "连接超时。可换一个网络，或检查代理后重试。",
        "proxy_error": "HTTPS 代理连接或认证失败。请检查系统的代理设置。",
        "tls_certificate": "TLS 证书验证失败。请检查系统时间和网络所用的受信任证书。",
        "tls_error": "TLS 连接未能建立。请检查网络或代理后重试。",
        "tls_configuration": "应用无法初始化证书验证。可以改用本地文件夹。",
        "rate_limited": "GitHub 暂时限制了请求。稍后再试。",
        "access_denied": "GitHub 拒绝访问。请确认仓库和文件可公开访问。",
        "repository_unavailable": "GitHub 无法读取这个仓库。请确认链接和公开状态。",
        "invalid_response": "GitHub 的响应无法识别。可在浏览器打开仓库确认链接。",
    }
    location = f"{diagnostic['host']} · {stage[diagnostic['stage']]} · {diagnostic['error_type']}"
    return location, guidance.get(diagnostic["category"], "GitHub 连接未完成。请检查网络后重试。")


class Desktop:
    def __init__(self, root, dpi=96):
        self.root = root
        self.scale = dpi / 96
        self.root.title("RepoHealth · 项目运行检查")
        size_window(root, self.scale, (1120, 820), (680, 500))
        self.root.configure(bg=BG)
        self.events = queue.Queue()
        self.wrap_labels = []
        self.buttons = []
        self.hardware_frame = None
        self.python_executable = None
        self.last_report = None
        self.last_comparison = None
        self.last_target = ""
        self.selected_option = None
        self.checking_project = False
        self.install_progress = None
        self.install_rechecking = False
        self.install_context = None
        self.target = tk.StringVar()
        self.status = tk.StringVar(value="")
        self.python_selection = tk.StringVar(value="Python 环境  自动识别")

        header = tk.Frame(root, bg=PAPER, padx=self.px(24), pady=self.px(16))
        header.pack(fill="x")
        self.label(header, "RepoHealth", size=24, bold=True, bg=PAPER).pack(anchor="w")
        self.label(header, "看看这个项目能不能在这台电脑上跑", size=12, bg=PAPER, color=MUTED).pack(anchor="w")
        controls = tk.Frame(header, bg=PAPER)
        controls.pack(fill="x", pady=(self.px(14), 0))
        self.entry = tk.Entry(
            controls, textvariable=self.target, font=(FONT, 11), bg=PAPER, fg=INK,
            relief="flat", highlightthickness=1, highlightbackground=EDGE, highlightcolor=ACCENT,
            insertbackground=ACCENT,
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=self.px(6))
        self.entry.bind("<Return>", self.check_on_return)
        self.button(controls, "选文件夹", self.browse).pack(side="left", padx=(8, 0))
        if MAC:
            self.check_button = ttk.Button(controls, text="检查", default="active", width=10, command=self.start_inspection)
            self.target.trace_add("write", self.refresh_check_button)
            self.refresh_check_button()
        else:
            self.check_button = self.button(controls, "检查", self.start_inspection, primary=True)
        self.check_button.pack(side="left", padx=(8, 0))
        tips = tk.Frame(header, bg=PAPER)
        tips.pack(fill="x", pady=(8, 0))
        self.button(tips, "查看本机配置", self.show_computer).pack(side="right")
        self.button(tips, "选择 Python", self.choose_python).pack(side="right", padx=(0, 8))
        tk.Label(
            tips, textvariable=self.python_selection, bg=PAPER, fg=MUTED, anchor="w", font=(FONT, 10),
        ).pack(side="left", anchor="w")
        tk.Label(
            root, textvariable=self.status, font=(FONT, 10), foreground=MUTED,
            background=BG, anchor="w", padx=self.px(24), pady=self.px(5),
        ).pack(fill="x")

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, bg=BG, highlightthickness=0)
        scrollbar = tk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.content = tk.Frame(self.canvas, bg=BG, padx=self.px(24), pady=self.px(4))
        self.canvas_item = self.canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.canvas.bind("<Configure>", self.resize)
        self.content.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.root.bind_all("<MouseWheel>", self.scroll)
        self.empty()
        self.entry.focus_set()
        self.root.after(70, self.poll)

    def px(self, value):
        return round(value * self.scale)

    def label(self, parent, text, *, bg, color=INK, size=12, bold=False, wrap=False):
        widget = tk.Label(
            parent, text=text, font=(FONT, size, "bold" if bold else "normal"),
            bg=bg, fg=color, anchor="w", justify="left",
        )
        if wrap:
            widget.configure(wraplength=max(self.px(240), self.canvas.winfo_width() - self.px(115)))
            self.wrap_labels.append(widget)
        return widget

    def button(self, parent, text, command, primary=False, track=True):
        widget = tk.Button(
            parent, text=text, command=command, bg=ACCENT if primary else PAPER,
            fg=PAPER if primary else ACCENT, activebackground="#DDECE5",
            activeforeground=INK, disabledforeground="#7B8C83", padx=self.px(10), pady=self.px(5),
            font=(FONT, 10, "bold"), relief="flat", cursor="hand2",
            highlightthickness=1, highlightbackground=EDGE,
        )
        if track:
            self.buttons.append(widget)
        return widget

    def resize(self, event):
        self.canvas.itemconfigure(self.canvas_item, width=event.width)
        for label in self.wrap_labels:
            label.configure(wraplength=max(self.px(240), event.width - self.px(115)))

    def scroll(self, event):
        self.canvas.yview_scroll(-int(event.delta if MAC else event.delta / 120), "units")

    def clear(self):
        for widget in self.content.winfo_children():
            widget.destroy()
        self.wrap_labels.clear()
        self.hardware_frame = None
        self.canvas.yview_moveto(0)

    def card(self, tint=PAPER):
        frame = tk.Frame(
            self.content, bg=tint, padx=self.px(16), pady=self.px(11),
            highlightthickness=1, highlightbackground=EDGE,
        )
        frame.pack(fill="x", pady=(0, self.px(8)))
        return frame

    def empty(self):
        card = self.card()
        self.label(card, "从一个项目开始", bg=PAPER, bold=True, size=16).pack(anchor="w")
        self.label(
            card, "例如 https://github.com/Comfy-Org/ComfyUI", bg=PAPER, color=MUTED, wrap=True
        ).pack(anchor="w", pady=(6, 0))
        self.label(
            card, "检查只读取说明和依赖，不安装项目。电脑配置留在本机。", bg=PAPER, color=MUTED, wrap=True
        ).pack(anchor="w", pady=(5, 0))

    def browse(self, *, check=False):
        if str(self.entry.cget("state")) == "disabled":
            return
        directory = filedialog.askdirectory(parent=self.root, title="选择项目文件夹")
        if directory:
            self.target.set(directory)
            if check:
                self.start_inspection()

    def choose_python(self):
        if str(self.entry.cget("state")) == "disabled":
            return
        target = self.target.get().strip().strip('"')
        project = Path(target) if target and "://" not in target else None
        repository = self.last_report["repository"] if self.last_report and target == self.last_target else None

        def choices():
            installed = available_pythons(project)
            managed = managed_pythons(repository, installed)
            paths = {item["path"].casefold() for item in managed}
            return managed + [item for item in installed if item["path"].casefold() not in paths]

        self.work("正在查找已安装的 Python…", "environments", choices)

    def show_environment_options(self, choices):
        dialog = tk.Toplevel(self.root)
        dialog.title("选择要检查的 Python")
        dialog.configure(bg=PAPER, padx=self.px(16), pady=self.px(14))
        size_window(dialog, self.scale, (760, 340), (510, 265))
        dialog.transient(self.root)
        self.label(dialog, "选择要用来运行项目的 Python", size=14, bold=True, bg=PAPER).pack(anchor="w")
        self.label(
            dialog, "可以选已安装的版本，也可以浏览到项目环境里的 " + ("bin/python3。" if MAC else "python.exe。"),
            bg=PAPER, color=MUTED,
        ).pack(anchor="w", pady=(4, 9))
        box = tk.Frame(dialog, bg=PAPER)
        box.pack(fill="both", expand=True)
        entries = tk.Listbox(
            box, font=(FONT, 10), bg=PAPER, fg=INK,
            selectbackground=ACCENT, activestyle="none", exportselection=False,
        )
        vertical = tk.Scrollbar(box, command=entries.yview)
        horizontal = tk.Scrollbar(box, command=entries.xview, orient="horizontal")
        vertical.pack(side="right", fill="y")
        horizontal.pack(side="bottom", fill="x")
        entries.pack(fill="both", expand=True)
        entries.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        entries.insert("end", "自动识别")
        index = 0
        for number, item in enumerate(choices, 1):
            entries.insert("end", f"{item['label']}  ·  {item['path']}")
            if self.python_executable and item["path"].casefold() == str(self.python_executable).casefold():
                index = number
        entries.selection_set(index)
        entries.see(index)

        def selected():
            if not entries.curselection():
                return
            item = entries.curselection()[0]
            value = choices[item - 1] if item else None
            self.set_python(value)
            dialog.destroy()

        def browse():
            path = filedialog.askopenfilename(
                parent=dialog, title="选择你自己的 Python 解释器",
                filetypes=[("Python 可执行文件", "*" if MAC else "python*.exe")],
            )
            if path:
                self.set_python({"path": path, "label": "手动选择"})
                dialog.destroy()

        footer = tk.Frame(dialog, bg=PAPER)
        footer.pack(fill="x", pady=(8, 0))
        self.button(footer, "浏览 Python" if MAC else "浏览 python.exe", browse, track=False).pack(side="left")
        self.button(footer, "使用选中的环境", selected, primary=True, track=False).pack(side="right")
        entries.bind("<Double-Button-1>", lambda _: selected())
        entries.bind("<Return>", lambda _: selected())
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()
        entries.focus_set()

    def set_python(self, option):
        self.python_executable = Path(option["path"]) if option else None
        environment = option["label"] if option else "自动识别"
        self.python_selection.set(f"Python 环境  {environment}")
        self.status.set("已选择环境。点击「检查」或「重新检查」应用。")

    def start_inspection(self, *, recheck=False, python_override=None):
        if str(self.entry.cget("state")) == "disabled":
            return
        target = self.last_target if recheck else self.target.get().strip().strip('"')
        if not target:
            self.status.set("先输入 GitHub 链接，或选择一个项目文件夹。")
            self.entry.focus_set()
            return
        if recheck:
            self.target.set(target)
        remote = bool("://" in target or re.fullmatch(r"[\w.-]+/[\w.-]+(?:\.git)?", target))
        python = python_override or self.python_executable
        self.work(
            "正在重新检查…" if recheck else "正在检查项目…", "report",
            lambda: (target, inspect_target(target, remote=remote, python_executable=python)),
        )

    def check_on_return(self, _event):
        self.start_inspection()
        return "break"

    def refresh_check_button(self, *_):
        if MAC:
            ready = bool(self.target.get().strip().strip('"'))
            enabled = ready and str(self.entry.cget("state")) != "disabled"
            self.check_button.configure(
                text="检查中…" if self.checking_project else "检查",
                state="normal" if enabled else "disabled",
                default="active" if enabled else "normal",
            )

    def verify_ffmpeg(self):
        if self.last_report and str(self.entry.cget("state")) != "disabled":
            report = self.last_report
            self.work("正在验证 FFmpeg…", "ffmpeg", lambda: recheck_ffmpeg(report))

    def show_computer(self):
        if self.hardware_frame is not None:
            self.root.update_idletasks()
            region = self.canvas.bbox("all")
            if region:
                self.canvas.yview_moveto(self.hardware_frame.winfo_y() / max(1, region[3]))
            return

        def snapshot():
            environment, _, _ = inspect_python(self.python_executable)
            result = detect_hardware(Path.home())
            result["python_version"] = environment["version"]
            return result
        self.work("正在读取本机配置…", "computer", snapshot)

    def work(self, caption, purpose, action):
        self.status.set(caption)
        self.checking_project = purpose == "report"
        self.entry.configure(state="disabled")
        for button in self.buttons:
            button.configure(state="disabled")
        self.refresh_check_button()

        def worker():
            try:
                self.events.put((purpose, action()))
            except GitHubError as error:
                self.events.put(("github_error", error.diagnostic) if error.diagnostic else ("error", str(error)))
            except SourceBuildRequired as error:
                self.events.put(("install_source", error))
            except (ValueError, OSError) as error:
                self.events.put(("install_error" if purpose == "install" else "error", str(error)))
            except Exception:
                if purpose == "install":
                    self.events.put(("install_error", "依赖安装未完成，请重试。"))
                else:
                    self.events.put(("error", "检查没有完成，请重新打开程序后再试。"))

        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            purpose, value = self.events.get_nowait()
        except queue.Empty:
            self.root.after(70, self.poll)
            return
        if purpose == "install_progress":
            self.update_install_progress(*value)
            self.root.after(0, self.poll)
            return
        self.entry.configure(state="normal")
        self.checking_project = False
        for button in self.buttons:
            button.configure(state="normal")
        self.refresh_check_button()
        self.status.set("")
        rechecking_install = self.install_rechecking
        if rechecking_install:
            caption = None if purpose == "report" else "依赖已安装，复查未完成"
            self.finish_install_progress(caption)
        if purpose == "github_error":
            self.status.set("依赖已安装，GitHub 复查未完成。" if rechecking_install else "GitHub 检查未完成。")
            self.clear()
            self.render_github_diagnostics([value], partial=False)
        elif purpose == "error":
            self.status.set(f"{'依赖已安装，复查未完成' if rechecking_install else '检查未完成'} · {value}")
            if self.last_report is None:
                self.clear()
                frame = self.card()
                self.label(frame, "暂时无法完成检查", bg=PAPER, bold=True, size=15).pack(anchor="w")
                self.label(frame, value, bg=PAPER, color=MUTED, wrap=True).pack(anchor="w", pady=(6, 0))
        elif purpose == "install_error":
            self.install_context = None
            self.finish_install_progress("依赖安装未完成")
            self.status.set("依赖安装未完成。")
            messagebox.showerror("依赖安装未完成", value, parent=self.root)
        elif purpose == "install_source":
            plan, area, allowed = self.install_context
            self.finish_install_progress(f"{value.name} 需要源码构建")
            if messagebox.askyesno(
                "从源码安装依赖",
                f"pip 找不到 {value.name} 的适用预编译包。PyPI 有可尝试的源码版本（如 {value.version}）。\n\n"
                f"继续会下载并执行 {value.name} 的构建代码，安装结果保存在项目的虚拟环境。"
                "\n\n允许构建并继续安装吗？",
                parent=self.root, default="no",
            ):
                self.start_dependency_install(plan, area, (*allowed, value.name))
            else:
                self.install_context = None
                self.status.set("已取消本次依赖安装。")
        elif purpose == "install":
            self.install_context = None
            if self.python_executable:
                self.set_python({"path": str(value), "label": "已准备的项目环境"})
            self.install_rechecking = True
            self.update_install_progress("第 4 步 / 共 4 步 · 依赖已安装，正在重新检查", None)
            self.start_inspection(recheck=True, python_override=value)
            self.status.set("依赖已安装，正在重新检查…")
        elif purpose == "report":
            target, report = value
            self.last_comparison = compare_reports(self.last_report, report)
            if target != self.last_target:
                self.selected_option = None
            self.last_target = target
            self.last_report = report
            self.render_report(report)
            if rechecking_install:
                self.status.set("依赖安装完成，复查结果已更新。")
        elif purpose == "ffmpeg":
            self.last_report = value
            self.last_comparison = None
            self.render_report(value)
            self.status.set("FFmpeg 验证完成。")
        elif purpose == "environments":
            self.show_environment_options(value)
        elif purpose == "computer":
            self.clear()
            self.render_hardware(value)
        self.root.after(70, self.poll)

    def render_report(self, report):
        self.clear()
        github = report.get("github")
        plan = report["run_plan"]
        selected = next(
            (option for option in plan["options"] if option_key(option) == self.selected_option), None,
        )
        if selected is None:
            self.selected_option = None
            selected = preferred_option(plan)
        title, detail = project_summary(selected)
        lead = self.card("#E4F0E8")
        self.label(lead, report["repository"], size=10, bg="#E4F0E8", color=ACCENT, wrap=True).pack(anchor="w")
        self.label(lead, title, size=20, bold=True, bg="#E4F0E8", wrap=True).pack(anchor="w", pady=(3, 0))
        self.label(lead, detail, bg="#E4F0E8", color=MUTED, wrap=True).pack(anchor="w", pady=(5, 0))
        if github and github["warnings"]:
            self.label(lead, "部分项目文件未读到，结果可能不完整。", bg="#E4F0E8", color=MUTED).pack(anchor="w")
        environment = report["environment"]
        python = environment["version"]
        version = f"Python {python}" if python != UNKNOWN else "未找到本机 Python"
        uses_python = selected is not None and selected["kind"] in {"default", "cpu", "gpu", "python_script"}
        if uses_python:
            self.label(lead, f"本次检查环境  {version}", bg="#E4F0E8", color=ACCENT, bold=True).pack(anchor="w", pady=(9, 0))
        requirement = report["python"]
        if uses_python and requirement["source"] == "README.md" and requirement["status"] == "satisfied":
            self.label(
                lead, f"当前版本符合 README 的 Python 要求（{requirement['requires_python']}）",
                bg="#E4F0E8", color=MUTED, wrap=True,
            ).pack(anchor="w", pady=(2, 0))
        if uses_python and environment["executable"] != UNKNOWN:
            selection = "手动选择" if environment["selection"] == "selected" else "自动识别"
            source = environment.get("selection_source")
            if source and source != "explicit":
                selection = f"{selection} · {source}"
            self.label(lead, selection, size=10, bg="#E4F0E8", color=MUTED).pack(anchor="w")
            self.label(
                lead, environment["executable"], size=10, bg="#E4F0E8", color=MUTED, wrap=True,
            ).pack(anchor="w")

        if github and github.get("diagnostics"):
            self.render_github_diagnostics(github["diagnostics"], partial=True)

        self.label(self.content, "检查结果", size=14, bold=True, bg=BG).pack(
            anchor="w", pady=(self.px(2), self.px(6)),
        )
        if selected is not None:
            self.render_option(selected, report)
        alternatives = sorted((option for option in plan["options"] if option is not selected), key=option_order)
        if alternatives:
            section = self.card()
            self.expand_section(
                section, f"切换运行方案（另有 {len(alternatives)} 个）",
                lambda parent: self.render_option_choices(parent, alternatives),
            )
        actions = next_steps(report, selected)
        if actions:
            self.render_next_steps(actions)
        if self.last_comparison:
            self.expand_section(
                self.card(), "查看与上次检查的变化",
                lambda parent: self.render_comparison(parent, self.last_comparison),
            )
        self.render_hardware(report["computer"])

    def render_github_diagnostics(self, diagnostics, *, partial):
        frame = self.card()
        title = "GitHub 文件读取不完整" if partial else "GitHub 检查未完成"
        self.label(frame, title, size=14, bold=True, bg=PAPER).pack(anchor="w")
        lines = []
        for diagnostic in diagnostics:
            location, guidance = github_diagnostic_text(diagnostic)
            lines.append(f"{location}\n{guidance}")
            self.label(frame, location, bg=PAPER, wrap=True).pack(anchor="w", pady=(5, 0))
            self.label(frame, guidance, bg=PAPER, color=MUTED, wrap=True).pack(anchor="w")
        controls = tk.Frame(frame, bg=PAPER)
        controls.pack(fill="x", pady=(6, 0))
        self.button(controls, "改用本地文件夹", lambda: self.browse(check=True), track=False).pack(side="left")
        self.button(controls, "复制诊断", lambda: self.copy_diagnostic("\n\n".join(lines)), track=False).pack(side="left")

    def copy_diagnostic(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status.set("已复制联网诊断。")

    def render_next_steps(self, actions):
        frame = self.card()
        title = tk.Frame(frame, bg=PAPER)
        title.pack(fill="x", pady=(0, 3))
        self.label(title, "解决方法", size=14, bold=True, bg=PAPER).pack(side="left")
        self.button(
            title, "重新检查", lambda: self.start_inspection(recheck=True), track=False
        ).pack(side="right")
        for item in actions:
            row = tk.Frame(frame, bg=PAPER)
            row.pack(fill="x", pady=(7, 0))
            self.label(row, item["title"], bold=True, bg=PAPER).pack(side="left", anchor="w")
            plan = item.get("install_plan")
            if plan:
                progress_area = tk.Frame(frame, bg=PAPER)
                self.button(row, "安装依赖", lambda value=plan, area=progress_area: self.confirm_install(value, area),
                            primary=True, track=False).pack(side="right")
            if item["url"]:
                self.button(
                    row, item["label"], lambda url=item["url"]: webbrowser.open(url), track=False
                ).pack(side="right")
            self.label(frame, item["detail"], bg=PAPER, color=MUTED, wrap=True).pack(anchor="w", pady=(2, 0))
            if not item["url"] and item["source"] != "README.md":
                self.label(frame, item["source"], bg=PAPER, color=MUTED, size=9, wrap=True).pack(anchor="w")
            if plan:
                progress_area.pack(fill="x")
            controls = tk.Frame(frame, bg=PAPER)
            controls.pack(fill="x", pady=(3, 0))
            if plan:
                self.expand_section(
                    frame, "查看将安装的依赖",
                    lambda parent, value=plan: self.label(
                        parent, "\n".join(value["packages"]), size=10, bg=PAPER, color=MUTED, wrap=True,
                    ).pack(anchor="w"),
                )
            if item.get("command"):
                self.button(
                    controls, f"复制 {SHELL} 命令",
                    lambda value=item["command"]: self.copy_solution(value), track=False,
                ).pack(side="left")
                self.expand_section(
                    frame, "查看命令",
                    lambda parent, value=item["command"]: self.label(
                        parent, value, size=9, bg=PAPER, color=MUTED, wrap=True
                    ).pack(anchor="w"),
                )
            if item.get("manual_url"):
                self.button(
                    controls, item["manual_label"], lambda url=item["manual_url"]: webbrowser.open(url),
                    track=False,
                ).pack(side="left", padx=(0, 5))
            if item.get("operation") == "select_python":
                self.button(controls, "选择已有 Python", self.choose_python, track=False).pack(side="left")
            if item.get("environment"):
                self.button(
                    controls, "用新环境复查",
                    lambda value=item["environment"]: self.recheck_solution_environment(value), track=False,
                ).pack(side="left", padx=(0, 5))
            if item.get("after"):
                self.label(frame, item["after"], size=10, bg=PAPER, color=MUTED, wrap=True).pack(anchor="w")

    def copy_solution(self, command):
        self.root.clipboard_clear()
        self.root.clipboard_append(command)
        self.status.set(f"命令已复制。打开 {SHELL}，粘贴并执行。")

    def confirm_install(self, plan, progress_area):
        if str(self.entry.cget("state")) == "disabled":
            return
        packages = plan["packages"]
        preview = "\n".join(packages[:8])
        if len(packages) > 8:
            preview += f"\n另有 {len(packages) - 8} 项直接依赖"
        if messagebox.askokcancel(
            "安装 Python 依赖",
            f"{plan['repository']} · Python {plan['version']}\n"
            f"依据 {plan['manifest']}，从 PyPI 下载以下包及所需依赖到项目专用虚拟环境。\n\n{preview}",
            parent=self.root,
        ):
            self.start_dependency_install(plan, progress_area)

    def start_dependency_install(self, plan, progress_area, source_packages=()):
        self.install_context = (plan, progress_area, source_packages)
        for child in progress_area.winfo_children():
            if child in self.wrap_labels:
                self.wrap_labels.remove(child)
            child.destroy()
        label = self.label(progress_area, "", bg=PAPER, color=ACCENT, size=10, wrap=True)
        label.pack(anchor="w", pady=(6, 3))
        bar = ttk.Progressbar(progress_area, orient="horizontal", mode="determinate")
        bar.pack(fill="x")
        self.install_progress = (label, bar)
        self.update_install_progress("第 1 步 / 共 4 步 · 正在创建 Python 虚拟环境", None)

        def progress(caption, percent):
            self.events.put(("install_progress", (caption, percent)))

        self.work("正在安装 Python 依赖…", "install",
                  lambda: install_dependencies(plan, progress, source_packages=source_packages))

    def update_install_progress(self, caption, percent):
        if self.install_progress is None:
            return
        label, bar = self.install_progress
        if percent is None:
            label.configure(text=caption)
            if str(bar.cget("mode")) != "indeterminate":
                bar.configure(mode="indeterminate")
                bar.start(70)
        else:
            label.configure(text=f"{caption}（当前文件 {percent}%）")
            if str(bar.cget("mode")) != "determinate":
                bar.stop()
                bar.configure(mode="determinate")
            bar.configure(value=percent)

    def finish_install_progress(self, caption=None):
        if self.install_progress:
            label, bar = self.install_progress
            bar.stop()
            if caption:
                bar.pack_forget()
                label.configure(text=caption)
        self.install_progress = None
        self.install_rechecking = False

    def recheck_solution_environment(self, executable):
        if str(self.entry.cget("state")) == "disabled":
            return
        path = local_python(executable)
        if not path:
            self.status.set(f"还没找到新环境。先在 {SHELL} 执行安装命令，再点这里。")
            return
        if sys.platform == "win32":
            self.set_python(None)
            self.start_inspection(recheck=True, python_override=path)
        else:
            self.set_python({"path": str(path), "label": "刚创建的项目环境"})
            self.start_inspection(recheck=True)

    def render_comparison(self, frame, comparison):
        status = comparison["status"]
        notes = {
            "revision_changed": "上游仓库版本变了，以下显示这次的结果。",
            "scope_changed": "项目列出的运行方案变了，以下显示这次的结果。",
            "incomplete": "有一轮检查未能读到完整信息，这次无法可靠比较。",
        }
        if status in notes:
            self.label(frame, notes[status], bg=PAPER, color=MUTED, wrap=True).pack(anchor="w", pady=(5, 0))
            return
        if comparison["environment_changed"]:
            self.label(frame, "检查环境已切换。", bg=PAPER, color=MUTED).pack(anchor="w", pady=(3, 0))
        if not any(comparison[key] for key in ("cleared", "added", "remaining", "unverified")):
            self.label(frame, "两次都没有报告已确认的阻碍。", bg=PAPER, color=MUTED).pack(anchor="w", pady=(5, 0))
        for key, title in (("cleared", "本次未再出现"), ("added", "新增"), ("remaining", "仍有"), ("unverified", "待确认")):
            items = comparison[key]
            if items:
                names = "、".join(dict.fromkeys(short_blocker_name(item) for item in items[:4]))
                suffix = "等" if len(items) > 4 else ""
                binding = f"{title} {len(items)} 项 · {names}{suffix}"
                self.label(frame, binding, bg=PAPER, wrap=True).pack(anchor="w", pady=(5, 0))

    def render_option_choices(self, parent, options):
        relevant, unmatched = split_options(options)
        for option in relevant + unmatched:
            label = option_status(option)[0]
            self.button(
                parent, f"{option_name(option['name'])} · {label}",
                lambda value=option_key(option): self.select_option(value), track=False,
            ).pack(anchor="w", pady=(3, 0))

    def select_option(self, key):
        if self.last_report and str(self.entry.cget("state")) != "disabled":
            self.selected_option = key
            self.render_report(self.last_report)

    def expand_section(self, parent, caption, render):
        inner = None

        def toggle():
            nonlocal inner
            if inner is None:
                inner = tk.Frame(parent, bg=PAPER)
                render(inner)
            if inner.winfo_manager():
                inner.pack_forget()
                button.configure(text=caption)
            else:
                inner.pack(after=button, fill="x", pady=(6, 0))
                button.configure(text="收起")

        button = self.button(parent, caption, toggle, track=False)
        button.pack(anchor="w", pady=(3, 0))

    def render_option(self, option, report):
        frame = self.card()
        top = tk.Frame(frame, bg=PAPER)
        top.pack(fill="x")
        label, tint, text = option_status(option)
        self.label(top, option_name(option["name"]), size=13, bold=True, bg=PAPER).pack(side="left")
        self.label(top, label, size=10, bold=True, bg=tint, color=text).pack(side="left", padx=(10, 0), ipadx=7)
        details = None
        detail_button = self.button(top, "展开详情", lambda: toggle(), track=False)
        detail_button.pack(side="right")

        def toggle():
            nonlocal details
            if details is None:
                details = tk.Frame(frame, bg=PAPER)
                self.render_details(details, option, report, summaries)
            if details.winfo_manager():
                details.pack_forget()
                detail_button.configure(text="展开详情")
            else:
                details.pack(fill="x", pady=(10, 0))
                detail_button.configure(text="收起详情")

        portable = option.get("portable")
        ffmpeg = next((check for check in tools_for_option(report["system_tools"], option)
                       if check["command"] == "ffmpeg"), None)
        if ffmpeg:
            row = tk.Frame(frame, bg=PAPER)
            row.pack(fill="x", pady=(6, 0))
            self.button(row, "验证 FFmpeg", self.verify_ffmpeg, track=False).pack(side="right")
            available = ffmpeg["status"] == "satisfied"
            message = f"FFmpeg 可用 · {ffmpeg['version']}" if available else finding_text(ffmpeg, report)
            self.label(
                row, message, bg=PAPER, color=ACCENT if available else INK, wrap=True,
            ).pack(side="left", fill="x", expand=True)
            if ffmpeg.get("search_paths"):
                self.expand_section(
                    frame, "查看 FFmpeg 搜索位置",
                    lambda parent: self.label(
                        parent, "\n".join(ffmpeg["search_paths"]), bg=PAPER, color=MUTED, wrap=True,
                    ).pack(anchor="w"),
                )
        blockers = finding_groups([
            item for item in option["blockers"] if not (ffmpeg and item["kind"] == "system_tool")
        ], report, blocked=True)
        pending = finding_groups([
            item for item in relevant_pending(option) if not (ffmpeg and item["kind"] == "system_tool")
        ], report)
        summaries = []
        if portable:
            if portable["adapters"]:
                summary = f"检测到 {'、'.join(portable['adapters'])} · 自带 Python"
            elif portable["vendor"] == "cpu":
                summary = "可以只用 CPU · 自带 Python"
            elif portable["adapter_match"] == "platform_match":
                summary = "系统架构匹配 · 独立可执行文件"
            elif portable["adapter_match"] == "not_detected":
                summary = "本机未检测到对应厂商的显卡"
            else:
                summary = "自带 Python · 显卡匹配待确认"
        elif blockers:
            summary = blockers[0]["text"]
        elif option["status"] == "checks_passed" and not ffmpeg:
            summary = "当前环境已通过纳入的检查"
        elif option["status"] == "needs_verification":
            summary = pending[0]["text"] if pending else "部分要求还需核对。"
        else:
            summary = None
        if summary:
            summaries.append(summary)
        if not portable:
            summaries.extend(group["text"] for group in blockers[1:2])
        verified = (option.get("dependency_source") or {}).get("verified")
        if verified:
            summaries.append(f"已核实当前 Python 环境中的 {verified} 项声明依赖。")
        for text in summaries:
            self.label(frame, text, bg=PAPER, color=MUTED, wrap=True).pack(anchor="w", pady=(5, 0))
        for note in option.get("notes", []):
            self.label(frame, note, bg=PAPER, color=MUTED, wrap=True).pack(anchor="w", pady=(5, 0))
        if any(item["kind"] == "dependency" for item in option["blockers"] + option["pending"]):
            self.button(frame, "切换 Python 环境", self.choose_python, track=False).pack(anchor="w", pady=(5, 0))
        if ffmpeg and ffmpeg["status"] != "satisfied":
            summaries.append(message)

    def render_details(self, details, option, report, summaries):
        if option.get("dependency_source"):
            manifest = option["dependency_source"]["manifest"]
            self.label(details, f"依赖清单  {manifest}", bg=PAPER, color=MUTED, wrap=True).pack(anchor="w")
        github = report.get("github")
        seen = set()
        if option["kind"] != "default":
            seen.add((option["source"], option.get("line")))
            self.evidence(details, github, option["source"], option.get("line"))
        portable = option.get("portable")
        python = report["python"]
        if not portable and python["source"] == "README.md" and python["status"] == "satisfied":
            location = (python["source"], python["line"])
            if location not in seen:
                self.evidence(details, github, *location, caption="Python 版本要求")
                seen.add(location)
        if portable:
            python_source = portable["python_source"]
            location = (python_source["source"], python_source["line"])
            if location not in seen:
                caption = "自带 Python 的说明" if portable["python"] == "bundled" else "独立版本说明"
                self.evidence(details, github, *location, caption=caption)
                seen.add(location)
        blockers = finding_groups(option["blockers"], report, blocked=True)
        pending = finding_groups(relevant_pending(option), report)
        self.render_groups(details, blockers, report, seen, blocked=True, summaries=summaries)
        if blockers and pending:
            self.expand_section(
                details, "更多待核对事项",
                lambda parent: self.render_groups(parent, pending, report, set()),
            )
        else:
            self.render_groups(details, pending, report, seen, summaries=summaries)

    def render_groups(self, details, groups, report, seen, *, blocked=False, summaries=()):
        for group in groups:
            if group["text"] not in summaries:
                self.label(details, group["text"], bg=PAPER, wrap=True).pack(anchor="w", pady=(6, 0))
            findings = group["findings"]
            if len(findings) > 1 or findings[0].get("related_sources"):
                self.expand_section(
                    details, "查看原始依据",
                    lambda parent, items=findings: self.render_original(parent, items, report, blocked=blocked),
                )
            else:
                location = (findings[0]["source"], findings[0].get("line"))
                if location not in seen:
                    self.evidence(details, report.get("github"), *location)
                    seen.add(location)

    def render_original(self, parent, findings, report, *, blocked):
        github = report.get("github")
        for finding in findings[:40]:
            text = finding_text(finding, report, blocked=blocked)
            self.label(parent, text, bg=PAPER, color=MUTED, wrap=True).pack(anchor="w")
            self.evidence(parent, github, finding["source"], finding.get("line"))
            for source in finding.get("related_sources", []):
                self.evidence(parent, github, source["source"], source.get("line"))
        if len(findings) > 40:
            self.label(parent, f"另有 {len(findings) - 40} 项，请查看相关清单。", bg=PAPER, color=MUTED).pack(anchor="w")

    def evidence(self, parent, github, source, line, *, caption=None):
        if source == "README.md" and line is None:
            return
        label = f"{source}:{line}" if line else source
        if caption:
            label = f"{caption}  {label}"
        url = github_evidence_url(github, source, line)
        item = self.label(parent, label, bg=PAPER, size=9, color=ACCENT if url else MUTED, wrap=True)
        item.pack(anchor="w")
        if url:
            item.configure(cursor="hand2")
            item.bind("<Button-1>", lambda _: webbrowser.open(url))

    def render_hardware(self, computer):
        frame = self.card()
        self.hardware_frame = frame
        self.label(frame, "本机配置", bg=PAPER, size=15, bold=True).pack(anchor="w", pady=(0, 7))
        adapters = computer["graphics_adapters"]
        graphics = "、".join(adapters) if adapters != UNKNOWN else "未确认"
        nvidia = computer["nvidia"]
        if nvidia["gpus"] == UNKNOWN:
            vram = "未确认"
        elif not nvidia["gpus"]:
            vram = "未检测到 NVIDIA 显卡"
        else:
            vram = "、".join(
                f"{card['name']} " + (
                    "未确认" if card["vram_total_mib"] == UNKNOWN else f"{card['vram_total_mib']} MiB"
                )
                for card in nvidia["gpus"]
            )
        values = [
            ("系统", computer["os"]["name"]),
            ("处理器", computer["cpu"]["model"]),
            ("逻辑核心", computer["cpu"]["logical_cores"]),
            ("显卡", graphics),
            ("内存", f"{readable_gib(computer['ram']['total_bytes'])} 总量  ·  "
                     f"{readable_gib(computer['ram']['available_bytes'])} 可用"),
            ("磁盘可用", f"{readable_gib(computer['disk']['free_bytes'])}  ·  {computer['disk']['path']}"),
            ("检查用 Python", computer["python_version"]),
        ]
        if MAC:
            values.insert(1, ("处理器架构", computer["os"].get("architecture", UNKNOWN)))
        else:
            values.extend([
                ("NVIDIA 独立显存", vram),
                ("驱动支持的 CUDA", nvidia["driver_cuda_version"]),
                ("本机 CUDA Toolkit", computer["cuda_toolkit_version"]),
            ])
        for name, value in values:
            shown = "未确认" if value == UNKNOWN else value
            self.label(frame, f"{name}   {shown}", bg=PAPER, wrap=True).pack(anchor="w", pady=(3, 0))


def main():
    dpi = enable_windows_dpi()
    root = tk.Tk()
    root.withdraw()
    if sys.platform == "win32":
        root.tk.call("tk", "scaling", dpi / 72)
    Desktop(root, dpi)
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
