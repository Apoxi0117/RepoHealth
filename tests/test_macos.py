from pathlib import Path

from repohealth import macos, portable
from repohealth.hardware import UNKNOWN
from repohealth.next_steps import next_steps


def test_mac_snapshot_does_not_report_unified_memory_as_vram(monkeypatch, tmp_path):
    def output(binary, *args, **kwargs):
        if binary.endswith("/sysctl"):
            return {
                "machdep.cpu.brand_string": "Apple M3",
                "hw.optional.arm64": "1",
                "hw.memsize": "17179869184",
                "hw.logicalcpu": "8",
            }[args[-1]]
        if binary.endswith("/system_profiler"):
            return '{"SPDisplaysDataType":[{"sppci_model":"Apple M3","spdisplays_vram":"16 GB"}]}'
        if binary.endswith("/vm_stat"):
            return "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 100.\nPages inactive: 200."
        return "24A335"

    monkeypatch.setattr(macos, "command_output", output)
    monkeypatch.setattr(macos.platform, "mac_ver", lambda: ("15.0", (), ""))
    snapshot = macos.detect_macos(tmp_path)
    assert snapshot["os"] == {"name": "macOS 15.0", "build": "24A335", "architecture": "arm64"}
    assert snapshot["cpu"] == {"model": "Apple M3", "logical_cores": 8}
    assert snapshot["ram"]["available_bytes"] == 300 * 16384
    assert snapshot["disk"]["path"] == str(Path(tmp_path).resolve())
    assert snapshot["graphics_adapters"] == ["Apple M3"]
    assert snapshot["nvidia"]["gpus"] == snapshot["cuda_toolkit_version"] == UNKNOWN
    assert macos.available_memory("", 17179869184) == UNKNOWN


def test_mac_solutions_use_terminal_and_a_separate_environment():
    steps = next_steps({
        "repository": "/Users/me/My Project",
        "python": {"status": "satisfied"},
        "environment": {
            "platform": "macos", "executable": "/opt/homebrew/bin/python3.13",
            "solution_home": "/Users/me/Library/Application Support",
        },
        "utilities": {"brew": "/opt/homebrew/bin/brew"},
        "run_plan": {"options": [{
            "kind": "default",
            "status": "blocked",
            "blockers": [
                {"kind": "system_tool", "source": "README.md", "line": 4},
                {"kind": "dependency", "missing_package": "numpy"},
            ],
            "pending": [],
            "dependency_source": {"status": "checked", "manifest": "requirements.txt"},
        }]},
    })
    assert steps[0]["command"] == "/opt/homebrew/bin/brew install ffmpeg"
    assert steps[0]["manual_url"].endswith("#build-mac")
    solution = steps[1]
    assert solution["environment"].endswith("/bin/python3")
    assert "终端" in solution["detail"]
    assert "fi &&\n" in solution["command"]
    assert f"'{solution['environment']}' -m pip install -r '/Users/me/My Project/requirements.txt'" in solution["command"]


def test_mac_standalone_checks_architecture_and_minimum_macos(monkeypatch):
    monkeypatch.setattr(portable.macos, "native_arch", lambda: "arm64")
    monkeypatch.setattr(portable.platform, "mac_ver", lambda: ("14.1", (), ""))
    readme = (
        "| [new](https://example.com/new) | arm64 macOS (15+) standalone executable (recommended) |\n"
        "| [intel](https://example.com/intel) | Intel macOS standalone executable (recommended) |\n"
        "| [universal](https://example.com/universal) | Universal MacOS (10.15+) standalone executable |"
    )
    option = portable.macos_executable(readme)
    assert option["name"] == "macOS standalone executable"
    assert option["portable"]["download_url"] == "https://example.com/universal"
    assert option["status"] == "needs_verification"
