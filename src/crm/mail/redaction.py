"""How much of a synced email a member sees (#80). Pure: no database, no I/O.

Each mailbox owner chooses per organization how much the other members see
(`mail_account_org_links.share_level`):

| level | the other members see |
|:--|:--|
| `metadata` | sender, recipients and date; subject and body are hidden |
| `subject` | also the subject line; the body is hidden |
| `full` | the whole message |

The owner of a source of the message (the member in whose mailbox it was found) always
sees everything. When a message was found in several mailboxes, the most permissive level
among them applies: if one recipient shares it fully, its content is already shared.
**Öppna i Outlook** (`web_link`) only ever goes to an owner: it opens their own mailbox.
"""

from collections.abc import Iterable, Mapping
from typing import Any, Literal

ShareLevel = Literal["metadata", "subject", "full"]
Access = Literal["owner", "metadata", "subject", "full"]

SHARE_LEVELS: tuple[ShareLevel, ...] = ("metadata", "subject", "full")
_RANK = {level: rank for rank, level in enumerate(SHARE_LEVELS)}

# The fields a level hides, and the `redacted` marker the frontend shows a placeholder for.
_HIDDEN: dict[str, tuple[tuple[str, ...], str | None]] = {
    "owner": ((), None),
    "full": ((), None),
    "subject": (("body_preview", "body_text"), "body"),
    "metadata": (("subject", "body_preview", "body_text"), "subject_and_body"),
}


def effective_access(viewer_owns_a_source: bool, levels: Iterable[str | None]) -> Access:
    """`owner` for an owner of a source, otherwise the most permissive known level. A
    source without a level (it cannot happen, but a link may be missing) counts as the
    strictest."""
    if viewer_owns_a_source:
        return "owner"
    best: ShareLevel = "metadata"
    for level in levels:
        if level in _RANK and _RANK[level] > _RANK[best]:
            best = level  # type: ignore[assignment]
    return best


def redact(message: Mapping[str, Any], access: Access) -> dict[str, Any]:
    """A copy of `message` as this viewer may see it: hidden fields set to None, `redacted`
    set (None, "body" or "subject_and_body"), and `web_link` only for an owner."""
    if access not in _HIDDEN:
        raise ValueError(f"unknown access {access!r}")
    hidden, marker = _HIDDEN[access]
    out = dict(message)
    for name in hidden:
        if name in out:
            out[name] = None
    out["redacted"] = marker
    if access != "owner":
        out["web_link"] = None
    out["access"] = access
    return out
