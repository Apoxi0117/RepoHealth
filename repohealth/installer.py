"""Prepare a fresh project environment from validated package declarations."""

import json
import locale
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory, mkdtemp
from urllib.request import Request, urlopen

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import InvalidSdistFilename, canonicalize_name, parse_sdist_filename
from packaging.version import InvalidVersion, Version

from .solutions import DIST_NAME, solution_python


READY = ".repohealth-ready"
PYPI_INDEX = "https://pypi.org/simple"


class InstallCommandError(ValueError):
    def __init__(self, description, output):
        lines = [line.strip()[:320] for line in output.splitlines() if line.strip()]
        super().__init__(f"{description}失败。\n" + "\n".join(lines[-5:]))
        self.output = output


class SourceBuildRequired(ValueError):
    def __init__(self, name, version):
        super().__init__(f"{name} 需要源码构建。")
        self.name = name
        self.version = version


def missing_distribution(output):
    if re.search(r"certificate.verify.failed|problem confirming the ssl certificate|"
                 r"ProxyError|ConnectionError|ReadTimeoutError|ConnectTimeoutError", output, re.I):
        return None
    for line in output.splitlines():
        prefix = "ERROR: Could not find a version that satisfies the requirement "
        if not line.startswith(prefix):
            continue
        declaration = line[len(prefix):].split(" (from", 1)[0].strip()
        try:
            requirement = Requirement(declaration)
        except InvalidRequirement:
            return None
        if not requirement.url and len(requirement.name) <= 128:
            return requirement
    return None


def pypi_distribution_files(name):
    request = Request(f"{PYPI_INDEX}/{name}/", headers={"Accept": "application/vnd.pypi.simple.v1+json"})
    limit = 8 * 1024 * 1024
    with urlopen(request, timeout=8) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("PyPI 响应超过读取上限。")
    payload = json.loads(data)
    return payload.get("files", []) if isinstance(payload, dict) else []


def available_source(requirement, python):
    name = canonicalize_name(requirement.name)
    try:
        selected_python = Version(python)
        files = pypi_distribution_files(name)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(files, list):
        return None
    newest = None
    for file in files:
        if not isinstance(file, dict) or file.get("yanked"):
            continue
        filename = file.get("filename")
        requires = file.get("requires-python")
        if not isinstance(filename, str) or (requires is not None and not isinstance(requires, str)):
            continue
        try:
            package, version = parse_sdist_filename(filename)
            if package != name or not requirement.specifier.contains(version):
                continue
            if requires and not SpecifierSet(requires).contains(selected_python, prereleases=True):
                continue
        except (InvalidSdistFilename, InvalidSpecifier, InvalidVersion):
            continue
        if newest is None or version > newest:
            newest = version
    return newest


def prepared_root(repository, base, home):
    executable = solution_python(repository, base, home, mac=sys.platform == "darwin")
    return Path(executable).parent.parent.with_suffix(".prepared") if executable else None


def prepared_python(environment):
    return environment / ("bin/python3" if sys.platform == "darwin" else "Scripts/python.exe")


def pip_progress(line):
    line = line.strip()
    download = re.fullmatch(r"Progress (\d{1,16}) of (\d{1,16})", line)
    if download:
        received, total = map(int, download.groups())
        percent = min(100, received * 100 // total) if total else None
        return "第 2 步 / 共 4 步 · 正在下载依赖包", percent
    if line.startswith(("Building wheel for ", "Running setup.py install for ")):
        return "第 3 步 / 共 4 步 · 正在构建源码依赖", None
    if line.startswith("Installing collected packages"):
        return "第 3 步 / 共 4 步 · 正在安装依赖", None
    collecting = re.match(r"Collecting ([A-Za-z0-9][A-Za-z0-9_.-]*)", line)
    if collecting:
        return f"第 2 步 / 共 4 步 · 正在解析依赖 {collecting[1][:80]}", None
    if line.startswith("Downloading "):
        return "第 2 步 / 共 4 步 · 正在下载依赖包", None
    return None


def follow_progress(reader, process, timeout, progress):
    deadline = time.monotonic() + timeout
    partial = b""
    last_update = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)
        try:
            process.wait(timeout=min(0.2, remaining))
        except subprocess.TimeoutExpired:
            pass
        finished = process.returncode is not None
        latest = None
        while True:
            chunk = reader.read(65536)
            if not chunk:
                break
            *lines, partial = (partial + chunk).split(b"\n")
            partial = partial[-4096:]
            for line in lines:
                latest = pip_progress(line.decode("utf-8", errors="replace")) or latest
        if finished and partial:
            latest = pip_progress(partial.decode("utf-8", errors="replace")) or latest
        if latest and latest != last_update:
            progress(*latest)
            last_update = latest
        if finished:
            return


def run_install(command, directory, timeout, description, *, progress=None, capture=False):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    with TemporaryDirectory(prefix="repohealth-pip-log-") as logs:
        log = Path(logs) / "output.log"
        with log.open("wb") as output, log.open("rb") as reader, subprocess.Popen(
            command, cwd=directory, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ) as process:
            try:
                if progress:
                    follow_progress(reader, process, timeout, progress)
                else:
                    process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise ValueError(f"{description}超时，可以重试。") from None
            if process.returncode:
                reader.seek(max(0, log.stat().st_size - 6000))
                tail = reader.read().decode(locale.getpreferredencoding(False), errors="replace")
                raise InstallCommandError(description, tail)
            if capture:
                return reader.read(65536).decode("utf-8", errors="replace")


def install_dependencies(plan, progress=None, *, source_packages=()):
    if any(not DIST_NAME.fullmatch(name) for name in source_packages):
        raise ValueError("源码构建授权中含有无效的包名。")
    root = prepared_root(plan["repository"], plan["python"], plan["home"])
    if root is None or root.resolve() != root:
        raise ValueError("无法使用 RepoHealth 的项目环境目录。")
    root.mkdir(parents=True, exist_ok=True)
    if root.resolve() != root:
        raise ValueError("无法使用 RepoHealth 的项目环境目录。")

    environment = Path(mkdtemp(prefix="venv-", dir=root))
    executable = prepared_python(environment)
    try:
        if progress:
            progress("第 1 步 / 共 4 步 · 正在创建 Python 虚拟环境", None)
        run_install(
            [plan["python"], "-I", "-S", "-m", "venv", str(environment)],
            environment, 120, "创建 Python 虚拟环境",
        )
        with TemporaryDirectory(prefix="repohealth-install-") as directory:
            requirements = Path(directory) / "requirements.txt"
            requirements.write_text("\n".join(plan["packages"]) + "\n", encoding="utf-8")
            pip = [str(executable), "-I", "-u", "-m", "pip", "--disable-pip-version-check", "--no-input", "install"]
            bar = "off"
            if progress:
                progress("第 2 步 / 共 4 步 · 正在解析依赖", None)
                try:
                    help_text = run_install([*pip, "--help"], environment, 10, "读取 pip 选项", capture=True)
                    if re.search(r"\[[^\[\]]{0,80}\braw\b[^\[\]]{0,80}\]", help_text):
                        bar = "raw"
                except (OSError, ValueError):
                    pass
            formats = ["--only-binary=:all:"]
            if source_packages:
                formats.append("--no-binary=" + ",".join(source_packages))
            try:
                run_install(
                    [*pip, "--progress-bar", bar, "--no-cache-dir", *formats, "--index-url", PYPI_INDEX,
                     "--requirement", str(requirements)],
                    environment, 600, "安装 Python 依赖", progress=progress,
                )
            except InstallCommandError as error:
                requirement = missing_distribution(error.output)
                if requirement is None or canonicalize_name(requirement.name) in source_packages:
                    raise
                if progress:
                    progress(f"第 2 步 / 共 4 步 · 正在查询 {requirement.name} 的发布文件", None)
                candidate = available_source(requirement, plan["version"])
                name = canonicalize_name(requirement.name)
                if candidate is not None:
                    raise SourceBuildRequired(name, str(candidate)) from None
                raise ValueError(
                    f"当前 Python {plan['version']} 环境找不到符合要求的 {requirement} 预编译包。"
                    "\n也未能在 PyPI 确认可用的源码包。\n\n" + str(error)
                ) from None
        (environment / READY).touch(exist_ok=False)
    except (ValueError, OSError):
        if environment.resolve() == environment and environment.parent == root:
            rmtree(environment, ignore_errors=True)
        raise
    return executable
