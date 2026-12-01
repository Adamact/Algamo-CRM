"""Sanitizing note bodies (#40): ProseMirror JSON against an allowlist.

Only these survive; anything else is dropped (an unknown node keeps its text children):
- nodes: doc, paragraph, heading (level 1-3), bulletList, orderedList, listItem,
  hardBreak, text
- marks: bold, italic, link (href http, https or mailto only)

The plain text (`body_text`) is always extracted here, never taken from the client. This
is the primary defence. The frontend never renders a note as HTML: it loads the JSON into
a read-only Tiptap editor whose schema has the same nodes and marks, the second one.
"""

from typing import Any
from urllib.parse import urlsplit

NODES = frozenset(
    {"doc", "paragraph", "heading", "bulletList", "orderedList", "listItem", "hardBreak", "text"}
)
BLOCKS = frozenset({"paragraph", "heading", "bulletList", "orderedList", "listItem"})
MARKS = frozenset({"bold", "italic", "link"})
LINK_SCHEMES = frozenset({"http", "https", "mailto"})
MAX_TEXT = 100_000
# Deepest allowed nesting. The editor's own documents stay far below this (a list nested
# ten levels is about 30 deep); the cap keeps a hostile body away from the recursion limit.
MAX_DEPTH = 64


class InvalidBody(ValueError):
    pass


def _link_href(attrs: Any) -> str | None:
    if not isinstance(attrs, dict):
        return None
    href = attrs.get("href")
    if not isinstance(href, str) or len(href) > 2000:
        return None
    href = href.strip()
    try:
        scheme = urlsplit(href).scheme.lower()
    except ValueError:
        return None
    return href if scheme in LINK_SCHEMES else None


def _marks(marks: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(marks, list):
        return out
    for mark in marks:
        if not isinstance(mark, dict) or mark.get("type") not in MARKS:
            continue
        if mark["type"] == "link":
            href = _link_href(mark.get("attrs"))
            if href is None:
                continue
            out.append(
                {
                    "type": "link",
                    "attrs": {"href": href, "rel": "noopener noreferrer", "target": "_blank"},
                }
            )
        else:
            out.append({"type": mark["type"]})
    return out


def _children(node: dict[str, Any], depth: int) -> list[dict[str, Any]]:
    content = node.get("content")
    if not isinstance(content, list):
        return []
    return [c for child in content for c in _node(child, depth + 1)]


def _node(node: Any, depth: int) -> list[dict[str, Any]]:
    """The sanitized node, or its sanitized children when the node type is not allowed."""
    if not isinstance(node, dict):
        return []
    if depth > MAX_DEPTH:
        raise InvalidBody("the note is nested too deeply")
    kind = node.get("type")
    children = _children(node, depth)
    if kind == "text":
        text = node.get("text")
        if not isinstance(text, str) or not text:
            return []
        out: dict[str, Any] = {"type": "text", "text": text}
        marks = _marks(node.get("marks"))
        if marks:
            out["marks"] = marks
        return [out]
    if kind not in NODES or kind == "doc":
        return children
    clean: dict[str, Any] = {"type": kind}
    if kind == "heading":
        attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
        level = attrs.get("level") if isinstance(attrs, dict) else None
        clean["attrs"] = {"level": level if level in (1, 2, 3) else 2}
    if kind == "orderedList":
        attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
        start = attrs.get("start") if isinstance(attrs, dict) else None
        clean["attrs"] = {"start": start if isinstance(start, int) and 0 < start < 10_000 else 1}
    if kind in ("bulletList", "orderedList"):
        # Lists only hold list items.
        children = [
            c if c.get("type") == "listItem" else {"type": "listItem", "content": [c]}
            for c in children
        ]
        children = [{**c, "content": c.get("content") or [{"type": "paragraph"}]} for c in children]
    if kind == "listItem":
        # List items hold blocks: wrap loose text.
        children = [
            c if c.get("type") in BLOCKS else {"type": "paragraph", "content": [c]}
            for c in children
        ]
    if kind != "hardBreak" and children:
        clean["content"] = children
    return [clean]


def sanitize(body: Any) -> dict[str, Any]:
    """A clean `doc`; non-documents become an empty document."""
    if not isinstance(body, dict):
        raise InvalidBody("body must be a ProseMirror document")
    content = _children(body, 0)
    # Top level: blocks only.
    blocks = [
        c if c.get("type") in BLOCKS - {"listItem"} else {"type": "paragraph", "content": [c]}
        for c in content
    ]
    doc = {"type": "doc", "content": blocks or [{"type": "paragraph"}]}
    if len(extract_text(doc)) > MAX_TEXT:
        raise InvalidBody("the note is too long")
    return doc


def extract_text(node: dict[str, Any]) -> str:
    """Plain text: blocks on their own lines, list items as "- " lines."""
    lines: list[str] = []

    def inline(n: dict[str, Any]) -> str:
        if n.get("type") == "text":
            return str(n.get("text", ""))
        if n.get("type") == "hardBreak":
            return "\n"
        return "".join(inline(c) for c in n.get("content") or [])

    def walk(n: dict[str, Any], prefix: str = "") -> None:
        kind = n.get("type")
        if kind in ("paragraph", "heading"):
            lines.append(prefix + inline(n))
        elif kind == "listItem":
            first = True
            for child in n.get("content") or []:
                walk(child, "- " if first else "  ")
                first = False
        else:
            for child in n.get("content") or []:
                walk(child, prefix)

    walk(node)
    return "\n".join(line.rstrip() for line in lines).strip()


def first_line(text: str, limit: int = 80) -> str:
    line = next((line for line in text.splitlines() if line.strip()), "")
    line = line.removeprefix("- ").strip()
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
