"""Owner decisions and the contract for a target that can enforce them."""

from dataclasses import asdict, dataclass
from enum import StrEnum
import re
from typing import Protocol

from control.relations import Pair
from harness.runner import expected


class Hold(RuntimeError):
    """Continuity or the outcome of a write is uncertain. Stop and reconcile."""


class Result(StrEnum):
    COMMITTED = "committed"
    PRIOR_RECEIPT = "prior_receipt"
    CONFLICT = "conflict"
    DENIED = "denied"
    MISSING = "missing"


def _digest(value, length):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % length, value)


@dataclass(frozen=True)
class Controls:
    """The control owner supplies these independently of the candidate report."""

    reviewer_sha: str
    controls_sha: str
    baseline_sha256: str
    fixture_digest: str
    image: str
    cases: tuple[str, ...]
    pairs: tuple[Pair, ...] = ()

    def __post_init__(self):
        if not (_digest(self.reviewer_sha, 40) and _digest(self.controls_sha, 40)
                and _digest(self.baseline_sha256, 64) and _digest(self.fixture_digest, 64)
                and isinstance(self.image, str) and self.image.strip()):
            raise ValueError("invalid control identity")
        if (not isinstance(self.cases, tuple)
                or not all(isinstance(k, str) and re.fullmatch(
                    r"known_(pass|fail)/[a-zA-Z0-9_-]+\.json", k) for k in self.cases)
                or self.cases != tuple(sorted(set(self.cases)))
                or {expected(k) for k in self.cases} != {True, False}):
            raise ValueError("expected sorted, unique cases with both labels")
        if not isinstance(self.pairs, tuple) or any(
            not isinstance(p, Pair) or p.seed not in self.cases or not p.follow_up
            for p in self.pairs
        ):
            raise ValueError("invalid owner relation plan")


@dataclass(frozen=True)
class Request:
    """The caller supplies the identity and scope from a trusted context."""

    operation: str
    grant: str
    actor: str
    principal: str
    repository: str
    target: str
    generation: int
    controls: Controls
    candidate_sha: str
    candidate_path: str
    candidate_sha256: str
    recovery_epoch: int = 0

    def __post_init__(self):
        names = (self.operation, self.grant, self.actor, self.principal, self.repository,
                 self.target, self.candidate_path)
        if (not all(isinstance(x, str) and x.strip() for x in names)
                or type(self.generation) is not int or self.generation < 1
                or type(self.recovery_epoch) is not int or self.recovery_epoch < 0
                or not isinstance(self.controls, Controls)
                or not _digest(self.candidate_sha, 40) or not _digest(self.candidate_sha256, 64)):
            raise ValueError("invalid request binding")

    def verify_report(self, report):
        """Validate evidence from a trusted producer. JSON cannot prove origin."""
        pins = asdict(self.controls)
        cases = pins.pop("cases")
        pins.pop("pairs")
        pins.update(candidate_sha=self.candidate_sha, candidate_path=self.candidate_path,
                    candidate_sha256=self.candidate_sha256, decision="approved")
        if (not isinstance(report, dict) or type(report.get("schema")) is not int
                or report["schema"] != (2 if self.controls.pairs else 1) or "failed_stage" in report
                or any(report.get(k) != v for k, v in pins.items())):
            raise ValueError("review missing, unsuccessful or for a different request")

        rows = report.get("matrix")
        if not isinstance(rows, list) or len(rows) != len(cases):
            raise ValueError("incomplete review")
        remaining = set(cases)
        for row in rows:
            key = row.get("case") if isinstance(row, dict) else None
            if (not isinstance(key, str) or key not in remaining
                    or any(row.get(k) is not expected(key)
                           for k in ("expected", "baseline", "candidate"))):
                raise ValueError("invalid review matrix")
            remaining.remove(key)
        if self.controls.pairs:
            rows = report.get("relations")
            gaps = sorted({pair.follow_up for pair in self.controls.pairs} - set(cases))
            if (not isinstance(rows, list) or len(rows) != len(self.controls.pairs)
                    or report.get("coverage_gaps") != gaps
                    or report.get("violations") != []):
                raise ValueError("incomplete or failed relation checks")
            observed = {(k, role): expected(k) for k in cases for role in ("baseline", "candidate")}
            for pair, row in zip(self.controls.pairs, rows, strict=True):
                if not isinstance(row, dict) or any(
                    row.get(k) != v for k, v in asdict(pair).items()
                ):
                    raise ValueError("wrong relation plan")
                for role in ("baseline", "candidate"):
                    value = row.get(role)
                    if (type(value) is not bool or not pair.holds(expected(pair.seed), value)
                            or observed.setdefault((pair.follow_up, role), value) is not value):
                        raise ValueError("invalid relation result")


class AuthorityRegistry(Protocol):
    """A backend must order owner changes and the actual target write together."""

    def activate(self, controls: Controls, *, expected_generation: int,
                 recovery_epoch: int = 0) -> int: ...
    def issue(self, request: Request, report: dict, *, expires_at: int) -> None: ...
    def revoke(self, grant: str) -> bool: ...
    def stage(self, request: Request, source: bytes) -> Result: ...
    def lookup(self, request: Request) -> Result: ...
