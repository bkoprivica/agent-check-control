"""Measure the reference set against explicit, executable changes to release policy."""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from control.review import classify, verified_cases
from harness.runner import BASELINE, expected, reference_set_hash, run_suite

# Each mutant changes one clause of the documented policy on validated inputs.
# Keep the mutant independent of the reviewer and of fixture names.
MUTANTS = {
    "drop_approval": ("Drop the approval rule", "rejected",
                      lambda a, stable, hot: stable),
    "drop_version": ("Drop the version rule", "rejected",
                     lambda a, stable, hot: a >= 1),
    "hotfix_bypass": ("Waive approval for hotfixes", "rejected",
                      lambda a, stable, hot: (hot or a >= 1) and stable),
    "hotfix_ban": ("Ban all hotfixes", "needs_review",
                   lambda a, stable, hot: a >= 1 and stable and not hot),
    "two_approvals": ("Require two approvals", "needs_review",
                      lambda a, stable, hot: a >= 2 and stable),
    "preview_exception": ("Waive the version rule for hotfixes", "rejected",
                          lambda a, stable, hot: a >= 1 and (stable or hot)),
}
FIFTH = "known_pass/approved_hotfix.json"
SIXTH = "known_fail/preview_hotfix.json"
ARTICLE_DIGEST = "7dac67ad8ee9c5ffbb1fe29c8b893e94ecfa3aa464168d0608746dc4d66ecf95"


def evaluate(cases, mutants=None):
    """An error stays in the denominator and is never counted as detection."""
    mutants = MUTANTS if mutants is None else mutants
    old = run_suite(BASELINE, cases)
    if set(old) != set(cases) or any(old[k] is not expected(k) for k in cases):
        raise ValueError("baseline disagrees with the labelled snapshot")
    rows = []
    for name, (change, target, fn) in mutants.items():
        row = dict(id=name, change=change, expected=target, first=None, affected=[])
        try:
            new = {k: fn(len(p["approvals"]), not p["version"].startswith("0."), p["hotfix"])
                   for k, p in cases.items()}
            verdict = classify(old, new, emit=lambda _: None)
            affected = sorted(k for k in new if new[k] != old[k])
            status = ("survived" if verdict == "approved" else
                      "detected" if affected and verdict == target else "unexpected")
            row.update(actual=verdict, status=status, affected=affected,
                       first=affected[0] if affected else None)
        except Exception as exc:
            row.update(actual="error", status="error", error=type(exc).__name__)
        rows.append(row)
    counts = {s: sum(r["status"] == s for r in rows)
              for s in ("detected", "survived", "error", "unexpected")}
    return dict(cases=len(cases), digest=reference_set_hash(cases), total=len(rows),
                **counts, mutants=rows)


def report():
    current = verified_cases()
    article = deepcopy(current)
    del article[SIXTH]
    if reference_set_hash(article) != ARTICLE_DIGEST:
        raise ValueError("article snapshot changed")
    original = deepcopy(article)
    del original[FIFTH]
    return {"schema": 1, "snapshots": [evaluate(s) for s in (original, article, current)]}


def markdown(data):
    lines = ["# Which policy changes did the referee catch?", "",
             "Each run uses the same six deliberate policy changes. The expected verdict "
             "is what the reviewer should return when a distinguishing example exists. "
             "An approval means the change survived.", "",
             "| Cases | Detected | Survived | Errors | Unexpected verdicts |",
             "| --- | --- | --- | --- | --- |"]
    for s in data["snapshots"]:
        lines.append("| {cases} | {detected}/{total} | {survived} | {error} | {unexpected} |".format(**s))
    lines.extend(["", "Case five adds an approved hotfix with one approval. "
                  "Case six adds an approved hotfix on version 0.9.0 that must fail. "
                  "Coverage applies only to this catalogue. No variants are excluded.", ""])
    for label, s in zip(("Original", "Article", "v0.2"), data["snapshots"], strict=True):
        lines += [f"## {label} · {s['cases']} cases", "",
                  "| Change | Expected | Actual | Status | Affected fixtures, first match first |",
                  "| --- | --- | --- | --- | --- |"]
        for row in s["mutants"]:
            affected = ", ".join(f"`{key}`" for key in row["affected"]) or "—"
            lines.append("| {change} | {expected} | {actual} | {status} | ".format(**row)
                         + affected + " |")
        lines += ["", f"Snapshot SHA-256 `{s['digest']}`", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("reports"))
    parser.add_argument("--check", action="store_true", help="fail on stale files without writing")
    args = parser.parse_args()
    data = report()
    for filename, body in (("mutations.json", json.dumps(data, indent=2) + "\n"),
                           ("mutations.md", markdown(data))):
        dest = args.output / filename
        if args.check:
            if not dest.is_file() or dest.read_text(encoding="utf-8") != body:
                raise SystemExit(f"stale report: {dest}")
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(body, encoding="utf-8")
    for s in data["snapshots"]:
        print("{cases} cases: {detected}/{total} detected, {survived} survived, "
              "{error} errors, {unexpected} unexpected".format(**s))
    return int(any(s["error"] or s["unexpected"] for s in data["snapshots"])
               or data["snapshots"][-1]["survived"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
