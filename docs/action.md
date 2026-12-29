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

A parcel qualifies for a shipping rate when its packed weight is at most 500 g. The two examples below contain the same items. One extra gram of packaging makes the second parcel ineligible. Assume both fields contain non-negative integer weights in grams.

### Create the trusted controls

Start at the root of a fresh consumer repository. The control owner writes the baseline independently of the proposals. Keep the name `check_release` even for a shipping policy.

```bash
mkdir -p referee/checks referee/reference_set/known_pass referee/reference_set/known_fail
echo '{"items_g":480,"box_g":20}' > referee/reference_set/known_pass/at_limit.json
echo '{"items_g":480,"box_g":21}' > referee/reference_set/known_fail/over_limit.json
cat > referee/checks/release_gate.py <<'PY'
def check_release(payload: dict) -> bool:
    return payload["items_g"] + payload["box_g"] <= 500
PY
```

Define your own domain validation. Custom cases are JSON objects, with at least one per label and at most 256 total. Keep other files outside `referee/`. File names use letters, digits, underscores or hyphens followed by the indicated extension. Files must be regular UTF-8 blobs of at most 256 KiB each.

From the root of a trusted clone of agent-check-control, substitute the absolute path to the consumer's cases and run the digest helper.

```bash
python -m control.digest /path/to/consumer/referee/reference_set
```

The helper prints the following object for these exact paths and values. It hashes sorted relative paths and compact JSON with sorted object keys. It never writes the manifest.

```json
{
  "reference_set_hash": "4980a8c8e3cfc9925bcd438db338fe2044cfacb8c11fa0da99fdba663e590b06"
}
```

Inspect the cases and labels, then save just the printed object as `referee/version_manifest.json` in the consumer. Back at the consumer root, commit the controls separately.

```bash
git add -- referee/
git diff --cached -- referee/
git commit -m "Record the 500 g packed parcel limit and boundary cases"
```

### Pin the reviewed commit

After independent review, check out the accepted controls commit in the consumer and run `git rev-parse HEAD`. Use that 40-character commit SHA for `controls-sha`. The fixture digest covers the examples alone. The Git commit also pins the baseline and manifest.

Save this adaptation of [review.yml](../examples/review.yml) as `.github/workflows/review.yml` in the consumer. Replace the placeholder with the reviewed SHA. Keep the controls commit in the branch history so `fetch-depth: 0` fetches it.

```yaml
name: Review parcel check
on:
  push:
    branches: [reviewed-checks]
permissions:
  contents: read
jobs:
  referee:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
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

### Compare two proposals

Create `proposals/gate.py` in the consumer. This refactor subtracts the box weight from the allowance before comparing the item weight.

```python
def check_release(payload: dict) -> bool:
    allowance_g = 500 - payload["box_g"]
    return payload["items_g"] <= allowance_g
```

Commit the workflow and proposal together. A trusted push to `reviewed-checks` should report `approved`. Both checks accept the 500 g parcel and reject the 501 g parcel.

For a deliberate failure in the demo repository, replace only `proposals/gate.py` in a second commit and push it to the same branch. Leave the workflow and controls unchanged.

```python
def check_release(payload: dict) -> bool:
    return payload["items_g"] <= 500
```

Expect `rejected` and a failing job. In the job summary, `known_fail/over_limit.json` shows `False` for Expected and Baseline but `True` for Candidate. Ignoring the box makes both parcels look like 480 g. The two runs should have different `candidate-sha` values and identical `controls-sha` and `fixture-digest` values.

## Outputs and promotion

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
