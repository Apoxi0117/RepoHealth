"""Find standalone Python entry points without importing repository modules."""

import ast
import re
from pathlib import Path

from .dependencies import included_path
from .manifests import read_manifest
from .portable import installation_documents
from .readme import SHELL_FENCES, markdown_lines


MAX_SCRIPTS = 12
MAX_SCRIPT_BYTES = 512 * 1024
SCRIPT_COMMAND = re.compile(
    r"""\s*(?:\$\s+)?(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?\s+"""
    r"""(?:"([^"\r\n]+\.py)"|'([^'\r\n]+\.py)'|([^\s"';&|<>$]+\.py))\s*""",
    re.I,
)


def script_candidate(name):
    lowered = name.casefold()
    return (lowered.endswith(".py") and lowered not in {"__init__.py", "conftest.py", "setup.py"}
            and not lowered.startswith("test_") and not lowered.endswith("_test.py"))


def documented_scripts(directory, readme):
    for source, text in installation_documents(directory, readme or ""):
        for number, line, language in markdown_lines(text):
            command = line.strip()
            if language is None and command.startswith("\x60") and command.endswith("\x60"):
                command = command[1:-1]
            match = SCRIPT_COMMAND.fullmatch(command) if language is None or language in SHELL_FENCES else None
            if match:
                yield source, number, next(group for group in match.groups() if group)


def main_guard_line(module):
    for statement in module.body:
        if not isinstance(statement, ast.If):
            continue
        test = statement.test
        if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)):
            continue
        left, right = test.left, test.comparators[0]
        if isinstance(right, ast.Name) and isinstance(left, ast.Constant):
            left, right = right, left
        if (isinstance(left, ast.Name) and left.id == "__name__"
                and isinstance(right, ast.Constant) and right.value == "__main__"):
            return statement.lineno
    return None


def inspect_scripts(directory, readme):
    paths = {}
    for source, line, target in documented_scripts(directory, readme):
        path = included_path(directory, Path(source), target)
        if path and script_candidate(path.name):
            paths.setdefault(path, (source, line))
    for path in sorted(directory.glob("*.py"), key=lambda path: (path.name != "__main__.py", path.name.casefold())):
        if script_candidate(path.name):
            paths.setdefault(Path(path.name), None)

    scripts = []
    for path, documented in list(paths.items())[:MAX_SCRIPTS]:
        try:
            if (directory / path).lstat().st_size > MAX_SCRIPT_BYTES:
                continue
            content, status = read_manifest(directory, path)
        except (OSError, ValueError):
            continue
        if status != "read":
            continue
        try:
            module = ast.parse(content, filename=path.as_posix())
        except (SyntaxError, ValueError, RecursionError):
            scripts.append({"file": path.as_posix(), "entry": False})
            continue
        line = main_guard_line(module)
        if line:
            source, evidence_line = path.as_posix(), line
        elif documented:
            source, evidence_line = documented
        else:
            source, evidence_line = path.as_posix(), None
        script = {"file": path.as_posix(), "entry": bool(line or documented or path.name == "__main__.py"),
                  "source": source}
        if evidence_line:
            script["line"] = evidence_line
        scripts.append(script)
    return scripts
