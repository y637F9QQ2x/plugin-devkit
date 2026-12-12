"""The exceptions the core raises on purpose."""

from __future__ import annotations

import pytest

from plugin_devkit.core.errors import (
    DevkitError,
    LimitError,
    ParseError,
    ScaffoldError,
    UnsafePathError,
    WriteRefusedError,
)


def test_parse_error_carries_its_location():
    error = ParseError("bad byte", offset=7, line=2)
    assert (error.message, error.offset, error.line, str(error)) == ("bad byte", 7, 2, "bad byte")
    plain = ParseError("no location")
    assert (plain.offset, plain.line) == (None, None)


def test_hierarchy():
    assert issubclass(LimitError, ParseError) and issubclass(ParseError, ValueError)
    for cls in (ParseError, LimitError, ScaffoldError, UnsafePathError, WriteRefusedError):
        assert issubclass(cls, DevkitError)
    with pytest.raises(ParseError):
        raise LimitError("over the cap")


def test_scaffold_error_lists_every_problem():
    error = ScaffoldError(["name is empty", "author is empty"])
    assert error.problems == ("name is empty", "author is empty") and str(error) == "name is empty; author is empty"
    assert ScaffoldError([]).problems == ("invalid scaffold input",)
    assert isinstance(error, ValueError)


def test_write_refused_error_shortens_long_lists():
    assert str(WriteRefusedError(["a", "b"])) == "refusing to overwrite existing files: a, b"
    error = WriteRefusedError([f"f{index}" for index in range(12)])
    assert len(error.paths) == 12 and str(error).endswith("f9 and 2 more")
