"""The Claude connector (#391): a remote MCP server at `/api/mcp` through which Claude
(Claude Desktop, claude.ai) reads the CRM, read only, as the member who connected it.

- `crm.mcp.provider`: the CRM as the OAuth authorization server for this one resource
  (dynamic client registration, PKCE S256, opaque tokens of which only the SHA-256 is
  stored, rotating refresh tokens, reuse revokes the grant).
- `crm.mcp.storage`: the tables of migration 0088 (clients, authorization requests,
  grants, tokens).
- `crm.mcp.tools`: the read-only tools. Each runs as the member in the organization they
  chose on the consent page, with their role (`records.read`), under row-level security,
  history source `mcp`. No tool writes, and none reads email (R1; the contract is
  tests/unit/test_mcp_contract.py).
- `crm.mcp.app`: the ASGI wiring (the MCP endpoint, the OAuth endpoints and the RFC 8414 /
  RFC 9728 metadata) added to the FastAPI app by `crm.main`.
- `crm.mcp.grants` and `crm.api.claude_connector`: the consent page, the admin switch and
  "Anslutna appar".

Anthropic processes what Claude reads: an accepted R6 exception, off by default and
switched on per organization by an admin (docs/integrations/claude-connector.md).
"""
