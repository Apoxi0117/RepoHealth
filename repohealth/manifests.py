"""Read regular manifest files and retain requirements file line numbers."""

import re
import stat


def is_reparse_point(info):
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def read_manifest(directory, filename):
    path = directory / filename
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unreadable"
    if not stat.S_ISREG(info.st_mode) or is_reparse_point(info):
        return None, "unreadable"
    try:
        return path.read_bytes(), "read"
    except OSError:
        return None, "unreadable"


def read_requirement_file(directory, filename):
    content, status = read_manifest(directory, filename)
    if content is None:
        return [], status
    try:
        lines = content.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError:
        return [], "unreadable"
    return list(requirement_lines(lines)), "read"


def requirement_lines(lines):
    pending = ""
    start = 1
    for line_number, line in enumerate(lines, 1):
        if not pending:
            start = line_number
        if not line.lstrip().startswith("#") and (len(line) - len(line.rstrip("\\"))) % 2:
            pending += line[:-1]
            continue
        text = re.split(r"(^|\s+)#.*$", pending + line, maxsplit=1)[0].strip()
        if text:
            yield start, text
        pending = ""
    if pending.strip():
        yield start, pending.strip()


def option_value(text):
    if text.startswith("--"):
        flag, *args = text.split(maxsplit=1)
        name, separator, value = flag.partition("=")
        if separator:
            return name, " ".join([value, *args]).strip()
        return name, args[0] if args else ""
    flag, value = text[:2], text[2:].strip()
    return flag, value[1:].strip() if value.startswith("=") else value
