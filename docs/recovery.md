# Can a restored grant still authorize staging?

A reviewer approves a refactor. The owner grants permission to stage it, takes a backup and revokes the unused grant. The policy, reference cases, verdict and candidate remain identical. Restoring the backup makes the grant appear active again.

The **policy generation** changes when the owner activates controls. The **registry revision** advances on every committed change, including a revocation. Tracking the generation alone would miss this incident. The **recovery epoch** changes only when the owner declares a disaster. It separates pre-incident permissions from subsequent owner decisions even if the policy stays identical.

## Run the experiment

Use Python 3.11–3.14 and Git in a clean, trusted checkout of `dev/v0.3`.

```bash
python -m control.recovery_demo
python -m unittest tests.test_authority tests.test_recovery -v
python -m unittest tests.test_action.Consumer.test_restored_article_controls_reproduce_an_obsolete_approval -v
```

The [demo](../control/recovery_demo.py) runs the bundled refactor and baseline under your own account. It constructs a schema-2 report covering the labelled examples and [metamorphic checks](release-policy.md#scenario-7). The test in [test_action.py](../tests/test_action.py) separately exercises the Action evaluator on committed examples in a temporary Git repository.

| Experiment | Expected result |
| --- | --- |
| Restore the registry from before revocation and retain the current witness | HOLD on reopen |
| Restore both older files while the owner retains the latest checkpoint | HOLD even though the files agree |
| Restore the matching current copy and present the revoked grant | DENIED |
| Issue a new owner grant for the approved refactor | COMMITTED |
| Lose the reply and look up the operation | PRIOR_RECEIPT |
| Declare a disaster with an unused grant and restart | HOLD persists while the operation is unresolved |
| Reconcile a completed operation | PRIOR_RECEIPT, no second write |
| Reconcile an unused grant and resume | DENIED for the old grant |
| Issue a new grant for the pending operation in the current recovery epoch | COMMITTED once |
| Run the same proposed version waiver against five cases and then six | Approved under five, rejected under six. Activation of six blocks the old grant. |

The target is a SQLite table. Staging writes the reviewed Python bytes there. The demo deletes the temporary directory on exit. No deployment credentials are involved. Use fresh temporary databases for this version. It has no migration for earlier experimental schemas.

## What the owner and target enforce

1. The owner specifies the reviewer and controls commits, baseline hash, case names, fixture digest and runtime. The owner selects the candidate commit, path and content digest independently.
2. The [registry contract](../control/authority.py) requires an approved report with exactly one matching row per case. An owner calls `issue` to grant a specific actor permission to act for a principal, on one repository and target, for one operation. The grant has a unique ID and an expiry.
3. The [SQLite implementation](../control/sqlite_registry.py) takes the writer lock with `BEGIN IMMEDIATE`. It verifies continuity before reading a receipt or changing anything. Activation, issuance, revocation and staging all use this lock.
4. The target checks the supplied bytes against the request digest. Within the transaction a conditional update checks the entire request, exact generation, controls, recovery epoch, recovery status, active grant and expiry. It consumes the grant, writes the bytes, records the receipt and updates the witness in one transaction.
5. If revocation commits first, staging fails. If staging commits first, later revocation cannot undo the effect. A receipt proves a historical commit. An identical retry returns that receipt without writing again. Reusing the operation ID for another request returns `conflict`.

Expiry uses the target clock at the conditional update. A trustworthy clock is an assumption. The experiment does not guarantee a deadline at physical disk flush.

## Recovery procedure for the model

The local database contains the policy, grants, receipts and staged bytes. A second SQLite database holds the latest checkpoint. It contains a registry identifier, revision and SHA-256 digest of the complete logical state. The two on-disk databases use rollback journals and full synchronization. This experiment refuses WAL mode. Hashing the entire state on each operation suits small fixtures.

- Stop all clients before replacing files. Use `SQLiteRegistry.create` only at initial provisioning. An ordinary restart opens existing files and requires a current checkpoint.
- If the witness survived independently, use `retained_checkpoint(witness)` to obtain its checkpoint. If the witness might also have rolled back, obtain the latest committed checkpoint from a separate trusted source. Keep staging suspended if that evidence is unavailable.
- Open `SQLiteRegistry(local, witness, checkpoint)`. Missing files, mismatches and storage errors cause `Hold`. Recover a matching copy from surviving records and verify again. A digest alone cannot reconstruct missing decisions.
- After an interrupted request, call `lookup(request)` once continuity is established. A prior receipt resolves the operation. A missing receipt permits another conditional attempt in this model. Never repeat an external deployment on that basis.

**Negative control.** The joint rollback test restores both files and supplies the obsolete checkpoint too. The old grant succeeds. Those inputs are indistinguishable from a history in which the revocation never occurred. The caller must establish the checkpoint's provenance and freshness independently. A local file in the same backup cannot supply that guarantee.

## Mandatory reauthorization after a declared disaster

The control owner declares a disaster explicitly. An ordinary process restart with verified continuity preserves existing grants. A disaster requires fresh permission for all unfinished work.

1. Keep workers stopped. Verify the restored state against the independently retained current checkpoint. If continuity is uncertain, stay offline. A new epoch cannot recover missing evidence.
2. Call `declare_disaster(expected=checkpoint)`. In one transaction the registry advances the recovery epoch, pauses issuance, activation and new staging, and suspends every active grant. If another change committed first, review the new checkpoint before retrying. A failed declaration does not establish a pause.
3. Inspect `recovery_state()` after a restart or lost reply. It lists the epoch, pause flag and pending grant IDs. Use the original requests from the trusted owner to call `reconcile(request, epoch=epoch)`. A matching receipt confirms completion. A conflicting binding requires investigation. For a matching suspended grant, a verified absence of a receipt proves there was no local commit. Reconciliation retires that grant permanently and returns `MISSING`. An unknown request cannot clear an outstanding grant.
4. Call `resume(epoch=epoch)` after all pending operations have been resolved. Older recovery commands cannot end this incident. Resume restores the owner's ability to issue permissions. It renews none of them.
5. For work that still needs to proceed, keep the operation ID, choose a new grant ID, specify the current `recovery_epoch` and call `issue` with valid evidence. The owner must decide again. A completed operation cannot receive another grant.

This protocol relies on a trusted operator to keep restored workers disconnected until the pause is confirmed. The suspension record and the clock are themselves subject to rollback. The joint rollback test remains a deliberately unsafe control. Never use reauthorization to bypass an unknown outcome at an external target.

## Implementation limits

The experiment models separate restore histories on one machine. It trusts the host, owner, clock, report origin, request identities and file permissions. It has no authentication service, remote witness, Raft cluster or production recovery automation. The owner and worker use separate operations on the same Python object. Keep write access to both files and owner methods outside any candidate process.

A future consensus backend must test ordinary leader loss, quorum loss, restoration of multiple voters and administrative reconstruction from a stale survivor. The registry must suspend execution whenever it cannot establish continuity. A check in Consul followed by a separate Kubernetes write still leaves a race. The actual target must enforce the same ordering between revocation and the effect.
