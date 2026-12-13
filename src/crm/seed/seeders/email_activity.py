"""Seeder `email_activity`: fictional synced email for the demo contacts (#80), so the record
timeline and the E-post tab render without a real mailbox (R2).

Per organization, the first owner (or admin) gets a fictional Outlook mailbox linked there
with the default share level ("Även ämnesraden"). A few contacts each get an outreach from
that mailbox and, in turn, a reply, an out-of-office reply or a bounce, plus one prepared
draft. Every address is the contact's own seeded address or the member's, on reserved
domains. Ids are stable, so re-running without --reset changes nothing.

With `MAIL_PROVIDER_MODE=fake` and TOKEN_ENCRYPTION_KEYS (#346) each mailbox also gets
encrypted fake tokens (expired, so the fake provider refreshes them on first use): "Skapa
utkast i Outlook", the folder list and the sync then work in a fresh local stack. Without
keys the mailboxes have no tokens and ask for "Anslut igen".
"""

import uuid
from datetime import timedelta

from crm.mail.provider import ProviderTokenSet
from crm.mail.repo.credentials import store_tokens
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.seed.runner import SeedContext, Seeder

CONTACTS_PER_ORG = 4
SUBJECTS = (
    "Sponsring 2027",
    "Förslag på samarbete",
    "Uppföljning av vårt samtal",
    "Inbjudan till demo",
)
OUTREACH = (
    "Hej {first}!\n\nTack för senast. Här kommer förslaget vi pratade om.\n\nVänliga hälsningar"
)
ANSWERS = {
    "reply": "Hej!\n\nTack, det ser intressant ut. Kan vi ses nästa vecka?",
    "auto_reply": "Jag är på semester och tillbaka måndag. Mejlet läses inte under tiden.",
    "bounce": "Meddelandet kunde inte levereras till mottagaren.",
}
KINDS = ("reply", "auto_reply", "bounce", None)
PREFIXES = {
    "reply": "SV: ",
    "auto_reply": "Automatiskt svar: ",
    "bounce": "Det gick inte att leverera: ",
}


async def _insert(ctx: SeedContext, query: str, params: tuple[object, ...]) -> None:
    await ctx.conn.execute(query.encode(), params)


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        await ctx.set_org(org_id)
        cur = await ctx.conn.execute(
            "select m.user_id, u.email, u.display_name from memberships m"
            " join users u on u.id = m.user_id"
            " where m.organization_id = %s and m.status = 'active' and m.role in ('owner', 'admin')"
            " order by case m.role when 'owner' then 0 else 1 end, m.joined_at limit 1",
            (org_id,),
        )
        member = await cur.fetchone()
        cur = await ctx.conn.execute(
            "select p.id, p.first_name, p.last_name, p.company_id, lower(e.email) as email"
            " from people p join person_emails e on e.organization_id = p.organization_id"
            " and e.person_id = p.id and e.is_primary and e.deleted_at is null"
            " where p.organization_id = %s and p.deleted_at is null order by p.id limit %s",
            (org_id, CONTACTS_PER_ORG),
        )
        contacts = list(await cur.fetchall())
        if member is None or not contacts:
            continue
        user_id, address = member["user_id"], member["email"].lower()

        # The mailbox belongs to the user (user-scoped row-level security).
        await ctx.conn.execute("select set_config('app.user_id', %s, true)", (str(user_id),))
        account = ctx.stable_id("mail_account", str(user_id))
        await _insert(
            ctx,
            "insert into mail_accounts (id, user_id, provider, email_address, display_name,"
            " provider_account_id, last_synced_at) values (%s, %s, 'microsoft', %s, %s, %s, %s)"
            " on conflict do nothing",
            (account, user_id, address, member["display_name"], f"seed-{account}", ctx.base_date),
        )
        await _insert(
            ctx,
            "insert into mail_account_org_links (id, organization_id, mail_account_id, user_id,"
            " backfill_status) values (%s, %s, %s, %s, 'done') on conflict do nothing",
            (ctx.stable_id("mail_link", key), org_id, account, user_id),
        )
        await _fake_tokens(ctx, user_id, account)
        await ctx.conn.execute("select set_config('app.user_id', '', true)")

        for index, contact in enumerate(contacts):
            subject = SUBJECTS[index % len(SUBJECTS)]
            conversation = f"seed-{key}-{index}"
            sent_at = ctx.base_date - timedelta(days=14 - index)
            outbound = ctx.stable_id("email_message", f"{key}:{index}:out")
            await _message(
                ctx,
                org_id,
                outbound,
                account,
                user_id,
                direction="outbound",
                subject=subject,
                body=OUTREACH.format(first=contact["first_name"]),
                sender=(address, member["display_name"], None, None, user_id),
                recipient=(contact["email"], contact["id"], contact["company_id"]),
                conversation=conversation,
                at=sent_at,
            )
            kind = KINDS[index % len(KINDS)]
            if kind is None:
                continue
            inbound = ctx.stable_id("email_message", f"{key}:{index}:in")
            name = f"{contact['first_name']} {contact['last_name']}"
            sender: tuple[str, str, uuid.UUID | None, uuid.UUID | None, None] = (
                contact["email"],
                name,
                contact["id"],
                contact["company_id"],
                None,
            )
            if kind == "bounce":
                sender = ("postmaster@exempel.test", "Mail Delivery System", None, None, None)
            await _message(
                ctx,
                org_id,
                inbound,
                account,
                user_id,
                direction="inbound",
                subject=f"{PREFIXES[kind]}{subject}",
                body=ANSWERS[kind],
                sender=sender,
                recipient=(address, None, None),
                conversation=conversation,
                at=sent_at + timedelta(days=1, hours=index),
                auto_reply=kind == "auto_reply",
                bounce=kind == "bounce",
                member_recipient=user_id,
            )
            # The bounce concerns the contact the outreach went to.
            if kind == "bounce":
                await _participant_row(
                    ctx,
                    org_id,
                    inbound,
                    "to",
                    contact["email"],
                    name,
                    contact["id"],
                    contact["company_id"],
                    None,
                    "c",
                )
            await _insert(
                ctx,
                "insert into outreach_events (id, organization_id, contact_id, company_id,"
                " user_id, type, channel, occurred_at, source, email_message_id, thread_key,"
                " subject) values (%s, %s, %s, %s, %s, %s, 'email', %s, 'graph', %s, %s, %s)"
                " on conflict do nothing",
                (
                    ctx.stable_id("outreach_event", f"{key}:{index}:in"),
                    org_id,
                    contact["id"],
                    contact["company_id"],
                    user_id,
                    kind,
                    sent_at + timedelta(days=1, hours=index),
                    inbound,
                    conversation,
                    subject,
                ),
            )

        first = contacts[0]
        await _insert(
            ctx,
            "insert into email_drafts (id, organization_id, user_id, contact_id, company_id,"
            " to_addresses, subject, body_text, open_method, status, created_at,"
            " status_changed_at) values (%s, %s, %s, %s, %s, %s, %s, %s, 'eml',"
            " 'created', %s, %s) on conflict do nothing",
            (
                ctx.stable_id("email_draft", key),
                org_id,
                user_id,
                first["id"],
                first["company_id"],
                [first["email"]],
                "Ett nytt förslag",
                OUTREACH.format(first=first["first_name"]),
                ctx.base_date,
                ctx.base_date,
            ),
        )


async def _fake_tokens(ctx: SeedContext, user_id: uuid.UUID, account: uuid.UUID) -> None:
    """Fake-provider tokens for the mailbox, once: a re-run keeps the stored ones."""
    if ctx.mail_keyring is None:
        return
    cur = await ctx.conn.execute(
        "select 1 from mail_account_credentials where mail_account_id = %s", (account,)
    )
    if await cur.fetchone() is not None:
        return
    await ctx.conn.execute(
        "update mail_accounts set granted_scopes = %s where id = %s",
        (list(MICROSOFT_MAIL_SCOPES), account),
    )
    tokens = ProviderTokenSet(
        access_token=f"fake-access-seed-{account}",
        refresh_token=f"fake-refresh-seed-{account}",
        expires_at=ctx.base_date,
        granted_scopes=MICROSOFT_MAIL_SCOPES,
    )
    await store_tokens(ctx.conn, ctx.mail_keyring, user_id, account, tokens)


async def _message(
    ctx: SeedContext,
    org_id: uuid.UUID,
    message_id: uuid.UUID,
    account: uuid.UUID,
    user_id: uuid.UUID,
    *,
    direction: str,
    subject: str,
    body: str,
    sender: tuple[str, str, uuid.UUID | None, uuid.UUID | None, uuid.UUID | None],
    recipient: tuple[str, uuid.UUID | None, uuid.UUID | None],
    conversation: str,
    at: object,
    auto_reply: bool = False,
    bounce: bool = False,
    member_recipient: uuid.UUID | None = None,
) -> None:
    address, name, contact_id, company_id, member = sender
    await _insert(
        ctx,
        "insert into email_messages (id, organization_id, dedupe_key, internet_message_id,"
        " conversation_id, direction, subject, body_preview, body_text, from_address,"
        " from_name, sent_at, received_at, is_auto_reply, is_bounce)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict do nothing",
        (
            message_id,
            org_id,
            f"<{message_id}@seed.example>",
            f"<{message_id}@seed.example>",
            conversation,
            direction,
            subject,
            " ".join(body.split())[:200],
            body,
            address,
            name,
            at,
            at,
            auto_reply,
            bounce,
        ),
    )
    await _insert(
        ctx,
        "insert into email_message_sources (id, organization_id, email_message_id,"
        " mail_account_id, user_id, provider_message_id, folder_id)"
        " values (%s, %s, %s, %s, %s, %s, %s) on conflict do nothing",
        (
            ctx.stable_id("email_source", str(message_id)),
            org_id,
            message_id,
            account,
            user_id,
            f"seed-{message_id}",
            "sentitems" if direction == "outbound" else "inbox",
        ),
    )
    await _participant_row(
        ctx, org_id, message_id, "from", address, name, contact_id, company_id, member, "f"
    )
    to_address, to_contact, to_company = recipient
    await _participant_row(
        ctx,
        org_id,
        message_id,
        "to",
        to_address,
        None,
        to_contact,
        to_company,
        member_recipient,
        "t",
    )


async def _participant_row(
    ctx: SeedContext,
    org_id: uuid.UUID,
    message_id: uuid.UUID,
    role: str,
    address: str,
    name: str | None,
    contact_id: uuid.UUID | None,
    company_id: uuid.UUID | None,
    member: uuid.UUID | None,
    suffix: str,
) -> None:
    matched = "contact" if contact_id else None
    await _insert(
        ctx,
        "insert into email_participants (id, organization_id, email_message_id, role, address,"
        " display_name, contact_id, company_id, member_user_id, matched_by)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) on conflict do nothing",
        (
            ctx.stable_id("email_participant", f"{message_id}:{suffix}"),
            org_id,
            message_id,
            role,
            address,
            name,
            contact_id,
            company_id,
            member,
            matched,
        ),
    )


SEEDER = Seeder("email_activity", ("people", "deals"), run)
