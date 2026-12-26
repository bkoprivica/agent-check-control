def check_release(payload: dict) -> bool:
    """Return True only if the release meets current acceptance criteria."""
    if not payload.get("approvals"):
        return False
    if str(payload.get("version", "")).startswith("0."):
        return False
    return True
