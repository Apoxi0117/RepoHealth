"""Locate documented setup requirements and hardware evidence."""

import re

from .manifests import read_manifest


TOPICS = {
    "gpu": re.compile(r"\b(?:GPUs?|NVIDIA|graphics cards?)\b|显卡", re.IGNORECASE),
    "vram": re.compile(r"\b(?:VRAM|video memory|GPU memory)\b|显存", re.IGNORECASE),
    "cuda": re.compile(r"\b(?:CUDA|cuDNN)\b", re.IGNORECASE),
}
MODE_HEADING = re.compile(
    r"(?:(?P<cpu>CPU(?:-only)? mode|CPU-only|CPU\s*模式)|"
    r"(?:GPU mode|NVIDIA GPU mode|CUDA mode|GPU\s*模式|CUDA\s*模式))"
    r"(?:\s*\([^()]+\))?",
    re.IGNORECASE,
)
SHELL_FENCES = {"", "bash", "sh", "shell", "console", "powershell", "pwsh", "cmd", "bat", "ps1"}
PATH_ARGUMENT = r"""(?:"[^"\r\n]+"|'[^'\r\n]+'|[^\s"'`;&|<>]+)"""
PIP_INSTALL = r"(?:\$\s+)?(?:(?:python3?|py)\s+-m\s+)?pip3?\s+install\s+"
REQUIREMENTS_LABEL = re.compile(
    rf"(?:requirements file|依赖清单)\s*[:：]\s*(?P<path>{PATH_ARGUMENT})", re.IGNORECASE
)
REQUIREMENTS_COMMAND = re.compile(
    rf"{PIP_INSTALL}(?:-r\s+|--requirement(?:\s+|=))(?P<path>{PATH_ARGUMENT})", re.IGNORECASE
)
PROJECT_COMMAND = re.compile(rf"{PIP_INSTALL}(?:(?:-e|--editable)\s+)?\.", re.IGNORECASE)
PROJECT_LABEL = re.compile(r"(?:dependencies|依赖)\s*[:：]\s*pyproject\.toml", re.IGNORECASE)
PIP_INSTALL_PREFIX = re.compile(PIP_INSTALL, re.IGNORECASE)
REQUIREMENTS_HEADING = re.compile(
    r"(?:(?:system|hardware|minimum)\s+)?requirements?|prerequisites|系统要求|硬件要求|最低配置|运行要求",
    re.IGNORECASE,
)
REQUIREMENT_WORDS = re.compile(r"\b(?:requires?|required|must|minimum)\b|至少|最低|必须|需要", re.I)
INSTALL_HEADING = re.compile(
    r"(?:installation(?: guide)?|install(?:ation)? instructions|install|setup|getting started|"
    r"prerequisites|(?:python |system )?requirements?|(?:install|run(?:ning)?) from source|"
    r"安装(?:说明|步骤|要求)?|源码安装|从源码(?:安装|运行)|环境要求|运行要求|快速开始)",
    re.I,
)
PLATFORM_HEADING = re.compile(
    r"(?:(?:install(?:ation)?|setup|run(?:ning)?)\s+(?:on|for)\s+|在\s*)?"
    r"(?P<platform>Windows|macOS|Linux)(?:\s*上(?:安装|运行))?",
    re.I,
)
PYTHON_DECLARATION = re.compile(
    r"(?:requires?\s+|use\s+|使用\s*|需要\s*|支持\s*)?Python\s*[:：]?\s*"
    r"(?:(?P<lower>\d{1,2}\.\d{1,2})\s*(?:[-–—~～]|to|至|到)\s*(?:Python\s+)?"
    r"(?P<upper_major>\d{1,2})\.(?P<upper_minor>\d{1,2})|"
    r"(?P<minimum>\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s*(?:\+|or (?:later|newer)|及以上|或更高版本))"
    r"(?:\s+is required|\s*执行以下命令)?[.]?",
    re.I,
)
PYTHON_PLATFORMS = {"windows": "win32", "macos": "darwin", "linux": "linux"}


def requirements_section(section):
    return section is None or REQUIREMENTS_HEADING.fullmatch(section) is not None


def possible_hardware_requirement(mention):
    return requirements_section(mention["section"]) or REQUIREMENT_WORDS.search(mention["text"]) is not None


def installation_entry(text, line, allow_labels):
    if allow_labels:
        text = re.sub(r"^[-*]\s+", "", text)
        if text.startswith("`") and text.endswith("`"):
            text = text[1:-1]
    requirements = REQUIREMENTS_COMMAND.fullmatch(text)
    if not requirements and allow_labels:
        requirements = REQUIREMENTS_LABEL.fullmatch(text)
    if requirements:
        return {"kind": "requirements", "line": line, "path": requirements["path"]}
    if PROJECT_COMMAND.fullmatch(text) or (allow_labels and PROJECT_LABEL.fullmatch(text)):
        return {"kind": "pyproject", "line": line, "path": "pyproject.toml"}
    if PIP_INSTALL_PREFIX.match(text):
        return {"kind": "unsupported", "line": line}
    return None


def read_markdown(directory, filename):
    content, status = read_manifest(directory, filename)
    if content is not None:
        try:
            return content.decode("utf-8-sig"), status
        except UnicodeDecodeError:
            status = "unreadable"
    return None, status


def read_hardware_notes(text, status):
    mentions, modes, installations = [], [], []
    if text is not None:
        mentions, modes, installations = scan_hardware_notes(text)
        status = "found" if mentions else "no_mentions"
    return {"source": "README.md", "status": status, "mentions": mentions}, modes, installations


def markdown_lines(text):
    fence = None
    language = None
    visible = re.sub(r"<!--[\s\S]*?(?:-->|$)", lambda match: " " + "\n" * match[0].count("\n"), text)
    for number, line in enumerate(visible.splitlines(), 1):
        fence_line = re.match(r"^ {0,3}(~{3,}|`{3,})(.*)$", line)
        if fence_line:
            marker, suffix = fence_line.groups()
            if fence is None:
                fence = marker
                language = suffix.strip().lower()
            elif marker.startswith(fence) and not suffix.strip():
                fence = None
                language = None
            continue
        yield number, line, language


def markdown_heading(line):
    return re.match(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*#*$", line)


def readme_python_requirements(text, platform):
    """Find explicit ranges and where they occur in installation prose."""
    sections, requirements = [], {}
    for number, line, language in markdown_lines(text or ""):
        if language is not None or re.match(r"^(?: {4}|\t)", line):
            continue
        heading = markdown_heading(line)
        if heading:
            level, title = len(heading[1]), heading[2].strip()
            while sections and sections[-1][0] >= level:
                sections.pop()
            system = PLATFORM_HEADING.fullmatch(title)
            scope = PYTHON_PLATFORMS[system["platform"].lower()] if system else None
            sections.append((level, scope, bool(system or INSTALL_HEADING.fullmatch(title))))
            continue
        if (not sections or not sections[-1][2] or any(level > 1 and not install for level, _, install in sections)
                or any(scope and scope != platform for _, scope, _ in sections)):
            continue
        prose = re.sub(r"^\s*[-*]\s+", "", line).replace("**", "").replace("`", "")
        for clause in re.split(r"[，。！？；;]|(?<=[.!?])\s+", prose):
            match = PYTHON_DECLARATION.fullmatch(clause.strip())
            if not match:
                continue
            if match["minimum"]:
                requirement = f">={match['minimum']}"
            else:
                upper = int(match["upper_major"]), int(match["upper_minor"])
                if tuple(map(int, match["lower"].split("."))) > upper:
                    continue
                requirement = f">={match['lower']},<{upper[0]}.{upper[1] + 1}"
            requirements.setdefault(requirement, number)
    return requirements


def scan_hardware_notes(text):
    section = None
    mentions, modes, active_modes = [], [], []
    installations = []
    for number, line, language in markdown_lines(text):
        excerpt = line.strip()
        if language is None or language in SHELL_FENCES:
            installation = installation_entry(excerpt, number, allow_labels=language is None)
            if installation:
                scoped_installations = active_modes[-1][1]["installations"] if active_modes else installations
                scoped_installations.append(installation)
                continue
        if language is not None:
            continue
        heading = markdown_heading(line)
        if heading:
            level = len(heading[1])
            section = heading[2].strip()
            while active_modes and active_modes[-1][0] >= level:
                _, finished = active_modes.pop()
                finished["end_line"] = number
            match = MODE_HEADING.fullmatch(section)
            if match:
                mode = {
                    "name": section,
                    "line": number,
                    "kind": "cpu" if match["cpu"] else "gpu",
                    "hardware_lines": [],
                    "installations": [],
                }
                modes.append(mode)
                active_modes.append((level, mode))
            continue
        prose = re.sub(r"https?://[^\s)>]+", "", excerpt, flags=re.IGNORECASE)
        topics = [name for name, pattern in TOPICS.items() if pattern.search(prose)]
        if topics:
            mentions.append({"line": number, "section": section, "topics": topics, "text": excerpt})
            if active_modes:
                active_modes[-1][1]["hardware_lines"].append(number)
    return mentions, modes, installations
