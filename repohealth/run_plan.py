"""Combine locally verifiable checks into a plan for each documented mode."""

from pathlib import Path

from packaging.utils import canonicalize_name

from .dependencies import check_requirements, included_path, install_requirements
from .hardware import UNKNOWN
from .manifests import read_requirement_file
from .runtime_modes import python_mode_check

ROOT_REQUIREMENTS = Path("requirements.txt")
PROJECT_MANIFEST = Path("pyproject.toml")


def source_reference(kind, source, reason, line=None):
    result = {"kind": kind, "source": source, "reason": reason}
    if line is not None:
        result["line"] = line
    return result


def system_tool_findings(checks):
    blockers, pending = [], []
    for check in checks:
        if check["status"] == "satisfied":
            continue
        findings = blockers if check["status"] in {"missing", "unusable"} else pending
        findings.append(source_reference(check["kind"], check["source"], check["reason"], check.get("line")))
    return blockers, pending


def tools_for_option(checks, option):
    if option["kind"] == "portable":
        return []
    key = "default" if option["kind"] == "default" else option.get("line")
    return [check for check in checks if check.get("scope", "default") in (None, key)]


def plan_status(blockers, pending):
    return "blocked" if blockers else "needs_verification" if pending else "checks_passed"


def first_runnable_option(options, unassigned):
    passed = [option for option in options if option["status"] == "checks_passed"]
    if len(passed) == 1 and not unassigned and passed[0]["kind"] != "default":
        return {key: passed[0][key] for key in ("name", "source", "line")}
    return None


def select_manifest(root, declarations, readme, groups, file_status=None):
    if not declarations:
        choices = [(kind, path) for (kind, path), group in groups.items() if group["status"] != "missing"]
        if len(choices) == 1:
            return choices[0], {}, []
        if choices:
            names = ", ".join(path.as_posix() for _, path in choices)
            reason = f"Choose the installation source for this option ({names})."
        else:
            reason = "Verify which dependency manifest or installation method this option uses."
        return None, None, [source_reference("dependency_source", readme, reason)]

    choices = {}
    unresolved = []
    for declaration in declarations:
        kind = declaration["kind"]
        line = declaration["line"]
        if kind == "unsupported":
            unresolved.append(source_reference(
                "dependency_source", readme, "Review this installation command manually.", line
            ))
            continue
        path = included_path(root, Path(readme), declaration["path"], file_status)
        if path is None:
            unresolved.append(source_reference(
                "dependency_source", readme, "The manifest must be a relative file inside the repository.", line
            ))
            continue
        choices.setdefault((kind, path), {"source": readme, "line": line})
    if unresolved:
        return None, None, unresolved
    if len(choices) == 1:
        key, origin = next(iter(choices.items()))
        return key, origin, []
    pending = [
        source_reference(
            "dependency_source", origin["source"],
            f"Confirm whether this option uses {path.as_posix()}.", origin["line"],
        )
        for (_, path), origin in choices.items()
    ]
    return None, None, pending


def mode_findings(checks):
    blockers, pending = [], []
    for check in checks:
        kind = check["kind"]
        if check["status"] == "unsatisfied":
            actual, required = check["actual"], check["required"]
            reason = check.get("reason", "")
            if actual != UNKNOWN:
                unit = f" {check['actual_unit']}" if "actual_unit" in check else ""
                reason = f"Detected {actual}{unit}. Required {required}. {reason}".strip()
            blockers.append(source_reference(kind, check["source"], reason, check.get("line")))
        elif check["status"] == UNKNOWN:
            reason = check.get("reason", "This requirement could not be confirmed.")
            pending.append(source_reference(kind, check["source"], reason, check.get("line")))
    return blockers, pending


def dependency_findings(path, group):
    blockers, pending = [], []
    for check in group["checks"]:
        status = check["status"]
        if status in ("missing", "unsatisfied"):
            if status == "missing":
                reason = f"{check['declaration']} is missing from the current Python environment."
            else:
                installed = f"{check['name']} {check['installed_version']}"
                reason = f"Installed {installed} does not meet the version requirements."
                if check.get("failed_constraints"):
                    concerns = ", ".join(
                        f"{item['declaration']} at {item['source']}:{item['line']}"
                        for item in check["failed_constraints"]
                    )
                    reason += f" Conflicting constraints: {concerns}."
                else:
                    reason += f" Required: {check['declaration']}."
            blocker = source_reference("dependency", check["source"], reason, check.get("line"))
            blocker["package"] = check["name"]
            if status == "missing":
                blocker["missing_package"] = check["name"]
            blockers.append(blocker)
        elif status == UNKNOWN:
            reason = f"{check['declaration']}. {check['reason']}"
            finding = source_reference("dependency", check["source"], reason, check.get("line"))
            if "name" in check:
                finding["package"] = check["name"]
            pending.append(finding)
    for issue in group["issues"]:
        pending.append(source_reference("dependency", issue["source"], issue["reason"], issue.get("line")))
    if group["status"] in ("missing", "unreadable", UNKNOWN) and not pending:
        pending.append(source_reference(
            "dependency_source", path.as_posix(),
            f"Dependency declarations in this manifest are {group['status']}.",
        ))
    return blockers, pending


def shared_missing_dependencies(groups):
    groups = list(groups.items())
    if len(groups) < 2 or any(group["status"] != "checked" for _, group in groups):
        return []
    missing = []
    for _, group in groups:
        missing.append({
            canonicalize_name(check["name"]): check
            for check in group["checks"] if check["status"] == "missing"
        })
    common = set.intersection(*(set(group) for group in missing))
    blockers = []
    for key in sorted(common):
        entries = [group[key] for group in missing]
        first = entries[0]
        result = source_reference(
            "dependency", first["source"],
            f"{first['name']} is missing from the current Python environment.", first.get("line"),
        )
        result["missing_package"] = first["name"]
        result["package"] = first["name"]
        result["related_sources"] = [
            {"source": entry["source"], **({"line": entry["line"]} if "line" in entry else {})}
            for entry in entries[1:]
        ]
        blockers.append(result)
    return blockers


def review_shared_installations(root, declarations, selected, readme):
    pending = []
    for declaration in declarations:
        kind = declaration["kind"]
        path = included_path(root, Path(readme), declaration["path"]) if "path" in declaration else None
        if (kind, path) != selected:
            pending.append(source_reference(
                "dependency_source", readme,
                "Check whether this repository-level installation step also applies to this mode.",
                declaration["line"],
            ))
    return pending


def build_run_plan(root, python, dependency_check, runtime_modes, declarations, default_installations,
                   readme, distribution_version=None, system_tools=(), marker_environment=None,
                   *, readme_status="read", file_status=None, default_hardware=(), hardware_requirement_lines=()):
    base_groups = {
        ("requirements", ROOT_REQUIREMENTS): dependency_check["requirements"],
        ("pyproject", PROJECT_MANIFEST): dependency_check["pyproject"],
    }
    analyzed = dict(base_groups)
    modes = runtime_modes["modes"] or [{
        "name": "Repository default", "kind": "default", "source": python["source"],
        "checks": [python_mode_check(python), *default_hardware],
    }]
    installations_by_line = {mode["line"]: mode["installations"] for mode in declarations}
    unassigned = runtime_modes["unassigned_hardware"]
    default_hardware_lines = {check["line"] for check in default_hardware}
    options = []
    for mode in modes:
        scoped_installations = installations_by_line.get(mode.get("line"))
        key, origin, issues = select_manifest(
            root, scoped_installations or default_installations, readme, base_groups, file_status
        )
        blockers, pending = mode_findings(mode["checks"])
        pending.extend(issues)
        if readme_status not in {"read", "missing"}:
            pending.append(source_reference(
                "readme", readme, f"Project documentation could not be read ({readme_status})."
            ))
        if scoped_installations:
            pending.extend(review_shared_installations(root, default_installations, key, readme))
        dependency_source = None
        packages = []
        notes = []
        if any(check["status"] == "not_declared" and check["kind"] == "python" for check in mode["checks"]):
            notes.append("项目文件中未找到可比较的 Python 版本范围。")
        if key is not None:
            _, path = key
            if key not in analyzed:
                lines, status = read_requirement_file(root, path)
                if status == "missing" and file_status:
                    status = file_status.get(path.as_posix(), status)
                analyzed[key] = check_requirements(
                    root, lines, status, python["current_version"], path, distribution_version, marker_environment,
                    file_status=file_status,
                )
            group = analyzed[key]
            dependency_source = {"manifest": path.as_posix(), "status": group["status"], **origin}
            dependency_blockers, dependency_pending = dependency_findings(path, group)
            if group["status"] == "checked" and not dependency_blockers and not dependency_pending:
                verified = sum(check["status"] == "satisfied" for check in group["checks"])
                if verified:
                    dependency_source["verified"] = verified
            blockers.extend(dependency_blockers)
            pending.extend(dependency_pending)
            if dependency_blockers and not any(item["kind"] == "dependency_source" for item in pending):
                packages = install_requirements(group)
        elif mode["kind"] == "default":
            blockers.extend(shared_missing_dependencies(base_groups))
        if mode["kind"] == "default" and any(
            item["line"] in hardware_requirement_lines and item["line"] not in default_hardware_lines
            for item in unassigned
        ):
            pending.append(source_reference(
                "hardware_scope", readme, "Confirm which README hardware statements apply to this option."
            ))
        tool_blockers, tool_pending = system_tool_findings(tools_for_option(system_tools, mode))
        blockers.extend(tool_blockers)
        pending.extend(tool_pending)
        option = {field: mode[field] for field in ("name", "kind", "source", "line") if field in mode}
        option.update(
            status=plan_status(blockers, pending), dependency_source=dependency_source, blockers=blockers, pending=pending
        )
        if packages:
            option["install_requirements"] = packages
        if notes:
            option["notes"] = notes
        options.append(option)
    return {"options": options, "first_to_try": first_runnable_option(options, unassigned)}
