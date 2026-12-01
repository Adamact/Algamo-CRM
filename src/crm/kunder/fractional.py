"""Fractional-index keys (#37): an order that never needs renumbering.

`key_between(a, b)` returns a key that sorts strictly between `a` and `b` (either may be
None for "the start" / "the end"). Keys are compared byte by byte (`collate "C"` in
Postgres). A port of the CC0 `fractional-indexing` algorithm (David Greenspan): a
variable-length integer head (`a0`, `a1`, … `Zz`, `b00`) keeps keys short when items are
appended or prepended, and a base-62 fraction allows endless inserts in between.

The kanban (#45) moves a deal between two neighbours; the server computes the key, so
clients only send the neighbours.
"""

DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_SMALLEST_INTEGER = "A" + DIGITS[0] * 26


class InvalidKey(ValueError):
    pass


def _midpoint(a: str, b: str | None) -> str:
    zero = DIGITS[0]
    if b is not None and a >= b:
        raise InvalidKey(f"{a!r} >= {b!r}")
    if a.endswith(zero) or (b and b.endswith(zero)):
        raise InvalidKey("trailing zero")
    if b:
        n = 0
        while (a[n] if n < len(a) else zero) == b[n]:
            n += 1
        if n > 0:
            return b[:n] + _midpoint(a[n:], b[n:])
    low = DIGITS.index(a[0]) if a else 0
    high = DIGITS.index(b[0]) if b is not None else len(DIGITS)
    if high - low > 1:
        return DIGITS[(low + high + 1) // 2]
    if b and len(b) > 1:
        return b[0]
    return DIGITS[low] + _midpoint(a[1:], None)


def _integer_length(head: str) -> int:
    if "a" <= head <= "z":
        return ord(head) - ord("a") + 2
    if "A" <= head <= "Z":
        return ord("Z") - ord(head) + 2
    raise InvalidKey(f"invalid head {head!r}")


def _integer_part(key: str) -> str:
    length = _integer_length(key[0])
    if length > len(key):
        raise InvalidKey(key)
    return key[:length]


def _validate(key: str) -> None:
    if not key or any(c not in DIGITS for c in key) or key == _SMALLEST_INTEGER:
        raise InvalidKey(key)
    integer = _integer_part(key)
    if key[len(integer) :].endswith(DIGITS[0]):
        raise InvalidKey(key)


def _increment(x: str) -> str | None:
    head, digits = x[0], list(x[1:])
    for i in reversed(range(len(digits))):
        d = DIGITS.index(digits[i]) + 1
        if d == len(DIGITS):
            digits[i] = DIGITS[0]
        else:
            digits[i] = DIGITS[d]
            return head + "".join(digits)
    if head == "Z":
        return "a" + DIGITS[0]
    if head == "z":
        return None
    new_head = chr(ord(head) + 1)
    if new_head > "a":
        digits.append(DIGITS[0])
    else:
        digits.pop()
    return new_head + "".join(digits)


def _decrement(x: str) -> str | None:
    head, digits = x[0], list(x[1:])
    for i in reversed(range(len(digits))):
        d = DIGITS.index(digits[i]) - 1
        if d == -1:
            digits[i] = DIGITS[-1]
        else:
            digits[i] = DIGITS[d]
            return head + "".join(digits)
    if head == "a":
        return "Z" + DIGITS[-1]
    if head == "A":
        return None
    new_head = chr(ord(head) - 1)
    if new_head < "Z":
        digits.append(DIGITS[-1])
    else:
        digits.pop()
    return new_head + "".join(digits)


def key_between(a: str | None, b: str | None) -> str:
    if a is not None:
        _validate(a)
    if b is not None:
        _validate(b)
    if a is not None and b is not None and a >= b:
        raise InvalidKey(f"{a!r} is not before {b!r}")
    if a is None:
        if b is None:
            return "a" + DIGITS[0]
        ib = _integer_part(b)
        fb = b[len(ib) :]
        if ib == _SMALLEST_INTEGER:
            return ib + _midpoint("", fb)
        if ib < b:
            return ib
        lower = _decrement(ib)
        if lower is None:
            raise InvalidKey("cannot go lower")
        return lower
    ia = _integer_part(a)
    fa = a[len(ia) :]
    if b is None:
        higher = _increment(ia)
        return ia + _midpoint(fa, None) if higher is None else higher
    ib = _integer_part(b)
    fb = b[len(ib) :]
    if ia == ib:
        return ia + _midpoint(fa, fb)
    higher = _increment(ia)
    if higher is None:
        raise InvalidKey("cannot go higher")
    if higher < b:
        return higher
    return ia + _midpoint(fa, None)
