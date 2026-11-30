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

from .dependencies import check_project_dependencies, check_requirements, included_path
from .hardware import UNKNOWN, is_local_drive
from .hardware_compatibility import check_hardware
from .manifests import option_value, read_manifest, read_requirement_file
from .portable import add_portable_options
from .project_types import detect_runtime_options, runtime_option
from .python_scripts import inspect_scripts
from .readme import (possible_hardware_requirement, read_hardware_notes, read_markdown,
                     readme_python_requirements, requirements_section)
from .run_plan import build_run_plan, plan_status, system_tool_findings, tools_for_option
from .runtime_modes import summarize_modes
from .solutions import named_installation
from .system_tools import check_system_tools


def check_python(project, project_error, version, manifest_status, readme=None, readme_status="read"):
    result = {
        "source": "pyproject.toml [project].requires-python",
        "current_version": version,
        "requires_python": UNKNOWN,
        "status": UNKNOWN,
        "manifest_status": manifest_status,
    }
    specifier, reason = (None, project_error) if project_error else python_requirement(project)
    if manifest_status in {"missing", "not_declared"} or reason == "requires-python is missing.":
        documented = readme_python_requirements(readme, sys.platform)
        if len(documented) == 1:
            (specifier, line), = documented.items()
            result.update(source="README.md", line=line)
        elif len(documented) > 1:
            return dict(result, source="README.md", declaration_status="conflicting",
                        reason="README 中有多个不同的 Python 版本范围。")
        else:
            status = "not_declared" if readme_status in {"read", "missing"} else "unknown"
            return dict(result, reason=reason, declaration_status=status)
    if specifier is None:
        if project_error:
            return dict(result, reason=project_error)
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


def inspect_repository(path, python_version=UNKNOWN, distribution_version=None, marker_environment=None,
                       *, file_status=None, computer=None, python_provider=None):
    """Identify run options and report each option's locally verifiable conditions."""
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
    python = check_python(project, project_error, python_version, manifest_status, readme, readme_status)
    declarations = default_installations + [item for mode in modes for item in mode["installations"]]
    python_applies = (
        project is not None or status == "read" or python["source"] == "README.md"
        or any(item["kind"] == "requirements"
               and (linked_path := included_path(directory, Path("README.md"), item["path"]))
               and read_requirement_file(directory, linked_path)[1] == "read" for item in declarations)
    )
    environment = None
    if python_applies and python_provider:
        environment, distribution_version, marker_environment = python_provider()
        python_version = environment["version"]
        python = check_python(project, project_error, python_version, manifest_status, readme, readme_status)
    if not python_applies:
        python["applicable"] = False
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
    runtime_modes = summarize_modes(modes, python, evidence, hardware_checks) if python_applies else {
        "modes": [], "unassigned_hardware": [],
    }
    system_tools = check_system_tools(readme, modes)
    run_plan = {"options": [], "first_to_try": None}
    if python_applies:
        run_plan = build_run_plan(
            directory, python, dependency_check, runtime_modes, modes, default_installations,
            evidence["source"], distribution_version, system_tools, marker_environment,
            readme_status=readme_status, file_status=file_status, default_hardware=default_hardware,
            hardware_requirement_lines=hardware_requirement_lines,
        )
    run_plan["options"].extend(detect_runtime_options(directory, readme))
    add_portable_options(run_plan, directory, readme)
    scripts = inspect_scripts(directory, readme) if not run_plan["options"] else []
    if scripts:
        if python_provider:
            environment, _, _ = python_provider()
            python_version = environment["version"]
        python = check_python(project, project_error, python_version, manifest_status, readme, readme_status)
        entries = [script for script in scripts if script["entry"]]
        for script in entries or scripts[:1]:
            entry = script["entry"]
            reason = ("已识别启动脚本，依赖和实际启动尚未验证。" if entry
                      else "检测到 Python 文件，尚未从扫描范围内确认哪个文件负责启动。")
            option = runtime_option("python_script", script["file"] if entry else "Python 脚本", script.get("source", script["file"]), [
                ("script_scope", "pending", reason),
            ])
            if python_version == UNKNOWN:
                option["pending"].append({
                    "kind": "python", "source": option["source"], "reason": "未找到可检查的本机 Python。",
                })
            if "line" in script:
                option["line"] = script["line"]
            option["script_entry"] = entry
            run_plan["options"].append(option)
    if not run_plan["options"]:
        incomplete = any(value not in {"read", "missing"} for value in file_status.values())
        reason = ("这次有项目文件读取失败，重新检查可重试读取。"
                  if incomplete else "已读取的说明和常见项目清单里没有可识别的运行入口。")
        option = runtime_option("unidentified", "未识别运行方式", "README.md", [
            ("runtime_unidentified", "pending", reason),
        ])
        blockers, pending = system_tool_findings(tools_for_option(system_tools, {"kind": "default"}))
        option["blockers"].extend(blockers)
        option["pending"].extend(pending)
        option["status"] = plan_status(option["blockers"], option["pending"])
        run_plan["options"].append(option)
    report = {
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
    if environment is not None:
        report["environment"] = environment
    return report
