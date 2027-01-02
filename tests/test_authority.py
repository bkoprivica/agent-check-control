"""Exercise the owner contract with synthetic, independently specified controls."""

from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from control.authority import Controls, Request, Result
from control.sqlite_registry import SQLiteRegistry


SOURCE = b"reviewed candidate\n"
CONTROLS = Controls("a" * 40, "b" * 40, "c" * 64, "d" * 64, "trusted-runtime",
                    ("known_fail/red.json", "known_pass/green.json"))
REQUEST = Request("op", "grant", "worker", "owner", "org/repo", "staging", 1, CONTROLS,
                  "e" * 40, "gate.py", sha256(SOURCE).hexdigest())


def evidence(request=REQUEST):
    report = asdict(request.controls)
    cases = report.pop("cases")
    report.pop("pairs")  # This fixture models a schema-1 consumer.
    report.update(schema=1, decision="approved", candidate_sha=request.candidate_sha,
                  candidate_path=request.candidate_path, candidate_sha256=request.candidate_sha256,
                  matrix=[dict(case=k, expected=v, baseline=v, candidate=v)
                          for k, v in zip(cases, (False, True), strict=True)])
    return report


class RegistryFixture(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.local = self.root / "local.db"
        self.witness = self.root / "witness.db"
        self.registry = SQLiteRegistry.create(self.local, self.witness, CONTROLS)
        self.expiry = int(time.time()) + 600

    def issue(self, request=REQUEST):
        self.registry.issue(request, evidence(request), expires_at=self.expiry)


class OwnerTests(RegistryFixture):
    def test_approval_does_not_create_a_grant(self):
        REQUEST.verify_report(evidence())
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.DENIED)
        self.assertIsNone(self.registry.staged(REQUEST.target))

    def test_only_complete_bound_approvals_can_receive_grants(self):
        report = evidence()
        rows = report["matrix"]
        for bad in ({"decision": "needs_review"}, {"decision": "rejected"},
                    {"decision": "tampered"}, {"decision": "error"}, {"schema": True},
                    {"failed_stage": "candidate"}, {"matrix": None}, {"matrix": rows[:1]},
                    {"matrix": [rows[0], rows[0]]},
                    {"matrix": [dict(rows[0], expected=0), rows[1]]},
                    {"matrix": [rows[0], dict(rows[1], baseline=False)]},
                    {"matrix": [dict(rows[0], candidate=True), rows[1]]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.registry.issue(REQUEST, report | bad, expires_at=self.expiry)
        for key in report:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                self.registry.issue(REQUEST, {k: v for k, v in report.items() if k != key},
                                    expires_at=self.expiry)
        self.assertEqual(self.registry.checkpoint().revision, 0)

    def test_controls_are_independent_of_report(self):
        for field, value in (("reviewer_sha", "f" * 40), ("controls_sha", "f" * 40),
                             ("fixture_digest", "f" * 64), ("baseline_sha256", "f" * 64),
                             ("image", "other")):
            wrong = replace(REQUEST, controls=replace(CONTROLS, **{field: value}))
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.issue(wrong)
        with self.assertRaises(ValueError):
            self.issue(replace(REQUEST, generation=2))
        with self.assertRaises(ValueError):
            self.registry.issue(REQUEST, evidence(), expires_at=int(time.time()))

    def test_grant_binds_actor_scope_and_exact_artifact(self):
        self.issue()
        before = self.registry.checkpoint()
        for field, new in (("actor", "other"), ("principal", "team"), ("target", "production"),
                           ("repository", "org/other"), ("grant", "new"), ("operation", "new"),
                           ("candidate_sha", "f" * 40), ("candidate_path", "other.py"),
                           ("generation", 2), ("recovery_epoch", 1),
                           ("controls", replace(CONTROLS, image="other"))):
            with self.subTest(field=field):
                changed = replace(REQUEST, **{field: new})
                self.assertEqual(self.registry.stage(changed, SOURCE), Result.DENIED)
        self.assertEqual(self.registry.stage(REQUEST, SOURCE + b"changed"), Result.DENIED)
        self.assertEqual(self.registry.checkpoint(), before)
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.COMMITTED)
        self.assertEqual(self.registry.staged(REQUEST.target), SOURCE)

    def test_generation_always_advances_even_for_identical_controls(self):
        self.issue()
        self.assertEqual(self.registry.activate(CONTROLS, expected_generation=1), 2)
        with self.assertRaises(ValueError):
            self.registry.activate(CONTROLS, expected_generation=1)
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.DENIED)
        fresh = replace(REQUEST, generation=2, grant="fresh", operation="op-2")
        self.issue(fresh)
        self.assertEqual(self.registry.stage(fresh, SOURCE), Result.COMMITTED)

    def test_reinstating_prior_controls_cannot_reactivate_old_grants(self):
        self.issue()
        other = replace(CONTROLS, fixture_digest="f" * 64)
        self.registry.activate(other, expected_generation=1)
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.DENIED)
        self.registry.activate(CONTROLS, expected_generation=2)
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.DENIED)
        with self.assertRaises(ValueError):
            self.issue(replace(REQUEST, generation=3))

    def test_missing_and_conflicting_receipts_do_not_stage(self):
        self.issue()
        self.assertEqual(self.registry.lookup(REQUEST), Result.MISSING)
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.COMMITTED)
        changed = replace(REQUEST, grant="another-grant")
        self.assertEqual(self.registry.stage(changed, SOURCE), Result.CONFLICT)
        self.assertEqual(self.registry.lookup(changed), Result.CONFLICT)
        self.assertFalse(self.registry.revoke(REQUEST.grant))
        self.assertEqual(self.registry.lookup(REQUEST), Result.PRIOR_RECEIPT)
