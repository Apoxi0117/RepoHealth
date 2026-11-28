import json
import platform

import pytest

from repohealth.__main__ import main
from repohealth.inspection import inspect_repository


@pytest.mark.parametrize(
    "specifier, version, expected",
    [
        (">=3.8", "3.8.5", "satisfied"),
        (">=3.10", "3.8.5", "unsatisfied"),
        ("~=3.8.0, !=3.8.5", "3.8.5", "unsatisfied"),
        ("==3.8.*", "3.8.5", "satisfied"),
        (">=3.13.0rc1", "3.13.0rc2", "satisfied"),
        (">=3.8", "3.13.0rc2", "satisfied"),
        (">=3.8", "unknown", "unknown"),
        ("3.8", "3.8.5", "unknown"),
        ("", "3.8.5", "unknown"),
    ],
)
def test_python_requirement(tmp_path, specifier, version, expected):
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nrequires-python = "{specifier}"\n', encoding="utf-8"
    )
    check = inspect_repository(tmp_path, version)["python"]
    assert check["status"] == expected
    assert check["current_version"] == version
    assert check["requires_python"] == specifier
    assert check["source"] == "pyproject.toml [project].requires-python"


@pytest.mark.parametrize(
    "toml, reason",
    [
        (None, "pyproject.toml is missing."),
        ("[project]\nname = 'fixture'\n", "requires-python is missing."),
        ('[project]\ndynamic = ["requires-python"]\n', "requires-python is dynamic."),
        ("[project\n", "pyproject.toml is invalid TOML."),
        ("project = []\n", "[project] must be a TOML table."),
        ("[project]\nrequires-python = 38\n", "requires-python must be a string."),
    ],
)
def test_unknown_python_explains_why(tmp_path, toml, reason):
    if toml is not None:
        (tmp_path / "pyproject.toml").write_text(toml, encoding="utf-8")
    check = inspect_repository(tmp_path, "3.8.5")["python"]
    assert check["status"] == "unknown"
    assert check["reason"] == reason


def test_no_project_table_is_distinct_from_invalid_toml(tmp_path):
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text("[tool.example]\nenabled = true\n", encoding="utf-8")
    assert inspect_repository(tmp_path, "3.8.5")["python"]["manifest_status"] == "not_declared"
    manifest.write_text("[project", encoding="utf-8")
    assert inspect_repository(tmp_path, "3.8.5")["python"]["manifest_status"] == "invalid_toml"


def test_unknown_environment_does_not_exclude_version_marked_dependency(tmp_path):
    (tmp_path / "requirements.txt").write_text("example; python_version == '3.8'\n", encoding="utf-8")
    result = inspect_repository(tmp_path, "unknown")
    check, = result["dependency_check"]["requirements"]["checks"]
    assert check["status"] == "unknown"


def test_requirements_record_source_without_following_directives(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "# heading\n\n"
        "requests>=2 # comment\n"
        "-r ignored.txt\n"
        "--index-url https://example.invalid/simple\n"
        "sample @ https://example.invalid/file.whl#sha256=123\n"
        "demo[extra] \\\n"
        '  ; python_version < "3.11"\n',
        encoding="utf-8-sig",
    )
    (tmp_path / "ignored.txt").write_text("hidden-dependency\n", encoding="utf-8")
    result = inspect_repository(tmp_path, "3.8.5")["requirements"]
    assert result == {
        "source": "requirements.txt",
        "status": "read",
        "declarations": [
            {"line": 3, "declaration": "requests>=2"},
            {"line": 6, "declaration": "sample @ https://example.invalid/file.whl#sha256=123"},
            {"line": 7, "declaration": 'demo[extra]   ; python_version < "3.11"'},
        ],
        "skipped_options": [{"line": 4, "option": "-r"}, {"line": 5, "option": "--index-url"}],
    }


@pytest.mark.parametrize("contents, expected", [(None, "missing"), (b"\xff", "unreadable")])
def test_requirements_unavailable(tmp_path, contents, expected):
    if contents is not None:
        (tmp_path / "requirements.txt").write_bytes(contents)
    result = inspect_repository(tmp_path, "3.8.5")["requirements"]
    assert result["status"] == expected
    assert result["declarations"] == []


def test_inspect_cli_json_and_report(tmp_path, capsys):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nrequires-python = "<2"\n', encoding="utf-8"
    )
    (tmp_path / "requirements.txt").write_text("requests>=2\n", encoding="utf-8")
    (tmp_path / "setup.py").write_text('raise RuntimeError("Executed target!")\n', encoding="utf-8")
    assert main(["inspect", str(tmp_path), "--format", "json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["python"]["current_version"] == platform.python_version()
    assert result["python"]["status"] == "unsatisfied"
    assert result["requirements"]["declarations"] == [{"line": 1, "declaration": "requests>=2"}]
    assert main(["inspect", str(tmp_path)]) == 0
    report = capsys.readouterr().out
    assert "unsatisfied" in report
    assert "pyproject.toml [project].requires-python" in report
    assert "requirements.txt:1" in report


def test_inspect_cli_invalid_path(tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        main(["inspect", str(tmp_path / "missing")])
    assert error.value.code == 2
    assert "existing local directory" in capsys.readouterr().err
