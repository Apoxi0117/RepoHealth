"""Inspect a local folder or public GitHub project against the computer's Python."""

import json
import locale
import os
import re
import sys
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from tempfile import TemporaryDirectory

from packaging.utils import canonicalize_name

from . import macos
from .github import stage_repository
from .hardware import UNKNOWN, detect_hardware, find_tool, is_local_drive, run_executable, run_tool
from .inspection import inspect_repository
from .run_plan import plan_status, system_tool_blockers
from .system_tools import check_ffmpeg

# Isolated mode avoids importing project packages or running Python site startup files.
PYTHON_PROBE = r"""
import json
import os
import platform
import site
import sys
from pathlib import Path
try:
    from importlib import metadata
except ImportError:
    metadata = None

executable = Path(sys.executable)
root = executable.parent
if root.name.lower() in ('scripts', 'bin'):
    root = root.parent
venv = root / 'pyvenv.cfg'
try:
    configured = venv.read_text(encoding='utf-8') if venv.is_file() else None
except OSError:
    configured = ''
locations = site.getsitepackages([str(root)]) if configured is not None else []
include_system = configured is None or any(
    line.replace(' ', '').lower() == 'include-system-site-packages=true'
    for line in configured.splitlines()
)
if include_system:
    locations.append(site.getusersitepackages())
    locations.extend(site.getsitepackages([sys.base_prefix]))
packages = None
if metadata is not None:
    packages = []
    for dist in metadata.distributions(path=[p for p in locations if os.path.isdir(p)]):
        try:
            name = dist.metadata['Name']
            version = dist.version
            if name and version:
                packages.append([name, version])
        except (OSError, UnicodeError, ValueError):
            continue
implementation = sys.implementation.version
implementation_version = '{}.{}.{}'.format(*implementation[:3])
if implementation.releaselevel != 'final':
    implementation_version += '{}{}'.format(implementation.releaselevel[0], implementation.serial)
print(json.dumps({
    'version': platform.python_version(),
    'executable': str(executable),
    'environment_root': str(root),
    'isolated': configured is not None or (root / 'conda-meta').is_dir(),
    'packages': packages,
    'markers': {
        'implementation_name': sys.implementation.name,
        'implementation_version': implementation_version,
        'platform_python_implementation': platform.python_implementation(),
        'platform_machine': platform.machine(),
    },
}))
"""


def local_python(path):
    try:
        path = Path(path)
        if not path.is_absolute():
            return None
        windows = sys.platform == "win32"
        if windows and (not is_local_drive(path) or path.parent.name.lower() == "windowsapps"):
            return None
        if not windows and (sys.platform != "darwin" or path == macos.APPLE_PYTHON_STUB):
            return None
        pattern = r"python(?:[0-9]+(?:\.[0-9]+)*)?" + (r"\.exe" if windows else "")
        if not re.fullmatch(pattern, path.name, re.I):
            return None
        resolved = path.resolve(strict=True)
        if (not windows or is_local_drive(resolved)) and resolved.is_file() and os.access(path, os.X_OK):
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def launcher_pythons(output):
    try:
        text = output.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = output.decode(locale.getpreferredencoding(False), errors="replace")
    for line in text.splitlines():
        candidate = re.search(r'([A-Za-z]:[\\/].*?\.exe)"?\s*$', line, re.I)
        if candidate:
            tag = line[:candidate.start()].strip().strip('"').strip()
            yield candidate[1], tag.replace("*", "").strip(), "*" in tag


def available_pythons(project=None):
    """List environments by path without running project interpreters."""
    if sys.platform not in {"win32", "darwin"}:
        return []
    windows = sys.platform == "win32"
    binary = Path("Scripts/python.exe" if windows else "bin/python3")
    choices = {}

    def add(path, label, default=False, project_local=False):
        candidate = local_python(path)
        if candidate:
            choices.setdefault(candidate, {
                "path": str(candidate), "label": label, "default": default, "project": project_local,
            })

    if project:
        root = Path(project)
        if root.is_absolute() and (not windows or is_local_drive(root)):
            for name in (".venv", "venv"):
                folder = root / name
                if (folder / "pyvenv.cfg").is_file():
                    add(folder / binary, f"项目环境 {name}", project_local=True)
    active = os.environ.get("VIRTUAL_ENV")
    if active:
        add(Path(active) / binary, "当前虚拟环境", True)
    if not windows:
        for path, label in macos.python_locations():
            add(path, label)
        return list(choices.values())
    result = run_tool("py.exe", "-0p")
    if result and result[0] == 0:
        for path, tag, default in launcher_pythons(result[1]):
            label = f"Python {tag.lstrip('-')}" if tag else "已安装的 Python"
            add(path, label, default)
    on_path = find_tool("python.exe")
    if on_path:
        add(on_path, "系统路径中的 Python")
    return list(choices.values())


def read_python(candidate):
    result = run_executable(candidate, "-I", "-S", "-c", PYTHON_PROBE, timeout=8)
    if not result or result[0] != 0:
        return None
    try:
        data = json.loads(result[1])
        if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[a-z]+\d+)?", data["version"]):
            return data
    except (KeyError, ValueError, TypeError):
        pass
    return None


def inspect_python(preferred=None):
    if preferred:
        selected = local_python(preferred)
        data = read_python(selected) if selected else None
        if data is None:
            raise ValueError("无法读取选中的 Python。请选择其他环境，或切回自动识别。")
    else:
        candidates = sorted(available_pythons(), key=lambda item: not item["default"])
        data = None
        for item in candidates:
            data = read_python(Path(item["path"]))
            if data is not None:
                break

    installed = None
    if data is not None and data["packages"] is not None:
        installed = {}
        for package, number in data["packages"]:
            installed.setdefault(canonicalize_name(package), number)

    def distribution_version(package):
        if installed is None:
            raise OSError("The Python installation metadata could not be inspected.")
        key = canonicalize_name(package)
        if key not in installed:
            raise PackageNotFoundError(package)
        return installed[key]

    environment = {
        "version": data["version"] if data else UNKNOWN,
        "executable": data["executable"] if data else UNKNOWN,
        "root": data["environment_root"] if data else UNKNOWN,
        "selection": "selected" if preferred else "automatic",
        "packages_checked": installed is not None,
        "isolated": bool(data and data.get("isolated")),
        "platform": "macos" if sys.platform == "darwin" else "windows",
        "solution_home": str(Path.home() / "Library" / "Application Support") if sys.platform == "darwin"
        else os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")),
    }
    return environment, distribution_version, data["markers"] if data else {}


def inspect_target(target, *, remote=False, python_executable=None):
    if sys.platform not in {"win32", "darwin"}:
        raise ValueError("The desktop version requires Windows or macOS.")
    environment, distribution_version, markers = inspect_python(python_executable)
    python_version = environment["version"]
    if remote:
        with TemporaryDirectory(prefix="repohealth-github-") as directory:
            path = Path(directory)
            github = stage_repository(target, path)
            results = inspect_repository(path, python_version, distribution_version, markers)
        results["github"] = github
        results["repository"] = github["name"]
    else:
        results = inspect_repository(Path(target), python_version, distribution_version, markers)
    disk_path = Path.home() if remote else Path(target)
    hardware = detect_hardware(disk_path)
    hardware["python_version"] = python_version
    results["computer"] = hardware
    results["environment"] = environment
    if sys.platform == "darwin":
        brew = macos.find_command("brew")
        results["utilities"] = {"brew": str(brew) if brew else None}
    else:
        results["utilities"] = {"winget": bool(find_tool("winget.exe"))}
    return results


def recheck_ffmpeg(report):
    checks = report["system_tools"]
    previous = next((check for check in checks if check["command"] == "ffmpeg"), None)
    if previous is None:
        return report
    current = {key: previous[key] for key in ("source", "line", "kind", "command")}
    current.update(check_ffmpeg())
    checks = [current if check is previous else check for check in checks]
    options = []
    for option in report["run_plan"]["options"]:
        if option["kind"] == "default":
            blockers = [finding for finding in option["blockers"] if finding["kind"] != "system_tool"]
            blockers.extend(system_tool_blockers(checks))
            option = dict(option, blockers=blockers, status=plan_status(blockers, option["pending"]))
        options.append(option)
    return dict(report, system_tools=checks, run_plan=dict(report["run_plan"], options=options))
