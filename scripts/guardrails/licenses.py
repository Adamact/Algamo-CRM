"""License hygiene: no AGPL-licensed code may be copied into this Apache-2.0 repository."""

from __future__ import annotations

import re

from .core import Finding, Repo

# Written with \s+ so this module never matches itself.
_AGPL_RE = re.compile(
    r"GNU\s+Affero\s+General\s+Public\s+License|SPDX-License-Identifier:\s*AGPL", re.IGNORECASE
)
HEADER_LINES = 40


def check(repo: Repo) -> list[Finding]:
    findings = []
    for f in repo.scannable():
        if f.suffix == ".md":  # docs may discuss licenses; headers live in code
            continue
        for number, line in f.lines():
            if number > HEADER_LINES:
                break
            if _AGPL_RE.search(line):
                findings.append(
                    Finding(
                        "license-agpl",
                        f.path,
                        number,
                        "AGPL license header: AGPL code may not be copied into this repo",
                        line.strip(),
                    )
                )
                break
    return findings
