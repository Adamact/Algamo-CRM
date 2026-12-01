#!/usr/bin/env python3
"""Refuse to deploy a commit whose CI is not green (#193).

    python3 scripts/check_ci.py <commit sha>

Called by deploy/deploy.sh before anything is built. Asks GitHub for the commit's check
runs (the repository comes from `git remote get-url origin`) and exits 1 unless there is at
least one, all of them have finished, and none failed. Standard library only. The
repository is public, so no token is needed; if `GITHUB_TOKEN` is set it is sent, which
also lifts the anonymous rate limit.
"""

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any

API = "https://api.github.com"
PASSING = frozenset({"success", "skipped", "neutral"})
_REMOTE = re.compile(r"github\.com[:/](?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)(?:\.git)?/?$")
_SHA = re.compile(r"[0-9a-f]{40}")


def repository(remote_url: str) -> str | None:
    """`owner/repo` of a GitHub remote (https or ssh form), else None."""
    match = _REMOTE.search(remote_url.strip())
    return f"{match['owner']}/{match['repo']}" if match else None


def ci_problems(check_runs: list[dict[str, Any]]) -> list[str]:
    """Why the commit must not be deployed; empty when every check run passed."""
    if not check_runs:
        return ["no check runs: CI has not run for this commit"]
    problems = []
    for run in sorted(check_runs, key=lambda r: str(r.get("name"))):
        name, status, conclusion = run.get("name"), run.get("status"), run.get("conclusion")
        if status != "completed":
            problems.append(f"{name}: still {status}")
        elif conclusion not in PASSING:
            problems.append(f"{name}: {conclusion}")
    return problems


def fetch_check_runs(repo: str, sha: str) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    page = 1
    while True:
        request = urllib.request.Request(  # noqa: S310 - fixed https URL
            f"{API}/repos/{repo}/commits/{sha}/check-runs?per_page=100&page={page}",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "crm-deploy",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        token = os.environ.get("GITHUB_TOKEN")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            data = json.load(response)
        batch = data.get("check_runs", [])
        runs += batch
        if len(runs) >= data.get("total_count", 0) or not batch:
            return runs
        page += 1


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not _SHA.fullmatch(argv[1]):
        print("usage: check_ci.py <40-character commit sha>", file=sys.stderr)
        return 2
    sha = argv[1]
    remote = subprocess.run(
        ["git", "remote", "get-url", "origin"],  # noqa: S607 - git from PATH
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    repo = repository(remote)
    if repo is None:
        print(f"check_ci: origin is not a GitHub repository ({remote.strip()!r})", file=sys.stderr)
        return 1
    try:
        problems = ci_problems(fetch_check_runs(repo, sha))
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        problems = [f"could not ask GitHub for the check runs ({error})"]
    for problem in problems:
        print(f"check_ci: {sha[:12]}: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"check_ci: {sha[:12]}: CI is green")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
