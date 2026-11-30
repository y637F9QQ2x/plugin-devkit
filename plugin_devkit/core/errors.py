"""Exceptions the core raises on purpose.

Every parser in the core reports malformed input with :class:`ParseError` (or its
subclass :class:`LimitError` when a hard cap is hit); it never lets ``IndexError``,
``struct.error``, ``RecursionError`` or ``MemoryError`` escape.
"""

from __future__ import annotations

from typing import Iterable

__all__ = [
    "DevkitError",
    "LimitError",
    "ParseError",
    "ScaffoldError",
    "UnsafePathError",
    "WriteRefusedError",
]


class DevkitError(Exception):
    """Base class of every error raised on purpose by the core."""


class ParseError(DevkitError, ValueError):
    """Malformed input.

    ``offset`` (in bytes or characters, depending on the parser) and ``line``
    (1-based) locate the problem when they are known.
    """

    def __init__(self, message: str, *, offset: int | None = None, line: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.offset = offset
        self.line = line


class LimitError(ParseError):
    """The input exceeded a hard cap on size, count or nesting depth."""


class ScaffoldError(DevkitError, ValueError):
    """The scaffold inputs are invalid; ``problems`` lists every reason."""

    def __init__(self, problems: Iterable[str]) -> None:
        self.problems: tuple[str, ...] = tuple(problems) or ("invalid scaffold input",)
        super().__init__("; ".join(self.problems))


class UnsafePathError(DevkitError, ValueError):
    """A relative output path is not portable or would escape its root directory."""


class WriteRefusedError(DevkitError):
    """Writing would overwrite files that already exist."""

    def __init__(self, paths: Iterable[str]) -> None:
        self.paths: tuple[str, ...] = tuple(paths)
        shown = ", ".join(self.paths[:10])
        more = f" and {len(self.paths) - 10} more" if len(self.paths) > 10 else ""
        super().__init__(f"refusing to overwrite existing files: {shown}{more}")
