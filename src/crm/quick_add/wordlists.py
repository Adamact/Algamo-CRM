"""Word lists for the signature parser (#65), as data so they are easy to extend.
Everything is matched case-insensitively."""

from crm.normalize.names import LEGAL_SUFFIXES

# Lines that end the signature's useful part or are not about the person.
GREETINGS: tuple[str, ...] = (
    "med vänliga hälsningar",
    "med vänlig hälsning",
    "vänliga hälsningar",
    "vänlig hälsning",
    "bästa hälsningar",
    "hälsningar",
    "mvh",
    "/mvh",
    "hälsar",
    "tack på förhand",
    "best regards",
    "kind regards",
    "regards",
    "best",
    "cheers",
    "thanks",
    "thank you",
    "sincerely",
)

# A line starting with one of these, and everything after it, is a disclaimer.
DISCLAIMER_MARKERS: tuple[str, ...] = (
    "detta e-postmeddelande",
    "detta mejl",
    "this e-mail",
    "this email",
    "this message",
    "confidential",
    "konfidentiell",
    "the information contained",
    "informationen i detta",
    "tänk på miljön",
    "please consider the environment",
    "gdpr",
    "vi behandlar personuppgifter",
)

# A line starting with one of these, and everything after it, is a quoted reply.
QUOTE_MARKERS: tuple[str, ...] = (
    "från:",
    "from:",
    "skickat:",
    "sent:",
    "-----original message-----",
    "-----ursprungligt meddelande-----",
    "________________________________",
)

TITLE_WORDS: tuple[str, ...] = (
    "vd",
    "ceo",
    "cfo",
    "coo",
    "cto",
    "grundare",
    "founder",
    "delägare",
    "partner",
    "ägare",
    "inköpschef",
    "inköpare",
    "ekonomichef",
    "ekonomiansvarig",
    "ekonomiassistent",
    "controller",
    "redovisningsansvarig",
    "redovisningskonsult",
    "redovisningsekonom",
    "lönekonsult",
    "projektledare",
    "projektchef",
    "marknadschef",
    "marknadsansvarig",
    "marknadskoordinator",
    "kommunikatör",
    "sponsoransvarig",
    "sponsorchef",
    "säljare",
    "säljchef",
    "försäljningschef",
    "key account manager",
    "account manager",
    "sales manager",
    "head of",
    "manager",
    "director",
    "chef",
    "ansvarig",
    "koordinator",
    "assistent",
    "konsult",
    "ordförande",
    "kassör",
    "sekreterare",
    "styrelseledamot",
    "platschef",
    "driftchef",
    "fastighetschef",
    "förvaltare",
)

MOBILE_LABELS: tuple[str, ...] = ("mobil", "mob", "mobile", "cell")
ORG_NUMBER_LABELS: tuple[str, ...] = (
    "org.nr",
    "org nr",
    "orgnr",
    "org.nummer",
    "organisationsnummer",
)

COMPANY_SUFFIXES: tuple[str, ...] = LEGAL_SUFFIXES
