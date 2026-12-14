"""The signature parser's word-list patterns (#388): one cached pattern per list answers
exactly as a search per word did, for every word of every list, at word boundaries, inside
longer words and next to å, ä and ö."""

import re

import pytest

from crm.quick_add import wordlists as words
from crm.quick_add.signature import _company_suffix, _has_word, word_pattern

LISTS = {
    name: value
    for name, value in vars(words).items()
    if name.isupper() and isinstance(value, tuple) and all(isinstance(v, str) for v in value)
}


def one_by_one(text: str, candidates: tuple[str, ...]) -> bool:
    """The search before #388: a pattern per word."""
    return any(re.search(rf"(?<![\wåäö]){re.escape(w)}(?![\wåäö])", text) for w in candidates)


def company_suffix_one_by_one(part: str) -> bool:
    for suffix in words.COMPANY_SUFFIXES:
        if suffix.startswith("("):
            if suffix.lower() in part.lower():
                return True
        elif re.search(rf"(?<![\wåäö]){re.escape(suffix)}(?![\wåäö])", part):
            return True
    return False


def surroundings(word: str) -> list[str]:
    """`word` alone, between separators, glued to letters (å, ä, ö too) and digits, in
    another case, and cut short."""
    return [
        word,
        f"Anna Berg | {word} | Exempel",
        f"{word},",
        f"({word})",
        f"x{word}",
        f"{word}x",
        f"å{word}",
        f"{word}ö",
        f"1{word}2",
        f"{word.upper()} och {word.lower()}",
        word.title(),
        word[:-1],
        f"{word} {word}",
    ]


def test_there_are_word_lists_to_check() -> None:
    assert {"TITLE_WORDS", "MOBILE_LABELS", "ORG_NUMBER_LABELS", "COMPANY_SUFFIXES"} <= set(LISTS)


@pytest.mark.parametrize("name", sorted(LISTS))
def test_the_cached_pattern_answers_like_a_search_per_word(name: str) -> None:
    candidates = LISTS[name]
    texts = [t for word in candidates for t in surroundings(word)]
    # Every other list's words too: near misses of this list.
    texts += [w for other in LISTS.values() for w in other]
    for text in texts:
        low = f" {text.lower()} "
        assert (word_pattern(candidates).search(low) is not None) == one_by_one(low, candidates)
        assert _has_word(text, candidates) == one_by_one(low, candidates), text


def test_company_suffixes_answer_as_before() -> None:
    texts = [t for suffix in words.COMPANY_SUFFIXES for t in surroundings(suffix)]
    texts += ["Exempelbygg AB", "Exempel Bygg Aktiebolag (publ)", "Abba Åkesson", "ab", "Labb"]
    for text in texts:
        assert _company_suffix(text) == company_suffix_one_by_one(text), text


def test_one_pattern_per_list() -> None:
    assert word_pattern(words.TITLE_WORDS) is word_pattern(words.TITLE_WORDS)
