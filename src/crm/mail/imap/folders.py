"""Which IMAP folder is Drafts and which is Sent (#126).

RFC 6154 SPECIAL-USE attributes win (`\\Drafts`, `\\Sent`); without them the usual names,
compared case-insensitively on the decoded name: Swedish web hosts (one.com, Loopia,
Binero) and the big mail programs spell them differently. If no Drafts folder is found
the member chooses one ("Välj mappen för utkast").
"""

from collections.abc import Sequence

from crm.mail.imap.client import Folder

DRAFTS_FALLBACKS = ("Drafts", "Utkast", "INBOX.Drafts", "INBOX/Drafts")
SENT_FALLBACKS = ("Sent", "Skickat", "Skickade objekt", "INBOX.Sent", "INBOX/Sent", "Sent Items")


def _special(folders: Sequence[Folder], flag: str) -> Folder | None:
    for folder in folders:
        if folder.selectable and flag.lower() in {f.lower() for f in folder.flags}:
            return folder
    return None


def _named(folders: Sequence[Folder], names: Sequence[str]) -> Folder | None:
    by_name = {f.name.casefold(): f for f in folders if f.selectable}
    for name in names:
        found = by_name.get(name.casefold())
        if found is not None:
            return found
    return None


def pick_drafts(folders: Sequence[Folder]) -> Folder | None:
    return _special(folders, "\\Drafts") or _named(folders, DRAFTS_FALLBACKS)


def pick_sent(folders: Sequence[Folder]) -> Folder | None:
    return _special(folders, "\\Sent") or _named(folders, SENT_FALLBACKS)


def by_name(folders: Sequence[Folder], name: str) -> Folder | None:
    """The folder the member chose, by its decoded name."""
    for folder in folders:
        if folder.selectable and folder.name == name:
            return folder
    return None
