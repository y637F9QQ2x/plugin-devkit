"""``license.name`` checks: the license family and version it names, compared with
the LICENSE text, and whether it is an SPDX license identifier or expression."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable, Mapping

from .issues import INFO, WARNING, Issue
from .spdx import DEPRECATED_LICENSE_IDS, EXCEPTION_IDS, LICENSE_IDS
from .values import quote

__all__ = ["LicenseName", "is_spdx_expression", "license_name_issues", "parse_license_name"]

MAX_NAME = 256
_NAME_CHARS = re.compile(r"[^a-z0-9.]+")
_VERSION = re.compile(r"\s*(?:v|version)?\s*(\d{1,2}(?:\.\d{1,2})?)")
_TOKENS = re.compile(r"\(|\)|[^\s()]+")
_REF = re.compile(r"(?:DocumentRef-[A-Za-z0-9.\-]+:)?LicenseRef-[A-Za-z0-9.\-]+")
_OPERATORS = frozenset({"and", "or", "with"})
_IDS_FOLDED: Mapping[str, str] = MappingProxyType({identifier.casefold(): identifier for identifier in LICENSE_IDS})
_EXCEPTIONS_FOLDED = frozenset(identifier.casefold() for identifier in EXCEPTION_IDS)
_DEPRECATED_FOLDED = frozenset(identifier.casefold() for identifier in DEPRECATED_LICENSE_IDS)


def _contains(*markers: str) -> Callable[[str], bool]:
    return lambda text: any(marker in text for marker in markers)


def _lacks(marker: str) -> Callable[[str], bool]:
    return lambda text: marker not in text


@dataclass(frozen=True)
class _Family:
    key: str
    label: str
    aliases: tuple[str, ...]  # normalized name prefixes, longest first
    present: Callable[[str], bool]  # is the family's text in the (normalized) LICENSE?
    versions: Mapping[str, Callable[[str], bool]] = field(default_factory=dict)
    spdx: Mapping[str, str] = field(default_factory=dict)  # version ("" for none) -> SPDX id


_BSD_THIRD_CLAUSE = "may be used to endorse or promote products"
_BSD_ADVERTISING = "all advertising materials mentioning features"

_FAMILIES: tuple[_Family, ...] = (
    _Family("mit", "MIT", ("mit",), _contains("permission is hereby granted, free of charge"), spdx={"": "MIT"}),
    _Family(
        "apache",
        "Apache",
        ("apache software license", "apache license", "apache", "asl"),
        _contains("apache license", "apache software license"),
        {"2": _contains("version 2.0, january 2004"), "1.1": _contains("apache software license, version 1.1")},
        {"2": "Apache-2.0", "1.1": "Apache-1.1"},
    ),
    _Family(
        "lgpl",
        "LGPL",
        ("gnu lesser general public license", "gnu library general public license", "gnu lesser", "gnu lgpl", "lgpl"),
        _contains("gnu lesser general public license", "gnu library general public license"),
        {
            "2": _contains("version 2, june 1991"),
            "2.1": _contains("version 2.1, february 1999"),
            "3": _contains("version 3, 29 june 2007"),
        },
        {"2": "LGPL-2.0-only", "2.1": "LGPL-2.1-only", "3": "LGPL-3.0-only"},
    ),
    _Family(
        "agpl",
        "AGPL",
        ("gnu affero general public license", "gnu affero", "gnu agpl", "agpl"),
        _contains("gnu affero general public license"),
        {"3": _contains("version 3, 19 november 2007")},
        {"3": "AGPL-3.0-only"},
    ),
    _Family(
        "gpl",
        "GPL",
        ("gnu general public license", "gnu gpl", "gpl"),
        _contains("gnu general public license"),
        {
            "1": _contains("version 1, february 1989"),
            "2": _contains("version 2, june 1991"),
            "3": _contains("version 3, 29 june 2007"),
        },
        {"1": "GPL-1.0-only", "2": "GPL-2.0-only", "3": "GPL-3.0-only"},
    ),
    _Family(
        "bsd",
        "BSD",
        ("new bsd", "revised bsd", "modified bsd", "simplified bsd", "freebsd", "bsd"),
        _contains("redistribution and use in source and binary forms"),
        {
            "2": lambda text: _BSD_THIRD_CLAUSE not in text and _BSD_ADVERTISING not in text,
            "3": lambda text: _BSD_THIRD_CLAUSE in text and _BSD_ADVERTISING not in text,
            "4": _contains(_BSD_ADVERTISING),
        },
        {"2": "BSD-2-Clause", "3": "BSD-3-Clause", "4": "BSD-4-Clause"},
    ),
    _Family("isc", "ISC", ("isc",), _contains("permission to use, copy, modify, and/or distribute"), spdx={"": "ISC"}),
    _Family(
        "mpl",
        "Mozilla Public",
        ("mozilla public license", "mozilla", "mpl"),
        _contains("mozilla public license"),
        {"2": _contains("mozilla public license version 2.0"), "1.1": _contains("mozilla public license version 1.1")},
        {"2": "MPL-2.0", "1.1": "MPL-1.1"},
    ),
    _Family("unlicense", "Unlicense", ("the unlicense", "unlicense"), _contains("this is free and unencumbered software"), spdx={"": "Unlicense"}),
)
_BSD_IMPLIED = MappingProxyType({"new bsd": "3", "revised bsd": "3", "modified bsd": "3", "simplified bsd": "2", "freebsd": "2"})


@dataclass(frozen=True)
class LicenseName:
    """What :func:`parse_license_name` recognized: a family key (``gpl``) and a
    normalized version (``3``, ``2.1``, or ``""`` when none is named)."""

    family: str
    label: str
    version: str


def _normalized_version(text: str) -> str:
    major, _, minor = text.partition(".")
    major = str(int(major))
    if not minor or int(minor) == 0:
        return major
    return f"{major}.{int(minor)}"


def _match_family(key: str) -> tuple[_Family, str, str] | None:
    for family in _FAMILIES:
        for alias in family.aliases:
            if key == alias:
                return family, alias, ""
            if key.startswith(alias):
                rest = key[len(alias) :]
                if rest[:1] in (" ", "-") or rest[:1].isdigit() or (rest[:1] == "v" and rest[1:2].isdigit()):
                    return family, alias, rest
    return None


def parse_license_name(name: str) -> LicenseName | None:
    """The license family and version a free-text ``license.name`` names, if known."""
    if type(name) is not str or len(name) > MAX_NAME:
        return None
    key = " ".join(_NAME_CHARS.sub(" ", name.lower()).split())
    matched = _match_family(key)
    if matched is None:
        return None
    family, alias, rest = matched
    version = ""
    if family.key == "bsd":
        clause = re.search(r"(?:^|\s)(\d)\s*clause", rest) or re.match(r"\s*(\d)(?:\s|$)", rest)
        if clause is not None:
            version = clause.group(1)
        else:
            version = _BSD_IMPLIED.get(alias, "")
    else:
        found = _VERSION.match(rest)
        if found is not None:
            version = _normalized_version(found.group(1))
    if version and version not in family.versions:
        version = ""  # a version this module has no text marker for: compare the family only
    return LicenseName(family.key, family.label, version)


def is_spdx_expression(name: str) -> bool:
    """True for an SPDX license identifier or expression (``MIT``, ``MIT OR Apache-2.0``)."""
    if type(name) is not str or not name.strip() or len(name) > MAX_NAME:
        return False
    tokens = _TOKENS.findall(name)
    expect_exception = False
    seen_license = False
    for token in tokens:
        if token in ("(", ")"):
            continue
        folded = token.casefold()
        if expect_exception:
            if folded not in _EXCEPTIONS_FOLDED:
                return False
            expect_exception = False
            continue
        if folded in _OPERATORS:
            expect_exception = folded == "with"
            continue
        license_id = folded[:-1] if folded.endswith("+") else folded
        if license_id not in _IDS_FOLDED and not _REF.fullmatch(token):
            return False
        seen_license = True
    return seen_license and not expect_exception


def _suggestion(name: str, parsed: LicenseName | None) -> str:
    if parsed is not None:
        family = next(item for item in _FAMILIES if item.key == parsed.family)
        suggested = family.spdx.get(parsed.version)
        if suggested:
            extra = ""
            if suggested.endswith("-only"):
                extra = f" or {suggested[: -len('-only')]}-or-later"
            return f"; did you mean {quote(suggested)}{extra}?"
    if len(name) <= 64:
        close = difflib.get_close_matches(name.casefold(), list(_IDS_FOLDED), n=1, cutoff=0.85)
        if close:
            return f"; did you mean {quote(_IDS_FOLDED[close[0]])}?"
    return ""


def _spdx_issues(name: str, parsed: LicenseName | None) -> list[Issue]:
    stripped = name.strip()
    if is_spdx_expression(stripped):
        deprecated = [
            token for token in _TOKENS.findall(stripped) if token.casefold().rstrip("+") in _DEPRECATED_FOLDED
        ]
        if deprecated:
            hint = _suggestion(stripped, parsed) if len(deprecated) == 1 else ""
            return [
                Issue(
                    "license.name",
                    f"license.name uses the deprecated SPDX identifier {quote(deprecated[0])}{hint}",
                    INFO,
                    "license-name-spdx-deprecated",
                )
            ]
        return []
    return [
        Issue(
            "license.name",
            f"license.name {quote(name)} is not an SPDX license identifier, so tools cannot recognize the "
            f"license{_suggestion(stripped, parsed)}",
            INFO,
            "license-name-not-spdx",
        )
    ]


def license_name_issues(name: str, license_file: str | None) -> list[Issue]:
    """Findings for ``license.name``: SPDX form, and agreement with the LICENSE text."""
    if type(name) is not str or not name.strip() or len(name) > MAX_NAME:
        return []
    parsed = parse_license_name(name)
    issues = _spdx_issues(name, parsed)
    if parsed is None or license_file is None:
        return issues
    family = next(item for item in _FAMILIES if item.key == parsed.family)
    text = " ".join(license_file.casefold().split())
    if not family.present(text):
        issues.append(
            Issue(
                "license.name",
                f"license.name {quote(name)} names the {family.label} license, but the LICENSE file "
                f"does not contain the {family.label} license text",
                WARNING,
                "license-name-mismatch",
            )
        )
    elif parsed.version and not family.versions[parsed.version](text):
        others = [version for version, check in family.versions.items() if version != parsed.version and check(text)]
        bsd = family.key == "bsd"
        detail = ""
        if len(others) == 1:
            detail = f"; it looks like the {others[0]}-clause text" if bsd else f"; it looks like version {others[0]}"
        shown = f"the {parsed.version}-clause {family.label} license" if bsd else f"{family.label} version {parsed.version}"
        issues.append(
            Issue(
                "license.name",
                f"license.name {quote(name)} names {shown}, but the LICENSE file does not contain that "
                f"text{detail}",
                WARNING,
                "license-name-mismatch",
            )
        )
    return issues
