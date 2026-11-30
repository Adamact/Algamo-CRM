"""Docs index and links: every doc is reachable from docs/README.md and no relative link
points at a missing file. Offline: anchors and external URLs are not checked."""

from __future__ import annotations

import posixpath
import re
from urllib.parse import unquote

from .core import Finding, Repo, SourceFile

DOCS_INDEX = "docs/README.md"
LINK_CHECKED_FILES = ("README.md", "CLAUDE.md", "CONTRIBUTING.md")

_INLINE_LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_REFERENCE_LINK_RE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s|$)")
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")


def links(f: SourceFile) -> list[tuple[int, str]]:
    """(line, target) for every relative link outside code blocks and inline code."""
    found = []
    in_fence = False
    for number, line in f.lines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        line = _INLINE_CODE_RE.sub("", line)
        targets = [m.group(1) for m in _INLINE_LINK_RE.finditer(line)]
        reference = _REFERENCE_LINK_RE.match(line)
        if reference:
            targets.append(reference.group(1))
        for target in targets:
            if _SCHEME_RE.match(target) or target.startswith(("#", "//")):
                continue
            found.append((number, target))
    return found


def resolve(source: str, target: str) -> str:
    """Repo-relative path a link in `source` points at (anchor and query removed)."""
    target = unquote(target.split("#", 1)[0].split("?", 1)[0])
    if target.startswith("/"):
        joined = target.lstrip("/")
    else:
        joined = posixpath.join(posixpath.dirname(source), target)
    return posixpath.normpath(joined).rstrip("/")


def _link_checked(path: str) -> bool:
    return path in LINK_CHECKED_FILES or (path.startswith("docs/") and path.endswith(".md"))


def check(repo: Repo) -> list[Finding]:
    findings = []
    for f in repo.scannable():
        if not _link_checked(f.path):
            continue
        for number, target in links(f):
            resolved = resolve(f.path, target)
            # Links above the repo root are GitHub web routes (e.g. ../../issues).
            if resolved in ("", ".") or resolved.startswith(".."):
                continue
            if not repo.exists(resolved):
                findings.append(
                    Finding("docs-links", f.path, number, f"broken link to '{target}'", target)
                )

    index = repo.get(DOCS_INDEX)
    indexed = {resolve(DOCS_INDEX, target) for _, target in links(index)} if index else set()
    docs = [f.path for f in repo.files if f.path.startswith("docs/") and f.path.endswith(".md")]
    findings += [
        Finding(
            "docs-index",
            path,
            0,
            f"not linked from {DOCS_INDEX} (every doc is listed in the index)",
            path,
        )
        for path in docs
        if path != DOCS_INDEX and path not in indexed
    ]
    return findings
