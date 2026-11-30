from io import BytesIO

from repohealth import github
from repohealth.inspection import inspect_repository
from repohealth.next_steps import next_steps


def test_standalone_script_reports_a_static_entry_without_executing_it(tmp_path):
    (tmp_path / "helper.py").write_text("def helper():\n    pass\n", encoding="utf-8")
    (tmp_path / "tool.py").write_text(
        'raise RuntimeError("This script must not be executed")\n'
        'if "__main__" == __name__:\n    pass\n', encoding="utf-8",
    )
    report = inspect_repository(tmp_path, "3.8.5")
    option, = report["run_plan"]["options"]
    assert (option["kind"], option["source"], option["line"]) == ("python_script", "tool.py", 2)
    assert option["script_entry"] and option["status"] == "needs_verification"
    assert next_steps(report) == []
    assert report["runtime_verification"] == "not_run"


def test_helpers_and_complex_documented_commands_do_not_become_entry_points(tmp_path):
    (tmp_path / "README.md").write_text(
        "~~~sh\npython helper.py && unrelated\npython ../outside.py\n~~~\n", encoding="utf-8",
    )
    (tmp_path / "helper.py").write_text('EXAMPLE = \'if __name__ == "__main__": ...\'\n', encoding="utf-8")
    report = inspect_repository(tmp_path, "3.8.5")
    option, = report["run_plan"]["options"]
    assert option["kind"] == "python_script"
    assert not option["script_entry"]


def test_github_script_fallback_reads_documented_and_regular_root_files(tmp_path, monkeypatch):
    contents = {
        "README.md": b"~~~sh\npython tools/report.py\n~~~\n",
        "tools/report.py": b"print('report')\n",
        "entry.py": b'if __name__ == "__main__":\n    pass\n',
    }
    monkeypatch.setattr(github, "default_revision", lambda name: (name, "a" * 40))
    monkeypatch.setattr(github, "fetch_file", lambda name, revision, path: contents.get(path.as_posix()))

    def open_listing(url, headers):
        assert url == "https://api.github.com/repos/team/project/git/trees/" + "a" * 40
        return BytesIO(b"""{"tree":[{"path":"entry.py","mode":"100644"},
            {"path":"link.py","mode":"120000"},{"path":"nested/other.py","mode":"100644"}],"truncated":false}""")

    monkeypatch.setattr(github, "open_github", open_listing)
    snapshot = github.stage_repository("team/project", tmp_path)
    assert set(snapshot["files"]) == {"README.md"}
    github.stage_python_scripts(snapshot, tmp_path)
    assert set(snapshot["files"]) == set(contents)
    report = inspect_repository(tmp_path, "3.8.5", file_status=snapshot["file_status"])
    options = report["run_plan"]["options"]
    assert [(item["name"], item["source"], item["line"]) for item in options] == [
        ("tools/report.py", "README.md", 2), ("entry.py", "entry.py", 1),
    ]
