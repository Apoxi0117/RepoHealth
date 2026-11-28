import json

from repohealth import dependencies, hardware_compatibility
from repohealth.__main__ import main
from repohealth.inspection import inspect_repository


def create(root, readme, requires=">=3.8", entries="[]"):
    (root / "README.md").write_text(readme, encoding="utf-8")
    (root / "pyproject.toml").write_text(
        f'[project]\nrequires-python = "{requires}"\ndependencies = {entries}\n',
        encoding="utf-8",
    )


def install_metadata(monkeypatch, versions):
    def version(name):
        if name not in versions:
            raise dependencies.metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(dependencies.metadata, "version", version)


def test_cpu_and_gpu_use_different_install_manifests(tmp_path, monkeypatch):
    install_metadata(monkeypatch, {"cpu-engine": "2.0", "gpu-engine": "1.0"})
    monkeypatch.setattr(hardware_compatibility, "WINDOWS", True)
    monkeypatch.setattr(hardware_compatibility.hardware, "detect_nvidia", lambda: {
        "gpus": [{"vram_total_mib": 4096}], "driver_cuda_version": "12.8",
    })
    create(tmp_path, "## CPU mode\n~~~powershell\npython -m pip install -r requirements-cpu.txt\n"
           "~~~\n## GPU mode\nMinimum NVIDIA VRAM: 8 GiB\nRequirements file: requirements-gpu.txt\n")
    (tmp_path / "requirements-cpu.txt").write_text("cpu-engine>=2\n", encoding="utf-8")
    (tmp_path / "requirements-gpu.txt").write_text("gpu-engine>=2\nmissing-engine\n", encoding="utf-8")
    plan = inspect_repository(tmp_path, "3.8.5")["run_plan"]
    cpu, gpu = plan["options"]
    assert cpu["status"] == "checks_passed" and cpu["dependency_source"]["manifest"] == "requirements-cpu.txt"
    assert cpu["dependency_source"]["line"] == 3
    assert gpu["status"] == "blocked"
    assert [(item["kind"], item["source"]) for item in gpu["blockers"]] == [
        ("nvidia_vram", "README.md"), ("dependency", "requirements-gpu.txt"),
        ("dependency", "requirements-gpu.txt"),
    ]
    assert plan["first_to_try"]["name"] == "CPU mode"


def test_explicit_pyproject_input_wins_over_other_manifest(tmp_path, monkeypatch):
    install_metadata(monkeypatch, {"demo": "1.0"})
    create(tmp_path, "## CPU mode\n~~~sh\npip install .\n~~~\n", entries='["demo>=1"]')
    (tmp_path / "requirements.txt").write_text("other-package\n", encoding="utf-8")
    option, = inspect_repository(tmp_path, "3.8.5")["run_plan"]["options"]
    assert option["status"] == "checks_passed"
    assert option["dependency_source"]["manifest"] == "pyproject.toml"


def test_alternative_sources_are_not_merged(tmp_path, monkeypatch):
    install_metadata(monkeypatch, {})
    create(tmp_path, "## CPU mode\n")
    (tmp_path / "requirements.txt").write_text("absent\n", encoding="utf-8")
    plan = inspect_repository(tmp_path, "3.8.5")["run_plan"]
    option, = plan["options"]
    assert option["status"] == "needs_verification"
    assert option["dependency_source"] is None and option["blockers"] == []
    assert option["pending"][0]["kind"] == "dependency_source"
    assert plan["first_to_try"] is None


def test_referenced_manifest_outside_repo_is_not_read(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    create(repo, "## CPU mode\nRequirements file: ../outside.txt\n")
    (tmp_path / "outside.txt").write_text("private-package\n", encoding="utf-8")
    plan = inspect_repository(repo, "3.8.5")["run_plan"]
    option, = plan["options"]
    assert option["status"] == "needs_verification"
    assert option["pending"][0]["line"] == 2
    assert option["dependency_source"] is None
    assert "private-package" not in json.dumps(plan)


def test_default_plan_and_python_conflict_in_both_cli_formats(tmp_path, capsys):
    create(tmp_path, "# Sample\n~~~shell\npip install .\n~~~\n", requires="<2")
    assert main(["inspect", str(tmp_path)]) == 0
    report = capsys.readouterr().out
    assert "Repository default [blocked]" in report
    assert "pyproject.toml [project].requires-python" in report
    assert main(["inspect", str(tmp_path), "--format", "json"]) == 0
    plan = json.loads(capsys.readouterr().out)["run_plan"]
    assert plan["options"][0]["blockers"][0]["kind"] == "python"


def test_unassigned_hardware_suppresses_first_choice(tmp_path):
    create(tmp_path, "## CPU mode\n## Other notes\nCUDA might be used.\n")
    plan = inspect_repository(tmp_path, "3.8.5")["run_plan"]
    assert plan["options"][0]["status"] == "checks_passed"
    assert plan["first_to_try"] is None


def test_unsupported_installation_does_not_fall_back_to_base_pyproject(tmp_path):
    create(tmp_path, "## CPU mode\n~~~powershell\npython -m pip install .[cpu]\n~~~\n")
    option, = inspect_repository(tmp_path, "3.8.5")["run_plan"]["options"]
    assert option["status"] == "needs_verification"
    assert option["dependency_source"] is None
    assert option["pending"][0]["line"] == 3


def test_distinct_shared_installation_is_left_for_confirmation(tmp_path):
    create(tmp_path, "# Install\npip install .\n## CPU mode\nRequirements file: cpu.txt\n")
    (tmp_path / "cpu.txt").write_text("", encoding="utf-8")
    option, = inspect_repository(tmp_path, "3.8.5")["run_plan"]["options"]
    assert option["status"] == "needs_verification"
    assert option["dependency_source"]["manifest"] == "cpu.txt"
    assert option["pending"][0]["line"] == 2


def test_plan_explains_conflicting_constraint(tmp_path, monkeypatch):
    install_metadata(monkeypatch, {"engine": "2.0"})
    create(tmp_path, "## CPU mode\nRequirements file: cpu.txt\n")
    (tmp_path / "cpu.txt").write_text("engine>=1\n-c pins.txt\n", encoding="utf-8")
    (tmp_path / "pins.txt").write_text("engine<2\n", encoding="utf-8")
    option, = inspect_repository(tmp_path, "3.8.5")["run_plan"]["options"]
    assert option["status"] == "blocked"
    assert "engine<2 at pins.txt:1" in option["blockers"][0]["reason"]


def test_default_plan_keeps_missing_dependencies_shared_by_both_manifests(tmp_path, monkeypatch):
    install_metadata(monkeypatch, {})
    create(tmp_path, "~~~shell\npip install project-name\n~~~\n", entries='["engine>=1", "one-only"]')
    (tmp_path / "requirements.txt").write_text("engine>=2\nother-only\n", encoding="utf-8")
    option, = inspect_repository(tmp_path, "3.8.5")["run_plan"]["options"]
    assert option["status"] == "blocked"
    blocker, = option["blockers"]
    assert blocker["missing_package"] == "engine"
    assert blocker["related_sources"][0]["source"] == "pyproject.toml [project].dependencies[0]"
