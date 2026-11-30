"""Small, evidence-based actions for the desktop results page."""

from shlex import quote as shell_quote
from urllib.parse import quote, unquote, urlsplit

from .github import CONNECTION_ERRORS
from .hardware import UNKNOWN
from .solutions import install_solution, mac_path, windows_path

NAMES = {
    "Source installation": "源码安装",
    "Repository default": "源码安装",
    "Windows Portable (Intel)": "Intel 便携版",
    "Windows Portable (CPU)": "CPU 便携方案",
    "Windows Portable (NVIDIA)": "NVIDIA 便携版",
    "Windows Portable (AMD)": "AMD 便携版",
    "Windows standalone executable": "Windows 独立版",
    "macOS standalone executable": "Mac 独立版",
}


def option_name(name):
    return NAMES.get(name, name)


def github_evidence_url(github, source, line):
    if not github:
        return None
    filename = source.split(" [", 1)[0]
    path = github["files"].get(filename)
    if not path:
        return None
    anchor = f"#L{line}" if line else ""
    return f"https://github.com/{github['name']}/blob/{github['revision']}/{quote(path)}{anchor}"


def release_page(github, asset):
    if not github or not asset:
        return None
    try:
        url = urlsplit(asset)
    except ValueError:
        return None
    if url.scheme != "https" or url.netloc.lower() != "github.com":
        return None
    parts = url.path.strip("/").split("/")
    if len(parts) != 6 or "/".join(parts[:2]).lower() != github["name"].lower() or parts[2] != "releases":
        return None
    base = f"https://github.com/{github['name']}/releases"
    if parts[3:5] == ["latest", "download"]:
        return f"{base}/latest"
    if parts[3] == "download" and parts[4]:
        tag = unquote(parts[4])
        if tag not in {".", ".."}:
            return f"{base}/tag/{quote(tag, safe='')}"
    return None


def action(github, title, detail, source, label="查看安装说明", url=None):
    filename = source["source"].split(" [", 1)[0]
    line = source.get("line")
    return {
        "title": title,
        "detail": detail,
        "source": f"{filename}:{line}" if line else filename,
        "url": url or github_evidence_url(github, filename, line),
        "label": label,
    }


def find_option(options, reference):
    return next((
        item for item in options if all(item.get(key) == value for key, value in reference.items())
    ), None) if reference else None


def preferred_option(plan):
    options = plan["options"]
    for key in ("first_to_try", "portable_to_check"):
        choice = find_option(options, plan.get(key))
        if choice is not None:
            return choice
    rank = {"checks_passed": 0, "needs_verification": 1, "blocked": 2}
    detected = [option for option in options if option["kind"] not in {"unidentified", "unsupported"}] or options
    candidates = [option for option in detected if option["kind"] != "portable"]
    return min(candidates or detected, key=lambda option: (
        rank[option["status"]], len(option["blockers"]), len(option["pending"]),
    ), default=None)


def asset_name(url):
    try:
        name = unquote(urlsplit(url).path.rsplit("/", 1)[-1]) if url else ""
    except ValueError:
        return ""
    return name if name and name.isprintable() else ""


def next_steps(report, selected=None):
    github = report.get("github")
    mac = report.get("environment", {}).get("platform") == "macos"
    shell = "终端" if mac else "PowerShell"
    plan = report["run_plan"]
    if selected is None:
        selected = preferred_option(plan)
    if selected is None:
        return []
    if selected["kind"] == "python_script" and report["python"]["current_version"] != UNKNOWN:
        return []
    if selected["kind"] in {"unidentified", "unsupported"}:
        if selected["kind"] == "unidentified" and github and github.get("warnings"):
            return [action(None, "重新读取项目文件", selected["pending"][0]["reason"], selected)]
        return []
    if selected["kind"] in {"docker", "node"}:
        guidance = {
            "node": ("准备 Node.js", "https://nodejs.org/en/download", "Node.js 官方下载"),
            "docker": ("安装 Docker", "https://docs.docker.com/desktop/", "Docker Desktop 官方下载"),
            "docker_compose": ("启用 Docker Compose", "https://docs.docker.com/compose/install/", "Compose 安装说明"),
            "docker_engine": ("启动本机 Docker", None, "查看容器配置"),
        }
        return [
            action(github, guidance[item["kind"]][0], item["reason"], item,
                   guidance[item["kind"]][2], guidance[item["kind"]][1])
            for item in selected["blockers"] if item["kind"] in guidance
        ]
    if selected["status"] == "checks_passed" and selected["kind"] != "default":
        if report["python"].get("declaration_status") == "not_declared":
            return []
        return [action(
            github, f"先尝试 {option_name(selected['name'])}",
            "按项目说明启动。当前检查已经通过，启动结果还需要实际验证。",
            selected, "查看方案说明",
        )]

    if selected["kind"] == "portable":
        name = option_name(selected["name"])
        build = selected["portable"]
        filename = asset_name(build.get("download_url"))
        if build["adapter_match"] == "platform_match":
            url = release_page(github, build["download_url"])
            return [action(
                github, f"先看 {name}",
                f"在项目发布页找到 {filename or '对应的系统版本'}，下载后按发布说明运行。"
                "安装包自带运行环境，启动还需要在本机验证。",
                selected, f"查看 {name}", url,
            )]
        return [action(
            github, f"先看 {name}",
            f"按项目说明下载 {filename}，解压后用说明里的启动方式。" if filename
            else "按项目说明下载并解压便携版，再用说明里的方式启动。",
            selected, f"查看 {name}说明",
        )]

    install = next((item for item in selected["pending"] if item["kind"] == "dependency_source"), None)
    if not install:
        selected_manifest = selected.get("dependency_source")
        install = selected_manifest if selected_manifest and "source" in selected_manifest else {"source": "README.md"}

    steps = []
    blockers = selected["blockers"]
    environment = report.get("environment", {})
    parse_path = mac_path if mac else windows_path
    base = environment.get("base_executable") or environment.get("executable")
    home = environment.get("solution_home")
    packages = selected.get("install_requirements")
    install_plan = None
    if (packages and report["python"].get("status") != "unsatisfied"
            and environment.get("version", UNKNOWN) != UNKNOWN and parse_path(base) and parse_path(home)):
        install_plan = {
            "repository": report["repository"], "python": base, "home": home,
            "version": environment["version"], "packages": packages,
            "manifest": selected["dependency_source"]["manifest"],
        }
    python = next((item for item in blockers if item["kind"] == "python"), None)
    if python:
        info = report["python"]
        item = action(
            github, "准备合适的 Python 版本",
            f"当前是 {info['current_version']}，项目要求 {info['requires_python']}。"
            "先选一个符合要求的已安装版本。电脑上还没有的话，可以从 Python 官网获取。",
            python, "查看版本要求",
        )
        platform_download = "macos" if mac else "windows"
        item.update(operation="select_python", manual_url=f"https://www.python.org/downloads/{platform_download}/",
                    manual_label="Python 官方下载")
        steps.append(item)
    elif not install_plan and any(item["kind"] == "python" for item in selected["pending"]):
        manifest_status = report["python"].get("manifest_status")
        if report["python"].get("current_version") == UNKNOWN:
            platform_download = "macos" if mac else "windows"
            item = action(None, "选择 Python 环境", "程序未找到可检查的 Python 环境。", {"source": "README.md"})
            item.update(operation="select_python", manual_url=f"https://www.python.org/downloads/{platform_download}/",
                        manual_label="Python 官方下载")
            steps.append(item)
        elif manifest_status in CONNECTION_ERRORS | {"rate_limited", "skipped_after_rate_limit", "http_error"}:
            steps.append(action(
                github, "重新读取项目的 Python 要求",
                "这次未能从 GitHub 读取项目声明。等网络恢复或限流结束后，点「重新检查」。",
                {"source": "pyproject.toml"},
            ))
        else:
            steps.append(action(
                github, "先确认 Python 版本",
                "先按项目安装说明确认需要哪个 Python 版本，再为该版本准备依赖。",
                install,
            ))
    tool = next((item for item in blockers if item["kind"] == "system_tool"), None)
    pending_tool = next((item for item in selected["pending"] if item["kind"] == "system_tool"), None)
    if tool:
        item = action(
            github, "先配置 FFmpeg",
            "按说明配置 FFmpeg，完成后回到检查结果点「验证 FFmpeg」。",
            tool, "查看 FFmpeg 安装说明",
        )
        item["manual_url"] = "https://ffmpeg.org/download.html#build-" + ("mac" if mac else "windows")
        item["manual_label"] = "FFmpeg 下载页"
        utilities = report.get("utilities", {})
        brew = mac_path(utilities.get("brew")) if mac else None
        command = None
        if brew and brew.name == "brew":
            command = f"{shell_quote(str(brew))} install ffmpeg"
        elif not mac and utilities.get("winget"):
            command = "winget install --id Gyan.FFmpeg --exact --source winget"
        if command:
            item.update(command=command,
                        detail=f"复制命令，打开{shell}粘贴并执行。",
                        after="安装后回到检查结果点「验证 FFmpeg」。")
        elif mac:
            item["after"] = "打开下载页，按 macOS 的安装步骤操作。"
        else:
            item["after"] = "下载 Windows 版本并解压，把里面的 bin 文件夹加到 Windows 的用户 Path，再验证。"
        steps.append(item)
    elif pending_tool:
        steps.append(action(
            github, "复查 FFmpeg",
            "暂时无法确认 FFmpeg 版本。可以在检查结果里点「验证 FFmpeg」再试。",
            pending_tool, "查看 FFmpeg 安装说明",
        ))
    packages = {item["missing_package"] for item in blockers if item.get("missing_package")}
    dependency_conflict = any(item["kind"] == "dependency" for item in blockers)
    if dependency_conflict and len(steps) < 2:
        detail = (f"当前环境缺少 {len(packages)} 项依赖。" if packages
                  else "当前环境有依赖版本不符合要求。")
        if install_plan:
            if report["python"]["status"] == UNKNOWN:
                detail += f"项目的 Python 版本范围暂未确认，将用当前的 Python {install_plan['version']} 尝试安装。"
            detail += "安装到项目专用的虚拟环境，完成后自动复查。"
            source = {"source": install_plan["manifest"]}
            steps.append(dict(action(github, "补齐 Python 依赖", detail, source, "查看依赖清单"),
                              install_plan=install_plan))
            return steps
        solution = install_solution(report, selected)
        item = action(
            github, "补齐 Python 依赖",
            detail + (f"复制下方命令，在{shell}执行。" if solution
                      else "按项目说明把依赖装到准备用来运行它的环境，然后再检查。"),
            solution["evidence"] if solution else install,
        )
        if solution:
            item.update({key: value for key, value in solution.items() if key != "evidence"})
        steps.append(item)
    if steps:
        return steps

    hardware = next((item for item in blockers if item["kind"] == "nvidia_vram"), None)
    if hardware:
        return [action(
            github, "查看是否有低显存或 CPU 方案",
            "当前显存检查没有通过。项目说明可能提供其他运行方式。",
            hardware, "查看硬件说明",
        )]
    toolkit = next((item for item in blockers if item["kind"] == "cuda_toolkit"), None)
    driver = next((item for item in blockers if item["kind"] == "driver_cuda"), None)
    if mac and (toolkit or driver):
        return [action(
            github, "查看项目支持的 Mac 运行方式",
            "该方案要求 NVIDIA CUDA。查看项目是否另外提供 CPU 或 Mac GPU 方案。",
            toolkit or driver, "查看硬件说明",
        )]
    if toolkit:
        return [action(
            github, "核对并安装项目要求的 CUDA Toolkit",
            "先确认项目要求的版本，再从 NVIDIA 查找对应安装包。完成后重新检查。",
            toolkit, "打开 NVIDIA CUDA Toolkit 版本列表",
            "https://developer.nvidia.com/cuda-toolkit-archive",
        )]
    if driver:
        return [action(
            github, "检查是否需要升级 NVIDIA 驱动",
            "按显卡型号和 Windows 版本查找驱动，安装后重新检查驱动支持的 CUDA。",
            driver, "查找 NVIDIA 驱动", "https://www.nvidia.com/Download/index.aspx",
        )]
    if selected["status"] == "checks_passed":
        if report["python"].get("declaration_status") == "not_declared":
            return []
        return [action(github, "查看项目的启动方式", "已纳入的检查通过，可以按说明验证实际启动。", install)]
    if blockers:
        return [action(github, "先解决已确认的阻碍", "展开上方方案查看原因，再按项目说明处理。", install)]
    return [action(
        github, "核对当前方案的要求", "展开上方方案查看待核对事项和项目原文。",
        install,
    )]
