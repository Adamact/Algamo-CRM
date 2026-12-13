"""Which IMAP folder is Drafts and which is Sent (#126).

RFC 6154 SPECIAL-USE attributes win (`\\Drafts`, `\\Sent`); without them the usual names,
compared case-insensitively on the decoded name: Swedish web hosts (one.com, Loopia,
Binero) and the big mail programs spell them differently. If no Drafts folder is found
the member chooses one ("Välj mappen för utkast") among `draft_choices`: never the inbox,
the Sent, Trash, Junk, All or Flagged folder, nor an outbox. Some servers (Courier-IMAP's
outbox) send whatever is put in their outbox folder, so a CRM draft there would be sent
without the member pressing Send (R1); `_choose` refuses those folders too.
"""

from collections.abc import Sequence

from crm.mail.imap.client import Folder

DRAFTS_FALLBACKS = ("Drafts", "Utkast", "INBOX.Drafts", "INBOX/Drafts")
SENT_FALLBACKS = ("Sent", "Skickat", "Skickade objekt", "INBOX.Sent", "INBOX/Sent", "Sent Items")
# Never a Drafts folder: RFC 6154 attributes, and the usual names of the inbox, the Sent,
# Trash and Junk folders and an outbox (the last part of the name, any case).
NOT_FOR_DRAFTS_FLAGS = frozenset({"\\sent", "\\trash", "\\junk", "\\all", "\\flagged"})
NOT_FOR_DRAFTS_NAMES = frozenset(
    name.casefold()
    for name in (
        "INBOX",
        "Sent",
        "Sent Items",
        "Sent Messages",
        "Sent Mail",
        "Skickat",
        "Skickade objekt",
        "Skickade",
        "Trash",
        "Deleted",
        "Deleted Items",
        "Deleted Messages",
        "Papperskorg",
        "Papperskorgen",
        "Borttagna objekt",
        "Junk",
        "Junk E-mail",
        "Spam",
        "Skräppost",
        "Outbox",
        "Utkorg",
        "Utkorgen",
        "Postausgang",
    )
)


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


def _last_part(folder: Folder) -> str:
    name = folder.name
    for delimiter in {folder.delimiter or "", ".", "/"} - {""}:
        name = name.rsplit(delimiter, 1)[-1]
    return name.casefold()


def fit_for_drafts(folder: Folder) -> bool:
    """Whether the member may choose this folder for drafts (see the module docstring)."""
    if not folder.selectable:
        return False
    if {f.lower() for f in folder.flags} & NOT_FOR_DRAFTS_FLAGS:
        return False
    return folder.name.casefold() not in NOT_FOR_DRAFTS_NAMES and (
        _last_part(folder) not in NOT_FOR_DRAFTS_NAMES
    )


def draft_choices(folders: Sequence[Folder]) -> list[Folder]:
    """The folders offered when no Drafts folder is found."""
    return [f for f in folders if fit_for_drafts(f)]


def by_name(folders: Sequence[Folder], name: str) -> Folder | None:
    """The folder the member chose, by its decoded name."""
    for folder in folders:
        if folder.selectable and folder.name == name:
            return folder
    return None
