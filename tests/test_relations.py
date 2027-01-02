"""Exercise the bundled owner's relations without creating trusted labels."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from control import review
from control.relations import plan
from harness.runner import BASELINE, expected, reference_set_hash, run_suite
from tests.test_review import cli


ASYMMETRIC = "release_gate_asymmetric.py"
HOTFIX = "known_pass/approved_hotfix.json"


class Relations(unittest.TestCase):
    def setUp(self):
        self.cases = review.verified_cases()
        self.inputs, self.pairs = plan(self.cases)

    def test_seventh_case_exposes_asymmetric_approval_threshold(self):
        old = run_suite(BASELINE, self.cases)
        new = run_suite(ASYMMETRIC, self.cases)
        self.assertEqual(review.classify(old, new, emit=lambda _: None), "approved")
        pair = next(p for p in self.pairs if p.seed == HOTFIX and p.rule == "hotfix")
        self.assertEqual(self.inputs[pair.follow_up],
                         dict(version="1.4.4", approvals=["alice"], hotfix=False))
        result = cli(ASYMMETRIC)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(result.stdout.count("-> SAME"), 6)
        self.assertIn(f"candidate hotfix on {HOTFIX}: True -> False", result.stdout)
        self.assertNotIn("Eligible", result.stdout)
        gaps = cli("--show-gaps")
        self.assertEqual(gaps.returncode, 0)
        self.assertIn("version=1.4.4 approvals=1 hotfix=False", gaps.stdout)
        self.assertNotIn("alice", gaps.stdout)

    def test_deterministic_single_hop_preserves_manifest_and_reference_set(self):
        before = deepcopy(self.cases)
        digest = reference_set_hash(before)
        manifest = review.MANIFEST.read_bytes()
        inputs, pairs = plan(dict(reversed(list(self.cases.items()))))
        self.assertEqual((inputs, pairs), (self.inputs, self.pairs))
        self.assertEqual(len(pairs), 20)
        self.assertEqual(len(inputs) - len(self.cases), 17)
        for pair in pairs:
            self.assertIn(pair.seed, self.cases)
            left, right = inputs[pair.seed], inputs[pair.follow_up]
            self.assertEqual(sum(left[k] != right[k] for k in left), 1)
        self.assertEqual(self.cases, before)
        self.assertEqual(review.verified_cases(), before)
        self.assertEqual(reference_set_hash(self.cases), digest)
        self.assertEqual(review.MANIFEST.read_bytes(), manifest)

    def test_each_relation_checks_both_workers_even_on_shared_drift(self):
        results = run_suite(BASELINE, self.inputs)
        for pair in self.pairs:
            if pair.seed != HOTFIX:
                continue
            changed = dict(results)
            changed[pair.follow_up] = False
            for a, b in ((results, changed), (changed, results), (changed, changed)):
                with self.subTest(rule=pair.rule):
                    report = review.compare(self.cases, self.pairs, a, b)
                    self.assertEqual(report["decision"], "needs_review")
                    self.assertTrue(any(pair.rule in x for x in report["violations"]))

    def test_approval_can_change_a_failure_to_a_pass(self):
        pair = next(p for p in self.pairs
                    if p.rule == "add_approval" and p.follow_up == HOTFIX)
        self.assertFalse(expected(pair.seed))
        self.assertTrue(pair.holds(False, True))
        self.assertTrue(pair.holds(False, False))
        self.assertFalse(pair.holds(True, False))

    def test_contradictions_fail_before_running_any_code(self):
        original = self.cases[HOTFIX]
        for row in (original, dict(original, hotfix=False), dict(original, version="1.99.99"),
                    dict(original, approvals=["alice", "someone-else"])):
            with self.subTest(row=row):
                cases = self.cases | {"known_fail/conflict.json": row}
                with patch.object(review, "verified_cases", return_value=cases), \
                        patch.object(review, "run_suite") as worker, patch("builtins.print"):
                    self.assertEqual(review.review_candidate(), "tampered")
                    worker.assert_not_called()

    def test_incomplete_or_non_boolean_probe_is_an_execution_error(self):
        answers = run_suite(BASELINE, self.inputs)
        key = next(k for k in answers if k not in self.cases)
        broken = dict(answers)
        del broken[key]
        for bad in (broken, answers | {key: 1}):
            with patch.object(review, "run_suite", side_effect=[answers, bad]), \
                    patch("builtins.print"):
                self.assertEqual(review.review_candidate(), "error")
