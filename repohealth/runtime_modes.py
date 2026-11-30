"""Summarize verified requirements under each explicitly declared runtime mode."""

import re

from .hardware import UNKNOWN

GPU_OPTIONAL_FOR_CPU = re.compile(
    r"(?:[-*]\s+)?(?:no GPU (?:is )?required(?: for CPU mode)?|"
    r"GPU (?:is )?not required(?: for CPU mode)?|无需\s*GPU|不需要\s*GPU)[.。]?",
    re.IGNORECASE,
)


def summarize_modes(declared_modes, python, evidence, hardware_checks):
    source = evidence["source"]
    mentions = {item["line"]: item for item in evidence["mentions"]}
    hardware_by_line = {check["line"]: check for check in hardware_checks}
    assigned = {line for mode in declared_modes for line in mode["hardware_lines"]}
    modes = [
        summarize_mode(mode, python, source, mentions, hardware_by_line)
        for mode in declared_modes
    ]
    unassigned = [
        {"source": source, "line": line, "section": mention["section"]}
        for line, mention in mentions.items()
        if line not in assigned
    ]
    return {"modes": modes, "unassigned_hardware": unassigned}


def python_mode_check(python):
    check = {
        "kind": "python",
        "source": python["source"],
        "status": python["status"],
        "required": python["requires_python"],
        "actual": python["current_version"],
    }
    if "reason" in python:
        check["reason"] = python["reason"]
    if "line" in python:
        check["line"] = python["line"]
    if python.get("declaration_status") == "not_declared" and python["current_version"] != UNKNOWN:
        check["status"] = "not_declared"
    return check


def summarize_mode(mode, python, source, mentions, hardware_by_line):
    checks = [python_mode_check(python)]
    for line in mode["hardware_lines"]:
        hardware_check = hardware_by_line.get(line)
        if hardware_check:
            checks.append(hardware_check)
        elif mode["kind"] != "cpu" or not GPU_OPTIONAL_FOR_CPU.fullmatch(mentions[line]["text"]):
            checks.append({
                "kind": "hardware_mention",
                "source": source,
                "line": line,
                "status": UNKNOWN,
                "reason": "Review this hardware statement in the README.",
            })
    if mode["kind"] == "gpu" and not any(check["kind"] == "nvidia_vram" for check in checks):
        checks.append({
            "kind": "nvidia_vram",
            "source": source,
            "line": mode["line"],
            "status": UNKNOWN,
            "reason": "No explicit single-GPU VRAM requirement was checked for this mode.",
        })
    statuses = {check["status"] for check in checks}
    if "unsatisfied" in statuses:
        outcome = "blocked"
    elif UNKNOWN in statuses:
        outcome = "needs_verification"
    else:
        outcome = "checks_passed"
    return {
        "name": mode["name"], "kind": mode["kind"], "source": source, "line": mode["line"],
        "status": outcome, "checks": checks,
    }
