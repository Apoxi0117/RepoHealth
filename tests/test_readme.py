import json

from repohealth.__main__ import main
from repohealth.inspection import inspect_repository


def test_readme_quotes_hardware_evidence_without_deciding_compatibility(tmp_path, capsys):
    (tmp_path / "README.md").write_text(
        "# CPU mode\nCPU-only execution is supported.\n"
        "## GPU mode\n"
        "Use an NVIDIA GPU with 8 GiB of VRAM.\n"
        "CUDA 12.4 is required for this mode.\n"
        "[documentation](https://example.invalid/CUDA)\n"
        "~~~text\nCUDA in an example command\n~~~\n"
        "显存建议 12 GiB。\n",
        encoding="utf-8",
    )
    assert main(["inspect", str(tmp_path), "--format", "json"]) == 0
    evidence = json.loads(capsys.readouterr().out)["hardware_evidence"]
    assert evidence == {
        "source": "README.md",
        "status": "found",
        "mentions": [
            {"line": 4, "section": "GPU mode", "topics": ["gpu", "vram"],
             "text": "Use an NVIDIA GPU with 8 GiB of VRAM."},
            {"line": 5, "section": "GPU mode", "topics": ["cuda"],
             "text": "CUDA 12.4 is required for this mode."},
            {"line": 10, "section": "GPU mode", "topics": ["vram"], "text": "显存建议 12 GiB。"},
        ],
    }


def test_readme_absent_or_unrelated(tmp_path):
    assert inspect_repository(tmp_path, "3.8.5")["hardware_evidence"]["status"] == "missing"
    (tmp_path / "README.md").write_text("# Usage\nLaunch the application.", encoding="utf-8")
    assert inspect_repository(tmp_path, "3.8.5")["hardware_evidence"]["status"] == "no_mentions"
