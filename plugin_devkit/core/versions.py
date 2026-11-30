"""Version strings: plugin versions, git release tags and Binary Ninja build numbers."""

from __future__ import annotations

import re

from .errors import ParseError

__all__ = [
    "LOOSE_VERSION_RE",
    "MAX_MANIFEST_VERSION_LENGTH",
    "MAX_VERSION_LENGTH",
    "STRICT_VERSION_RE",
    "VersionCheck",
    "check_version",
    "parse_core_version",
    "parse_version",
    "release_refusal",
    "server_version",
    "tag_candidates",
    "tag_version",
]

MAX_VERSION_LENGTH = 64
"""Cap on version strings this module parses at all (tag names, untrusted input)."""

MAX_MANIFEST_VERSION_LENGTH = 16
"""The Extension Manager stores at most 16 characters of ``version``: a longer
version makes the plugin fail to import (generate_plugininfo.py, plugin_actions)."""

_MAX_COMPONENT_DIGITS = 18

STRICT_VERSION_RE = re.compile(r"(0|[1-9][0-9]{0,17})\.(0|[1-9][0-9]{0,17})(?:\.(0|[1-9][0-9]{0,17}))?")
"""``MAJOR.MINOR`` or ``MAJOR.MINOR.PATCH``: decimal, no leading zeros, no prefix or suffix."""

LOOSE_VERSION_RE = re.compile(
    r"[vV]?[0-9]{1,18}(?:[.\-][0-9]{1,18}){0,3}(?:[-+][0-9A-Za-z](?:[0-9A-Za-z.\-]{0,31}))?"
)
"""Version-like strings that are not in the strict form (``v1.0``, ``1.0.0-beta``, ``01.2``, ``1``)."""

_SERVER_VERSION_RE = re.compile(r"v?([0-9]{1,18})(?:[.\-]([0-9]{1,18}))?(?:[.\-]([0-9]{1,18}))?")
"""What the Extension Manager server parses (``1``, ``v1.2.3``, ``1-2-3``): no suffix, at most three parts."""

_CORE_VERSION_RE = re.compile(r"\s*[vV]?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,9})(?![0-9])")
_BUILD_ONLY_RE = re.compile(r"\s*([0-9]{1,9})\s*")
_MAX_CORE_VERSION_LENGTH = 256


class VersionCheck:
    """Outcome of :func:`check_version`: ``status`` is ``ok``, ``loose`` or ``invalid``."""

    __slots__ = ("status", "message")

    def __init__(self, status: str, message: str) -> None:
        self.status = status
        self.message = message

    def __repr__(self) -> str:
        return f"VersionCheck({self.status!r}, {self.message!r})"


def parse_version(text: str) -> tuple[int, int, int]:
    """Parse a strict ``MAJOR.MINOR[.PATCH]`` version (missing patch is 0)."""
    if type(text) is not str:
        raise ParseError("a version must be a string")
    if len(text) > MAX_VERSION_LENGTH:
        raise ParseError(f"version is longer than {MAX_VERSION_LENGTH} characters")
    match = STRICT_VERSION_RE.fullmatch(text)
    if match is None:
        raise ParseError(f"{text!r} is not a MAJOR.MINOR[.PATCH] version")
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch or 0)


def check_version(text: str) -> VersionCheck:
    """Classify a plugin.json ``version`` value and explain what is wrong with it."""
    if type(text) is not str:
        return VersionCheck("invalid", "version must be a string")
    if not text.strip():
        return VersionCheck("invalid", "version is empty")
    if len(text) > MAX_VERSION_LENGTH:
        return VersionCheck("invalid", f"version is longer than {MAX_VERSION_LENGTH} characters")
    if STRICT_VERSION_RE.fullmatch(text):
        return VersionCheck("ok", "")
    if text != text.strip():
        return VersionCheck("loose", "version has leading or trailing whitespace")
    if LOOSE_VERSION_RE.fullmatch(text):
        if text[:1] in "vV":
            hint = "drop the leading 'v' (the git tag may keep it)"
        elif re.search(r"[-+][0-9A-Za-z]", text[1:]) and not re.fullmatch(r"[0-9]+(?:[.\-][0-9]+)*", text):
            hint = "pre-release and build suffixes are not part of MAJOR.MINOR[.PATCH]"
        elif re.search(r"(?:^|[.\-])0[0-9]", text):
            hint = "remove the leading zeros"
        elif "-" in text:
            hint = "separate the components with dots"
        elif "." not in text:
            hint = "add a minor version, for example 1.0"
        else:
            hint = "use at most three components"
        return VersionCheck("loose", f"version is not in MAJOR.MINOR[.PATCH] form: {hint}")
    return VersionCheck("invalid", "version must look like MAJOR.MINOR[.PATCH], for example 1.0.0")


def tag_version(tag: str) -> tuple[int, int, int] | None:
    """The version a release tag names (``v1.2.3`` or ``1.2.3``), or ``None``."""
    if type(tag) is not str or len(tag) > MAX_VERSION_LENGTH + 1:
        return None
    body = tag[1:] if tag[:1] in ("v", "V") else tag
    try:
        return parse_version(body)
    except ParseError:
        return None


def tag_candidates(version: str) -> tuple[str, str]:
    """Release tag names that match a plugin version, preferred first.

    The official release action tags the bare version (``1.2.3``); the server
    never parses tag names, so ``v1.2.3`` is accepted as a convention too.
    """
    return version, f"v{version}"


def server_version(text: str) -> tuple[int, int, int] | None:
    """The version as the Extension Manager server compares it, or ``None``.

    Accepts the forms the server parses (``1``, ``1.2``, ``v1.2.3``, ``1-2-3``);
    missing components are 0, so ``1`` and ``1.0`` are the same version.
    """
    if type(text) is not str or len(text) > MAX_VERSION_LENGTH:
        return None
    match = _SERVER_VERSION_RE.fullmatch(text)
    if match is None:
        return None
    major, minor, patch = match.groups()
    return int(major), int(minor or 0), int(patch or 0)


def release_refusal(text: str) -> str | None:
    """Why the official release pipeline refuses ``text`` as a version, or ``None``."""
    if type(text) is not str or not text.strip():
        return "the version is empty"
    if len(text) > MAX_MANIFEST_VERSION_LENGTH:
        return (
            f"the version is {len(text)} characters long; the Extension Manager stores at most "
            f"{MAX_MANIFEST_VERSION_LENGTH}"
        )
    if server_version(text) is None:
        return (
            "the Extension Manager cannot parse it; suffixes such as -beta, build metadata and "
            "four-part versions are refused"
        )
    return None


def parse_core_version(text: str) -> int | None:
    """The build number in a Binary Ninja version string, or ``None``.

    Accepts the forms returned by ``binaryninja.core_version()`` such as
    ``"4.2.6455"``, ``"5.0.7290-stable"`` or ``"3.5.4526 Personal"``, and a bare
    build number such as ``"10601"``.
    """
    if type(text) is not str or len(text) > _MAX_CORE_VERSION_LENGTH:
        return None
    match = _CORE_VERSION_RE.match(text)
    if match is not None:
        return int(match.group(3))
    match = _BUILD_ONLY_RE.fullmatch(text)
    if match is not None:
        return int(match.group(1))
    return None
