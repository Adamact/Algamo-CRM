import base64
import hashlib

import pytest

from crm.auth.oauth_state import (
    StateInvalid,
    decode_state,
    encode_state,
    pkce_pair,
    safe_return_to,
)
from crm.core.config import get_settings


def test_state_round_trips() -> None:
    settings = get_settings()
    payload = {"n": "nonce", "p": "sign_in", "r": "/companies", "iat": 1}

    assert decode_state(settings, encode_state(settings, payload)) == payload


@pytest.mark.parametrize(
    "tamper",
    [
        lambda s: s[:-2] + ("AA" if not s.endswith("AA") else "BB"),  # signature
        lambda s: "e30" + s[s.index(".") :],  # payload {} with the old signature
        lambda s: s.replace(".", ""),  # no separator
        lambda s: s + ".x",  # extra part
        lambda s: "x" * 5000,  # oversized
    ],
)
def test_tampered_state_is_rejected(tamper) -> None:  # type: ignore[no-untyped-def]
    settings = get_settings()
    state = encode_state(settings, {"n": "nonce", "p": "sign_in", "r": "/", "iat": 1})

    with pytest.raises(StateInvalid):
        decode_state(settings, tamper(state))


def test_every_other_last_signature_character_is_rejected() -> None:
    # The last base64url character of the MAC has two padding bits; a decoder maps four
    # different characters to the same bytes. Only the canonical one may pass.
    settings = get_settings()
    state = encode_state(settings, {"n": "nonce", "p": "sign_in", "r": "/", "iat": 1})
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    for char in alphabet:
        if char == state[-1]:
            continue
        with pytest.raises(StateInvalid):
            decode_state(settings, state[:-1] + char)


def test_state_signed_with_another_secret_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    state = encode_state(get_settings(), {"n": "nonce", "p": "sign_in", "r": "/", "iat": 1})
    monkeypatch.setenv("SESSION_SECRET", "another-session-secret-that-is-32-bytes-or-more")
    get_settings.cache_clear()

    with pytest.raises(StateInvalid) as error:
        decode_state(get_settings(), state)
    assert error.value.reason == "signature"


def test_pkce_challenge_is_s256_of_verifier() -> None:
    verifier, challenge = pkce_pair()

    digest = hashlib.sha256(verifier.encode()).digest()
    assert challenge == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    assert 43 <= len(verifier) <= 128


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/companies", "/companies"),
        ("/deals?stage=offert", "/deals?stage=offert"),
        (None, "/"),
        ("", "/"),
        ("https://evil.example", "/"),
        ("//evil.example", "/"),
        ("/\\evil.example", "/"),
        ("/login", "/"),
        ("/login?error=x", "/"),
        ("/a\nb", "/"),
        ("/" + "a" * 2001, "/"),
    ],
)
def test_return_to_must_be_a_same_origin_path(value: str | None, expected: str) -> None:
    assert safe_return_to(value) == expected
