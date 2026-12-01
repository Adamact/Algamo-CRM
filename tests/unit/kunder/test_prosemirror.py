"""Note body sanitizing (#40): the allowlist, link schemes, text extraction."""

import pytest

from crm.kunder.prosemirror import MAX_DEPTH, InvalidBody, extract_text, first_line, sanitize


def text(value: str, *marks: dict) -> dict:
    node: dict = {"type": "text", "text": value}
    if marks:
        node["marks"] = list(marks)
    return node


def test_allowed_structure_survives_and_text_is_extracted() -> None:
    body = {
        "type": "doc",
        "content": [
            {"type": "heading", "attrs": {"level": 2}, "content": [text("Möte")]},
            {"type": "paragraph", "content": [text("Fet", {"type": "bold"}), text(" och vanlig")]},
            {
                "type": "bulletList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [{"type": "paragraph", "content": [text("Ett")]}],
                    }
                ],
            },
        ],
    }

    clean = sanitize(body)

    assert clean == body
    assert extract_text(clean) == "Möte\nFet och vanlig\n- Ett"
    assert first_line(extract_text(clean)) == "Möte"


def test_scripts_images_and_javascript_links_are_stripped() -> None:
    body = {
        "type": "doc",
        "content": [
            {"type": "script", "content": [text("alert(1)")]},
            {"type": "image", "attrs": {"src": "x", "onerror": "alert(1)"}},
            {
                "type": "paragraph",
                "attrs": {"onclick": "alert(1)"},
                "content": [
                    text("klicka", {"type": "link", "attrs": {"href": "javascript:alert(1)"}}),
                    text(" här", {"type": "link", "attrs": {"href": "https://exempel.test"}}),
                    text(" mejl", {"type": "link", "attrs": {"href": "mailto:a@exempel.test"}}),
                    text(" kod", {"type": "code"}),
                ],
            },
        ],
    }

    clean = sanitize(body)

    flat = str(clean)
    assert "script" not in flat and "image" not in flat and "onerror" not in flat
    assert "javascript" not in flat and "onclick" not in flat and "'code'" not in flat
    paragraph = clean["content"][-1]
    assert paragraph["content"][0] == {"type": "text", "text": "klicka"}
    assert paragraph["content"][1]["marks"] == [
        {
            "type": "link",
            "attrs": {
                "href": "https://exempel.test",
                "rel": "noopener noreferrer",
                "target": "_blank",
            },
        }
    ]
    assert paragraph["content"][2]["marks"][0]["attrs"]["href"] == "mailto:a@exempel.test"
    # The text of a dropped node is kept as a paragraph.
    assert clean["content"][0] == {"type": "paragraph", "content": [text("alert(1)")]}


def test_headings_are_capped_and_garbage_becomes_an_empty_doc() -> None:
    clean = sanitize({"type": "doc", "content": [{"type": "heading", "attrs": {"level": 6}}]})
    assert clean["content"][0]["attrs"] == {"level": 2}
    assert sanitize({"type": "doc"}) == {"type": "doc", "content": [{"type": "paragraph"}]}
    assert first_line("x" * 200).endswith("…")


def test_note_autosaves_merge_within_ten_minutes_and_split_after() -> None:
    """#40 relies on #22's merge: five autosaves are one row, 15 minutes later is another."""
    import uuid
    from datetime import UTC, datetime, timedelta

    from crm.timeline.merge import RawEvent, merge_events

    user = uuid.uuid4()
    start = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

    def save(minutes: int, tx: int) -> RawEvent:
        return RawEvent(
            id=uuid.uuid4(),
            occurred_at=start + timedelta(minutes=minutes),
            action="updated",
            field="body_text",
            old_value=f"v{tx - 1}",
            new_value=f"v{tx}",
            actor_type="user",
            actor_user_id=user,
            source="ui",
            tx_id=tx,
        )

    rows = [save(m, i + 1) for i, m in enumerate([0, 1, 2, 3, 4])] + [save(19, 6)]
    groups = merge_events(sorted(rows, key=lambda r: r.occurred_at, reverse=True))

    assert [len(g.event_ids) for g in groups] == [1, 5]


def nested(levels: int) -> dict:
    """A document whose content is `levels` unknown nodes inside each other."""
    node: dict = text("djupt")
    for _ in range(levels):
        node = {"type": "okand", "content": [node]}
    return {"type": "doc", "content": [node]}


def test_nesting_up_to_the_cap_is_sanitized() -> None:
    doc = sanitize(nested(MAX_DEPTH - 1))

    assert extract_text(doc) == "djupt"


@pytest.mark.parametrize("levels", [MAX_DEPTH + 1, 5_000])
def test_too_deep_nesting_is_an_invalid_body_not_a_recursion_error(levels: int) -> None:
    with pytest.raises(InvalidBody):
        sanitize(nested(levels))


def test_content_that_is_not_a_list_is_ignored() -> None:
    doc = sanitize({"type": "doc", "content": {"type": "paragraph"}})

    assert doc == {"type": "doc", "content": [{"type": "paragraph"}]}
