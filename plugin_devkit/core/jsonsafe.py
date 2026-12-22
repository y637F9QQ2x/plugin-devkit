"""Hardened JSON reading and writing for plugin manifests.

:func:`loads` enforces caps on size, nesting depth and integer length before the
standard ``json`` module sees the text, rejects ``NaN``/``Infinity`` (not JSON),
records duplicate object keys, and reports every failure as
:class:`~.errors.ParseError` - never ``RecursionError``, ``MemoryError`` or
``ValueError`` from the integer-digit limit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .errors import LimitError, ParseError
from .textutil import decode_text

__all__ = [
    "MAX_DEPTH",
    "MAX_INT_DIGITS",
    "MAX_MANIFEST_BYTES",
    "ParsedJson",
    "check_depth",
    "dumps",
    "key_lines",
    "loads",
    "trailing_comma_line",
]

MAX_MANIFEST_BYTES = 1 << 20
MAX_DEPTH = 64
MAX_INT_DIGITS = 64
MAX_DUPLICATES = 1000
MAX_POSITIONS = 100_000

_SPECIAL = re.compile(r'[\[\]{}"\\]')
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"?|[{}\[\]:,]|[^\s{}\[\]:,"]+')
_SIMPLE_KEY = re.compile(r"[A-Za-z0-9_\-]{1,64}")


@dataclass(frozen=True)
class ParsedJson:
    """Parsed ``value`` plus what the parser noticed on the way.

    ``duplicate_keys`` lists keys that occurred more than once in one object (the
    last value won), in the order the objects were completed (inner objects
    first), at most :data:`MAX_DUPLICATES` of them; ``duplicate_count`` counts
    every repeated key, also past that cap; ``encoding`` is how bytes input was
    decoded (``utf-8`` or ``utf-8-sig`` when it started with a byte order mark;
    ``text`` for ``str`` input).
    """

    value: Any
    duplicate_keys: tuple[str, ...]
    encoding: str
    duplicate_count: int = 0

    @property
    def had_bom(self) -> bool:
        return self.encoding == "utf-8-sig"


def check_depth(text: str, limit: int = MAX_DEPTH) -> int:
    """Return the maximum array/object nesting depth of ``text``.

    Raises :class:`LimitError` as soon as the depth exceeds ``limit``. Brackets
    inside strings are ignored; the text does not have to be valid JSON.
    """
    depth = 0
    deepest = 0
    in_string = False
    escaped_at = -1
    for match in _SPECIAL.finditer(text):
        position = match.start()
        if position == escaped_at:
            continue
        char = match.group()
        if in_string:
            if char == "\\":
                escaped_at = position + 1
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > limit:
                raise LimitError(f"JSON nests deeper than {limit} levels", offset=position)
            deepest = max(deepest, depth)
        elif char in "]}":
            depth = max(0, depth - 1)
    return deepest


def _reject_constant(name: str) -> Any:
    raise ParseError(f"{name} is not valid JSON")


def _parse_float(text: str) -> float:
    value = float(text)
    if value in (float("inf"), float("-inf")):
        raise ParseError(f"the number {text[:40]} is out of range")
    return value


def _make_int_parser(max_digits: int) -> Any:
    def parse_int(text: str) -> int:
        digits = len(text) - (1 if text.startswith("-") else 0)
        if digits > max_digits:
            raise LimitError(f"integer with {digits} digits exceeds the {max_digits}-digit limit")
        return int(text)

    return parse_int


def loads(
    data: str | bytes | bytearray,
    *,
    max_chars: int = MAX_MANIFEST_BYTES,
    max_depth: int = MAX_DEPTH,
    max_int_digits: int = MAX_INT_DIGITS,
) -> ParsedJson:
    """Parse JSON text or UTF-8 bytes under hard caps; :class:`ParseError` on failure."""
    encoding = "text"
    if isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
        if len(raw) > max_chars:
            raise LimitError(f"JSON is larger than {max_chars} bytes")
        decoded = decode_text(raw)
        if decoded.encoding not in ("utf-8", "utf-8-sig"):
            raise ParseError(f"JSON must be UTF-8, not {decoded.encoding.upper()}", offset=0)
        if decoded.error_offset is not None:
            raise ParseError(
                f"JSON is not valid UTF-8 (byte {decoded.error_offset})", offset=decoded.error_offset
            )
        text = decoded.text
        encoding = decoded.encoding
    elif isinstance(data, str):
        text = str.__str__(data)
        if len(text) > max_chars:
            raise LimitError(f"JSON is longer than {max_chars} characters")
        if text.startswith("\ufeff"):
            text = text[1:]
            encoding = "utf-8-sig"
    else:
        raise ParseError("JSON input must be str or bytes")

    check_depth(text, max_depth)
    duplicates: list[str] = []
    counted = [0]  # every repeated key, also past MAX_DUPLICATES

    def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                counted[0] += 1
                if len(duplicates) < MAX_DUPLICATES:
                    duplicates.append(key)
            result[key] = value
        return result

    try:
        value = json.loads(
            text,
            object_pairs_hook=object_pairs,
            parse_constant=_reject_constant,
            parse_float=_parse_float,
            parse_int=_make_int_parser(max_int_digits),
        )
    except ParseError:
        raise
    except json.JSONDecodeError as exc:
        raise ParseError(
            f"invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})", offset=exc.pos, line=exc.lineno
        ) from None
    except RecursionError:
        raise LimitError("JSON nests too deeply") from None
    except (ValueError, OverflowError, MemoryError) as exc:
        raise ParseError(f"invalid JSON: {type(exc).__name__}") from None
    return ParsedJson(value, tuple(duplicates), encoding, counted[0])


def dumps(value: Any) -> str:
    """Canonical manifest text: 2-space indent, UTF-8 characters kept, final newline."""
    return json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def _tokens(text: str) -> Any:
    """``(token, line)`` for every JSON token; tolerant of invalid JSON."""
    line = 1
    last = 0
    for match in _TOKEN.finditer(text):
        line += text.count("\n", last, match.start())
        last = match.start()
        yield match.group(), line


def trailing_comma_line(text: str) -> int | None:
    """The line of the first ``,`` directly followed by ``}`` or ``]`` (outside strings), if any."""
    previous: tuple[str, int] | None = None
    for token, line in _tokens(str.__str__(text)):
        if token in ("}", "]") and previous is not None and previous[0] == ",":
            return previous[1]
        previous = (token, line)
    return None


def key_lines(text: str) -> dict[str, int]:
    """The 1-based line of every value in a JSON document, keyed by its path.

    Paths match the linter's field names: ``name``, ``license.text``,
    ``type[0]``. An object member maps to the line of its key, an array item to
    the line where the item starts; keys that are not simple identifiers end the
    path (their members are not listed). The first occurrence of a path wins.
    Intended for text that :func:`loads` accepted; never raises.
    """
    lines: dict[str, int] = {}
    # Each frame: [kind, path, index, expecting_key, pending_key]
    stack: list[list[Any]] = []
    for token, line in _tokens(str.__str__(text)):
        if len(lines) >= MAX_POSITIONS or len(stack) > MAX_DEPTH + 1:
            break
        frame = stack[-1] if stack else None
        if token in ("}", "]"):
            if stack:
                stack.pop()
            continue
        if token == ":":
            if frame is not None and frame[0] == "object":
                frame[3] = False
            continue
        if token == ",":
            if frame is not None:
                if frame[0] == "object":
                    frame[3] = True
                else:
                    frame[2] += 1
            continue
        # a key or the start of a value
        path: str | None = None
        if frame is not None and frame[0] == "object":
            if frame[3]:
                key = None
                if token.startswith('"') and len(token) >= 2:
                    try:
                        key = json.loads(token)
                    except ValueError:
                        key = None
                if frame[1] is not None and isinstance(key, str) and _SIMPLE_KEY.fullmatch(key):
                    frame[4] = f"{frame[1]}.{key}" if frame[1] else key
                    lines.setdefault(frame[4], line)
                else:
                    frame[4] = None
                continue
            path = frame[4]
        elif frame is not None:
            path = f"{frame[1]}[{frame[2]}]" if frame[1] is not None else None
            if path is not None:
                lines.setdefault(path, line)
        else:
            path = ""
        if token in ("{", "["):
            stack.append(["object" if token == "{" else "array", path, 0, True, None])
    return lines
