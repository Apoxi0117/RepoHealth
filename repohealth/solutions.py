"""Build copyable shell instructions from checked, structured inputs."""

import hashlib
import re
from pathlib import PurePosixPath, PureWindowsPath
from shlex import quote
from urllib.parse import urlsplit

from packaging.utils import canonicalize_name

from .readme import SHELL_FENCES, markdown_lines

DIST_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
INSTALL_PACKAGE = re.compile(
    r"(?:\$\s+)?(?:(?:python3?|py)\s+-m\s+)?pip3?\s+install\s+"
    r"(?:(?:-U|--upgrade)\s+)?([A-Za-z0-9][A-Za-z0-9_.-]*)"
)


def named_installation(project, readme):
    if not project or not readme:
        return None
    name = project.get("name")
    urls = project.get("urls", {})
    if not isinstance(name, str) or not DIST_NAME.fullmatch(name) or not isinstance(urls, dict):
        return None
    repositories = []
    for value in urls.values():
        if not isinstance(value, str):
            continue
        try:
            url = urlsplit(value)
        except ValueError:
            continue
        if url.scheme == "https" and url.netloc.lower() == "github.com":
            slug = url.path.strip("/").split("/")
            if len(slug) == 2:
                repositories.append("/".join(slug).lower())
    for number, line, language in markdown_lines(readme):
        if language is not None and language not in SHELL_FENCES:
            continue
        text = line.strip()
        if language is None:
            if text.startswith("`") and text.endswith("`"):
                text = text[1:-1]
            elif not line.startswith(("    ", "\t")):
                continue
        match = INSTALL_PACKAGE.fullmatch(text)
        if match and canonicalize_name(match[1]) == canonicalize_name(name):
            return {"package": name, "source": "README.md", "line": number, "repositories": repositories}
    return None


def windows_path(value):
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        return None
    path = PureWindowsPath(value)
    return path if path.is_absolute() and re.fullmatch(r"[A-Za-z]:", path.drive) else None


def powershell_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def shell_literal(value):
    return quote(str(value))


def mac_path(value):
    if not isinstance(value, str) or not value.startswith("/") or any(ord(char) < 32 for char in value):
        return None
    return PurePosixPath(value)


def environment_label(project, *, mac=False):
    path_type = PurePosixPath if mac else PureWindowsPath
    return re.sub(r"[^A-Za-z0-9-]", "-", path_type(project).name).strip("-")[:30] or "project"


def solution_python(project, base, solution_home, *, mac=False):
    parse_path = mac_path if mac else windows_path
    home, python = parse_path(solution_home), parse_path(base)
    if not home or not python:
        return None
    label = environment_label(project, mac=mac)
    identity = f"{project}\0{python}"
    digest = hashlib.sha256((identity if mac else identity.casefold()).encode()).hexdigest()[:10]
    venv = home / "RepoHealth" / "Environments" / f"{label}-{digest}"
    return venv / ("bin/python3" if mac else "Scripts/python.exe")


def install_solution(report, option):
    if report["python"].get("status") != "satisfied":
        return None
    environment = report.get("environment", {})
    mac = environment.get("platform") == "macos"
    parse_path = mac_path if mac else windows_path
    path_type = PurePosixPath if mac else PureWindowsPath
    python_name = r"python(?:3(?:\.\d+)?)?" if mac else r"python\.exe"
    python = parse_path(environment.get("executable"))
    if not python or not re.fullmatch(python_name, python.name.lower()):
        return None
    literal = shell_literal if mac else powershell_literal
    prefix = "" if mac else "& "
    github = report.get("github")
    manifest = option.get("dependency_source")
    package = report.get("named_installation")
    if github and package and github["name"].lower() in package["repositories"]:
        name = package["package"]
        if not DIST_NAME.fullmatch(name):
            return None
        arguments = literal(name)
        evidence = package
    elif not github and manifest and manifest["status"] == "checked":
        root = parse_path(report.get("repository"))
        relative = path_type(manifest["manifest"])
        if (not root or relative.anchor or ".." in relative.parts or ":" in str(relative)
                or relative.suffix.lower() not in {".txt", ".in", ".pip", ".lock"}):
            return None
        path = parse_path(str(root / relative))
        if not path:
            return None
        arguments = f"-r {literal(path)}"
        evidence = {"source": manifest["manifest"]}
    else:
        return None

    if environment.get("isolated"):
        return {
            "command": f"{prefix}{literal(python)} -m pip install {arguments}",
            "after": "完成后回到 RepoHealth 点「重新检查」。",
            "evidence": evidence,
        }
    executable = solution_python(
        report["repository"], str(python), environment.get("solution_home"), mac=mac,
    )
    if not executable:
        return None
    venv = executable.parent.parent
    install = f"{prefix}{literal(executable)} -m pip install {arguments}"
    setup = [
        f"if [ ! -x {literal(executable)} ]; then",
        f"    {literal(python)} -m venv {literal(venv)}",
        "fi &&",
    ] if mac else [
        f"if (-not (Test-Path -LiteralPath {powershell_literal(executable)} -PathType Leaf)) {{",
        f"    & {powershell_literal(python)} -m venv {powershell_literal(venv)}",
        "    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }",
        "}",
    ]
    return {
        "command": "\n".join([*setup, install]),
        "after": "命令会为项目建一个独立环境。安装完成后，点「用新环境复查」。",
        "environment": str(executable),
        "evidence": evidence,
    }
