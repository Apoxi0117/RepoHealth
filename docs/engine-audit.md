# RepoHealth 核心检测引擎审计

## 复现结论

| 现象 | 复现结果和根因 |
| --- | --- |
| 自检提示 `pyproject.toml is missing` | 使用 v0.2.0 引擎读取当时的公开快照 `f8f833b`，复现源码方案待核对。该快照确实不含根目录项目文件。此前发布的 `835c746` 已补齐源码声明，现有 GitHub 默认分支没有这个文件缺失问题。 |
| 自动选择 Python 3.8.5 | 当前机器的 Windows Python Launcher 只列出一个有效的常规安装，另有 Windows 商店别名。自动选中 3.8.5 符合本机发现结果。它满足 RepoHealth 源码声明的 `>=3.8`。默认环境缺少 `packaging` 和 `tomli`，准备好的 Python 3.8.5 环境通过静态检查。另发现 CLI 原来对本地和远程目标用了不同的默认解释器。 |
| Windows 版本识别异常 | 常规启动时旧引擎正确读取 Windows 11 Build 26200。在同一台机器用 `WIN8RTM` 兼容模式启动旧引擎，进程报告 6.2.9200，旧引擎显示系统未知及 Build 9200。注册表 `CurrentBuildNumber` 也受到该兼容模式影响，`CurrentBuild` 仍为 26200。修复后在同一兼容模式读取到 Windows 11 Build 26200，与系统查询一致。 |

## 发现与修复

| 严重程度 | 发现 | 修改与源码位置 |
| --- | --- | --- |
| 高 | 远程文件因断线、限流、授权或解码失败未写入临时目录，后续可能被误报为文件缺失。README 拉取失败时可能出现虚假的静态通过。 | 按文件记录状态，并在报告中保留失败原因。限流后停止继续拉取。无证据的检查保持待核对。查看 [GitHub 获取](../repohealth/github.py)、[检查入口](../repohealth/inspection.py)、[依赖读取](../repohealth/dependencies.py)。 |
| 高 | Windows 兼容模式会影响旧引擎的版本来源，导致版本名称未知和构建号错误。 | 优先读取 Windows 原生注册表视图中的 `CurrentBuild` 和安装类型，以原生版本 API 作为回退。非客户端或无法确认时保留未知。查看 [Windows 探测](../repohealth/hardware.py)。 |
| 高 | 本地 CLI 与远程 CLI 的默认 Python 来源不同。商店别名可能挡住其后的真实安装。依赖清单探测出错或 Python 版本未知时，包状态可能被误读或漏报。 | CLI 两种目标默认使用启动 CLI 的解释器，显式选择继续优先。桌面继续自动发现并记录来源。跳过占位别名，保留所选解释器的环境标记，无法核实的依赖留在待核对。查看 [CLI](../repohealth/__main__.py)、[解释器会话](../repohealth/session.py)、[依赖标记](../repohealth/dependencies.py)。 |
| 高 | 通用显存要求曾仅按 NVIDIA 探测作否定判断。GPU 清单不完整也可能被误判为显存不足。 | 明确点名 NVIDIA 的要求才可按完整 NVIDIA 证据判为不满足。通用要求可由已测到的足量显存满足，其余证据不足的情形保留未知。会话复用本机硬件数据进行显存及 CUDA 比较。查看 [硬件比较](../repohealth/hardware_compatibility.py)、[GPU 探测](../repohealth/hardware.py)。 |
| 中 | 默认安装方案只显示泛化的硬件待核对提示，明确且可归属的硬件要求未进入方案结论。功能介绍中的硬件词也可能触发提示。 | 将默认范围内明确的硬件要求写入方案。保留 README 原文证据，对含义不明的描述保守处理。查看 [README 规则](../repohealth/readme.py)、[方案汇总](../repohealth/run_plan.py)。 |
| 中 | 明确的 FFmpeg 要求原来只影响默认方案，可能遗漏 CPU 或 GPU 方案。探测超时也曾直接算成阻碍。 | 按可识别的 README 范围归属工具要求。版本探测证据不足时保留待核对，单项复查按同一规则更新。查看 [工具检查](../repohealth/system_tools.py)、[单项复查](../repohealth/session.py)。 |
| 中 | `pyproject.toml` 存在、无法解析、没有项目声明和未声明 Python 版本缺少清晰区分。 | 保留清单获取、解析和版本声明的独立状态。符合静态项目声明且省略可选依赖字段时，按零项基础依赖处理。查看 [清单解析](../repohealth/inspection.py)、[基础依赖](../repohealth/dependencies.py)。 |

## 检测标准

1. **项目要求**取自固定提交的可读取声明，尽可能记录文件与行号。远程获取区分文件 404、网络失败、HTTP 错误、访问限制、限流、抓取上限和无效文本。可读取的文件仍可因 TOML、字段类型、动态声明或项目未提供信息而无法判断。
2. **本机环境**记录实际选择的解释器，其版本和已安装包元数据，以及独立读取的系统与硬件数据。不能读取的值用 `unknown` 表示。
3. **静态兼容性**只比较已明确声明并可归属的项目条件。证据明确不满足时才添加阻碍。有未核实条件的方案保留待核对。
4. **实际运行验证**在本轮报告里始终为 `not_run`。版本探测只调用本机选定的 Python、已找到的 FFmpeg 或系统硬件工具。真实仓库交叉验证只读取公开文本与版本信息。

远程扫描通过 Git 协议发现默认提交，再从 GitHub 原始文件服务读取文本。使用实际响应区分限流与一般 403，并分别记录引擎自己的请求上限。[GitHub 限流说明](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) · [Windows 版本 API 与应用兼容性](https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-getversionexa)

## 真实仓库交叉验证

测试环境为 Windows 11 Build 26200、Python 3.8.5，RepoHealth 自检使用已安装自身依赖的本地环境。GitHub 样本均基于表中提交的公开静态资料。

| 仓库 | 快照 | 核对结果 |
| --- | --- | --- |
| [RepoHealth](https://github.com/Apoxi0117/RepoHealth/tree/835c7462af) | `835c7462af` | Python 3.8.5 满足源码声明。准备好的环境静态检查通过。 |
| [Whisper](https://github.com/openai/whisper/tree/86098128c0) | `86098128c0` | `>=3.8` 已满足，当前环境缺少 6 项直接依赖。项目提供多个安装入口，保留待核对。 |
| [Click](https://github.com/pallets/click/tree/08b803cf32) | `08b803cf32` | 该提交要求 `>=3.11`，当前 Python 3.8.5 不满足。 |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp/tree/da452a569f) | `da452a569f` | 源码要求 `>=3.11`。Windows 独立版单列，实际启动待核对。 |
| [youtube-dl](https://github.com/ytdl-org/youtube-dl/tree/bc069d2bb4) | `bc069d2bb4` | 根目录未发现受支持的 Python 版本声明，保留未知，源码方案待核对。 |
| [ComfyUI](https://github.com/Comfy-Org/ComfyUI/tree/5f0d863aa0) | `5f0d863aa0` | 源码要求 `>=3.10`，当前版本不满足。检测到相关 Windows 便携方案，适用性和实际启动待核对。 |

## 本地验证

- 136 项 pytest 测试通过。新增回归覆盖 HTTP 404、断线、403/429 限流与访问限制、远程嵌套依赖读取失败、无效清单或解释器探测输出、兼容模式里的 Windows 构建号、显存证据缺失和 FFmpeg 方案范围。
- Windows 11 正常启动和 `WIN8RTM` 兼容模式均实测报告 Build 26200。旧引擎复现的兼容版本为 Build 9200。
- 本轮交叉验证仅扫描仓库资料。对 RepoHealth 自身另外构建了本地 Windows 审计版。桌面布局和样式沿用现有版本。
- 审计修复与 Windows、Mac 的后续修复合并为一次版本更新。

## 剩余问题与边界

- **中**。目前依赖检查聚焦 PEP 621、常规 requirements 清单和可识别的 README 安装说明。传统 `setup.py`、单独的 `setup.cfg`、其他包管理器以及动态生成的声明仍可能无法确认。[清单解析](../repohealth/inspection.py)
- **中**。软件读直接依赖的本机元数据。继承环境中的自定义 `.pth` 逻辑、传递依赖、可选依赖组合和实际导入均需要另行验证。[解释器探测](../repohealth/session.py)
- **中**。硬件条件归属仍依赖有限的文档规则。非 NVIDIA 独立显存、macOS GPU 加速、不同后端支持、性能和运行容量仍需实测。RAM、磁盘和一般显卡在报告中作为本机信息展示。[硬件比较](../repohealth/hardware_compatibility.py)
- **中**。便携及独立版依据声明的系统和架构识别候选。Windows 最低构建要求、驱动、文件可下载性和实际启动仍需另行核实。[便携版识别](../repohealth/portable.py)
- **中**。自动发现依赖启动器、已激活环境和已知系统路径。手动安装且未注册的解释器可能需要用户选择。项目自带的解释器只在用户显式选择后探测。[解释器发现](../repohealth/session.py)
- **验证待补**。本轮没有 Windows 10、Windows Server、真实 NVIDIA/CUDA、多卡或 macOS 实机。限流、网络故障及无效输出使用回归样例复现。
