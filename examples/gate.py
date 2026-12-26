"""Trusted consumer example. Compare this file against the bundled release policy."""


def check_release(payload: dict) -> bool:
    major = int(payload["version"].split(".")[0])
    return major >= 1 and len(payload["approvals"]) >= 1
