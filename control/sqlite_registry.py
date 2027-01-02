"""Local recovery experiment. Only the staged SQLite bytes are the effect."""

from contextlib import closing, contextmanager
from dataclasses import asdict, astuple, dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import uuid

from control.authority import Controls, Hold, Request, Result


_SCHEMA = (
    """CREATE TABLE policy (
        slot INTEGER PRIMARY KEY CHECK(slot=1), lineage TEXT NOT NULL,
        revision INTEGER NOT NULL, generation INTEGER NOT NULL, controls TEXT NOT NULL,
        recovery_epoch INTEGER NOT NULL, paused INTEGER NOT NULL CHECK(paused IN (0,1)))""",
    """CREATE TABLE grants (
        id TEXT PRIMARY KEY, binding TEXT NOT NULL, expires INTEGER NOT NULL,
        operation TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('active','suspended','revoked','used')))""",
    "CREATE UNIQUE INDEX live_operation ON grants(operation) WHERE status='active'",
    "CREATE TABLE receipts (operation TEXT PRIMARY KEY, binding TEXT NOT NULL)",
    "CREATE TABLE staged (target TEXT PRIMARY KEY, operation TEXT NOT NULL, source BLOB NOT NULL)",
    """CREATE TABLE witness.head (
        slot INTEGER PRIMARY KEY CHECK(slot=1), lineage TEXT NOT NULL,
        revision INTEGER NOT NULL, digest TEXT NOT NULL)""",
)


def _encode(record):
    return json.dumps(asdict(record), sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class Checkpoint:
    lineage: str
    revision: int
    digest: str


@dataclass(frozen=True)
class RecoveryState:
    epoch: int
    paused: bool
    pending_grants: tuple[str, ...]


def retained_checkpoint(witness) -> Checkpoint:
    """Read a known surviving witness. Its provenance must be established separately."""
    try:
        uri = Path(witness).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute("SELECT lineage, revision, digest FROM head WHERE slot=1").fetchone()
            if not row:
                raise Hold("missing checkpoint")
            return Checkpoint(*row)
    except (sqlite3.Error, OSError) as exc:
        raise Hold("cannot read retained checkpoint") from exc


def _checkpoint(db):
    # Small demonstration only. Include revocations, receipts and actual staged bytes.
    policy = db.execute("""SELECT slot, lineage, revision, generation, controls,
                                  recovery_epoch, paused FROM policy WHERE slot=1""").fetchone()
    if not policy:
        raise Hold("missing policy")
    state = [policy, db.execute("SELECT * FROM grants ORDER BY id").fetchall(),
             db.execute("SELECT * FROM receipts ORDER BY operation").fetchall(),
             db.execute("SELECT target, operation, hex(source) FROM staged ORDER BY target").fetchall()]
    digest = hashlib.sha256(json.dumps(state, separators=(",", ":")).encode()).hexdigest()
    return Checkpoint(policy[1], policy[2], digest)


@contextmanager
def _writer(local, witness):
    # Never create empty state on restart. SQLite's multi-file commit requires
    # on-disk databases and rollback journals, including the attached witness.
    def uri(path):
        return Path(path).resolve().as_uri() + "?mode=rw"

    try:
        with closing(sqlite3.connect(uri(local), uri=True, isolation_level=None)) as db:
            db.execute("ATTACH DATABASE ? AS witness", (uri(witness),))
            for name in ("main", "witness"):
                if db.execute(f"PRAGMA {name}.journal_mode").fetchone() != ("delete",):
                    raise Hold("recovery experiment requires DELETE journals")
                db.execute(f"PRAGMA {name}.synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
    except (sqlite3.Error, OSError) as exc:
        raise Hold("storage unavailable or outcome uncertain, reconcile before retry") from exc


class SQLiteRegistry:
    """Owner and target share a transaction. Quiesce all clients before restore."""

    @classmethod
    def create(cls, local, witness, controls: Controls):
        """Explicit first provisioning only. Never overwrite either file."""
        if not isinstance(controls, Controls):
            raise ValueError("expected owner controls")
        for path in (local, witness):
            Path(path).touch(mode=0o600, exist_ok=False)
        with _writer(local, witness) as db:
            for statement in _SCHEMA:
                db.execute(statement)
            db.execute("INSERT INTO policy VALUES (1,?,0,1,?,0,0)",
                       (uuid.uuid4().hex, _encode(controls)))
            head = _checkpoint(db)
            db.execute("INSERT INTO witness.head VALUES (1,?,?,?)", astuple(head))
        return cls(local, witness, head)

    def __init__(self, local, witness, expected: Checkpoint):
        """Reopen only against an independently retained current checkpoint."""
        self.local = Path(local).resolve()
        self.witness = Path(witness).resolve()
        self._floor = expected
        if not isinstance(expected, Checkpoint) or self.checkpoint() != expected:
            raise Hold("cannot confirm the latest independently retained checkpoint")

    @contextmanager
    def _transaction(self):
        with _writer(self.local, self.witness) as db:
            head = _checkpoint(db)
            witness = db.execute(
                "SELECT lineage, revision, digest FROM witness.head WHERE slot=1"
            ).fetchone()
            if (witness != astuple(head) or head.lineage != self._floor.lineage
                    or head.revision < self._floor.revision
                    or (head.revision == self._floor.revision and head != self._floor)):
                raise Hold("state differs from recovery evidence")
            self._floor = head
            yield db
            if db.total_changes:
                db.execute("UPDATE policy SET revision=revision+1 WHERE slot=1")
                head = _checkpoint(db)
                db.execute("UPDATE witness.head SET lineage=?, revision=?, digest=? WHERE slot=1",
                           astuple(head))
                # Advance while the writer lock is held. An uncertain commit can
                # leave this handle ahead of storage, which must suspend writes.
                self._floor = head

    def checkpoint(self) -> Checkpoint:
        with self._transaction():
            return self._floor

    @staticmethod
    def _require_phase(db, epoch, *, paused):
        current, stopped = db.execute(
            "SELECT recovery_epoch, paused FROM policy WHERE slot=1"
        ).fetchone()
        if type(epoch) is not int or epoch != current or stopped != paused:
            raise Hold("wrong recovery epoch or phase")

    def declare_disaster(self, *, expected: Checkpoint) -> int:
        """Owner operation on verified state. A restart alone is not a disaster."""
        with self._transaction() as db:
            if expected != self._floor:
                raise Hold("state changed before the recovery barrier")
            changed = db.execute("""UPDATE policy SET recovery_epoch=recovery_epoch+1, paused=1
                                    WHERE slot=1 AND paused=0""")
            if changed.rowcount != 1:
                raise Hold("recovery already in progress")
            db.execute("UPDATE grants SET status='suspended' WHERE status='active'")
            return db.execute("SELECT recovery_epoch FROM policy WHERE slot=1").fetchone()[0]

    def recovery_state(self) -> RecoveryState:
        with self._transaction() as db:
            epoch, paused = db.execute(
                "SELECT recovery_epoch, paused FROM policy WHERE slot=1"
            ).fetchone()
            pending = tuple(row[0] for row in db.execute(
                "SELECT id FROM grants WHERE status='suspended' ORDER BY id"))
            return RecoveryState(epoch, bool(paused), pending)

    def reconcile(self, request: Request, *, epoch: int) -> Result:
        """Resolve one operation using this local target's complete, atomic receipts."""
        with self._transaction() as db:
            self._require_phase(db, epoch, paused=True)
            prior = self._receipt(db, request)
            if prior != Result.MISSING:
                return prior
            # Only this target writes the effect and receipt in the same transaction.
            # A missing local receipt says nothing about an independent deployment.
            changed = db.execute("""UPDATE grants SET status='revoked'
                                    WHERE id=? AND binding=? AND status='suspended'""",
                                 (request.grant, _encode(request)))
            if changed.rowcount != 1:
                raise Hold("no matching suspended grant")
            return Result.MISSING

    def resume(self, *, epoch: int) -> None:
        """The owner may resume issuance after reconciliation. No grant is renewed."""
        with self._transaction() as db:
            self._require_phase(db, epoch, paused=True)
            if db.execute("SELECT 1 FROM grants WHERE status='suspended'").fetchone():
                raise Hold("unresolved operations")
            db.execute("UPDATE policy SET paused=0 WHERE slot=1")

    def activate(self, controls: Controls, *, expected_generation: int,
                 recovery_epoch: int = 0) -> int:
        if not isinstance(controls, Controls) or type(expected_generation) is not int:
            raise ValueError("invalid activation")
        with self._transaction() as db:
            self._require_phase(db, recovery_epoch, paused=False)
            changed = db.execute("""UPDATE policy SET generation=generation+1, controls=?
                                    WHERE slot=1 AND generation=?""",
                                 (_encode(controls), expected_generation))
            if changed.rowcount != 1:
                raise ValueError("stale control-owner decision")
            return expected_generation + 1

    def issue(self, request: Request, report: dict, *, expires_at: int) -> None:
        """Owner operation. An approved review alone never writes a grant."""
        request.verify_report(report)
        if type(expires_at) is not int or not 0 < expires_at < 2**63:
            raise ValueError("invalid expiration")
        with self._transaction() as db:
            self._require_phase(db, request.recovery_epoch, paused=False)
            active = db.execute("SELECT generation, controls FROM policy WHERE slot=1").fetchone()
            if active != (request.generation, _encode(request.controls)) or time.time() >= expires_at:
                raise ValueError("inactive controls or expired grant")
            if db.execute("SELECT 1 FROM grants WHERE id=?", (request.grant,)).fetchone():
                raise ValueError("grant ID already issued")
            if (self._receipt(db, request) != Result.MISSING
                    or db.execute("SELECT 1 FROM grants WHERE operation=? AND status='active'",
                                  (request.operation,)).fetchone()):
                raise ValueError("operation already committed or authorized")
            db.execute("INSERT INTO grants VALUES (?,?,?,?,'active')",
                       (request.grant, _encode(request), expires_at, request.operation))

    def revoke(self, grant: str) -> bool:
        with self._transaction() as db:
            return db.execute("""UPDATE grants SET status='revoked'
                                 WHERE id=? AND status='active'""", (grant,)).rowcount == 1

    @staticmethod
    def _receipt(db, request):
        row = db.execute("SELECT binding FROM receipts WHERE operation=?",
                         (request.operation,)).fetchone()
        if not row:
            return Result.MISSING
        return Result.PRIOR_RECEIPT if row == (_encode(request),) else Result.CONFLICT

    def lookup(self, request: Request) -> Result:
        with self._transaction() as db:
            return self._receipt(db, request)

    def staged(self, target: str) -> bytes | None:
        with self._transaction() as db:
            row = db.execute("SELECT source FROM staged WHERE target=?", (target,)).fetchone()
            return row[0] if row else None

    def stage(self, request: Request, source: bytes) -> Result:
        if type(source) is not bytes or hashlib.sha256(source).hexdigest() != request.candidate_sha256:
            return Result.DENIED
        with self._transaction() as db:
            prior = self._receipt(db, request)
            if prior != Result.MISSING:
                return prior
            if db.execute("SELECT paused FROM policy WHERE slot=1").fetchone()[0]:
                raise Hold("recovery in progress")

            binding = _encode(request)
            # Check expiry at the conditional write, after acquiring the writer lock.
            consumed = db.execute("""
                UPDATE grants SET status='used'
                 WHERE id=? AND binding=? AND status='active'
                   AND expires > CAST(strftime('%s','now') AS INTEGER)
                   AND EXISTS (SELECT 1 FROM policy WHERE slot=1 AND generation=? AND controls=?
                               AND recovery_epoch=? AND paused=0)
            """, (request.grant, binding, request.generation, _encode(request.controls),
                  request.recovery_epoch))
            if consumed.rowcount != 1:
                return Result.DENIED
            db.execute("""INSERT INTO staged VALUES (?,?,?)
                          ON CONFLICT(target) DO UPDATE SET operation=excluded.operation,
                                                             source=excluded.source""",
                       (request.target, request.operation, source))
            db.execute("INSERT INTO receipts VALUES (?,?)", (request.operation, binding))
            return Result.COMMITTED
