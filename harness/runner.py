"""Compare two local, trusted Python checks on one snapshot of labelled inputs."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REF = HERE / "reference_set"
CHECKS = HERE / "checks"
BASELINE = "release_gate.py"
DEFAULT = "release_gate_candidate.py"
LABELS = {"known_pass": True, "known_fail": False}
TIMEOUT_SECONDS = 5


class DuplicateKeyError(ValueError):
    """Let callers report a duplicate without exposing the key itself."""


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


def valid_payload(data):
    """Validate the toy input format, independently of the policy decision."""
    return (
        isinstance(data, dict)
        and set(data) == {"version", "approvals", "hotfix"}
        and isinstance(data["version"], str)
        and VERSION.fullmatch(data["version"])
        and isinstance(data["approvals"], list)
        and all(isinstance(a, str) and a.strip() for a in data["approvals"])
        and isinstance(data["hotfix"], bool)
    )


def snapshot():
    """Read once so the hash and both checks use exactly the same inputs."""
    cases = {}
    if REF.is_symlink():
        raise ValueError("reference directory must not be a link")
    for path in sorted(REF.rglob("*")):
        key = path.relative_to(REF).as_posix()
        if path.is_symlink():
            raise ValueError(f"unexpected link: {key}")
        if path.is_dir() and key in LABELS:
            continue
        if (not path.is_file() or path.parent.parent != REF
                or path.parent.name not in LABELS or path.suffix != ".json"):
            raise ValueError(f"unexpected reference entry: {key}")
        data = read_json(path)
        if not valid_payload(data):
            raise ValueError(f"invalid release payload: {key}")
        cases[key] = data
    for label in LABELS:
        if not any(key.startswith(label + "/") for key in cases):
            raise ValueError(f"no fixtures in {label}")
    return cases


def reference_set_hash(cases):
    digest = hashlib.sha256()
    for key in sorted(cases):
        digest.update(key.encode("utf-8"))
        canonical = json.dumps(cases[key], sort_keys=True, separators=(",", ":"))
        digest.update(canonical.encode("utf-8"))
    return digest.hexdigest()


def expected(key):
    return LABELS[key.split("/", 1)[0]]


def run_suite(name, cases):
    """Run a trusted demo check in a fresh interpreter. This is not a sandbox."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*\.py", name):
        raise ValueError("supply a Python filename inside harness/checks")
    path = CHECKS / name
    if CHECKS.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError(f"missing or linked check: {name}")
    child = subprocess.run(
        [sys.executable, "-I", "-B", str(HERE / "worker.py"), str(path)],
        input=json.dumps(list(cases.values())), text=True, capture_output=True,
        timeout=TIMEOUT_SECONDS,
    )
    if child.returncode:
        raise ValueError(f"{name} failed: {child.stderr.strip() or child.returncode}")
    try:
        answers = json.loads(child.stdout)
    except ValueError as exc:
        raise ValueError(f"{name} did not return a result list") from exc
    if (not isinstance(answers, list) or len(answers) != len(cases)
            or not all(type(item) is bool for item in answers)):
        raise ValueError(f"{name} must return one boolean per fixture")
    return dict(zip(cases, answers))


def print_matrix(old, new):
    print("=== Classification matrix ===")
    for key in sorted(old):
        status = "SAME" if old[key] == new[key] else "FLIPPED"
        print(f"{key}: old={old[key]}  new={new[key]}  -> {status}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Diagnostic only. Use control.review for a verdict.")
    parser.add_argument("candidate", nargs="?", default=DEFAULT)
    args = parser.parse_args()
    inputs = snapshot()
    print_matrix(run_suite(BASELINE, inputs), run_suite(args.candidate, inputs))
