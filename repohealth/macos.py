"""Read macOS hardware and find already installed local tools."""

import json
import os
import platform
import re
import shutil
from pathlib import Path

from .hardware import UNKNOWN, run_executable

TOOL_DIRS = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/opt/local/bin"))
APPLE_PYTHON_STUB = Path("/usr/bin/python3")


def command_directories():
    directories = [Path(value) for value in os.get_exec_path() if value]
    return [directory for directory in dict.fromkeys([*directories, *TOOL_DIRS]) if directory.is_absolute()]


def find_command(name):
    for directory in command_directories():
        executable = directory / name
        if executable != APPLE_PYTHON_STUB and executable.is_file() and os.access(executable, os.X_OK):
            return executable
    return None


def python_locations():
    """Include installations visible to Finder even if a shell PATH is absent."""
    on_path = find_command("python3")
    if on_path:
        try:
            path = on_path.resolve()
        except (OSError, RuntimeError):
            path = on_path
        apple_tools = "CommandLineTools" in path.parts or any(part.endswith("Xcode.app") for part in path.parts)
        yield on_path, "Apple 命令行工具自带的 Python" if apple_tools else "系统路径中的 Python"
    versions = Path("/Library/Frameworks/Python.framework/Versions")
    choices = sorted(
        (folder for folder in versions.glob("*") if re.fullmatch(r"\d+\.\d+", folder.name)),
        key=lambda folder: tuple(map(int, folder.name.split("."))), reverse=True,
    )
    for folder in choices:
        yield folder / "bin" / "python3", f"Python {folder.name}"
    for directory in TOOL_DIRS:
        yield directory / "python3", "已安装的 Python"
    yield Path("/Library/Developer/CommandLineTools/usr/bin/python3"), "Apple 命令行工具自带的 Python"


def command_output(executable, *args, timeout=5):
    result = run_executable(Path(executable), *args, timeout=timeout)
    return result[1].decode("utf-8", errors="replace").strip() if result and result[0] == 0 else ""


def sysctl(key):
    return command_output("/usr/sbin/sysctl", "-n", key)


def number(value):
    return int(value) if value.isascii() and value.isdigit() else UNKNOWN


def native_arch():
    if platform.machine() == "arm64" or sysctl("hw.optional.arm64") == "1":
        return "arm64"
    return "x86_64" if platform.machine() == "x86_64" else UNKNOWN


def available_memory(output, total):
    page_size = re.search(r"page size of (\d+) bytes", output, re.I)
    pages = {
        label.lower(): int(value)
        for label, value in re.findall(r"^(Pages free|Pages inactive):\s*(\d+)\.?\s*$", output, re.I | re.M)
    }
    if not page_size or len(pages) < 2:
        return UNKNOWN
    estimate = int(page_size[1]) * sum(pages.values())
    return min(estimate, total) if total != UNKNOWN else estimate


def profile(*types):
    try:
        data = json.loads(command_output("/usr/sbin/system_profiler", "-json", *types, timeout=12))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def graphics_from_profile(data):
    names = []
    for card in data.get("SPDisplaysDataType", []):
        name = card.get("sppci_model") or card.get("_name")
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return list(dict.fromkeys(names)) or UNKNOWN


def detect_macos(disk_path):
    mac_version = platform.mac_ver()[0]
    model = sysctl("machdep.cpu.brand_string")
    types = ("SPDisplaysDataType",) if model else ("SPDisplaysDataType", "SPHardwareDataType")
    data = profile(*types)
    if not model:
        machine = next(iter(data.get("SPHardwareDataType", [])), {})
        model = machine.get("chip_type") or machine.get("cpu_type") or UNKNOWN
    total = number(sysctl("hw.memsize"))
    disk = {"path": str(disk_path), "free_bytes": UNKNOWN}
    try:
        resolved = Path(disk_path).resolve(strict=True)
        disk = {"path": str(resolved), "free_bytes": shutil.disk_usage(resolved).free}
    except (OSError, RuntimeError, ValueError):
        pass
    return {
        "os": {
            "name": f"macOS {mac_version}" if mac_version else "macOS",
            "build": command_output("/usr/bin/sw_vers", "-buildVersion") or UNKNOWN,
            "architecture": native_arch(),
        },
        "cpu": {"model": model, "logical_cores": number(sysctl("hw.logicalcpu"))},
        "ram": {"total_bytes": total, "available_bytes": available_memory(command_output("/usr/bin/vm_stat"), total)},
        "disk": disk,
        "graphics_adapters": graphics_from_profile(data),
        "nvidia": {"gpus": UNKNOWN, "driver_cuda_version": UNKNOWN},
        "cuda_toolkit_version": UNKNOWN,
        "python_version": platform.python_version(),
    }
