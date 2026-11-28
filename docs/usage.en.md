# CLI, running from source, and packaging

[Project homepage](../README.en.md) · English · [简体中文](usage.md)

Run the commands below from the RepoHealth source directory.

## Inspect your computer

On Windows, use PowerShell.

~~~powershell
python -B -m repohealth
python -B -m repohealth --format json --disk-path 'C:\'
~~~

On macOS, use Terminal.

~~~bash
python3 -B -m repohealth
python3 -B -m repohealth --format json --disk-path "$HOME"
~~~

`--disk-path` accepts an existing file or folder. It defaults to the current directory. Unavailable values are reported as `unknown`. RAM and disk values in JSON are in bytes. On Windows, NVIDIA VRAM is reported per card in MiB. The CUDA version supported by the NVIDIA driver and the installed CUDA Toolkit version are recorded separately. On macOS, available RAM is an estimate and Apple silicon unified memory is reported as system RAM.

## Inspect a repository

Create a virtual environment for RepoHealth and install its inspection dependencies. Pass a local project folder or the homepage URL of a public GitHub repository. Use `--format json` for structured output and `--python` to check a specific Python interpreter.

### Windows

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-inspect.txt
.\.venv\Scripts\python.exe -B -m repohealth inspect 'D:\path\to\project'
.\.venv\Scripts\python.exe -B -m repohealth inspect 'https://github.com/openai/whisper' --format json
~~~

### macOS

~~~bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-inspect.txt
.venv/bin/python -B -m repohealth inspect '/path/to/project'
.venv/bin/python -B -m repohealth inspect 'https://github.com/openai/whisper' --format json
~~~

RepoHealth reads Python requirements and direct dependencies from files such as `pyproject.toml` and `requirements.txt`. It supports applicable dependency markers and repository-relative requirement and constraint files. It also checks clearly stated hardware requirements and can report CPU, GPU, or standalone options documented by the project.

| Report status | Meaning |
| --- | --- |
| `blocked` | At least one confirmed requirement is unmet. |
| `needs_verification` | A requirement, installation method, or platform detail still needs checking. |
| `checks_passed` | The Python, hardware, and direct dependency checks covered by the report passed. |

Read the files and line numbers in the report for context. A report can contain blockers and still exit with code `0`. Command errors such as an invalid path use code `2`.

## Run or build the desktop app

After installing `requirements-inspect.txt`, use `.\.venv\Scripts\python.exe desktop_entry.py` on Windows or `.venv/bin/python desktop_entry.py` on macOS to open the desktop app from source.

### Windows

In PowerShell, use the virtual environment created above to build `dist\RepoHealth.exe`.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
New-Item -ItemType Directory -Force -Path build | Out-Null
$manifest = (Resolve-Path -LiteralPath desktop.manifest).Path
.\.venv\Scripts\python.exe -m PyInstaller --onefile --windowed --manifest $manifest --name RepoHealth --specpath build --workpath build\work --distpath dist desktop_entry.py
~~~

### macOS

1. Install Python 3 with Tk support if needed. [Python installers for macOS](https://www.python.org/downloads/macos/)
2. Double-click `Build-RepoHealth-Mac.command`, or run `bash Build-RepoHealth-Mac.command` in Terminal. The build downloads its dependencies.
3. Open `dist-mac/RepoHealth.app`. The app is built for the architecture of the Python interpreter used to package it.

## Run tests

Install `requirements-dev.txt` and run `python -B -m pytest -q` with the Windows test environment's Python. On macOS, run `python -m pytest -q tests/test_macos.py tests/test_system_tools.py tests/test_next_steps.py` with the test environment activated, as the release build does.
