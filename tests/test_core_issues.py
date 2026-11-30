"""The Issue model: validation, helpers and the JSON format (round trip and fuzzing)."""

from __future__ import annotations

import json
import random

import pytest
from devkit_helpers import FUZZ_ITERATIONS, mutate_bytes

from plugin_devkit.core.errors import LimitError, ParseError
from plugin_devkit.core.issues import (
    ERROR,
    INFO,
    WARNING,
    Issue,
    cap,
    counts,
    dedupe,
    failed,
    from_json,
    to_json,
)
from plugin_devkit.core.linter import LintError


def test_positional_construction_and_defaults():
    issue = LintError("name", "name is empty", "error")
    assert (issue.field, issue.message, issue.severity, issue.code, issue.line) == ("name", "name is empty", ERROR, "", None)
    assert issue.is_error and issue.location == "name"
    assert str(issue) == "error: name: name is empty"
    located = Issue("README.md", "relative image", ERROR, "image-relative", 7)
    assert located.location == "README.md:7"
    assert str(located) == "error: README.md:7: relative image [image-relative]"


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ((1, "m"), TypeError),
        (("f", None), TypeError),
        (("f", "m", "fatal"), ValueError),
        (("f", "m", ERROR, 5), TypeError),
        (("f", "m", ERROR, "", 0), ValueError),
        (("f", "m", ERROR, "", True), ValueError),
        (("f", "m", ERROR, "", "3"), ValueError),
    ],
)
def test_invalid_fields_are_rejected(args, error):
    with pytest.raises(error):
        Issue(*args)


def test_counts_failed_dedupe_and_cap():
    issues = [Issue("a", "x", ERROR), Issue("b", "y", WARNING), Issue("a", "x", ERROR), Issue("c", "z", INFO)]
    assert counts(issues) == {ERROR: 2, WARNING: 1, INFO: 1}
    assert counts([]) == {ERROR: 0, WARNING: 0, INFO: 0}
    assert failed(issues)
    assert not failed([Issue("b", "y", WARNING)])
    assert failed([Issue("b", "y", WARNING)], warnings_as_errors=True)
    assert not failed([Issue("c", "z", INFO)], warnings_as_errors=True)
    assert dedupe(issues) == [issues[0], issues[1], issues[3]]
    many = [Issue("f", f"m{i}", WARNING) for i in range(12)]
    capped = cap(list(many), 10)
    assert capped[:10] == many[:10] and len(capped) == 11
    assert capped[-1].code == "issues-truncated" and capped[-1].message == "2 more issues were not listed"
    assert cap(many[:11], 10)[-1].message == "1 more issue was not listed"
    assert cap(list(many), 12) == many


def test_json_round_trip():
    issues = [
        Issue("plugin.json", "bad \"quote\" and \u00fcmlaut", ERROR, "manifest-invalid-json", 3),
        Issue("name", "x", WARNING, "name-whitespace"),
        Issue("(all)", "note", INFO),
    ]
    text = to_json(issues)
    assert text.endswith("\n") and text.isascii()
    assert from_json(text) == issues
    assert from_json(text.encode("utf-8")) == issues
    assert from_json("[]") == []
    assert Issue.from_dict(issues[0].to_dict()) == issues[0]


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        "[1]",
        '[{"field": "f", "message": "m"}]',
        '[{"field": "f", "message": "m", "severity": "fatal"}]',
        '[{"field": "f", "message": "m", "severity": "error", "line": 0}]',
        '[{"field": "f", "message": "m", "severity": "error", "line": true}]',
        '[{"field": "f", "message": "m", "severity": "error", "code": 5}]',
        '[{"field": "f", "message": "m", "severity": "error", "extra": 1}]',
        '[[{"nested": 1}]]',
        "not json",
        b"\xff\xfe",
    ],
)
def test_malformed_issue_json_raises_parse_error(text):
    with pytest.raises(ParseError):
        from_json(text)


def test_issue_json_caps():
    with pytest.raises(LimitError):
        from_json(json.dumps([{"field": "f" * 9000, "message": "m", "severity": "error"}]))
    with pytest.raises(ParseError):
        from_json(None)  # type: ignore[arg-type]


def test_fuzz_issue_json_only_raises_parse_error():
    rng = random.Random(42)
    seed = to_json([Issue("name", "m", ERROR, "name-empty", 2), Issue("x", "y", INFO)]).encode("utf-8")
    for _ in range(FUZZ_ITERATIONS):
        data = mutate_bytes(rng, seed, edits=6)
        try:
            issues = from_json(data)
        except ParseError:
            continue
        assert from_json(to_json(issues)) == issues
