"""Direction of a synced message: what counts as the member's own (outbound). The owner's
address in From is not enough in the folders mail arrives in, where anyone can forge it
(security review 2026-12-12)."""

import pytest

from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.provider import Address, ProviderMessage

OWNER = "anna@exempel.example"


def message(sender: str, folder: str) -> ProviderMessage:
    return ProviderMessage(
        provider_message_id="pm-1",
        internet_message_id="<1@exempel.example>",
        conversation_id="conv-1",
        is_draft=False,
        folder_id=folder,
        subject="Ämne",
        body_preview="Hej",
        from_=Address(sender),
    )


@pytest.mark.parametrize(
    ("sender", "folder", "direction"),
    [
        ("bertil@kund.example", "sentitems", "outbound"),
        (OWNER, "sentitems", "outbound"),
        # A sent message the member filed in a folder of their own.
        (OWNER, "AAMk-kunder", "outbound"),
        ("Anna@Exempel.example", "AAMk-kunder", "outbound"),
        # Forged From in the folders mail arrives in.
        (OWNER, "inbox", "inbound"),
        (OWNER, "junkemail", "inbound"),
        ("bertil@kund.example", "inbox", "inbound"),
        ("bertil@kund.example", "AAMk-kunder", "inbound"),
    ],
)
def test_direction(sender: str, folder: str, direction: str) -> None:
    assert MailMessageIngestor.direction(message(sender, folder), OWNER) == direction


def test_without_a_known_owner_only_sent_items_are_outbound() -> None:
    assert MailMessageIngestor.direction(message(OWNER, "AAMk-kunder"), None) == "inbound"
    assert MailMessageIngestor.direction(message(OWNER, "sentitems"), None) == "outbound"
