"""Client IPs are stored truncated: IPv4 to /24, IPv6 to /48. A full address is personal
data the audit log does not need."""

import ipaddress


def truncate_ip(host: str | None) -> str | None:
    """`203.0.113.57` -> `203.0.113.0`, `2001:db8:abcd:12::1` -> `2001:db8:abcd::`; None for
    anything that is not an IP address (e.g. the ASGI test client's `testclient`)."""
    if not host:
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    prefix = 24 if address.version == 4 else 48
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False).network_address)
