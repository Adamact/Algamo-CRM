"""SSRF protection for outgoing webhooks (#137).

A webhook URL is chosen by an organization admin, and the worker that posts to it shares
the server with the CRM's own services (Postgres, Redis, the app on localhost). So:

- Only `https://` on port 443, no user info, a host name or a public IP literal.
- The host is resolved, and **every** address it resolves to must be public: private,
  loopback, link-local (169.254.0.0/16 holds the cloud metadata service), multicast,
  reserved, unspecified, carrier-grade NAT (100.64.0.0/10), IPv4-mapped IPv6 of any of
  those, and the IPv6 equivalents are refused.
- The check runs when the endpoint is saved **and** at every delivery, and the delivery
  connects to the address that was checked (the request goes to the IP with SNI and Host
  set to the original name), so a DNS answer that changes between the check and the
  connection (DNS rebinding) cannot redirect it. Redirects are never followed.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str], Awaitable[list[str]]]

PORT = 443
MAX_URL_CHARS = 2000
# Ranges `ipaddress`'s flags do not all cover.
EXTRA_BLOCKED = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "100.64.0.0/10",  # carrier-grade NAT
        "192.0.0.0/24",  # IETF protocol assignments
        "198.18.0.0/15",  # benchmarking
        "64:ff9b::/96",  # NAT64: may reach IPv4 private space
        "64:ff9b:1::/48",
        "2002::/16",  # 6to4: embeds an IPv4 address
    )
)


class UnsafeUrl(ValueError):
    """The URL may not be used; `reason` is the API's invalid_field reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Target:
    host: str  # as written in the URL (the SNI and Host header)
    address: str  # the checked IP the connection goes to
    path: str  # path and query


def _blocked(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _blocked(ip.ipv4_mapped)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)
        or any(ip in net for net in EXTRA_BLOCKED if net.version == ip.version)
    )


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    return not _blocked(ip)


def parse(url: str) -> tuple[str, str]:
    """`(host, path)` of an acceptable URL, else UnsafeUrl."""
    if not isinstance(url, str) or len(url) > MAX_URL_CHARS or any(c.isspace() for c in url):
        raise UnsafeUrl("invalid")
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise UnsafeUrl("https_only")
    if parts.username is not None or parts.password is not None:
        raise UnsafeUrl("invalid")
    try:
        port = parts.port
    except ValueError:
        raise UnsafeUrl("invalid") from None
    if port not in (None, PORT):
        raise UnsafeUrl("port_443_only")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeUrl("invalid")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafeUrl("private_address")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return host, path


async def system_resolver(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, PORT, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


async def check(url: str, resolve: Resolver = system_resolver) -> Target:
    """Resolve the URL's host and refuse it unless every address is public."""
    host, path = parse(url)
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [str(literal)]
    else:
        try:
            addresses = await resolve(host)
        except (OSError, UnicodeError):
            raise UnsafeUrl("unresolvable") from None
    if not addresses:
        raise UnsafeUrl("unresolvable")
    if not all(is_public(a) for a in addresses):
        raise UnsafeUrl("private_address")
    return Target(host=host, address=addresses[0], path=path)


def connect_url(target: Target) -> str:
    """The URL the request is sent to: the checked IP, port 443."""
    ip = ipaddress.ip_address(target.address)
    netloc = f"[{ip}]" if ip.version == 6 else str(ip)
    return f"https://{netloc}:{PORT}{target.path}"
