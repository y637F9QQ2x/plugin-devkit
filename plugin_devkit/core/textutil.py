"""Text helpers: decoding files, normalising newlines and escaping untrusted text."""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType

__all__ = [
    "BIDI_RE",
    "CONTROL_RE",
    "Decoded",
    "SURROGATE_RE",
    "decode_text",
    "escape_controls",
    "has_controls",
    "has_surrogates",
    "normalize_newlines",
    "split_lines",
]

CONTROL_RE = re.compile("[\x00-\x1f\x7f-\x9f]")
"""C0 controls (including tab and newline), DEL and C1 controls."""

BIDI_RE = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
"""Bidirectional formatting characters that can make text display misleadingly."""

SURROGATE_RE = re.compile("[\ud800-\udfff]")
"""Unpaired UTF-16 surrogates: valid in JSON escapes, but not encodable as UTF-8."""

_ESCAPED = re.compile(
    "[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff]"
)
_NAMED = MappingProxyType({"\n": "\\n", "\r": "\\r", "\t": "\\t"})
_NEWLINES = re.compile("\r\n|\r|\n")

_BOMS = (
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
)


def _escape_char(match: re.Match[str]) -> str:
    char = match.group()
    if char in _NAMED:
        return _NAMED[char]
    code = ord(char)
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


def escape_controls(text: str) -> str:
    """Replace control, invisible, bidi and surrogate characters with escapes."""
    return _ESCAPED.sub(_escape_char, text)


def has_controls(text: str) -> bool:
    """True if ``text`` contains control characters or bidi formatting characters."""
    return CONTROL_RE.search(text) is not None or BIDI_RE.search(text) is not None


def has_surrogates(text: str) -> bool:
    return SURROGATE_RE.search(text) is not None


def normalize_newlines(text: str) -> str:
    """Convert CRLF and CR line endings to LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def split_lines(text: str) -> list[str]:
    """Split on LF, CRLF and CR only (``str.splitlines`` also splits on U+2028 and others)."""
    return _NEWLINES.split(text)


@dataclass(frozen=True)
class Decoded:
    """The result of :func:`decode_text`.

    ``encoding`` is ``utf-8``, ``utf-8-sig`` (UTF-8 with a byte order mark),
    ``utf-16`` or ``utf-32``. ``error_offset`` is the byte offset of the first
    undecodable byte (those bytes become U+FFFD), or ``None``.
    """

    text: str
    encoding: str
    error_offset: int | None


def decode_text(data: bytes) -> Decoded:
    """Decode file contents, preferring UTF-8 and never raising."""
    raw = bytes(data)
    for bom, encoding in _BOMS:
        if raw.startswith(bom):
            body = raw[len(bom) :]
            codec = "utf-8" if encoding == "utf-8-sig" else encoding
            if encoding != "utf-8-sig":
                # Decode with the BOM so the codec picks the right byte order.
                body = raw
            try:
                return Decoded(body.decode(codec), encoding, None)
            except UnicodeDecodeError as exc:
                offset = exc.start + (len(bom) if encoding == "utf-8-sig" else 0)
                return Decoded(body.decode(codec, "replace"), encoding, offset)
    try:
        return Decoded(raw.decode("utf-8"), "utf-8", None)
    except UnicodeDecodeError as exc:
        return Decoded(raw.decode("utf-8", "replace"), "utf-8", exc.start)
