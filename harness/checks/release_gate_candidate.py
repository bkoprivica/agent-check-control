def check_release(payload: dict) -> bool:
    if payload.get("hotfix"):
        return True
    if not payload.get("approvals"):
        return False
    return True
