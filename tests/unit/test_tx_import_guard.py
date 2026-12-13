"""Guardrails for the tenancy transaction helpers (#16).

- `bootstrap_tx` (organization context without a membership) is used only by the flows
  that create the first membership: invitation acceptance (#25), organization
  creation (#28) and the platform admin's invitations.
- `unsafe_cross_org` is used only for invitation lookup, organization creation, the
  membership list, the platform admin's user list and the public API's key lookup.
- API modules never take pool connections themselves; organization data goes through
  `org_tx` / `user_tx` (or `system_tx` in jobs). The auth modules work only on global
  tables (users, sessions, identities) and are listed below with that reason.
"""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

ALLOWED = {
    "bootstrap_tx": {
        "crm/tenant/tx.py",
        "crm/api/invitations.py",  # invitation acceptance (#25)
        "crm/tenant/invitation_accept.py",  # invitation acceptance (#25)
        "crm/tenant/org_creation.py",  # organization creation (#28)
        "crm/tenant/admin_users.py",  # the platform admin invites into an organization
        "crm/integrations/fortnox/service.py",  # the platform admin's Fortnox flag (#129)
    },
    "unsafe_cross_org": {
        "crm/tenant/tx.py",
        "crm/api/invitations.py",  # invitation lookup (#25)
        "crm/tenant/org_creation.py",  # organization creation (#28)
        "crm/api/me_organizations.py",  # the caller's membership list
        "crm/tenant/admin_users.py",  # the platform admin's user list
        "crm/public_api/auth.py",  # API key lookup before the key names its org (#135)
    },
}

# API modules that may open plain transactions: they touch global tables only.
GLOBAL_TABLE_API_MODULES = {
    "crm/api/auth.py",
    "crm/api/auth_microsoft.py",
    # Google sign-in (#124): oauth_states, user_sessions and the platform audit rows; the
    # joining of a pending invitation runs in invitation_accept's bootstrap_tx.
    "crm/api/auth_google.py",
    "crm/api/test_login.py",
    # Joining (#25): users, sessions and lookups through SECURITY DEFINER functions before
    # any organization context exists; acceptance itself runs in bootstrap_tx.
    "crm/api/invite_public.py",
    # Admin-made reset links (#25): users, sessions, password_reset_tokens (all global).
    "crm/api/password_reset.py",
    # The signed-in user's own sessions (#107): user_sessions only.
    "crm/api/me_sessions.py",
}


def _names_used(tree: ast.AST) -> set[str]:
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            used.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
    return used


def restricted_uses(source: str, module: str) -> list[str]:
    used = _names_used(ast.parse(source))
    return [
        f"{module} uses {name}"
        for name, allowed in ALLOWED.items()
        if name in used and module not in allowed
    ]


def direct_pool_access(source: str, module: str) -> list[str]:
    """`db.transaction()`, `.pool` or `connect(...)` in an API module."""
    if not module.startswith("crm/api/") or module in GLOBAL_TABLE_API_MODULES:
        return []
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in {"pool", "transaction", "connect"}:
            found.append(f"{module}:{node.lineno} uses .{node.attr}")
    return found


def _modules() -> list[tuple[str, str]]:
    return [
        (path.relative_to(SRC).as_posix(), path.read_text(encoding="utf-8"))
        for path in sorted(SRC.rglob("*.py"))
    ]


def test_restricted_helpers_are_used_only_where_allowed() -> None:
    problems = [p for module, source in _modules() for p in restricted_uses(source, module)]

    assert problems == []


def test_api_modules_do_not_take_pool_connections() -> None:
    problems = [p for module, source in _modules() for p in direct_pool_access(source, module)]

    assert problems == []


@pytest.mark.parametrize(
    "source",
    [
        "from crm.tenant.tx import bootstrap_tx\n",
        "from crm.tenant import tx\nasync def f(db):\n    async with tx.bootstrap_tx(db): ...\n",
        "from crm.tenant.tx import unsafe_cross_org\n",
    ],
)
def test_the_import_guard_catches_a_violation(source: str) -> None:
    assert restricted_uses(source, "crm/api/companies.py")


@pytest.mark.parametrize(
    "source",
    [
        "async def f(db):\n    async with db.transaction() as conn: ...\n",
        "async def f(db):\n    async with db.pool.connection() as conn: ...\n",
        "import psycopg\nasync def f(url):\n    await psycopg.AsyncConnection.connect(url)\n",
    ],
)
def test_the_pool_guard_catches_a_violation(source: str) -> None:
    assert direct_pool_access(source, "crm/api/companies.py")


def test_org_tx_in_an_api_module_is_fine() -> None:
    source = (
        "from crm.tenant.tx import org_tx\nasync def f(ctx):\n    async with org_tx(ctx): ...\n"
    )

    assert direct_pool_access(source, "crm/api/companies.py") == []
    assert restricted_uses(source, "crm/api/companies.py") == []
