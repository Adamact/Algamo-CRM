"""Fictional mailbox content for FakeMailProvider (R2: example.com and .example addresses
only, invented names and companies)."""

from datetime import UTC, datetime

from crm.mail.provider import Address, ProviderMessage

ME = Address("anna.berg@example.com", "Anna Berg")
BERTIL = Address("bertil.bok@exempel-grossisten.example", "Bertil Bok")


def _at(day: int, hour: int) -> datetime:
    return datetime(2026, 11, day, hour, 0, tzinfo=UTC)


def seed_messages() -> list[ProviderMessage]:
    return [
        ProviderMessage(
            provider_message_id="fake-msg-1",
            internet_message_id="<fake-1@example.com>",
            conversation_id="conv-1",
            is_draft=False,
            folder_id="inbox",
            subject="Sponsring 2027",
            body_preview="Hej! Vi är intresserade av ett sponsorpaket nästa år.",
            body_text="Hej!\n\nVi är intresserade av ett sponsorpaket nästa år.\n\nBertil",
            from_=BERTIL,
            to=(ME,),
            received_at=_at(20, 9),
            web_link="https://outlook.fake.test/mail/fake-msg-1",
            headers={"Auto-Submitted": "no"},
        ),
        ProviderMessage(
            provider_message_id="fake-msg-2",
            internet_message_id="<fake-2@example.com>",
            conversation_id="conv-1",
            is_draft=False,
            folder_id="sentitems",
            subject="Sv: Sponsring 2027",
            body_preview="Tack, paketen kommer i morgon.",
            body_text="Tack, paketen kommer i morgon.\n\nAnna",
            from_=ME,
            to=(BERTIL,),
            sent_at=_at(20, 11),
            web_link="https://outlook.fake.test/mail/fake-msg-2",
        ),
        ProviderMessage(
            provider_message_id="fake-msg-3",
            internet_message_id="<fake-3@example.com>",
            conversation_id="conv-2",
            is_draft=False,
            folder_id="inbox",
            subject="Frånvaro: åter måndag",
            body_preview="Jag är tillbaka på måndag.",
            from_=Address("cecilia.dahl@testbygg-norr.example", "Cecilia Dahl"),
            to=(ME,),
            received_at=_at(21, 7),
            headers={"Auto-Submitted": "auto-replied"},
        ),
        ProviderMessage(
            provider_message_id="fake-msg-4",
            internet_message_id="<fake-4@example.com>",
            conversation_id="conv-3",
            is_draft=False,
            folder_id="inbox",
            subject="Offert transporter",
            body_preview="Bifogar offerten vi pratade om.",
            from_=Address("david.ek@pahittade-transporter.example", "David Ek"),
            to=(ME,),
            cc=(Address("ekonomi@pahittade-transporter.example"),),
            received_at=_at(22, 14),
            has_attachments=True,
        ),
    ]
