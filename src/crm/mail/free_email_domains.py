"""Free and consumer email domains (#77): an address at one of these never matches a
Företag by domain. A person writing from gmail.com is not "the company gmail.com"."""

FREE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        # International
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "outlook.se",
        "hotmail.com",
        "hotmail.se",
        "hotmail.co.uk",
        "live.com",
        "live.se",
        "msn.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "yahoo.com",
        "yahoo.se",
        "yahoo.co.uk",
        "ymail.com",
        "aol.com",
        "gmx.com",
        "gmx.net",
        "gmx.de",
        "mail.com",
        "zoho.com",
        "proton.me",
        "protonmail.com",
        "pm.me",
        "tutanota.com",
        "fastmail.com",
        "hey.com",
        # Swedish consumer ISPs and portals
        "telia.com",
        "spray.se",
        "bredband.net",
        "bredband2.com",
        "comhem.se",
        "tele2.se",
        "bahnhof.se",
        "ownit.se",
        "glocalnet.net",
        "passagen.se",
        "home.se",
        "swipnet.se",
        "chello.se",
    }
)


def is_free_email_domain(domain: str) -> bool:
    return domain.lower().strip(".") in FREE_EMAIL_DOMAINS
