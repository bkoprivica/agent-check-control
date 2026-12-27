"""Inspect an owner-maintained reference set without writing a manifest."""

import argparse
import json
from pathlib import Path

from control.action import CASE, MAX_CASES, MAX_FILE, document
from harness.runner import LABELS, DuplicateKeyError, reference_set_hash


def digest(root):
    if not root.is_dir() or root.is_symlink():
        raise ValueError("missing or linked reference_set")
    cases = {}
    for file in sorted(root.rglob("*")):
        name = file.relative_to(root).as_posix()
        if file.is_symlink():
            raise ValueError(f"linked entry: {name}")
        if file.is_dir() and name in LABELS:
            continue
        if not file.is_file() or not CASE.fullmatch("reference_set/" + name):
            raise ValueError(f"invalid fixture path: {name}")
        if file.stat().st_size > MAX_FILE or len(cases) >= MAX_CASES:
            raise ValueError("fixture limits exceeded")
        try:
            cases[name] = document(file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"{name}: invalid JSON at line {exc.lineno}, column {exc.colno}"
            ) from exc
        except DuplicateKeyError as exc:
            raise ValueError(f"{name}: duplicate JSON key") from exc
        except UnicodeDecodeError as exc:
            raise ValueError(f"{name}: invalid UTF-8") from exc
        except RecursionError as exc:
            raise ValueError(f"{name}: JSON nested too deeply") from exc
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
    for label in LABELS:
        if not (root / label).is_dir():
            raise ValueError(f"missing label directory: {label}")
        if not any(name.startswith(label + "/") for name in cases):
            raise ValueError(f"empty label directory: {label}")
    return reference_set_hash(cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        result = digest(args.directory)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"error: {exc}") from None
    print(json.dumps({"reference_set_hash": result}, indent=2))
