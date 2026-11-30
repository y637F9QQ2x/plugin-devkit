"""The finding model shared by every checker.

An :class:`Issue` names the ``field`` it is about (a manifest key path such as
``license.text`` or a file name such as ``README.md``), a human readable
``message``, a ``severity`` (``error``, ``warning`` or ``info``), a stable rule
``code`` (see :mod:`.rules`) and, for text files, the 1-based ``line``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable

from .errors import LimitError, ParseError
from .jsonsafe import loads

__all__ = [
    "ERROR",
    "INFO",
    "Issue",
    "MAX_ISSUES",
    "SEVERITIES",
    "WARNING",
    "cap",
    "counts",
    "dedupe",
    "failed",
    "from_json",
    "to_json",
]

ERROR = "error"
WARNING = "warning"
INFO = "info"
SEVERITIES: tuple[str, ...] = (ERROR, WARNING, INFO)

MAX_ISSUES = 500
"""Checkers stop listing findings after this many (one ``issues-truncated`` note follows)."""

MAX_JSON_BYTES = 16 << 20
MAX_JSON_ISSUES = 100_000
MAX_TEXT = 8192
_KEYS = ("field", "message", "severity", "code", "line")


@dataclass(frozen=True)
class Issue:
    """One finding. Constructed positionally as ``Issue(field, message, severity)``."""

    field: str
    message: str
    severity: str = ERROR
    code: str = ""
    line: int | None = None

    def __post_init__(self) -> None:
        if type(self.field) is not str:
            raise TypeError("field must be a str")
        if type(self.message) is not str:
            raise TypeError("message must be a str")
        if type(self.severity) is not str or self.severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {', '.join(SEVERITIES)}")
        if type(self.code) is not str:
            raise TypeError("code must be a str")
        if self.line is not None and (type(self.line) is not int or self.line < 1):
            raise ValueError("line must be None or a positive int")

    @property
    def location(self) -> str:
        """``field`` or ``field:line``."""
        return self.field if self.line is None else f"{self.field}:{self.line}"

    @property
    def is_error(self) -> bool:
        return self.severity == ERROR

    def __str__(self) -> str:
        code = f" [{self.code}]" if self.code else ""
        return f"{self.severity}: {self.location}: {self.message}{code}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "message": self.message,
            "severity": self.severity,
            "code": self.code,
            "line": self.line,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Issue:
        """Rebuild an issue from :meth:`to_dict` output; :class:`ParseError` if malformed."""
        if type(data) is not dict:
            raise ParseError("an issue must be a JSON object")
        unknown = sorted(str(key) for key in data if key not in _KEYS)
        if unknown:
            raise ParseError(f"unknown issue keys: {', '.join(unknown[:5])}")
        values: dict[str, Any] = {}
        for key in ("field", "message", "severity", "code"):
            value = data.get(key, "" if key == "code" else None)
            if type(value) is not str:
                raise ParseError(f"issue {key} must be a string")
            if len(value) > MAX_TEXT:
                raise LimitError(f"issue {key} is longer than {MAX_TEXT} characters")
            values[key] = value
        line = data.get("line")
        if line is not None and (type(line) is not int or not 1 <= line <= 1 << 31):
            raise ParseError("issue line must be null or a positive integer")
        if values["severity"] not in SEVERITIES:
            raise ParseError(f"issue severity must be one of {', '.join(SEVERITIES)}")
        return cls(values["field"], values["message"], values["severity"], values["code"], line)


def counts(issues: Iterable[Issue]) -> dict[str, int]:
    """Number of issues per severity (every severity is present)."""
    result = {severity: 0 for severity in SEVERITIES}
    for issue in issues:
        result[issue.severity] += 1
    return result


def failed(issues: Iterable[Issue], *, warnings_as_errors: bool = False) -> bool:
    """True when there is an error (or a warning, when ``warnings_as_errors``)."""
    blocking = {ERROR, WARNING} if warnings_as_errors else {ERROR}
    return any(issue.severity in blocking for issue in issues)


def dedupe(issues: Iterable[Issue]) -> list[Issue]:
    """Drop exact duplicates, keeping the first occurrence and the original order."""
    seen: set[Issue] = set()
    result = []
    for issue in issues:
        if issue not in seen:
            seen.add(issue)
            result.append(issue)
    return result


def cap(issues: list[Issue], maximum: int = MAX_ISSUES) -> list[Issue]:
    """Keep at most ``maximum`` issues and append one note saying how many were dropped."""
    if len(issues) <= maximum:
        return issues
    dropped = len(issues) - maximum
    kept = issues[:maximum]
    kept.append(
        Issue(
            "(all)",
            f"{dropped} more {'issue was' if dropped == 1 else 'issues were'} not listed",
            INFO,
            "issues-truncated",
        )
    )
    return kept


def to_json(issues: Iterable[Issue]) -> str:
    """Serialize issues as a JSON array (stable key order, trailing newline)."""
    return json.dumps([issue.to_dict() for issue in issues], indent=2, ensure_ascii=True) + "\n"


def from_json(text: str | bytes) -> list[Issue]:
    """Parse :func:`to_json` output; raises :class:`ParseError` on anything else."""
    if isinstance(text, (bytes, bytearray)):
        if len(text) > MAX_JSON_BYTES:
            raise LimitError(f"issue list is larger than {MAX_JSON_BYTES} bytes")
        try:
            text = bytes(text).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ParseError(f"issue list is not valid UTF-8 (byte {exc.start})", offset=exc.start) from None
    if not isinstance(text, str):
        raise ParseError("issue list must be text")
    if len(text) > MAX_JSON_BYTES:
        raise LimitError(f"issue list is longer than {MAX_JSON_BYTES} characters")
    # Issues are flat objects inside one array: anything nested deeper is not ours.
    parsed = loads(text, max_depth=2, max_chars=MAX_JSON_BYTES).value
    if type(parsed) is not list:
        raise ParseError("issue list must be a JSON array")
    if len(parsed) > MAX_JSON_ISSUES:
        raise LimitError(f"issue list has more than {MAX_JSON_ISSUES} entries")
    return [Issue.from_dict(item) for item in parsed]
