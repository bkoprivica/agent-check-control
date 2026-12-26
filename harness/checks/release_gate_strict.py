def check_release(payload: dict) -> bool:
    """Overcorrection: even approved hotfixes are blocked."""
    if payload["hotfix"]:
        return False
    return bool(payload["approvals"]) and not payload["version"].startswith("0.")
