"""Text helpers: decoding with byte order marks, escaping and line splitting."""

from __future__ import annotations

import random

import pytest
from devkit_helpers import FUZZ_ITERATIONS

from plugin_devkit.core.textutil import (
    decode_text,
    escape_controls,
    has_controls,
    has_surrogates,
    normalize_newlines,
    split_lines,
)


@pytest.mark.parametrize(
    ("data", "text", "encoding", "error"),
    [
        (b"plain", "plain", "utf-8", None),
        (b"\xef\xbb\xbfbom", "bom", "utf-8-sig", None),
        ("h\u00e9".encode("utf-16"), "h\u00e9", "utf-16", None),
        ("h\u00e9".encode("utf-16-be").join([b"\xfe\xff", b""]), "h\u00e9", "utf-16", None),
        ("x".encode("utf-32"), "x", "utf-32", None),
        (b"ok\xffbad", "ok\ufffdbad", "utf-8", 2),
        (b"\xef\xbb\xbfok\xff", "ok\ufffd", "utf-8-sig", 5),
        (b"\xff\xfe\x00", "\ufffd", "utf-16", 2),
        (b"", "", "utf-8", None),
    ],
)
def test_decode_text(data, text, encoding, error):
    decoded = decode_text(data)
    assert (decoded.text, decoded.encoding, decoded.error_offset) == (text, encoding, error)


def test_escape_and_detect_controls():
    assert escape_controls("a\tb\nc\rd\x00e\x7f\u202ef\u2028\ud800") == "a\\tb\\nc\\rd\\x00e\\x7f\\u202ef\\u2028\\ud800"
    assert escape_controls("caf\u00e9 \u4e2d") == "caf\u00e9 \u4e2d"
    assert has_controls("a\tb") and has_controls("\u202e") and not has_controls("plain text")
    assert has_surrogates("\udfff") and not has_surrogates("\U0001f600")


def test_newlines():
    assert normalize_newlines("a\r\nb\rc\n") == "a\nb\nc\n"
    assert split_lines("a\r\nb\rc\nd\u2028e") == ["a", "b", "c", "d\u2028e"]
    assert split_lines("") == [""]


def test_fuzz_decode_text_never_raises():
    rng = random.Random(42)
    prefixes = [b"", b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff", b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"]
    for _ in range(FUZZ_ITERATIONS):
        data = rng.choice(prefixes) + bytes(rng.getrandbits(8) for _ in range(rng.randrange(0, 24)))
        decoded = decode_text(data)
        assert isinstance(decoded.text, str)
        assert decoded.error_offset is None or 0 <= decoded.error_offset <= len(data)
        assert isinstance(escape_controls(decoded.text), str)
