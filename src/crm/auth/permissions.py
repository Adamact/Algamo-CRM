"""Organization roles and the permission matrix, as data.

Four fixed roles (stored in `memberships.role`, #15). Code never compares roles: it asks
for a permission (`can(ctx, "records.write")`, `require_permission("members.manage")`).
tests/unit/test_permissions.py fails on `role ==` / `role in` comparisons anywhere else,
so a new role or the support access of #33 only adds rows here.

The frontend gets the caller's permissions from `GET /api/o/{slug}/context` and only
hides controls; the server checks every request.
"""

from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, Literal, get_args

from fastapi import Depends

from crm.core.errors import ApiError

if TYPE_CHECKING:
    from crm.tenant.context import OrgContext

Role = Literal["owner", "admin", "member", "read_only"]
ROLES: tuple[Role, ...] = get_args(Role)

Permission = Literal[
    "records.read",
    "records.write",
    "records.delete",  # soft delete
    "records.restore_any",
    "records.restore_own",
    "records.export",
    # "Exportera" a list view as Excel or CSV (#64); the full backup is `records.export`.
    "export",
    "trash.read_all",
    "trash.read_own",
    "members.read",
    "members.invite",
    "members.manage",
    "members.manage_owners",
    "org.settings.update",
    "org.slug.update",
    "audit.read",
    "handover.any",
    "handover.own",
    # "Får importera" (#54): staging and committing imports.
    "import",
    # "Radera permanent (GDPR)" (#116): the one hard delete, org admins only.
    "gdpr.erase",
    # Inställningar → API (#135): create, rename and revoke the organization's API keys.
    "api_keys.manage",
    # "Ge supportåtkomst" (#33): temporary access for the platform admin, owners only.
    "support.grant",
]
PERMISSIONS: tuple[Permission, ...] = get_args(Permission)

# One row per permission: the roles that have it.
_GRANTS: dict[Permission, frozenset[Role]] = {
    "records.read": frozenset({"owner", "admin", "member", "read_only"}),
    "records.write": frozenset({"owner", "admin", "member"}),
    "records.delete": frozenset({"owner", "admin", "member"}),
    "records.restore_any": frozenset({"owner", "admin"}),
    "records.restore_own": frozenset({"owner", "admin", "member"}),
    "records.export": frozenset({"owner", "admin"}),
    "export": frozenset({"owner", "admin", "member"}),
    "trash.read_all": frozenset({"owner", "admin"}),
    "trash.read_own": frozenset({"owner", "admin", "member"}),
    "members.read": frozenset({"owner", "admin", "member", "read_only"}),
    "members.invite": frozenset({"owner", "admin"}),
    "members.manage": frozenset({"owner", "admin"}),
    "members.manage_owners": frozenset({"owner"}),
    "org.settings.update": frozenset({"owner", "admin"}),
    "org.slug.update": frozenset({"owner"}),
    "audit.read": frozenset({"owner", "admin"}),
    "handover.any": frozenset({"owner", "admin"}),
    "handover.own": frozenset({"owner", "admin", "member"}),
    "import": frozenset({"owner", "admin", "member"}),
    "gdpr.erase": frozenset({"owner", "admin"}),
    "api_keys.manage": frozenset({"owner", "admin"}),
    "support.grant": frozenset({"owner"}),
}

MATRIX: dict[Role, frozenset[Permission]] = {
    role: frozenset(p for p, roles in _GRANTS.items() if role in roles) for role in ROLES
}


def permissions_for(role: str) -> frozenset[Permission]:
    """The role's permissions; an unknown role has none (fail closed)."""
    return MATRIX.get(role, frozenset())  # type: ignore[call-overload]


def is_known_role(role: str | None) -> bool:
    return role in ROLES


def is_owner_role(role: str | None) -> bool:
    """Ägare: the role the last-owner rule and `members.manage_owners` are about (#26)."""
    return role == "owner"


def same_role(a: str | None, b: str | None) -> bool:
    return a == b


def can(ctx: "OrgContext", permission: Permission) -> bool:
    return permission in ctx.permissions


def forbidden() -> ApiError:
    return ApiError(403, "forbidden")


def require_permission(
    permission: Permission,
) -> Callable[..., Coroutine[Any, Any, "OrgContext"]]:
    """FastAPI dependency: the org context, or 403 `forbidden` without the permission."""
    if permission not in PERMISSIONS:
        raise ValueError(f"unknown permission {permission!r}")
    from crm.tenant.context import get_org_context

    async def dependency(ctx: "OrgContext" = Depends(get_org_context)) -> "OrgContext":  # noqa: B008
        if not can(ctx, permission):
            raise forbidden()
        return ctx

    dependency.__name__ = f"require_{permission.replace('.', '_')}"
    return dependency
