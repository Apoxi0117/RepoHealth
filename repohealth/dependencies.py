"""Compare declared dependencies with installed distribution metadata."""

import os
import stat
from collections import defaultdict
from importlib import metadata
from pathlib import Path

from packaging.markers import UndefinedComparison, UndefinedEnvironmentName
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from .hardware import UNKNOWN
from .manifests import is_reparse_point, option_value, read_requirement_file


def source_entry(path, line):
    return {"source": path.as_posix(), "line": line}


def included_path(root, parent, value, file_status=None):
    if len(value) >= 2 and value[0] in "'\"" and value[-1] == value[0]:
        value = value[1:-1]
    path = Path(value)
    if not value or "\0" in value or "${" in value or ":" in value or path.anchor:
        return None
    if os.name == "nt" and any(part != ".." and part.rstrip(" .") != part for part in path.parts):
        return None
    try:
        relative = Path(os.path.abspath(root / parent.parent / path)).relative_to(root)
    except (OSError, ValueError):
        return None
    try:
        directory = root
        for part in relative.parts[:-1]:
            directory = directory / part
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or is_reparse_point(info):
                return None
    except FileNotFoundError:
        if file_status and file_status.get(relative.as_posix()) not in (None, "read"):
            return relative
        return None
    except (OSError, ValueError):
        return None
    return relative


def collect_requirements(root, root_lines, root_file, file_status=None):
    """Read repository-relative includes once per mode and record unread edges."""
    entries, constraints, issues = [], [], []
    pending = [(root_file, False, {}, frozenset())]
    visited = set()
    while pending:
        path, constraint, origin, ancestors = pending.pop()
        if path in ancestors:
            issues.append(dict(origin, reason="Requirements include cycle."))
            continue
        key = (path, constraint)
        if key in visited:
            continue
        lines, status = (root_lines, "read") if not origin else read_requirement_file(root, path)
        if status == "missing" and file_status:
            status = file_status.get(path.as_posix(), status)
        if status != "read":
            issues.append(dict(origin, reason=f"Included manifest {path.as_posix()} is {status}."))
            continue
        visited.add(key)
        next_ancestors = ancestors | {path}
        includes = []
        for line, text in lines:
            source = source_entry(path, line)
            if not text.startswith("-"):
                (constraints if constraint else entries).append(dict(source, declaration=text))
                continue
            option, value = option_value(text)
            if option in ("-r", "--requirement", "-c", "--constraint"):
                included = included_path(root, path, value, file_status)
                if included is None:
                    issues.append(dict(
                        source, reason="Include must reference a relative file inside the repository."
                    ))
                else:
                    includes.append((included, option in ("-c", "--constraint"), source, next_ancestors))
            else:
                issues.append(dict(source, reason=f"pip option {option} was skipped."))
        pending.extend(reversed(includes))
    return entries, constraints, issues


def parse_requirement(entry, environment):
    try:
        requirement = Requirement(entry["declaration"])
    except InvalidRequirement:
        return None, dict(entry, status=UNKNOWN, reason="Unsupported or invalid dependency declaration.")
    if requirement.marker:
        if environment["python_full_version"] == UNKNOWN:
            return None, dict(entry, name=requirement.name, status=UNKNOWN,
                              reason="The selected Python environment could not be determined.")
        try:
            applies = requirement.marker.evaluate(environment)
        except (UndefinedComparison, UndefinedEnvironmentName, KeyError, InvalidVersion):
            return None, dict(entry, status=UNKNOWN, reason="Environment marker could not be evaluated.")
        if not applies:
            return None, dict(entry, name=requirement.name, status="not_applicable")
    return requirement, entry


def check_installed(entry, requirement, constraints, distribution_version):
    result = dict(entry, name=requirement.name)
    if constraints:
        result["constraints"] = [source for _, source in constraints]
    if requirement.url:
        return dict(result, status=UNKNOWN, reason="Direct reference origin was not verified.")
    try:
        installed = distribution_version(requirement.name)
    except metadata.PackageNotFoundError:
        return dict(result, status="missing")
    except (OSError, ValueError):
        return dict(result, status=UNKNOWN, reason="Installed distribution metadata could not be read.")
    if not installed:
        return dict(result, status=UNKNOWN, reason="Installed distribution has no version metadata.")
    result["installed_version"] = installed
    try:
        version = Version(installed)
    except InvalidVersion:
        return dict(result, status=UNKNOWN, reason="Installed version could not be compared.")
    required_version_matches = requirement.specifier.contains(version, prereleases=True)
    failed_constraints = [
        source for item, source in constraints if not item.specifier.contains(version, prereleases=True)
    ]
    if failed_constraints:
        result["failed_constraints"] = failed_constraints
    if not required_version_matches or failed_constraints:
        return dict(result, status="unsatisfied")
    if requirement.extras:
        return dict(result, status=UNKNOWN, reason="Additional dependencies requested by extras were not verified.")
    return dict(result, status="satisfied")


def check_entries(entries, constraint_entries, issues, python_version, distribution_version, marker_environment=None):
    environment = {
        "python_version": ".".join(python_version.split(".")[:2]),
        "python_full_version": python_version,
        **(marker_environment or {}),
    }
    constraints = defaultdict(list)
    for entry in constraint_entries:
        requirement, result = parse_requirement(entry, environment)
        if requirement and not (requirement.url or requirement.extras):
            constraints[canonicalize_name(requirement.name)].append((requirement, entry))
        elif result.get("status") != "not_applicable":
            issues.append(dict(entry, reason="Constraint could not be evaluated."))

    checks = []
    for entry in entries:
        requirement, result = parse_requirement(entry, environment)
        if requirement:
            result = check_installed(
                entry, requirement, constraints[canonicalize_name(requirement.name)], distribution_version
            )
        checks.append(result)
    status = "partial" if issues or any(check["status"] == UNKNOWN for check in checks) else "checked"
    return {"status": status, "checks": checks, "issues": issues}


def install_requirements(group):
    """Serialize the checked set for the selected interpreter, including active constraints."""
    if group["status"] != "checked":
        return []
    packages = defaultdict(set)
    for check in group["checks"]:
        if check["status"] == "not_applicable":
            continue
        for entry in (check, *check.get("constraints", ())):
            requirement = Requirement(entry["declaration"])
            if requirement.url or requirement.extras or any(spec.operator == "===" for spec in requirement.specifier):
                return []
            packages[canonicalize_name(requirement.name)].update(str(spec) for spec in requirement.specifier)
    return [name + ",".join(sorted(specs)) for name, specs in packages.items()]


def check_requirements(root, lines, status, python_version, filename=Path("requirements.txt"),
                       distribution_version=None, marker_environment=None, *, file_status=None):
    if status != "read":
        return {"status": status, "checks": [], "issues": []}
    entries, constraints, issues = collect_requirements(root, lines, filename, file_status)
    return check_entries(
        entries, constraints, issues, python_version, distribution_version or metadata.version, marker_environment
    )


def check_project_dependencies(project, project_error, python_version, distribution_version=None,
                               marker_environment=None):
    source = "pyproject.toml [project].dependencies"
    reason = project_error
    status = UNKNOWN
    if project is not None:
        dynamic = project.get("dynamic")
        entries = project.get("dependencies")
        if isinstance(dynamic, list) and "dependencies" in dynamic:
            reason = "Project dependencies are dynamic."
        elif "dependencies" not in project:
            return {"status": "checked", "checks": [], "issues": []}
        elif not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries):
            reason = "Project dependencies must be an array of strings."
        else:
            declarations = [
                {"source": f"{source}[{index}]", "declaration": entry}
                for index, entry in enumerate(entries)
            ]
            return check_entries(
                declarations, [], [], python_version, distribution_version or metadata.version, marker_environment
            )
    elif project_error in {"pyproject.toml is missing.", "[project] is not declared in pyproject.toml."}:
        status = "missing"
    return {"status": status, "checks": [], "issues": [{"source": source, "reason": reason}]}
