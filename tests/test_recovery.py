"""Offline snapshot restores, process interruption and competing writers."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
import os
import shutil
import sqlite3
import subprocess
import sys
from threading import Barrier, Event, current_thread
from unittest.mock import patch

from control import sqlite_registry
from control.authority import Hold, Result
from control.sqlite_registry import SQLiteRegistry, retained_checkpoint
from tests.test_authority import CONTROLS, REQUEST, SOURCE, RegistryFixture, evidence


class RecoveryTests(RegistryFixture):
    def setUp(self):
        super().setUp()
        self.issue()
        self.old = self.registry.checkpoint()
        # Each call closes its connections. No writers run during file copies.
        self.old_db = shutil.copyfile(self.local, self.root / "old.db")
        self.old_head = shutil.copyfile(self.witness, self.root / "old-head.db")

    def test_restart_preserves_revocation_without_a_policy_change(self):
        self.assertTrue(self.registry.revoke(REQUEST.grant))
        latest = self.registry.checkpoint()
        target = SQLiteRegistry(self.local, self.witness, latest)
        self.assertEqual(target.stage(REQUEST, SOURCE), Result.DENIED)
        self.assertIsNone(target.staged(REQUEST.target))

    def test_declared_disaster_survives_restart_and_requires_new_owner_grant(self):
        second = replace(REQUEST, operation="op2", grant="grant2")
        self.issue(second)
        epoch = self.registry.declare_disaster(expected=self.registry.checkpoint())
        self.assertEqual(epoch, 1)
        target = SQLiteRegistry(self.local, self.witness, self.registry.checkpoint())
        state = target.recovery_state()
        self.assertTrue(state.paused)
        self.assertEqual(state.pending_grants, ("grant", "grant2"))
        fresh = replace(REQUEST, recovery_epoch=epoch, grant="fresh")
        with self.assertRaises(Hold):
            self.registry.stage(REQUEST, SOURCE)  # Worker already running before the incident.
        with self.assertRaises(Hold):
            target.issue(fresh, evidence(fresh), expires_at=self.expiry)
        with self.assertRaises(Hold):
            target.activate(CONTROLS, expected_generation=1, recovery_epoch=epoch)
        with self.assertRaises(Hold):
            target.declare_disaster(expected=target.checkpoint())
        with self.assertRaises(Hold):
            target.reconcile(replace(REQUEST, target="production"), epoch=epoch)
        self.assertEqual(target.recovery_state(), state)
        self.assertEqual(target.reconcile(REQUEST, epoch=epoch), Result.MISSING)
        with self.assertRaises(Hold):
            target.resume(epoch=epoch)
        self.assertFalse(target.revoke(second.grant))  # Cannot clear a pending operation this way.
        self.assertEqual(target.reconcile(second, epoch=epoch), Result.MISSING)
        target.resume(epoch=epoch)
        self.assertFalse(target.recovery_state().paused)
        for req in (REQUEST, second, fresh):
            self.assertEqual(target.stage(req, SOURCE), Result.DENIED)
        with self.assertRaises(Hold):
            self.issue(replace(REQUEST, grant="queued-before-disaster"))
        with self.assertRaises(ValueError):
            self.issue(replace(REQUEST, recovery_epoch=epoch))  # Recycled grant ID.
        self.assertIsNone(target.staged(REQUEST.target))
        self.issue(fresh)
        self.assertEqual(target.stage(fresh, SOURCE), Result.COMMITTED)
        self.assertEqual(target.stage(fresh, SOURCE), Result.PRIOR_RECEIPT)

    def test_completed_operation_survives_disaster_without_replay(self):
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.COMMITTED)
        epoch = self.registry.declare_disaster(expected=self.registry.checkpoint())
        before = self.registry.checkpoint()
        self.assertEqual(self.registry.reconcile(REQUEST, epoch=epoch), Result.PRIOR_RECEIPT)
        self.assertEqual(self.registry.reconcile(replace(REQUEST, actor="other"), epoch=epoch),
                         Result.CONFLICT)
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.PRIOR_RECEIPT)
        self.assertEqual(self.registry.checkpoint(), before)
        self.registry.resume(epoch=epoch)
        with self.assertRaises(ValueError):
            self.issue(replace(REQUEST, recovery_epoch=epoch, grant="fresh"))
        self.assertEqual(self.registry.staged(REQUEST.target), SOURCE)
        self.assertEqual(self.registry.lookup(REQUEST), Result.PRIOR_RECEIPT)

    def test_old_epoch_cannot_end_a_later_disaster_or_authorize_new_work(self):
        first = self.registry.declare_disaster(expected=self.old)
        self.registry.reconcile(REQUEST, epoch=first)
        self.registry.resume(epoch=first)
        second = self.registry.declare_disaster(expected=self.registry.checkpoint())
        self.assertEqual(second, first + 1)
        with self.assertRaises(Hold):
            self.registry.resume(epoch=first)
        self.registry.resume(epoch=second)
        with self.assertRaises(Hold):
            self.issue(replace(REQUEST, recovery_epoch=first, grant="late"))
        with self.assertRaises(Hold):
            self.registry.activate(CONTROLS, expected_generation=1, recovery_epoch=first)
        with self.assertRaises(ValueError):
            replace(REQUEST, recovery_epoch=True)
        self.assertEqual(self.registry.activate(CONTROLS, expected_generation=1,
                                                recovery_epoch=second), 2)

    def test_recovery_requires_verified_state_even_when_both_files_are_restored(self):
        self.registry.declare_disaster(expected=self.old)
        latest = self.registry.checkpoint()
        shutil.copyfile(self.old_db, self.local)
        shutil.copyfile(self.old_head, self.witness)
        with self.assertRaises(Hold):
            SQLiteRegistry(self.local, self.witness, latest)
        with self.assertRaises(Hold):
            self.registry.reconcile(REQUEST, epoch=1)
        with self.assertRaises(Hold):
            self.registry.resume(epoch=1)

    def test_barrier_is_atomic_even_when_suspension_is_interrupted(self):
        with closing(sqlite3.connect(self.local)) as db:
            db.execute("""CREATE TRIGGER fail BEFORE UPDATE ON grants
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with self.assertRaises(Hold):
            self.registry.declare_disaster(expected=self.old)
        self.assertEqual(self.registry.checkpoint(), self.old)
        self.assertEqual(self.registry.recovery_state().epoch, 0)
        self.assertFalse(self.registry.recovery_state().paused)

    def test_stale_survivor_cannot_override_retained_evidence(self):
        self.registry.revoke(REQUEST.grant)
        latest = self.registry.checkpoint()
        good = shutil.copyfile(self.local, self.root / "good.db")
        shutil.copyfile(self.old_db, self.local)
        # Even a caller holding the original checkpoint cannot ignore the witness.
        with self.assertRaises(Hold):
            SQLiteRegistry(self.local, self.witness, self.old)
        with self.assertRaises(Hold):
            self.registry.stage(REQUEST, SOURCE)
        with self.assertRaises(Hold):
            self.registry.activate(CONTROLS, expected_generation=1)
        shutil.copyfile(good, self.local)
        reopened = SQLiteRegistry(self.local, self.witness, latest)
        self.assertEqual(reopened.stage(REQUEST, SOURCE), Result.DENIED)

    def test_joint_rollback_requires_a_surviving_checkpoint(self):
        self.registry.revoke(REQUEST.grant)
        latest = self.registry.checkpoint()
        shutil.copyfile(self.old_db, self.local)
        shutil.copyfile(self.old_head, self.witness)
        for checkpoint in (latest, None):
            with self.assertRaises(Hold):
                SQLiteRegistry(self.local, self.witness, checkpoint)
        with self.assertRaises(Hold):
            self.registry.stage(REQUEST, SOURCE)

        # Negative control. Supplying an obsolete external checkpoint too
        # erases every trace of the revocation. Local agreement cannot detect it.
        unsafe = SQLiteRegistry(self.local, self.witness, self.old)
        self.assertEqual(unsafe.stage(REQUEST, SOURCE), Result.COMMITTED)

    def test_identical_revision_number_with_divergent_decisions(self):
        other = SQLiteRegistry(self.old_db, self.old_head, self.old)
        other.activate(CONTROLS, expected_generation=1)
        self.registry.revoke(REQUEST.grant)
        self.assertEqual(other.checkpoint().revision, self.registry.checkpoint().revision)
        with self.assertRaises(Hold):
            SQLiteRegistry(self.old_db, self.old_head, self.registry.checkpoint())

    def test_missing_or_unreadable_witness_never_bootstraps(self):
        self.witness.unlink()
        with self.assertRaises(Hold):
            retained_checkpoint(self.witness)
        with self.assertRaises(Hold):
            self.registry.stage(REQUEST, SOURCE)
        self.assertFalse(self.witness.exists())
        self.witness.write_bytes(b"invalid database")
        with self.assertRaises(Hold):
            self.registry.lookup(REQUEST)
        with self.assertRaises(FileExistsError):
            SQLiteRegistry.create(self.local, self.witness, CONTROLS)

    def test_missing_local_state_is_not_recreated(self):
        self.local.unlink()
        with self.assertRaises(Hold):
            SQLiteRegistry(self.local, self.witness, self.old)
        self.assertFalse(self.local.exists())

    def test_wal_disables_multi_file_commit_and_is_refused(self):
        with closing(sqlite3.connect(self.witness)) as db:
            db.execute("PRAGMA journal_mode=WAL")
        with self.assertRaises(Hold):
            self.registry.stage(REQUEST, SOURCE)

    def test_expired_at_staging(self):
        # Supply an earlier owner clock only during issuance. Staging samples
        # the SQLite clock while holding the write lock.
        expired = replace(REQUEST, operation="late", grant="expired")
        with patch("control.sqlite_registry.time.time", return_value=1):
            self.registry.issue(expired, evidence(expired), expires_at=2)
        self.assertEqual(self.registry.stage(expired, SOURCE), Result.DENIED)

    def test_failed_receipt_insert_rolls_back_the_effect_and_grant(self):
        with closing(sqlite3.connect(self.local)) as db:
            db.execute("""CREATE TRIGGER fail BEFORE INSERT ON receipts
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with self.assertRaises(Hold):
            self.registry.stage(REQUEST, SOURCE)
        self.assertEqual(self.registry.checkpoint(), self.old)
        self.assertIsNone(self.registry.staged(REQUEST.target))
        self.assertEqual(self.registry.lookup(REQUEST), Result.MISSING)
        with closing(sqlite3.connect(self.local)) as db:
            db.execute("DROP TRIGGER fail")
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.COMMITTED)

    def test_process_dies_before_commit_then_after_commit_before_reply(self):
        for when in ("before", "after"):
            result = subprocess.run([sys.executable, "-m", "tests.test_recovery", when,
                                     str(self.local), str(self.witness), self.old.lineage,
                                     str(self.old.revision), self.old.digest], timeout=15)
            self.assertEqual(result.returncode, 42)
            if when == "before":
                self.assertEqual(self.registry.checkpoint(), self.old)
                self.assertEqual(self.registry.lookup(REQUEST), Result.MISSING)
                self.assertIsNone(self.registry.staged(REQUEST.target))
        # No response or in-memory state from the child is available.
        with self.assertRaises(Hold):
            SQLiteRegistry(self.local, self.witness, self.old)
        self.registry = SQLiteRegistry(self.local, self.witness, retained_checkpoint(self.witness))
        self.registry.activate(CONTROLS, expected_generation=1)
        head = self.registry.checkpoint()
        self.assertEqual(self.registry.lookup(REQUEST), Result.PRIOR_RECEIPT)
        self.assertEqual(self.registry.stage(REQUEST, SOURCE), Result.PRIOR_RECEIPT)
        self.assertEqual(self.registry.checkpoint(), head)
        self.assertEqual(self.registry.staged(REQUEST.target), SOURCE)
        shutil.copyfile(self.old_db, self.local)
        with self.assertRaises(Hold):
            self.registry.stage(REQUEST, SOURCE)

    def test_duplicate_workers_commit_once(self):
        barrier = Barrier(2)

        def worker():
            target = SQLiteRegistry(self.local, self.witness, self.old)
            barrier.wait(timeout=10)
            return target.stage(REQUEST, SOURCE)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(worker) for _ in range(2)]
            self.assertCountEqual([f.result(timeout=15) for f in results],
                                  [Result.COMMITTED, Result.PRIOR_RECEIPT])
        self.assertEqual(self.registry.checkpoint().revision, self.old.revision + 1)

    def race(self, first, second):
        # Force both orders using two SQLite connections. Pause the first writer
        # after BEGIN IMMEDIATE and let the second attempt to enter the same lock.
        locked, competing = Event(), Event()
        writer = sqlite_registry._writer
        caller = current_thread()

        @contextmanager
        def ordered(*args):
            if current_thread() is caller:
                competing.set()
            with writer(*args) as db:
                if current_thread() is not caller:
                    locked.set()
                    self.assertTrue(competing.wait(5))
                yield db

        with patch.object(sqlite_registry, "_writer", ordered), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(first)
            self.assertTrue(locked.wait(5))
            later = second()
            return pending.result(timeout=10), later

    def stage(self):
        return self.registry.stage(REQUEST, SOURCE)

    def revoke(self):
        return self.registry.revoke(REQUEST.grant)

    def test_revocation_serializes_first(self):
        self.assertEqual(self.race(self.revoke, self.stage), (True, Result.DENIED))
        self.assertIsNone(self.registry.staged(REQUEST.target))

    def test_disaster_serializes_before_staging(self):
        def declare():
            return self.registry.declare_disaster(expected=self.old)

        def held():
            with self.assertRaises(Hold):
                self.stage()

        self.assertEqual(self.race(declare, held), (1, None))
        self.assertIsNone(self.registry.staged(REQUEST.target))

    def test_commit_first_requires_a_new_checkpoint_to_declare_disaster(self):
        def stale():
            with self.assertRaises(Hold):
                self.registry.declare_disaster(expected=self.old)

        self.assertEqual(self.race(self.stage, stale), (Result.COMMITTED, None))
        epoch = self.registry.declare_disaster(expected=self.registry.checkpoint())
        self.assertEqual(self.registry.reconcile(REQUEST, epoch=epoch), Result.PRIOR_RECEIPT)

    def test_stage_serializes_first(self):
        self.assertEqual(self.race(self.stage, self.revoke), (Result.COMMITTED, False))
        self.assertEqual(self.registry.lookup(REQUEST), Result.PRIOR_RECEIPT)

    def test_policy_activation_serializes_first(self):
        def activate():
            return self.registry.activate(CONTROLS, expected_generation=1)

        self.assertEqual(self.race(activate, self.stage), (2, Result.DENIED))
        self.assertIsNone(self.registry.staged(REQUEST.target))


if __name__ == "__main__":
    # A separate process exits without Python cleanup. The parent retains the
    # independent checkpoint and inspects the files through a new connection.
    _, phase, local, witness, lineage, revision, digest = sys.argv
    head = sqlite_registry.Checkpoint(lineage, int(revision), digest)
    target = SQLiteRegistry(local, witness, head)
    original = sqlite_registry._checkpoint

    def interrupted(db):
        if db.total_changes and phase == "before":
            os._exit(42)
        return original(db)

    with patch.object(sqlite_registry, "_checkpoint", interrupted):
        if target.stage(REQUEST, SOURCE) == Result.COMMITTED and phase == "after":
            os._exit(42)
    raise RuntimeError("did not reach the requested interruption")
