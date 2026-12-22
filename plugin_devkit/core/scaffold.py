"""Generate a new Binary Ninja plugin repository with the full engineering layout.

:func:`generate_scaffold` returns ``{relative path: file content}`` and writes
nothing. The generated repository contains:

* ``__init__.py`` - the entry point, importing ``<pkg>.plugin`` relatively;
* ``<pkg>/core/`` - pure Python (errors, a bounds-checked ``ByteReader``, a
  function-summary model, and with the ``address`` feature a hex dump
  renderer/parser);
* ``<pkg>/bn_adapter.py`` and ``<pkg>/plugin.py`` (idempotent ``register()``);
* the test kit: a fake ``binaryninja`` module, ``conftest.py`` and tests for the
  manifest, registration under a random package name, the adapter and the core
  (with seeded 2000-iteration fuzz runs);
* ``plugin.json``, ``LICENSE`` (MIT), ``README.md``, ``pyproject.toml``,
  ``.gitignore``, ``.gitattributes`` (LF line endings on every platform) and, by
  feature, GitHub workflows (the release workflow calls the official
  ``Vector35/plugin_actions`` action; the CI workflow checks out the Author Devkit
  release :data:`DEVKIT_REF`) and ``requirements.txt``.

Plugin types select type-specific code: a ``ui`` plugin also gets a UI action
that imports ``binaryninjaui`` before ``PySide6``, and a fake ``binaryninjaui``
module for its tests.
"""

from __future__ import annotations

import datetime
import json
import keyword
import os
import re
import sys
import unicodedata
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from .errors import ParseError, ScaffoldError
from .fsutil import _WINDOWS_RESERVED, read_capped
from .issues import ERROR, WARNING
from .jsonsafe import dumps
from .linter import EXTENSION_MANAGER_INSTRUCTION, PLUGIN_TYPES, name_problems
from .requirements import BINARY_NINJA_PACKAGES, parse_requirements
from .textutil import BIDI_RE, CONTROL_RE, has_surrogates, normalize_newlines
from .versions import MAX_MANIFEST_VERSION_LENGTH, STRICT_VERSION_RE

__all__ = [
    "ALL_FEATURES",
    "DEFAULT_DESCRIPTION",
    "DEFAULT_MINIMUM_BUILD",
    "DEVKIT_REF",
    "FEATURES",
    "MIT_LICENSE",
    "author_problems",
    "build_manifest",
    "generate_scaffold",
    "license_text",
    "load_template",
    "package_name_problems",
    "parse_features",
    "parse_requirement_lines",
    "plugin_name_problems",
    "plugin_name_warnings",
    "render_template",
    "suggest_folder_name",
    "suggest_package_name",
]

FEATURES: Mapping[str, str] = MappingProxyType(
    {
        "settings": "a settings group with one boolean setting that the summary command reads",
        "background": "the summary command runs in a BackgroundTaskThread",
        "address": "an address command that shows a hex dump, with a round-trip hex dump parser",
        "release": ".github/workflows/release.yml: a release workflow that runs the official "
        "Vector35/plugin_actions action, started by hand from the Actions tab, after the tests pass",
        "ci": ".github/workflows/ci.yml, running the tests on Python 3.10 to 3.13 and linting the plugin "
        "with Author Devkit",
        "requirements": "requirements.txt, from which the Extension Manager installs Python dependencies",
    }
)
ALL_FEATURES: tuple[str, ...] = tuple(FEATURES)

DEFAULT_DESCRIPTION = "Summarize the functions of a binary view"
DEFAULT_VERSION = "1.0.0"
DEVKIT_REF = "1.1.2"
"""The Author Devkit release tag the generated CI checks out, so a generated plugin's CI does not run
whatever is on the devkit's main branch. It is a version spot: bump it with plugin.json and
``plugin_devkit.__version__``."""
DEFAULT_MINIMUM_BUILD = 10601
DEFAULT_TYPES: tuple[str, ...] = ("helper",)
MAX_AUTHOR_LENGTH = 128
MAX_DESCRIPTION_LENGTH = 256
MAX_BUILD = 1_000_000
MAX_TEMPLATE_BYTES = 1 << 20
MAX_PACKAGE_LENGTH = 64
MAX_REQUIREMENTS = 100
# The templates are data, kept outside core/ so that core/ contains only stdlib code.
TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")
RESERVED_PACKAGES = frozenset(
    {"binaryninja", "binaryninjaui", "conftest", "fake_binaryninja", "pip", "pytest", "setuptools", "test", "tests"}
)

MIT_LICENSE = """MIT License

Copyright (c) {year} {author}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

REQUIREMENTS_HEADER = """# Python packages the Extension Manager installs with pip when it installs this plugin.
# One requirement per line, for example: pefile>=2023.2.7
# Do not list binaryninja or binaryninjaui: Binary Ninja provides them.
"""

# (output path, template, condition that enables the file or None for always)
_FILES: tuple[tuple[str, str, str | None], ...] = (
    ("__init__.py", "root_init.py.tmpl", None),
    ("{pkg}/__init__.py", "pkg_init.py.tmpl", None),
    ("{pkg}/core/__init__.py", "core_init.py.tmpl", None),
    ("{pkg}/core/errors.py", "core_errors.py.tmpl", None),
    ("{pkg}/core/reader.py", "core_reader.py.tmpl", None),
    ("{pkg}/core/summary.py", "core_summary.py.tmpl", None),
    ("{pkg}/core/hexdump.py", "core_hexdump.py.tmpl", "address"),
    ("{pkg}/bn_adapter.py", "bn_adapter.py.tmpl", None),
    ("{pkg}/plugin.py", "plugin.py.tmpl", None),
    ("tests/conftest.py", "conftest.py.tmpl", None),
    ("tests/fake_binaryninja/binaryninja/__init__.py", "fake_binaryninja.py.tmpl", None),
    ("tests/fake_binaryninja/binaryninjaui/__init__.py", "fake_binaryninjaui.py.tmpl", "type_ui"),
    ("tests/test_core_reader.py", "test_core_reader.py.tmpl", None),
    ("tests/test_core_summary.py", "test_core_summary.py.tmpl", None),
    ("tests/test_core_hexdump.py", "test_core_hexdump.py.tmpl", "address"),
    ("tests/test_adapter.py", "test_adapter.py.tmpl", None),
    ("tests/test_manifest.py", "test_manifest.py.tmpl", None),
    ("tests/test_registration.py", "test_registration.py.tmpl", None),
    ("README.md", "README.md.tmpl", None),
    ("pyproject.toml", "pyproject.toml.tmpl", None),
    (".gitignore", "gitignore.tmpl", None),
    (".gitattributes", "gitattributes.tmpl", None),
    (".github/workflows/ci.yml", "ci.yml.tmpl", "ci"),
    (".github/workflows/release.yml", "release.yml.tmpl", "release"),
)

_DIRECTIVE = re.compile(r"[ \t]*@@(IF|ELSE|ENDIF)(?:[ \t]+(!?)([a-z][a-z0-9_]*))?@@[ \t]*")
_TOKEN = re.compile(r"@@([A-Z][A-Z0-9_]*)@@")
_PACKAGE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_WORDS = re.compile(r"[A-Za-z0-9]+")
TYPE_CONDITIONS: tuple[str, ...] = tuple(f"type_{plugin_type}" for plugin_type in PLUGIN_TYPES)
"""Template conditions that are true when the plugin has that type (``@@IF type_ui@@``)."""
_CONDITIONS = frozenset(FEATURES) | frozenset(TYPE_CONDITIONS)


# ------------------------------------------------------------------ validation


def plugin_name_problems(name: Any) -> list[str]:
    """Why ``name`` cannot be a plugin display name (empty when it can)."""
    problems = [issue.message for issue in name_problems(name) if issue.severity == ERROR or issue.code == "name-whitespace"]
    if type(name) is str:
        if "\\" in name:
            problems.append("the name must not contain a backslash (Binary Ninja menus use it as a separator)")
        if has_surrogates(name):
            problems.append("the name contains unpaired surrogate characters")
    return problems


def plugin_name_warnings(name: Any) -> list[str]:
    """Advice about a usable display name (for example words the Extension Manager makes redundant)."""
    return [
        issue.message
        for issue in name_problems(name)
        if issue.severity == WARNING and issue.code != "name-whitespace"
    ]


def parse_requirement_lines(text: str) -> tuple[str, ...]:
    """Split requirements typed on one line (separated by ``;`` or newlines) into lines.

    A ``;`` that starts an environment marker is kept when it is followed by a
    marker expression rather than a new requirement (``x; python_version < "3.11"``).
    """
    if type(text) is not str:
        raise ScaffoldError(["requirements must be text"])
    lines: list[str] = []
    for raw in normalize_newlines(text).split("\n"):
        parts = [part.strip() for part in raw.split(";")]
        current = ""
        for part in parts:
            if not part:
                continue
            if current and re.match(r"(?:python_|platform_|sys_platform|os_name|implementation_|extra\b)", part):
                current += "; " + part
                continue
            if current:
                lines.append(current)
            current = part
        if current:
            lines.append(current)
    return tuple(lines)


def _requirements_problems(requirements: Any, problems: list[str]) -> tuple[str, ...]:
    if requirements is None:
        return ()
    if isinstance(requirements, (str, bytes)) or not isinstance(requirements, (list, tuple)):
        problems.append("requirements must be a list of requirement strings")
        return ()
    lines = []
    for item in requirements:
        if type(item) is not str or not item.strip() or "\n" in item or "\r" in item:
            problems.append(f"the requirement {str(item)[:60]!r} must be one non-empty line")
            continue
        lines.append(item.strip())
    if len(lines) > MAX_REQUIREMENTS:
        problems.append(f"more than {MAX_REQUIREMENTS} requirements")
        return ()
    parsed = parse_requirements("\n".join(lines))
    for problem in parsed.problems:
        problems.append(f"requirement {lines[problem.line - 1][:60]!r}: {problem.message}")
    for requirement in parsed.requirements:
        if requirement.key in BINARY_NINJA_PACKAGES:
            problems.append(f"requirement {requirement.name!r}: Binary Ninja provides it; do not list it")
    return tuple(lines)


def package_name_problems(package: Any) -> list[str]:
    """Why ``package`` cannot be the Python package name (empty when it can)."""
    if type(package) is not str:
        return ["the package name must be a string"]
    if not _PACKAGE_RE.fullmatch(package):
        return [
            f"the package name {package[:80]!r} must be 1-{MAX_PACKAGE_LENGTH} characters of a-z, 0-9 and _, "
            "starting with a letter"
        ]
    if keyword.iskeyword(package) or keyword.issoftkeyword(package):
        return [f"the package name {package!r} is a Python keyword"]
    if package in sys.stdlib_module_names:
        return [f"the package name {package!r} would shadow the standard library module of that name"]
    if package in RESERVED_PACKAGES:
        return [f"the package name {package!r} is reserved"]
    if _WINDOWS_RESERVED.fullmatch(package):
        return [f"the package name {package!r} is a reserved Windows device name"]
    return []


def author_problems(author: Any) -> list[str]:
    if type(author) is not str:
        return ["the author must be a string"]
    if not author.strip():
        return ["the author is empty"]
    problems = []
    if len(author) > MAX_AUTHOR_LENGTH:
        problems.append(f"the author is longer than {MAX_AUTHOR_LENGTH} characters")
    if author != author.strip():
        problems.append("the author has leading or trailing whitespace")
    if CONTROL_RE.search(author) or BIDI_RE.search(author) or has_surrogates(author):
        problems.append("the author contains control, bidirectional or surrogate characters")
    return problems


def _description_problems(description: Any) -> list[str]:
    if type(description) is not str:
        return ["the description must be a string"]
    if not description.strip():
        return ["the description is empty"]
    problems = []
    if len(description) > MAX_DESCRIPTION_LENGTH:
        problems.append(f"the description is longer than {MAX_DESCRIPTION_LENGTH} characters")
    if CONTROL_RE.search(description) or BIDI_RE.search(description) or has_surrogates(description):
        problems.append("the description contains line breaks, control, bidirectional or surrogate characters")
    return problems


def _feature_problems(features: Any, problems: list[str]) -> frozenset[str]:
    if isinstance(features, (str, bytes)) or not isinstance(features, (list, tuple, set, frozenset)):
        problems.append("features must be a list of feature names")
        return frozenset()
    selected = set()
    for feature in features:
        if type(feature) is not str or feature not in FEATURES:
            problems.append(f"unknown feature {str(feature)[:40]!r}; choose from {', '.join(FEATURES)}")
        else:
            selected.add(feature)
    return frozenset(selected)


def _types_problems(types: Any, problems: list[str]) -> tuple[str, ...]:
    if types is None:
        return DEFAULT_TYPES
    if isinstance(types, (str, bytes)) or not isinstance(types, (list, tuple)) or not types:
        problems.append("plugin types must be a non-empty list")
        return DEFAULT_TYPES
    result = []
    for item in types:
        if type(item) is not str or item not in PLUGIN_TYPES:
            problems.append(f"unknown plugin type {str(item)[:40]!r}; choose from {', '.join(PLUGIN_TYPES)}")
        elif item not in result:
            result.append(item)
    return tuple(result) or DEFAULT_TYPES


def parse_features(text: str) -> tuple[str, ...]:
    """Parse ``"settings, ci"``-style input: empty or ``all`` selects every feature,
    ``none`` selects none. Raises :class:`ScaffoldError` for unknown names."""
    if type(text) is not str:
        raise ScaffoldError(["features must be text"])
    tokens = [token for token in re.split(r"[\s,;]+", text.strip().lower()) if token]
    if not tokens or "all" in tokens:
        return ALL_FEATURES
    if tokens == ["none"]:
        return ()
    unknown = [token for token in tokens if token not in FEATURES]
    if unknown:
        raise ScaffoldError(
            [f"unknown feature {token[:40]!r}; choose from {', '.join(FEATURES)}, all or none" for token in unknown]
        )
    return tuple(feature for feature in FEATURES if feature in tokens)


# ------------------------------------------------------------------ suggestions


def _words(name: Any) -> list[str]:
    text = unicodedata.normalize("NFKD", str(name)[:256]).encode("ascii", "ignore").decode("ascii")
    return [word.lower() for word in _WORDS.findall(_CAMEL.sub(" ", text))]


def suggest_package_name(plugin_name: str) -> str:
    """A valid package name derived from a display name (``"My Tool"`` -> ``"my_tool"``)."""
    candidate = "_".join(_words(plugin_name))[:MAX_PACKAGE_LENGTH].strip("_")
    if not candidate:
        return "my_tool"
    if not candidate[0].isalpha():
        candidate = ("p_" + candidate)[:MAX_PACKAGE_LENGTH].rstrip("_")
    if package_name_problems(candidate):
        candidate = candidate[: MAX_PACKAGE_LENGTH - 3].rstrip("_") + "_bn"
    return candidate if not package_name_problems(candidate) else "my_tool"


def suggest_folder_name(plugin_name: str) -> str:
    """A repository folder name derived from a display name (``"My Tool"`` -> ``"my-tool"``)."""
    candidate = "-".join(_words(plugin_name))[:64].strip("-")
    return candidate or "my-tool"


# ------------------------------------------------------------------- templates


def load_template(name: str) -> str:
    """The text of a bundled template, with LF line endings."""
    if not re.fullmatch(r"[A-Za-z0-9_.]+\.tmpl", name):
        raise ScaffoldError([f"invalid template name {name!r}"])
    path = os.path.join(TEMPLATE_DIR, name)
    try:
        return normalize_newlines(read_capped(path, MAX_TEMPLATE_BYTES).decode("utf-8"))
    except (OSError, ParseError, UnicodeDecodeError) as exc:
        raise ScaffoldError([f"template {name} cannot be read: {exc}"]) from None


def render_template(text: str, values: Mapping[str, str], features: Iterable[str]) -> str:
    """Expand ``@@IF condition@@``/``@@IF !condition@@``/``@@ELSE@@``/``@@ENDIF@@`` lines,
    then replace ``@@NAME@@`` tokens with ``values`` (in one pass). A condition is
    a feature name or a plugin type condition such as ``type_ui``."""
    enabled = frozenset(features)
    output: list[str] = []
    stack: list[tuple[bool, bool, bool]] = []  # (parent active, condition, in else)
    active = True
    for number, line in enumerate(text.split("\n"), 1):
        directive = _DIRECTIVE.fullmatch(line)
        if directive is None:
            if active:
                output.append(line)
            continue
        kind, negate, feature = directive.groups()
        if kind == "IF":
            if feature is None or feature not in _CONDITIONS:
                raise ScaffoldError([f"template line {number}: unknown feature in {line.strip()!r}"])
            condition = (feature in enabled) != (negate == "!")
            stack.append((active, condition, False))
            active = active and condition
        elif kind == "ELSE":
            if feature is not None or not stack or stack[-1][2]:
                raise ScaffoldError([f"template line {number}: unexpected @@ELSE@@"])
            parent, condition, _ = stack.pop()
            stack.append((parent, condition, True))
            active = parent and not condition
        else:
            if feature is not None or not stack:
                raise ScaffoldError([f"template line {number}: unexpected @@ENDIF@@"])
            active = stack.pop()[0]
    if stack:
        raise ScaffoldError(["template has an @@IF@@ without @@ENDIF@@"])

    def substitute(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise ScaffoldError([f"template uses the unknown value @@{key}@@"])
        return values[key]

    return _TOKEN.sub(substitute, "\n".join(output))


def _python_literal(text: str) -> str:
    # An ASCII-only JSON string literal is also a valid Python string literal.
    return json.dumps(text, ensure_ascii=True)


def license_text(year: int, author: str) -> str:
    return MIT_LICENSE.format(year=year, author=author)


def build_manifest(
    plugin_name: str,
    author: str,
    description: str,
    version: str,
    minimum_build: int,
    plugin_types: tuple[str, ...],
    license_body: str,
) -> dict[str, Any]:
    """The plugin.json content, keys in the order of the official template.

    ``installinstructions`` holds, for every platform, only the sentence that
    points to the Extension Manager (the field is not shown since Binary Ninja
    4.1, so it carries no install notes), and ``dependencies`` is empty: the
    Extension Manager installs Python dependencies from requirements.txt.
    """
    platforms = ["Darwin", "Linux", "Windows"]
    return {
        "pluginmetadataversion": 2,
        "name": plugin_name,
        "type": list(plugin_types),
        "api": ["python3"],
        "description": description,
        "longdescription": "",
        "license": {"name": "MIT", "text": license_body},
        "platforms": platforms,
        "installinstructions": {platform: EXTENSION_MANAGER_INSTRUCTION for platform in platforms},
        "dependencies": {},
        "version": version,
        "author": author,
        "minimumbinaryninjaversion": minimum_build,
    }


# -------------------------------------------------------------------- generate


def generate_scaffold(
    plugin_name: str,
    pkg_name: str,
    author: str,
    features: list[str],
    *,
    description: str = DEFAULT_DESCRIPTION,
    version: str = DEFAULT_VERSION,
    year: int | None = None,
    minimum_build: int = DEFAULT_MINIMUM_BUILD,
    plugin_types: list[str] | None = None,
    requirements: list[str] | None = None,
) -> dict[str, str]:
    """``{relative path: content}`` for a new plugin repository, sorted by path.

    ``features`` selects optional parts (see :data:`FEATURES`). ``year`` (for
    LICENSE) defaults to the current year. ``requirements`` lists PEP 508
    requirements for requirements.txt (giving any selects the ``requirements``
    feature). Raises :class:`ScaffoldError` listing every invalid input; the
    same inputs always produce the same files.
    """
    problems: list[str] = []
    problems += plugin_name_problems(plugin_name)
    problems += package_name_problems(pkg_name)
    problems += author_problems(author)
    selected = _feature_problems(features, problems)
    problems += _description_problems(description)
    if type(version) is not str or not STRICT_VERSION_RE.fullmatch(version):
        problems.append("the version must look like MAJOR.MINOR[.PATCH], for example 1.0.0")
    elif len(version) > MAX_MANIFEST_VERSION_LENGTH:
        problems.append(f"the version is longer than {MAX_MANIFEST_VERSION_LENGTH} characters")
    if year is None:
        year = datetime.date.today().year
    if type(year) is not int or not 1970 <= year <= 9999:
        problems.append("the year must be an integer from 1970 to 9999")
    if type(minimum_build) is not int or not 0 <= minimum_build <= MAX_BUILD:
        problems.append(f"the minimum build must be an integer from 0 to {MAX_BUILD}")
    types = _types_problems(plugin_types, problems)
    requirement_lines = _requirements_problems(requirements, problems)
    if problems:
        raise ScaffoldError(problems)
    if requirement_lines:
        selected = selected | {"requirements"}
    enabled = selected | {f"type_{plugin_type}" for plugin_type in types}

    license_body = license_text(year, author)
    values = {
        "NAME": plugin_name,
        "NAME_PY": _python_literal(plugin_name),
        "MENU_PY": _python_literal(plugin_name + "\\"),
        "PKG": pkg_name,
        "DESCRIPTION": description,
        "VERSION_PY": _python_literal(version),
        "DEVKIT_REF": DEVKIT_REF,
    }
    files: dict[str, str] = {}
    for pattern, template, feature in _FILES:
        if feature is not None and feature not in enabled:
            continue
        files[pattern.format(pkg=pkg_name)] = render_template(load_template(template), values, enabled)
    if "requirements" in selected:
        files["requirements.txt"] = REQUIREMENTS_HEADER + "".join(line + "\n" for line in requirement_lines)
    files["LICENSE"] = license_body
    files["plugin.json"] = dumps(
        build_manifest(plugin_name, author, description, version, minimum_build, types, license_body)
    )
    return dict(sorted(files.items()))
