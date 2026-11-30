# RepoHealth

[English](README.en.md) · 简体中文

**这个 GitHub 项目，我的电脑能跑吗？**

把公开 GitHub 项目链接粘贴进去，或者选一个已经下载的项目文件夹。RepoHealth 会对照项目说明和你的电脑配置，告诉你**卡在哪、接下来怎么做、还有什么需要核对**。

适用于 Windows 和 macOS。桌面版先识别仓库的运行方式，再检查 **Python、Node.js 或 Docker** 对应的本机条件。其它常见项目清单可以识别类型。

## 下载桌面版

| 你的电脑 | 试用版 v0.4.0 |
| --- | --- |
| Windows 64 位（x64） | [下载 EXE](https://github.com/Apoxi0117/RepoHealth/releases/download/v0.4.0/RepoHealth-Windows-x64.exe) |
| Mac · Apple 芯片（M 系列） | [下载 ZIP](https://github.com/Apoxi0117/RepoHealth/releases/download/v0.4.0/RepoHealth-macOS-Apple-Silicon.zip) |
| Mac · Intel 芯片 | [下载 ZIP](https://github.com/Apoxi0117/RepoHealth/releases/download/v0.4.0/RepoHealth-macOS-Intel.zip) |

Windows 直接打开 EXE。Mac 先在「关于本机」确认芯片，解压后打开 `RepoHealth.app`。Mac 试用版尚未经过 Apple 公证，首次打开可能被系统拦截。

桌面版自带运行环境，可以直接打开。从源码运行需要 Python 3.8 或更高版本。

[查看所有版本和更新说明](https://github.com/Apoxi0117/RepoHealth/releases)

## 第一次使用

1. 打开 RepoHealth，粘贴一个公开 GitHub 仓库的首页链接，或点「选文件夹」。
2. 点「检查」。先看当前方案的阻碍，再看「解决方法」。想看项目提供的其他方式时，点「切换运行方案」。
3. 按提示处理后点「重新检查」。如果把依赖装到了另一个 Python 环境，先点「选择 Python」切换到那个环境。

**想试一个项目？** 可以复制 [Whisper 的 GitHub 链接](https://github.com/openai/whisper)。如果 FFmpeg 不可用，按安装指引处理，再在检查结果里点「验证 FFmpeg」。通过后会显示检测到的版本。

## 它能检查什么

- 检查 **Python 版本和依赖**，列出缺少或版本不符的直接依赖。
- 查看**本机配置**，包括处理器、内存、磁盘空间和图形适配器。支持的检测项见使用文档。
- 查看**可选运行方式**。报告会列出从项目文档识别到的方案和出处。
- **比较复查结果**，看看哪些阻碍已经解决、哪些仍在。

「检查通过」表示报告中列出的条件已经满足，最终能否运行还需要实际启动验证。对于能确认的 PyPI 依赖，可在「解决方法」里确认安装到项目专用虚拟环境，完成后自动复查。检查公开 GitHub 仓库需要联网，本机配置留在电脑上，检查本地项目可离线使用。

[命令行、源码运行与打包](docs/usage.md) · [项目进度](PROGRESS.md)

## 从源码运行

在项目根目录使用 Python 3.8 或更高版本的虚拟环境安装，再打开桌面界面。

~~~shell
python -m pip install .
python desktop_entry.py
~~~
