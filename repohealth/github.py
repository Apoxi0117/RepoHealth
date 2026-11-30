"""Retrieve a bounded set of public GitHub documentation and dependency files."""

import json
import os
import re
import socket
import ssl
import sys
from collections import deque
from http.client import HTTPException, InvalidURL
from pathlib import PurePosixPath, PureWindowsPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener

from .manifests import option_value, read_requirement_file
from .portable import installation_links
from .project_types import RUNTIME_FILES, manifest_links
from .python_scripts import MAX_SCRIPT_BYTES, MAX_SCRIPTS, documented_scripts, script_candidate
from .readme import read_hardware_notes, read_markdown

REPO_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}"
HOSTS = {"github.com", "raw.githubusercontent.com", "api.github.com"}
TEXT_DEPENDENCIES = {"", ".txt", ".in", ".pip", ".lock"}
MAX_FILE_BYTES = 512 * 1024
MAX_REQUESTS = 32
CONNECTION_ERRORS = {
    "network_error", "dns_error", "timeout", "proxy_error", "tls_certificate", "tls_error", "tls_configuration",
}


class GitHubError(ValueError):
    def __init__(self, message, category="invalid_response", *, host=None, stage=None, error_type=None):
        super().__init__(message)
        self.category = category
        self.diagnostic = {"host": host, "stage": stage, "category": category, "error_type": error_type} if host else None


def transport_error(error, host, stage):
    cause = error.reason if isinstance(error, URLError) else error
    category, detail = "network_error", "Connection interrupted"
    if isinstance(cause, (TimeoutError, socket.timeout)):
        category, detail = "timeout", "Connection timed out"
    elif isinstance(cause, socket.gaierror):
        category, detail = "dns_error", "DNS lookup failed"
    elif isinstance(cause, ssl.SSLCertVerificationError):
        category, detail = "tls_certificate", "TLS certificate verification failed"
    elif isinstance(cause, ssl.SSLError):
        category, detail = "tls_error", "TLS negotiation failed"
    elif isinstance(cause, InvalidURL) or (
        isinstance(cause, OSError) and str(cause).startswith("Tunnel connection failed:")
    ):
        category, detail = "proxy_error", "The HTTPS proxy tunnel failed"
    error_type = type(cause).__name__ if isinstance(cause, BaseException) else type(error).__name__
    return GitHubError(f"{detail} ({host}, {stage}, {error_type}).", category,
                       host=host, stage=stage, error_type=error_type)


def http_error(error, operation):
    headers = error.headers or {}
    host = urlsplit(error.filename or "").hostname
    if host not in HOSTS:
        host = "github.com" if operation == "repository discovery" else "raw.githubusercontent.com"
    diagnostic = {"host": host, "stage": operation, "error_type": "HTTPError"}
    if error.code == 407:
        return GitHubError(f"HTTPS proxy authentication failed ({host}, HTTP 407).", "proxy_error", **diagnostic)
    if error.code == 429 or (error.code == 403 and (
        headers.get("X-RateLimit-Remaining") == "0" or headers.get("Retry-After") is not None
    )):
        return GitHubError(f"GitHub rate limited {operation} (HTTP {error.code}).", "rate_limited", **diagnostic)
    if error.code in {401, 403}:
        return GitHubError(f"GitHub denied {operation} (HTTP {error.code}).", "access_denied", **diagnostic)
    return GitHubError(f"GitHub returned HTTP {error.code} during {operation}.", "http_error", **diagnostic)


class GitHubRedirects(HTTPRedirectHandler):
    def __init__(self, host, stage):
        self.host = host
        self.stage = stage

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            url = urlsplit(newurl)
            allowed = url.scheme == "https" and url.netloc in HOSTS
        except ValueError:
            allowed = False
        if not allowed:
            raise GitHubError("GitHub returned an unexpected redirect.",
                              host=self.host, stage=self.stage, error_type="UnexpectedRedirect")
        self.host = url.hostname
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def repository_name(value):
    value = value.strip()
    if "://" in value:
        try:
            url = urlsplit(value)
        except ValueError:
            raise GitHubError("Enter a public GitHub repository such as owner/project.") from None
        if url.scheme != "https" or url.netloc.lower() not in {"github.com", "www.github.com"}:
            raise GitHubError("Enter a public GitHub repository link.")
        value = url.path.strip("/")
    value = value[:-4] if value.endswith(".git") else value
    if not re.fullmatch(REPO_NAME, value) or value.split("/")[1] in {".", ".."}:
        raise GitHubError("Enter the repository home page or owner/project.")
    return value


def mac_tls_context():
    # Keep explicit CA configuration and the standard verified context on older source interpreters.
    if sys.platform == "darwin" and sys.version_info >= (3, 10) and not (
        os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR")
    ):
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return None


def open_github(url, headers=None):
    host = urlsplit(url).hostname
    stage = {"github.com": "repository discovery", "api.github.com": "file listing"}.get(host, "file retrieval")
    redirects = GitHubRedirects(host, stage)
    request = Request(url, headers={"User-Agent": "RepoHealth/0.1", **(headers or {})})
    try:
        context = mac_tls_context()
    except (ImportError, OSError) as error:
        error_type = type(error).__name__
        raise GitHubError(f"Could not initialize macOS system certificate verification ({host}, {stage}, {error_type}).",
                          "tls_configuration", host=host, stage=stage, error_type=error_type) from error
    try:
        # urllib's default ProxyHandler still reads macOS System Configuration.
        return build_opener(redirects, HTTPSHandler(context=context)).open(request, timeout=10)
    except HTTPError:
        raise
    except GitHubError:
        raise
    except (URLError, OSError, HTTPException) as error:
        raise transport_error(error, redirects.host, stage) from error
    except ValueError as error:
        # Internally built GitHub URLs are fixed. Invalid proxy settings can include credentials.
        raise GitHubError(f"Invalid HTTPS proxy configuration ({redirects.host}, {stage}).", "proxy_error",
                          host=redirects.host, stage=stage, error_type=type(error).__name__) from error


def read_head(stream):
    for _ in range(12):
        prefix = stream.read(4)
        if not re.fullmatch(rb"[0-9a-f]{4}", prefix):
            break
        length = int(prefix, 16)
        if length == 0:
            continue
        if length < 4:
            break
        record = stream.read(length - 4)
        if len(record) != length - 4:
            break
        head = re.fullmatch(rb"([0-9a-f]{40}) HEAD(?:\x00[^\n]*)?\n?", record)
        if head:
            return head[1].decode("ascii")
    raise GitHubError("Could not identify the repository default revision.")


def default_revision(name):
    url = f"https://github.com/{name}.git/info/refs?service=git-upload-pack"
    host = "github.com"
    try:
        with open_github(url, {"Git-Protocol": "version=0"}) as response:
            if response.headers.get_content_type() != "application/x-git-upload-pack-advertisement":
                raise GitHubError("GitHub did not return repository metadata.")
            path = urlsplit(response.geturl()).path
            canonical = re.fullmatch(rf"/({REPO_NAME})\.git/info/refs", path)
            return canonical[1] if canonical else name, read_head(response)
    except GitHubError as error:
        if error.diagnostic:
            raise
        raise GitHubError(str(error), error.category, host=host, stage="repository discovery",
                          error_type="InvalidGitResponse") from error
    except HTTPError as error:
        if error.code == 404:
            raise GitHubError("GitHub could not open this public repository (HTTP 404).", "repository_unavailable",
                              host=host, stage="repository discovery", error_type="HTTPError") from error
        raise http_error(error, "repository discovery") from error
    except (URLError, OSError, HTTPException) as error:
        raise transport_error(error, host, "repository discovery") from error


def safe_path(parent, value):
    if len(value) > 1 and value[0] in "'\"" and value[0] == value[-1]:
        value = value[1:-1]
    value = value.replace("\\", "/")
    if not value or value.startswith("/") or re.search(r'[:<>|?*"\x00-\x1f]|\$\{', value):
        return None
    parts = list(parent.parent.parts)
    for part in value.split("/"):
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part.rstrip(" .") != part or PureWindowsPath(part).is_reserved():
            return None
        else:
            parts.append(part)
    return PurePosixPath(*parts) if parts else None


def fetch_file(name, revision, path):
    host = "raw.githubusercontent.com"
    url = f"https://{host}/{name}/{revision}/{quote(path.as_posix())}"
    try:
        with open_github(url) as response:
            effective_host = urlsplit(getattr(response, "geturl", lambda: url)()).hostname
            if effective_host in HOSTS:
                host = effective_host
            data = response.read(MAX_FILE_BYTES + 1)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise http_error(error, "file retrieval") from error
    except (URLError, OSError, HTTPException) as error:
        raise transport_error(error, host, "file retrieval") from error
    if len(data) > MAX_FILE_BYTES:
        raise GitHubError("The file is too large to inspect.", "file_too_large")
    return data


def stage_repository(name, directory):
    name, revision = default_revision(repository_name(name))
    readme = PurePosixPath("README.md")
    base = PurePosixPath("requirements.txt")
    queue = deque([(readme, readme), (PurePosixPath("pyproject.toml"), PurePosixPath("pyproject.toml")), (base, base)])
    probes = deque((PurePosixPath(name), PurePosixPath(name)) for name in RUNTIME_FILES)
    seen, files, file_status, warnings, diagnostics = set(), {}, {}, [], []
    requests = 0
    stopped_on_rate_limit = False
    while (queue or probes) and requests < MAX_REQUESTS:
        optional = not queue
        path, local = (probes if optional else queue).popleft()
        key = path.as_posix()
        local_key = local.as_posix()
        if key in seen or local_key in files:
            continue
        seen.add(key)
        requests += 1
        try:
            data = fetch_file(name, revision, path)
        except GitHubError as error:
            file_status[local_key] = error.category
            warnings.append(f"{key}: {error}")
            if error.diagnostic and error.diagnostic not in diagnostics:
                diagnostics.append(error.diagnostic)
            if error.category == "rate_limited":
                stopped_on_rate_limit = True
                break
            if optional and error.category in CONNECTION_ERRORS:
                break
            continue
        if data is None:
            file_status[local_key] = "missing"
            if path == readme:
                queue.append((PurePosixPath("readme.md"), readme))
            continue
        target = directory.joinpath(*local.parts)
        if target.exists() or any(parent.is_file() for parent in target.parents):
            file_status[local_key] = "path_conflict"
            warnings.append(f"{key}: conflicting document path.")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            file_status[local_key] = "invalid_encoding"
            warnings.append(f"{key}: this file is not readable UTF-8 text.")
            continue
        if b"\0" in data:
            file_status[local_key] = "invalid_text"
            warnings.append(f"{key}: this file is not a text manifest.")
            continue
        target.write_bytes(data)
        files[local_key] = key
        file_status[local_key] = "read"
        if local.suffix.lower() == ".md":
            text, status = read_markdown(directory, local)
            links = [(value, None) for value in manifest_links(text)]
            if local == readme:
                _, modes, root_installs = read_hardware_notes(text, status)
                links.extend((value, {".md"}) for value in installation_links(text))
                installs = root_installs + [item for mode in modes for item in mode["installations"]]
                links.extend((item["path"], TEXT_DEPENDENCIES) for item in installs if item["kind"] == "requirements")
        elif path.suffix.lower() in TEXT_DEPENDENCIES:
            lines, _ = read_requirement_file(directory, local)
            links = []
            for _, text in lines:
                if text.startswith("-"):
                    option, value = option_value(text)
                    if option in ("-r", "--requirement", "-c", "--constraint"):
                        links.append((value, TEXT_DEPENDENCIES))
        else:
            links = []
        for value, suffixes in links:
            included = safe_path(path, value)
            if included is not None and (suffixes is None or included.suffix.lower() in suffixes):
                queue.append((included, included))
    skipped = {local.as_posix() for path, local in (*queue, *probes)
               if path.as_posix() not in seen and local.as_posix() not in files}
    if skipped:
        if stopped_on_rate_limit:
            file_status.update(dict.fromkeys(skipped, "skipped_after_rate_limit"))
            warnings.append("Remaining files were skipped after GitHub rate limited the inspection.")
        elif requests >= MAX_REQUESTS:
            file_status.update(dict.fromkeys(skipped, "request_limit"))
            warnings.append("Some files exceeded the inspection request limit.")
        else:
            file_status.update(dict.fromkeys(skipped, "skipped_after_connection_error"))
    return {"name": name, "revision": revision, "files": files, "file_status": file_status,
            "warnings": warnings, "diagnostics": diagnostics, "requests": requests}


def root_python_files(name, revision):
    host = "api.github.com"
    stage = "file listing"
    url = f"https://{host}/repos/{name}/git/trees/{revision}"
    try:
        with open_github(url, {"Accept": "application/vnd.github+json"}) as response:
            data = response.read(MAX_FILE_BYTES + 1)
    except HTTPError as error:
        raise http_error(error, stage) from error
    except (OSError, HTTPException) as error:
        raise transport_error(error, host, stage) from error
    if len(data) > MAX_FILE_BYTES:
        raise GitHubError("The repository file listing exceeds the inspection limit.", "file_too_large",
                          host=host, stage=stage)
    try:
        listing = json.loads(data)
    except (ValueError, RecursionError):
        listing = None
    if not isinstance(listing, dict) or not isinstance(listing.get("tree"), list):
        raise GitHubError("GitHub returned an unreadable repository listing.", host=host, stage=stage)
    if listing.get("truncated"):
        raise GitHubError("GitHub returned a truncated repository listing.", "file_too_large", host=host, stage=stage)
    paths = []
    for entry in listing["tree"]:
        if not isinstance(entry, dict) or entry.get("mode") not in ("100644", "100755"):
            continue
        filename = entry.get("path")
        if not isinstance(filename, str) or "/" in filename or "\\" in filename or not script_candidate(filename):
            continue
        path = safe_path(PurePosixPath("README.md"), filename)
        if path is not None:
            paths.append(path)
    return sorted(paths, key=lambda path: (path.name != "__main__.py", path.name.casefold()))


def stage_python_scripts(snapshot, directory):
    """Use the remaining inspection budget on scripts only when no standard plan was found."""
    name, revision = snapshot["name"], snapshot["revision"]
    files, status = snapshot["files"], snapshot["file_status"]
    candidates = {}
    readme, _ = read_markdown(directory, "README.md")
    for source, _, target in documented_scripts(directory, readme):
        path = safe_path(PurePosixPath(source), target)
        if path is not None and script_candidate(path.name):
            candidates[path] = None
    if snapshot["requests"] < MAX_REQUESTS and "rate_limited" not in status.values():
        snapshot["requests"] += 1
        try:
            for path in root_python_files(name, revision):
                candidates.setdefault(path, None)
        except GitHubError as error:
            status["repository file listing"] = error.category
            snapshot["warnings"].append(str(error))
            if error.diagnostic and error.diagnostic not in snapshot["diagnostics"]:
                snapshot["diagnostics"].append(error.diagnostic)
            if error.category == "rate_limited":
                return
    else:
        return
    remaining = min(MAX_SCRIPTS, MAX_REQUESTS - snapshot["requests"])
    if len(candidates) > remaining:
        status["script scan"] = "request_limit"
    for path in list(candidates)[:remaining]:
        snapshot["requests"] += 1
        key = path.as_posix()
        target = directory.joinpath(*path.parts)
        if target.exists() or any(parent.is_file() for parent in target.parents):
            continue
        try:
            content = fetch_file(name, revision, path)
        except GitHubError as error:
            status[key] = error.category
            if error.category in CONNECTION_ERRORS | {"rate_limited"}:
                snapshot["warnings"].append(str(error))
                if error.diagnostic and error.diagnostic not in snapshot["diagnostics"]:
                    snapshot["diagnostics"].append(error.diagnostic)
                break
            continue
        if content is None or len(content) > MAX_SCRIPT_BYTES:
            status[key] = "missing" if content is None else "file_too_large"
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        status[key] = "read"
        files[key] = key
