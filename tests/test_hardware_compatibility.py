import json

import pytest

from repohealth import hardware_compatibility as compatibility
from repohealth.__main__ import main
from repohealth.inspection import inspect_repository


def make_readme(root, *lines):
    (root / "README.md").write_text("\n".join(lines), encoding="utf-8")


def nvidia(monkeypatch, vram, driver="unknown"):
    cards = vram if vram == "unknown" else [
        {"name": f"Card {index}", "vram_total_mib": value}
        for index, value in enumerate(vram, 1)
    ]
    monkeypatch.setattr(compatibility.hardware, "detect_nvidia", lambda: {
        "gpus": cards, "driver_cuda_version": driver,
    })
    monkeypatch.setattr(compatibility, "WINDOWS", True)


@pytest.mark.parametrize(
    "cards, status",
    [
        ([4096, 4096], "unsatisfied"),
        ([8192, "unknown"], "satisfied"),
        ([4096, "unknown"], "unknown"),
        ([], "unsatisfied"),
        ("unknown", "unknown"),
    ],
)
def test_minimum_vram_applies_to_one_card(tmp_path, monkeypatch, cards, status):
    nvidia(monkeypatch, cards)
    make_readme(tmp_path, "# GPU mode", "- **Minimum NVIDIA VRAM:** 8 GiB")
    check, = inspect_repository(tmp_path, "3.8.5")["hardware_checks"]
    assert check["status"] == status
    assert check["required"] == ">= 8 GiB"
    assert (check["section"], check["source"], check["line"]) == ("GPU mode", "README.md", 2)


def test_vram_units_and_chinese_label(tmp_path, monkeypatch):
    nvidia(monkeypatch, [7900])
    make_readme(tmp_path, "| Minimum VRAM | 8 GB |", "最低显存：8 GiB")
    checks = inspect_repository(tmp_path, "3.8.5")["hardware_checks"]
    assert [check["status"] for check in checks] == ["satisfied", "unknown"]


def test_general_vram_cannot_fail_based_on_nvidia_absence(tmp_path, monkeypatch):
    nvidia(monkeypatch, [])
    make_readme(tmp_path, "# GPU mode", "Minimum VRAM: 8 GiB", "Minimum NVIDIA VRAM: 8 GiB")
    generic, vendor = inspect_repository(tmp_path, "3.8.5")["hardware_checks"]
    assert (generic["scope"], generic["status"]) == ("gpu", "unknown")
    assert (vendor["scope"], vendor["status"]) == ("nvidia", "unsatisfied")


def test_incomplete_nvidia_list_cannot_prove_a_vram_mismatch(tmp_path):
    detected = compatibility.hardware.parse_nvidia(
        b"<nvidia_smi_log><attached_gpus>2</attached_gpus>"
        b"<gpu><fb_memory_usage><total>4096 MiB</total></fb_memory_usage></gpu></nvidia_smi_log>"
    )
    make_readme(tmp_path, "Minimum NVIDIA VRAM: 8 GiB")
    result = inspect_repository(
        tmp_path, "3.8.5", computer={"nvidia": detected, "cuda_toolkit_version": "unknown"},
    )
    check, = result["hardware_checks"]
    assert detected["gpus_complete"] is False
    assert check["actual"] == 4096 and check["status"] == "unknown"


def test_explicit_shared_windows_hardware_requirement_reaches_source_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(compatibility, "WINDOWS", True)
    monkeypatch.setattr(compatibility.hardware, "detect_toolkit", lambda: "11.8")
    (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.8"\n', encoding="utf-8")
    make_readme(tmp_path, "## System requirements", "CUDA Toolkit: 12.4+")
    result = inspect_repository(tmp_path, "3.8.5")
    option, = result["run_plan"]["options"]
    assert option["status"] == "blocked"
    assert [(item["kind"], item["line"]) for item in option["blockers"]] == [("cuda_toolkit", 2)]
    assert result["runtime_verification"] == "not_run"


def test_cuda_driver_and_toolkit_are_independent(tmp_path, monkeypatch):
    nvidia(monkeypatch, [8192], driver="12.8")
    monkeypatch.setattr(compatibility.hardware, "detect_toolkit", lambda: "12.3")
    make_readme(tmp_path, "Minimum driver-supported CUDA: 12.4", "CUDA Toolkit: 12.4+",
                "CUDA Toolkit: 12.3", "CUDA Toolkit: 12.2", "CUDA: 12.1",
                "CUDA Toolkit: 12.3 or 12.4")
    checks = inspect_repository(tmp_path, "3.8.5")["hardware_checks"]
    assert [(check["kind"], check["status"], check["actual"]) for check in checks] == [
        ("driver_cuda", "satisfied", "12.8"),
        ("cuda_toolkit", "unsatisfied", "12.3"),
        ("cuda_toolkit", "satisfied", "12.3"),
        ("cuda_toolkit", "unsatisfied", "12.3"),
    ]


def test_unknown_toolkit_has_no_driver_fallback(tmp_path, monkeypatch):
    nvidia(monkeypatch, [8192], driver="12.8")
    monkeypatch.setattr(compatibility.hardware, "detect_toolkit", lambda: "unknown")
    make_readme(tmp_path, "CUDA Toolkit: 12.4")
    check, = inspect_repository(tmp_path, "3.8.5")["hardware_checks"]
    assert check["status"] == "unknown"
    assert check["actual"] == "unknown"


def test_unstructured_mentions_do_not_trigger_hardware_probes(tmp_path, monkeypatch):
    def unexpected_probe():
        pytest.fail("No explicit hardware requirement")

    monkeypatch.setattr(compatibility.hardware, "detect_nvidia", unexpected_probe)
    monkeypatch.setattr(compatibility.hardware, "detect_toolkit", unexpected_probe)
    make_readme(tmp_path, "We recommend 8 GiB of VRAM.", "CUDA 12.4 is required for GPU mode.",
                "Minimum VRAM: 8–16 GiB", "Minimum VRAM: 8 GiB across both GPUs",
                "~~~text", "CUDA Toolkit: 12.4", "~~~")
    result = inspect_repository(tmp_path, "3.8.5")
    assert result["hardware_checks"] == []
    assert len(result["hardware_evidence"]["mentions"]) == 4


def test_two_modes_keep_separate_constraints_and_reuse_probe(tmp_path, monkeypatch):
    calls = []

    def detect():
        calls.append("NVIDIA")
        return {
            "gpus": [{"name": "Card", "vram_total_mib": 8192}],
            "driver_cuda_version": "12.8",
        }

    monkeypatch.setattr(compatibility, "WINDOWS", True)
    monkeypatch.setattr(compatibility.hardware, "detect_nvidia", detect)
    make_readme(tmp_path, "# Small mode", "Requires at least 8 GiB of VRAM.",
                "# Large mode", "Minimum NVIDIA VRAM: 16 GiB",
                "The NVIDIA driver must support CUDA 12.4 or later.")
    checks = inspect_repository(tmp_path, "3.8.5")["hardware_checks"]
    assert calls == ["NVIDIA"]
    assert [(check["section"], check["status"]) for check in checks] == [
        ("Small mode", "satisfied"),
        ("Large mode", "unsatisfied"),
        ("Large mode", "satisfied"),
    ]


def test_hardware_requirements_are_exposed_by_both_cli_formats(tmp_path, capsys, monkeypatch):
    nvidia(monkeypatch, [8192])
    make_readme(tmp_path, "# GPU mode", "Minimum VRAM: 8 GiB")
    assert main(["inspect", str(tmp_path)]) == 0
    report = capsys.readouterr().out
    assert "README.md:2 (GPU mode)" in report
    assert "[satisfied]" in report and "8192 MiB" in report
    assert main(["inspect", str(tmp_path), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["hardware_checks"][0]["status"] == "satisfied"
