"""The Claude connector's contract (#391): the read tools only read, the write tools are
exactly the allowed ones (create and change records; nothing deletes, merges or imports),
nothing is about email (R1), no mail code in crm.mcp, and the small pure rules around
scopes, redirects and resources."""

import ast
from pathlib import Path
from typing import Any, cast

import pytest

from crm.core.config import Settings
from crm.mcp import grants, tokens, tools, urls
from crm.mcp.provider import CrmOAuthProvider

MCP_PACKAGE = Path(tools.__file__).parent

READ_TOOLS = {
    "search": {"query"},
    "get_company": {"id"},
    "get_contact": {"id"},
    "get_deal": {"id"},
    "get_quote": {"id"},
    "list_pipelines": set(),
    "list_deals": {"stage_id", "owner", "open_only", "query", "cursor", "limit"},
    "list_tasks": {"scope", "status"},
    "list_follow_ups": {"scope"},
    "get_timeline": {"entity_type", "id", "limit", "cursor"},
    "get_notes": {"entity_type", "id"},
    "list_field_options": {"entity_type"},
}
WRITE_TOOLS = {
    "create_company": {"fields"},
    "update_company": {"id", "fields"},
    "create_contact": {"fields"},
    "update_contact": {"id", "fields"},
    "create_deal": {"fields"},
    "update_deal": {"id", "fields"},
    "create_quote": {"fields"},
    "update_quote": {"id", "fields"},
    "add_note": {"entity_type", "id", "text", "title"},
    "create_task": {"entity_type", "id", "title", "description", "due_date", "assignee_user_id"},
    "update_task": {"id", "fields"},
}

# Words no tool name or parameter may contain: email and sending (R1), removing data, and
# anything about people's access or secrets.
FORBIDDEN_WORDS = (
    "delete", "remove", "merge", "import", "restore", "erase", "purge", "send", "email",
    "mail", "draft", "subject", "message", "inbox", "outreach", "token", "secret",
    "password", "api_key", "member", "setting", "role",
)  # fmt: skip
# Words a read tool's name or parameter may not contain.
WRITE_WORDS = ("create", "update", "write", "edit", "add", "move", "set_", "fields", "text")
# Fields no write tool's input may have at any depth: R1, and a body cannot pick the
# organization or the actor.
FORBIDDEN_FIELDS = {"organization_id", "created_by_user_id", "updated_by_user_id", "subject"}


@pytest.fixture
async def listed() -> list[Any]:
    server = tools.build_server(cast(Any, tools.Runtime(db=None, settings=None, rate_limiter=None)))  # type: ignore[arg-type]
    return list(await server.list_tools())


async def test_exactly_the_expected_tools(listed: list[Any]) -> None:
    found = {tool.name: set(tool.input_schema.get("properties", {})) for tool in listed}
    assert found == READ_TOOLS | WRITE_TOOLS
    assert set(WRITE_TOOLS) == tools.WRITE_TOOLS
    for tool in listed:
        if tool.name in READ_TOOLS:
            assert tool.annotations.read_only_hint is True, tool.name
            assert tool.annotations.destructive_hint is False, tool.name
        else:
            assert tool.annotations.read_only_hint is False, tool.name
            # Only an update overwrites something (its old values stay in history).
            assert tool.annotations.destructive_hint is tool.name.startswith("update_"), tool.name


async def test_no_tool_deletes_or_touches_email(listed: list[Any]) -> None:
    for tool in listed:
        words = [tool.name, *tool.input_schema.get("properties", {})]
        for word in words:
            hits = [w for w in FORBIDDEN_WORDS if w in word.lower()]
            assert not hits, f"{tool.name}: {word!r} contains {hits}"


async def test_read_tools_do_not_look_like_writes(listed: list[Any]) -> None:
    for tool in listed:
        if tool.name not in READ_TOOLS:
            continue
        for word in [tool.name, *tool.input_schema.get("properties", {})]:
            hits = [w for w in WRITE_WORDS if w in word.lower()]
            assert not hits, f"{tool.name}: {word!r} contains {hits}"


def _property_names(schema: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                names |= set(value)
            names |= _property_names(value)
    elif isinstance(schema, list):
        for item in schema:
            names |= _property_names(item)
    return names


async def test_write_inputs_cannot_name_the_organization_actor_or_email(
    listed: list[Any],
) -> None:
    for tool in listed:
        if tool.name in WRITE_TOOLS:
            found = _property_names(tool.input_schema) & FORBIDDEN_FIELDS
            assert not found, f"{tool.name} takes {found}"


def test_scopes_always_include_read() -> None:
    assert tokens.REQUIRED_SCOPES == ["crm.read"]
    assert tokens.grantable(None) == ["crm.read", "crm.write"]
    assert tokens.grantable(["crm.read"]) == ["crm.read"]
    assert tokens.grantable(["crm.write"]) == ["crm.read", "crm.write"]
    assert tokens.grantable(["crm.admin", "crm.read"]) == ["crm.read"]


def test_write_is_granted_only_where_everything_allows_it() -> None:
    both = ["crm.read", "crm.write"]
    org = {"write_enabled": True, "can_write": True}
    assert grants.granted_scopes(both, org, allow_write=False) == ["crm.read"]
    assert grants.granted_scopes(both, org, allow_write=True) == both
    for requested, settings, code in (
        (["crm.read"], org, "claude_write_not_requested"),
        (both, {**org, "write_enabled": False}, "claude_write_disabled"),
        (both, {**org, "can_write": False}, "forbidden"),
    ):
        with pytest.raises(Exception) as caught:
            grants.granted_scopes(requested, settings, allow_write=True)
        assert getattr(caught.value, "code", None) == code


def test_crm_mcp_imports_no_mail_code() -> None:
    for path in MCP_PACKAGE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                assert not name.startswith("crm.mail"), f"{path.name} imports {name}"
                assert "compose" not in name and "outreach" not in name, f"{path.name}: {name}"


def test_the_timeline_never_asks_for_email() -> None:
    assert "email" not in tools.TIMELINE_KINDS
    payload = {"event": "outreach_logged", "channel": "email", "subject": "Offert", "voided": False}
    assert tools.timeline_payload("follow_up", payload) == {
        "event": "outreach_logged",
        "channel": "email",
        "voided": False,
    }


def test_follow_up_rows_never_carry_the_last_emails_subject() -> None:
    row = {
        "follow_up": {"id": "f1", "kind": "automatic", "due_date": "2026-12-14", "note": None},
        "contact": {"id": "c1", "name": "Åsa Öberg"},
        "last_contact": {"occurred_at": "x", "channel": "email", "subject": "Hemligt ämne"},
        "draft": {"available": True, "reason": None},
        "draft_opened": True,
    }
    out = tools.follow_up_row(row)
    assert "Hemligt ämne" not in repr(out)
    assert out["last_contact"] == {"occurred_at": "x", "channel": "email", "working_days_ago": None}
    assert "draft" not in out and "draft_opened" not in out


def test_long_text_is_cut_with_a_marker() -> None:
    assert tools.cut("kort") == "kort"
    long = "a" * (tools.TEXT_MAX + 10)
    cut = tools.cut(long)
    assert cut is not None and cut.endswith(tools.CUT_MARKER)
    assert len(cut) == tools.TEXT_MAX + len(tools.CUT_MARKER)


@pytest.mark.parametrize(
    ("given", "same"),
    [
        ("https://crm.example.com/api/mcp", True),
        ("https://CRM.example.com:443/api/mcp/", True),
        ("https://crm.example.com/api/mcp?x=1", False),
        ("https://crm.example.com/api/other", False),
        ("https://crm.example.com.evil.test/api/mcp", False),
        ("http://crm.example.com/api/mcp", False),
    ],
)
def test_resource_indicators_compare_as_urls(given: str, same: bool) -> None:
    assert urls.same_resource(given, "https://crm.example.com/api/mcp") is same


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_redirects_are_limited_to_the_allowlist() -> None:
    provider = CrmOAuthProvider(_settings(app_env="test"), cast(Any, None))
    assert provider.redirect_allowed("https://claude.ai/api/mcp/auth_callback")
    assert provider.redirect_allowed("https://claude.com/api/mcp/auth_callback")
    assert not provider.redirect_allowed("https://claude.ai/api/mcp/auth_callback/x")
    assert not provider.redirect_allowed("http://127.0.0.1:33418/callback")

    dev = CrmOAuthProvider(_settings(app_env="development"), cast(Any, None))
    assert dev.redirect_allowed("http://127.0.0.1:33418/callback")
    assert dev.redirect_allowed("http://localhost:6274/oauth/callback")
    assert not dev.redirect_allowed("http://angripare.example.com/callback")


def test_the_allowlist_takes_exact_https_urls_only() -> None:
    with pytest.raises(ValueError, match="mcp_allowed_redirect_uris"):
        _settings(mcp_allowed_redirect_uris="https://claude.ai/*")
    with pytest.raises(ValueError, match="mcp_allowed_redirect_uris"):
        _settings(mcp_allowed_redirect_uris="http://claude.ai/cb")
    settings = _settings(
        mcp_allowed_redirect_uris=" https://a.example.com/cb ,https://b.example.com/cb"
    )
    assert settings.mcp_redirect_uris == {"https://a.example.com/cb", "https://b.example.com/cb"}
