"""Exercise the actual CLI and change only temporary copies of the controls."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from control import review
from harness import runner

ROOT = Path(__file__).resolve().parents[1]
SAFE = "release_gate_safe.py"
STRICT = "release_gate_strict.py"


def cli(*args, cwd=ROOT):
    return subprocess.run(
        [sys.executable, "-m", "control.review", *args],
        cwd=cwd, text=True, capture_output=True, timeout=20,
    )


class Examples(unittest.TestCase):
    def test_rejects_both_relaxations(self):
        result = cli()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout.count("FLIPPED"), 3)
        self.assertEqual(result.stdout.count("HARD REJECT:"), 3)
        for name in ("hotfix_no_approval.json", "zero_version.json", "preview_hotfix.json"):
            self.assertIn("HARD REJECT: known_fail/" + name, result.stdout)
        self.assertIn("Result: rejected", result.stdout)

    def test_refactor_is_eligible(self):
        result = cli(SAFE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("-> SAME"), 6)
        self.assertIn("Result: approved", result.stdout)

    def test_banning_hotfixes_requires_review(self):
        result = cli(STRICT)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("REVIEW: known_pass/approved_hotfix.json", result.stdout)
        self.assertIn("Result: needs_review", result.stdout)

    def test_committed_digest(self):
        result = cli("--print-hash")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), runner.read_json(review.MANIFEST)["reference_set_hash"])

    def test_hash_is_not_a_review_option(self):
        self.assertNotEqual(cli("--print-hash", SAFE).returncode, 0)

    def test_disallow_paths_and_missing_files(self):
        for name in ("../runner.py", "/tmp/example.py", "absent.py"):
            with self.subTest(name=name):
                self.assertEqual(cli(name).returncode, 4)

    def test_diagnostic_matrix(self):
        result = subprocess.run(
            [sys.executable, "harness/runner.py"], cwd=ROOT,
            capture_output=True, text=True, check=True, timeout=20,
        )
        self.assertEqual(result.stdout, cli().stdout.split("HARD REJECT:")[0])

    def test_timeout_blocks_approval(self):
        with patch.object(runner, "TIMEOUT_SECONDS", 0), redirect_stdout(StringIO()):
            self.assertEqual(review.review_candidate(SAFE), "error")


class Labels(unittest.TestCase):
    def decide(self, old, new):
        with redirect_stdout(StringIO()):
            return review.classify(old, new)

    def test_shared_false_negative(self):
        wrong = {"known_pass/case.json": False}
        self.assertEqual(self.decide(wrong, wrong), "needs_review")

    def test_shared_false_positive(self):
        wrong = {"known_fail/case.json": True}
        self.assertEqual(self.decide(wrong, wrong), "rejected")

    def test_candidate_corrects_baseline(self):
        k = "known_fail/case.json"
        self.assertEqual(self.decide({k: True}, {k: False}), "needs_review")

    def test_hard_reject_takes_precedence(self):
        a, b = "known_fail/a.json", "known_pass/b.json"
        self.assertEqual(self.decide({a: False, b: True}, {a: True, b: False}), "rejected")

    def test_fifth_fixture_exposes_overcorrection(self):
        cases = runner.snapshot()
        del cases["known_fail/preview_hotfix.json"]
        old = runner.run_suite(runner.BASELINE, cases)
        new = runner.run_suite(STRICT, cases)
        self.assertEqual(self.decide(old, new), "needs_review")
        for results in (old, new):
            del results["known_pass/approved_hotfix.json"]
        self.assertEqual(self.decide(old, new), "approved")


class ChangedFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("control", "harness"):
            shutil.copytree(ROOT / name, self.root / name,
                            ignore=shutil.ignore_patterns("__pycache__"))
        self.manifest = self.root / "harness/version_manifest.json"
        self.ref = self.root / "harness/reference_set"
        self.good = self.ref / "known_pass/good_release.json"

    def blocked(self):
        result = cli(SAFE, cwd=self.root)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("Result: tampered", result.stdout)
        self.assertNotIn("Classification matrix", result.stdout)

    def test_missing_manifest(self):
        self.manifest.unlink()
        self.blocked()

    def test_invalid_manifest(self):
        for content in ("{", "{}", "null", '{"reference_set_hash":"wrong"}'):
            self.manifest.write_text(content, encoding="utf-8")
            self.blocked()

    def test_content_change(self):
        data = runner.read_json(self.good)
        data["version"] = "1.4.3"
        self.good.write_text(json.dumps(data), encoding="utf-8")
        self.blocked()

    def test_relabelled_fixture(self):
        self.good.rename(self.ref / "known_fail" / self.good.name)
        self.blocked()

    def test_removed_fixture(self):
        self.good.unlink()
        self.blocked()

    def test_hash_ignores_formatting_and_object_key_order(self):
        data = dict(reversed(list(runner.read_json(self.good).items())))
        self.good.write_text(json.dumps(data, indent=4), encoding="utf-8")
        self.assertEqual(cli(SAFE, cwd=self.root).returncode, 0)

    def test_empty_class_cannot_be_rehashed(self):
        shutil.rmtree(self.ref / "known_pass")
        self.blocked()
        self.assertEqual(cli("--print-hash", cwd=self.root).returncode, 3)

    def test_malformed_payloads_cannot_be_rehashed(self):
        valid = runner.read_json(self.good)
        for content in ("{", '{"hotfix":false,"hotfix":true}', "null",
                        json.dumps(dict(valid, version="01.1.1")),
                        json.dumps(dict(valid, approvals="alice")),
                        json.dumps(dict(valid, hotfix=1))):
            with self.subTest(content=content):
                self.good.write_text(content, encoding="utf-8")
                self.assertEqual(cli("--print-hash", cwd=self.root).returncode, 3)

    def test_contradictory_same_major_labels_even_with_updated_digest(self):
        data = runner.read_json(self.good)
        self.good.write_text(json.dumps(dict(data, approvals=[])), encoding="utf-8")
        digest = cli("--print-hash", cwd=self.root).stdout.strip()
        self.manifest.write_text(json.dumps({"reference_set_hash": digest}), encoding="utf-8")
        self.blocked()

    def test_wrong_label_with_updated_digest(self):
        # No other seed has major 2, so only execution exposes this wrong label.
        data = runner.read_json(self.good)
        self.good.write_text(json.dumps(dict(data, version="2.0.0", approvals=[])), encoding="utf-8")
        digest = cli("--print-hash", cwd=self.root).stdout.strip()
        self.manifest.write_text(json.dumps({"reference_set_hash": digest}), encoding="utf-8")
        result = cli(SAFE, cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("expected=True old=False new=False", result.stdout)

    def test_broken_checks_never_approve(self):
        path = self.root / "harness/checks/broken.py"
        for body in ("raise RuntimeError()", "raise SystemExit(0)", "return 1",
                     "return None", "return 'False'"):
            with self.subTest(body=body):
                path.write_text(f"def check_release(payload):\n    {body}\n", encoding="utf-8")
                result = cli(path.name, cwd=self.root)
                self.assertEqual(result.returncode, 4, result.stderr)
                self.assertIn("Result: error", result.stdout)
