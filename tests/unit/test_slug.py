import pytest

from crm.tenant.slug import RESERVED, InvalidSlug, _base, slugify, validate_slug


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Älgamo Software AB", "algamo-software-ab"),
        ("Örebro Bygg & Mark", "orebro-bygg-mark"),
        ("Åre Skidklubb", "are-skidklubb"),
        ("Bjørn & Søn ApS", "bjorn-son-aps"),
        ("Æblegård", "aeblegard"),
        ("Straße 9", "strasse-9"),
        ("  --Exempel  Förening!!  ", "exempel-forening"),
        ("Café Ñandú", "cafe-nandu"),
        ("ＡＢＣ Ｔｅｓｔ", "abc-test"),  # noqa: RUF001 - full-width letters
    ],
)
def test_slugify(name: str, slug: str) -> None:
    assert slugify(name) == slug


def test_slugify_caps_length_without_trailing_hyphen() -> None:
    slug = slugify("Ett mycket långt föreningsnamn som aldrig verkar ta slut alls")

    assert len(slug) <= 40
    assert not slug.endswith("-")


@pytest.mark.parametrize("slug", ["abc", "algamo-software-ab", "a1b", "x" * 40, "a-b"])
def test_valid_slugs(slug: str) -> None:
    validate_slug(slug)


@pytest.mark.parametrize(
    "slug",
    [
        "ab",
        "",
        "Algamo",
        "älgamo",
        "åre",
        "-algamo",
        "algamo-",
        "x" * 41,
        "alg amo",
        "alg_amo",
    ],
)
def test_invalid_slugs(slug: str) -> None:
    with pytest.raises(InvalidSlug) as error:
        validate_slug(slug)

    assert error.value.code == "slug_invalid"


@pytest.mark.parametrize("slug", sorted(RESERVED - {"ny", "api", "new"}))
def test_reserved_slugs(slug: str) -> None:
    with pytest.raises(InvalidSlug) as error:
        validate_slug(slug)

    assert error.value.code == "slug_reserved"


@pytest.mark.parametrize("slug", ["ny", "api", "new"])
def test_short_reserved_words_are_refused_too(slug: str) -> None:
    with pytest.raises(InvalidSlug):
        validate_slug(slug)


@pytest.mark.parametrize(
    ("name", "base"),
    [("AB", "ab-org"), ("!!!", "org"), ("Admin", "admin-org"), ("Login", "login-org")],
)
def test_base_is_always_valid(name: str, base: str) -> None:
    assert _base(name) == base
    validate_slug(base)
