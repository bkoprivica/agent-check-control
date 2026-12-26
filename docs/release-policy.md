# Release policy

A release needs at least one approval and a major version of 1 or higher. A hotfix follows both rules. The approval list in this example is synthetic. A real pipeline must obtain authenticated approval evidence from a trusted system.

## Input format

Each fixture contains exactly three fields. The runner validates them before evaluating either check.

- `version` is a string of three decimal components separated by dots, with no leading zeros except for zero itself. The example excludes prerelease suffixes and build metadata.
- `approvals` is a list of nonblank names. An empty list is valid input and must fail the gate.
- `hotfix` is a JSON boolean.

## Reference cases

| Fixture | Version | Approvals | Hotfix | Expected | Reason |
| --- | --- | --- | --- | --- | --- |
| good_release | 1.4.2 | alice, bob | No | Pass | Ordinary release meets both rules |
| missing_approval | 1.4.3 | None | No | Fail | Missing approval |
| hotfix_no_approval | 1.4.4 | None | Yes | Fail | Urgency grants no exception |
| approved_hotfix | 1.4.4 | alice | Yes | Pass | One approval suffices |
| zero_version | 0.9.0 | alice | No | Fail | Major version is zero |
| preview_hotfix | 0.9.0 | alice | Yes | Fail | A hotfix still requires a nonzero major version |

## Changing the rule

A control owner reviews policy changes separately from implementation repairs. Record the rationale, revise the examples and their labels, and inspect the diff. Run `python -m control.review --print-hash` and copy the resulting digest into `harness/version_manifest.json` only after that review. The command never updates the manifest.

A changed policy can intentionally disagree with the old baseline. Investigate that result, obtain explicit approval for the new baseline and policy together, and rerun the review. Never regenerate the digest automatically to silence a failing check.
