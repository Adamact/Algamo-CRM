"""The permission matrix (#17), cell by cell, and the guard against role comparisons."""

import ast
import re
from pathlib import Path

import pytest

from crm.auth.permissions import MATRIX, PERMISSIONS, ROLES, permissions_for, require_permission

ROOT = Path(__file__).resolve().parents[2]

# The matrix from the issue, written out independently of the implementation.
X, _ = True, False
EXPECTED = {
    #                        owner admin member read_only
    "records.read":          (X, X, X, X),
    "records.write":         (X, X, X, _),
    "records.delete":        (X, X, X, _),
    "records.restore_any":   (X, X, _, _),
    "records.restore_own":   (X, X, X, _),
    "records.export":        (X, X, _, _),
    "export":                (X, X, X, _),
    "trash.read_all":        (X, X, _, _),
    "trash.read_own":        (X, X, X, _),
    "members.read":          (X, X, X, X),
    "members.invite":        (X, X, _, _),
    "members.manage":        (X, X, _, _),
    "members.manage_owners": (X, _, _, _),
    "org.settings.update":   (X, X, _, _),
    "org.slug.update":       (X, _, _, _),
    "audit.read":            (X, X, _, _),
    "handover.any":          (X, X, _, _),
    "handover.own":          (X, X, X, _),
    "gdpr.erase":            (X, X, _, _),
    "support.grant":         (X, _, _, _),
    "import":                (X, X, X, _),
    "api_keys.manage":       (X, X, _, _),
}  # fmt: skip
ORDER = ("owner", "admin", "member", "read_only")

CELLS = [
    (role, permission, granted[ORDER.index(role)])
    for permission, granted in EXPECTED.items()
    for role in ORDER
]


def test_the_matrix_covers_exactly_the_specified_roles_and_permissions() -> None:
    assert set(ROLES) == set(ORDER)
    assert set(PERMISSIONS) == set(EXPECTED)


@pytest.mark.parametrize(("role", "permission", "granted"), CELLS)
def test_matrix_cell(role: str, permission: str, granted: bool) -> None:
    assert (permission in MATRIX[role]) is granted  # type: ignore[index]
    assert (permission in permissions_for(role)) is granted


def test_unknown_role_has_no_permissions() -> None:
    assert permissions_for("superuser") == frozenset()


def test_unknown_permission_cannot_be_required() -> None:
    with pytest.raises(ValueError, match="unknown permission"):
        require_permission("records.everything")  # type: ignore[arg-type]


# --- Guard: no role comparisons outside permissions.py ---------------------------------

ALLOWED_PY = {"src/crm/auth/permissions.py"}


def _is_role(node: ast.AST) -> bool:
    return (
        (isinstance(node, ast.Name) and node.id == "role")
        or (isinstance(node, ast.Attribute) and node.attr == "role")
        or (
            isinstance(node, ast.Subscript)
            and isinstance(node.slice, ast.Constant)
            and node.slice.value == "role"
        )
    )


def role_comparisons_py(source: str) -> list[int]:
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Compare):
            continue
        equality = any(isinstance(op, ast.Eq | ast.NotEq | ast.In | ast.NotIn) for op in node.ops)
        if equality and (_is_role(node.left) or any(_is_role(c) for c in node.comparators)):
            lines.append(node.lineno)
    return lines


TS_ROLE_COMPARISON = re.compile(
    r"\brole\s*(===|!==|==|!=)|(===|!==)\s*[\w.]*\brole\b|\.includes\([\w.]*\brole\)"
)


def role_comparisons_ts(source: str) -> list[int]:
    return [n for n, line in enumerate(source.splitlines(), 1) if TS_ROLE_COMPARISON.search(line)]


def test_no_role_comparisons_in_python() -> None:
    found = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOWED_PY:
            continue
        found += [f"{rel}:{line}" for line in role_comparisons_py(path.read_text(encoding="utf-8"))]

    assert found == []


def test_no_role_comparisons_in_the_frontend() -> None:
    found = []
    for path in sorted((ROOT / "frontend" / "src").rglob("*.ts*")):
        if ".test." in path.name:
            continue
        rel = path.relative_to(ROOT).as_posix()
        found += [f"{rel}:{line}" for line in role_comparisons_ts(path.read_text(encoding="utf-8"))]

    assert found == []


@pytest.mark.parametrize(
    "source",
    [
        "if ctx.membership.role == 'admin': pass\n",
        "allowed = role in ('owner', 'admin')\n",
        "ok = row['role'] != 'read_only'\n",
        "ok = 'owner' == member.role\n",
    ],
)
def test_the_python_guard_catches_role_comparisons(source: str) -> None:
    assert role_comparisons_py(source)


@pytest.mark.parametrize(
    "source",
    [
        "if (org.membership.role === 'admin') {}",
        "const ok = 'owner' === membership.role;",
        "const ok = ['owner', 'admin'].includes(membership.role);",
    ],
)
def test_the_frontend_guard_catches_role_comparisons(source: str) -> None:
    assert role_comparisons_ts(source)


def test_status_comparisons_are_fine() -> None:
    assert role_comparisons_py("if row['status'] != 'active': pass\n") == []
