"""The template renderer (#72): the only implementation (the frontend calls the preview
endpoint). Pure: resolvers read already loaded `TemplateValues`, nothing does I/O.

    rendered = render_template(subject, body, values)
    rendered.subject, rendered.body_text, rendered.body_html, rendered.missing

HTML escapes every value and the template text, turns blank-line-separated paragraphs
into `<p>`, single newlines into `<br>` and links `https://` URLs. `text_to_html` is the
same conversion for bodies the user edited (#74).
"""

import html
import re
from dataclasses import dataclass, field

from crm.mail.templates.variables import TemplateValues, suggest, variables

# {{ and }} are literal braces; { key | fallback } is a variable.
_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]*)\}")
_URL = re.compile(r"https://[^\s<>\"']+")
_TRAILING = ".,;:!?)"


@dataclass(frozen=True)
class UnknownVariable:
    key: str
    suggestion: str | None
    # Where in the subject or body: "subject" | "body", and the offset of the `{`.
    part: str
    position: int


@dataclass(frozen=True)
class Rendered:
    subject: str
    body_text: str
    body_html: str
    missing: tuple[str, ...] = ()
    unknown: tuple[UnknownVariable, ...] = field(default=())


def find_unknown(text: str, part: str) -> list[UnknownVariable]:
    known = variables()
    found = []
    for match in _TOKEN.finditer(text):
        inner = match.group(1)
        if inner is None:
            continue
        key = inner.split("|", 1)[0].strip()
        if key not in known:
            found.append(UnknownVariable(key, suggest(key), part, match.start()))
    return found


def _render(text: str, values: TemplateValues, missing: list[str]) -> str:
    known = variables()

    def substitute(match: re.Match[str]) -> str:
        piece = match.group(0)
        if piece == "{{":
            return "{"
        if piece == "}}":
            return "}"
        key, _, fallback = match.group(1).partition("|")
        key = key.strip()
        variable = known.get(key)
        value = variable.resolve(values) if variable else None
        if value is None:
            if key not in missing:
                missing.append(key)
            return fallback.strip()
        return value

    return _TOKEN.sub(substitute, text)


def _link(escaped: str) -> str:
    def anchor(match: re.Match[str]) -> str:
        url = match.group(0)
        tail = ""
        while url and url[-1] in _TRAILING:
            tail = url[-1] + tail
            url = url[:-1]
        return f'<a href="{url}">{url}</a>{tail}'

    return _URL.sub(anchor, escaped)


def text_to_html(text: str) -> str:
    """Plain text to safe HTML: escaped, paragraphs, line breaks, https links."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    paragraphs = [p for p in re.split(r"\n\s*\n", normalized) if p.strip()]
    return "".join(
        "<p>" + "<br>".join(_link(html.escape(line)) for line in p.split("\n")) + "</p>"
        for p in paragraphs
    )


def render_template(subject: str, body: str, values: TemplateValues) -> Rendered:
    missing: list[str] = []
    unknown = (*find_unknown(subject, "subject"), *find_unknown(body, "body"))
    rendered_subject = " ".join(_render(subject, values, missing).split())
    body_text = _render(body, values, missing)
    return Rendered(
        subject=rendered_subject,
        body_text=body_text,
        body_html=text_to_html(body_text),
        missing=tuple(missing),
        unknown=tuple(unknown),
    )
