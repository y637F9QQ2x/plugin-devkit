"""Hardened JSON: caps, encodings, duplicate keys, round trips and fuzzing."""

from __future__ import annotations

import json
import random

import pytest
from devkit_helpers import FUZZ_ITERATIONS, mutate_bytes, valid_manifest

from plugin_devkit.core.errors import LimitError, ParseError
from plugin_devkit.core.jsonsafe import MAX_DEPTH, check_depth, dumps, loads


def test_loads_text_and_bytes():
    assert loads('{"a": [1, 2.5, "x", null, true]}').value == {"a": [1, 2.5, "x", None, True]}
    parsed = loads(b'{"a": 1}')
    assert parsed.value == {"a": 1} and parsed.encoding == "utf-8" and not parsed.had_bom
    assert parsed.duplicate_keys == ()


def test_byte_order_marks():
    parsed = loads(b'\xef\xbb\xbf{"a": 1}')
    assert parsed.value == {"a": 1} and parsed.had_bom
    assert loads('\ufeff{"a": 1}').had_bom
    with pytest.raises(ParseError, match="UTF-16"):
        loads('{"a": 1}'.encode("utf-16"))
    with pytest.raises(ParseError, match="not valid UTF-8"):
        loads(b'{"a": "\xff"}')


def test_duplicate_keys_are_reported_last_value_wins():
    parsed = loads('{"name": "a", "name": "b", "x": {"k": 1, "k": 2}}')
    assert parsed.value == {"name": "b", "x": {"k": 2}}
    assert parsed.duplicate_keys == ("k", "name")  # inner objects finish first
    assert parsed.duplicate_count == 2


def test_duplicate_keys_are_counted_past_the_cap(monkeypatch):
    from plugin_devkit.core import jsonsafe

    monkeypatch.setattr(jsonsafe, "MAX_DUPLICATES", 3)
    parsed = loads("{" + ", ".join(f'"k{n}": 1, "k{n}": 2' for n in range(10)) + "}")
    assert len(parsed.duplicate_keys) == 3 and parsed.duplicate_count == 10


@pytest.mark.parametrize("text", ["NaN", "[Infinity]", '{"a": -Infinity}'])
def test_non_json_constants_are_rejected(text):
    with pytest.raises(ParseError, match="not valid JSON"):
        loads(text)


@pytest.mark.parametrize("text", ["1e999", "[-1e400]"])
def test_numbers_that_overflow_are_rejected(text):
    with pytest.raises(ParseError, match="out of range"):
        loads(text)


def test_caps():
    deep = "[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1)
    with pytest.raises(LimitError):
        loads(deep)
    assert loads("[" * MAX_DEPTH + "]" * MAX_DEPTH).value is not None
    with pytest.raises(LimitError):
        loads("[" * 200_000)  # would be a RecursionError inside json
    with pytest.raises(LimitError):
        loads("1" * 65)
    assert loads("-" + "9" * 64).value == -int("9" * 64)
    with pytest.raises(LimitError):
        loads('"' + "x" * 100 + '"', max_chars=50)
    with pytest.raises(LimitError):
        loads(b"[" + b"1," * 100 + b"1]", max_chars=50)
    with pytest.raises(ParseError):
        loads(12)  # type: ignore[arg-type]


def test_brackets_inside_strings_do_not_count():
    text = json.dumps({"s": "[[[[{{{{\\\"" * 100})
    assert check_depth(text, 2) == 1
    assert check_depth('["a\\\\", [1]]') == 2
    assert check_depth("]]]") == 0


def test_errors_carry_line_numbers():
    with pytest.raises(ParseError) as info:
        loads('{\n  "a": 1,\n  "b": \n}')
    assert info.value.line == 4 and "line 4" in str(info.value)


def test_dumps_round_trip():
    manifest = valid_manifest()
    manifest["name"] = "J\u00fcrgen's \u4e2d tool"
    text = dumps(manifest)
    assert text.endswith("}\n") and "\u4e2d" in text
    assert loads(text).value == manifest
    assert loads(text.encode("utf-8")).value == manifest
    with pytest.raises(ValueError):
        dumps({"x": float("nan")})


def test_fuzz_loads_only_raises_parse_error():
    rng = random.Random(42)
    seed = dumps(valid_manifest()).encode("utf-8")
    alphabet = b'{}[]",:0123456789-.eE truefalsnul\\\xef\xbb\xbf\xff'
    for iteration in range(FUZZ_ITERATIONS):
        if iteration % 2:
            data = mutate_bytes(rng, seed, edits=8)
        else:
            data = bytes(rng.choice(alphabet) for _ in range(rng.randrange(0, 60)))
        try:
            parsed = loads(data)
        except ParseError:
            continue
        assert loads(dumps(parsed.value)).value == parsed.value
