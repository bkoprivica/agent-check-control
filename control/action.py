"""Trusted host side of the composite action. Never import consumer code here."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from control.relations import plan
from control.review import compare, verified_cases
from harness.runner import HERE, expected, reference_set_hash, unique_keys

IMAGE = "python@sha256:1cbf5090b131eace73aff87e4e5d3d27900ee5ffbe8d61fa2ede4bd6e231c7cf"
CHECK = "checks/release_gate.py"
MANIFEST = "version_manifest.json"
SHA = re.compile(r"[0-9a-f]{40}")
CASE = re.compile(r"reference_set/(known_pass|known_fail)/[A-Za-z0-9_-]+\.json")
MAX_FILE = 256 * 1024
MAX_CASES = 256
WORKER = """
import contextlib, json, sys
job = json.load(sys.stdin)
scope = {"__name__": "release_check"}
with contextlib.redirect_stdout(sys.stderr):
    exec(compile(job["source"], "<check>", "exec"), scope)
    answers = [scope["check_release"](case) for case in job["cases"]]
json.dump(answers, sys.stdout, allow_nan=False)
"""


def git(*args):
    return subprocess.run(
        ["git", "--no-replace-objects", "--literal-pathspecs", *args],
        check=True, capture_output=True, timeout=15,
    ).stdout


def commit(value):
    if not SHA.fullmatch(value) or git("cat-file", "-t", value) != b"commit\n":
        raise ValueError("expected full commit SHA available in this checkout")
    return value


def blob(rev, path):
    row = git("ls-tree", "-z", rev, "--", path)
    if not re.fullmatch(rb"100(644|755) blob [0-9a-f]{40}\t" + re.escape(path.encode()) + b"\0", row):
        raise ValueError("expected a committed regular file")
    obj = f"{rev}:{path}"
    if not 0 < int(git("cat-file", "-s", obj)) <= MAX_FILE:
        raise ValueError("invalid file size")
    return git("cat-file", "blob", obj).decode("utf-8")


def invalid_number(value):
    raise ValueError("non-finite number")


def document(raw):
    obj = json.loads(raw, object_pairs_hook=unique_keys, parse_constant=invalid_number)
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    json.dumps(obj, allow_nan=False)
    return obj


def controls(rev):
    if not rev:
        return verified_cases(), (HERE / CHECK).read_text(encoding="utf-8")
    commit(rev)
    prefix = "referee/"
    paths = git("ls-tree", "-rz", "--name-only", rev, "--", prefix).decode().split("\0")
    entries = {p.removeprefix(prefix) for p in paths if p}
    if not {CHECK, MANIFEST} <= entries:
        raise ValueError("incomplete controls")
    entries -= {CHECK, MANIFEST}
    if len(entries) > MAX_CASES or not all(CASE.fullmatch(p) for p in entries):
        raise ValueError("invalid fixture paths")
    cases = {p.removeprefix("reference_set/"): document(blob(rev, prefix + p))
             for p in sorted(entries)}
    if {expected(k) for k in cases} != {False, True}:
        raise ValueError("both labels required")
    if document(blob(rev, prefix + MANIFEST)) != {"reference_set_hash": reference_set_hash(cases)}:
        raise ValueError("manifest mismatch")
    return cases, blob(rev, prefix + CHECK)


def isolated(source, cases):
    """Each worker gets source and payloads on stdin. No shared mounts or credentials."""
    name = "referee-" + uuid.uuid4().hex
    command = [
        "docker", "run", "--rm", "--name", name, "--pull=never", "-i",
        "--network=none", "--read-only", "--cap-drop=ALL", "--user=65534:65534",
        "--security-opt=no-new-privileges", "--pids-limit=32", "--memory=128m",
        "--cpus=1", "--log-driver=none", IMAGE, "python", "-I", "-B", "-c", WORKER,
    ]
    payload = json.dumps({"source": source, "cases": list(cases.values())}).encode()
    try:
        proc = subprocess.run(command, input=payload, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=True, timeout=15)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
        raise
    answers = json.loads(proc.stdout)
    if (not isinstance(answers, list) or len(answers) != len(cases)
            or not all(type(v) is bool for v in answers)):
        raise ValueError("missing or invalid check decisions")
    return dict(zip(cases, answers, strict=True))


def evaluate(env):
    report = {"schema": 1, "decision": "error", "image": IMAGE}
    stage = "revision"
    try:
        reviewer = env["REFEREE_REVISION"]
        if not SHA.fullmatch(reviewer):
            raise ValueError("pin this action to a full commit SHA")
        report["reviewer_sha"] = reviewer
        candidate = commit(env["GITHUB_SHA"])
        if git("rev-parse", "HEAD").decode().strip() != candidate:
            raise ValueError("checkout is not the event commit")
        report["candidate_sha"] = candidate
        stage = "controls"
        rev = env.get("REFEREE_CONTROLS", "")
        cases, baseline = controls(rev)
        # A caller's JSON policy need not describe releases or even have versions.
        inputs, pairs = (cases, ()) if rev else plan(cases)
        if pairs:
            report["schema"] = 2
        report.update(controls_sha=rev or reviewer, fixture_digest=reference_set_hash(cases),
                      baseline_sha256=hashlib.sha256(baseline.encode()).hexdigest())
        stage = "candidate"
        path = env["REFEREE_CANDIDATE"]
        if not re.fullmatch(r"(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.py", path):
            raise ValueError("invalid candidate path")
        source = blob(candidate, path)
        report.update(candidate_path=path, candidate_sha256=hashlib.sha256(source.encode()).hexdigest())
        stage = "image"
        subprocess.run(["docker", "pull", IMAGE], check=True, timeout=120, capture_output=True)
        stage = "baseline"
        old = isolated(baseline, inputs)
        if set(old) != set(inputs):
            raise ValueError("incomplete baseline")
        stage = "proposal"
        new = isolated(source, inputs)
        report.update(compare(cases, pairs, old, new))
    except (OSError, ValueError, KeyError, RecursionError, subprocess.SubprocessError) as exc:
        report.update(decision="tampered" if stage == "controls" else "error",
                      failed_stage=stage, reason=type(exc).__name__)
    return report


def publish(report, env):
    root = Path(tempfile.mkdtemp(dir=env["RUNNER_TEMP"], prefix="agent-check-"))
    dest = root / "review.json"
    dest.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    decision = report["decision"]
    with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
        print(f"### Referee decision · {decision}\n", file=out)
        for key in ("candidate_sha", "reviewer_sha", "controls_sha", "fixture_digest", "failed_stage", "reason"):
            if key in report:
                print(f"- {key} `{report[key]}`", file=out)
        if "matrix" in report:
            print("\n| Case | Expected | Baseline | Candidate |\n|---|---|---|---|", file=out)
            for row in report["matrix"]:
                print("| {case} | {expected} | {baseline} | {candidate} |".format(**row), file=out)
        if "relations" in report:
            print(f"\n{len(report['relations'])} relation pairs, "
                  f"{len(report['coverage_gaps'])} unlabelled probes.", file=out)
            for message in report["violations"]:
                print(f"- {message}", file=out)
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key in ("candidate_sha", "controls_sha", "fixture_digest"):
            print(f"{key.replace('_', '-')}={report.get(key, '')}", file=out)
        print(f"report-path={dest}", file=out)
        print(f"decision={decision}", file=out)
    print("Referee decision:", decision, report.get("failed_stage", ""))


if __name__ == "__main__":
    publish(evaluate(os.environ), os.environ)
