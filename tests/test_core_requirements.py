"""requirements.txt: pip's file format, PEP 508 requirements and PEP 440 specifiers."""

from __future__ import annotations

import os
import random
import re
import time

import pytest
from devkit_helpers import FUZZ_ITERATIONS

from plugin_devkit.core import requirements as requirements_module
from plugin_devkit.core.errors import LimitError, ParseError
from plugin_devkit.core.issues import ERROR, INFO, WARNING
from plugin_devkit.core.requirements import (
    normalize_name,
    parse_marker,
    parse_requirement,
    parse_requirements,
    requirements_issues,
)

# The patterns before they were made linear, to prove the replacements behave exactly the same.
_OLD_COMMENT = re.compile(r"(^|\s+)#.*$")
_OLD_DIRECT_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]*\s*(?:\[[^\]]*\])?\s*@")
_OLD_SPEC = re.compile(r"\s*(~=|===|==|!=|<=|>=|<|>)\s*([^\s,;()]*)\s*")
_EQUIVALENCE_ALPHABET = "a1 \t#@[]>=<~!,;().x\u00a0\u3000\f-_"
_EQUIVALENCE_PIECES = (" ", "  ", "\t", "\u00a0", "\u3000", ">=", "==", "~=", "<", "===", "!=", "1.0", "x", "pkg",
                       "#", "# c", "@", "[a]", "[", "]", ",", ";", "(", ")")


@pytest.mark.parametrize(
    ("name", "key"),
    [("Foo.Bar_baz", "foo-bar-baz"), ("PyYAML", "pyyaml"), ("a--b__c..d", "a-b-c-d"), ("x", "x")],
)
def test_normalize_name(name, key):
    # PEP 503: runs of -, _ and . become one -, lowercase.
    assert normalize_name(name) == key


@pytest.mark.parametrize(
    ("text", "name", "extras", "specifiers", "url", "marker"),
    [
        # The forms of the PEP 508 grammar (inputs written for this test suite).
        ("Q", "Q", (), (), "", ""),
        ("Pkg.Two-Three_Four", "Pkg.Two-Three_Four", (), (), "", ""),
        ("zz", "zz", (), (), "", ""),
        ("tool", "tool", (), (), "", ""),
        ("tool<=4", "tool", (), (("<=", "4"),), "", ""),
        ("tool>=7", "tool", (), ((">=", "7"),), "", ""),
        ("tool>=7,", None, None, None, None, None),
        ("tool@https://downloads.example/tool.whl", "tool", (), (), "https://downloads.example/tool.whl", ""),
        ("tool [cli,gui] @ https://downloads.example/t.zip ; python_version=='3.11'", "tool", ("cli", "gui"), (), "https://downloads.example/t.zip", "python_version=='3.11'"),
        ("tool[one, two];python_version<'3.12' and platform_system=='Linux'", "tool", ("one", "two"), (), "", "python_version<'3.12' and platform_system=='Linux'"),
        ("tool; sys_platform=='x' or sys_platform=='y'", "tool", (), (), "", "sys_platform=='x' or sys_platform=='y'"),
        ("tool; sys_platform=='x' and os_name=='y' or os_name=='z'", "tool", (), (), "", "sys_platform=='x' and os_name=='y' or os_name=='z'"),
        ("tool; os_name=='x' and (sys_platform=='y' or sys_platform=='z')", "tool", (), (), "", "os_name=='x' and (sys_platform=='y' or sys_platform=='z')"),
        ("name (>=1.0, <2)", "name", (), ((">=", "1.0"), ("<", "2")), "", ""),
        ("requests[security] ~= 2.31", "requests", ("security",), (("~=", "2.31"),), "", ""),
        ("x == 1.*", "x", (), (("==", "1.*"),), "", ""),
        ("x != 1.2.*", "x", (), (("!=", "1.2.*"),), "", ""),
        ("x === anything-goes", "x", (), (("===", "anything-goes"),), "", ""),
        ("x == 1.0+local.7", "x", (), (("==", "1.0+local.7"),), "", ""),
        ("x >= 1.0rc1.post2.dev3", "x", (), ((">=", "1.0rc1.post2.dev3"),), "", ""),
        ("x>=2!1.0", "x", (), ((">=", "2!1.0"),), "", ""),
        ("x[]", "x", (), (), "", ""),
        ("x; 'a' in extra", "x", (), (), "", "'a' in extra"),
        ("x; sys_platform not in 'win32 cygwin'", "x", (), (), "", "sys_platform not in 'win32 cygwin'"),
        ("x; platform.machine == 'x86_64'", "x", (), (), "", "platform.machine == 'x86_64'"),
    ],
)
def test_parse_requirement(text, name, extras, specifiers, url, marker):
    if name is None:
        with pytest.raises(ParseError):
            parse_requirement(text)
        return
    requirement = parse_requirement(text, 7)
    assert (requirement.name, requirement.extras, requirement.specifiers, requirement.url, requirement.marker) == (
        name,
        extras,
        specifiers,
        url,
        marker,
    )
    assert requirement.key == normalize_name(name) and requirement.line == 7


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "project name"),
        ("-x", "project name"),
        ("x[a", "closing ']'"),
        ("x[a b]", "extra name"),
        ("x ==", "needs a version"),
        ("x == 1.0 junk", "version specifier"),
        ("x (>=1.0", "unclosed parenthesis"),
        ("x >= 1.*", "PEP 440"),
        ("x == a.*", "version prefix"),
        ("x ~= 1", "at least two parts"),
        ("x ~= 1.0+local", "at least two parts"),
        ("x >= 1.0+local", "PEP 440"),
        ("x @", "one URL"),
        ("x @ http://a b", "one URL"),
        ("x @ http://a;python_version>'3'", "space before"),
        ("x;", "empty"),
        ("x; python_version", "ends too early"),
        ("x; python_version os_name", "comparison operator"),
        ("x; python_version >", "ends too early"),
        ("x; bogus == '1'", "not an environment marker variable"),
        ("x; python_version == >", "marker variable or a quoted string"),
        ("x; (python_version == '3' 'x'", "unclosed parenthesis"),
        ("x; python_version == '3' )", "unexpected"),
        ("x; python_version not == '3'", "'in' after 'not'"),
        ("x; python_version == '3' $", "unexpected"),
        ("x" * 9000, "too long"),
    ],
)
def test_parse_requirement_rejects(text, message):
    with pytest.raises(ParseError, match=message):
        parse_requirement(text)


def test_marker_nesting_cap():
    with pytest.raises(LimitError):
        parse_marker("(" * 40 + "os_name == 'a'" + ")" * 40)
    with pytest.raises(ParseError):
        parse_marker(5)  # type: ignore[arg-type]


def test_parse_requirements_file_format():
    text = "\n".join(
        [
            "# a comment",
            "requests>=2.0  # trailing comment",
            "pefile \\",
            "  ==2023.2.7",
            "# a comment line ending in a backslash \\",
            "capstone --hash=sha256:abcdef",
            "",
            "-r other.txt",
            "--index-url https://example.com/simple",
            "-e .",
            "unicorn --no-binary :all:",
            "git+https://github.com/x/y.git#egg=y",
            "file:///tmp/pkg.whl",
            "./local/dir",
            "C:\\wheels\\pkg.whl",
            "pkg-1.0-py3-none-any.whl",
            "https://example.com/pkg-1.0.tar.gz",
            "named @ git+https://github.com/x/z.git",
            "named2 @ file:///tmp/x.whl",
            "ok @ https://example.com/ok.whl",
            "bad name",
            "trailing \\",
        ]
    )
    parsed = parse_requirements(text)
    assert [requirement.name for requirement in parsed.requirements] == [
        "requests",
        "pefile",
        "capstone",
        "unicorn",
        "named",
        "named2",
        "ok",
        "trailing",
    ]
    assert parsed.requirements[1].line == 3 and parsed.requirements[1].specifiers == (("==", "2023.2.7"),)
    kinds = [(problem.line, problem.kind) for problem in parsed.problems]
    assert kinds == [
        (8, "option"),
        (9, "option"),
        (10, "option"),
        (11, "option"),
        (12, "location"),
        (13, "location"),
        (14, "location"),
        (15, "location"),
        (16, "location"),
        (18, "location"),
        (19, "location"),
        (21, "invalid"),
    ]


def test_parse_requirements_caps(monkeypatch):
    import plugin_devkit.core.requirements as requirements

    assert parse_requirements("x" * 9000).problems[0].kind == "invalid"
    monkeypatch.setattr(requirements, "MAX_REQUIREMENTS", 2)
    parsed = parse_requirements("a\nb\nc\n")
    assert len(parsed.requirements) == 2 and "more than 2" in parsed.problems[-1].message
    monkeypatch.setattr(requirements, "MAX_LINES", 3)
    parsed = parse_requirements("a\nb\nc\nd\n")
    assert parsed.requirements == () and "more than 3 lines" in parsed.problems[0].message


def test_requirements_issues():
    text = "-r x.txt\nBinaryNinja>=1\nbinaryninjaui\nok>=1\nbroken name\n"
    issues = requirements_issues({}, text)
    assert [(issue.code, issue.severity, issue.line) for issue in issues] == [
        ("requirements-unsupported-option", WARNING, 1),
        ("requirements-invalid", ERROR, 5),
        ("requirements-binaryninja", ERROR, 2),
        ("requirements-binaryninja", ERROR, 3),
    ]
    assert requirements_issues({}, None) == []
    assert requirements_issues([], "ok\n") == []


def test_dependencies_pip_must_match_requirements():
    manifest = {"dependencies": {"pip": ["Requests>=2", "numpy", 5, " "]}}
    (issue,) = requirements_issues(manifest, None)
    assert issue.code == "dependencies-pip-mismatch" and "no requirements.txt" in issue.message
    assert requirements_issues(manifest, "requests\nNumPy==1.26\n") == []  # names compare normalized
    (issue,) = requirements_issues(manifest, "requests\npefile\n")
    assert 'not in requirements.txt: "numpy"' in issue.message and 'not in dependencies.pip: "pefile"' in issue.message
    (issue,) = requirements_issues(manifest, "requests\n")
    assert "not in dependencies.pip" not in issue.message
    assert requirements_issues({"dependencies": {"pip": []}}, None) == []
    assert requirements_issues({"dependencies": {"pip": "requests"}}, None) == []
    assert requirements_issues({"dependencies": []}, None) == []
    assert all(issue.severity != INFO for issue in requirements_issues(manifest, "x\n"))


def test_long_blank_runs_are_parsed_quickly():
    started = time.perf_counter()
    blank_line = parse_requirements(" " * 1_000_000 + "x")
    no_operator = parse_requirements(("a" + " " * 8150 + "x\n") * 128)
    open_paren = parse_requirements(("a >=" + " " * 8000 + ")\n") * 128)
    if os.environ.get("PLUGIN_DEVKIT_PERF"):  # wall-clock bounds are opt-in: shared CI runners vary
        assert time.perf_counter() - started < 30
    assert [requirement.name for requirement in blank_line.requirements] == ["x"] and blank_line.problems == ()
    assert no_operator.requirements == () and [problem.kind for problem in no_operator.problems] == ["invalid"] * 128
    assert open_paren.requirements == () and [problem.kind for problem in open_paren.problems] == ["invalid"] * 128


def test_patterns_match_the_previous_patterns():
    rng = random.Random(3053)
    for _ in range(FUZZ_ITERATIONS):
        if rng.random() < 0.5:
            text = "".join(rng.choice(_EQUIVALENCE_ALPHABET) for _ in range(rng.randrange(0, 24)))
        else:
            text = "".join(rng.choice(_EQUIVALENCE_PIECES) for _ in range(rng.randrange(0, 8)))
        assert requirements_module._COMMENT.sub("", text) == _OLD_COMMENT.sub("", text), repr(text)
        old, new = _OLD_COMMENT.match(text), requirements_module._COMMENT.match(text)
        assert (old is None) == (new is None) and (old is None or old.group() == new.group()), repr(text)
        old, new = _OLD_DIRECT_REFERENCE.match(text), requirements_module._DIRECT_REFERENCE.match(text)
        assert (old is None) == (new is None) and (old is None or old.group() == new.group()), repr(text)
        old, new = _OLD_SPEC.fullmatch(text), requirements_module._SPEC.fullmatch(text.strip())
        assert (old is None) == (new is None) and (old is None or old.groups() == new.groups()), repr(text)


def test_fuzz_requirements_never_raise():
    rng = random.Random(42)
    alphabet = "ab1.<>=!~;()[],@ '\"#\\-\n\tpython_version os_name extra in not and or *+"
    for _ in range(FUZZ_ITERATIONS):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 80)))
        parsed = parse_requirements(text)
        assert all(problem.line >= 1 for problem in parsed.problems)
        requirements_issues({"dependencies": {"pip": ["a"]}}, text)
