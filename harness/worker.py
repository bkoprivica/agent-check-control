"""Execute one trusted, self-contained Python file. Reserve stdout for results."""

import contextlib
import json
import runpy
import sys


if __name__ == "__main__":
    inputs = json.load(sys.stdin)
    with contextlib.redirect_stdout(sys.stderr):
        check = runpy.run_path(sys.argv[1])["check_release"]
        answers = [check(payload) for payload in inputs]
    json.dump(answers, sys.stdout)
