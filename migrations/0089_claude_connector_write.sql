-- The Claude connector may change records (owner decision 2026-12-14, ADR 0005): a grant
-- may carry `crm.write` next to `crm.read`. Write is given only when the member allowed it
-- on the consent page, an admin allows changes in the organization
-- (`claudeConnector.write_enabled`) and the member's role may write; every write tool
-- checks the setting and the role again on each call (crm.mcp.tools). Every grant still
-- reads. Runs as crm_owner. Docs: docs/integrations/claude-connector.md.

alter table mcp_grants drop constraint if exists mcp_grants_scopes;
alter table mcp_grants add constraint mcp_grants_scopes check (
    scopes <@ array['crm.read', 'crm.write']::text[] and 'crm.read' = any (scopes)
);
