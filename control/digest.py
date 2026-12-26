"""Inspect an owner-maintained reference set without writing a manifest."""

import argparse
import json
from pathlib import Path

from control.action import CASE, MAX_CASES, MAX_FILE, document
from harness.runner import expected, reference_set_hash


def digest(root):
    if not root.is_dir() or root.is_symlink():
        raise ValueError("missing or linked reference_set")
    cases = {}
    for file in sorted(root.rglob("*")):
        name = file.relative_to(root).as_posix()
        if file.is_symlink():
            raise ValueError(f"linked entry: {name}")
        if file.is_dir() and name in ("known_pass", "known_fail"):
            continue
        if not file.is_file() or not CASE.fullmatch("reference_set/" + name):
            raise ValueError(f"invalid fixture path: {name}")
        if file.stat().st_size > MAX_FILE or len(cases) >= MAX_CASES:
            raise ValueError("fixture limits exceeded")
        cases[name] = document(file.read_text(encoding="utf-8"))
    if {expected(k) for k in cases} != {False, True}:
        raise ValueError("need at least one example of each class")
    return reference_set_hash(cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps({"reference_set_hash": digest(args.directory)}, indent=2))
