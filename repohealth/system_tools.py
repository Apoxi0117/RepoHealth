"""Check explicitly required command-line tools in the current environment."""

import re
import sys
from pathlib import Path

from . import hardware, macos
from .readme import markdown_heading, markdown_lines, requirements_section

REQUIRED_FFMPEG = re.compile(
    r"^(?:[-*]\s+)?(?:(?:it|this project|the (?:project|tool|program|package))\s+(?:also\s+)?)?"
    r"requires?\s+(?:the\s+)?(?:command-line\s+tool\s+)?ffmpeg\b",
    re.IGNORECASE,
)


def find_registered_tool(name):
    import winreg

    windows_paths = (
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    )
    for hive, subkey in windows_paths:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
            if not isinstance(value, str):
                continue
            value = winreg.ExpandEnvironmentStrings(value)
        except OSError:
            continue
        for item in value.split(";"):
            directory = Path(item.strip().strip('"'))
            if not directory.is_absolute() or not hardware.is_local_drive(directory):
                continue
            candidate = directory / name
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
    return None


def check_ffmpeg():
    if sys.platform == "darwin":
        tool = macos.find_command("ffmpeg")
    elif sys.platform == "win32":
        tool = hardware.find_tool("ffmpeg.exe") or find_registered_tool("ffmpeg.exe")
    else:
        tool = None
    if tool is None:
        missing = {"status": "missing", "reason": "Required command ffmpeg was not found on the current PATH."}
        if sys.platform == "darwin":
            missing["search_paths"] = [str(path) for path in macos.command_directories()]
        return missing
    result = hardware.run_executable(tool, "-version", timeout=5)
    if result is not None:
        if result[0] != 0:
            return {"status": "unusable", "reason": "Found ffmpeg, but the version command did not complete successfully."}
        output = result[1].decode("utf-8", errors="replace")
        version = re.search(r"^ffmpeg version ([\w.+:~-]{1,100})(?=\s|$)", output, re.MULTILINE)
        if version:
            return {"status": "satisfied", "reason": "The ffmpeg command is available.", "version": version[1]}
    return {"status": "unknown", "reason": "FFmpeg was found, but its version could not be verified."}


def check_system_tools(readme, modes=()):
    if not readme or sys.platform not in {"win32", "darwin"}:
        return []
    declarations = {}
    section = None
    for number, line, language in markdown_lines(readme):
        if language is not None:
            continue
        heading = markdown_heading(line)
        if heading:
            section = heading[2].strip()
            continue
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line).strip().replace("`", "").replace("**", "")
        if REQUIRED_FFMPEG.match(text) and not re.search(r"\b(?:optional|if|unless)\b", text, re.I):
            mode = next((item for item in reversed(modes) if item["line"] < number
                         and (item.get("end_line") is None or number < item["end_line"])), None)
            scope = mode["line"] if mode else None if requirements_section(section) else "default"
            declarations.setdefault(scope, number)
    if not declarations:
        return []
    result = check_ffmpeg()
    return [
        {"source": "README.md", "line": number, "kind": "system_tool", "command": "ffmpeg",
         "scope": scope, **result}
        for scope, number in declarations.items()
    ]
