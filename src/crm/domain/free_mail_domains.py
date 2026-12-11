"""Free-mail and ISP domains (#42): never a company's own domain.

One shared list: duplicate detection never matches companies on these domains, and the
e-post epic uses it to tell work addresses from private ones.
"""

FREE_MAIL_DOMAINS: frozenset[str] = frozenset(
    {
        # International
        "gmail.com",
        "googlemail.com",
        "hotmail.com",
        "hotmail.se",
        "outlook.com",
        "outlook.se",
        "live.com",
        "live.se",
        "msn.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "yahoo.com",
        "yahoo.se",
        "aol.com",
        "protonmail.com",
        "proton.me",
        "gmx.com",
        "gmx.de",
        "mail.com",
        # Swedish ISPs and portals
        "telia.com",
        "bredband.net",
        "bredband2.com",
        "spray.se",
        "comhem.se",
        "bahnhof.se",
        "tele2.se",
        "glocalnet.net",
        "passagen.se",
        "home.se",
        "swipnet.se",
        "ownit.nu",
    }
)


def is_free_mail_domain(domain: str | None) -> bool:
    """True for a free-mail or ISP domain (`gmail.com`), also with a subdomain."""
    if not domain:
        return False
    host = domain.strip().lower().rstrip(".")
    return any(host == d or host.endswith(f".{d}") for d in FREE_MAIL_DOMAINS)
