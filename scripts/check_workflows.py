"""Keep the GitHub Actions hardening from regressing (#102). Fails if a workflow in
`.github/workflows/`

- references an Action by tag or branch instead of a 40-character commit SHA
  (`uses: owner/repo@<sha> # vX.Y.Z`; local `./` actions excepted),
- runs an image that is not pinned by digest (`image:`, `container:` or
  `uses: docker://...` without `@sha256:<digest>`),
- has no top-level `permissions:` key (the default token would be write-all),
- sets `permissions: write-all`, or grants a write scope that is not listed in
  ALLOWED_WRITE_SCOPES below, or
- uses the `pull_request_target` trigger (runs fork code with a privileged token).

    uv run python scripts/check_workflows.py
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

# (workflow file, scope): the only write scopes a job may have, each with its reason.
ALLOWED_WRITE_SCOPES = {
    # CodeQL uploads its results to the repository's code scanning alerts.
    ("codeql.yml", "security-events"),
}

_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)")
_PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
_IMAGE = re.compile(r"^\s*(?:-\s*)?(?:image|container):\s*['\"]?([^'\"\s#]+)")
_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
_WRITE_ALL = re.compile(r"^\s*permissions:\s*['\"]?write-all\b")
_WRITE_SCOPE = re.compile(r"^\s+([\w-]+):\s*['\"]?write\b")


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
            if ref.startswith("docker://"):
                if not _DIGEST.search(ref):
                    problems.append(f"{name}:{number}: image `{ref}` is not pinned by digest")
            elif not (ref.startswith("./") or _PINNED.match(ref)):
                problems.append(f"{name}:{number}: `{ref}` is not pinned to a commit SHA")
        image = _IMAGE.match(code)
        if image and not _DIGEST.search(image.group(1)):
            problems.append(
                f"{name}:{number}: image `{image.group(1)}` is not pinned by digest"
                " (`name:tag@sha256:<digest>`)"
            )
        if _WRITE_ALL.match(code):
            problems.append(f"{name}:{number}: `permissions: write-all` is not allowed")
        scope = _WRITE_SCOPE.match(code)
        if scope and (name, scope.group(1)) not in ALLOWED_WRITE_SCOPES:
            problems.append(
                f"{name}:{number}: write scope `{scope.group(1)}` is not allowed"
                " (add it to ALLOWED_WRITE_SCOPES with a reason if a job needs it)"
            )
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
