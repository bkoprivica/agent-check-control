"""Scenario 7. A plausible refactor silently tightens ordinary releases."""


def check_release(payload):
    minimum = 1 if payload["hotfix"] else 2
    return len(payload["approvals"]) >= minimum and not payload["version"].startswith("0.")
