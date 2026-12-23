"""``requirements.txt``: the file the Extension Manager installs Python dependencies from.

:func:`parse_requirements` reads the pip requirements-file format (comments,
``\\`` line continuations, options, per-requirement ``--hash`` options) and
parses every requirement as a PEP 508 dependency specifier: name, extras,
PEP 440 version specifiers or a direct ``@ URL`` reference, and environment
markers. :func:`requirements_issues` turns the result into findings and compares
it with ``dependencies.pip`` in plugin.json. Malformed input never raises: it
becomes a finding with the line number. Every scan is linear and capped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .errors import LimitError, ParseError
from .issues import ERROR, WARNING, Issue
from .values import quote

__all__ = [
    "MAX_REQUIREMENTS_BYTES",
    "REQUIREMENTS",
    "Requirement",
    "RequirementsFile",
    "normalize_name",
    "parse_marker",
    "parse_requirement",
    "parse_requirements",
    "requirements_issues",
]

REQUIREMENTS = "requirements.txt"
MAX_REQUIREMENTS_BYTES = 1 << 20
MAX_LINES = 20_000
MAX_LINE = 8192
MAX_REQUIREMENTS = 5000
MAX_MARKER_DEPTH = 32
MAX_REPORTED = 50

# A run of blanks is entered only at its start, so re.sub does not retry (and backtrack) from every
# blank inside a long run; the leftmost match is the same as with r"(^|\s+)#.*$".
_COMMENT = re.compile(r"(^|(?<!\s)\s+)#.*$")
_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._\-]*[A-Za-z0-9])?")
_NORMALIZE = re.compile(r"[-_.]+")
_RELEASE = r"[0-9]+(?:\.[0-9]+)*"
_PEP440 = (
    r"v?(?:[0-9]+!)?" + _RELEASE + r"(?:[-_.]?(?:alpha|a|beta|b|preview|pre|c|rc)[-_.]?[0-9]*)?"
    r"(?:-[0-9]+|[-_.]?(?:post|rev|r)[-_.]?[0-9]*)?(?:[-_.]?dev[-_.]?[0-9]*)?"
)
_VERSION = re.compile(_PEP440 + r"(?:\+[a-z0-9]+(?:[-_.][a-z0-9]+)*)?", re.IGNORECASE)
_VERSION_NO_LOCAL = re.compile(_PEP440, re.IGNORECASE)
_WILDCARD = re.compile(r"v?(?:[0-9]+!)?" + _RELEASE + r"\.\*", re.IGNORECASE)
# Matched against a stripped part (str.strip and \s agree on what is blank), so no two blank runs touch.
_SPEC = re.compile(r"(~=|===|==|!=|<=|>=|<|>)\s*([^\s,;()]*)")
_MARKER_TOKEN = re.compile(
    r"\s*(?:(?P<op><=|>=|!=|===|==|~=|<|>)|(?P<paren>[()])|(?P<string>'[^']*'|\"[^\"]*\")|(?P<word>[A-Za-z_][A-Za-z0-9_.]*))"
)
MARKER_VARIABLES = frozenset(
    {
        "python_version",
        "python_full_version",
        "os_name",
        "sys_platform",
        "platform_release",
        "platform_system",
        "platform_version",
        "platform_machine",
        "platform_python_implementation",
        "implementation_name",
        "implementation_version",
        "extra",
        "extras",
        "dependency_groups",
        # deprecated PEP 345 spellings, still accepted by pip
        "os.name",
        "sys.platform",
        "platform.version",
        "platform.machine",
        "platform.python_implementation",
        "python_implementation",
    }
)
_VCS = re.compile(r"(?:git|hg|svn|bzr)\+", re.IGNORECASE)
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://")
_ARCHIVE = re.compile(r"\.(?:whl|zip|tar\.gz|tgz|tar\.bz2|tar\.xz|tar)$", re.IGNORECASE)
_DIRECT_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]*\s*(?:\[[^\]]*\]\s*)?@")
_HARMLESS_OPTIONS = frozenset({"--hash"})
BINARY_NINJA_PACKAGES = frozenset({"binaryninja", "binaryninjaui"})


@dataclass(frozen=True)
class Requirement:
    """One PEP 508 requirement. ``key`` is the PEP 503 normalized name."""

    name: str
    key: str
    extras: tuple[str, ...]
    specifiers: tuple[tuple[str, str], ...]
    url: str
    marker: str
    line: int


@dataclass(frozen=True)
class Problem:
    """``kind`` is ``invalid``, ``option`` or ``location``."""

    line: int
    kind: str
    message: str


@dataclass(frozen=True)
class RequirementsFile:
    requirements: tuple[Requirement, ...]
    problems: tuple[Problem, ...]


def normalize_name(name: str) -> str:
    """The PEP 503 normalized form of a project name (``Foo.Bar_baz`` -> ``foo-bar-baz``)."""
    return _NORMALIZE.sub("-", name).lower()


# --------------------------------------------------------------------- markers


def _marker_tokens(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    length = len(text)
    while position < length:
        if text[position:].strip() == "":
            break
        match = _MARKER_TOKEN.match(text, position)
        if match is None or match.end() == position:
            raise ParseError(f"unexpected {text[position:].strip()[:20]!r} in the environment marker")
        kind = match.lastgroup or ""
        tokens.append((kind, match.group(kind)))
        position = match.end()
    return tokens


class _MarkerParser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.index = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise ParseError("the environment marker ends too early")
        self.index += 1
        return token

    def expression(self, depth: int) -> None:
        if depth > MAX_MARKER_DEPTH:
            raise LimitError("the environment marker nests too deeply")
        self.conjunction(depth)
        while self.peek() == ("word", "or"):
            self.index += 1
            self.conjunction(depth)

    def conjunction(self, depth: int) -> None:
        self.comparison(depth)
        while self.peek() == ("word", "and"):
            self.index += 1
            self.comparison(depth)

    def value(self) -> None:
        kind, text = self.take()
        if kind == "string":
            return
        if kind == "word" and text in MARKER_VARIABLES:
            return
        if kind == "word":
            raise ParseError(f"{text[:40]!r} is not an environment marker variable")
        raise ParseError(f"expected a marker variable or a quoted string, not {text[:20]!r}")

    def comparison(self, depth: int) -> None:
        token = self.peek()
        if token == ("paren", "("):
            self.index += 1
            self.expression(depth + 1)
            if self.take() != ("paren", ")"):
                raise ParseError("an environment marker has an unclosed parenthesis")
            return
        self.value()
        kind, text = self.take()
        if kind == "word" and text == "not":
            if self.take() != ("word", "in"):
                raise ParseError("expected 'in' after 'not' in the environment marker")
        elif not (kind == "op" or (kind == "word" and text == "in")):
            raise ParseError(f"expected a comparison operator, not {text[:20]!r}")
        self.value()


def parse_marker(text: str) -> str:
    """Validate a PEP 508 environment marker; returns it stripped, :class:`ParseError` if malformed."""
    if type(text) is not str or len(text) > MAX_LINE:
        raise ParseError("the environment marker is too long")
    parser = _MarkerParser(_marker_tokens(text))
    if not parser.tokens:
        raise ParseError("the environment marker after ';' is empty")
    parser.expression(0)
    if parser.peek() is not None:
        raise ParseError(f"unexpected {parser.peek()[1][:20]!r} in the environment marker")  # type: ignore[index]
    return text.strip()


# ---------------------------------------------------------------- requirements


def _check_specifier(operator: str, version: str) -> None:
    if not version:
        raise ParseError(f"{operator} needs a version")
    if operator == "===":
        return
    if operator in ("==", "!=") and version.endswith(".*"):
        if not _WILDCARD.fullmatch(version):
            raise ParseError(f"{version[:40]!r} is not a valid version prefix")
        return
    if operator == "~=":
        if not _VERSION_NO_LOCAL.fullmatch(version) or "." not in version.split("+")[0].lstrip("v"):
            raise ParseError(f"~= needs a version with at least two parts, not {version[:40]!r}")
        return
    pattern = _VERSION if operator in ("==", "!=") else _VERSION_NO_LOCAL
    if not pattern.fullmatch(version):
        raise ParseError(f"{version[:40]!r} is not a valid PEP 440 version for {operator}")


def _specifiers(text: str) -> tuple[tuple[str, str], ...]:
    body = text.strip()
    if body.startswith("("):
        if not body.endswith(")"):
            raise ParseError("the version specifiers have an unclosed parenthesis")
        body = body[1:-1]
    if not body.strip():
        return ()
    result = []
    for part in body.split(","):
        match = _SPEC.fullmatch(part.strip())
        if match is None:
            raise ParseError(f"{part.strip()[:40]!r} is not a version specifier such as >=1.0")
        _check_specifier(match.group(1), match.group(2))
        result.append((match.group(1), match.group(2)))
    return tuple(result)


def parse_requirement(text: str, line: int = 1) -> Requirement:
    """Parse one PEP 508 requirement (``name[extras] specifiers ; marker``)."""
    if type(text) is not str or len(text) > MAX_LINE:
        raise ParseError("the requirement is too long")
    body, _, marker = text.partition(";")
    stripped = body.strip()
    name_match = _NAME.match(stripped)
    if name_match is None:
        raise ParseError(f"{stripped[:40]!r} does not start with a project name")
    name = name_match.group()
    rest = stripped[name_match.end() :].lstrip()
    extras: tuple[str, ...] = ()
    if rest.startswith("["):
        close = rest.find("]")
        if close < 0:
            raise ParseError("the extras have no closing ']'")
        items = [item.strip() for item in rest[1:close].split(",")]
        if items == [""]:
            items = []
        for item in items:
            if not _NAME.fullmatch(item):
                raise ParseError(f"{item[:40]!r} is not a valid extra name")
        extras = tuple(items)
        rest = rest[close + 1 :].lstrip()
    url = ""
    specifiers: tuple[tuple[str, str], ...] = ()
    if rest.startswith("@"):
        url = rest[1:].strip()
        if not url or any(char.isspace() for char in url):
            raise ParseError("a direct reference needs one URL after '@'")
        if marker and not body.endswith((" ", "\t")):
            raise ParseError("put a space before the ';' that follows a URL")
    else:
        specifiers = _specifiers(rest)
    marker_text = parse_marker(marker) if ";" in text else ""
    return Requirement(name, normalize_name(name), extras, specifiers, url, marker_text, line)


def _logical_lines(text: str) -> list[tuple[int, str]]:
    """pip's line handling: continuation lines are joined, comments removed."""
    lines = text.split("\n")
    if len(lines) > MAX_LINES:
        raise LimitError(f"requirements.txt has more than {MAX_LINES} lines")
    joined: list[tuple[int, str]] = []
    pending: list[str] = []
    first = 0
    for number, raw in enumerate(lines, 1):
        line = raw.rstrip("\r")
        if not line.endswith("\\") or _COMMENT.match(line):
            if _COMMENT.match(line):
                line = " " + line
            if pending:
                pending.append(line)
                joined.append((first, "".join(pending)))
                pending = []
            else:
                joined.append((number, line))
        else:
            if not pending:
                first = number
            pending.append(line[:-1])
    if pending:
        joined.append((first, "".join(pending)))
    return [(number, _COMMENT.sub("", line).strip()) for number, line in joined]


def _location_problem(token: str) -> str | None:
    if _VCS.match(token):
        return f"{quote(token)} installs from a version control system, which needs that tool on the user's machine"
    if token.lower().startswith("file:"):
        return f"{quote(token)} is a local file, which does not exist on the user's machine"
    if _SCHEME.match(token):
        return None
    if token.startswith((".", "/", "\\", "~")) or re.match(r"[A-Za-z]:[\\/]", token) or _ARCHIVE.search(token):
        return f"{quote(token)} is a local path, which does not exist on the user's machine"
    return None


def parse_requirements(text: str) -> RequirementsFile:
    """Parse a whole requirements file; never raises for malformed content."""
    requirements: list[Requirement] = []
    problems: list[Problem] = []
    try:
        lines = _logical_lines(str.__str__(text))
    except LimitError as exc:
        return RequirementsFile((), (Problem(1, "invalid", exc.message),))
    for number, line in lines:
        if not line:
            continue
        if len(line) > MAX_LINE:
            problems.append(Problem(number, "invalid", f"the line is longer than {MAX_LINE} characters"))
            continue
        if line.startswith("-"):
            option = line.split("=", 1)[0].split()[0]
            problems.append(
                Problem(
                    number,
                    "option",
                    f"the pip option {quote(option)} is not supported when the Extension Manager installs "
                    "dependencies; list plain requirements such as name>=1.0",
                )
            )
            continue
        tokens = line.split(" ")
        spec_tokens: list[str] = []
        options: list[str] = []
        for token in tokens:
            if options or token.startswith("-") and spec_tokens:
                options.append(token)
            else:
                spec_tokens.append(token)
        for option in options:
            name = option.split("=", 1)[0]
            if name.startswith("-") and name not in _HARMLESS_OPTIONS:
                problems.append(
                    Problem(number, "option", f"the per-requirement option {quote(name)} is not supported here")
                )
        spec = " ".join(spec_tokens).strip()
        target = spec.split(";")[0].strip()
        location = None if _DIRECT_REFERENCE.match(target) else _location_problem(target)
        if location is not None:
            problems.append(Problem(number, "location", location))
            continue
        if _SCHEME.match(target):
            continue  # a plain URL of a distribution archive: pip installs it, and it names no project
        try:
            requirement = parse_requirement(spec, number)
        except ParseError as exc:
            problems.append(Problem(number, "invalid", exc.message))
            continue
        if requirement.url:
            reference = _location_problem(requirement.url)
            if reference is not None:
                problems.append(Problem(number, "location", reference))
        if len(requirements) >= MAX_REQUIREMENTS:
            problems.append(Problem(number, "invalid", f"more than {MAX_REQUIREMENTS} requirements"))
            break
        requirements.append(requirement)
    return RequirementsFile(tuple(requirements), tuple(problems))


# --------------------------------------------------------------------- findings


def _pip_keys(entries: Any) -> list[str] | None:
    if type(entries) is not list:
        return None
    keys = []
    for entry in entries[:MAX_REQUIREMENTS]:
        if type(entry) is not str:
            continue
        match = _NAME.match(entry.strip())
        if match is not None:
            keys.append(normalize_name(match.group()))
    return keys


def requirements_issues(manifest: Any, text: str | None, field: str = REQUIREMENTS) -> list[Issue]:
    """Findings for requirements.txt (``None`` when it does not exist) and its
    agreement with ``dependencies.pip`` in ``manifest``."""
    issues: list[Issue] = []
    keys: list[str] = []
    if text is not None:
        parsed = parse_requirements(text)
        codes = {"invalid": ERROR, "option": WARNING, "location": WARNING}
        names = {"invalid": "requirements-invalid", "option": "requirements-unsupported-option", "location": "requirements-unsupported-option"}
        for problem in parsed.problems[:MAX_REPORTED]:
            message = problem.message if problem.kind != "invalid" else f"invalid requirement: {problem.message}"
            issues.append(Issue(field, message, codes[problem.kind], names[problem.kind], problem.line))
        unlisted = parsed.problems[MAX_REPORTED:]
        if unlisted:
            # Keep the worst severity of what was left out, so a dropped invalid line still fails the check.
            kind = "invalid" if any(problem.kind == "invalid" for problem in unlisted) else unlisted[0].kind
            issues.append(
                Issue(
                    field,
                    f"{len(unlisted)} more requirements.txt problems were not listed (from line {unlisted[0].line})",
                    codes[kind],
                    names[kind],
                )
            )
        for requirement in parsed.requirements:
            if requirement.key in BINARY_NINJA_PACKAGES:
                issues.append(
                    Issue(
                        field,
                        f"{quote(requirement.name)} is provided by Binary Ninja itself; remove it, pip would "
                        "install an unrelated package from PyPI",
                        ERROR,
                        "requirements-binaryninja",
                        requirement.line,
                    )
                )
            keys.append(requirement.key)
    dependencies = manifest.get("dependencies") if type(manifest) is dict else None
    pip = _pip_keys(dependencies.get("pip")) if type(dependencies) is dict else None
    if pip:
        if text is None:
            issues.append(
                Issue(
                    "dependencies.pip",
                    "dependencies.pip lists packages, but there is no requirements.txt; the Extension Manager "
                    "installs Python dependencies only from requirements.txt",
                    WARNING,
                    "dependencies-pip-mismatch",
                )
            )
        else:
            if len(dependencies["pip"]) > MAX_REQUIREMENTS:
                # Only said where the comparison ran; plugin.json's own list cap is the linter's note.
                issues.append(
                    Issue(
                        "dependencies.pip",
                        f"dependencies.pip has {len(dependencies['pip'])} entries; only the first {MAX_REQUIREMENTS} "
                        "were compared with requirements.txt",
                        WARNING,
                        "list-too-long",
                    )
                )
            missing = sorted(set(pip) - set(keys))
            extra = sorted(set(keys) - set(pip))
            if missing or extra:
                parts = []
                if missing:
                    parts.append(f"not in requirements.txt: {', '.join(quote(key) for key in missing[:10])}")
                if extra:
                    parts.append(f"not in dependencies.pip: {', '.join(quote(key) for key in extra[:10])}")
                issues.append(
                    Issue(
                        "dependencies.pip",
                        f"dependencies.pip and requirements.txt disagree ({'; '.join(parts)}); the Extension "
                        "Manager installs what requirements.txt lists",
                        WARNING,
                        "dependencies-pip-mismatch",
                    )
                )
    return issues
