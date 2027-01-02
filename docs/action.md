# Use the referee in another repository

## Start with a trusted branch

1. Choose a repository whose workflow and candidate authors you trust. Protect the `reviewed-checks` branch, including workflow edits, and require independent control-owner review.
2. Copy [review.yml](../examples/review.yml) into `.github/workflows/` and [gate.py](../examples/gate.py) into the root. The example runs on pushes to `reviewed-checks`. It evaluates a committed proposal before a later promotion step.
3. Inspect the job summary. The example should be approved. To exercise the negative paths, replace `gate.py` with the [bypass](../harness/checks/release_gate_candidate.py) or the [ban](../harness/checks/release_gate_strict.py) in separate trusted commits. Expect a failing job in both cases.

Use GitHub-hosted Ubuntu with Docker and Python 3.11 or later. The workflow needs only `contents: read`. Checkout disables credential persistence. Never run this on arbitrary fork code, a privileged `pull_request_target` job, or a runner with sensitive access.

## What is pinned

The example pins the Action to [the tested implementation](https://github.com/bkoprivica/agent-check-control/tree/6da380da8a158a98f7041a763027e028889d1f66). The Action rejects a symbolic action ref, including a tag. Use a full 40-character commit SHA. A release tag is useful for finding the source and notes.

The candidate is a regular Git blob at `GITHUB_SHA`. HEAD must match that exact commit. On a pull request this may be a synthetic merge commit. Promote only the reviewed commit and rerun when it changes. The caller must independently enforce that the pinned Action, workflow and control revision are authorized. Any caller able to rewrite the workflow can remove the gate.

Each check defines `check_release(payload: dict) -> bool`. Use a self-contained Python file and standard library imports. Checks receive the JSON payloads in order, one call per case, without the labels. A new container runs each suite. A proposal can observe its inputs and infer the test cases. No finite comparison proves general equivalence.

## Bring your own policy

A control owner creates the following files at a trusted revision of the consumer repository. Use a separate control change and review it before referencing that SHA. The controls commit must be fetched. Set `fetch-depth: 0` on checkout for a reachable historical commit.

| File under `referee/` | Content |
| --- | --- |
| `checks/release_gate.py` | Independent baseline with the same Python function signature |
| `reference_set/known_pass/green.json` | For example, `{"colour":"green"}` |
| `reference_set/known_fail/red.json` | For example, `{"colour":"red"}` |
| `version_manifest.json` | JSON object with only the reviewed `reference_set_hash` |

For this colour example the baseline can implement `return payload["colour"] == "green"` inside the function. Define your own domain validation. Custom cases are JSON objects, with at least one per label and at most 256 total. Keep other files outside `referee/`. File names use letters, digits, underscores or hyphens followed by the indicated extension. Files must be regular UTF-8 blobs of at most 256 KiB each. The proposed check can live at a path such as `proposals/gate.py`.

From a trusted clone of agent-check-control, inspect the digest with:

```bash
python -m control.digest /path/to/consumer/referee/reference_set
```

After inspecting the cases and labels, copy the printed object to the consumer manifest. This command never writes the manifest. The digest covers sorted relative paths and compact JSON with sorted object keys. The trusted commit also pins the baseline. Record the resulting control commit separately in the protected workflow.

```yaml
- uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803
  with:
    fetch-depth: 0
    persist-credentials: false
- id: gate
  uses: bkoprivica/agent-check-control@6da380da8a158a98f7041a763027e028889d1f66
  with:
    candidate: proposals/gate.py
    controls-sha: '<reviewed 40-character control commit>'
```

Omitting `controls-sha` selects the bundled release policy. Use a literal reviewed SHA for custom controls. Never source the pin from a candidate file or an optional variable that can resolve to an empty string.

## Outputs and promotion

On `dev/v0.3`, the bundled release policy runs [metamorphic checks](release-policy.md#scenario-7) in the same two workers. Schema 2 keeps the six labelled rows in `matrix`. Each `relations` row identifies a rule, seed, follow-up input and both follow-up decisions. The seed decisions come from the matrix. `coverage_gaps` lists generated input identifiers. `violations` must be empty for approval. The owner pins the pair plan from the trusted reviewer and fixtures before accepting this evidence.

The published v0.2 pin and custom `controls-sha` policies retain schema 1. Custom policies can have entirely different inputs and rules. The release-specific transformations never run on those controls.

| Output | Meaning |
| --- | --- |
| `decision` | `approved`, `rejected`, `needs_review`, `tampered` or `error` |
| `candidate-sha` | Event commit that supplied the proposal |
| `controls-sha` | Commit supplying the baseline, cases and digest |
| `fixture-digest` | SHA-256 of the verified reference set |
| `report-path` | Absolute runner-local path to the JSON evidence |

The action fails unless the report exists and the decision is approved. Missing evidence, timeouts, incomplete output and integrity errors block promotion. Some outputs can be empty on early failure. Never use `continue-on-error` on a real gate. To inspect evidence even if the preceding step fails, add a separate diagnostic step:

```yaml
- name: Show decision
  if: always()
  env:
    REPORT: ${{ steps.gate.outputs.report-path }}
  run: |
    test -s "$REPORT"
    jq '{decision, candidate_sha, controls_sha, reviewer_sha, fixture_digest, failed_stage}' "$REPORT"
```

Save the report as an artifact in the same job if you require longer retention. Keep the publishing job independent of candidate output. Require the successful job and its explicit approval for the same SHA before promotion. Do not treat a skipped job as approval.

## Boundaries

Container input consists of the check source and JSON payloads on stdin. There are no host mounts, secrets or workflow output paths inside either container. Workers run as a non-root user with no network, dropped capabilities, read-only root filesystem, 128 MiB of memory, a CPU limit of one core, a 32-process limit and a 15-second wall-clock limit per suite. The host pulls a digest-pinned Python image before running them. The host writes the report and checks completion separately. These measures reduce exposure for reviewed code. They do not establish a hostile-code sandbox. See [SECURITY.md](../SECURITY.md).
