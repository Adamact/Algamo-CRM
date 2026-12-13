"""The CRM never sends a newsletter or a transactional email through an ESP (R1, #140).

Next to the mail send guard (#68, test_mail_guards.py):
- no provider's endpoint allowlist holds a send, schedule or transactional path, and the
  check finds one planted in a fixture allowlist;
- a send request through the Brevo client raises EspForbiddenEndpoint and never reaches
  the network;
- the `r1-esp-send-endpoint` guardrail fails code that names an ESP send path, and the
  repository passes it (with the SMTP rule, scripts/guardrails/r1_mail.py).
"""

from pathlib import Path

import httpx
import pytest

from crm.esp.allowlist import ALLOWLISTS, BREVO, Allowlist, Endpoint, send_capable_entries
from crm.esp.base import EspForbiddenEndpoint
from crm.esp.brevo import BrevoClient
from guardrails import run
from guardrails.core import Repo

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "scripts" / "guardrails" / "samples"

# Written in pieces, so that this file does not trip the guardrail it tests.
CAMPAIGNS = "/v3/email" + "Campaigns"
SMTP = "/v3/" + "smtp"
SEND_REQUESTS = [
    ("POST", f"{CAMPAIGNS}"),
    ("POST", f"{CAMPAIGNS}/12/sendNow"),
    ("POST", f"{CAMPAIGNS}/12/sendTest"),
    ("POST", f"{CAMPAIGNS}/12/sendReport"),
    ("PUT", f"{CAMPAIGNS}/12/status"),
    ("POST", f"{SMTP}/email"),
    ("POST", f"{SMTP}/templates/3/sendTest"),
    ("POST", "/v3/transactional" + "SMS/send"),
    ("POST", "/v3/sms" + "Campaigns/4/sendNow"),
    ("POST", "/v3/whats" + "app/sendMessage"),
    ("POST", "/v3/organization/user/" + "invitation/send"),
    ("POST", "/v3/" + "events"),
    # Allowed paths with the wrong method, and the allowed host's lookalikes.
    ("DELETE", "/v3/contacts/lists/4/contacts/remove"),
    ("POST", "/v3/account"),
]


def test_no_provider_allowlist_can_send() -> None:
    assert ALLOWLISTS, "no ESP provider registered"
    for allowlist in ALLOWLISTS.values():
        assert send_capable_entries(allowlist.endpoints) == [], allowlist.provider


@pytest.mark.parametrize(
    "template",
    [
        f"{CAMPAIGNS}/{{campaign_id}}/sendNow",
        f"{CAMPAIGNS}",
        f"{SMTP}/email",
        "/api/" + "campaigns/{id}/schedule",
        "/api/" + "batch",
        "/v3/contacts/{id}/send",
    ],
)
def test_the_check_fails_an_allowlist_with_a_send_path(template: str) -> None:
    planted = Allowlist(
        provider="brevo",
        host=BREVO.host,
        endpoints=(*BREVO.endpoints, Endpoint("planted", "POST", template)),
    )
    assert [e.name for e in send_capable_entries(planted.endpoints)] == ["planted"]


@pytest.mark.parametrize(("method", "path"), SEND_REQUESTS)
async def test_a_send_request_raises_before_any_network_io(method: str, path: str) -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={})

    async with BrevoClient("fiktiv-brevo-nyckel", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(EspForbiddenEndpoint):
            await client._http.request(method, f"https://api.brevo.com{path}")
        with pytest.raises(EspForbiddenEndpoint):
            await client._call(method, path.removeprefix("/v3"))
    assert sent == []


@pytest.mark.parametrize(
    "url",
    [
        "https://api.brevo.com.example.test/v3/account",
        "http://api.brevo.com/v3/account",
        "https://api.brevo.com:8443/v3/account",
        "https://example.test/v3/account",
    ],
)
async def test_another_host_scheme_or_port_is_refused(url: str) -> None:
    sent: list[httpx.Request] = []
    transport = httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200))
    async with BrevoClient("fiktiv-brevo-nyckel", transport=transport) as client:
        with pytest.raises(EspForbiddenEndpoint):
            await client._http.get(url)
    assert sent == []


def _scan(path: str, text: str) -> set[str]:
    return {finding.rule for finding in run(Repo.from_mapping({path: text}))}


def test_the_guardrail_fails_every_esp_send_path_in_code() -> None:
    text = (SAMPLES / "r1_esp_send.fail.sample").read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    for line in lines:
        assert "r1-esp-send-endpoint" in _scan("src/crm/esp/brevo.py", line), line


def test_the_guardrail_passes_contact_and_list_calls() -> None:
    text = (SAMPLES / "r1_esp_send.pass.sample").read_text(encoding="utf-8")
    assert _scan("src/crm/esp/brevo.py", text) == set()


def test_an_smtp_import_in_the_esp_package_fails() -> None:
    assert "r1-smtp" in _scan("src/crm/esp/brevo.py", "import smtplib\n")


def test_the_repository_passes() -> None:
    findings = [f for f in run(Repo.from_git(ROOT)) if f.rule.startswith("r1-")]
    assert findings == []
