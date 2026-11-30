"""Compare blockers for the same project and the same installation options."""

from packaging.utils import canonicalize_name


def option_key(option):
    portable = option.get("portable") or {}
    return option["kind"], option["name"], option["source"], option.get("line"), portable.get("download_url")


def blocker_key(finding):
    package = finding.get("package") or finding.get("missing_package")
    if package:
        return "dependency", canonicalize_name(package)
    return finding["kind"], finding["source"], finding.get("line")


def compare_reports(before, after):
    if not before or before["repository"].casefold() != after["repository"].casefold():
        return None
    old_github, new_github = before.get("github"), after.get("github")
    if bool(old_github) != bool(new_github):
        return None
    if old_github and old_github["revision"] != new_github["revision"]:
        return {"status": "revision_changed"}
    if new_github and (old_github.get("warnings") or new_github.get("warnings")):
        return {"status": "incomplete"}
    old_environment, new_environment = before["environment"], after["environment"]
    if any(report.get("python", {}).get("applicable", True) and not environment["packages_checked"]
           for report, environment in ((before, old_environment), (after, new_environment))):
        return {"status": "incomplete"}

    old_options = {option_key(item): item for item in before["run_plan"]["options"]}
    new_options = {option_key(item): item for item in after["run_plan"]["options"]}
    if old_options.keys() != new_options.keys():
        return {"status": "scope_changed"}
    cleared, added, remaining, unverified = {}, {}, {}, {}
    for key, old in old_options.items():
        new = new_options[key]
        previous = {blocker_key(item): item for item in old["blockers"]}
        current = {blocker_key(item): item for item in new["blockers"]}
        pending = {blocker_key(item) for item in new["pending"]}
        for item_key, item in previous.items():
            if item_key in current:
                remaining[item_key] = current[item_key]
            elif item_key in pending or (item["kind"] == "dependency" and old.get("dependency_source")
                                         and not new.get("dependency_source")):
                unverified[item_key] = item
            else:
                cleared[item_key] = item
        for item_key, item in current.items():
            if item_key not in previous:
                added[item_key] = item
    for key in remaining.keys() | added.keys() | unverified.keys():
        cleared.pop(key, None)
    return {
        "status": "comparable",
        "environment_changed": old_environment["executable"].casefold() != new_environment["executable"].casefold(),
        "cleared": list(cleared.values()),
        "added": list(added.values()),
        "remaining": list(remaining.values()),
        "unverified": list(unverified.values()),
    }
