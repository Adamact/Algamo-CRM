"""The shape every normalizer returns (#53)."""

from dataclasses import dataclass, field
from typing import Any, Generic, Literal, TypeVar

T = TypeVar("T")
Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class Issue:
    """`code` is an i18n key (R5), never Swedish text; the frontend translates it."""

    code: str
    severity: Severity = "error"
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizeResult(Generic[T]):
    value: T | None
    issues: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)


def error(code: str, value: Any = None, **params: Any) -> NormalizeResult[Any]:
    return NormalizeResult(value, (Issue(code, "error", params),))


def warning(value: Any, code: str, **params: Any) -> NormalizeResult[Any]:
    return NormalizeResult(value, (Issue(code, "warning", params),))
