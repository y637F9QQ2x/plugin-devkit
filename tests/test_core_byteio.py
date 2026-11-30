"""ByteReader: known answers, bounds checks and a seeded fuzz run."""

from __future__ import annotations

import random

import pytest
from devkit_helpers import FUZZ_ITERATIONS

from plugin_devkit.core.byteio import ByteReader
from plugin_devkit.core.errors import LimitError, ParseError


def test_integer_reads():
    reader = ByteReader(bytes.fromhex("ff 3412 78563412 1234 12345678"), "test")
    assert reader.u8() == 0xFF
    assert reader.u16le() == 0x1234
    assert reader.u32le() == 0x12345678
    assert reader.u16be() == 0x1234
    assert reader.u32be() == 0x12345678
    assert reader.at_end() and reader.remaining == 0 and reader.size == 13


def test_bounds_and_arguments():
    reader = ByteReader(b"abc", "thing")
    with pytest.raises(ParseError) as info:
        reader.read(4)
    assert info.value.offset == 0 and "thing" in str(info.value)
    for bad in (-1, True, 2.0):
        with pytest.raises(ParseError):
            reader.read(bad)
        with pytest.raises(ParseError):
            reader.peek(bad)
    for bad in (-1, 4, False):
        with pytest.raises(ParseError):
            reader.seek(bad)
    reader.skip(1)
    assert reader.peek(5) == b"bc" and reader.pos == 1
    assert reader.rest() == b"bc" and reader.rest() == b""
    with pytest.raises(TypeError):
        ByteReader("text")  # type: ignore[arg-type]
    assert ByteReader(memoryview(b"xy")).read(2) == b"xy"


def test_read_until():
    reader = ByteReader(b"key value\x00rest", "kv")
    assert reader.read_until(b" ", limit=8) == b"key"
    assert reader.read_until(b"\x00", limit=5) == b"value"
    assert reader.read_until(b"t", limit=10, consume_delimiter=False) == b"res"
    assert reader.read(1) == b"t"
    with pytest.raises(ParseError):
        reader.read_until(b"x", limit=10)
    with pytest.raises(LimitError):
        ByteReader(b"aaaaaaaa;").read_until(b";", limit=3)
    with pytest.raises(ParseError):
        ByteReader(b"a").read_until(b"", limit=3)
    with pytest.raises(ParseError):
        ByteReader(b"a").read_until(b"a", limit=-1)


def test_read_line():
    reader = ByteReader(b"one\ntwo\n\nlast")
    assert [reader.read_line(limit=10) for _ in range(4)] == [b"one", b"two", b"", b"last"]
    with pytest.raises(ParseError):
        reader.read_line(limit=10)
    with pytest.raises(LimitError):
        ByteReader(b"toolong\n").read_line(limit=3)
    with pytest.raises(LimitError):
        ByteReader(b"toolong").read_line(limit=3)
    assert ByteReader(b"abc").read_line(limit=3) == b"abc"


def test_fuzz_only_parse_errors_escape():
    rng = random.Random(42)
    operations = ("u8", "u16le", "u32le", "u16be", "u32be", "read", "peek", "seek", "until", "line", "rest")
    for _ in range(FUZZ_ITERATIONS):
        data = bytes(rng.choice(b"ab \n\x00") for _ in range(rng.randrange(0, 32)))
        reader = ByteReader(data)
        for _ in range(rng.randrange(1, 10)):
            operation = rng.choice(operations)
            try:
                if operation == "read":
                    reader.read(rng.randrange(-2, 40))
                elif operation == "peek":
                    reader.peek(rng.randrange(-1, 40))
                elif operation == "seek":
                    reader.seek(rng.randrange(-3, 40))
                elif operation == "until":
                    reader.read_until(rng.choice([b" ", b"\x00", b"ab"]), limit=rng.randrange(0, 20))
                elif operation == "line":
                    reader.read_line(limit=rng.randrange(0, 20))
                elif operation == "rest":
                    reader.rest()
                else:
                    getattr(reader, operation)()
            except ParseError:
                pass
            assert 0 <= reader.pos <= len(data)
