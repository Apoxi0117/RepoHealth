# RepoHealth

Can I Run This Repo? RepoHealth 在 Windows 和 macOS 上检查本机硬件和 Python 仓库，列出当前环境可以先尝试的运行方案、已确认的阻碍和待核对项。源码运行需要 Python 3.8 或更高版本。

[查看项目进度](PROGRESS.md)

## 下载桌面版

在 [GitHub Releases](https://github.com/Apoxi0117/RepoHealth/releases) 选择你电脑对应的文件。Mac 上可以在「关于本机」查看处理器。

| 电脑 | 下载文件 |
| --- | --- |
| Windows 64 位（x64） | `RepoHealth-Windows-x64.exe` |
| Apple 芯片 Mac | `RepoHealth-macOS-Apple-Silicon.zip` |
| Intel 芯片 Mac | `RepoHealth-macOS-Intel.zip` |

Windows 直接打开 EXE。Mac 解压后打开 `RepoHealth.app`。试用版 Mac 应用未经过 Apple 公证，启动可能受 macOS 安全设置限制。下方也提供在本机打包的方式。

## Windows 桌面版

打开 RepoHealth，粘贴公开 GitHub 仓库首页链接（例如 `https://github.com/Comfy-Org/ComfyUI`），或点「选文件夹」。点击「检查」后，先看「检查结果」里的阻碍和待核对事项，再看「解决方法」。点击「展开详情」查看依据，点击「查看本机配置」可在同一页查看电脑信息。窗口按 Windows 显示缩放和可用桌面空间调整初始尺寸。

缺失的 Python 依赖会合并显示。点击「查看原始依据」可核对清单。与本机显卡未匹配的方案在页面底部单独展开。文档明确要求 FFmpeg 时，报告会检查本机能否找到该命令。文档提供匹配本机架构的 Windows 独立版时，报告会把它与源码安装分开。

「解决方法」会给出一到两条优先操作，并在有明确依据时提供可复制的 PowerShell 命令。复制后由你在 PowerShell 中执行。FFmpeg 提供 WinGet 命令或 Windows 下载指引。若 Python 版本符合要求，个别项目可以根据本地清单或仓库中的明确安装说明生成 Python 安装命令。使用全局 Python 时，命令会创建独立项目环境，完成后可点击「用新环境复查」。

如果给项目另外装了 Python，或者把依赖装进了项目环境，点「选择 Python」。可以使用自动识别、从列表选择，或浏览到你创建的环境里的 `Scripts\python.exe`。报告会显示实际检查的 Python 版本和路径。点结果页里的「重新检查」会复查同一个项目，并列出消失、新增、仍在或待确认的阻碍。如果 GitHub 默认分支更新了，报告会提示这两次结果不宜直接比较。

EXE 自带启动所需的运行环境。检查源码安装时使用电脑上单独安装的 Python 来比较版本和已安装依赖。GitHub 检查需要联网，读取默认分支同一个提交里的公开说明与依赖清单，本机配置留在电脑上。选本地文件夹可离线使用。

## 在 Mac 上从源码打包

1. 在 Mac 上解压项目。如果还没安装带 Tk 的 Python 3，使用 [Python 官网的 macOS 安装包](https://www.python.org/downloads/macos/)。
2. 双击 `Build-RepoHealth-Mac.command`。如果双击无法执行，在终端进入解压目录，运行 `bash Build-RepoHealth-Mac.command`。首次打包需要联网下载 RepoHealth 的打包依赖。
3. 打包完成后，程序会打开。以后可直接双击 `dist-mac/RepoHealth.app`。生成的应用对应打包时所用 Python 的架构，建议在自己的 Mac 上用原生 Python 打包。

操作和 Windows 版一样。输入公开 GitHub 链接或选本地文件夹，先看检查结果，再看解决方法。Mac 上的安装命令用「终端」执行。点「选择 Python」可以选自己的环境，项目虚拟环境通常在 `.venv/bin/python3`。若打包失败，可在终端执行 `python3 -m venv .venv`、`.venv/bin/python -m pip install -r requirements-inspect.txt`，再用 `.venv/bin/python desktop_entry.py` 直接打开界面。

本机配置显示处理器、逻辑核心、总内存、估算可用内存、磁盘空间和系统报告的显卡。Apple 芯片的统一内存不计作独立显存。Mac 的硬件 JSON 保留 NVIDIA 和 CUDA 字段，值为 `unknown`。

在 Mac 项目目录里运行 `python3 -m repohealth --format json --disk-path "$HOME"` 可输出硬件 JSON。

## Windows 命令行运行

在项目根目录用 PowerShell 执行：

~~~powershell
python -B -m repohealth
python -B -m repohealth --format json
python -B -m repohealth --format json --disk-path "C:\"
~~~

磁盘默认取当前目录所在的卷。可以用 `--disk-path` 指定目标卷上的现有目录、文件或盘符根目录。无效路径、不可访问的路径和网络盘返回 `unknown`。

## 读取结果

- CPU 显示型号及系统逻辑核心数。内存显示 Windows 可使用的物理内存总量，以及扫描时可用的物理内存。
- Windows 显卡列表用于匹配便携版文档中的显卡厂商。独立显存继续由 NVIDIA 工具按卡读取。
- JSON 的 RAM 和磁盘数值以字节为单位，报告显示 GiB。每张 NVIDIA 卡的显存以 MiB 为单位，取自 NVIDIA 报告的板载帧缓冲区总量。
- `nvidia.driver_cuda_version` 是驱动支持的 CUDA 版本。`cuda_toolkit_version` 是 `nvcc --version` 确认的 Toolkit 版本，优先检查 `CUDA_PATH\bin`，其次检查 `PATH`。同时装有多个 Toolkit 时，只报告找到的第一个编译器所对应的版本。
- 无法确认的字段返回字符串 `unknown`。只有 `nvidia-smi` 明确报告没有设备时，`nvidia.gpus` 才返回空数组。显存字段缺失时保留该卡并将显存标为 `unknown`。

## 检查本地仓库

在 RepoHealth 自己的独立环境中安装解析依赖，然后传入已有的仓库目录：

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-inspect.txt
.\.venv\Scripts\python.exe -B -m repohealth inspect 'D:\path\to\project'
.\.venv\Scripts\python.exe -B -m repohealth inspect 'D:\path\to\project' --format json
.\.venv\Scripts\python.exe -B -m repohealth inspect 'https://github.com/Comfy-Org/ComfyUI' --format json
.\.venv\Scripts\python.exe -B -m repohealth inspect 'D:\path\to\project' --python 'D:\path\to\project\.venv\Scripts\python.exe'
~~~

- 从 `pyproject.toml` 的 `[project].requires-python` 读取版本范围，与运行 RepoHealth 的 Python 解释器按 PEP 440 比较。`satisfied` 表示当前版本满足声明，`unsatisfied` 表示不满足，`unknown` 附有无法判断的原因。[Python Packaging 版本规范](https://packaging.python.org/en/latest/specifications/version-specifiers/)
- 独立检查 `[project].dependencies` 和 `requirements.txt`，方便比较不同安装入口。版本来自运行 RepoHealth 的 Python 环境。依赖标记决定该项是否适用于当前环境，报告列出已满足、版本冲突、未安装、不适用和无法确认的项目。[Python 已安装包元数据](https://docs.python.org/3/library/importlib.metadata.html) · [依赖环境标记](https://packaging.pypa.io/en/stable/markers.html)
- 支持 UTF-8 清单和仓库内相对路径的 `-r`、`-c`。报告保留声明及适用约束的文件与行号，标出循环引用、无法读取的清单和跳过的选项。仅在约束文件出现的包无需安装。[pip 需求文件格式](https://pip.pypa.io/en/stable/reference/requirements-file-format/) · [pip 约束文件说明](https://pip.pypa.io/en/stable/user_guide/#constraints-files)
- 摘录根目录 `README.md` 正文中提到 GPU、显存和 CUDA 的原文行，附上小节与行号。对明确写出的要求，`hardware_checks` 会附上本机检测值和逐项结果。
- 检查只读取本地文件和当前解释器的安装元数据，跳过仓库外清单和指向其他位置的文件链接。输出报告时退出码为 `0`，包括版本冲突或无法判断的情况。路径无效等命令错误使用退出码 `2`。

### README 硬件检查

支持这类明确声明，普通文本、列表和两列表格均可：

~~~markdown
## GPU mode
- Minimum VRAM: 8 GiB
- CUDA Toolkit: 12.4+
- Minimum driver-supported CUDA: 12.4
~~~

- 显存逐卡比较，使用 NVIDIA 报告的板载显存。`GB` 和 `GiB` 按各自单位换算。有任何一张 NVIDIA 卡达到门槛即满足该项。若已读到的卡均不足，而还有卡的显存未知，该项返回 `unknown`。[NVIDIA 显存字段](https://docs.nvidia.com/deploy/nvidia-smi/)
- `CUDA Toolkit: 12.4` 检查当前工具链的主次版本，`12.4+` 表示最低版本。驱动支持的 CUDA 单独检查。探测没有确认版本时返回 `unknown`。[CUDA Toolkit 安装指南](https://docs.nvidia.com/cuda/cuda-installation-guide-microsoft-windows/) · [NVIDIA 驱动 CUDA 字段](https://docs.nvidia.com/deploy/nvidia-smi/)
- 通用 CUDA 提及、推荐值、显存范围和多卡总显存保留为原文线索。结果按声明与小节列出。AMD/Intel 显卡、传递依赖、extras、直接下载来源和可安装性仍未验证。

### 按运行模式查看结果

README 中的 `## CPU mode`、`## GPU mode`、`## CPU 模式` 或 `## GPU 模式` 可以定义运行模式。支持 `## GPU mode (low VRAM)` 这类带括号的变体。

~~~markdown
## CPU mode
Requirements file: requirements-cpu.txt

## GPU mode
Requirements file: requirements-gpu.txt
Minimum VRAM: 8 GiB
CUDA Toolkit: 12.4+
~~~

运行方案汇总项目的 Python 要求、该模式的硬件要求和所选安装入口的直接依赖。本地清单入口可用 `Requirements file: 路径` 或 `pip install -r 路径` 声明。`pip install .` 和 `Dependencies: pyproject.toml` 对应 `[project].dependencies`。RepoHealth 读取命令行文字来定位清单。安装由使用者自行决定。存在多个可能的安装入口、额外参数或 extras 时，报告会提示核对。

| 状态 | 含义 |
| --- | --- |
| `blocked` | 至少一项已确认的要求未满足 |
| `needs_verification` | 有要求、安装入口或适用范围尚未确认 |
| `checks_passed` | 本方案已纳入的 Python、硬件和直接依赖检查均通过 |

JSON 中的 `run_plan` 提供方案、安装入口、阻碍和待核对项。只有一个明确模式通过检查且没有未归属的硬件描述时，会给出 `first_to_try`。`runtime_modes` 保留 Python 和硬件逐项结果。实际启动、传递依赖和运行性能仍需验证。

### Windows 便携版

检查器会读取 README 直接链接的仓库内安装 Markdown 文件。文档明确描述 Windows 便携版及自带 Python 时，报告会单列便携方案，并标出文档依据。`portable_to_check` 表示识别到唯一优先核对的候选项，例如 Windows 检测到 Intel 显卡并找到 Intel 版。若文档列出下载链接，JSON 会保留该地址。驱动、具体显卡型号支持和实际启动仍需验证。

## 测试

以下命令将 pytest 安装到项目的独立测试环境中：

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest -q
~~~

测试覆盖 Windows 硬件探测、GPU 和 CUDA 输出解析、命令失败、Python 与依赖版本匹配、嵌套清单与约束、README 摘录、硬件逐项判断、模式安装入口与运行方案，以及两种 CLI 输出。当前实机验证使用 Windows 11。Windows 10、真实 NVIDIA 单卡和多卡、以及安装了 CUDA Toolkit 的环境仍需实机验证。

## 打包桌面版

在 Windows 的项目根目录执行以下命令，生成 `dist\RepoHealth.exe`：

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
New-Item -ItemType Directory -Force -Path build | Out-Null
$repoHealthManifest = (Resolve-Path -LiteralPath desktop.manifest).Path
.\.venv\Scripts\python.exe -m PyInstaller --onefile --windowed --manifest $repoHealthManifest --name RepoHealth --specpath build --workpath build\work --distpath dist desktop_entry.py
~~~
