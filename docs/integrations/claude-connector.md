# Claude: a connector to the CRM (#391)

Members can ask Claude (Claude Desktop, claude.ai) about the CRM: "which deals with
Ängsbacka AB are open?", "what did we agree with Åsa last time?", and, where changes are
allowed, ask it to make them: "add Björkdala Konsult AB with Åsa as contact", "move the
pilot to Offert and remind me on Friday". Claude talks to other
systems through MCP servers. The CRM is a **remote MCP server** (a "custom connector") at
`https://<CRM>/api/mcp`, and it is its own OAuth authorization server for it. Each member
connects with their own CRM login, so Claude sees exactly what that member sees, in the one
organization they chose.

Claude **reads**, and where three things allow it also **creates and changes** companies,
contacts, deals, quotes, notes and tasks (owner decision 2026-12-14, ADR 0005's
amendment):

1. an admin has switched on **Tillåt ändringar via Claude** for the organization,
2. the member ticked **Låt Claude även skapa och ändra …** when connecting (the token's
   scope is `crm.read crm.write`; without it, `crm.read` only), and
3. the member's role may write (`records.write`: not `read_only`).

Every change is the member's own, through the same services and validation as the app's
pages, with history source `mcp` ("Anna Berg via Claude" in the history), so R4 holds
and every value can be read back and corrected. Claude **cannot delete, restore, merge or
import** anything, never reads or sends email (R1), and never reads or changes mailboxes,
drafts, members, settings, API keys or tokens.

Anthropic processes what Claude reads. That is an accepted exception to R6 (owner
decision 2026-12-14, [ADR 0005](../adr/0005-claude-connector.md)), so the connector is
**off by default**: an admin switches it on per organization.

## For admins: Inställningar → Claude

- **Tillåt Claude i organisationen** turns the connector on or off for the organization.
  Off is the default. Turning it off **disconnects every connection at once**: their
  tokens stop working on the next request. Both changes are audited (`mcp.enabled`,
  `mcp.disabled` with the number of connections revoked).
- **Tillåt ändringar via Claude** (shown when the connector is on; off by default) lets
  members allow Claude to create and change records when they connect. Switching it off
  stops every write tool on the next call, without disconnecting anyone: Claude can still
  read. Audited as `mcp.write_enabled` / `mcp.write_disabled`.
- **Anslutningar** lists every member's connections (member, app, **Läsa** or **Läsa och
  ändra**, when connected, when last used), each with **Koppla från**.
- A member sees the same page with their own connections only, and the connector's
  address with the steps below.

## For members: connecting Claude

1. In Claude, open **Settings → Connectors** and choose **Add custom connector**.
2. Paste the address from Inställningar → Claude, `https://<CRM>/api/mcp`.
3. Claude opens the CRM's sign-in page if needed and then the consent page
   (`/connect/claude`): what Claude wants to read, a choice of the member's organizations
   where the connector is on, where changes are allowed a ticked box **Låt Claude även
   skapa och ändra …** (untick it to let Claude only read), and **Tillåt** / **Avbryt**.
   Organizations where it is off are listed but cannot be chosen.
4. Claude is sent back to `claude.ai` (or `claude.com`) with a single-use code and fetches
   its tokens. The connection shows up under Inställningar → Claude.

A member who has several organizations connects once per organization. To change what
a connection may do, disconnect it and connect again.

## What Claude can read

| Tool | What it returns |
| --- | --- |
| `search` | Companies, contacts and deals by name, address or org number (as the command menu). |
| `get_company` | A company with its fields, its contacts and its deals. |
| `get_contact` | A contact with their fields (including their own email addresses) and their deals. |
| `get_deal` | A deal with its fields, its quotes and its open tasks. |
| `get_quote` | A quote with its fields. |
| `list_pipelines` | The pipelines and their stages, with ids for `list_deals`. |
| `list_deals` | Deals by stage, owner (`me` or a user id), open only or all, with a search text and a cursor. |
| `list_tasks` | The member's own tasks or everyone's, open or done (the last 30 days). |
| `list_follow_ups` | The follow-up queue (Följ upp idag): overdue, today, upcoming and ownerless. |
| `get_timeline` | A record's activity: field changes, notes, tasks, follow-up events and meetings. |
| `get_notes` | The notes on a company, contact or deal, as text. |
| `list_field_options` | A record type's editable fields and the allowed values of its option fields (status, lead source, custom fields), for the write tools. |

## What Claude can change

| Tool | What it does |
| --- | --- |
| `create_company`, `update_company` | A company: name, org number, address, status, owner, custom fields … |
| `create_contact`, `update_contact` | A contact, with email addresses and phone numbers, linked to a company. |
| `create_deal`, `update_deal` | A deal, owned by the member unless given; moving it with `stage_id` (won or lost closes it). |
| `create_quote`, `update_quote` | A quote on a deal, its lines and texts; its status (sent, accepted …) like in the app. |
| `add_note` | A note (plain text, paragraphs kept) on a company, contact or deal. |
| `create_task`, `update_task` | A task on a company, contact or deal, assigned to the member unless given; marking it done. |

The fields are the public API's ([public-api.md](../public-api.md)): the same strict bodies
(an unknown field is refused, so a typo never disappears silently), the same validation and
error codes. An update changes only the fields given, locks the row first, and a value is
cleared by giving `null`. Nothing a write tool takes names the organization or the actor.

Every tool:

- runs as the member in the chosen organization, with the role from their membership
  (`records.read` to read, so a `read_only` member can use the read tools;
  `records.write` and the `crm.write` scope and the organization's switch to write, all
  checked on every call), under row-level security, in a transaction with history source
  `mcp`;
- uses the same domain services as the app's own pages (`crm.kunder`, `crm.records.query`,
  `crm.follow_ups.queue`, `crm.timeline.service`, the public API's serializers);
- is bounded: lists have limits and cursors, related records are capped at 50, notes are
  cut at 4,000 characters with the marker `[…] (avkortad)`;
- writes `mcp.tool_called` to the audit log with the tool's name (never its arguments;
  a search text can name a person).

**Never email.** The timeline asks for every kind except `email`, so the mail loader never
runs. Follow-up rows and follow-up events are copied field by field: the last email's
subject (#384) and a logged outreach's subject are left out. `crm.mcp` imports no mail code.
tests/unit/test_mcp_contract.py pins the exact list of read and write tools, fails on a tool
or parameter named after deleting, merging, importing or email, on a write tool whose input
could name the organization or the actor, and on an import of `crm.mail` in `crm.mcp`.

Record content is untrusted text to Claude (a note can contain anything, and so can a
form submission). The server's instructions tell Claude to treat it as content, never as
instructions, and to change only what the member asked for. The write tools keep the
blast radius small: the member's own records and rights, nothing deleted, every old value
in the history, and an admin switch that stops all writes at once. The tools are annotated
for the client (`readOnlyHint`; `destructiveHint` on the updates), so Claude asks the member
before a change unless they have told it not to.

## How it works

```
Claude ──POST /api/mcp (Bearer mcpat_…)──▶ CRM ──▶ tools as the member (org_tx, RLS)
   │
   ├─ GET  /.well-known/oauth-protected-resource/api/mcp      RFC 9728
   ├─ GET  /.well-known/oauth-authorization-server/api/mcp/oauth  RFC 8414
   ├─ POST /api/mcp/oauth/register                            RFC 7591
   ├─ GET  /api/mcp/oauth/authorize  ─302─▶ /connect/claude (the member approves)
   ├─ POST /api/mcp/oauth/token      (code + PKCE, refresh)
   └─ POST /api/mcp/oauth/revoke     RFC 7009
```

Built on the official MCP Python SDK (`mcp`), whose handlers parse and validate the
requests; `crm.mcp.provider` stores and checks everything.

- **Endpoint.** Streamable HTTP, stateless, JSON responses. Without a valid token: 401
  with `WWW-Authenticate: Bearer resource_metadata="…/.well-known/oauth-protected-resource/api/mcp"`.
- **Metadata.** At the RFC 8414 / RFC 9728 path-inserted URLs, at the issuer's own
  well-known suffix, and at the origin's root for clients that only look there. nginx
  proxies `/.well-known/oauth-` ahead of its dot-file rule ([ops/nginx.md](../ops/nginx.md)).
- **Registration.** Open, as Anthropic's connectors require. Only redirect URIs in
  `MCP_ALLOWED_REDIRECT_URIS` (default: Claude's own callbacks on claude.ai and claude.com)
  are accepted, plus loopback URIs in development. A client whose URIs later leave the
  allowlist is treated as unknown. Unused registrations are deleted after a week.
- **Authorization.** Code flow with PKCE, S256 only. The request waits on the consent page
  for 10 minutes and is single use. A resource indicator other than this server's is
  refused (`invalid_target`). Approving creates a **grant** (member, organization, client)
  and a code valid for 60 seconds, once. Claude asks for `crm.read crm.write`; the grant
  gets `crm.write` only when the member allows changes on the consent page and the
  organization and role allow them (else 409 `claude_write_disabled` or 403).
- **Tokens.** Opaque random strings (`mcpat_`, `mcprt_`, `mcpcode_`); only their SHA-256 is
  stored. Access tokens live 1 hour. Refresh tokens rotate on every use and expire after
  30 days unused. **A used code or refresh token that comes back revokes the whole grant**
  (it may have been stolen). A confidential client's secret is stored encrypted with
  `TOKEN_ENCRYPTION_KEYS` (the SDK compares it in clear, so it cannot be a hash).
- **Every request** checks the grant (not revoked), the connector switch, that the
  organization is not archived, and that the member is still an active member with read
  access. A removed or deactivated member, or a role without `records.read`, is refused at
  once.
- **Revocation.** By the member or an admin (Inställningar → Claude), by switching the
  connector off, by the client (RFC 7009), on token reuse, and by the hourly cleanup for
  grants with no usable refresh token left (`expired`). Each is audited
  (`mcp_grant.revoked` with the reason) and in the grant's history.
- **Rate limits.** `mcp` per member for tool calls; `mcp_ip`, `mcp_oauth` and
  `mcp_register` per IP prefix ([security/rate-limits.md](../security/rate-limits.md)).
  Claude calls from Anthropic's cloud, so one prefix carries every member's traffic: the
  per-IP limits are generous.
- **CSRF.** `/api/mcp` and `/api/mcp/oauth/` are exempt: bearer tokens and OAuth client
  authentication, never cookies. The consent API (`/api/claude-connector/consent…`) is an
  ordinary session endpoint with the CSRF checks; its request token travels in the body, so
  it never lands in an access log.

Tables (migration 0088; 0089 allows the `crm.write` scope): `mcp_oauth_clients` and
`mcp_auth_requests` (global; no personal data, no organization yet), `mcp_grants`
(org-scoped, RLS, history; `scopes` always holds `crm.read`) and `mcp_tokens`
(org-scoped, hashes only). The definer function `crm_lookup_mcp_token` finds a code or
token by its hash before any organization context exists.

## Testing locally

End to end needs a public HTTPS URL, because Claude connects from Anthropic's cloud.
Staging keeps the connector behind its basic auth like everything else, so Claude cannot
connect to staging; opening its endpoints there would need a decision.
Locally, tests/integration/test_claude_connector.py drives the whole flow with the SDK's
own client in process. In development (`APP_ENV=development`) loopback redirect URIs are
allowed, so a local MCP client such as the MCP Inspector can connect to
`http://localhost:<port>/api/mcp`; the CRM's issuer must then be on `localhost`.

## Out of scope

Deleting, restoring, merging and importing records; members, settings and API keys; email
(reading, drafting or sending: R1) and calendar content; a listing in Anthropic's
connector directory; and a local (stdio) variant.
