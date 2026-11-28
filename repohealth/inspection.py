"""Read Python project declarations without loading the target project."""

import os
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:
    import tomli as tomllib

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from .dependencies import check_project_dependencies, check_requirements
from .hardware import UNKNOWN, is_local_drive
from .hardware_compatibility import check_hardware
from .manifests import option_value, read_manifest, read_requirement_file
from .portable import add_portable_options
from .readme import read_hardware_notes, read_markdown
from .run_plan import build_run_plan
from .runtime_modes import summarize_modes
from .solutions import named_installation
from .system_tools import check_system_tools


def check_python(project, project_error, version):
    result = {
        "source": "pyproject.toml [project].requires-python",
        "current_version": version,
        "requires_python": UNKNOWN,
        "status": UNKNOWN,
    }
    if project_error:
        return dict(result, reason=project_error)
    specifier, reason = python_requirement(project)
    if specifier is None:
        return dict(result, reason=reason)
    result["requires_python"] = specifier
    invalid_specifier = "requires-python is not a valid version specifier."
    if not specifier.strip():
        return dict(result, reason=invalid_specifier)
    try:
        requirement = SpecifierSet(specifier)
    except InvalidSpecifier:
        return dict(result, reason=invalid_specifier)
    try:
        matches = requirement.contains(Version(version), prereleases=True)
    except InvalidVersion:
        return dict(result, reason="The running Python version could not be compared.")
    result["status"] = "satisfied" if matches else "unsatisfied"
    return result


def read_project(directory):
    content, status = read_manifest(directory, "pyproject.toml")
    if content is None:
        return None, f"pyproject.toml is {status}."
    try:
        project = tomllib.loads(content.decode("utf-8")).get("project", {})
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None, "pyproject.toml is invalid TOML."
    if not isinstance(project, dict):
        return None, "[project] must be a TOML table."
    return project, None


def python_requirement(project):
    dynamic = project.get("dynamic")
    if isinstance(dynamic, list) and "requires-python" in dynamic:
        return None, "requires-python is dynamic."
    if "requires-python" not in project:
        return None, "requires-python is missing."
    value = project["requires-python"]
    if not isinstance(value, str):
        return None, "requires-python must be a string."
    return value, None


def summarize_requirements(lines, status):
    filename = "requirements.txt"
    declarations = []
    options = []
    for number, text in lines:
        if text.startswith("-"):
            options.append({"line": number, "option": option_value(text)[0]})
        else:
            declarations.append({"line": number, "declaration": text})
    return {
        "source": filename,
        "status": status,
        "declarations": declarations,
        "skipped_options": options,
    }


def inspect_repository(path, python_version, distribution_version=None, marker_environment=None):
    """Report Python compatibility and locally verifiable dependency checks."""
    try:
        directory = Path(os.path.abspath(path))
        if sys.platform == "win32" and not is_local_drive(directory):
            raise ValueError
        directory = directory.resolve(strict=True)
        if sys.platform == "win32" and not is_local_drive(directory):
            raise ValueError
        if not directory.is_dir():
            raise ValueError
    except (OSError, RuntimeError, ValueError):
        raise ValueError("Repository path must be an existing local directory.") from None
    project, project_error = read_project(directory)
    lines, status = read_requirement_file(directory, "requirements.txt")
    readme, readme_status = read_markdown(directory, "README.md")
    evidence, modes, default_installations = read_hardware_notes(readme, readme_status)
    python = check_python(project, project_error, python_version)
    hardware_checks = check_hardware(evidence)
    dependency_check = {
        "requirements": check_requirements(
            directory, lines, status, python_version, distribution_version=distribution_version,
            marker_environment=marker_environment,
        ),
        "pyproject": check_project_dependencies(
            project, project_error, python_version, distribution_version, marker_environment
        ),
    }
    runtime_modes = summarize_modes(modes, python, evidence, hardware_checks)
    system_tools = check_system_tools(readme)
    run_plan = build_run_plan(
        directory, python, dependency_check, runtime_modes, modes, default_installations,
        evidence["source"], distribution_version, system_tools, marker_environment
    )
    add_portable_options(run_plan, directory, readme)
    return {
        "repository": str(directory),
        "python": python,
        "requirements": summarize_requirements(lines, status),
        "dependency_check": dependency_check,
        "hardware_evidence": evidence,
        "hardware_checks": hardware_checks,
        "system_tools": system_tools,
        "named_installation": named_installation(project, readme),
        "runtime_modes": runtime_modes,
        "run_plan": run_plan,
    }
