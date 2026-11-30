import socket
import ssl
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

from repohealth import github, session
from repohealth.__main__ import main
from repohealth.inspection import inspect_repository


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
    assert set(requested) == set(files) | {"pyproject.toml", "requirements.txt", *github.RUNTIME_FILES}
    assert (tmp_path / "constraints" / "extra.in").read_bytes() == b"example>=2\n"


def test_cli_routes_github_link_through_shared_engine(monkeypatch, capsys):
    def inspect(target, *, remote, python_executable):
        assert python_executable == Path(sys.executable)
        return {"remote": remote, "target": target}

    monkeypatch.setattr(session, "inspect_target", inspect)
    assert main(["inspect", "https://github.com/owner/project", "--format", "json"]) == 0
    assert '"remote": true' in capsys.readouterr().out


@pytest.mark.parametrize("code, headers, status", [
    (404, {}, "missing"),
    (None, {}, "network_error"),
    (429, {}, "rate_limited"),
    (403, {"X-RateLimit-Remaining": "0"}, "rate_limited"),
    (403, {}, "access_denied"),
    (502, {}, "http_error"),
])
def test_remote_file_failure_is_not_reported_as_missing(tmp_path, monkeypatch, code, headers, status):
    monkeypatch.setattr(github, "default_revision", lambda name: (name, "a" * 40))

    def open_file(url):
        if url.endswith("/pyproject.toml"):
            if code is None:
                raise URLError("connection reset")
            raise HTTPError(url, code, status, headers, None)
        return BytesIO(b"")

    monkeypatch.setattr(github, "open_github", open_file)
    snapshot = github.stage_repository("owner/project", tmp_path)
    result = inspect_repository(tmp_path, "3.8.5", file_status=snapshot["file_status"])
    assert result["python"]["manifest_status"] == status
    assert result["python"]["status"] == "unknown"
    assert bool(snapshot["warnings"]) == (status != "missing")
    expected = "is missing" if status == "missing" else status
    assert expected in result["python"]["reason"]
    if status == "rate_limited":
        assert snapshot["file_status"]["requirements.txt"] == "skipped_after_rate_limit"


def test_remote_readme_failure_prevents_a_false_static_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(github, "default_revision", lambda name: (name, "a" * 40))

    def fetch(name, revision, path):
        if path.name == "README.md":
            raise github.GitHubError("Network error", "network_error")
        return b'[project]\nrequires-python = ">=3.8"\n' if path.name == "pyproject.toml" else None

    monkeypatch.setattr(github, "fetch_file", fetch)
    snapshot = github.stage_repository("owner/project", tmp_path)
    result = inspect_repository(tmp_path, "3.8.5", file_status=snapshot["file_status"])
    option, = result["run_plan"]["options"]
    assert result["python"]["status"] == "satisfied"
    assert result["runtime_verification"] == "not_run"
    assert result["hardware_evidence"]["status"] == "network_error"
    assert option["status"] == "needs_verification" and not option["blockers"]


def test_linked_manifest_failure_preserves_the_remote_cause(tmp_path, monkeypatch):
    monkeypatch.setattr(github, "default_revision", lambda name: (name, "a" * 40))

    def fetch(name, revision, path):
        if path.as_posix() == "deps/extra.txt":
            raise github.GitHubError("Rate limited", "rate_limited")
        return b"-r deps/extra.txt\n" if path.as_posix() == "requirements.txt" else None

    monkeypatch.setattr(github, "fetch_file", fetch)
    snapshot = github.stage_repository("owner/project", tmp_path)
    result = inspect_repository(tmp_path, "3.8.5", file_status=snapshot["file_status"])
    issue, = result["dependency_check"]["requirements"]["issues"]
    assert issue["reason"] == "Included manifest deps/extra.txt is rate_limited."


@pytest.mark.parametrize("factory, category", [
    (lambda: socket.gaierror("DNS failed"), "dns_error"),
    (lambda: socket.timeout("timed out"), "timeout"),
    (lambda: ssl.SSLCertVerificationError("certificate failed"), "tls_certificate"),
    (lambda: ssl.SSLError("TLS negotiation failed"), "tls_error"),
    (lambda: OSError("Tunnel connection failed: 407 https://proxy-user:proxy-pass@example.invalid"), "proxy_error"),
])
def test_network_diagnostics_have_stage_and_omit_underlying_message(factory, category):
    cause = factory()
    error = github.transport_error(URLError(cause), "raw.githubusercontent.com", "file retrieval")
    assert error.diagnostic == {
        "host": "raw.githubusercontent.com", "stage": "file retrieval", "category": category,
        "error_type": type(cause).__name__,
    }
    assert "proxy-user" not in str(error) and "proxy-pass" not in str(error)


def test_invalid_proxy_configuration_is_redacted(monkeypatch):
    def opener(*handlers):
        raise ValueError("Invalid proxy URL https://proxy-user:proxy-pass@example.invalid")

    monkeypatch.setattr(github, "build_opener", opener)
    with pytest.raises(github.GitHubError) as raised:
        github.default_revision("owner/project")
    assert raised.value.category == "proxy_error"
    assert raised.value.diagnostic["host"] == "github.com"
    assert "proxy-user" not in str(raised.value) and "proxy-pass" not in str(raised.value)


def test_mac_uses_native_trust_and_respects_explicit_ca_configuration(monkeypatch):
    monkeypatch.setattr(github.sys, "platform", "darwin")
    monkeypatch.setattr(github.sys, "version_info", (3, 13))
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.setitem(sys.modules, "truststore", SimpleNamespace(SSLContext=ssl.SSLContext))
    context = github.mac_tls_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    monkeypatch.setenv("SSL_CERT_FILE", "explicit-ca-bundle.pem")
    assert github.mac_tls_context() is None
