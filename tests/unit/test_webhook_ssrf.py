"""Outgoing webhooks (#137): the SSRF checks and the signature.

Fictional hosts only (R2): `example.com` / `.test` names.
"""

import json
import re
import time
from pathlib import Path
from typing import Any

import pytest

from crm.webhooks import signing, ssrf

PUBLIC_V4 = "93.184.215.14"
PUBLIC_V6 = "2606:2800:21f:cb07:6820:80da:af6b:8b2c"


def resolver(*addresses: str) -> ssrf.Resolver:
    async def resolve(host: str) -> list[str]:
        return list(addresses)

    return resolve


async def failing(host: str) -> list[str]:
    raise OSError("no such host")


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://hooks.example.com/crm", "https_only"),
        ("ftp://hooks.example.com/crm", "https_only"),
        ("https://hooks.example.com:8443/crm", "port_443_only"),
        ("https://hooks.example.com:0/crm", "port_443_only"),
        ("https://user:pass@hooks.example.com/crm", "invalid"),
        ("https:///crm", "invalid"),
        ("https://hooks.example.com/a b", "invalid"),
        ("https://hooks.example.com:99999/", "invalid"),
        ("https://" + "a" * 2000 + ".example.com/", "invalid"),
        ("https://localhost/crm", "private_address"),
        ("https://api.localhost/crm", "private_address"),
        ("https://printer.local/crm", "private_address"),
        ("https://metadata.google.internal/", "private_address"),
    ],
)
async def test_urls_are_refused_before_any_lookup(url: str, reason: str) -> None:
    with pytest.raises(ssrf.UnsafeUrl) as caught:
        await ssrf.check(url, resolver(PUBLIC_V4))
    assert caught.value.reason == reason


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",  # cloud metadata
        "100.64.0.1",  # carrier-grade NAT
        "0.0.0.0",  # noqa: S104 - an address to refuse, not one to bind
        "224.0.0.1",
        "198.18.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "::ffff:10.0.0.1",
        "64:ff9b::a00:1",  # NAT64 of 10.0.0.1
        "2002:a00:1::1",  # 6to4 of 10.0.0.1
    ],
)
async def test_private_addresses_are_refused(address: str) -> None:
    assert not ssrf.is_public(address)
    with pytest.raises(ssrf.UnsafeUrl) as caught:
        await ssrf.check("https://hooks.example.com/crm", resolver(address))
    assert caught.value.reason == "private_address"


async def test_one_private_address_among_public_ones_is_enough_to_refuse() -> None:
    """DNS can answer with several addresses; the request could go to any of them."""
    with pytest.raises(ssrf.UnsafeUrl):
        await ssrf.check("https://hooks.example.com/crm", resolver(PUBLIC_V4, "10.0.0.5"))


async def test_ip_literals_are_checked_without_a_lookup() -> None:
    with pytest.raises(ssrf.UnsafeUrl):
        await ssrf.check("https://127.0.0.1/crm", failing)
    with pytest.raises(ssrf.UnsafeUrl):
        await ssrf.check("https://[::1]/crm", failing)
    target = await ssrf.check(f"https://{PUBLIC_V4}/crm", failing)
    assert target.address == PUBLIC_V4


async def test_an_unresolvable_host_is_refused() -> None:
    with pytest.raises(ssrf.UnsafeUrl) as caught:
        await ssrf.check("https://hooks.example.com/crm", failing)
    assert caught.value.reason == "unresolvable"
    with pytest.raises(ssrf.UnsafeUrl):
        await ssrf.check("https://hooks.example.com/crm", resolver())


async def test_the_request_goes_to_the_checked_address_with_the_name_for_tls() -> None:
    """Connecting to the address that was checked defeats DNS rebinding between the
    check and the request; the host name stays the TLS name and Host header."""
    target = await ssrf.check("https://Hooks.Example.com./crm?x=1", resolver(PUBLIC_V4))
    assert target == ssrf.Target(host="hooks.example.com", address=PUBLIC_V4, path="/crm?x=1")
    assert ssrf.connect_url(target) == f"https://{PUBLIC_V4}:443/crm?x=1"
    v6 = await ssrf.check("https://hooks.example.com", resolver(PUBLIC_V6))
    assert ssrf.connect_url(v6) == f"https://[{PUBLIC_V6}]:443/"


def test_the_signature_is_the_inbound_scheme_over_the_exact_body() -> None:
    payload = {"type": "deal.created", "id": "evt_1", "data": {"name": "Ölbryggeriet"}}
    body = signing.body_bytes(payload)
    assert body == json.dumps(payload, separators=(",", ":"), sort_keys=True).encode().replace(
        b"\\u00d6", "Ö".encode()
    )
    headers = signing.headers("whsec_test", 1_700_000_000, body, "evt_1", "deal.created")
    assert headers["X-Algamo-Event-Id"] == "evt_1"
    assert headers["X-Algamo-Event-Type"] == "deal.created"
    assert headers["Content-Type"] == "application/json"
    signature = headers["X-Algamo-Signature"]
    assert signing.verify(signature, body, ["whsec_test"], now=1_700_000_010)
    assert not signing.verify(signature, body + b" ", ["whsec_test"], now=1_700_000_010)
    assert not signing.verify(signature, body, ["whsec_other"], now=1_700_000_010)
    # Older than five minutes: a replay.
    assert not signing.verify(signature, body, ["whsec_test"], now=1_700_000_400)


def _documented_verifier() -> Any:
    """The Python verifier from docs/integrations/webhooks.md, run as written."""
    doc = (Path(__file__).parents[2] / "docs/integrations/webhooks.md").read_text("utf-8")
    [code] = re.findall(r"### Python\n\n```python\n(.*?)```", doc, flags=re.DOTALL)
    namespace: dict[str, Any] = {}
    exec(compile(code, "webhooks.md", "exec"), namespace)  # noqa: S102 - our own docs
    return namespace["verify"]


def test_deliveries_verify_with_the_documented_verifier() -> None:
    verify = _documented_verifier()
    body = signing.body_bytes({"id": "evt_1", "type": "ping", "data": {"object": None}})
    now = int(time.time())
    header = signing.headers("whsec_doc", now, body, "evt_1", "ping")["X-Algamo-Signature"]
    assert verify(header, body, "whsec_doc")
    assert not verify(header, body, "whsec_wrong")
    assert not verify(header, body.replace(b"ping", b"pong"), "whsec_doc")
    stale = signing.headers("whsec_doc", now - 400, body, "evt_1", "ping")["X-Algamo-Signature"]
    assert not verify(stale, body, "whsec_doc")
    assert not verify("garbage", body, "whsec_doc")
    assert not verify(f"t=x,v1={'0' * 64}", body, "whsec_doc")
