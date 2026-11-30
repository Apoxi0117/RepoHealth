"""Read-only desktop hardware probes."""

import ctypes
import os
import platform
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from ctypes import wintypes
from pathlib import Path

UNKNOWN = "unknown"


class MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("load", wintypes.DWORD),
        ("total_phys", ctypes.c_uint64),
        ("avail_phys", ctypes.c_uint64),
        ("total_page_file", ctypes.c_uint64),
        ("avail_page_file", ctypes.c_uint64),
        ("total_virtual", ctypes.c_uint64),
        ("avail_virtual", ctypes.c_uint64),
        ("avail_extended_virtual", ctypes.c_uint64),
    ]


class DisplayDevice(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("device_name", ctypes.c_wchar * 32),
        ("description", ctypes.c_wchar * 128),
        ("flags", wintypes.DWORD),
        ("device_id", ctypes.c_wchar * 128),
        ("device_key", ctypes.c_wchar * 128),
    ]


class WindowsVersion(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("major", wintypes.DWORD),
        ("minor", wintypes.DWORD),
        ("build", wintypes.DWORD),
        ("platform", wintypes.DWORD),
        ("service_pack", ctypes.c_wchar * 128),
        ("service_pack_major", wintypes.WORD),
        ("service_pack_minor", wintypes.WORD),
        ("suite_mask", wintypes.WORD),
        ("product_type", wintypes.BYTE),
        ("reserved", wintypes.BYTE),
    ]


def detect_display_adapters():
    if sys.platform != "win32":
        return UNKNOWN
    enumerate_device = ctypes.windll.user32.EnumDisplayDevicesW
    enumerate_device.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DisplayDevice), wintypes.DWORD,
    ]
    enumerate_device.restype = wintypes.BOOL
    adapters = []
    index = 0
    device = DisplayDevice()
    device.size = ctypes.sizeof(device)
    while enumerate_device(None, index, ctypes.byref(device), 0):
        name = device.description.strip()
        if name and name not in adapters and not device.flags & 0x8:  # Mirroring driver.
            adapters.append(name)
        index += 1
    return adapters or UNKNOWN


def windows_release(major, minor, build, product_type):
    if (major, minor) != (10, 0) or product_type != 1 or build < 10240:
        return UNKNOWN
    return "Windows 11" if build >= 22000 else "Windows 10"


def detect_windows_version():
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
        ) as key:
            major = winreg.QueryValueEx(key, "CurrentMajorVersionNumber")[0]
            minor = winreg.QueryValueEx(key, "CurrentMinorVersionNumber")[0]
            # CurrentBuildNumber and ProductName can be overridden by compatibility settings.
            build = int(winreg.QueryValueEx(key, "CurrentBuild")[0])
            installation = winreg.QueryValueEx(key, "InstallationType")[0]
        if isinstance(major, int) and isinstance(minor, int) and build > 0:
            return {
                "name": windows_release(major, minor, build, 1 if installation == "Client" else None),
                "build": build,
            }
    except (OSError, TypeError, ValueError):
        pass

    # Compatibility mode can affect both GetVersionEx and RtlGetVersion.
    version = WindowsVersion()
    version.size = ctypes.sizeof(version)
    try:
        query = ctypes.windll.ntdll.RtlGetVersion
        query.argtypes = [ctypes.POINTER(WindowsVersion)]
        query.restype = ctypes.c_long
        if query(ctypes.byref(version)) == 0 and version.build > 0:
            return {
                "name": windows_release(version.major, version.minor, version.build, version.product_type),
                "build": version.build,
            }
    except (AttributeError, OSError):
        pass
    return {"name": UNKNOWN, "build": UNKNOWN}


def detect_cpu():
    import winreg

    model = UNKNOWN
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            model = value.strip() or UNKNOWN
    except OSError:
        pass

    active_count = ctypes.windll.kernel32.GetActiveProcessorCount
    active_count.argtypes = [wintypes.WORD]
    active_count.restype = wintypes.DWORD
    return {"model": model, "logical_cores": active_count(0xFFFF) or UNKNOWN}


def detect_ram():
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    memory_status = ctypes.windll.kernel32.GlobalMemoryStatusEx
    memory_status.argtypes = [ctypes.POINTER(MemoryStatus)]
    memory_status.restype = wintypes.BOOL
    if memory_status(ctypes.byref(status)):
        return {"total_bytes": status.total_phys, "available_bytes": status.avail_phys}
    return {"total_bytes": UNKNOWN, "available_bytes": UNKNOWN}


def is_local_drive(path):
    if not re.fullmatch(r"[A-Za-z]:", path.drive):
        return False
    drive_type = ctypes.windll.kernel32.GetDriveTypeW
    drive_type.argtypes = [wintypes.LPCWSTR]
    drive_type.restype = wintypes.UINT
    # Removable, fixed, optical or RAM disk.
    return drive_type(path.anchor) in (2, 3, 5, 6)


def detect_disk(path):
    disk = {"path": str(path), "free_bytes": UNKNOWN}
    try:
        absolute = Path(os.path.abspath(path))
        if not is_local_drive(absolute):
            return disk
        resolved = absolute.resolve(strict=True)
        if is_local_drive(resolved):
            disk["path"] = str(resolved)
            directory = resolved if resolved.is_dir() else resolved.parent
            disk["free_bytes"] = shutil.disk_usage(directory).free
    except (OSError, ValueError, RuntimeError):
        pass
    return disk


def find_tool(name):
    directories = []
    if name == "nvidia-smi.exe":
        for var, subdir in (
            ("SystemRoot", "System32"),
            ("ProgramW6432", r"NVIDIA Corporation\NVSMI"),
            ("ProgramFiles", r"NVIDIA Corporation\NVSMI"),
        ):
            if os.environ.get(var):
                directories.append(Path(os.environ[var]) / subdir)
    elif name == "py.exe" and os.environ.get("SystemRoot"):
        directories.append(Path(os.environ["SystemRoot"]))
    elif name == "nvcc.exe" and os.environ.get("CUDA_PATH"):
        directories.append(Path(os.environ["CUDA_PATH"]) / "bin")
    elif name == "docker.exe" and os.environ.get("ProgramFiles"):
        directories.append(Path(os.environ["ProgramFiles"]) / "Docker" / "Docker" / "resources" / "bin")
    directories.extend(Path(entry.strip('"')) for entry in os.get_exec_path() if entry)

    for directory in directories:
        if not directory.is_absolute():
            continue
        if name == "python.exe" and directory.name.casefold() == "windowsapps":
            continue
        if sys.platform == "win32" and not is_local_drive(directory):
            continue
        candidate = directory / name
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def run_tool(name, *args, timeout=5):
    executable = find_tool(name)
    if executable is None:
        return None
    return run_executable(executable, *args, timeout=timeout)


def run_executable(executable, *args, timeout=5, env=None):
    if executable.parent.name.lower() == "windowsapps":
        return None
    try:
        result = subprocess.run(
            [str(executable), *args],
            cwd=executable.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.returncode, result.stdout or result.stderr


def parse_nvidia(output):
    nvidia = {"gpus": UNKNOWN, "driver_cuda_version": UNKNOWN}
    try:
        root = ET.fromstring(output)
    except (ET.ParseError, LookupError, ValueError):
        return nvidia
    if root.tag != "nvidia_smi_log":
        return nvidia

    for field in ("cuda_umd_version", "cuda_version"):
        version = root.findtext(field, "").strip()
        if re.fullmatch(r"\d+\.\d+(?:\.\d+)?", version):
            nvidia["driver_cuda_version"] = version
            break

    cards = []
    for gpu in root.findall("gpu"):
        total = gpu.findtext("fb_memory_usage/total", "").strip()
        vram = re.fullmatch(r"([0-9]+)\s+MiB", total)
        cards.append({
            "name": gpu.findtext("product_name", "").strip() or UNKNOWN,
            "vram_total_mib": int(vram[1]) if vram else UNKNOWN,
        })
    attached = root.findtext("attached_gpus", "").strip()
    if cards or attached == "0":
        nvidia["gpus"] = cards
    if cards and re.fullmatch(r"[0-9]{1,8}", attached) and len(cards) != int(attached):
        nvidia["gpus_complete"] = False
    return nvidia


def detect_nvidia():
    result = run_tool("nvidia-smi.exe", "-q", "-x")
    if result is not None:
        code, output = result
        if output.strip().lower() == b"no devices were found":
            return {"gpus": [], "driver_cuda_version": UNKNOWN}
        if code == 0:
            return parse_nvidia(output)
    return {"gpus": UNKNOWN, "driver_cuda_version": UNKNOWN}


def detect_toolkit():
    result = run_tool("nvcc.exe", "--version")
    if result is not None and result[0] == 0:
        version = re.search(rb"\brelease\s+([0-9]+\.[0-9]+)\b", result[1])
        if version:
            return version[1].decode("ascii")
    return UNKNOWN


def detect_hardware(disk_path=Path(".")):
    """Return a JSON-ready snapshot. Unavailable readings use 'unknown'."""
    if sys.platform == "darwin":
        from .macos import detect_macos

        return detect_macos(disk_path)
    if sys.platform != "win32":
        raise NotImplementedError("Hardware detection requires Windows or macOS.")
    return {
        "os": detect_windows_version(),
        "cpu": detect_cpu(),
        "ram": detect_ram(),
        "disk": detect_disk(disk_path),
        "graphics_adapters": detect_display_adapters(),
        "nvidia": detect_nvidia(),
        "cuda_toolkit_version": detect_toolkit(),
        "python_version": platform.python_version(),
    }
