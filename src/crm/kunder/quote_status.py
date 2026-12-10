"""The offert status workflow (#121): the one definition of which status actions are
allowed. The server enforces it (crm.kunder.quote_workflow answers anything else with 409
`illegal_transition`) and the API hands it to the UI as `allowed_actions`, so the buttons
for illegal actions are disabled.

    draft    -> sent (send), withdrawn (withdraw)
    sent     -> accepted (accept), rejected (reject), withdrawn (withdraw),
                expired (expire: the daily job only)
    expired  -> sent (send, only together with a new "Giltig till" after today)
    accepted, rejected, withdrawn: terminal. "Ny version" is the way forward.

"Ny version" (`new_version`) is allowed on every quote that is no longer a draft and that
no live quote replaces yet. Pure: no I/O.
"""

from collections.abc import Mapping
from typing import Final, Literal

Action = Literal["send", "accept", "reject", "withdraw", "expire"]

ACTIONS: Final[tuple[Action, ...]] = ("send", "accept", "reject", "withdraw", "expire")
# What a member may ask for; `expire` is the expiry job's alone.
USER_ACTIONS: Final[tuple[Action, ...]] = ("send", "accept", "reject", "withdraw")
SYSTEM_ACTIONS: Final[frozenset[str]] = frozenset({"expire"})
NEW_VERSION: Final = "new_version"

TRANSITIONS: Final[Mapping[str, Mapping[str, str]]] = {
    "draft": {"send": "sent", "withdraw": "withdrawn"},
    "sent": {
        "accept": "accepted",
        "reject": "rejected",
        "withdraw": "withdrawn",
        "expire": "expired",
    },
    "expired": {"send": "sent"},
    "accepted": {},
    "rejected": {},
    "withdrawn": {},
}
TERMINAL: Final[frozenset[str]] = frozenset({"accepted", "rejected", "withdrawn"})
# The quote still awaits the customer's answer: only these get an expiry reminder.
AWAITING_ANSWER: Final = "sent"


def target_status(status: str, action: str) -> str | None:
    """The status `action` moves a quote in `status` to, or None when it is not allowed."""
    return TRANSITIONS.get(status, {}).get(action)


def can_create_new_version(status: str, *, superseded: bool) -> bool:
    return status != "draft" and not superseded


def allowed_actions(status: str, *, superseded: bool = False) -> list[str]:
    """The actions a member may take on a quote in `status`, in a fixed order: the status
    actions, then `new_version`."""
    allowed: list[str] = [a for a in USER_ACTIONS if target_status(status, a) is not None]
    if can_create_new_version(status, superseded=superseded):
        allowed.append(NEW_VERSION)
    return allowed
