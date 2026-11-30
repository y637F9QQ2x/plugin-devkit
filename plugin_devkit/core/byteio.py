"""Bounds-checked sequential reads over bytes.

Every read either returns exactly what was asked for or raises
:class:`~.errors.ParseError` carrying the offset; nothing here can raise
``IndexError`` or ``struct.error``.
"""

from __future__ import annotations

import struct

from .errors import LimitError, ParseError

__all__ = ["ByteReader"]

_U16LE = struct.Struct("<H")
_U32LE = struct.Struct("<I")
_U16BE = struct.Struct(">H")
_U32BE = struct.Struct(">I")


class ByteReader:
    """Sequential reader over an immutable copy of ``data``.

    ``what`` names the input in error messages (for example ``"packed-refs"``).
    """

    __slots__ = ("_data", "_pos", "_what")

    def __init__(self, data: bytes | bytearray | memoryview, what: str = "input") -> None:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("ByteReader needs bytes, bytearray or memoryview")
        self._data = bytes(data)
        self._pos = 0
        self._what = what

    # -- state ---------------------------------------------------------------

    @property
    def pos(self) -> int:
        return self._pos

    @property
    def size(self) -> int:
        return len(self._data)

    @property
    def remaining(self) -> int:
        return len(self._data) - self._pos

    def at_end(self) -> bool:
        return self._pos >= len(self._data)

    def _fail(self, message: str, offset: int | None = None) -> ParseError:
        where = self._pos if offset is None else offset
        return ParseError(f"{self._what}: {message} at offset {where}", offset=where)

    def seek(self, pos: int) -> None:
        if type(pos) is not int or not 0 <= pos <= len(self._data):
            raise self._fail(f"cannot seek to {pos!r}")
        self._pos = pos

    def skip(self, count: int) -> None:
        self.read(count)

    # -- raw reads -------------------------------------------------------------

    def read(self, count: int) -> bytes:
        if type(count) is not int or count < 0:
            raise self._fail(f"invalid read length {count!r}")
        if count > self.remaining:
            raise self._fail(f"needs {count} bytes but only {self.remaining} remain")
        start = self._pos
        self._pos += count
        return self._data[start : self._pos]

    def peek(self, count: int = 1) -> bytes:
        """Up to ``count`` bytes from the current position, without consuming them."""
        if type(count) is not int or count < 0:
            raise self._fail(f"invalid peek length {count!r}")
        return self._data[self._pos : self._pos + count]

    def rest(self) -> bytes:
        """Everything that is left (possibly ``b""``)."""
        start = self._pos
        self._pos = len(self._data)
        return self._data[start:]

    def u8(self) -> int:
        return self.read(1)[0]

    def u16le(self) -> int:
        return int(_U16LE.unpack(self.read(2))[0])

    def u32le(self) -> int:
        return int(_U32LE.unpack(self.read(4))[0])

    def u16be(self) -> int:
        return int(_U16BE.unpack(self.read(2))[0])

    def u32be(self) -> int:
        return int(_U32BE.unpack(self.read(4))[0])

    # -- delimited reads ---------------------------------------------------------

    def read_until(self, delimiter: bytes, *, limit: int, consume_delimiter: bool = True) -> bytes:
        """Bytes up to (not including) ``delimiter``; at most ``limit`` bytes before it.

        Raises :class:`ParseError` if the delimiter is missing and
        :class:`LimitError` if it is further away than ``limit``.
        """
        if not delimiter:
            raise self._fail("empty delimiter")
        if type(limit) is not int or limit < 0:
            raise self._fail(f"invalid limit {limit!r}")
        window_end = min(len(self._data), self._pos + limit + len(delimiter))
        index = self._data.find(delimiter, self._pos, window_end)
        if index < 0:
            if window_end < len(self._data):
                raise LimitError(
                    f"{self._what}: no {delimiter!r} within {limit} bytes at offset {self._pos}",
                    offset=self._pos,
                )
            raise self._fail(f"missing {delimiter!r}")
        value = self._data[self._pos : index]
        self._pos = index + (len(delimiter) if consume_delimiter else 0)
        return value

    def read_line(self, *, limit: int) -> bytes:
        """One line without its ``\\n`` (or the rest of the input if it has no newline).

        Raises :class:`LimitError` for lines longer than ``limit`` bytes and
        :class:`ParseError` at the end of the input.
        """
        if self.at_end():
            raise self._fail("no more lines")
        index = self._data.find(b"\n", self._pos, min(len(self._data), self._pos + limit + 1))
        if index < 0:
            if len(self._data) - self._pos > limit:
                raise LimitError(f"{self._what}: line longer than {limit} bytes at offset {self._pos}", offset=self._pos)
            return self.rest()
        line = self._data[self._pos : index]
        self._pos = index + 1
        return line
