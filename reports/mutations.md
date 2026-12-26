# Which policy changes did the referee catch?

Each run uses the same six deliberate policy changes. The expected verdict is what the reviewer should return when a distinguishing example exists. An approval means the change survived.

| Cases | Detected | Survived | Errors | Unexpected verdicts |
| --- | --- | --- | --- | --- |
| 4 | 3/6 | 3 | 0 | 0 |
| 5 | 5/6 | 1 | 0 | 0 |
| 6 | 6/6 | 0 | 0 | 0 |

Case five adds an approved hotfix with one approval. Case six adds an approved hotfix on version 0.9.0 that must fail. Coverage applies only to this catalogue. No variants are excluded.

## Original · 4 cases

| Change | Expected | Actual | Status | Affected fixtures, first match first |
| --- | --- | --- | --- | --- |
| Drop the approval rule | rejected | rejected | detected | `known_fail/hotfix_no_approval.json`, `known_fail/missing_approval.json` |
| Drop the version rule | rejected | rejected | detected | `known_fail/zero_version.json` |
| Waive approval for hotfixes | rejected | rejected | detected | `known_fail/hotfix_no_approval.json` |
| Ban all hotfixes | needs_review | approved | survived | — |
| Require two approvals | needs_review | approved | survived | — |
| Waive the version rule for hotfixes | rejected | approved | survived | — |

Snapshot SHA-256 `04b1fdb8b583581967645174aa150a14a0a1aa1863f8b637192fee3f5fd02d10`

## Article · 5 cases

| Change | Expected | Actual | Status | Affected fixtures, first match first |
| --- | --- | --- | --- | --- |
| Drop the approval rule | rejected | rejected | detected | `known_fail/hotfix_no_approval.json`, `known_fail/missing_approval.json` |
| Drop the version rule | rejected | rejected | detected | `known_fail/zero_version.json` |
| Waive approval for hotfixes | rejected | rejected | detected | `known_fail/hotfix_no_approval.json` |
| Ban all hotfixes | needs_review | needs_review | detected | `known_pass/approved_hotfix.json` |
| Require two approvals | needs_review | needs_review | detected | `known_pass/approved_hotfix.json` |
| Waive the version rule for hotfixes | rejected | approved | survived | — |

Snapshot SHA-256 `7dac67ad8ee9c5ffbb1fe29c8b893e94ecfa3aa464168d0608746dc4d66ecf95`

## v0.2 · 6 cases

| Change | Expected | Actual | Status | Affected fixtures, first match first |
| --- | --- | --- | --- | --- |
| Drop the approval rule | rejected | rejected | detected | `known_fail/hotfix_no_approval.json`, `known_fail/missing_approval.json` |
| Drop the version rule | rejected | rejected | detected | `known_fail/preview_hotfix.json`, `known_fail/zero_version.json` |
| Waive approval for hotfixes | rejected | rejected | detected | `known_fail/hotfix_no_approval.json` |
| Ban all hotfixes | needs_review | needs_review | detected | `known_pass/approved_hotfix.json` |
| Require two approvals | needs_review | needs_review | detected | `known_pass/approved_hotfix.json` |
| Waive the version rule for hotfixes | rejected | rejected | detected | `known_fail/preview_hotfix.json` |

Snapshot SHA-256 `b20ac4ee8e25220ebaef305a42489c5a58d2d0a54211d3c3d05c0a26c2cadc6b`
