"""Version parsing: plugin versions, release tags and Binary Ninja build numbers."""

from __future__ import annotations

import random

import pytest
from devkit_helpers import FUZZ_ITERATIONS

from plugin_devkit.core.errors import ParseError
from plugin_devkit.core.versions import (
    check_version,
    parse_core_version,
    parse_version,
    release_refusal,
    server_version,
    tag_candidates,
    tag_version,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("1.0", (1, 0, 0)), ("1.0.0", (1, 0, 0)), ("0.9.12", (0, 9, 12)), ("10.20.30", (10, 20, 30))],
)
def test_parse_version(text, expected):
    assert parse_version(text) == expected


@pytest.mark.parametrize("text", ["", "1", "v1.0", "1.0.0.0", "01.0", "1.0-beta", " 1.0", "1..0", "a.b", "1." + "9" * 19])
def test_parse_version_rejects(text):
    with pytest.raises(ParseError):
        parse_version(text)


def test_parse_version_rejects_non_strings_and_long_input():
    with pytest.raises(ParseError):
        parse_version(1.0)  # type: ignore[arg-type]
    with pytest.raises(ParseError):
        parse_version("1." * 40 + "0")


@pytest.mark.parametrize(
    ("text", "status", "hint"),
    [
        ("1.0.0", "ok", ""),
        ("2.13", "ok", ""),
        ("v1.0.0", "loose", "leading 'v'"),
        ("1.0.0-beta.1", "loose", "pre-release"),
        ("1.0.0+build5", "loose", "pre-release"),
        ("01.2.3", "loose", "leading zeros"),
        ("1.02", "loose", "leading zeros"),
        ("1-2-3", "loose", "dots"),
        ("1", "loose", "minor version"),
        ("1.2.3.4", "loose", "three components"),
        (" 1.0", "loose", "whitespace"),
        ("", "invalid", "empty"),
        ("latest", "invalid", "MAJOR.MINOR"),
        ("1.0.0.0.0", "invalid", "MAJOR.MINOR"),
        ("1" * 70, "invalid", "longer than"),
    ],
)
def test_check_version(text, status, hint):
    result = check_version(text)
    assert result.status == status
    assert hint in result.message
    assert repr(result).startswith("VersionCheck(")


def test_check_version_non_string():
    assert check_version(100).status == "invalid"  # type: ignore[arg-type]


def test_tags():
    assert tag_version("v1.2.3") == (1, 2, 3)
    assert tag_version("V1.2") == (1, 2, 0)
    assert tag_version("1.2.3") == (1, 2, 3)
    for tag in ("release-1", "v1", "vv1.0", "", "v" + "1." * 40, None):
        assert tag_version(tag) is None  # type: ignore[arg-type]
    # The official release action tags the bare version; "v" is accepted as a convention.
    assert tag_candidates("1.0.0") == ("1.0.0", "v1.0.0")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1", (1, 0, 0)),
        ("1.2", (1, 2, 0)),
        ("1.2.3", (1, 2, 3)),
        ("v1.2.3", (1, 2, 3)),
        ("1-2-3", (1, 2, 3)),
        ("1.3-2", (1, 3, 2)),
        ("01.2", (1, 2, 0)),
        ("1.2.3.4", None),
        ("1.0.0-beta", None),
        ("1.0.0+build", None),
        ("V1.0", None),
        ("", None),
        ("x", None),
        ("1." * 40, None),
        (None, None),
    ],
)
def test_server_version(text, expected):
    # The forms the Extension Manager server accepts: an optional "v" and up to three numeric parts
    # separated by "." or "-" (as Vector35/plugin_actions describes; no code of it is used here).
    assert server_version(text) == expected


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("1.0.0", None),
        ("v1.4", None),
        ("1.3-2", None),
        ("1234567890123.5", None),  # 15 characters
        ("12345678901234.0.0", "18 characters long"),
        ("1.0.0-beta", "suffixes"),
        ("1.2.3.4", "four-part"),
        ("", "empty"),
        ("  ", "empty"),
        (5, "empty"),
    ],
)
def test_release_refusal(text, reason):
    result = release_refusal(text)  # type: ignore[arg-type]
    assert (result is None) == (reason is None)
    if reason is not None:
        assert reason in result


@pytest.mark.parametrize(
    ("text", "build"),
    [
        ("3.5.4526", 4526),  # real Binary Ninja 3.5 build
        ("4.0.4911", 4911),
        ("4.1.5902 Personal", 5902),
        ("4.2.6455-stable", 6455),
        ("5.0.7290-dev", 7290),
        ("  5.1.8005", 8005),
        ("v5.3.10601", 10601),
        ("10601", 10601),
        (" 42 ", 42),
        ("", None),
        ("unknown", None),
        ("4.2", None),
        ("1.2.3" + "4" * 300, None),
        (None, None),
    ],
)
def test_parse_core_version(text, build):
    assert parse_core_version(text) == build  # type: ignore[arg-type]


def test_fuzz_version_functions_never_raise_unexpectedly():
    rng = random.Random(42)
    alphabet = "0123456789.-+vV abx"
    for _ in range(FUZZ_ITERATIONS):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 20)))
        result = check_version(text)
        assert result.status in ("ok", "loose", "invalid")
        if result.status == "ok":
            assert parse_version(text) == tag_version("v" + text)
        else:
            with pytest.raises(ParseError):
                parse_version(text)
        build = parse_core_version(text)
        assert build is None or build >= 0
