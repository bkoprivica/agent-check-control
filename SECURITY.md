# Security policy

The current 0.2 release line receives fixes. The article snapshot is a historical demonstration. Upgrade by reviewing and replacing the full commit pin.

## Report privately

Use [GitHub private vulnerability reporting](https://github.com/bkoprivica/agent-check-control/security/advisories/new) if the option is enabled. If unavailable, open an issue titled “Private security contact requested” with **no technical details** to arrange a private channel with the maintainer. Do not post secrets, personal records, or sensitive examples. In private, include the affected SHA, expected and observed decision, and a minimal synthetic reproduction.

## Trust assumptions

Only use checks you have reviewed and trust. The local reviewer runs Python under your own account. The Action adds separate restricted containers for the two checks. Candidate results are data. The host controls the expected labels, matrix, verdict and workflow outputs. No deployment credentials are required. A check can still make misleading decisions or exhaust resources, including by producing excessive output. Do not treat this as isolation for malicious code.

Protect the Action pin, consumer workflow, baseline, reference cases, manifest, repository rules and promotion credentials independently of the agent. Require reviews and verified checks on the exact promoted revision. Replacing both fixtures and their digest defeats the integrity check. A compromised administrator, runner, image or CI service can invalidate the result. This project cannot enforce branch rules for consumers.

Run on disposable GitHub-hosted Ubuntu runners. Use minimal read-only permissions and ephemeral job storage. Never run a proposal with deployment credentials, in a privileged trigger or on shared sensitive infrastructure. Review [GitHub's secure use guidance](https://docs.github.com/en/actions/reference/security/secure-use) and the [Action contract](docs/action.md).
