"""requirements.txt: pip's file format, PEP 508 requirements and PEP 440 specifiers."""

from __future__ import annotations

import random

import pytest
from devkit_helpers import FUZZ_ITERATIONS

from plugin_devkit.core.errors import LimitError, ParseError
from plugin_devkit.core.issues import ERROR, INFO, WARNING
from plugin_devkit.core.requirements import (
    normalize_name,
    parse_marker,
    parse_requirement,
    parse_requirements,
    requirements_issues,
)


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
        # Examples from PEP 508.
        ("A", "A", (), (), "", ""),
        ("A.B-C_D", "A.B-C_D", (), (), "", ""),
        ("aa", "aa", (), (), "", ""),
        ("name", "name", (), (), "", ""),
        ("name<=1", "name", (), (("<=", "1"),), "", ""),
        ("name>=3", "name", (), ((">=", "3"),), "", ""),
        ("name>=3,", None, None, None, None, None),
        ("name@http://foo.com", "name", (), (), "http://foo.com", ""),
        ("name [fred,bar] @ http://foo.com ; python_version=='2.7'", "name", ("fred", "bar"), (), "http://foo.com", "python_version=='2.7'"),
        ("name[quux, strange];python_version<'2.7' and platform_version=='2'", "name", ("quux", "strange"), (), "", "python_version<'2.7' and platform_version=='2'"),
        ("name; os_name=='a' or os_name=='b'", "name", (), (), "", "os_name=='a' or os_name=='b'"),
        ("name; os_name=='a' and os_name=='b' or os_name=='c'", "name", (), (), "", "os_name=='a' and os_name=='b' or os_name=='c'"),
        ("name; os_name=='a' and (os_name=='b' or os_name=='c')", "name", (), (), "", "os_name=='a' and (os_name=='b' or os_name=='c')"),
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


def test_fuzz_requirements_never_raise():
    rng = random.Random(42)
    alphabet = "ab1.<>=!~;()[],@ '\"#\\-\n\tpython_version os_name extra in not and or *+"
    for _ in range(FUZZ_ITERATIONS):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 80)))
        parsed = parse_requirements(text)
        assert all(problem.line >= 1 for problem in parsed.problems)
        requirements_issues({"dependencies": {"pip": ["a"]}}, text)
