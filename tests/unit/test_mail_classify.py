"""Classifying inbound email (#82) with fictional messages: auto-replies and bounces must
never count as an answer from the contact."""

from typing import Any

import pytest

from crm.mail.classify import classify
from crm.mail.provider import Address, ProviderMessage


def message(
    subject: str, sender: str = "bertil.bok@exempel-grossisten.example", **headers: str
) -> ProviderMessage:
    return ProviderMessage(
        provider_message_id="pm-1",
        internet_message_id="<1@exempel.example>",
        conversation_id="conv-1",
        is_draft=False,
        folder_id="inbox",
        subject=subject,
        body_preview="…",
        from_=Address(sender),
        headers={name.replace("_", "-"): value for name, value in headers.items()} or None,
    )


CASES: list[tuple[str, dict[str, Any], str]] = [
    # A normal reply, and a colleague replying in the thread.
    ("a normal reply", {"subject": "SV: Sponsring 2027"}, "normal"),
    (
        "a colleague replying in the thread",
        {"subject": "Re: Sponsring 2027", "sender": "cecilia@exempel-grossisten.example"},
        "normal",
    ),
    ("auto-submitted: no is a person", {"subject": "Hej", "Auto_Submitted": "no"}, "normal"),
    (
        "Exchange's suppress header alone is ordinary mail",
        {"subject": "SV: Offert", "X_Auto_Response_Suppress": "All"},
        "normal",
    ),
    # Auto-replies.
    (
        "a Swedish out-of-office",
        {
            "subject": "Automatiskt svar: Sponsring 2027",
            "Auto_Submitted": "auto-replied",
            "X_Auto_Response_Suppress": "All",
        },
        "auto_reply",
    ),
    ("an English auto-reply", {"subject": "Automatic reply: Sponsorship"}, "auto_reply"),
    ("Out of Office by subject", {"subject": "Out of Office: back 12 August"}, "auto_reply"),
    ("Frånvaro by subject", {"subject": "Frånvaro: tillbaka 12 augusti"}, "auto_reply"),
    ("Frånvarande by subject", {"subject": "frånvarande till måndag"}, "auto_reply"),
    ("Autosvar by subject", {"subject": "Autosvar"}, "auto_reply"),
    ("a German one", {"subject": "Abwesenheitsnotiz: Sponsring"}, "auto_reply"),
    ("a reply prefix before it", {"subject": "SV: Automatiskt svar: Hej"}, "auto_reply"),
    ("auto-generated", {"subject": "Ticket", "Auto_Submitted": "auto-generated"}, "auto_reply"),
    ("X-Autoreply", {"subject": "Tack för ditt mejl", "X_Autoreply": "yes"}, "auto_reply"),
    ("X-Autorespond", {"subject": "Tack", "X_Autorespond": "1"}, "auto_reply"),
    ("precedence bulk", {"subject": "Nyhetsbrev", "Precedence": "bulk"}, "auto_reply"),
    ("precedence auto_reply", {"subject": "Hej", "Precedence": "auto_reply"}, "auto_reply"),
    ("precedence junk", {"subject": "Hej", "Precedence": "Junk"}, "auto_reply"),
    # Bounces.
    (
        "an Exchange NDR with the Swedish subject",
        {
            "subject": "Det gick inte att leverera: Sponsring 2027",
            "sender": "MicrosoftExchange329e71ec88ae4615bbc36ab6ce41109e@exempel.example",
            "Content_Type": 'multipart/report; report-type=delivery-status; boundary="x"',
            "Auto_Submitted": "auto-replied",
        },
        "bounce",
    ),
    ("mailer-daemon", {"subject": "Returned mail", "sender": "MAILER-DAEMON@mx.example"}, "bounce"),
    ("postmaster", {"subject": "Hej", "sender": "postmaster@exempel.example"}, "bounce"),
    ("Undeliverable by subject", {"subject": "Undeliverable: Sponsorship"}, "bounce"),
    ("Olevererbart by subject", {"subject": "Olevererbart: Offert"}, "bounce"),
    ("a DSN by subject", {"subject": "Delivery Status Notification (Failure)"}, "bounce"),
    ("Mail delivery failed", {"subject": "Mail delivery failed: returning message"}, "bounce"),
    ("a report by content type", {"subject": "Hej", "Content_Type": "Multipart/Report"}, "bounce"),
]


@pytest.mark.parametrize(("name", "fields", "expected"), CASES, ids=[c[0] for c in CASES])
def test_classification(name: str, fields: dict[str, Any], expected: str) -> None:
    assert classify(message(**fields)) == expected, name


def test_a_message_without_headers_sender_or_subject_is_normal() -> None:
    bare = ProviderMessage(
        provider_message_id="pm-2",
        internet_message_id=None,
        conversation_id=None,
        is_draft=False,
        folder_id="inbox",
        subject="",
        body_preview="",
        from_=None,
    )
    assert classify(bare) == "normal"


def test_the_sync_keeps_the_headers_the_classifier_reads() -> None:
    from crm.mail.graph.provider import KEPT_HEADERS

    assert {
        "auto-submitted",
        "x-autoreply",
        "x-autorespond",
        "precedence",
        "x-auto-response-suppress",
        "content-type",
    } <= KEPT_HEADERS


# Outlook's message class (#89): checked first, because the headers can be missing.
MESSAGE_CLASSES = [
    ("IPM.Note.Rules.OofTemplate.Microsoft", "auto_reply"),
    ("ipm.note.rules.ooftemplate.microsoft", "auto_reply"),
    ("REPORT.IPM.Note.NDR", "bounce"),
    ("IPM.Note", "normal"),
]


@pytest.mark.parametrize(("message_class", "expected"), MESSAGE_CLASSES)
def test_the_outlook_message_class_decides_without_headers(
    message_class: str, expected: str
) -> None:
    from dataclasses import replace

    plain = replace(message("Sponsring 2027"), message_class=message_class)
    assert plain.headers is None
    assert classify(plain) == expected


def test_graph_reads_the_message_class_from_the_extended_property() -> None:
    from crm.mail.graph.provider import MESSAGE_CLASS_EXPAND, _message_class

    assert "String 0x001A" in MESSAGE_CLASS_EXPAND
    item = {
        "singleValueExtendedProperties": [
            {"id": "String 0x1a", "value": "ignored"},
            {"id": "String 0x001A", "value": "IPM.Note.Rules.OofTemplate.Microsoft"},
        ]
    }
    assert _message_class(item) == "IPM.Note.Rules.OofTemplate.Microsoft"
    assert _message_class({}) is None
