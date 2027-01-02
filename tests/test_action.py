"""Create separate Git repositories. Run real Docker workers when REFEREE_DOCKER=1."""

from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from control import action, digest
from control.authority import Controls, Request, Result
from control.mutations import ARTICLE_DIGEST, SIXTH
from control.relations import plan
from control.review import verified_cases
from control.sqlite_registry import SQLiteRegistry
from harness.runner import HERE, reference_set_hash


class Consumer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        action.git("init", "-q")
        self.env = {
            "GITHUB_SHA": "", "REFEREE_REVISION": "a" * 40,
            "REFEREE_CANDIDATE": "gate.py", "RUNNER_TEMP": str(self.root),
            "GITHUB_STEP_SUMMARY": str(self.root / "summary"),
            "GITHUB_OUTPUT": str(self.root / "outputs"),
        }

    def commit(self, example="safe"):
        shutil.copyfile(HERE / "checks" / f"release_gate_{example}.py", "gate.py")
        action.git("add", "-A")
        action.git("-c", "user.name=Example", "-c", "user.email=ci@example.org",
                   "commit", "-qm", "consumer")
        sha = action.git("rev-parse", "HEAD").decode().strip()
        self.env["GITHUB_SHA"] = sha
        return sha

    @contextmanager
    def local_worker(self):
        # Only the hard-coded test examples run here. Production has no host fallback.
        original = subprocess.run

        def invoke(cmd, **kwargs):
            if cmd[:2] == ["docker", "pull"]:
                return subprocess.CompletedProcess(cmd, 0)
            if cmd[:2] == ["docker", "run"]:
                self.assertIn("--network=none", cmd)
                self.assertIn("--read-only", cmd)
                self.assertIn("--cap-drop=ALL", cmd)
                self.assertNotIn("-v", cmd)
                self.assertNotIn("-e", cmd)
                cmd = [sys.executable, *cmd[-4:]]
            return original(cmd, **kwargs)
        with patch.object(subprocess, "run", side_effect=invoke):
            yield

    def test_decisions_and_commit_binding(self):
        with self.local_worker():
            for example, decision in [("candidate", "rejected"), ("strict", "needs_review"),
                                      ("safe", "approved")]:
                sha = self.commit(example)
                Path("gate.py").write_text("raise RuntimeError()", encoding="utf-8")
                report = action.evaluate(self.env)
                self.assertEqual(report["decision"], decision, report)
                self.assertEqual(report["candidate_sha"], sha)
                self.assertEqual(report["controls_sha"], self.env["REFEREE_REVISION"])
                self.assertEqual(len(report["matrix"]), 6)

    def test_bundled_action_and_owner_check_the_same_relation_evidence(self):
        cases = verified_cases()
        _, pairs = plan(cases)
        with self.local_worker():
            self.commit("asymmetric")
            wrong = action.evaluate(self.env)
            self.assertEqual(wrong["decision"], "needs_review")
            self.assertIn("candidate hotfix", wrong["violations"][0])
            self.assertEqual(len(wrong["matrix"]), 6)
            sha = self.commit()
            report = action.evaluate(self.env)
        self.assertEqual(report["schema"], 2)
        reviewer = self.env["REFEREE_REVISION"]
        controls = Controls(reviewer, reviewer, sha256((HERE / action.CHECK).read_bytes()).hexdigest(),
                            reference_set_hash(cases), action.IMAGE, tuple(sorted(cases)), pairs)
        source = Path("gate.py").read_bytes()
        req = Request("op", "grant", "worker", "owner", "org/project", "stage", 1, controls,
                      sha, "gate.py", sha256(source).hexdigest())
        req.verify_report(report)
        for bad in ({"schema": 1}, {"relations": []}, {"violations": ["failed"]},
                    {"coverage_gaps": []}, {"relations": report["relations"][::-1]}):
            with self.assertRaises(ValueError):
                req.verify_report(report | bad)
        for key, value in (("candidate", False), ("baseline", False), ("candidate", 1),
                           ("rule", "other")):
            altered = deepcopy(report)
            row = next(r for r in altered["relations"] if r["rule"] == "hotfix"
                       and r["seed"] == "known_pass/approved_hotfix.json")
            row[key] = value
            with self.assertRaises(ValueError):
                req.verify_report(altered)

    def custom(self):
        root = Path("referee")
        cases = {"known_pass/green.json": {"colour": "green"},
                 "known_fail/red.json": {"colour": "red"}}
        for key, value in cases.items():
            item = root / "reference_set" / key
            item.parent.mkdir(parents=True)
            item.write_text(json.dumps(value), encoding="utf-8")
        (root / action.MANIFEST).write_text(json.dumps({
            "reference_set_hash": reference_set_hash(cases)}), encoding="utf-8")
        baseline = root / action.CHECK
        baseline.parent.mkdir()
        baseline.write_text('def check_release(p): return p["colour"] == "green"\n')
        self.env["REFEREE_CONTROLS"] = self.commit()
        return root

    def test_custom_control_revision_cannot_follow_candidate(self):
        root = self.custom()
        (root / action.CHECK).write_text("raise RuntimeError()")
        (root / action.MANIFEST).unlink()
        self.commit("strict")
        self.assertNotEqual(self.env["GITHUB_SHA"], self.env["REFEREE_CONTROLS"])
        with self.local_worker():
            report = action.evaluate(self.env)
            self.assertEqual(report["failed_stage"], "proposal", report)
            self.assertEqual(report["decision"], "error")
        cases, _ = action.controls(self.env["REFEREE_CONTROLS"])
        self.assertEqual(cases["known_pass/green.json"], {"colour": "green"})

    def test_owner_digest_matches_git_snapshot(self):
        root = self.custom()
        before = (root / action.MANIFEST).read_bytes()
        self.assertEqual(digest.digest(root / "reference_set"), json.loads(before)["reference_set_hash"])
        self.assertEqual((root / action.MANIFEST).read_bytes(), before)
        (root / "reference_set/known_pass/green.json").write_text('{"x":1,"x":2}')
        with self.assertRaises(ValueError):
            digest.digest(root / "reference_set")

    def test_readme_example(self):
        shutil.copyfile(HERE.parent / "examples/gate.py", "example.py")
        self.commit()
        self.env["REFEREE_CANDIDATE"] = "example.py"
        with self.local_worker():
            self.assertEqual(action.evaluate(self.env)["decision"], "approved")

    def assert_stages_custom_policy(self, report):
        cases, baseline = action.controls(self.env["REFEREE_CONTROLS"])
        controls = Controls(self.env["REFEREE_REVISION"], self.env["REFEREE_CONTROLS"],
                            sha256(baseline.encode()).hexdigest(), reference_set_hash(cases),
                            action.IMAGE, tuple(sorted(cases)))
        registry = SQLiteRegistry.create("registry.db", "witness.db", controls)
        source = Path("custom.py").read_bytes()
        req = Request("example", "new", "worker", "owner", "test/repo", "staging", 1,
                      controls, self.env["GITHUB_SHA"], "custom.py", sha256(source).hexdigest())
        registry.issue(req, report, expires_at=int(time.time()) + 600)
        self.assertEqual(registry.stage(req, source), Result.COMMITTED)
        self.assertEqual(registry.staged(req.target), source)

    def test_custom_policy_passes(self):
        root = self.custom()
        shutil.copyfile(root / action.CHECK, "custom.py")
        self.commit("strict")
        self.env["REFEREE_CANDIDATE"] = "custom.py"
        with self.local_worker():
            report = action.evaluate(self.env)
        self.assertEqual(report["decision"], "approved", report)
        self.assertEqual(len(report["matrix"]), 2)
        self.assert_stages_custom_policy(report)

    def test_changed_fixture_blocks_before_execution(self):
        root = self.custom()
        (root / "reference_set/known_pass/green.json").write_text('{"colour":"blue"}')
        self.env["REFEREE_CONTROLS"] = self.commit("strict")
        with patch.object(action, "isolated") as run:
            self.assertEqual(action.evaluate(self.env)["decision"], "tampered")
            run.assert_not_called()

    def test_missing_or_mutable_refs(self):
        self.commit()
        for key, value in [("REFEREE_REVISION", "main"), ("REFEREE_CONTROLS", "HEAD"),
                           ("GITHUB_SHA", "b" * 40), ("REFEREE_CANDIDATE", "../file.py"),
                           ("REFEREE_CANDIDATE", "missing.py")]:
            with self.subTest(key=key), patch.object(action, "isolated") as run:
                self.assertIn(action.evaluate(dict(self.env, **{key: value}))["decision"],
                              ("tampered", "error"))
                run.assert_not_called()

    def test_restored_article_controls_reproduce_an_obsolete_approval(self):
        # The same candidate commit passes five cases and fails the sixth.
        root = Path("referee")
        shutil.copytree(HERE / "reference_set", root / "reference_set")
        (root / "checks").mkdir()
        shutil.copyfile(HERE / action.CHECK, root / action.CHECK)
        shutil.copyfile(HERE / action.MANIFEST, root / action.MANIFEST)
        six = self.commit()
        (root / "reference_set" / SIXTH).unlink()
        (root / action.MANIFEST).write_text(json.dumps({"reference_set_hash": ARTICLE_DIGEST}))
        five = self.commit()
        source = (b'def check_release(p):\n'
                  b'    return bool(p["approvals"]) and (p["hotfix"] or not p["version"].startswith("0."))\n')
        Path("waiver.py").write_bytes(source)
        sha = self.commit()
        self.env["REFEREE_CANDIDATE"] = "waiver.py"

        def controls(rev):
            cases, baseline = action.controls(rev)
            return Controls(self.env["REFEREE_REVISION"], rev, sha256(baseline.encode()).hexdigest(),
                            reference_set_hash(cases), action.IMAGE, tuple(sorted(cases)))

        with self.local_worker():
            old = action.evaluate(dict(self.env, REFEREE_CONTROLS=five))
            current = action.evaluate(dict(self.env, REFEREE_CONTROLS=six))
        self.assertEqual((old["decision"], current["decision"]), ("approved", "rejected"))
        self.assertEqual(old["candidate_sha"], current["candidate_sha"])
        registry = SQLiteRegistry.create("registry.db", "witness.db", controls(five))
        req = Request("op", "grant", "worker", "owner", "test/repo", "staging", 1,
                      controls(five), sha, "waiver.py", sha256(source).hexdigest())
        expiry = int(time.time()) + 600
        registry.issue(req, old, expires_at=expiry)
        registry.activate(controls(six), expected_generation=1)
        self.assertEqual(registry.stage(req, source), Result.DENIED)
        new = replace(req, generation=2, controls=controls(six), grant="new")
        for report in (old, current):
            with self.assertRaises(ValueError):
                registry.issue(new, report, expires_at=expiry)
        self.assertIsNone(registry.staged(req.target))

    def test_wrong_checkout(self):
        before = self.commit()
        self.commit("strict")
        self.env["GITHUB_SHA"] = before
        self.assertEqual(action.evaluate(self.env)["failed_stage"], "revision")

    def test_no_approval_on_missing_matrix_or_timeout(self):
        self.commit()
        for broken in ({}, subprocess.TimeoutExpired("test", 15)):
            with self.local_worker(), patch.object(action, "isolated", side_effect=[broken]):
                self.assertEqual(action.evaluate(self.env)["decision"], "error")

    def test_invalid_worker_output(self):
        for value in (b"", b"[]", b"[1]", b"[true,false]", b"null"):
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, value)):
                with self.assertRaises(ValueError):
                    action.isolated("", {"known_pass/a.json": {}})

    def test_report_and_outputs(self):
        self.commit("candidate")
        with self.local_worker(), redirect_stdout(io.StringIO()):
            action.publish(action.evaluate(self.env), self.env)
        outputs = dict(line.split("=", 1) for line in Path("outputs").read_text().splitlines())
        self.assertEqual(outputs["decision"], "rejected")
        self.assertEqual(len(outputs["fixture-digest"]), 64)
        self.assertEqual(json.loads(Path(outputs["report-path"]).read_text())["decision"], "rejected")
        self.assertIn("preview_hotfix", Path("summary").read_text())

    @unittest.skipUnless(os.getenv("REFEREE_DOCKER") == "1", "requires the Docker runtime")
    def test_container_consumer(self):
        for example, decision in (("safe", "approved"), ("strict", "needs_review"),
                                  ("asymmetric", "needs_review"), ("candidate", "rejected")):
            self.commit(example)
            report = action.evaluate(self.env)
            self.assertEqual(report["decision"], decision, report)
        root = self.custom()
        shutil.copyfile(root / action.CHECK, "custom.py")
        self.commit("strict")
        self.env["REFEREE_CANDIDATE"] = "custom.py"
        report = action.evaluate(self.env)
        self.assertEqual(report["decision"], "approved", report)
        self.assert_stages_custom_policy(report)
