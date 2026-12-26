# Contributing

Start with a [good first issue](https://github.com/bkoprivica/agent-check-control/labels/good%20first%20issue) or describe a concrete decision the current reviewer misses. Use synthetic examples, never real approval records.

## Local checks

Use Python 3.11–3.14, Git and a clean working tree.

```bash
python -m unittest discover -s tests -v
python -m control.mutations --check
python -m control.review release_gate_safe.py
```

For the real container test on Linux, start Docker and run:

```bash
REFEREE_DOCKER=1 python -m unittest tests.test_action.Consumer.test_container_consumer -v
```

The test creates an independent temporary Git repository. The ordinary test suite skips this one integration test. CI also calls the SHA-pinned composite Action and asserts the decision, failure status, evidence and digest. Never use the local test adapter to run unfamiliar code.

## Propose a change

- Open a focused pull request with the behaviour before and after, a reproducing case and test results. Keep unrelated cleanup separate.
- For a policy change, explain which releases should change classification. Request a control-owner decision. Include the expected outcomes and update the policy documentation. Never regenerate a manifest just to remove a failure.
- If the mutation catalogue changes, regenerate both reports with `python -m control.mutations`. Explain new survivors, equivalent cases and exclusions. Preserve the four- and five-case historical comparisons.
- For an Action change, test the new implementation at its own commit, then update the consumer pin in a subsequent commit. Keep the release workflow separate from untrusted jobs. Do not move published tags.
- Keep the article's [original revision](https://github.com/bkoprivica/agent-check-control/tree/4aba34be5964f2b68b45e2038ab563715b982229) available. Change current behaviour through new commits.

Read [SECURITY.md](SECURITY.md) before reporting a security concern.
