"""Safe handling of untrusted, JSON-like values.

:func:`to_plain` copies an arbitrary object graph into plain ``dict``/``list``/
``str``/``int``/``float``/``bool``/``None`` values (subclasses are converted with
the base-class methods, cycles and huge graphs are cut off by hard caps), so the
checkers never run code owned by the input. :func:`show` renders any value as a
short, single-line, escaped string for messages.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .textutil import escape_controls

__all__ = ["MAX_DEPTH", "MAX_NODES", "MAX_SHOWN", "Opaque", "Plain", "json_type", "quote", "show", "to_plain"]

MAX_DEPTH = 64
MAX_NODES = 200_000
MAX_SHOWN = 60
_DEPTH_CEILING = 200  # recursion stays far below the interpreter limit


class Opaque:
    """Stands in for a value that is not JSON data, or that lies beyond a cap.

    Instances compare and hash by identity, so they can also replace dict keys.
    """

    __slots__ = ("type_name", "reason")

    def __init__(self, type_name: str, reason: str = "") -> None:
        self.type_name = type_name
        self.reason = reason

    def __repr__(self) -> str:
        return f"<{self.type_name}>"


@dataclass(frozen=True)
class Plain:
    """Result of :func:`to_plain`: the copied ``value`` and whether a cap cut it short."""

    value: Any
    truncated: bool


def _type_name(value: Any) -> str:
    try:
        name = type(value).__name__
    except Exception:
        return "object"
    if type(name) is not str:
        return "object"
    return escape_controls(name[:40]) or "object"


class _State:
    __slots__ = ("nodes", "max_nodes", "max_depth", "truncated")

    def __init__(self, max_nodes: int, max_depth: int) -> None:
        self.nodes = 0
        self.max_nodes = max_nodes
        self.max_depth = max_depth
        self.truncated = False


def _key(key: Any) -> Any:
    kind = type(key)
    if kind is str or key is None or kind is bool or kind is int or kind is float:
        return key
    try:
        if isinstance(key, str):
            return str.__str__(key)
        if isinstance(key, int):
            return int.__index__(key)
        if isinstance(key, float):
            return float.__float__(key)
    except Exception:
        pass
    return Opaque(_type_name(key))


def _convert(value: Any, depth: int, state: _State) -> Any:
    state.nodes += 1
    if state.nodes > state.max_nodes:
        state.truncated = True
        return Opaque("value", "too many values")
    kind = type(value)
    if value is None or kind is bool or kind is int or kind is float or kind is str:
        return value
    try:
        if isinstance(value, str):
            return str.__str__(value)
        if isinstance(value, int):
            return int.__index__(value)
        if isinstance(value, float):
            return float.__float__(value)
        if isinstance(value, dict):
            if depth >= state.max_depth:
                state.truncated = True
                return Opaque("object", "nested too deeply")
            result: dict[Any, Any] = {}
            for key, item in dict.items(value):
                if state.nodes > state.max_nodes:
                    state.truncated = True
                    break
                result[_key(key)] = _convert(item, depth + 1, state)
            return result
        if isinstance(value, (list, tuple)):
            if depth >= state.max_depth:
                state.truncated = True
                return Opaque("array", "nested too deeply")
            iterator = list.__iter__(value) if isinstance(value, list) else tuple.__iter__(value)
            items = []
            for item in iterator:
                if state.nodes > state.max_nodes:
                    state.truncated = True
                    break
                items.append(_convert(item, depth + 1, state))
            return items
    except Exception:
        return Opaque(_type_name(value), "unreadable")
    return Opaque(_type_name(value))


def to_plain(value: Any, *, max_depth: int = MAX_DEPTH, max_nodes: int = MAX_NODES) -> Plain:
    """Copy ``value`` into plain JSON-like data; never raises, never calls input code."""
    depth = max(1, min(int(max_depth), _DEPTH_CEILING))
    state = _State(max(1, int(max_nodes)), depth)
    converted = _convert(value, 0, state)
    return Plain(converted, state.truncated)


def json_type(value: Any) -> str:
    """The JSON type name of ``value`` (``string``, ``integer``, ``object`` ...)."""
    if value is None:
        return "null"
    if isinstance(value, Opaque):
        return value.type_name
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    return _type_name(value)


def quote(text: str, limit: int = MAX_SHOWN) -> str:
    """Double-quoted, escaped and (beyond ``limit`` characters) shortened text."""
    raw = str.__str__(text)
    clipped = raw[: max(0, limit)]
    suffix = "..." if len(raw) > len(clipped) else ""
    return f'"{escape_controls(clipped)}{suffix}"'


def show(value: Any, limit: int = MAX_SHOWN) -> str:
    """A short single-line rendering of any value, safe to put in a message."""
    try:
        if isinstance(value, Opaque):
            return f"<{value.type_name}>"
        if isinstance(value, str):
            return quote(value, limit)
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int):
            number = int.__index__(value)
            if number.bit_length() > 64:
                return f"<integer with {number.bit_length()} bits>"
            return str(number)
        if isinstance(value, float):
            return float.__repr__(value)
        if value is None:
            return "null"
        if isinstance(value, list):
            return f"<array of {list.__len__(value)} items>"
        if isinstance(value, tuple):
            return f"<array of {tuple.__len__(value)} items>"
        if isinstance(value, dict):
            return f"<object with {dict.__len__(value)} keys>"
        return f"<{_type_name(value)}>"
    except Exception:
        return "<unprintable value>"
