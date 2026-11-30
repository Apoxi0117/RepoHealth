# RepoHealth

English · [简体中文](README.md)

**Can I run this GitHub project on my computer?**

Paste a public GitHub repository URL or choose a project folder. RepoHealth compares the project's documented requirements with your computer and tells you **what is blocking you, what to do next, and what still needs checking**.

Available for Windows and macOS. The desktop app detects how the repository is meant to run and checks local **Python, Node.js, or Docker** prerequisites. It can also identify other common project manifests.

## Download the desktop app

| Your computer | v0.4.0 preview |
| --- | --- |
| Windows 64-bit (x64) | [Download EXE](https://github.com/Apoxi0117/RepoHealth/releases/download/v0.4.0/RepoHealth-Windows-x64.exe) |
| Mac with Apple silicon (M series) | [Download ZIP](https://github.com/Apoxi0117/RepoHealth/releases/download/v0.4.0/RepoHealth-macOS-Apple-Silicon.zip) |
| Mac with an Intel processor | [Download ZIP](https://github.com/Apoxi0117/RepoHealth/releases/download/v0.4.0/RepoHealth-macOS-Intel.zip) |

On Windows, open the EXE. On Mac, check your chip in About This Mac, extract the ZIP, and open `RepoHealth.app`. macOS may block its first launch because the preview has not been notarized by Apple.

The desktop download includes its own runtime. Running from source requires Python 3.8 or later.

[Browse all releases and release notes](https://github.com/Apoxi0117/RepoHealth/releases)

## Get started

The current desktop app uses Chinese labels. The labels in parentheses below match what you'll see in the app.

1. Open RepoHealth and paste the homepage URL of a public GitHub repository, or click **Choose Folder** (选文件夹).
2. Click **Check** (检查). Read the current option's blockers in **Results** (检查结果), then see **Solutions** (解决方法) for the next steps. To explore a different CPU, GPU, or standalone option, click **Switch Run Option** (切换运行方案).
3. After making a change, click **Recheck** (重新检查). If you installed dependencies in a different environment, use **Select Python** (选择 Python) to switch to that environment first.

**Try it with a real project.** Paste the [Whisper GitHub URL](https://github.com/openai/whisper). If FFmpeg is unavailable, follow the setup instructions, then click **Verify FFmpeg** (验证 FFmpeg) in the results. RepoHealth shows the installed version when the check passes.

## What it checks

- **Python version and dependencies.** See which direct dependencies are missing or have an incompatible version.
- **Hardware.** See the CPU, memory, available disk space, and graphics adapters. On Windows, RepoHealth can also check NVIDIA VRAM and CUDA when it can read the relevant values.
- **Ways to run the project.** When the documentation describes CPU, GPU, or standalone options that RepoHealth recognizes, the report lists them with their sources.
- **Changes after a recheck.** See which blockers have cleared and which are still present.

**Checks passed** means the conditions covered by the report are met. Launch the project to confirm it works. When RepoHealth can verify the PyPI requirements, you can confirm installation in Solutions. It installs into a dedicated virtual environment and rechecks automatically. Public GitHub checks require internet access. Local folders can be checked offline, and your hardware details stay on your computer.

[CLI, running from source, and packaging](docs/usage.en.md) · [Project progress (Chinese)](PROGRESS.md)

## Run from source

From the repository root, use a virtual environment with Python 3.8 or later to install RepoHealth and open the desktop app.

~~~shell
python -m pip install .
python desktop_entry.py
~~~
