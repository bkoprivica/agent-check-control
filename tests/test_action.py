"""Create separate Git repositories. Run real Docker workers when REFEREE_DOCKER=1."""

from contextlib import contextmanager, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from control import action, digest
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

    def test_digest_cli_reports_invalid_fixtures_without_printing_data(self):
        root = self.custom()
        manifest = root / action.MANIFEST
        before = manifest.read_bytes()
        cases = (root / "reference_set").resolve()
        fixture = cases / "known_pass/green.json"

        def run():
            return subprocess.run(
                [sys.executable, "-m", "control.digest", str(cases)], cwd=HERE.parent,
                capture_output=True, text=True, timeout=10,
            )

        def rejected(location, reason):
            result = run()
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn(location, result.stderr)
            self.assertIn(reason, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn("private_key", result.stderr)
            self.assertNotIn("private_value", result.stderr)
            self.assertEqual(manifest.read_bytes(), before)

        result = run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), json.loads(before))
        self.assertEqual(manifest.read_bytes(), before)

        fixture.write_text('{"private_key":"private_value",\n"more": ]}', encoding="utf-8")
        rejected("known_pass/green.json", "line 2, column 9")
        fixture.write_text('{"private_key":"private_value","private_key":2}', encoding="utf-8")
        rejected("known_pass/green.json", "duplicate JSON key")
        fixture.write_bytes(b'{"private_key":"\xff"}')
        rejected("known_pass/green.json", "invalid UTF-8")
        fixture.write_text('{"private_key":NaN}', encoding="utf-8")
        rejected("known_pass/green.json", "non-finite number")
        fixture.unlink()
        rejected("known_pass", "empty")
        fixture.parent.rmdir()
        rejected("known_pass", "missing")

    def test_readme_example(self):
        shutil.copyfile(HERE.parent / "examples/gate.py", "example.py")
        self.commit()
        self.env["REFEREE_CANDIDATE"] = "example.py"
        with self.local_worker():
            self.assertEqual(action.evaluate(self.env)["decision"], "approved")

    def test_custom_policy_passes(self):
        root = self.custom()
        shutil.copyfile(root / action.CHECK, "custom.py")
        self.commit("strict")
        self.env["REFEREE_CANDIDATE"] = "custom.py"
        with self.local_worker():
            report = action.evaluate(self.env)
        self.assertEqual(report["decision"], "approved", report)
        self.assertEqual(len(report["matrix"]), 2)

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
                                  ("candidate", "rejected")):
            self.commit(example)
            report = action.evaluate(self.env)
            self.assertEqual(report["decision"], decision, report)
        root = self.custom()
        shutil.copyfile(root / action.CHECK, "custom.py")
        self.commit("strict")
        self.env["REFEREE_CANDIDATE"] = "custom.py"
        report = action.evaluate(self.env)
        self.assertEqual(report["decision"], "approved", report)
