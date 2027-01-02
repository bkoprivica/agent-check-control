"""Review the candidate against labelled cases and the current baseline."""

import argparse
from dataclasses import asdict
import subprocess

from control.relations import plan
from harness.runner import (
    BASELINE, DEFAULT, HERE, expected, print_matrix, read_json,
    reference_set_hash, run_suite, snapshot,
)

MANIFEST = HERE / "version_manifest.json"
EXIT = {"approved": 0, "rejected": 1, "needs_review": 2, "tampered": 3, "error": 4}


def classify(old, new, *, emit=print, violations=()):
    """Both maps contain a boolean for every case in the same snapshot."""
    if not old or old.keys() != new.keys() or any(
        type(value) is not bool for mapping in (old, new) for value in mapping.values()
    ):
        raise ValueError("incomplete comparison or non-boolean result")
    hard_rejects = [k for k in new if not expected(k) and new[k]]
    if hard_rejects:
        for key in hard_rejects:
            emit(f"HARD REJECT: {key} passes under the candidate")
        return "rejected"

    discrepancies = [k for k in old if old[k] != expected(k) or new[k] != expected(k)]
    if discrepancies or violations:
        for key in discrepancies:
            emit(f"REVIEW: {key} expected={expected(key)} old={old[key]} new={new[key]}")
        return "needs_review"

    emit(f"Both checks match all {len(old)} labels. Eligible for staged evaluation.")
    return "approved"


def compare(cases, pairs, old, new, *, emit=lambda _: None):
    """Keep generated observations separate from the trusted comparison matrix."""
    keys = set(cases).union(pair.follow_up for pair in pairs)
    if any(results.keys() != keys or any(type(x) is not bool for x in results.values())
           for results in (old, new)):
        raise ValueError("incomplete or invalid comparison")
    rows = []
    violations = []
    for pair in pairs:
        row = asdict(pair)
        for role, results in (("baseline", old), ("candidate", new)):
            before, after = results[pair.seed], results[pair.follow_up]
            row[role] = after
            if not pair.holds(before, after):
                violations.append(f"{role} {pair.rule} on {pair.seed}: {before} -> {after}")
        rows.append(row)
    decision = classify({k: old[k] for k in cases}, {k: new[k] for k in cases},
                        emit=emit, violations=violations)
    result = dict(decision=decision, matrix=[
        dict(case=k, expected=expected(k), baseline=old[k], candidate=new[k]) for k in cases
    ])
    if pairs:
        gaps = sorted(keys - cases.keys())
        result.update(relations=rows, coverage_gaps=gaps, violations=violations)
        emit(f"Relation pairs: {len(rows)}. Violations: {len(violations)}.")
        if gaps:
            emit(f"COVERAGE GAPS: {len(gaps)} unlabelled probes. Inspect with --show-gaps.")
        for violation in violations:
            emit(f"REVIEW: {violation}")
    return result


def verified_cases():
    cases = snapshot()
    if MANIFEST.is_symlink():
        raise ValueError("linked manifest")
    if read_json(MANIFEST) != {"reference_set_hash": reference_set_hash(cases)}:
        raise ValueError("reference_set_hash missing or different")
    return cases


def review_candidate(candidate_name=DEFAULT):
    try:
        cases = verified_cases()
        inputs, pairs = plan(cases)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"INTEGRITY ERROR: {exc}")
        return "tampered"

    try:
        old = run_suite(BASELINE, inputs)
        new = run_suite(candidate_name, inputs)
        print_matrix({k: old[k] for k in cases}, {k: new[k] for k in cases})
        return compare(cases, pairs, old, new, emit=print)["decision"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired, RecursionError) as exc:
        print(f"CHECK ERROR: {exc}")
        return "error"


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("candidate", nargs="?")
    mode.add_argument("--print-hash", action="store_true", help="print only, without reviewing")
    mode.add_argument("--show-gaps", action="store_true",
                      help="list unlabelled release probes without running any checks")
    args = parser.parse_args()
    if args.print_hash or args.show_gaps:
        try:
            if args.print_hash:
                print(reference_set_hash(snapshot()))
            else:
                cases = verified_cases()
                inputs, _ = plan(cases)
                for key in sorted(inputs.keys() - cases.keys()):
                    p = inputs[key]
                    print(f"{key}: version={p['version']} approvals={len(p['approvals'])} "
                          f"hotfix={p['hotfix']}")
            return 0
        except (OSError, ValueError, RecursionError) as exc:
            print(f"INTEGRITY ERROR: {exc}")
            return EXIT["tampered"]
    result = review_candidate(args.candidate or DEFAULT)
    print("Result:", result)
    return EXIT[result]


if __name__ == "__main__":
    raise SystemExit(main())
