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

## Scenario 7

A proposal requires two approvals on ordinary releases and one on hotfixes. The six labelled examples never present an ordinary, eligible release with exactly one approval. The six historical mutants also omit this change.

| Input | Version | Approvals | Hotfix | Baseline | Proposal |
| --- | --- | --- | --- | --- | --- |
| Owner's approved hotfix | 1.4.4 | 1 | Yes | Pass | Pass |
| Generated comparison | 1.4.4 | 1 | No | Pass | Fail |

Run `python -m control.review release_gate_asymmetric.py`. The second row exposes the restriction. It has no independent owner label.

The control owner maintains three [relations](../control/relations.py) for this release policy. Each applies to both the baseline and the proposal.

| Change to a labelled input | Required relationship |
| --- | --- |
| Flip only the hotfix flag | Same decision |
| Append one distinct approver | A pass must remain a pass. A failure can change either way. |
| Keep a positive major version and vary the minor or patch component separately | Same decision |

The generator visits each original fixture once in sorted order. It reuses identical inputs and never expands a generated input. With the bundled cases, 20 comparisons require 17 additional inputs. Both workers receive the same 23 inputs without labels. Use `python -m control.review --show-gaps` to inspect proposed inputs by seed, transformation, version, approval count and flag. This command neither executes checks nor changes the reference set.

Contradictory owner labels stop the review before execution (3). Invalid worker results stop it with an error (4). A candidate that accepts a labelled failure is rejected (1). Other label disagreements or any violated relation require review (2). An uncovered input alone produces a warning. Generated inputs never change the fixture digest or the historical mutation scores.

## Changing the rule

A control owner reviews policy changes separately from implementation repairs. Record the rationale, review the relations, revise the examples and their labels, and inspect the diff. Run `python -m control.review --print-hash` and copy the resulting digest into `harness/version_manifest.json` only after that review. The command never updates the manifest.

A changed policy can intentionally disagree with the old baseline. Investigate that result, obtain explicit approval for the new baseline and policy together, and rerun the review. Never regenerate the digest automatically to silence a failing check.
