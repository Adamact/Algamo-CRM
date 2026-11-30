# Security policy

## Reporting a vulnerability

Please report security vulnerabilities **privately**, in one of two ways:

- GitHub's private vulnerability reporting: the repository's **Security** tab → **Report a vulnerability**.
- Email to **security@algamo.se** (a role address read by the maintainer, not a personal mailbox).

Do **not** open a public issue, pull request or discussion for a vulnerability, and do not include real personal data in your report.

We acknowledge reports within **5 working days** and keep you updated until the issue is resolved. There is no bug bounty.

**Safe harbour.** We will not pursue legal action against good-faith security research that follows this policy, avoids privacy violations and service disruption, and does not access, modify or keep data of any organization other than a test organization of your own. Stop and report as soon as you see someone else's data.

## Scope

This repository contains the source code of Älgamo CRM. Reports about the hosted instance at `crm.algamo.se` are also welcome through the same channels. Please do not run automated scans, load tests or social engineering against the hosted instance or its users.

The code is public on purpose: security must never depend on it being secret. The repository contains **no real customer data** ([R2](docs/hard-rules.md#r2-no-real-data-in-the-repo)): fixtures and seeds are fictional. If anything in the code or the git history looks like real personal data or a real secret, please report it privately as above.

## Supported versions

Only the latest version on `main`, which is what runs in production, is supported.

## More

Threat model: [docs/security/threat-model.md](docs/security/threat-model.md). Secrets: [docs/secrets.md](docs/secrets.md). Incident response: [docs/ops/incident-response.md](docs/ops/incident-response.md).
