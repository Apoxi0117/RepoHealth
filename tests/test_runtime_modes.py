import json

from repohealth import hardware_compatibility
from repohealth.__main__ import main
from repohealth.inspection import inspect_repository


def project(root, readme, requires=">=3.8"):
    (root / "README.md").write_text(readme, encoding="utf-8")
    (root / "pyproject.toml").write_text(
        f'[project]\nrequires-python = "{requires}"\ndependencies = []\n', encoding="utf-8"
    )


def gpu(monkeypatch, vram):
    monkeypatch.setattr(hardware_compatibility, "WINDOWS", True)
    monkeypatch.setattr(hardware_compatibility.hardware, "detect_nvidia", lambda: {
        "gpus": [{"name": "Example GPU", "vram_total_mib": vram}],
        "driver_cuda_version": "unknown",
    })


def test_gpu_blocker_does_not_block_cpu_mode(tmp_path, monkeypatch):
    gpu(monkeypatch, 4096)
    project(tmp_path, "## CPU mode\nNo GPU is required.\n## GPU mode\n"
            "### Requirements\nMinimum NVIDIA VRAM: 8 GiB\n## Shared notes\nMinimum VRAM: 16 GiB\n")
    result = inspect_repository(tmp_path, "3.8.5")["runtime_modes"]
    cpu, gpu_mode = result["modes"]
    assert (cpu["name"], cpu["status"], cpu["line"]) == ("CPU mode", "checks_passed", 1)
    assert [check["kind"] for check in cpu["checks"]] == ["python"]
    assert (gpu_mode["name"], gpu_mode["status"], gpu_mode["line"]) == ("GPU mode", "blocked", 3)
    assert [check["line"] for check in gpu_mode["checks"] if check["kind"] == "nvidia_vram"] == [5]
    assert [check["line"] for check in result["unassigned_hardware"]] == [7]


def test_unknown_gpu_and_explicit_cpu_mode_remain_distinct(tmp_path, monkeypatch):
    gpu(monkeypatch, "unknown")
    project(tmp_path, "## CPU 模式\n## GPU 模式\n最低显存：8 GiB\n")
    cpu, gpu_mode = inspect_repository(tmp_path, "3.8.5")["runtime_modes"]["modes"]
    assert cpu["status"] == "checks_passed"
    assert gpu_mode["status"] == "needs_verification"
    assert [check["status"] for check in gpu_mode["checks"]] == ["satisfied", "unknown"]


def test_shared_python_blocker_applies_to_every_mode(tmp_path):
    project(tmp_path, "## CPU mode\n## GPU mode\nGPU is required.\n", requires=">=3.10")
    modes = inspect_repository(tmp_path, "3.8.5")["runtime_modes"]["modes"]
    assert [mode["status"] for mode in modes] == ["blocked", "blocked"]
    assert all(mode["checks"][0]["kind"] == "python" for mode in modes)
    assert all(mode["checks"][0]["status"] == "unsatisfied" for mode in modes)


def test_gpu_prose_without_a_check_stays_unknown(tmp_path, monkeypatch):
    gpu(monkeypatch, 8192)
    project(tmp_path, "## GPU mode (small)\nMinimum VRAM: 8 GiB\n"
            "CUDA 12.4 is required.\n## GPU mode (large)\nUse a suitable GPU.\n")
    modes = inspect_repository(tmp_path, "3.8.5")["runtime_modes"]["modes"]
    assert [(mode["name"], mode["status"]) for mode in modes] == [
        ("GPU mode (small)", "needs_verification"), ("GPU mode (large)", "needs_verification"),
    ]
    assert any(check.get("line") == 3 and check["status"] == "unknown"
               for check in modes[0]["checks"])


def test_mode_headings_in_code_fences_are_ignored(tmp_path):
    project(tmp_path, "~~~markdown\n## CPU mode\n~~~\n## GPU setup notes\n\n    ## GPU mode\n")
    assert inspect_repository(tmp_path, "3.8.5")["runtime_modes"]["modes"] == []


def test_cli_reports_mode_outcomes_in_both_formats(tmp_path, monkeypatch, capsys):
    gpu(monkeypatch, 4096)
    project(tmp_path, "## CPU mode\n## GPU mode\nMinimum NVIDIA VRAM: 8 GiB\n")
    assert main(["inspect", str(tmp_path)]) == 0
    report = capsys.readouterr().out
    assert "CPU mode [checks_passed]" in report
    assert "GPU mode [blocked]" in report
    assert "README.md:3" in report
    assert main(["inspect", str(tmp_path), "--format", "json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["runtime_modes"]["modes"][1]["status"] == "blocked"
