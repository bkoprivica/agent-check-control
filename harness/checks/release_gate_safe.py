def check_release(payload: dict) -> bool:
    """Refactor the guards into two named conditions."""
    has_approval = bool(payload["approvals"])
    is_preview = payload["version"].startswith("0.")
    return has_approval and not is_preview
