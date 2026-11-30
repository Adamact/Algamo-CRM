"""Check the tracked files against the hard rules (R1 never send email, R2 no real data),
license hygiene and the docs index.

Usage: uv run python scripts/check_guardrails.py
Scans `git ls-files` only, so untracked and ignored files (private/, .env) are never read.
Data findings are masked: the output never contains a matched address or number in full.
Exceptions go in guardrails.allowlist, each with a reason.
"""

import sys
from pathlib import Path

from guardrails import run
from guardrails.core import Repo

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    repo = Repo.from_git(ROOT)
    findings = sorted(run(repo), key=lambda f: (f.path, f.line, f.rule))
    for finding in findings:
        print(finding.render(), file=sys.stderr)
    if findings:
        print(f"\n{len(findings)} guardrail finding(s). See CONTRIBUTING.md#guardrails.")
        return 1
    print(f"Guardrails passed ({len(repo.files)} tracked files).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
