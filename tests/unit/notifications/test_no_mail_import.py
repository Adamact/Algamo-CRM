"""Notifications are in-app only (#96, R1): no code path sends email, SMS or web push.

The notification code never imports the mail package, and importing it loads neither a
mail provider (Microsoft Graph, the fake provider, the provider registry) nor an SMTP or
push library.
"""

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FILES = [
    *sorted((ROOT / "src" / "crm" / "notifications").glob("*.py")),
    ROOT / "src" / "crm" / "api" / "notifications.py",
    ROOT / "src" / "crm" / "worker" / "jobs" / "notifications.py",
]
FORBIDDEN = ("crm.mail", "smtplib", "aiosmtplib", "email.mime", "pywebpush", "twilio")
PROVIDERS = (
    "crm.mail.graph",
    "crm.mail.provider",
    "crm.mail.fake_provider",
    "crm.mail.registry",
    "crm.mail.sync",
    "crm.mail.drafts",
    "smtplib",
    "aiosmtplib",
)


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_the_notification_code_never_imports_the_mail_package() -> None:
    assert len(FILES) >= 6
    for path in FILES:
        bad = {
            name
            for name in _imports(path)
            if any(name == f or name.startswith(f"{f}.") for f in FORBIDDEN)
        }
        assert not bad, f"{path.name} imports {sorted(bad)}"


def test_importing_it_loads_no_mail_provider() -> None:
    code = (
        "import sys, crm.notifications, crm.notifications.daily, crm.notifications.service;"
        f"print(sorted(m for m in sys.modules if m.startswith({PROVIDERS!r})))"
    )
    out = subprocess.run(  # noqa: S603 - a fixed command
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=ROOT
    )
    assert out.stdout.strip() == "[]"
