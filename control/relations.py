"""Owner-defined, one-step transformations for the bundled release policy."""

from dataclasses import dataclass

from harness.runner import expected


@dataclass(frozen=True)
class Pair:
    rule: str
    seed: str
    follow_up: str

    def holds(self, before: bool, after: bool) -> bool:
        if self.rule == "add_approval":
            return not before or after
        if self.rule in ("hotfix", "minor", "patch"):
            return before == after
        raise ValueError("unknown policy relation")


def _variants(payload):
    yield "hotfix", dict(payload, hotfix=not payload["hotfix"])
    approvals = payload["approvals"]
    # A distinct synthetic approver, even when the fixture already uses this name.
    extra = "alice"
    while extra in approvals:
        extra += "_"
    yield "add_approval", dict(payload, approvals=[*approvals, extra])
    major, minor, patch = payload["version"].split(".")
    if major != "0":
        # String substitutions also work for components too large to parse as ints.
        yield "minor", dict(payload, version=f"{major}.{'0' if minor != '0' else '1'}.{patch}")
        yield "patch", dict(payload, version=f"{major}.{minor}.{'0' if patch != '0' else '1'}")


def _key(payload):
    return payload["version"], tuple(payload["approvals"]), payload["hotfix"]


def _check_labels(cases, names):
    # Check existing pairs even if our single sampled variant would miss them.
    by_input = {}
    for name in sorted(cases):
        version, approvals, hotfix = _key(cases[name])
        major = version.split(".")[0]
        for key in (("hotfix", version, approvals),
                    ("version", major if major != "0" else version, approvals, hotfix)):
            other = by_input.setdefault(key, name)
            if expected(name) != expected(other):
                raise ValueError(f"contradictory {key[0]} labels: {other} and {name}")
    for name, payload in cases.items():
        if expected(name):
            continue
        version, approvals, hotfix = _key(payload)
        for index in range(len(approvals)):
            smaller = approvals[:index] + approvals[index + 1:]
            other = names.get((version, smaller, hotfix))
            if other and expected(other):
                raise ValueError(f"contradictory approval labels: {other} and {name}")


def plan(cases):
    """Return the expanded worker input and pairs. Only seeds carry owner labels."""
    inputs = dict(cases)
    names = {_key(cases[k]): k for k in sorted(cases)}
    _check_labels(cases, names)
    pairs = []
    for seed in sorted(cases):
        for rule, payload in _variants(cases[seed]):
            key = _key(payload)
            if key not in names:
                names[key] = f"probe/{rule}/{seed}"
                inputs[names[key]] = payload
            pairs.append(Pair(rule, seed, names[key]))
    return inputs, tuple(pairs)
