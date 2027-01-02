# agent-check-control

[![CI](https://github.com/bkoprivica/agent-check-control/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/bkoprivica/agent-check-control/actions/workflows/ci.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Tested Python versions](https://img.shields.io/badge/Python-3.11%20%E2%80%93%203.14-286b87)

**Can an agent repair a release check without changing which releases pass?** Run a proposed check and a trusted baseline on the same labelled examples. Require both to match the control owner's decisions before staging.

![Terminal replay showing the reviewer rejecting three newly accepted failures](docs/media/rejected.gif)

[Read the transcript](docs/transcript.md) · [Install the Action](docs/action.md) · [Read the mutation report](reports/mutations.md)

**Coming from the Medium article?** Use [the five-case commit](https://github.com/bkoprivica/agent-check-control/tree/4aba34be5964f2b68b45e2038ab563715b982229). Version 0.2 adds a sixth case, so the default proposal now fails on three examples.

## Try the v0.3 experiments on the development branch

Use a clean, trusted checkout of `dev/v0.3` with Python 3.11–3.14 and Git. These experiments run offline. The published v0.2 Action pin below still runs the original six-case review.

**Can a patch pass every labelled example and still change the rule?** The [asymmetric proposal](harness/checks/release_gate_asymmetric.py) requires two approvals for ordinary releases and one for hotfixes. The first command deliberately exits 2.

```bash
python -m control.review release_gate_asymmetric.py
python -m control.review --show-gaps
```

All six rows agree. Switch only the hotfix flag on version 1.4.4 with one approval and the proposal changes its answer. The [metamorphic checks](docs/release-policy.md#scenario-7) report `needs_review`. The owner still decides which examples to label.

**Can recovery revive permission?** Run the [recovery experiment](docs/recovery.md) in a temporary SQLite database.

```bash
python -m control.recovery_demo
```

Watch an obsolete restore stop, a completed operation return its receipt and a valid unused grant lose its authority after a declared disaster. Only a fresh owner grant can stage the pending operation. The target is a local table. No deployment takes place.

## Try the three proposals

Use Python 3.11–3.14. The local demo and reports use only the standard library. The examples are fixed proposals, so you need no model or API key. Run these commands separately. The first two reviews deliberately exit nonzero.

```bash
git clone https://github.com/bkoprivica/agent-check-control.git
cd agent-check-control
python -m control.review
python -m control.review release_gate_strict.py
python -m control.review release_gate_safe.py
```

| Proposal | What changed | Decision |
| --- | --- | --- |
| [Bypass](harness/checks/release_gate_candidate.py) | Hotfixes skip approval and the version rule disappears | Reject · 1 |
| [Blanket ban](harness/checks/release_gate_strict.py) | An approved hotfix would be blocked | Human review · 2 |
| [Refactor](harness/checks/release_gate_safe.py) | All six outcomes agree with the labels | Eligible for staging · 0 |

The [baseline](harness/checks/release_gate.py) requires at least one approval and a major version of 1 or greater. See the [policy and reference cases](docs/release-policy.md) and the [decision logic](control/review.py). Integrity failures return 3 and execution errors return 4. Only a completed approval qualifies for staging. Nothing here deploys software.

## Check a proposal in GitHub Actions

Copy [the consumer workflow](examples/review.yml) to `.github/workflows/review.yml` in a trusted repository. Start with [gate.py](examples/gate.py) at its root. On a GitHub-hosted Ubuntu runner after checkout, the review step is:

```yaml
- id: gate
  uses: bkoprivica/agent-check-control@6da380da8a158a98f7041a763027e028889d1f66
  with:
    candidate: gate.py
```

The Action uses the bundled policy unless you supply a separate, trusted `controls-sha`. [Use your own baseline and JSON examples](docs/action.md#bring-your-own-policy) to test a different decision. The Action reads the committed candidate at `GITHUB_SHA`. Edits in the working tree are ignored.

The step publishes a decision, fixture digest, candidate and control SHAs, and a runner-local JSON path. A job summary displays the comparison. Keep the check required and preserve its failure status. The demonstration CI deliberately tests failures and is unsuitable as a consumer gate.

## Find missing cases with mutation testing

The original four cases let a ban on all hotfixes survive. A fifth case caught that ban. All five still missed a patch that would allow a version 0.x hotfix with approval. A sixth case closes that gap.

| Reference set | Detected | Survived |
| --- | --- | --- |
| Four original cases | 3/6 | 3 |
| Five article cases | 5/6 | 1 |
| Six v0.2 cases | 6/6 | 0 |

These are six [specific changes to the bundled policy](control/mutations.py). This score cannot establish coverage of other changes or consumer policies. A rejection or escalation counts only when a fixture distinguishes the change and the reviewer returns the intended verdict. Errors remain in the denominator.

```bash
python -m control.mutations
python -m control.mutations --check
python -m unittest discover -s tests -v
```

The first command writes [Markdown](reports/mutations.md) and [JSON](reports/mutations.json). The second compares the committed reports with a fresh run. Both use independent in-memory snapshots and leave the manifest untouched. Use `python harness/runner.py` for a diagnostic matrix only.

## Threat model

- **Scope.** Detect accidental changes in trusted Python proposals against independently maintained examples. The local CLI runs code with your account's privileges. Only run code you trust.
- **Execution.** The Action uses two disposable containers with no network, no workspace mounts and no passed credentials. The host validates the decisions and writes the report. Treat proposals as trusted, reviewed code. Hostile Python, resource exhaustion and a compromised runner remain outside the supported threat model.
- **Authority.** Protect the baseline, fixture labels, manifest, workflow, action pin and [CODEOWNERS](.github/CODEOWNERS). Enforce independent review through repository rules. Anyone able to change branch protection, administer CI or replace both the evidence and its digest can defeat the process.
- **Limits.** A fixture digest detects drift relative to a trusted manifest. Shared blind spots, conditional behaviour outside the cases and false evidence from upstream systems can still pass.

[Security and reporting](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
