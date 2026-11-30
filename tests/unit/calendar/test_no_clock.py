"""The calendar never reads the clock: "today" is always passed in."""

import ast
from pathlib import Path

import pytest

import crm.calendar

PACKAGE = Path(crm.calendar.__file__).parent
FORBIDDEN = {
    ("date", "today"),
    ("datetime", "now"),
    ("datetime", "utcnow"),
    ("datetime", "today"),
    ("time", "time"),
    ("time", "monotonic"),
    ("clock", "now"),
    ("clock", "today"),
}


def _clock_calls(source: str) -> list[str]:
    calls = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = node.func.value
            name = owner.attr if isinstance(owner, ast.Attribute) else getattr(owner, "id", None)
            if (name, node.func.attr) in FORBIDDEN:
                calls.append(f"{name}.{node.func.attr}() on line {node.lineno}")
    return calls


@pytest.mark.parametrize("module", sorted(PACKAGE.glob("*.py")), ids=lambda p: p.name)
def test_module_never_reads_the_clock(module: Path) -> None:
    assert _clock_calls(module.read_text(encoding="utf-8")) == []


def test_the_check_finds_clock_calls() -> None:
    source = (
        "import datetime, time\nx = datetime.datetime.now()\ny = date.today()\nz = time.time()\n"
    )
    assert len(_clock_calls(source)) == 3
