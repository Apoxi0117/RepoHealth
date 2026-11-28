from repohealth import dependencies
from repohealth.inspection import inspect_repository


def write(root, filename, text):
    path = root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def installed(monkeypatch, **versions):
    def version(name):
        if name not in versions:
            raise dependencies.metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(dependencies.metadata, "version", version)


def test_nested_requirements_constraints_and_markers(tmp_path, monkeypatch):
    installed(monkeypatch, demo="2.5", ready="1.0")
    write(tmp_path, "requirements.txt", "-r configs/base.txt\n-c pins.txt\nabsent>=1\n")
    write(tmp_path, "configs/base.txt", 'demo>=2\nready; python_version < "3.10"\n'
          'skipped; python_version >= "3.10"\n')
    write(tmp_path, "pins.txt", 'demo<2.5\nother==1\n')

    result = inspect_repository(tmp_path, "3.8.5")["dependency_check"]["requirements"]
    checks = {entry["name"]: entry for entry in result["checks"]}
    assert set(checks) == {"absent", "demo", "ready", "skipped"}
    assert checks["demo"]["status"] == "unsatisfied"
    assert checks["demo"]["installed_version"] == "2.5"
    assert checks["demo"]["source"] == "configs/base.txt"
    assert checks["demo"]["line"] == 1
    assert checks["demo"]["constraints"] == [
        {"source": "pins.txt", "line": 1, "declaration": "demo<2.5"}
    ]
    assert checks["ready"]["status"] == "satisfied"
    assert checks["skipped"]["status"] == "not_applicable"
    assert checks["absent"]["status"] == "missing"


def test_manifest_includes_stay_inside_repository(tmp_path, monkeypatch):
    installed(monkeypatch)
    repo = tmp_path / "repo"
    write(tmp_path, "outside.txt", "outside\n")
    write(repo, "requirements.txt", '-r folder/a.txt\n-r "../outside.txt"\n'
          '--requirement=https://example.invalid/r.txt\n-r ${VARIABLE}\n-r missing.txt\n')
    write(repo, "folder/a.txt", "-r ../requirements.txt\n-r ../leaf.txt\n")
    write(repo, "leaf.txt", "inside\n")
    result = inspect_repository(repo, "3.8.5")["dependency_check"]["requirements"]
    assert result["status"] == "partial"
    assert [entry["name"] for entry in result["checks"]] == ["inside"]
    assert {(issue["source"], issue["line"]) for issue in result["issues"]} == {
        ("folder/a.txt", 1), ("requirements.txt", 2), ("requirements.txt", 3),
        ("requirements.txt", 4), ("requirements.txt", 5),
    }


def test_pyproject_is_checked_separately(tmp_path, monkeypatch):
    installed(monkeypatch, example="2.5", extra="1.0")
    write(tmp_path, "requirements.txt", "example<2\n")
    write(tmp_path, "pyproject.toml", '[project]\ndependencies = ["example>=2", "extra[feature]", '
          '"linked @ https://example.invalid/file.whl", "bad!!"]\n'
          '[project.optional-dependencies]\ndev = ["not-requested"]\n')
    checks = inspect_repository(tmp_path, "3.8.5")["dependency_check"]
    assert checks["requirements"]["checks"][0]["status"] == "unsatisfied"
    assert [(entry.get("name"), entry["status"]) for entry in checks["pyproject"]["checks"]] == [
        ("example", "satisfied"), ("extra", "unknown"), ("linked", "unknown"), (None, "unknown"),
    ]
    assert checks["pyproject"]["checks"][0]["source"] == "pyproject.toml [project].dependencies[0]"


def test_dynamic_pyproject_dependencies_are_unknown(tmp_path):
    write(tmp_path, "pyproject.toml", '[project]\ndynamic = ["dependencies"]\n')
    check = inspect_repository(tmp_path, "3.8.5")["dependency_check"]["pyproject"]
    assert check["status"] == "unknown"
    assert check["issues"]
