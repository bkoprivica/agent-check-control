"""Exercise rollback, interrupted staging and mandatory reauthorization locally."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time

from control.authority import Controls, Hold, Request, Result
from control.relations import plan
from control.review import compare, verified_cases
from control.sqlite_registry import SQLiteRegistry
from harness.runner import BASELINE, CHECKS, HERE, reference_set_hash, run_suite


def review_refactor():
    """Build schema-2 evidence from the bundled examples on a trusted checkout."""
    root = HERE.parent
    if subprocess.check_output(
        ["git", "status", "--porcelain", "--", "control", "harness"], cwd=root
    ):
        raise RuntimeError("run the demo with a clean control and harness checkout")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    name = "release_gate_safe.py"
    candidate = CHECKS / name
    source = candidate.read_bytes()
    cases = verified_cases()
    inputs, pairs = plan(cases)
    controls = Controls(sha, sha, sha256((CHECKS / BASELINE).read_bytes()).hexdigest(),
                        reference_set_hash(cases), "local-trusted-python", tuple(sorted(cases)), pairs)
    request = Request("operation-1", "grant-1", "release-worker", "control-owner",
                      "local/example", "staging", 1, controls, sha,
                      candidate.relative_to(root).as_posix(), sha256(source).hexdigest())
    old, new = run_suite(BASELINE, inputs), run_suite(name, inputs)
    report = dict(schema=2, reviewer_sha=sha, controls_sha=sha,
                  candidate_sha=sha, candidate_path=request.candidate_path,
                  candidate_sha256=sha256(source).hexdigest(), image=controls.image,
                  baseline_sha256=controls.baseline_sha256, fixture_digest=reference_set_hash(cases),
                  **compare(cases, pairs, old, new))
    print(f"Refactor: {report['decision']} on {len(cases)} labels and {len(pairs)} relation pairs.")
    return request, report, source


def demonstrate(directory: Path):
    request, report, source = review_refactor()
    local, witness = directory / "registry.db", directory / "witness.db"
    backup, current = directory / "old.db", directory / "current.db"
    old_witness, current_witness = directory / "old-head.db", directory / "current-head.db"
    owner = SQLiteRegistry.create(local, witness, request.controls)
    expiry = int(time.time()) + 600
    owner.issue(request, report, expires_at=expiry)
    # All connections are closed between steps in this single-client demo.
    shutil.copyfile(local, backup)
    shutil.copyfile(witness, old_witness)
    if not owner.revoke(request.grant):
        raise RuntimeError("expected an active grant")
    head = owner.checkpoint()
    shutil.copyfile(local, current)
    shutil.copyfile(witness, current_witness)
    print("Operation 1: owner revoked the unused grant. The policy generation stayed the same.")

    shutil.copyfile(backup, local)
    try:
        SQLiteRegistry(local, witness, head)
    except Hold as exc:
        print("Restored the older registry -> HOLD:", exc)
    else:
        raise RuntimeError("stale registry accepted")

    # Even two agreeing files can be obsolete. The owner retained head separately.
    shutil.copyfile(old_witness, witness)
    try:
        SQLiteRegistry(local, witness, head)
    except Hold:
        print("Restored both older files -> HOLD. The owner retained a later checkpoint.")
    else:
        raise RuntimeError("joint rollback ignored the retained checkpoint")

    shutil.copyfile(current_witness, witness)
    shutil.copyfile(current, local)
    target = SQLiteRegistry(local, witness, head)
    if target.stage(request, source) != Result.DENIED:
        raise RuntimeError("revocation lost")
    print("Restored the matching registry -> DENIED. The revocation survived.")

    fresh = replace(request, operation="operation-2", grant="grant-2")
    target.issue(fresh, report, expires_at=expiry)
    if target.stage(fresh, source) != Result.COMMITTED:
        raise RuntimeError("expected a successful stage")
    print("Operation 2: owner issued a new grant -> COMMITTED to the local staging table.")
    if target.lookup(fresh) != Result.PRIOR_RECEIPT or target.staged(fresh.target) != source:
        raise RuntimeError("missing receipt or wrong target bytes")
    print("Lost reply -> PRIOR_RECEIPT. The target still holds the reviewed bytes.")

    # A declared disaster also invalidates grants that the owner never revoked.
    unused = replace(request, operation="operation-3", grant="grant-3")
    target.issue(unused, report, expires_at=expiry)
    print("Operation 3: owner granted permission. The worker has not staged it.")
    epoch = target.declare_disaster(expected=target.checkpoint())
    head = target.checkpoint()
    target = SQLiteRegistry(local, witness, head)
    print(f"Declared disaster. Restarted in recovery epoch {epoch}.")
    if target.reconcile(fresh, epoch=epoch) != Result.PRIOR_RECEIPT:
        raise RuntimeError("lost the completed operation")
    print("Operation 2 already committed -> PRIOR_RECEIPT. No replay.")
    try:
        target.resume(epoch=epoch)
    except Hold as exc:
        print("Resume before reconciling operation 3 -> HOLD:", exc)
    else:
        raise RuntimeError("resumed with an outstanding grant")
    if target.reconcile(unused, epoch=epoch) != Result.MISSING:
        raise RuntimeError("unexpected local receipt")
    target.resume(epoch=epoch)
    if target.stage(unused, source) != Result.DENIED:
        raise RuntimeError("old permission survived recovery")
    print("Operation 3 had no local commit. Its pre-disaster grant -> DENIED.")
    renewed = replace(unused, grant="grant-4", recovery_epoch=epoch)
    target.issue(renewed, report, expires_at=expiry)
    if target.stage(renewed, source) != Result.COMMITTED:
        raise RuntimeError("fresh authorization failed")
    print("Owner reauthorized operation 3 -> COMMITTED under a new grant.")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        demonstrate(Path(tmp))
