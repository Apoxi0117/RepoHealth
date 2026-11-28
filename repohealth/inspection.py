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
from .readme import possible_hardware_requirement, read_hardware_notes, read_markdown, requirements_section
from .run_plan import build_run_plan
from .runtime_modes import summarize_modes
from .solutions import named_installation
from .system_tools import check_system_tools


def check_python(project, project_error, version, manifest_status):
    result = {
        "source": "pyproject.toml [project].requires-python",
        "current_version": version,
        "requires_python": UNKNOWN,
        "status": UNKNOWN,
        "manifest_status": manifest_status,
    }
    if project_error:
        return dict(result, reason=project_error)
    specifier, reason = python_requirement(project)
    if specifier is None:
        return dict(result, reason=reason, declaration_status={
            "requires-python is dynamic.": "dynamic",
            "requires-python is missing.": "not_declared",
        }.get(reason, "invalid"))
    result["requires_python"] = specifier
    invalid_specifier = "requires-python is not a valid version specifier."
    if not specifier.strip():
        return dict(result, reason=invalid_specifier, declaration_status="invalid")
    try:
        requirement = SpecifierSet(specifier)
    except InvalidSpecifier:
        return dict(result, reason=invalid_specifier, declaration_status="invalid")
    result["declaration_status"] = "declared"
    try:
        matches = requirement.contains(Version(version), prereleases=True)
    except InvalidVersion:
        return dict(result, reason="The running Python version could not be compared.")
    result["status"] = "satisfied" if matches else "unsatisfied"
    return result


def read_project(directory, availability=None):
    if availability == "invalid_encoding":
        return None, "pyproject.toml is not UTF-8 text.", availability
    if availability == "invalid_text":
        return None, "pyproject.toml contains invalid text.", availability
    if availability not in (None, "read", "missing"):
        return None, f"pyproject.toml could not be retrieved ({availability}).", availability
    content, status = read_manifest(directory, "pyproject.toml")
    if content is None:
        return None, f"pyproject.toml is {status}.", status
    try:
        document = tomllib.loads(content.decode("utf-8"))
    except UnicodeDecodeError:
        return None, "pyproject.toml is not UTF-8 text.", "invalid_encoding"
    except tomllib.TOMLDecodeError:
        return None, "pyproject.toml is invalid TOML.", "invalid_toml"
    if "project" not in document:
        return None, "[project] is not declared in pyproject.toml.", "not_declared"
    project = document["project"]
    if not isinstance(project, dict):
        return None, "[project] must be a TOML table.", "invalid_project"
    return project, None, "read"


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


def repository_directory(path):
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
    return directory


def inspect_repository(path, python_version, distribution_version=None, marker_environment=None,
                       *, file_status=None, computer=None):
    """Report Python compatibility and locally verifiable dependency checks."""
    directory = repository_directory(path)
    file_status = file_status or {}
    project, project_error, manifest_status = read_project(directory, file_status.get("pyproject.toml"))
    lines, status = read_requirement_file(directory, "requirements.txt")
    if status == "missing":
        status = file_status.get("requirements.txt", status)
    readme, readme_status = read_markdown(directory, "README.md")
    if readme is None:
        readme_status = file_status.get("README.md", readme_status)
    evidence, modes, default_installations = read_hardware_notes(readme, readme_status)
    python = check_python(project, project_error, python_version, manifest_status)
    hardware_checks = check_hardware(evidence, computer)
    default_hardware = [
        check for check in hardware_checks if not modes and requirements_section(check["section"])
    ]
    hardware_requirement_lines = {check["line"] for check in hardware_checks}
    hardware_requirement_lines.update(
        item["line"] for item in evidence["mentions"] if possible_hardware_requirement(item)
    )
    dependency_check = {
        "requirements": check_requirements(
            directory, lines, status, python_version, distribution_version=distribution_version,
            marker_environment=marker_environment, file_status=file_status,
        ),
        "pyproject": check_project_dependencies(
            project, project_error, python_version, distribution_version, marker_environment
        ),
    }
    runtime_modes = summarize_modes(modes, python, evidence, hardware_checks)
    system_tools = check_system_tools(readme, modes)
    run_plan = build_run_plan(
        directory, python, dependency_check, runtime_modes, modes, default_installations,
        evidence["source"], distribution_version, system_tools, marker_environment,
        readme_status=readme_status, file_status=file_status, default_hardware=default_hardware,
        hardware_requirement_lines=hardware_requirement_lines,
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
        "runtime_verification": "not_run",
    }
