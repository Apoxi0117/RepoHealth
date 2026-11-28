"""Retrieve a bounded set of public GitHub documentation and dependency files."""

import re
from collections import deque
from pathlib import PurePosixPath, PureWindowsPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .manifests import option_value, read_requirement_file
from .portable import installation_links
from .readme import read_hardware_notes, read_markdown

REPO_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}"
HOSTS = {"github.com", "raw.githubusercontent.com"}
TEXT_DEPENDENCIES = {"", ".txt", ".in", ".pip", ".lock"}
MAX_FILE_BYTES = 512 * 1024
MAX_REQUESTS = 32


class GitHubError(ValueError):
    pass


class GitHubRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in HOSTS:
            raise GitHubError("GitHub returned an unexpected redirect.")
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


def open_github(url, headers=None):
    request = Request(url, headers={"User-Agent": "RepoHealth/0.1", **(headers or {})})
    return build_opener(GitHubRedirects()).open(request, timeout=10)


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
        head = re.fullmatch(rb"([0-9a-f]{40}) HEAD(?:\x00[^\n]*)?\n?", record)
        if head:
            return head[1].decode("ascii")
    raise GitHubError("Could not identify the repository default revision.")


def default_revision(name):
    url = f"https://github.com/{name}.git/info/refs?service=git-upload-pack"
    try:
        with open_github(url, {"Git-Protocol": "version=0"}) as response:
            if response.headers.get_content_type() != "application/x-git-upload-pack-advertisement":
                raise GitHubError("GitHub did not return repository metadata.")
            path = urlsplit(response.geturl()).path
            canonical = re.fullmatch(rf"/({REPO_NAME})\.git/info/refs", path)
            return canonical[1] if canonical else name, read_head(response)
    except HTTPError as error:
        if error.code in {401, 403, 404}:
            raise GitHubError("GitHub could not open this public repository.") from error
        raise GitHubError(f"GitHub returned HTTP {error.code}.") from error
    except (URLError, TimeoutError, OSError) as error:
        raise GitHubError("Could not reach GitHub. Check your connection and try again.") from error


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
    url = f"https://raw.githubusercontent.com/{name}/{revision}/{quote(path.as_posix())}"
    try:
        with open_github(url) as response:
            data = response.read(MAX_FILE_BYTES + 1)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise GitHubError(f"GitHub returned HTTP {error.code} while reading files.") from error
    except (URLError, TimeoutError, OSError) as error:
        raise GitHubError("GitHub file retrieval was interrupted. Try again.") from error
    if len(data) > MAX_FILE_BYTES:
        raise GitHubError("The file is too large to inspect.")
    return data


def stage_repository(name, directory):
    name, revision = default_revision(repository_name(name))
    readme = PurePosixPath("README.md")
    base = PurePosixPath("requirements.txt")
    queue = deque([(readme, readme), (PurePosixPath("pyproject.toml"), PurePosixPath("pyproject.toml")), (base, base)])
    seen, files, warnings = set(), {}, []
    requests = 0
    while queue and requests < MAX_REQUESTS:
        path, local = queue.popleft()
        key = path.as_posix()
        if key in seen or local.as_posix() in files:
            continue
        seen.add(key)
        requests += 1
        try:
            data = fetch_file(name, revision, path)
        except GitHubError as error:
            warnings.append(f"{key}: {error}")
            continue
        if data is None:
            if path == readme:
                queue.append((PurePosixPath("readme.md"), readme))
            continue
        target = directory.joinpath(*local.parts)
        if target.exists() or any(parent.is_file() for parent in target.parents):
            warnings.append(f"{key}: conflicting document path.")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            warnings.append(f"{key}: this file is not readable UTF-8 text.")
            continue
        if b"\0" in data:
            warnings.append(f"{key}: this file is not a text manifest.")
            continue
        target.write_bytes(data)
        files[local.as_posix()] = key
        if local == readme:
            text, status = read_markdown(directory, readme)
            _, modes, root_installs = read_hardware_notes(text, status)
            links = [(value, {".md"}) for value in installation_links(text)]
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
            if included is not None and included.suffix.lower() in suffixes:
                queue.append((included, included))
    if queue:
        warnings.append("Some linked files exceeded the inspection limit.")
    return {"name": name, "revision": revision, "files": files, "warnings": warnings}
