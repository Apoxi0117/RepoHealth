import json
import platform

import pytest

from repohealth.__main__ import main
from repohealth.inspection import inspect_repository
from repohealth.readme import readme_python_requirements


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


def test_readme_python_range_is_used_and_keeps_the_original_line(tmp_path):
    (tmp_path / "README.md").write_text(
        "# Example\n\n## 安装步骤\n\n"
        "在项目目录打开 PowerShell，使用 Python 3.8–3.11 执行以下命令。"
        "本项目在 Windows 的 Python 3.8 上验证。\n",
        encoding="utf-8",
    )
    result = inspect_repository(tmp_path, "3.11.9")
    assert result["python"]["status"] == "satisfied"
    assert result["python"]["requires_python"] == ">=3.8,<3.12"
    assert result["python"]["source"] == "README.md"
    assert result["python"]["line"] == 5
    result = inspect_repository(tmp_path, "3.12.0")
    blocker = next(item for item in result["run_plan"]["options"][0]["blockers"] if item["kind"] == "python")
    assert (blocker["source"], blocker["line"]) == ("README.md", 5)


@pytest.mark.parametrize(
    "manifest, expected_source, expected_status",
    [
        ("[project]\nrequires-python = '>=3.12'\n", "pyproject.toml [project].requires-python", "unsatisfied"),
        ("[project]\nname = 'fixture'\n", "README.md", "satisfied"),
        ("[tool.example]\n", "README.md", "satisfied"),
        ("[project]\ndynamic = ['requires-python']\n", "pyproject.toml [project].requires-python", "unknown"),
        ("[project\n", "pyproject.toml [project].requires-python", "unknown"),
    ],
)
def test_readme_fallback_preserves_structured_version_declarations(tmp_path, manifest, expected_source, expected_status):
    (tmp_path / "pyproject.toml").write_text(manifest, encoding="utf-8")
    (tmp_path / "README.md").write_text("## Requirements\n- Requires Python 3.8 or later.\n", encoding="utf-8")
    check = inspect_repository(tmp_path, "3.8.5")["python"]
    assert (check["source"], check["status"]) == (expected_source, expected_status)


def test_readme_scope_and_ambiguous_python_text():
    text = (
        "# Demo\n## 在 Windows 上运行\n使用 Python 3.8–3.11 执行以下命令。\n"
        "## Installation on macOS\nRequires Python 3.12 or later.\n"
        "## Docker\n### Installation\nPython 3.6–3.7\n"
        "## Installation\n    Python 3.6–3.7\n"
        "Tested with Python 3.13–3.14.\n"
        "<!-- Python 3.7–3.9 -->\n"
        "~~~shell\nPython 3.7–3.9\n~~~\n"
    )
    assert readme_python_requirements(text, "win32") == {">=3.8,<3.12": 3}
    assert readme_python_requirements(text, "darwin") == {">=3.12": 5}
    assert readme_python_requirements(text, "linux") == {}
    assert len(readme_python_requirements(text + "Requires Python 3.10 or later.\n", "win32")) == 2


def test_installed_dependencies_pass_when_python_range_is_undeclared(tmp_path):
    from repohealth.next_steps import next_steps

    (tmp_path / "requirements.txt").write_text(
        'demo>=1\nlegacy; python_version < "3.8"\n', encoding="utf-8",
    )
    report = inspect_repository(tmp_path, "3.8.5", lambda _: "1.2")
    option, = report["run_plan"]["options"]
    assert report["python"]["status"] == "unknown"
    assert report["python"]["declaration_status"] == "not_declared"
    assert option["status"] == "checks_passed"
    assert not option["blockers"] and not option["pending"]
    assert option["dependency_source"]["verified"] == 1
    assert option["notes"] == ["项目文件中未找到可比较的 Python 版本范围。"]
    assert next_steps(report) == []


@pytest.mark.parametrize("version, readme, file_status, expected", [
    ("unknown", "", {}, "not_declared"),
    ("3.8.5", "", {"README.md": "network_error"}, "unknown"),
    ("3.8.5", "## Installation\nPython 3.8+\nPython 3.10+\n", {}, "conflicting"),
])
def test_python_unknown_with_a_real_cause_remains_pending(tmp_path, version, readme, file_status, expected):
    (tmp_path / "requirements.txt").write_text("demo>=1\n", encoding="utf-8")
    if readme:
        (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    report = inspect_repository(tmp_path, version, lambda _: "1.2", file_status=file_status)
    option, = report["run_plan"]["options"]
    assert report["python"]["declaration_status"] == expected
    assert option["status"] == "needs_verification"
    assert any(item["kind"] == "python" for item in option["pending"])


def test_source_setup_heading_and_install_action(tmp_path):
    from repohealth.next_steps import next_steps

    (tmp_path / "README.md").write_text(
        "## 从源码运行\n在项目目录打开 PowerShell，使用 Python 3.8–3.13 执行以下命令。"
        "首次安装依赖需要联网。\n", encoding="utf-8",
    )
    (tmp_path / "requirements.txt").write_text(
        "-c constraints.txt\nNumPy==1.24.4; python_version < '3.9'\n"
        "numpy>=1.24.4,<2; python_version >= '3.9'\nrequests>=2.32.4\n", encoding="utf-8",
    )
    (tmp_path / "constraints.txt").write_text("requests<3\n", encoding="utf-8")

    from importlib.metadata import PackageNotFoundError

    def not_installed(name):
        raise PackageNotFoundError(name)

    report = inspect_repository(tmp_path, "3.8.5", not_installed)
    assert report["python"]["status"] == "satisfied"
    assert report["python"]["requires_python"] == ">=3.8,<3.14"
    report["environment"] = {
        "platform": "windows", "version": "3.8.5", "executable": r"C:\Python38\python.exe",
        "solution_home": r"C:\Users\Example\AppData\Local",
    }
    step, = next_steps(report)
    assert step["title"] == "补齐 Python 依赖"
    assert step["install_plan"]["packages"] == ["numpy==1.24.4", "requests<3,>=2.32.4"]

    with (tmp_path / "requirements.txt").open("a", encoding="utf-8") as requirements:
        requirements.write("--extra-index-url https://example.test/simple\n")
    report["run_plan"] = inspect_repository(tmp_path, "3.8.5", not_installed)["run_plan"]
    assert all("install_plan" not in step for step in next_steps(report))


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
