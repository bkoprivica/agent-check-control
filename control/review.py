"""Review the candidate against labelled cases and the current baseline."""

import argparse
import subprocess

from harness.runner import (
    BASELINE, DEFAULT, HERE, expected, print_matrix, read_json,
    reference_set_hash, run_suite, snapshot,
)

MANIFEST = HERE / "version_manifest.json"
EXIT = {"approved": 0, "rejected": 1, "needs_review": 2, "tampered": 3, "error": 4}


def classify(old, new, *, emit=print):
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
    if discrepancies:
        for key in discrepancies:
            emit(f"REVIEW: {key} expected={expected(key)} old={old[key]} new={new[key]}")
        return "needs_review"

    emit(f"Both checks match all {len(old)} labels. Eligible for staged evaluation.")
    return "approved"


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
    except (OSError, ValueError, RecursionError) as exc:
        print(f"INTEGRITY ERROR: {exc}")
        return "tampered"

    try:
        old = run_suite(BASELINE, cases)
        new = run_suite(candidate_name, cases)
    except (OSError, ValueError, subprocess.TimeoutExpired, RecursionError) as exc:
        print(f"CHECK ERROR: {exc}")
        return "error"
    print_matrix(old, new)
    return classify(old, new)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("candidate", nargs="?")
    mode.add_argument("--print-hash", action="store_true", help="print only, without reviewing")
    args = parser.parse_args()
    if args.print_hash:
        try:
            print(reference_set_hash(snapshot()))
            return 0
        except (OSError, ValueError, RecursionError) as exc:
            print(f"INTEGRITY ERROR: {exc}")
            return EXIT["tampered"]
    result = review_candidate(args.candidate or DEFAULT)
    print("Result:", result)
    return EXIT[result]


if __name__ == "__main__":
    raise SystemExit(main())
