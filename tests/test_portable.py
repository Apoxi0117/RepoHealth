import json

from repohealth import portable
from repohealth.__main__ import main
from repohealth.inspection import inspect_repository


def write(root, path, text):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def install_doc(root, name="docs/installation.md"):
    write(root, name, """
## Windows Portable

This standalone Windows build ships with embedded Python and can run on your CPU alone.

| GPU | Download |
| --- | --- |
| NVIDIA | [NVIDIA build](https://example.invalid/nvidia.zip) |
| Intel | [Intel build](https://example.invalid/intel.zip) |

## Linux builds
| AMD | [Linux build](https://example.invalid/amd.zip) |
""".lstrip())


def test_linked_portable_options_use_independent_python(tmp_path, monkeypatch, capsys):
    write(tmp_path, "README.md", "See the [Windows Portable](docs/installation.md#windows-portable).\n")
    write(tmp_path, "pyproject.toml", '[project]\nrequires-python = ">=3.99"\n')
    install_doc(tmp_path)
    monkeypatch.setattr(portable, "windows_host", lambda: True)
    monkeypatch.setattr(portable.hardware, "detect_display_adapters", lambda: ["Intel(R) Arc(TM) Graphics"])

    result = inspect_repository(tmp_path, "3.8.5")
    source, *builds = result["run_plan"]["options"]
    assert source["status"] == "blocked"
    assert source["name"] == "Source installation"
    assert [build["portable"]["vendor"] for build in builds] == ["intel", "cpu", "nvidia"]
    intel, cpu, nvidia = builds
    assert intel["source"] == "docs/installation.md"
    assert intel["line"] == 8
    assert intel["portable"]["python"] == "bundled"
    assert intel["portable"]["adapter_match"] == "vendor_match"
    assert intel["portable"]["adapters"] == ["Intel(R) Arc(TM) Graphics"]
    assert intel["blockers"] == cpu["blockers"] == nvidia["blockers"] == []
    assert intel["status"] == cpu["status"] == "needs_verification"
    assert nvidia["portable"]["adapter_match"] == "not_detected"
    assert result["run_plan"]["portable_to_check"]["name"] == "Windows Portable (Intel)"

    assert main(["inspect", str(tmp_path)]) == 0
    report = capsys.readouterr().out
    assert "Portable option to check: Windows Portable (Intel)" in report
    assert "Detected graphics: Intel(R) Arc(TM) Graphics" in report
    assert main(["inspect", str(tmp_path), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["run_plan"]["options"][1]["line"] == 8


def test_remote_and_outside_document_links_are_not_read(tmp_path):
    repo = tmp_path / "repository"
    repo.mkdir()
    install_doc(tmp_path, "installation.md")
    write(repo, "README.md", "See [Install](../installation.md) or "
          "[Install](https://example.invalid/docs/installation.md).\n")
    result = inspect_repository(repo, "3.8.5")["run_plan"]
    assert len(result["options"]) == 1
    assert "portable_to_check" not in result


def test_does_not_infer_embedded_python_from_portable_heading(tmp_path):
    write(tmp_path, "README.md", "## Windows Portable\n"
          "| Intel | [Archive](https://example.invalid/intel.zip) |\n")
    result = inspect_repository(tmp_path, "3.8.5")["run_plan"]
    assert len(result["options"]) == 1


def test_generic_vendor_mismatch_leaves_cpu_fallback(tmp_path, monkeypatch):
    write(tmp_path, "README.md", "[Installation](docs/installation.md)\n")
    install_doc(tmp_path)
    monkeypatch.setattr(portable, "windows_host", lambda: True)
    monkeypatch.setattr(portable.hardware, "detect_display_adapters", lambda: "unknown")
    plan = inspect_repository(tmp_path, "3.8.5")["run_plan"]
    assert plan["portable_to_check"]["name"] == "Windows Portable (CPU)"
    intel = next(option for option in plan["options"] if option["name"] == "Windows Portable (Intel)")
    assert intel["portable"]["adapter_match"] == "unknown"


def test_portable_support_denials_are_not_treated_as_available(tmp_path):
    write(tmp_path, "README.md", "## Windows Portable\nNo embedded Python is included.\n"
          "| Intel | [Archive](https://example.invalid/intel.zip) |\n")
    assert len(inspect_repository(tmp_path, "3.8.5")["run_plan"]["options"]) == 1
    write(tmp_path, "README.md", "## Windows Portable\nIncludes embedded Python.\n"
          "CPU-only execution is not supported.\n"
          "| Intel | [Archive](https://example.invalid/intel.zip) |\n")
    options = inspect_repository(tmp_path, "3.8.5")["run_plan"]["options"]
    assert [option["portable"]["vendor"] for option in options[1:]] == ["intel"]


def test_matching_windows_exe_is_separate_from_source_python(tmp_path, monkeypatch):
    write(tmp_path, "README.md", "## Release files\n"
          "[sample.exe](https://example.invalid/sample.exe)|Windows standalone x64 binary\n"
          "[sample_arm.exe](https://example.invalid/sample_arm.exe)|Windows standalone ARM64 binary\n")
    write(tmp_path, "pyproject.toml", '[project]\nrequires-python = ">=3.99"\n')
    monkeypatch.setattr(portable, "windows_host", lambda: True)
    monkeypatch.setattr(portable.platform, "machine", lambda: "AMD64")
    plan = inspect_repository(tmp_path, "3.8.5")["run_plan"]
    base, executable = plan["options"]
    assert base["status"] == "blocked"
    assert plan["portable_to_check"]["name"] == "Windows standalone executable"
    assert executable["portable"]["python"] == "independent"
    assert executable["blockers"] == []
