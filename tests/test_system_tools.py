from pathlib import Path

import pytest

from repohealth import system_tools
from repohealth.inspection import inspect_repository


@pytest.mark.skipif(system_tools.sys.platform != "win32", reason="Windows executable search")
@pytest.mark.parametrize("available", [True, False])
def test_explicit_ffmpeg_is_checked_and_optional_ffmpeg_is_not(tmp_path, monkeypatch, available):
    monkeypatch.setattr(system_tools.hardware, "find_tool", lambda name: Path(name) if available else None)
    monkeypatch.setattr(system_tools, "find_registered_tool", lambda name: None)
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
