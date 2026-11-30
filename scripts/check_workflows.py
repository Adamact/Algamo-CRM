"""Keep the GitHub Actions hardening from regressing (#102). Fails if a workflow in
`.github/workflows/`

- references an Action by tag or branch instead of a 40-character commit SHA
  (`uses: owner/repo@<sha> # vX.Y.Z`; local `./` actions and `docker://` images excepted),
- has no top-level `permissions:` key (the default token would be write-all), or
- uses the `pull_request_target` trigger (runs fork code with a privileged token).

    uv run python scripts/check_workflows.py
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)")
_PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def _code(line: str) -> str:
    """The line without a trailing comment (workflows here never put `#` in strings)."""
    return line.split("#", 1)[0] if not line.lstrip().startswith("#") else ""


def workflow_problems(name: str, text: str) -> list[str]:
    problems = []
    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        code = _code(line)
        match = _USES.match(code)
        if match:
            ref = match.group(1)
            if not (ref.startswith("./") or ref.startswith("docker://") or _PINNED.match(ref)):
                problems.append(f"{name}:{number}: `{ref}` is not pinned to a commit SHA")
        if "pull_request_target" in code:
            problems.append(f"{name}:{number}: pull_request_target is not allowed")
    if not any(re.match(r"^permissions\s*:", _code(line)) for line in lines):
        problems.append(f"{name}: no top-level `permissions:` (set `contents: read`)")
    return problems


def main() -> int:
    problems: list[str] = []
    files = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
    for path in files:
        problems += workflow_problems(path.name, path.read_text(encoding="utf-8"))
    for problem in problems:
        print(f"check_workflows: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"check_workflows: {len(files)} workflow(s) OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
