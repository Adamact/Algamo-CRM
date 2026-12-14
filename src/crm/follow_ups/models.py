"""Value types of the follow-up engine (#87): event classes, statuses and errors."""

from enum import StrEnum
from typing import Final, Literal

EventType = Literal["sent", "received", "reply", "auto_reply", "bounce"]
Channel = Literal["email", "phone", "linkedin", "other"]
Source = Literal["graph", "imap", "gmail", "manual", "import"]
RecipientRole = Literal["to", "cc"]
Kind = Literal["no_reply", "final_review", "manual", "quote_expiry"]
Status = Literal["open", "done", "replied", "skipped", "cancelled"]
Resolution = Literal[
    "sent",
    "manual_done",
    "replied",
    "skipped",
    "stage_reached",
    "do_not_contact",
    "closed_no_reply",
    "cancelled_by_user",
    # The quote of a `quote_expiry` reminder no longer awaits an answer (#121).
    "quote_closed",
    # A meeting with the contact was booked (#128, calendar sync).
    "meeting_booked",
]

# The follow-ups the engine creates and closes by itself; `manual` ones are a member's.
AUTOMATIC_KINDS: Final[tuple[str, ...]] = ("no_reply", "final_review")
CANCEL_RESOLUTIONS: Final[frozenset[str]] = frozenset(
    {"stage_reached", "do_not_contact", "cancelled_by_user", "meeting_booked"}
)


class EventClass(StrEnum):
    """What an outreach event means to the engine."""

    SENT = "sent"
    REPLY = "reply"
    SIGNAL = "signal"
    IGNORED = "ignored"


_CLASSES: Final[dict[str, EventClass]] = {
    "sent": EventClass.SENT,
    "reply": EventClass.REPLY,
    "auto_reply": EventClass.SIGNAL,
    "bounce": EventClass.SIGNAL,
    "received": EventClass.IGNORED,
}


def event_class(event_type: str) -> EventClass:
    """SENT starts or advances a sequence, REPLY ends it, SIGNAL (an auto-reply or a
    bounce) only marks the open follow-up, and a plain received message is IGNORED."""
    try:
        return _CLASSES[event_type]
    except KeyError:
        raise ValueError(f"unknown outreach event type {event_type!r}") from None


class EngineError(Exception):
    """The engine refused the call; nothing was written by it."""


class NotInOrganization(EngineError):
    """A contact, deal, event or follow-up id that is not this organization's."""


class NotVoidable(EngineError):
    """Only events a member entered by hand (source `manual`) can be voided."""


class InvalidState(EngineError):
    """The follow-up is not in the state the action needs (e.g. not an open final review)."""
