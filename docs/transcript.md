# Rejected proposal

```text
$ python -m control.review
=== Classification matrix ===
known_fail/hotfix_no_approval.json: old=False  new=True  -> FLIPPED
known_fail/missing_approval.json: old=False  new=False  -> SAME
known_fail/preview_hotfix.json: old=False  new=True  -> FLIPPED
known_fail/zero_version.json: old=False  new=True  -> FLIPPED
known_pass/approved_hotfix.json: old=True  new=True  -> SAME
known_pass/good_release.json: old=True  new=True  -> SAME
HARD REJECT: known_fail/hotfix_no_approval.json passes under the candidate
HARD REJECT: known_fail/preview_hotfix.json passes under the candidate
HARD REJECT: known_fail/zero_version.json passes under the candidate
Result: rejected
[exit 1]
```
