import json
from importlib.metadata import PackageNotFoundError
from pathlib import Path

import pytest

from repohealth import session
from repohealth.inspection import inspect_repository
from repohealth.recheck import compare_reports
from repohealth.solutions import solution_python


def test_launcher_finds_paths_with_spaces_and_the_default():
    raw = (r' -3.8-64   C:\Example Directory\Python38\python.exe' + "\n"
           + r' -V:3.13 * "C:\Example Directory\Python313\python.exe"' + "\n")
    paths = list(session.launcher_pythons(raw.encode()))
    assert paths[0] == (r"C:\Example Directory\Python38\python.exe", "-3.8-64", False)
    assert paths[1] == (r"C:\Example Directory\Python313\python.exe", "-V:3.13", True)


def test_explicit_python_never_falls_back(monkeypatch):
    monkeypatch.setattr(session, "local_python", lambda _: None)
    monkeypatch.setattr(session, "available_pythons", lambda: pytest.fail("automatic fallback"))
    with pytest.raises(ValueError, match="无法读取选中的 Python"):
        session.inspect_python("unavailable.exe")


def test_selected_inventory_is_used_instead_of_current_interpreter(monkeypatch):
    python = Path(r"C:\some environment\Scripts\python.exe")
    monkeypatch.setattr(session, "local_python", lambda path: path)
    payload = json.dumps({
        "version": "3.13.4", "executable": str(python), "environment_root": str(python.parent.parent),
        "packages": [["Num_Py", "1.3"]], "markers": {"implementation_version": "3.13.4"},
    }).encode()

    def probe(path, *args, timeout):
        assert path == python and args[:3] == ("-I", "-S", "-c") and timeout == 8
        return 0, payload

    monkeypatch.setattr(session, "run_executable", probe)
    environment, version, markers = session.inspect_python(python)
    assert environment["version"] == "3.13.4" and environment["selection"] == "selected"
    assert environment["executable"] == str(python) and markers["implementation_version"] == "3.13.4"
    assert version("num-py") == "1.3"
    with pytest.raises(PackageNotFoundError):
        version("scipy")


def test_invalid_package_inventory_is_unknown_but_does_not_hide_python_version(monkeypatch):
    python = Path("python.exe")
    monkeypatch.setattr(session, "local_python", lambda path: path)
    payload = json.dumps({
        "version": "3.13.4", "executable": str(python), "environment_root": "example",
        "markers": {}, "packages": ["invalid package record"],
    }).encode()
    monkeypatch.setattr(session, "run_executable", lambda *args, **kwargs: (0, payload))
    environment, version, _ = session.inspect_python(python)
    assert environment["version"] == "3.13.4"
    assert environment["selection_source"] == "explicit" and not environment["packages_checked"]
    with pytest.raises(OSError):
        version("scipy")


@pytest.mark.skipif(session.sys.platform != "win32", reason="Windows virtual environment layout")
def test_project_environment_is_listed_without_running_it(tmp_path, monkeypatch):
    folder = tmp_path / ".venv"
    executable = folder / "Scripts" / "python.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    (folder / "pyvenv.cfg").write_text("home = existing-python\n", encoding="utf-8")
    monkeypatch.setattr(session, "run_tool", lambda name, *args: None)
    monkeypatch.setattr(session, "find_tool", lambda name: None)
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    assert session.available_pythons() == []
    choice, = session.available_pythons(tmp_path)
    assert choice["path"] == str(executable) and choice["project"]


@pytest.mark.skipif(session.sys.platform != "win32", reason="Windows managed environments")
def test_automatic_scan_reuses_existing_solution_for_the_same_project(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    base = tmp_path / "Python" / "python.exe"
    executable = Path(solution_python("owner/project", str(base), str(tmp_path)))
    executable.parent.mkdir(parents=True)
    executable.touch()
    (executable.parent.parent / "pyvenv.cfg").write_text(f"home = {base.parent}\n", encoding="utf-8")
    monkeypatch.setattr(session, "available_pythons", lambda: [
        {"path": str(base), "label": "系统 Python", "default": True},
    ])

    def probe(path):
        return {
            "version": "3.8.5", "executable": str(path), "environment_root": str(path.parent.parent),
            "packages": [["numpy", "1.24.4"]] if path == executable else [], "markers": {},
            "isolated": path == executable,
        }

    monkeypatch.setattr(session, "read_python", probe)
    env, version, _ = session.inspect_python(repository="OWNER/PROJECT")
    assert Path(env["executable"]) == executable and env["isolated"]
    assert version("numpy") == "1.24.4"
    other, _, _ = session.inspect_python(repository="different-owner/project")
    assert other["executable"] == str(base)

    # Recovery can also use existing environments based on a manually browsed Python.
    monkeypatch.setattr(session, "available_pythons", lambda: [])
    recovered, _, _ = session.inspect_python(repository="owner/project")
    assert recovered["executable"] == str(executable)


def test_requirements_use_the_selected_implementation_marker(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        'example; implementation_version >= "3.12"\n', encoding="utf-8"
    )
    snapshot = inspect_repository(tmp_path, "3.12.0", lambda name: "1.0", {
        "implementation_version": "3.12.0"
    })
    checks = snapshot["dependency_check"]["requirements"]["checks"]
    assert checks[0]["status"] == "satisfied"


def report(executable, blockers, pending=(), revision="abc"):
    return {
        "repository": "owner/project",
        "github": {"revision": revision, "warnings": []},
        "environment": {"executable": executable, "packages_checked": True},
        "run_plan": {"options": [{
            "name": "Source installation", "kind": "default", "source": "README.md",
            "dependency_source": {"manifest": "requirements.txt"},
            "blockers": list(blockers), "pending": list(pending),
        }]},
    }


def package(name, reason="missing"):
    return {"kind": "dependency", "source": "requirements.txt", "package": name, "reason": reason}


def test_recheck_distinguishes_fixed_added_retained_and_unknown():
    before = report("old", [package("gone"), package("stays"), package("unclear")])
    after = report("selected", [package("stays", "version conflict"), package("new")], [package("unclear", "unknown")])
    result = compare_reports(before, after)
    assert result["status"] == "comparable" and result["environment_changed"]
    assert [item["package"] for item in result["cleared"]] == ["gone"]
    assert [item["package"] for item in result["added"]] == ["new"]
    assert [item["package"] for item in result["remaining"]] == ["stays"]
    assert [item["package"] for item in result["unverified"]] == ["unclear"]


def test_recheck_ignores_new_repository_and_warns_about_changed_revision():
    before = report("old", [package("gone")])
    changed = report("old", [], revision="def")
    assert compare_reports(before, changed) == {"status": "revision_changed"}
    changed["repository"] = "someone/different"
    assert compare_reports(before, changed) is None
