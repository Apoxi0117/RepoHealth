from pathlib import Path

import pytest

from repohealth import system_tools
from repohealth.inspection import inspect_repository
from repohealth.session import recheck_ffmpeg


@pytest.mark.skipif(system_tools.sys.platform != "win32", reason="Windows executable search")
@pytest.mark.parametrize("available", [True, False])
def test_explicit_ffmpeg_is_checked_and_optional_ffmpeg_is_not(tmp_path, monkeypatch, available):
    monkeypatch.setattr(system_tools.hardware, "find_tool", lambda name: Path(name) if available else None)
    monkeypatch.setattr(system_tools, "find_registered_tool", lambda name: None)
    monkeypatch.setattr(system_tools.hardware, "run_executable", lambda *args, **kwargs: (0, b"ffmpeg version 7.1\n"))
    readme = tmp_path / "README.md"
    readme.write_text("FFmpeg is recommended.\n", encoding="utf-8")
    assert inspect_repository(tmp_path, "3.8.5")["system_tools"] == []
    readme.write_text(
        "It also requires the command-line tool [`ffmpeg`](https://example.invalid/) to be installed.\n",
        encoding="utf-8",
    )
    result = inspect_repository(tmp_path, "3.8.5")
    assert result["system_tools"][0]["status"] == ("satisfied" if available else "missing")
    assert any(x["kind"] == "system_tool" for x in result["run_plan"]["options"][0]["blockers"]) == (not available)


@pytest.mark.skipif(system_tools.sys.platform not in {"win32", "darwin"}, reason="desktop platforms")
def test_rechecking_ffmpeg_updates_only_its_finding(tmp_path, monkeypatch):
    if system_tools.sys.platform == "win32":
        monkeypatch.setattr(system_tools.hardware, "find_tool", lambda name: None)
        monkeypatch.setattr(system_tools, "find_registered_tool", lambda name: Path(name))
    else:
        monkeypatch.setattr(system_tools.macos, "find_command", lambda name: Path(name))
    launches = iter([None, (0, b"ffmpeg version 7.1.1-full_build\n"), (1, b"failed")])

    def run(tool, flag, *, timeout):
        assert tool.stem == "ffmpeg" and flag == "-version" and timeout == 5
        return next(launches)

    monkeypatch.setattr(system_tools.hardware, "run_executable", run)
    (tmp_path / "README.md").write_text("This project requires FFmpeg.\n", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("missing-repohealth-example==1.0\n", encoding="utf-8")
    initial = inspect_repository(tmp_path, "3.8.5")
    assert initial["system_tools"][0]["status"] == "unusable"
    updated = recheck_ffmpeg(initial)
    assert updated["system_tools"][0]["version"] == "7.1.1-full_build"
    option, = updated["run_plan"]["options"]
    assert option["status"] == "blocked"
    assert [item["kind"] for item in option["blockers"]] == ["dependency"]
    assert initial["system_tools"][0]["status"] == "unusable"
    failed = recheck_ffmpeg(updated)
    assert "version" not in failed["system_tools"][0]
    assert [item["kind"] for item in failed["run_plan"]["options"][0]["blockers"]] == ["dependency", "system_tool"]
