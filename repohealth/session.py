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
from .github import stage_python_scripts, stage_repository
from .hardware import UNKNOWN, detect_hardware, find_tool, is_local_drive, run_executable, run_tool
from .inspection import inspect_repository, repository_directory
from .installer import READY, prepared_python, prepared_root
from .manifests import read_manifest
from .run_plan import first_runnable_option, plan_status, system_tool_findings, tools_for_option
from .solutions import environment_label, solution_python, windows_path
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
    'base_executable': sys._base_executable or str(executable),
    'environment_root': str(root),
    'isolated': configured is not None or (root / 'conda-meta').is_dir(),
    'packages': packages,
    'markers': {
        'implementation_name': sys.implementation.name,
        'implementation_version': implementation_version,
        'os_name': os.name,
        'platform_release': platform.release(),
        'platform_system': platform.system(),
        'platform_version': platform.version(),
        'sys_platform': sys.platform,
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


def solution_home():
    if sys.platform == "darwin":
        return str(Path.home() / "Library" / "Application Support")
    return os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")


def managed_pythons(repository, base_choices):
    """Find environments created by our install commands for this project."""
    if not repository:
        return []
    home = solution_home()
    prepared = []
    for base in base_choices:
        root = prepared_root(repository, base["path"], home)
        if root is None:
            continue
        try:
            if root.resolve() != root:
                continue
            for folder in root.glob("venv-*"):
                if folder.resolve() != folder:
                    continue
                ready, _ = read_manifest(folder, READY)
                config, _ = read_manifest(folder, "pyvenv.cfg")
                candidate = local_python(prepared_python(folder)) if ready is not None and config is not None else None
                if candidate:
                    prepared.append((folder.stat().st_mtime, {
                        "path": str(candidate), "label": "已准备的项目环境", "default": False, "project": True,
                    }))
        except (OSError, RuntimeError):
            continue
    prepared = [choice for _, choice in sorted(prepared, key=lambda item: item[0], reverse=True)]
    if sys.platform != "win32":
        return prepared
    root = windows_path(home)
    if root is None:
        return prepared
    root = Path(root) / "RepoHealth" / "Environments"
    try:
        resolved_root = root.resolve()
    except (OSError, RuntimeError):
        return prepared
    choices = {}

    def add(executable):
        if executable is None:
            return
        path = Path(executable)
        folder = path.parent.parent
        try:
            # Skip folder or Scripts junctions that point outside the managed layout.
            resolved_folder = folder.resolve()
            if resolved_folder != resolved_root / folder.name or path.parent.resolve() != resolved_folder / "Scripts":
                return
        except (OSError, RuntimeError):
            return
        candidate = local_python(path)
        if candidate:
            config, _ = read_manifest(folder, "pyvenv.cfg")
            if config is not None:
                choices.setdefault(candidate, {
                    "path": str(candidate), "label": "已复用上次准备的项目环境",
                    "default": False, "project": True,
                })

    for base in base_choices:
        add(solution_python(repository, base["path"], home))

    # An older environment may have been created from a manually browsed Python.
    try:
        folders = sorted(root.glob(f"{environment_label(repository)}-??????????"))
    except OSError:
        folders = ()
    for folder in folders:
        if folder / "Scripts" / "python.exe" in choices:
            continue
        try:
            if folder.resolve() != resolved_root / folder.name:
                continue
            config, _ = read_manifest(folder, "pyvenv.cfg")
            values = dict(
                (key.strip().casefold(), value.strip())
                for line in (config or b"").decode("utf-8-sig").splitlines()
                for key, separator, value in (line.partition("="),) if separator
            )
        except (OSError, RuntimeError, UnicodeDecodeError):
            continue
        base_home = windows_path(values.get("home"))
        bases = [values.get("executable"), str(base_home / "python.exe") if base_home else None]
        for base in bases:
            expected = solution_python(repository, base, home)
            if expected and Path(expected).parent.parent == folder:
                add(expected)
                break
    return prepared + list(choices.values())


def read_python(candidate):
    result = run_executable(candidate, "-I", "-S", "-c", PYTHON_PROBE, timeout=8)
    if not result or result[0] != 0:
        return None
    try:
        data = json.loads(result[1])
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[a-z]+\d+)?", data["version"]):
            return None
        if not all(isinstance(data[key], str) and data[key] for key in ("executable", "environment_root")):
            return None
        if not isinstance(data["markers"], dict):
            return None
        packages = data["packages"]
        if packages is not None and (
            not isinstance(packages, list) or not all(
                isinstance(entry, list) and len(entry) == 2
                and all(isinstance(value, str) and value for value in entry) for entry in packages
            )
        ):
            # Retain version evidence even when the package inventory is unusable.
            data["packages"] = None
        return data
    except (KeyError, ValueError, TypeError):
        pass
    return None


def inspect_python(preferred=None, *, repository=None):
    selection_source = "explicit" if preferred else "unavailable"
    if preferred:
        selected = local_python(preferred)
        data = read_python(selected) if selected else None
        if data is None:
            raise ValueError("无法读取选中的 Python。请选择其他环境，或切回自动识别。")
    else:
        candidates = sorted(available_pythons(), key=lambda item: not item["default"])
        active = os.environ.get("VIRTUAL_ENV")
        active_binary = prepared_python(Path(active)) if active else None
        if repository:
            active_choices = [item for item in candidates if Path(item["path"]) == active_binary]
            candidates = active_choices + managed_pythons(repository, candidates) + [
                item for item in candidates if Path(item["path"]) != active_binary
            ]
        data = None
        for item in candidates:
            data = read_python(Path(item["path"]))
            if data is not None:
                selection_source = item["label"]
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

    environment = python_environment(data, preferred, selection_source, installed is not None)
    return environment, distribution_version, data["markers"] if data else {}


def python_environment(data=None, preferred=None, selection_source="not_applicable", packages_checked=False):
    return {
        "version": data["version"] if data else UNKNOWN,
        "executable": data["executable"] if data else UNKNOWN,
        "base_executable": data.get("base_executable", data["executable"]) if data else UNKNOWN,
        "root": data["environment_root"] if data else UNKNOWN,
        "selection": "selected" if preferred else "automatic",
        "selection_source": selection_source,
        "packages_checked": packages_checked,
        "isolated": bool(data and data.get("isolated")),
        "platform": "macos" if sys.platform == "darwin" else "windows",
        "solution_home": solution_home(),
    }


def inspect_target(target, *, remote=False, python_executable=None):
    if sys.platform not in {"win32", "darwin"}:
        raise ValueError("The desktop version requires Windows or macOS.")
    if remote:
        with TemporaryDirectory(prefix="repohealth-github-") as directory:
            path = Path(directory)
            github = stage_repository(target, path)
            hardware = detect_hardware(Path.home())
            def inspect_snapshot():
                return inspect_repository(
                    path, file_status=github.get("file_status"), computer=hardware,
                    python_provider=lambda: inspect_python(python_executable, repository=github["name"]),
                )

            results = inspect_snapshot()
            if results["run_plan"]["options"][0]["kind"] == "unidentified":
                stage_python_scripts(github, path)
                results = inspect_snapshot()
        results["github"] = github
        results["repository"] = github["name"]
    else:
        path = repository_directory(target)
        hardware = detect_hardware(path)
        results = inspect_repository(
            path, computer=hardware, python_provider=lambda: inspect_python(python_executable, repository=str(path)),
        )
    environment = results.get("environment") or python_environment()
    hardware["python_version"] = environment["version"]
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
    if not any(check["command"] == "ffmpeg" for check in checks):
        return report
    current = check_ffmpeg()
    checks = [dict({key: value for key, value in check.items() if key not in {"version", "search_paths"}}, **current)
              if check["command"] == "ffmpeg" else check for check in checks]
    options = []
    for option in report["run_plan"]["options"]:
        applicable = tools_for_option(checks, option)
        if applicable:
            blockers = [finding for finding in option["blockers"] if finding["kind"] != "system_tool"]
            pending = [finding for finding in option["pending"] if finding["kind"] != "system_tool"]
            tool_blockers, tool_pending = system_tool_findings(applicable)
            blockers.extend(tool_blockers)
            pending.extend(tool_pending)
            option = dict(option, blockers=blockers, pending=pending, status=plan_status(blockers, pending))
        options.append(option)
    preferred = first_runnable_option(options, report["runtime_modes"]["unassigned_hardware"])
    plan = dict(report["run_plan"], options=options, first_to_try=preferred)
    return dict(report, system_tools=checks, run_plan=plan)
