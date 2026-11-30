# ADR 0001: License

- **Status:** Accepted
- **Date:** 2026-11-30
- **Issue:** #2

## Context

The repository is public on GitHub. It needs a license so that readers and contributors know what they may do with the code. The license must not be AGPL-derived, and no AGPL-licensed code may be copied into the repository (checked by the guardrails in #5).

## Options considered

1. **Proprietary, "All rights reserved" (source-available).** Anyone can read the code, but nobody may use, copy or host it without permission. Keeps every commercial option open, but discourages outside contributions and gives readers no rights at all.
2. **MIT.** Short and permissive: anyone may use, modify and redistribute the code, including commercially, if the copyright notice is kept. No explicit patent grant.
3. **Apache-2.0.** Permissive like MIT, plus an explicit patent license from contributors, a patent-retaliation clause, a requirement to mark modified files, and a NOTICE file that must be carried along.

## Decision

**Apache-2.0**, chosen by Adam. It is permissive and widely understood, compatible with all dependencies in the decided stack, and its explicit patent grant gives users and contributors more certainty than MIT.

## Consequences

- `LICENSE` contains the unmodified Apache License 2.0 text; `NOTICE` names Älgamo Software AB as copyright holder.
- Anyone may run, modify and resell the code. Älgamo's commercial value lies in the hosted service, its data and its operations, not in exclusive rights to the source.
- Contributions are accepted under Apache-2.0 (section 5 of the license); no separate CLA.
- New dependencies must be license-compatible with Apache-2.0. AGPL and other strong-copyleft code must not be copied into the repository.
- The hard rules still apply: no real customer data or secrets are ever committed, whatever the license allows.
