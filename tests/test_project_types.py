from pathlib import Path

import pytest

from repohealth import github, project_types
from repohealth.inspection import inspect_repository
from repohealth.next_steps import next_steps, preferred_option


@pytest.mark.parametrize(
    "requirement, version, expected",
    [
        (">=20 <23", "22.1.0", True),
        (">=20 <23", "23.0.0", False),
        ("^0.2.3 || ~20.4", "20.4.9", True),
        ("^0.2.3 || ~20.4", "20.5.0", False),
        ("^0.2.3", "0.3.0", False),
        ("22", "22.1.0", True),
        ("20.x", "22.1.0", None),
    ],
)
def test_node_engines_comparison(requirement, version, expected):
    assert project_types.node_requirement_matches(requirement, version) is expected


def test_no_runtime_entry_does_not_assign_python(tmp_path):
    (tmp_path / "README.md").write_text("The API also has a Python SDK.\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\nline-length=100\n", encoding="utf-8")
    def probe_python():
        pytest.fail("non-Python inspection probed the Python environment")

    report = inspect_repository(tmp_path, python_provider=probe_python)
    option, = report["run_plan"]["options"]
    assert not report["python"]["applicable"]
    assert option["kind"] == "unidentified"
    assert next_steps(report) == []


def test_mixed_manifests_keep_independent_checks(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"engines":{"node":">=20"}}', encoding="utf-8")
    monkeypatch.setattr(project_types, "local_tool", lambda *_: Path("/tools/node"))
    monkeypatch.setattr(project_types, "run_executable", lambda *_args, **_kw: (0, b"v18.0.0\n"))
    report = inspect_repository(tmp_path, "3.8.5")
    python, node = report["run_plan"]["options"]
    assert python["kind"] == "default"
    assert node["blockers"][0]["kind"] == "node"
    action, = next_steps(report, node)
    assert action["url"].startswith("https://nodejs.org/")


def test_compose_uses_local_tool_diagnostics_and_wins_over_unchecked_language(tmp_path, monkeypatch):
    (tmp_path / "compose.yml").write_text("services:\n  web:\n    image: demo\n", encoding="utf-8")
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "demo"\n', encoding="utf-8")
    monkeypatch.setattr(project_types, "local_tool", lambda *_: None)
    report = inspect_repository(tmp_path, "unknown")
    option = preferred_option(report["run_plan"])
    assert option["kind"] == "docker" and option["blockers"][0]["kind"] == "docker"
    assert not report["python"]["applicable"]
    assert next_steps(report)[0]["title"] == "安装 Docker"
    assert next_steps(report, report["run_plan"]["options"][1]) == []


def test_compose_pass_reports_tool_checks_without_launching_services(tmp_path, monkeypatch):
    (tmp_path / "docker-compose.yaml").write_text("services:\n  web:\n    image: demo\n", encoding="utf-8")
    monkeypatch.setattr(project_types, "local_tool", lambda *_: Path("/tools/docker"))
    arguments = []

    def probe(_, *args, env):
        arguments.append(args)
        assert "DOCKER_CONTEXT" not in env and "DOCKER_HOST" not in env
        return 0, b"v2.41.0-desktop.1\n" if args[0] == "compose" else b"28.1.0\n"

    monkeypatch.setattr(project_types, "run_executable", probe)
    option, = inspect_repository(tmp_path, "unknown")["run_plan"]["options"]
    assert option["status"] == "checks_passed"
    assert arguments[0] == ("compose", "version", "--short")
    assert arguments[1][0] == "--host" and arguments[1][2] == "info"
    assert any("尚未验证" in note for note in option["notes"])


def test_remote_collects_documented_subdirectory_manifests(tmp_path, monkeypatch):
    files = {
        "README.md": b"[Installation](docs/installation.md)",
        "docs/installation.md": b"[Runtime manifest](../web/package.json)\n[Outside](../../package.json)",
        "web/package.json": b'{"engines":{"node":">=20"}}',
    }
    monkeypatch.setattr(github, "default_revision", lambda name: (name, "a" * 40))
    monkeypatch.setattr(github, "fetch_file", lambda _, __, path: files.get(path.as_posix()))
    monkeypatch.setattr(project_types, "local_tool", lambda *_: None)
    snapshot = github.stage_repository("team/project", tmp_path)
    assert set(snapshot["files"]) == set(files)
    report = inspect_repository(tmp_path, "unknown", file_status=snapshot["file_status"])
    option, = report["run_plan"]["options"]
    assert option["kind"] == "node" and option["source"] == "web/package.json"
