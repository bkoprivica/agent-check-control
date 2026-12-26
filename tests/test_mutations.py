import unittest
from unittest.mock import patch

from control import mutations
from control.review import MANIFEST, verified_cases


class MutationReport(unittest.TestCase):
    def test_historical_snapshots_are_read_only(self):
        before = MANIFEST.read_bytes()
        a, b, c = mutations.report()["snapshots"]
        self.assertEqual(MANIFEST.read_bytes(), before)
        self.assertEqual(a["digest"], "04b1fdb8b583581967645174aa150a14a0a1aa1863f8b637192fee3f5fd02d10")
        self.assertEqual(b["digest"], mutations.ARTICLE_DIGEST)
        self.assertEqual([(r["cases"], r["detected"], r["total"]) for r in (a, b, c)],
                         [(4, 3, 6), (5, 5, 6), (6, 6, 6)])
        for r in (a, b, c):
            self.assertEqual((r["error"], r["unexpected"]), (0, 0))

    def test_distinguishing_examples(self):
        before, article, now = [{row["id"]: row for row in s["mutants"]}
                                for s in mutations.report()["snapshots"]]
        self.assertEqual(before["hotfix_ban"]["status"], "survived")
        self.assertEqual(article["hotfix_ban"]["actual"], "needs_review")
        self.assertEqual(article["hotfix_ban"]["affected"], [mutations.FIFTH])
        self.assertEqual(article["preview_exception"]["status"], "survived")
        self.assertEqual(now["preview_exception"]["actual"], "rejected")
        self.assertEqual(now["preview_exception"]["first"], mutations.SIXTH)

    def test_errors_never_increase_score(self):
        cases = verified_cases()
        result = mutations.evaluate(cases, {
            "invalid": ("non-boolean", "rejected", lambda *_: 1),
            "broken": ("crash", "rejected", lambda *_: 1 / 0),
            "wrong": ("wrong direction", "needs_review", lambda *_: True),
        })
        self.assertEqual((result["detected"], result["total"]), (0, 3))
        self.assertEqual((result["error"], result["unexpected"]), (2, 1))

    def test_incomplete_baseline_invalidates_run(self):
        with patch.object(mutations, "run_suite", return_value={}):
            with self.assertRaises(ValueError):
                mutations.evaluate(verified_cases())
