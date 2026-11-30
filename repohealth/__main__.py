"""RepoHealth command-line entry point."""

import argparse
import json
import platform
import sys
from pathlib import Path

from .hardware import UNKNOWN, detect_hardware

CHECK_LABELS = {
    "python": "Python",
    "hardware_mention": "Hardware statement",
    "nvidia_vram": "Single NVIDIA GPU VRAM",
    "driver_cuda": "Driver-supported CUDA",
    "cuda_toolkit": "CUDA Toolkit",
}


def format_gib(value):
    return UNKNOWN if value == UNKNOWN else f"{value / 2**30:.2f} GiB"


def format_report(snapshot):
    os_info = snapshot["os"]
    cpu = snapshot["cpu"]
    ram = snapshot["ram"]
    disk = snapshot["disk"]
    nvidia = snapshot["nvidia"]
    lines = [
        f"OS: {os_info['name']} (build {os_info['build']})",
        f"CPU: {cpu['model']} ({cpu['logical_cores']} logical cores)",
        f"RAM: {format_gib(ram['total_bytes'])} total, {format_gib(ram['available_bytes'])} available",
        f"Disk ({disk['path']}) free: {format_gib(disk['free_bytes'])}",
    ]
    if "graphics_adapters" in snapshot:
        adapters = snapshot["graphics_adapters"]
        names = ", ".join(printable_text(name) for name in adapters) if adapters != UNKNOWN else UNKNOWN
        label = "Graphics adapters" if os_info["name"].startswith("macOS") else "Windows graphics adapters"
        lines.append(f"{label}: {names}")
    if os_info["name"].startswith("macOS"):
        lines.append(f"Architecture: {os_info['architecture']}")
        lines.append(f"Python: {snapshot['python_version']}")
        return "\n".join(lines)
    gpus = nvidia["gpus"]
    if gpus and gpus != UNKNOWN:
        for gpu in gpus:
            vram = gpu["vram_total_mib"]
            memory = UNKNOWN if vram == UNKNOWN else f"{vram} MiB"
            lines.append(f"NVIDIA GPU: {gpu['name']} ({memory} VRAM)")
    else:
        lines.append(f"NVIDIA GPU: {UNKNOWN if gpus == UNKNOWN else 'none detected'}")
    lines.extend([
        f"Driver-supported CUDA: {nvidia['driver_cuda_version']}",
        f"CUDA Toolkit: {snapshot['cuda_toolkit_version']}",
        f"Python: {snapshot['python_version']}",
    ])
    return "\n".join(lines)


def printable_text(value):
    return ascii(value) if value and not value.isprintable() else value


def source_location(entry):
    source = printable_text(entry["source"])
    return f"{source}:{entry['line']}" if "line" in entry else source


def print_dependency_checks(analysis):
    for file, group in analysis.items():
        manifest = "requirements.txt" if file == "requirements" else "pyproject.toml"
        print(f"Dependency checks ({manifest}): {group['status']}")
        for item in group["checks"]:
            version = item.get("installed_version")
            detail = f" (installed {printable_text(version)})" if version else ""
            reason = f"  {item['reason']}" if "reason" in item else ""
            declaration = printable_text(item["declaration"])
            print(f"  {source_location(item)}  {declaration}  [{item['status']}]{detail}{reason}")
            for constraint in item.get("constraints", []):
                print(f"    Constraint {source_location(constraint)}  {printable_text(constraint['declaration'])}")
        for issue in group["issues"]:
            print(f"  {source_location(issue)}  {printable_text(issue['reason'])}")


def hardware_location(source, line, section):
    context = f" ({printable_text(section)})" if section else ""
    return f"{source}:{line}{context}"


def check_label(check):
    if check.get("scope") == "gpu":
        return "Single GPU VRAM"
    return CHECK_LABELS.get(check["kind"], check["kind"])


def print_hardware_checks(evidence, checks):
    print(f"README hardware mentions: {evidence['status']}")
    for mention in evidence["mentions"]:
        location = hardware_location(evidence["source"], mention["line"], mention["section"])
        print(f"  {location}  {printable_text(mention['text'])}")
    if checks:
        print("Hardware checks for explicit requirements:")
    for check in checks:
        location = hardware_location(check["source"], check["line"], check["section"])
        actual = check["actual"]
        unit = f" {check['actual_unit']}" if actual != UNKNOWN and "actual_unit" in check else ""
        reason = f"  {check['reason']}" if "reason" in check else ""
        print(
            f"  {location}  {check_label(check)} {check['required']}  "
            f"[{check['status']}] (detected {actual}{unit}){reason}"
        )


def print_runtime_modes(result):
    if not result["modes"]:
        return
    print("Python and hardware evidence by mode:")
    for mode in result["modes"]:
        print(f"  {printable_text(mode['name'])}  {source_location(mode)}")
        for check in mode["checks"]:
            reason = f"  {check['reason']}" if "reason" in check else ""
            print(
                f"    {CHECK_LABELS[check['kind']]} [{check['status']}]  "
                f"{source_location(check)}{reason}"
            )
    if result["unassigned_hardware"]:
        locations = ", ".join(source_location(item) for item in result["unassigned_hardware"])
        print(f"  Hardware statements outside mode headings: {locations}")


def print_run_plan(plan):
    print("Run plan for the current environment:")
    if plan["first_to_try"]:
        print(f"  First option to try: {printable_text(plan['first_to_try']['name'])}")
    if plan.get("portable_to_check"):
        print(f"  Portable option to check: {printable_text(plan['portable_to_check']['name'])}")
    for option in plan["options"]:
        print(f"  {printable_text(option['name'])} [{option['status']}]  {source_location(option)}")
        dependency = option["dependency_source"]
        if dependency:
            origin = f"  {source_location(dependency)}" if "source" in dependency else ""
            print(f"    Dependency manifest: {printable_text(dependency['manifest'])}{origin}")
            if dependency.get("verified"):
                print(f"    Verified declared dependencies: {dependency['verified']}")
        if "portable" in option:
            portable = option["portable"]
            scope = "Bundled Python" if portable["python"] == "bundled" else "Standalone executable"
            print(f"    {scope}  {source_location(portable['python_source'])}")
            if portable["adapters"]:
                names = ", ".join(printable_text(name) for name in portable["adapters"])
                print(f"    Detected graphics: {names}")
        for label, findings in (("Blocker", option["blockers"]), ("Verify", option["pending"])):
            for finding in findings:
                print(f"    {label}  {source_location(finding)}  {printable_text(finding['reason'])}")
        for note in option.get("notes", []):
            print(f"    {printable_text(note)}")


def inspect_command(argv):
    parser = argparse.ArgumentParser(
        prog="python -m repohealth inspect", description="Inspect a local repository or public GitHub URL."
    )
    parser.add_argument("repository", help="local folder or public GitHub repository URL")
    parser.add_argument("--format", choices=("report", "json"), default="report")
    parser.add_argument("--python", type=Path, help="Python executable in the environment to inspect")
    args = parser.parse_args(argv)
    try:
        from .inspection import inspect_repository
    except ImportError:
        parser.error(
            "install RepoHealth's inspect dependencies with "
            "python -m pip install -r requirements-inspect.txt"
        )
    try:
        remote = "://" in args.repository
        if remote or args.python is not None or sys.platform in {"win32", "darwin"}:
            from .session import inspect_target

            interpreter = args.python if args.python is not None else Path(sys.executable)
            inspection = inspect_target(args.repository, remote=remote, python_executable=interpreter)
        else:
            inspection = inspect_repository(Path(args.repository), platform.python_version())
    except ValueError as error:
        parser.error(str(error))
    if args.format == "json":
        print(json.dumps(inspection, indent=2))
        return 0

    python = inspection["python"]
    print(f"Repository: {printable_text(inspection['repository'])}")
    if "github" in inspection:
        print(f"GitHub revision: {inspection['github']['revision']}")
        for warning in inspection["github"]["warnings"]:
            print(f"  {printable_text(warning)}")
    if python.get("applicable", True) and "environment" in inspection:
        print(f"Python executable checked: {printable_text(inspection['environment']['executable'])}")
    if python.get("applicable", True):
        print(f"Python compatibility: {python['status']}")
        print(f"Current Python: {python['current_version']}")
        print(f"Required Python: {printable_text(python['requires_python'])} ({source_location(python)})")
        if "reason" in python:
            print(python["reason"])
    print_run_plan(inspection["run_plan"])
    print_runtime_modes(inspection["runtime_modes"])
    if python.get("applicable", True):
        print_dependency_checks(inspection["dependency_check"])
    print_hardware_checks(inspection["hardware_evidence"], inspection["hardware_checks"])
    print("Runtime verification: not run (static checks only)")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "inspect":
        return inspect_command(argv[1:])
    parser = argparse.ArgumentParser(
        prog="python -m repohealth", description="Inspect local Windows or macOS hardware.",
        epilog="Use python -m repohealth inspect --help to inspect a local repository.",
    )
    parser.add_argument("--disk-path", type=Path, default=Path("."),
                        help="existing local path on the target disk (default: current directory)")
    parser.add_argument("--format", choices=("report", "json"), default="report",
                        help="output format (default: report)")
    args = parser.parse_args(argv)
    if sys.platform not in {"win32", "darwin"}:
        parser.error("hardware detection requires Windows or macOS")
    snapshot = detect_hardware(args.disk_path)
    print(json.dumps(snapshot, indent=2) if args.format == "json" else format_report(snapshot))
    return 0


if __name__ == "__main__":
    sys.exit(main())
