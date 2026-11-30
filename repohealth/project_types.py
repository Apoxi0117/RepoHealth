"""Detect runtime entry points from repository files and probe local tools."""

import json
import os
import re
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from packaging.specifiers import SpecifierSet

from . import macos
from .dependencies import included_path
from .hardware import find_tool, run_executable
from .portable import installation_documents
from .readme import markdown_lines, read_markdown
from .run_plan import plan_status, source_reference


COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
OTHER_MANIFESTS = {"Cargo.toml": "Rust", "go.mod": "Go", "pom.xml": "Java / Maven",
                   "build.gradle": "Java / Gradle", "build.gradle.kts": "Java / Gradle",
                   "Gemfile": "Ruby", "composer.json": "PHP"}
RUNTIME_FILES = (*COMPOSE_FILES, "Dockerfile", "package.json", *OTHER_MANIFESTS)
VERSION = r"(?:0|[1-9]\d{0,7})(?:\.(?:0|[1-9]\d{0,7})){0,2}"
VERSION_OUTPUT = re.compile(r"v?(\d{1,8}\.\d{1,8}\.\d{1,8})(?:[-+][A-Za-z0-9.+-]+)?")


def manifest_links(text):
    for _, line, language in markdown_lines(text or ""):
        if language is not None:
            continue
        for target in re.findall(r"\[[^\]]+\]\(([^()\s]+)\)", line):
            try:
                url = urlsplit(target)
            except ValueError:
                continue
            path = unquote(url.path)
            if not (url.scheme or url.netloc or url.query) and PurePosixPath(path).name in RUNTIME_FILES:
                yield path


def runtime_manifests(directory, readme):
    paths = dict.fromkeys(Path(name) for name in RUNTIME_FILES)
    for source, text in installation_documents(directory, readme or ""):
        for link in manifest_links(text):
            path = included_path(directory, Path(source), link)
            if path is not None:
                paths.setdefault(path, None)
    for path in paths:
        text, status = read_markdown(directory, path)
        if status == "read":
            yield path, text


def node_range_matches(requirement, version):
    pieces = re.findall(r"\S+", re.sub(r"([<>=~^])\s+", r"\1", requirement))
    if not pieces:
        return None
    parts = []
    for piece in pieces:
        match = re.fullmatch(rf"(>=|<=|>|<|=|\^|~)?({VERSION})", piece)
        if not match:
            return None
        operator, release = match.groups()
        if operator in {"^", "~"}:
            values = list(map(int, release.split(".")))
            if operator == "~":
                pivot = min(len(values) - 1, 1)
            else:
                pivot = next((index for index, value in enumerate(values) if value), len(values) - 1)
            upper = values[:pivot] + [values[pivot] + 1]
            lower = values + [0] * (3 - len(values))
            upper += [0] * (3 - len(upper))
            parts.extend([">=" + ".".join(map(str, lower)), "<" + ".".join(map(str, upper))])
            continue
        if release.count(".") != 2:
            if operator == ">=":
                release += ".0" * (2 - release.count("."))
            elif operator is None or operator == "=":
                parts.append(f"=={release}.*")
                continue
            elif operator == "<":
                release += ".0" * (2 - release.count("."))
            else:
                return None
        parts.append(f"{'==' if operator in {None, '='} else operator}{release}")
    return SpecifierSet(",".join(parts)).contains(version)


def node_requirement_matches(requirement, version):
    """Compare supported npm version expressions and leave other expressions unresolved."""
    if len(requirement) > 240:
        return None
    results = [node_range_matches(branch, version) for branch in requirement.split("||")]
    return True if True in results else None if None in results else False


def local_tool(name, directory):
    executable = macos.find_command(name) if sys.platform == "darwin" else find_tool(name)
    if executable is None:
        return None
    try:
        executable = Path(executable)
        resolved = executable.resolve()
        return executable if directory not in (resolved, *resolved.parents) else None
    except (OSError, RuntimeError):
        return None


def version_from_tool(executable, *args, env=None, allow_suffix=False):
    if executable is None:
        return None
    result = run_executable(executable, *args, env=env)
    if not result or result[0]:
        return None
    raw = result[1].decode("utf-8", errors="replace").strip()
    match = VERSION_OUTPUT.fullmatch(raw)
    return match[1] if match and (allow_suffix or "-" not in raw) else None


def node_checks(package, source, executable, version):
    engines = package.get("engines")
    requirement = engines.get("node") if isinstance(engines, dict) else None
    checks = []
    if not executable:
        checks.append(("node", "blocked", "找不到 Node.js。安装后重新检查。"))
    elif not version:
        checks.append(("node", "pending", "找到了 Node.js，但版本命令未返回可识别的正式版版本。"))
    elif isinstance(requirement, str) and requirement.strip():
        requirement = requirement.strip()
        matches = node_requirement_matches(requirement, version)
        if matches is None:
            checks.append(("node", "pending", f"本机 Node.js {version}。项目声明的版本表达式超出当前检测范围。"))
        elif matches:
            checks.append(("node", "passed", f"Node.js {version} 符合项目声明的 {requirement}。"))
        else:
            checks.append(("node", "blocked", f"本机 Node.js {version}，项目要求 {requirement}。"))
    else:
        checks.append(("node", "passed", f"已检测到 Node.js {version}。项目没有声明 Node.js 版本范围。"))
    if any(package.get(key) for key in ("dependencies", "devDependencies", "optionalDependencies", "workspaces")):
        checks.append(("node_dependencies", "limited", "尚未验证 JavaScript 依赖、构建和启动。"))
    else:
        checks.append(("node_launch", "limited", "尚未验证构建和启动。"))
    return runtime_option("node", "Node.js", source, checks)


def docker_checks(manifest, docker):
    compose = manifest.name in COMPOSE_FILES
    checks = []
    if not docker:
        checks.append(("docker", "blocked", "在本机工具路径中找不到 Docker。安装并启动 Docker 后重新检查。"))
    else:
        env = {key: value for key, value in os.environ.items() if key.upper() not in {"DOCKER_CONTEXT", "DOCKER_HOST"}}
        if compose:
            version = version_from_tool(docker, "compose", "version", "--short", env=env, allow_suffix=True)
            detail = f"已检测到 Docker Compose {version}。" if version else "当前 Docker 的 Compose 组件无法使用。"
            checks.append(("docker_compose", "passed" if version else "blocked", detail))
        if sys.platform == "win32":
            hosts = ("npipe:////./pipe/docker_engine", "npipe:////./pipe/dockerDesktopLinuxEngine")
        else:
            hosts = ("unix:///var/run/docker.sock", f"unix://{Path.home() / '.docker/run/docker.sock'}")
        version = next((version for host in hosts if (version := version_from_tool(
            docker, "--host", host, "info", "--format", "{{.ServerVersion}}", env=env, allow_suffix=True
        ))), None)
        detail = f"本机 Docker 引擎 {version} 已响应。" if version else "常用的本机 Docker 连接未响应。启动 Docker 后重新检查。"
        checks.append(("docker_engine", "passed" if version else "blocked", detail))
    checks.append(("container_launch", "limited", "已识别容器配置。镜像、项目配置和服务启动尚未验证。"))
    return runtime_option("docker", "Docker Compose" if compose else "Docker", manifest.as_posix(), checks)


def runtime_option(kind, name, source, checks):
    blockers = [source_reference(key, source, text) for key, status, text in checks if status == "blocked"]
    pending = [source_reference(key, source, text) for key, status, text in checks if status == "pending"]
    return {
        "name": name, "kind": kind, "source": source, "status": plan_status(blockers, pending),
        "blockers": blockers, "pending": pending, "dependency_source": None,
        "notes": [text for _, status, text in checks if status in {"passed", "limited"}],
    }


def detect_runtime_options(directory, readme):
    options = []
    seen = set()
    suffix = ".exe" if sys.platform == "win32" else ""
    for path, text in runtime_manifests(directory, readme):
        if path.name in COMPOSE_FILES and re.search(r"""(?m)^(?:services|"services"|'services')[ \t]*:""", text):
            entry = ("compose", path.parent)
        elif path.name == "Dockerfile" and re.search(r"(?im)^\s*FROM\s+\S+", text):
            entry = ("dockerfile", path.parent)
            if ("compose", path.parent) in seen:
                continue
        elif path.name == "package.json":
            entry = ("node", path.parent)
        elif path.name in OTHER_MANIFESTS and text.strip():
            entry = (OTHER_MANIFESTS[path.name], path.parent)
        else:
            continue
        if entry in seen:
            continue
        seen.add(entry)
        name, _ = entry
        if name in {"compose", "dockerfile"}:
            options.append(docker_checks(path, local_tool("docker" + suffix, directory)))
        elif name == "node":
            try:
                package = json.loads(text)
            except (ValueError, RecursionError):
                package = None
            if not isinstance(package, dict):
                options.append(runtime_option("node", "Node.js", path.as_posix(), [
                    ("node_manifest", "pending", "找到了 package.json，但文件无法作为项目清单读取。"),
                ]))
                continue
            executable = local_tool("node" + suffix, directory)
            env = {key: value for key, value in os.environ.items() if key.upper() != "NODE_OPTIONS"}
            options.append(node_checks(package, path.as_posix(), executable, version_from_tool(executable, "--version", env=env)))
        else:
            options.append(runtime_option("unsupported", name, path.as_posix(), [
                ("unsupported_runtime", "pending", f"已识别 {name} 项目，当前版本未实现这类运行环境的检查。"),
            ]))
    return options
