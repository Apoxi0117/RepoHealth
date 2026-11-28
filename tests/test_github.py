from io import BytesIO

import pytest

from repohealth import github, session
from repohealth.__main__ import main


@pytest.mark.parametrize("value", ["Comfy-Org/ComfyUI", "https://github.com/Comfy-Org/ComfyUI.git"])
def test_repository_name(value):
    assert github.repository_name(value) == "Comfy-Org/ComfyUI"


@pytest.mark.parametrize("value", [
    "http://github.com/owner/project", "https://github.com@elsewhere.invalid/x/y",
    "https://github.com/owner/project/tree/main", "name-only", "owner/..",
])
def test_reject_invalid_github_links(value):
    with pytest.raises(github.GitHubError):
        github.repository_name(value)


def test_reads_default_revision_from_git_metadata():
    sha = b"1a" * 20
    packet = sha + b" HEAD\0symref=HEAD:refs/heads/main\n"
    response = b"001e# service=git-upload-pack\n0000" + f"{len(packet) + 4:04x}".encode() + packet
    assert github.read_head(BytesIO(response)) == sha.decode()
    with pytest.raises(github.GitHubError):
        github.read_head(BytesIO(b"<html>"))


def test_remote_snapshot_fetches_only_relevant_text(tmp_path, monkeypatch):
    sha = "a" * 40
    files = {
        "README.md": b"[Installation](docs/installation.md)\n[Install](https://example.invalid/setup.md)\n"
                     b"## CPU mode\nRequirements file: dep/cpu.txt\n",
        "dep/cpu.txt": b"-r ../constraints/extra.in\n-r ../../private.txt\n-r program.exe\n",
        "constraints/extra.in": b"example>=2\n",
        "docs/installation.md": b"# Windows Portable\n",
    }
    requested = []
    monkeypatch.setattr(github, "default_revision", lambda name: (name, sha))

    def fetch(name, revision, path):
        assert name == "owner/repo" and revision == sha
        requested.append(path.as_posix())
        return files.get(path.as_posix())

    monkeypatch.setattr(github, "fetch_file", fetch)
    snapshot = github.stage_repository("owner/repo", tmp_path)
    assert set(snapshot["files"]) == set(files)
    assert set(requested) == set(files) | {"pyproject.toml", "requirements.txt"}
    assert (tmp_path / "constraints" / "extra.in").read_bytes() == b"example>=2\n"


def test_cli_routes_github_link_through_shared_engine(monkeypatch, capsys):
    monkeypatch.setattr(session, "inspect_target", lambda target, *, remote: {"remote": remote, "target": target})
    assert main(["inspect", "https://github.com/owner/project", "--format", "json"]) == 0
    assert '"remote": true' in capsys.readouterr().out
