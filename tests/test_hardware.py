import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from repohealth import hardware
from repohealth.__main__ import main


@pytest.mark.parametrize(
    "major, minor, build, product_type, expected",
    [
        (10, 0, 19045, 1, "Windows 10"),
        (10, 0, 22000, 1, "Windows 11"),
        (10, 0, 26200, 1, "Windows 11"),
        (10, 0, 9200, 1, "unknown"),
        (10, 0, 26100, 3, "unknown"),
        (6, 3, 9600, 1, "unknown"),
    ],
)
def test_windows_release(major, minor, build, product_type, expected):
    assert hardware.windows_release(major, minor, build, product_type) == expected


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_windows_version_uses_current_build_not_compatibility_alias(monkeypatch):
    import winreg
    from contextlib import nullcontext

    values = {
        "CurrentMajorVersionNumber": 10, "CurrentMinorVersionNumber": 0,
        "CurrentBuild": "26200", "CurrentBuildNumber": "9200", "InstallationType": "Client",
    }
    monkeypatch.setattr(winreg, "OpenKey", lambda *args: nullcontext(object()))
    monkeypatch.setattr(winreg, "QueryValueEx", lambda key, name: (values[name], None))
    assert hardware.detect_windows_version() == {"name": "Windows 11", "build": 26200}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows executable search")
def test_python_path_search_skips_store_alias_without_hiding_later_install(tmp_path, monkeypatch):
    alias = tmp_path / "WindowsApps"
    native = tmp_path / "Python"
    for directory in (alias, native):
        directory.mkdir()
        (directory / "python.exe").touch()
    monkeypatch.setattr(hardware.os, "get_exec_path", lambda: [str(alias), str(native)])
    assert hardware.find_tool("python.exe") == native / "python.exe"


def test_nvidia_xml_keeps_each_card_and_uses_only_framebuffer():
    xml = b"""<?xml version="1.0"?>
    <!DOCTYPE nvidia_smi_log SYSTEM "nvsmi_device_v12.dtd">
    <nvidia_smi_log>
        <cuda_version>12.7</cuda_version>
        <cuda_umd_version>12.8</cuda_umd_version>
        <attached_gpus>3</attached_gpus>
        <gpu><product_name>NVIDIA A &amp; B</product_name>
             <fb_memory_usage><total>8192 MiB</total></fb_memory_usage></gpu>
        <gpu><product_name>NVIDIA C</product_name>
             <fb_memory_usage><total>24576 MiB</total></fb_memory_usage></gpu>
        <gpu><product_name>NVIDIA D</product_name>
             <fb_memory_usage><total>N/A</total></fb_memory_usage>
             <bar1_memory_usage><total>256 MiB</total></bar1_memory_usage>
             <shared_memory_usage><total>4096 MiB</total></shared_memory_usage></gpu>
    </nvidia_smi_log>"""
    assert hardware.parse_nvidia(xml) == {
        "driver_cuda_version": "12.8",
        "gpus": [
            {"name": "NVIDIA A & B", "vram_total_mib": 8192},
            {"name": "NVIDIA C", "vram_total_mib": 24576},
            {"name": "NVIDIA D", "vram_total_mib": "unknown"},
        ],
    }


@pytest.mark.parametrize("result", [
    (0, b"No devices were found\r\n"),
    (6, b"No devices were found\r\n"),
    (0, b"<nvidia_smi_log><attached_gpus>0</attached_gpus></nvidia_smi_log>"),
])
def test_nvidia_confirms_no_devices(monkeypatch, result):
    monkeypatch.setattr(hardware, "run_tool", lambda *args: result)
    assert hardware.detect_nvidia() == {"gpus": [], "driver_cuda_version": "unknown"}


@pytest.mark.parametrize("result", [
    None,
    (9, b"NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver."),
    (0, b"unrecognized output"),
    (0, b"<nvidia_smi_log/>"),
])
def test_nvidia_missing_or_failed_is_unknown(monkeypatch, result):
    monkeypatch.setattr(hardware, "run_tool", lambda *args: result)
    assert hardware.detect_nvidia() == {
        "gpus": "unknown",
        "driver_cuda_version": "unknown",
    }


def test_driver_cuda_can_be_known_without_toolkit(monkeypatch):
    def probe(executable, *args):
        if executable == "nvidia-smi.exe":
            assert args == ("-q", "-x")
            return 0, b"<nvidia_smi_log><cuda_version>12.7</cuda_version></nvidia_smi_log>"
        assert (executable, args) == ("nvcc.exe", ("--version",))
        return None

    monkeypatch.setattr(hardware, "run_tool", probe)
    assert hardware.detect_nvidia()["driver_cuda_version"] == "12.7"
    assert hardware.detect_toolkit() == "unknown"


@pytest.mark.parametrize("result, expected", [
    ((0, b"Cuda compilation tools, release 12.4, V12.4.131\r\n"), "12.4"),
    ((0, b"Cuda compilation tools, release N/A"), "unknown"),
    ((1, b"Cuda compilation tools, release 12.4"), "unknown"),
    (None, "unknown"),
])
def test_toolkit_version(monkeypatch, result, expected):
    monkeypatch.setattr(hardware, "run_tool", lambda *args: result)
    assert hardware.detect_toolkit() == expected


@pytest.mark.parametrize("error", [OSError("access denied"), subprocess.TimeoutExpired("nvcc", 5)])
def test_command_errors_return_unknown(monkeypatch, tmp_path, error):
    monkeypatch.setattr(hardware, "find_tool", lambda name: tmp_path / name)

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(hardware.subprocess, "run", fail)
    assert hardware.detect_toolkit() == "unknown"
    assert hardware.detect_nvidia()["gpus"] == "unknown"


def test_tool_lookup_ignores_implicit_current_directory(monkeypatch, tmp_path):
    (tmp_path / "nvcc.exe").touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("CUDA_PATH", raising=False)
    assert hardware.find_tool("nvcc.exe") is None
    monkeypatch.setenv("PATH", str(tmp_path))
    assert hardware.find_tool("nvcc.exe") == tmp_path / "nvcc.exe"


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows disk APIs")
def test_disk_uses_selected_path_and_handles_unavailable_paths(monkeypatch, tmp_path):
    def disk_usage(path):
        assert path == tmp_path.resolve()
        return SimpleNamespace(free=12)

    monkeypatch.setattr(hardware.shutil, "disk_usage", disk_usage)
    assert hardware.detect_disk(tmp_path) == {"path": str(tmp_path.resolve()), "free_bytes": 12}
    assert hardware.detect_disk(tmp_path / "missing")["free_bytes"] == "unknown"
    assert hardware.detect_disk(Path(r"\\example.invalid\share"))["free_bytes"] == "unknown"


@pytest.mark.skipif(sys.platform != "win32", reason="CLI supports Windows")
def test_cli_outputs_json_and_report(monkeypatch, capsys):
    from repohealth import __main__ as cli

    snapshot = {
        "os": {"name": "Windows 11", "build": 26200},
        "cpu": {"model": "Example CPU", "logical_cores": 8},
        "ram": {"total_bytes": 16 * 2**30, "available_bytes": 8 * 2**30},
        "disk": {"path": ".", "free_bytes": "unknown"},
        "nvidia": {"gpus": [{"name": "Example GPU", "vram_total_mib": 8192}],
                   "driver_cuda_version": "12.8"},
        "cuda_toolkit_version": "12.4",
        "python_version": "3.8.5",
    }
    paths = []

    def detect(disk_path):
        paths.append(disk_path)
        return snapshot

    monkeypatch.setattr(cli, "detect_hardware", detect)
    assert main(["--format", "json", "--disk-path", "example"]) == 0
    assert json.loads(capsys.readouterr().out) == snapshot
    assert paths == [Path("example")]
    assert main([]) == 0
    report = capsys.readouterr().out
    assert "Example GPU" in report and "8192 MiB" in report
    assert "Driver-supported CUDA: 12.8" in report
    assert "CUDA Toolkit: 12.4" in report
    assert "Disk (.) free: unknown" in report
