"""Evaluate explicitly labelled README requirements against local probes."""

import re
import sys
from fractions import Fraction

from . import hardware
from .hardware import UNKNOWN

WINDOWS = sys.platform == "win32"
MIB = 2**20
SIZE_UNITS = {"MB": 10**6, "MIB": MIB, "GB": 10**9, "GIB": 2**30}
SIZE = r"(?P<amount>[0-9]{1,9}(?:\.[0-9]{1,6})?)\s*(?P<unit>MiB|GiB|MB|GB)"
VRAM_NAMES = r"(?:VRAM|video memory|GPU memory)"
VRAM_LABEL = rf"(?:minimum (?:NVIDIA )?{VRAM_NAMES}|最低(?:独立)?显存)"
CUDA_LABEL = (
    r"(?P<label>minimum driver-supported CUDA|minimum CUDA Toolkit|"
    r"CUDA Toolkit|最低 CUDA Toolkit 版本|CUDA Toolkit 最低版本)"
)
CUDA_VALUE = r"(?P<floor>>=|≥)?\s*(?P<version>[0-9]{1,3}\.[0-9]{1,3})(?P<plus>\+)?"
LABEL_VRAM = re.compile(rf"{VRAM_LABEL}\s*[:：]\s*{SIZE}(?:\s+per GPU)?", re.IGNORECASE)
PROSE_VRAM = re.compile(rf"requires at least {SIZE}\s+(?:of\s+)?{VRAM_NAMES}\.?", re.IGNORECASE)
LABEL_CUDA = re.compile(rf"{CUDA_LABEL}\s*[:：]\s*{CUDA_VALUE}", re.IGNORECASE)
PROSE_DRIVER = re.compile(
    r"(?:the )?NVIDIA driver must support CUDA (?P<version>[0-9]{1,3}\.[0-9]{1,3}) or later\.?",
    re.IGNORECASE,
)


def parse_requirement(text):
    line = re.sub(r"^(?:[-+*]|\d+[.)])\s+", "", text.strip())
    line = re.sub(
        r"\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`",
        lambda match: next(group for group in match.groups() if group is not None),
        line,
    )
    if line.startswith("|") and line.endswith("|"):
        cells = line[1:-1].split("|")
        if len(cells) == 2:
            line = f"{cells[0].strip()}: {cells[1].strip()}"
    vram = LABEL_VRAM.fullmatch(line) or PROSE_VRAM.fullmatch(line)
    if vram:
        amount, unit = vram["amount"], vram["unit"]
        minimum = Fraction(amount) * SIZE_UNITS[unit.upper()]
        if minimum > 0:
            return "nvidia_vram", f">= {amount} {unit}", minimum
    driver = PROSE_DRIVER.fullmatch(line)
    if driver:
        return "driver_cuda", f">= {driver['version']}", driver["version"]
    cuda = LABEL_CUDA.fullmatch(line)
    if cuda:
        label = cuda["label"].lower()
        is_driver = label == "minimum driver-supported cuda"
        minimum = label != "cuda toolkit" or cuda["floor"] or cuda["plus"]
        operator = ">=" if minimum else "=="
        kind = "driver_cuda" if is_driver else "cuda_toolkit"
        return kind, f"{operator} {cuda['version']}", cuda["version"]
    return None


def compare_vram(cards, minimum, *, nvidia_only, complete=True):
    probe = {"actual": UNKNOWN, "actual_unit": "MiB"}
    if cards == UNKNOWN:
        return dict(probe, status=UNKNOWN, reason="NVIDIA GPU data could not be verified.")
    if not cards:
        if nvidia_only:
            return dict(probe, status="unsatisfied", reason="NVIDIA probe reported no devices.")
        return dict(probe, status=UNKNOWN, reason="Dedicated VRAM on non-NVIDIA adapters could not be verified.")
    values = [card["vram_total_mib"] for card in cards if isinstance(card["vram_total_mib"], int)]
    largest = max(values, default=None)
    if largest is not None:
        probe["actual"] = largest
        if largest * MIB >= minimum:
            return dict(probe, status="satisfied")
    if not complete or len(values) < len(cards):
        return dict(probe, status=UNKNOWN, reason="At least one NVIDIA card has unverified VRAM.")
    if not nvidia_only:
        return dict(probe, status=UNKNOWN, reason="Dedicated VRAM on non-NVIDIA adapters could not be verified.")
    return dict(probe, status="unsatisfied", reason="Each detected NVIDIA card is below the minimum.")


def compare_cuda(actual, required, minimum, label):
    if actual == UNKNOWN:
        return {"actual": UNKNOWN, "status": UNKNOWN, "reason": f"{label} could not be verified."}
    current = tuple(map(int, actual.split(".")))
    target = tuple(map(int, required.split(".")))
    if minimum:
        satisfies = current >= target
    else:
        satisfies = current[:2] == target
    return {"actual": actual, "status": "satisfied" if satisfies else "unsatisfied"}


def check_hardware(evidence, computer=None):
    checks = []
    for mention in evidence["mentions"]:
        requirement = parse_requirement(mention["text"])
        if requirement:
            checks.append((mention, requirement))
    kinds = {requirement[0] for _, requirement in checks}
    nvidia = {"gpus": UNKNOWN, "driver_cuda_version": UNKNOWN}
    if computer is not None:
        nvidia = computer["nvidia"]
        toolkit = computer["cuda_toolkit_version"]
    else:
        toolkit = hardware.detect_toolkit() if WINDOWS and "cuda_toolkit" in kinds else UNKNOWN
    if computer is None and WINDOWS and kinds.intersection(("nvidia_vram", "driver_cuda")):
        nvidia = hardware.detect_nvidia()

    results = []
    for mention, (kind, required, threshold) in checks:
        if kind == "nvidia_vram":
            nvidia_only = re.search(r"\bNVIDIA\b", mention["text"], re.IGNORECASE) is not None
            outcome = compare_vram(
                nvidia["gpus"], threshold, nvidia_only=nvidia_only, complete=nvidia.get("gpus_complete", True),
            )
            outcome["scope"] = "nvidia" if nvidia_only else "gpu"
        elif kind == "driver_cuda":
            outcome = compare_cuda(nvidia["driver_cuda_version"], threshold, True, "Driver CUDA version")
        else:
            outcome = compare_cuda(toolkit, threshold, required.startswith(">="), "CUDA Toolkit version")
        results.append({
            "kind": kind,
            "required": required,
            "source": evidence["source"],
            "line": mention["line"],
            "section": mention["section"],
            **outcome,
        })
    return results
