"""The ESP clients (#140): the Brevo client against httpx.MockTransport, and the fake.
Everything here is fictional: example.test addresses and a made-up key."""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone

import httpx
import pytest

from crm.esp import esp_client
from crm.esp.base import (
    EspAuthError,
    EspClient,
    EspContact,
    EspContactState,
    EspNotFound,
    EspRateLimited,
    EspUnavailable,
    EspValidationError,
)
from crm.esp.brevo import MAX_ATTEMPTS, BrevoClient
from crm.esp.fake import FakeEspClient

KEY = "fiktiv-brevo-nyckel"
Handler = Callable[[httpx.Request], httpx.Response]


class Brevo:
    """A scripted Brevo: `routes[(method, path)]` is a list of responses, used in turn
    (the last one repeats). Records every request that reached it."""

    def __init__(self, routes: dict[tuple[str, str], list[httpx.Response]]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []
        self.sleeps: list[float] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.raw_path.decode().split("?", 1)[0]
        responses = self.routes[(request.method, path)]
        return responses.pop(0) if len(responses) > 1 else responses[0]

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def client(self) -> BrevoClient:
        return BrevoClient(KEY, transport=httpx.MockTransport(self.handle), sleep=self.sleep)

    def bodies(self, method: str, path: str) -> list[dict]:
        return [
            json.loads(r.content)
            for r in self.requests
            if r.method == method and r.url.path == path
        ]


def ok(body: object = None, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body if body is not None else {})


def error(status: int, code: str, headers: dict[str, str] | None = None) -> httpx.Response:
    message = "Invalid email address anna.svensson@example.test"
    return httpx.Response(status, json={"code": code, "message": message}, headers=headers)


async def test_every_request_carries_the_key_header_and_stays_on_brevo() -> None:
    brevo = Brevo({("GET", "/v3/account"): [ok({"email": "owner@example.test"})]})
    async with brevo.client() as client:
        await client.verify_credentials()
    (request,) = brevo.requests
    assert request.headers["api-key"] == KEY
    assert str(request.url) == "https://api.brevo.com/v3/account"
    assert KEY not in repr(client)


async def test_a_bad_key_is_an_auth_error() -> None:
    brevo = Brevo({("GET", "/v3/account"): [error(401, "unauthorized")]})
    async with brevo.client() as client:
        with pytest.raises(EspAuthError) as raised:
            await client.verify_credentials()
    assert raised.value.code == "unauthorized" and raised.value.status == 401
    assert len(brevo.requests) == 1


async def test_ensure_list_finds_an_existing_list_on_a_later_page() -> None:
    first = [{"id": n, "name": f"Lista {n}", "folderId": 1} for n in range(50)]
    brevo = Brevo(
        {
            ("GET", "/v3/contacts/lists"): [
                ok({"lists": first, "count": 51}),
                ok({"lists": [{"id": 77, "name": "Nyhetsbrev", "folderId": 3}], "count": 51}),
            ]
        }
    )
    async with brevo.client() as client:
        assert await client.ensure_list("Nyhetsbrev") == "77"
    offsets = [r.url.params["offset"] for r in brevo.requests]
    assert offsets == ["0", "50"]


async def test_ensure_list_creates_the_list_in_the_crm_folder() -> None:
    brevo = Brevo(
        {
            ("GET", "/v3/contacts/lists"): [ok({"lists": [], "count": 0})],
            ("GET", "/v3/contacts/folders"): [ok({"folders": [], "count": 0})],
            ("POST", "/v3/contacts/folders"): [ok({"id": 5}, 201)],
            ("POST", "/v3/contacts/lists"): [ok({"id": 9}, 201)],
        }
    )
    async with brevo.client() as client:
        assert await client.ensure_list("Kunder") == "9"
    assert brevo.bodies("POST", "/v3/contacts/folders") == [{"name": "Älgamo CRM"}]
    assert brevo.bodies("POST", "/v3/contacts/lists") == [{"name": "Kunder", "folderId": 5}]


async def test_upsert_imports_in_batches_without_a_notification() -> None:
    brevo = Brevo({("POST", "/v3/contacts/import"): [ok({"processId": 1}, 202)]})
    contacts = [
        EspContact(f"person{n}@example.test", {"first_name": "Anna", "last_name": "Berg"})
        for n in range(2500)
    ]
    async with brevo.client() as client:
        await client.upsert_contacts("12", contacts)
    bodies = brevo.bodies("POST", "/v3/contacts/import")
    assert [len(b["jsonBody"]) for b in bodies] == [1000, 1000, 500]
    assert all(b["disableNotification"] is True for b in bodies)
    assert all(b["listIds"] == [12] and b["updateExistingContacts"] for b in bodies)
    assert bodies[0]["jsonBody"][0] == {
        "email": "person0@example.test",
        "attributes": {"FIRSTNAME": "Anna", "LASTNAME": "Berg"},
    }


async def test_remove_from_list_in_batches() -> None:
    path = "/v3/contacts/lists/12/contacts/remove"
    brevo = Brevo({("POST", path): [ok({"contacts": {"success": [], "failure": []}}, 201)]})
    async with brevo.client() as client:
        await client.remove_from_list("12", [f"p{n}@example.test" for n in range(300)])
    assert [len(b["emails"]) for b in brevo.bodies("POST", path)] == [150, 150]


async def test_delete_contact_by_email_and_a_missing_one_is_false() -> None:
    path = "/v3/contacts/anna%2Bnews@example.test"
    brevo = Brevo({("DELETE", path): [httpx.Response(204), error(404, "document_not_found")]})
    async with brevo.client() as client:
        assert await client.delete_contact("anna+news@example.test") is True
        assert await client.delete_contact("anna+news@example.test") is False
    assert all(r.url.params["identifierType"] == "email_id" for r in brevo.requests)


async def test_get_contact_reads_lists_and_the_blocklist_and_a_missing_one_is_none() -> None:
    path = "/v3/contacts/anna%2Bnews@example.test"
    body = {"email": "anna+news@example.test", "emailBlacklisted": True, "listIds": [7, 9]}
    brevo = Brevo({("GET", path): [ok(body), error(404, "document_not_found")]})
    async with brevo.client() as client:
        state = await client.get_contact("anna+news@example.test")
        assert state == EspContactState("anna+news@example.test", ("7", "9"), True)
        assert await client.get_contact("anna+news@example.test") is None
    assert all(r.url.params["identifierType"] == "email_id" for r in brevo.requests)


async def test_an_address_with_a_slash_stays_one_path_segment() -> None:
    path = "/v3/contacts/a%2Fb@example.test"
    brevo = Brevo({("DELETE", path): [httpx.Response(204)]})
    async with brevo.client() as client:
        assert await client.delete_contact("a/b@example.test") is True


async def test_double_opt_in_sends_template_list_and_redirect() -> None:
    path = "/v3/contacts/doubleOptinConfirmation"
    brevo = Brevo({("POST", path): [ok({}, 201)]})
    async with brevo.client() as client:
        await client.start_double_opt_in(
            "anna@example.test",
            {"first_name": "Anna"},
            "12",
            "7",
            "https://crm.example.test/nyhetsbrev/bekraftad",
        )
        with pytest.raises(ValueError):
            await client.start_double_opt_in("a@example.test", {}, "12", "doi", "https://x.test")
    assert brevo.bodies("POST", path) == [
        {
            "email": "anna@example.test",
            "attributes": {"FIRSTNAME": "Anna"},
            "includeListIds": [12],
            "templateId": 7,
            "redirectionUrl": "https://crm.example.test/nyhetsbrev/bekraftad",
        }
    ]


async def test_double_opt_in_is_never_repeated_after_a_server_error() -> None:
    # A repeat could send the subscriber a second confirmation email.
    path = "/v3/contacts/doubleOptinConfirmation"
    brevo = Brevo({("POST", path): [error(502, "bad_gateway"), ok({}, 201)]})
    async with brevo.client() as client:
        with pytest.raises(EspUnavailable):
            await client.start_double_opt_in("a@example.test", {}, "1", "2", "https://x.test")
    assert len(brevo.requests) == 1


async def test_unsubscribed_since_pages_and_keeps_only_opt_outs() -> None:
    page = [{"email": f"p{n}@example.test", "emailBlacklisted": n % 2 == 0} for n in range(1000)]
    rest = [
        {"email": "list-only@example.test", "emailBlacklisted": False, "listUnsubscribed": [12]},
        {"email": "still-in@example.test", "emailBlacklisted": False},
        {"id": 4, "emailBlacklisted": True},  # an SMS-only contact without an address
    ]
    brevo = Brevo(
        {("GET", "/v3/contacts"): [ok({"contacts": page, "count": 1003}), ok({"contacts": rest})]}
    )
    stockholm = timezone(timedelta(hours=1))
    async with brevo.client() as client:
        emails = await client.list_unsubscribed_since(
            datetime(2026, 12, 13, 3, 0, 0, 250_000, tzinfo=stockholm)
        )
        with pytest.raises(ValueError):
            await client.list_unsubscribed_since(datetime(2026, 12, 13))
    assert len(emails) == 501 and "list-only@example.test" in emails
    assert "still-in@example.test" not in emails
    params = brevo.requests[0].url.params
    assert params["modifiedSince"] == "2026-12-13T02:00:00.250Z"
    assert params["limit"] == "1000"


async def test_register_webhook_creates_one_with_a_bearer_token() -> None:
    brevo = Brevo(
        {
            ("GET", "/v3/webhooks"): [ok({"webhooks": []})],
            ("POST", "/v3/webhooks"): [ok({"id": 31}, 201)],
        }
    )
    async with brevo.client() as client:
        webhook_id = await client.register_webhook(
            "https://crm.example.test/api/esp/webhook", ["unsubscribed", "hard_bounce"], "s3cret"
        )
    assert webhook_id == "31"
    assert brevo.requests[0].url.params["type"] == "marketing"
    (body,) = brevo.bodies("POST", "/v3/webhooks")
    assert body["url"] == "https://crm.example.test/api/esp/webhook"
    assert body["type"] == "marketing"
    assert body["events"] == ["unsubscribed", "hardBounce"]
    assert body["auth"] == {"type": "bearer", "token": "s3cret"}


async def test_register_webhook_updates_the_one_already_there() -> None:
    url = "https://crm.example.test/api/esp/webhook"
    brevo = Brevo(
        {
            ("GET", "/v3/webhooks"): [ok({"webhooks": [{"id": 8, "url": url}]})],
            ("PUT", "/v3/webhooks/8"): [httpx.Response(204)],
        }
    )
    async with brevo.client() as client:
        assert await client.register_webhook(url, ["spam"], "n3w") == "8"
    (body,) = brevo.bodies("PUT", "/v3/webhooks/8")
    assert body["auth"] == {"type": "bearer", "token": "n3w"}
    assert body["events"] == ["spam"]


def test_verify_webhook_compares_the_bearer_token() -> None:
    for client in (BrevoClient(KEY), FakeEspClient()):
        assert client.verify_webhook({"Authorization": "Bearer s3cret"}, b"{}", "s3cret")
        assert client.verify_webhook({"authorization": "Bearer s3cret"}, b"{}", "s3cret")
        assert not client.verify_webhook({"Authorization": "Bearer wrong"}, b"{}", "s3cret")
        assert not client.verify_webhook({}, b"{}", "s3cret")
        assert not client.verify_webhook({"Authorization": "Bearer "}, b"{}", "")


# -- retries ---------------------------------------------------------------------------


async def test_a_429_waits_as_long_as_brevo_asks_then_succeeds() -> None:
    brevo = Brevo(
        {
            ("GET", "/v3/account"): [
                error(429, "too_many_requests", {"x-sib-ratelimit-reset": "3"}),
                error(429, "too_many_requests", {"Retry-After": "2"}),
                ok({}),
            ]
        }
    )
    async with brevo.client() as client:
        await client.verify_credentials()
    assert brevo.sleeps == [3.0, 2.0]
    assert len(brevo.requests) == 3


async def test_a_429_is_retried_even_for_calls_that_are_not_safe_to_repeat() -> None:
    # Brevo refused the request without doing anything, so repeating it is safe.
    path = "/v3/contacts/doubleOptinConfirmation"
    brevo = Brevo({("POST", path): [error(429, "x", {"x-sib-ratelimit-reset": "1"}), ok({}, 201)]})
    async with brevo.client() as client:
        await client.start_double_opt_in("a@example.test", {}, "1", "2", "https://x.test")
    assert len(brevo.requests) == 2


async def test_a_429_gives_up_after_the_last_attempt() -> None:
    brevo = Brevo({("GET", "/v3/account"): [error(429, "x", {"x-sib-ratelimit-reset": "1"})]})
    async with brevo.client() as client:
        with pytest.raises(EspRateLimited) as raised:
            await client.verify_credentials()
    assert len(brevo.requests) == MAX_ATTEMPTS
    assert raised.value.retry_after == 1.0


async def test_a_429_with_a_long_wait_gives_up_at_once() -> None:
    brevo = Brevo({("GET", "/v3/account"): [error(429, "x", {"x-sib-ratelimit-reset": "1800"})]})
    async with brevo.client() as client:
        with pytest.raises(EspRateLimited) as raised:
            await client.verify_credentials()
    assert brevo.sleeps == [] and len(brevo.requests) == 1
    assert raised.value.retry_after == 1800.0


async def test_a_server_error_on_a_safe_call_is_retried_with_backoff() -> None:
    brevo = Brevo({("GET", "/v3/account"): [error(503, "unavailable"), error(500, "x"), ok({})]})
    async with brevo.client() as client:
        await client.verify_credentials()
    assert brevo.sleeps == [1.0, 2.0]


async def test_a_network_error_on_a_safe_call_is_retried_then_typed() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("refused", request=request)

    async def no_sleep(_: float) -> None:
        return None

    transport = httpx.MockTransport(handler)
    async with BrevoClient(KEY, transport=transport, sleep=no_sleep) as client:
        with pytest.raises(EspUnavailable) as raised:
            await client.verify_credentials()
    assert calls == MAX_ATTEMPTS and raised.value.code == "ConnectError"


@pytest.mark.parametrize(
    ("status", "kind"),
    [(400, EspValidationError), (422, EspValidationError), (403, EspAuthError), (404, EspNotFound)],
)
async def test_client_errors_are_typed_and_not_retried(status: int, kind: type) -> None:
    brevo = Brevo({("GET", "/v3/account"): [error(status, "invalid_parameter")]})
    async with brevo.client() as client:
        with pytest.raises(kind) as raised:
            await client.verify_credentials()
    assert raised.value.code == "invalid_parameter" and raised.value.operation == "account.get"
    assert len(brevo.requests) == 1


# -- no key, no address ----------------------------------------------------------------


async def test_logs_and_errors_never_hold_the_key_or_an_address(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    path = "/v3/contacts/doubleOptinConfirmation"
    brevo = Brevo(
        {
            ("POST", path): [error(400, "invalid_parameter")],
            ("DELETE", "/v3/contacts/anna.svensson@example.test"): [error(500, "x")],
            ("POST", "/v3/contacts/import"): [error(429, "x", {"x-sib-ratelimit-reset": "999"})],
        }
    )
    raised: list[Exception] = []
    async with brevo.client() as client:
        for call in (
            client.start_double_opt_in(
                "anna.svensson@example.test", {}, "1", "2", "https://x.test"
            ),
            client.delete_contact("anna.svensson@example.test"),
            client.upsert_contacts("1", [EspContact("anna.svensson@example.test")]),
        ):
            with pytest.raises(Exception) as caught:
                await call
            raised.append(caught.value)
    # httpx and httpcore log URLs; production holds them at WARNING (crm.core.logging).
    ours = [r for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))]
    assert len(ours) == 3
    texts = [str(e) for e in raised] + [r.getMessage() + repr(r.__dict__) for r in ours]
    for text in texts:
        assert KEY not in text
        assert "anna.svensson" not in text and "example.test" not in text


# -- the fake and the protocol ---------------------------------------------------------


def test_both_clients_implement_the_protocol() -> None:
    assert isinstance(BrevoClient(KEY), EspClient)
    assert isinstance(FakeEspClient(), EspClient)
    assert isinstance(esp_client("brevo", KEY), BrevoClient)
    with pytest.raises(ValueError):
        esp_client("mailerlite", KEY)
    with pytest.raises(ValueError):
        BrevoClient("")


async def test_the_fake_keeps_lists_opt_outs_and_records_calls() -> None:
    fake = FakeEspClient()
    list_id = await fake.ensure_list("Nyhetsbrev")
    assert await fake.ensure_list("Nyhetsbrev") == list_id
    await fake.upsert_contacts(list_id, [EspContact("a@example.test", {"first_name": "A"})])
    await fake.start_double_opt_in("b@example.test", {}, list_id, "7", "https://x.test")
    assert "b@example.test" not in fake.members[list_id]
    fake.confirm_double_opt_in("b@example.test")
    assert set(fake.members[list_id]) == {"a@example.test", "b@example.test"}

    now = datetime(2026, 12, 13, 12, tzinfo=UTC)
    fake.opt_out("a@example.test", now)
    assert await fake.list_unsubscribed_since(now - timedelta(days=1)) == ["a@example.test"]
    assert await fake.list_unsubscribed_since(now + timedelta(seconds=1)) == []

    await fake.remove_from_list(list_id, ["b@example.test"])
    assert set(fake.members[list_id]) == {"a@example.test"}
    assert await fake.delete_contact("a@example.test") is True
    assert await fake.delete_contact("a@example.test") is False

    first = await fake.register_webhook("https://x.test/h", ["spam"], "s")
    assert await fake.register_webhook("https://x.test/h", ["spam"], "t") == first
    assert fake.webhooks[first].secret == "t"  # noqa: S105 - fictional token
    assert all("t" not in args for name, args in fake.calls if name == "register_webhook")

    fake.fail_with = EspAuthError("account.get", 401, "unauthorized")
    with pytest.raises(EspAuthError):
        await fake.verify_credentials()
    await fake.verify_credentials()
    assert [name for name, _ in fake.calls][:3] == ["ensure_list", "ensure_list", "upsert_contacts"]
