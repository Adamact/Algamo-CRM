"""Address normalization for matching email to contacts (#77).

Trimmed and lower-cased, IDN domains in ASCII (`info@åkeri.test` and
`info@xn--keri-poa.test` are the same address), plus-addressing kept as it is
(`anna+crm@` is not `anna@`). Built on the shared normalization library (#53).
"""

import idna

from crm.normalize import normalize_email


def normalize_address(value: str | None) -> str | None:
    """The comparable form of one address, or None when it is not an address."""
    if not value:
        return None
    return normalize_email(value).value


def domain_of(address: str) -> str:
    return address.rsplit("@", 1)[1]


def unicode_domain(domain: str) -> str:
    """The Unicode spelling of an ASCII (punycode) domain, for data stored that way."""
    try:
        return idna.decode(domain)
    except idna.IDNAError:
        return domain


def spellings(address: str) -> set[str]:
    """Every stored form an address may have: ASCII and Unicode domain."""
    local, domain = address.rsplit("@", 1)
    return {address, f"{local}@{unicode_domain(domain)}"}


def parent_domains(domain: str) -> list[str]:
    """`a.b.exempel.se` -> [`a.b.exempel.se`, `b.exempel.se`, `exempel.se`] (never a bare
    top-level domain)."""
    labels = domain.split(".")
    return [".".join(labels[i:]) for i in range(len(labels) - 1)]
