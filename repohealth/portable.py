"""Find self-contained builds in local installation documentation."""

import platform
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import hardware, macos
from .dependencies import included_path
from .hardware import UNKNOWN
from .readme import markdown_heading, markdown_lines, read_markdown

LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\(([^()\s]+)\)")
INSTALL_DOC = re.compile(r"\b(?:install(?:ation)?|setup|portable)\b|安装|便携", re.IGNORECASE)
PORTABLE_HEADING = re.compile(
    r"(?:Windows Portable(?: builds?)?|(?:[\w.-]+ )?Portable for Windows)", re.IGNORECASE
)
BUNDLED_PYTHON = re.compile(
    r"\b(?:embedded|bundled|includes|ships|comes with|built-in)\b[^.!?]{0,50}\bPython\b",
    re.IGNORECASE,
)
PORTABLE_INTERPRETER = re.compile(r"python_embedd?ed[/\\]python\.exe\b", re.IGNORECASE)
CPU_SUPPORT = re.compile(r"\bCPU[- ]only\b|\bCPU alone\b", re.IGNORECASE)
NEGATED_SUPPORT = re.compile(
    r"\b(?:no|not|cannot|can't|won't|doesn't|does not|unsupported)\b", re.IGNORECASE
)
VENDOR_NAMES = {"intel": "Intel", "nvidia": "NVIDIA", "amd": "AMD", "cpu": "CPU"}
VENDORS = {
    "intel": re.compile(r"\b(?:Intel|Arc)\b", re.IGNORECASE),
    "nvidia": re.compile(r"\b(?:NVIDIA|GeForce|Quadro)\b", re.IGNORECASE),
    "amd": re.compile(r"\b(?:AMD|Radeon|Advanced Micro Devices)\b", re.IGNORECASE),
}


def windows_host():
    return sys.platform == "win32"


def windows_executable(readme):
    native = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64",
              "aarch64": "arm64", "x86": "x86", "i386": "x86"}.get(platform.machine().lower())
    if not native:
        return None
    matches = []
    for number, line, language in markdown_lines(readme):
        cells = line.strip().strip("|").split("|")
        if language is not None or len(cells) != 2:
            continue
        link = LINK.fullmatch(cells[0].strip())
        description = cells[1]
        if not link or not re.search(r"\bWindows\b", description, re.I) or not re.search(
            rf"\bstandalone\b.*\b{native}\b", description, re.I
        ):
            continue
        try:
            url = urlsplit(link[2])
            if url.scheme != "https" or not url.hostname or url.username is not None or not url.path.lower().endswith(".exe"):
                continue
        except ValueError:
            continue
        matches.append(("recommended" in description.lower(), number, link[2]))
    if not matches:
        return None
    _, number, url = max(matches, key=lambda item: item[0])
    return standalone_option("Windows", number, url)


def macos_executable(readme):
    arch = {"arm64": r"arm64|aarch64|Apple Silicon", "x86_64": r"x86_64|x64|Intel"}.get(macos.native_arch())
    if not arch:
        return None
    version = platform.mac_ver()[0]
    host = tuple(int(part) for part in version.split(".")) if re.fullmatch(r"\d+(?:\.\d+)*", version) else ()
    matches = []
    for number, line, language in markdown_lines(readme):
        link_cell, separator, description = line.strip().strip("|").partition("|")
        link = LINK.fullmatch(link_cell.strip())
        if (language is not None or not link or not separator or "|" in description
                or not re.search(r"\b(?:macOS|Mac OS X)\b", description, re.I)
                or not re.search(r"\bstandalone\b", description, re.I)
                or not re.search(rf"\b(?:Universal(?:2)?|{arch})\b", description, re.I)
                or NEGATED_SUPPORT.search(description)):
            continue
        minimum = re.search(r"\b(\d+(?:\.\d+)*)\s*\+", description)
        if minimum:
            required = tuple(int(part) for part in minimum[1].split("."))
            if not host or (host + (0,) * len(required))[:len(required)] < required:
                continue
        try:
            url = urlsplit(link[2])
        except ValueError:
            continue
        if url.scheme == "https" and url.hostname and url.username is None and not url.path.endswith("/"):
            matches.append(("recommended" in description.lower(), number, link[2]))
    if not matches:
        return None
    _, number, url = max(matches, key=lambda item: item[0])
    return standalone_option("macOS", number, url)


def standalone_option(platform_name, number, url):
    reason = f"The project lists a standalone {platform_name} executable for this system architecture."
    return {
        "name": f"{platform_name} standalone executable",
        "kind": "portable",
        "source": "README.md",
        "line": number,
        "status": "needs_verification",
        "dependency_source": None,
        "blockers": [],
        "pending": [
            {"kind": "portable", "source": "README.md", "line": number, "reason": reason},
            {"kind": "launch", "source": "README.md", "line": number,
             "reason": "Verify that this release launches on your computer."},
        ],
        "portable": {
            "vendor": None,
            "python": "independent",
            "python_source": {"source": "README.md", "line": number},
            "adapter_match": "platform_match",
            "adapters": [],
            "download_url": url,
        },
    }


def installation_links(readme):
    for _, line, language in markdown_lines(readme):
        if language is not None:
            continue
        for label, target in LINK.findall(line):
            try:
                url = urlsplit(target)
            except ValueError:
                continue
            if url.scheme or url.netloc or url.query or not INSTALL_DOC.search(f"{label} {target}"):
                continue
            yield unquote(url.path)


def installation_documents(root, readme):
    seen = {Path("README.md")}
    yield "README.md", readme
    for target in installation_links(readme):
        path = included_path(root, Path("README.md"), target)
        if path is None or path.suffix.lower() != ".md" or path in seen:
            continue
        seen.add(path)
        text, _ = read_markdown(root, path)
        if text is not None:
            yield path.as_posix(), text


def portable_sections(text):
    level = None
    section = []
    for number, line, language in markdown_lines(text):
        heading = markdown_heading(line) if language is None else None
        if heading:
            heading_level = len(heading[1])
            if level is not None and heading_level <= level:
                yield section
                level, section = None, []
            if level is None and PORTABLE_HEADING.fullmatch(heading[2].strip()):
                level = heading_level
            continue
        if level is not None:
            section.append((number, line.strip(), language))
    if level is not None:
        yield section


def download_url(line):
    cells = line.strip("|").split("|")
    if len(cells) < 2:
        return None
    vendor = cells[0].strip().lower()
    link = LINK.search(cells[1])
    if vendor not in VENDORS or not link:
        return None
    try:
        url = urlsplit(link[2])
        if url.scheme == "https" and url.hostname and url.username is None:
            return vendor, link[2]
    except ValueError:
        pass
    return None


def documented_builds(root, readme):
    seen = set()
    for source, text in installation_documents(root, readme):
        for section in portable_sections(text):
            positive = [(n, line, lang) for n, line, lang in section if not NEGATED_SUPPORT.search(line)]
            python_line = next((n for n, line, _ in positive if PORTABLE_INTERPRETER.search(line)), None)
            if python_line is None:
                python_line = next((n for n, line, lang in positive
                                    if lang is None and BUNDLED_PYTHON.search(line)), None)
            if python_line is None:
                continue
            cpu_line = next((n for n, line, lang in positive if lang is None and CPU_SUPPORT.search(line)), None)
            if cpu_line is not None and ("cpu", None) not in seen:
                seen.add(("cpu", None))
                yield "cpu", source, cpu_line, python_line, None
            for number, line, language in section:
                download = download_url(line) if language is None and line.startswith("|") else None
                if download and download not in seen:
                    seen.add(download)
                    vendor, url = download
                    yield vendor, source, number, python_line, url


def add_portable_options(plan, root, readme):
    if not readme:
        return
    windows = windows_host()
    if sys.platform == "darwin":
        builds = []
        executable = macos_executable(readme)
    else:
        builds = list(documented_builds(root, readme))
        executable = windows_executable(readme) if windows else None
    if not builds and not executable:
        return
    adapters = hardware.detect_display_adapters() if windows and builds else UNKNOWN
    options = []
    for vendor, source, line, python_line, url in builds:
        matched = [
            name for name in adapters if VENDORS[vendor].search(name)
        ] if vendor != "cpu" and adapters != UNKNOWN else []
        if not windows:
            match, reason = "unknown", "This build targets Windows."
        elif vendor == "cpu":
            match, reason = "cpu_documented", "The documentation describes CPU-only execution."
        elif matched:
            match, reason = "vendor_match", "Windows reported a graphics adapter from the listed vendor."
        elif adapters == UNKNOWN:
            match, reason = "unknown", "Windows graphics adapters could not be confirmed."
        else:
            match, reason = "not_detected", "Windows did not report a matching graphics adapter."
        option = {
            "name": f"Windows Portable ({VENDOR_NAMES[vendor]})",
            "kind": "portable",
            "source": source,
            "line": line,
            "status": "needs_verification",
            "dependency_source": None,
            "blockers": [],
            "pending": [
                {"kind": "portable", "source": source, "line": line, "reason": reason},
                {"kind": "launch", "source": source, "line": line,
                 "reason": "Verify that CPU execution launches on this computer." if vendor == "cpu"
                 else "Verify the build, driver requirements, and launch on this computer."},
            ],
            "portable": {
                "vendor": vendor,
                "python": "bundled",
                "python_source": {"source": source, "line": python_line},
                "adapter_match": match,
                "adapters": matched,
                "download_url": url,
            },
        }
        options.append(option)
    if executable:
        options.append(executable)
    priority = {"vendor_match": 0, "platform_match": 0, "cpu_documented": 1, "unknown": 2, "not_detected": 3}
    options.sort(key=lambda option: priority[option["portable"]["adapter_match"]])
    for option in plan["options"]:
        if option["kind"] == "default":
            option["name"] = "Source installation"
    plan["options"].extend(options)
    first = options[0]
    best_rank = priority[first["portable"]["adapter_match"]]
    if best_rank < 2 and sum(priority[item["portable"]["adapter_match"]] == best_rank for item in options) == 1:
        plan["portable_to_check"] = {key: first[key] for key in ("name", "source", "line")}
