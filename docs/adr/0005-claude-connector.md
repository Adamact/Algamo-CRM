# ADR 0005: A Claude connector, with Anthropic as an R6 exception

- **Status:** Accepted; amended 2026-12-14 (write tools, see [Amendment](#amendment-2026-12-14-write-tools))
- **Date:** 2026-12-14
- **Issue:** #391

## Context

Members want to ask Claude (Claude Desktop, claude.ai) about the CRM. Claude reaches
other systems through MCP servers. A remote MCP server ("custom connector") is added once
per person in Claude and is called **from Anthropic's cloud**, not from the member's
computer, so whatever a tool returns is processed by Anthropic (in the US).

That conflicts with [R6](../hard-rules.md#r6-eu-only): CRM data stays in the EU. It also
touches R1 (never email) and R3 (tenant isolation): Claude must see exactly what the
member sees, in one organization, and nothing that can send.

## Options considered

1. **No connector.** Keeps R6 as it is. Members copy data into Claude by hand, which sends
   the same data to Anthropic with no control at all.
2. **A local (stdio) MCP server on the member's computer**, calling the public REST API
   with an API key. Claude Desktop only; the data still goes to Anthropic through the
   member's Claude conversation; an API key is organization-wide, not a member's role.
3. **A remote MCP server in the CRM, with the CRM as its own OAuth server.** Works in
   Claude Desktop and claude.ai; each member signs in with their own account, so their role
   and RLS apply; an admin decides per organization; every read is audited.

## Decision

Option 3, read only. The owner accepted on 2026-12-14:

- the connector may serve real organization data, with **Anthropic accepted as an R6
  exception** for it (the DPA and privacy notice are the owner's);
- the official MCP Python SDK `mcp` as a dependency;
- read-only tools first;
- **off by default**, switched on per organization by an admin.

The design is in [integrations/claude-connector.md](../integrations/claude-connector.md):
per-member OAuth (dynamic client registration, PKCE S256, opaque hashed tokens, rotating
refresh tokens with reuse detection), redirect URIs limited to Claude's callbacks, every
request re-checking the grant, the switch and the membership, and a contract test that
fails on a write or email tool or an import of mail code.

## Consequences

- `docs/hosting.md` lists Anthropic with the exception, and the sub-processor list
  ([legal/underbitraden.md](../legal/underbitraden.md)) says what reaches Anthropic and
  when. R6 in [hard-rules.md](../hard-rules.md) points here.
- Write tools, email and calendar content need a new decision (R1 stays absolute). Write
  tools got theirs: see the amendment below.
- An organization that does not switch the connector on sends nothing to Anthropic.
- Revisit if Anthropic offers EU processing for connectors.

## Amendment 2026-12-14: write tools

The owner decided on 2026-12-14 that Claude may also **create and change** records:
companies, contacts, deals, quotes, notes and tasks. What Claude writes is processed by
Anthropic like what it reads, under the same R6 exception.

Guardrails, all checked on every call:

- **Three gates.** A second admin switch, **Tillåt ändringar via Claude**, off by default
  and separate from the connector switch; the member's own choice on the consent page (the
  OAuth scope `crm.write`, which the grant only gets when the member ticks it); and the
  member's role (`records.write`, so a `read_only` member never writes).
- **The app's own rules.** The tools call the same services and strict bodies as the
  public API's writes ([public-api.md](../public-api.md)), as the member, under RLS, with
  history source `mcp`: every old value stays in the history (R4) and the timeline says
  "Anna Berg via Claude".
- **Nothing irreversible.** No tool deletes, restores, merges or imports anything, or
  touches members, settings, API keys or tokens. R1 is unchanged: no email of any kind.
- **Prompt injection.** Record text is untrusted; the server's instructions tell Claude to
  act only on what the member asks, and the updates carry `destructiveHint` so the client
  asks the member before them.

The contract test pins the exact list of write tools and still fails on a tool or
parameter about deleting, merging, importing or email.
