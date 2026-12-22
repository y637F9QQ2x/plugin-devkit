"""Lint a plugin.json manifest against the Binary Ninja Extension Manager rules.

:func:`lint_manifest` checks the metadata-version-2 schema the way the official
tools validate it (``generate_plugininfo.py`` of Vector35/community-plugins and
the Vector35/plugin_actions release action): the keys a release is refused
without, their JSON types, the length limits that make an import fail
(``name`` 64, ``description`` 256, ``author`` 128, ``version`` 16,
``license.name`` 128 characters), allowed ``type``/``api``/``platforms``
values, the version format and integer build numbers. It recognizes what the
release action repairs (the legacy ``{"plugin": {...}}`` nesting, the
camelCase ``minimumBinaryNinjaVersion``, a missing ``pluginmetadataversion``)
and explains it. Cross-file rules: ``license.text`` must match the LICENSE
file, and the text the Extension Manager displays (``longdescription`` when it
has 100 or more characters, README.md otherwise) must use absolute image and
link URLs. It accepts any input and never raises.
"""

from __future__ import annotations

import difflib
import re
from types import MappingProxyType
from typing import Any

from .issues import ERROR, INFO, WARNING, Issue, cap
from .licenses import license_name_issues
from .markdown import display_issues
from .requirements import requirements_issues
from .textutil import BIDI_RE, CONTROL_RE, decode_text, has_surrogates, normalize_newlines
from .values import json_type, quote, show, to_plain
from .versions import MAX_MANIFEST_VERSION_LENGTH, check_version

__all__ = [
    "API_VALUES",
    "DEPENDENCY_KEYS",
    "DEPRECATED_SPELLINGS",
    "EXTENSION_MANAGER_INSTRUCTION",
    "FORBIDDEN_NAME_WORDS",
    "KNOWN_KEYS",
    "LICENSE",
    "LONGDESCRIPTION_MIN",
    "LintError",
    "MANIFEST",
    "MAX_AUTHOR_LENGTH",
    "MAX_DESCRIPTION_LENGTH",
    "MAX_LICENSE_NAME_LENGTH",
    "MAX_NAME_LENGTH",
    "NOT_CHECKED",
    "OPTIONAL_KEYS",
    "PLATFORMS",
    "PLUGIN_TYPES",
    "README",
    "RECOMMENDED_KEYS",
    "REQUIRED_KEYS",
    "displayed_text",
    "lint_manifest",
    "name_problems",
]

LintError = Issue
"""The linter's finding type: ``LintError(field, message, severity)``."""

MANIFEST = "plugin.json"
LICENSE = "LICENSE"
README = "README.md"

REQUIRED_KEYS: tuple[str, ...] = (
    "name",
    "api",
    "description",
    "longdescription",
    "license",
    "version",
    "author",
    "minimumbinaryninjaversion",
)
"""Keys without which the release action or the Extension Manager refuses the plugin."""

RECOMMENDED_KEYS: tuple[str, ...] = ("pluginmetadataversion", "type", "platforms")
"""Keys the consumers fill in with a default when they are missing."""

OPTIONAL_KEYS: tuple[str, ...] = ("installinstructions", "dependencies", "maximumbinaryninjaversion")
KNOWN_KEYS: tuple[str, ...] = (
    "pluginmetadataversion",
    "name",
    "type",
    "api",
    "description",
    "longdescription",
    "license",
    "platforms",
    "installinstructions",
    "dependencies",
    "version",
    "author",
    "minimumbinaryninjaversion",
    "maximumbinaryninjaversion",
)
DEPRECATED_SPELLINGS = MappingProxyType({"minimumBinaryNinjaVersion": "minimumbinaryninjaversion"})
PLUGIN_TYPES: tuple[str, ...] = ("core", "ui", "architecture", "binaryview", "helper", "sync")
API_VALUES: tuple[str, ...] = ("python3",)
PLATFORMS: tuple[str, ...] = ("Darwin", "Linux", "Windows")
DEPENDENCY_KEYS: tuple[str, ...] = ("pip", "apt", "installers", "other")
LICENSE_KEYS: tuple[str, ...] = ("name", "text")
FORBIDDEN_NAME_WORDS: tuple[str, ...] = ("Binary Ninja", "Binja", "plugin", "extension")
EXTENSION_MANAGER_INSTRUCTION = "Install via the Extension Manager (Plugins > Manage Extensions)."
"""An ``installinstructions`` text that only points to the Extension Manager (not reported as obsolete)."""
MAX_NAME_LENGTH = 64
MAX_DESCRIPTION_LENGTH = 256
MAX_AUTHOR_LENGTH = 128
MAX_LICENSE_NAME_LENGTH = 128
LONGDESCRIPTION_MIN = 100
"""The Extension Manager displays ``longdescription`` only when it has at least
this many characters; otherwise it displays README.md."""
MAX_LIST_ITEMS = 256
MAX_UNKNOWN_KEYS = 100
MAX_UNICODE_REPORTS = 20
SUSPICIOUS_BUILD_BELOW = 1000
SUSPICIOUS_BUILD_ABOVE = 1_000_000

NOT_CHECKED = object()
"""Pass as ``requirements_text`` to skip the requirements.txt checks."""

_MISSING = object()
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_FORBIDDEN = (
    ("Binary Ninja", re.compile(r"binary[\s_.\-]*ninja", re.IGNORECASE)),
    ("Binja", re.compile(r"binja", re.IGNORECASE)),
    # \s as well: the camel-case split turns "PlugIn" into "Plug In" before matching.
    ("plugin", re.compile(r"(?<![a-z0-9])plug[\s\-_.]?ins?(?![a-z0-9])", re.IGNORECASE)),
    ("extension", re.compile(r"(?<![a-z0-9])extensions?(?![a-z0-9])", re.IGNORECASE)),
)
_PLATFORM_ALIASES = MappingProxyType(
    {
        "darwin": "Darwin",
        "macos": "Darwin",
        "mac": "Darwin",
        "osx": "Darwin",
        "macosx": "Darwin",
        "linux": "Linux",
        "windows": "Windows",
        "win": "Windows",
        "win32": "Windows",
        "win64": "Windows",
    }
)
_SIMPLE_KEY = re.compile(r"[A-Za-z0-9_\-]{1,64}")
_DIGITS = re.compile(r"\s*[0-9]{1,18}\s*")


# --------------------------------------------------------------------- helpers


def _field(path: str, key: Any) -> str:
    if type(key) is str and _SIMPLE_KEY.fullmatch(key):
        return f"{path}.{key}" if path else key
    return f"{path or MANIFEST}[{show(key, 40)}]"


def _wrong_type(field: str, expected: str, value: Any, hint: str = "", code: str = "wrong-type") -> Issue:
    severity = ERROR if code == "wrong-type" else WARNING
    ignored = "; the Extension Manager ignores it" if code == "wrong-type-ignored" else ""
    return Issue(field, f"{field} must be {expected}, not {json_type(value)}{hint}{ignored}", severity, code)


def _choice_hint(value: str, choices: tuple[str, ...]) -> str:
    if len(value) > 64:
        return ""
    for choice in choices:
        if value.strip().lower() == choice.lower():
            return f" (did you mean {quote(choice)}? values are case-sensitive)"
    close = difflib.get_close_matches(value.lower(), [choice.lower() for choice in choices], n=1, cutoff=0.75)
    if close:
        original = next(choice for choice in choices if choice.lower() == close[0])
        return f" (did you mean {quote(original)}?)"
    return ""


def _list_items(key: str, value: list[Any], issues: list[Issue]) -> list[Any]:
    if len(value) > MAX_LIST_ITEMS:
        issues.append(
            Issue(
                key,
                f"{key} has {len(value)} items; only the first {MAX_LIST_ITEMS} were checked",
                WARNING,
                "list-too-long",
            )
        )
        return value[:MAX_LIST_ITEMS]
    return value


def _object_keys_cap(key: str, value: dict[Any, Any], issues: list[Issue]) -> None:
    """Note an object with more keys than :data:`MAX_LIST_ITEMS` (only the first ones are checked)."""
    if len(value) > MAX_LIST_ITEMS:
        issues.append(
            Issue(
                key,
                f"{key} has {len(value)} keys; only the first {MAX_LIST_ITEMS} were checked",
                WARNING,
                "list-too-long",
            )
        )


def _as_text(value: Any) -> str | None:
    if isinstance(value, (bytes, bytearray)):
        return decode_text(bytes(value)).text
    if isinstance(value, str):
        return str.__str__(value)
    return None


def _too_long(field: str, value: str, limit: int, code: str) -> Issue:
    return Issue(
        field,
        f"{field} is {len(value)} characters long; the limit is {limit} (a longer value makes the plugin fail "
        "to import instead of being shortened)",
        ERROR,
        code,
    )


def name_problems(name: Any) -> list[Issue]:
    """Issues with a plugin name alone (also used to validate scaffold input)."""
    issues: list[Issue] = []
    if type(name) is not str:
        return [_wrong_type("name", "a string", name)]
    if not name.strip():
        return [Issue("name", "name is empty", ERROR, "name-empty")]
    if len(name) > MAX_NAME_LENGTH:
        issues.append(_too_long("name", name, MAX_NAME_LENGTH, "name-too-long"))
    if name != name.strip():
        issues.append(Issue("name", "name has leading or trailing whitespace", WARNING, "name-whitespace"))
    if CONTROL_RE.search(name) or BIDI_RE.search(name):
        issues.append(
            Issue("name", "name contains control or bidirectional formatting characters", ERROR, "name-control-chars")
        )
    words = _CAMEL.sub(" ", name[:MAX_NAME_LENGTH * 4])
    for word, pattern in _FORBIDDEN:
        if pattern.search(words):
            issues.append(
                Issue(
                    "name",
                    f"name {quote(name)} contains {quote(word)}; the Extension Manager already shows that this is "
                    'a Binary Ninja plugin, so good names leave out "Binary Ninja", "Binja", "plugin" and '
                    '"extension"',
                    WARNING,
                    "name-forbidden-word",
                )
            )
    return issues


def displayed_text(data: Any) -> str:
    """Which text the Extension Manager displays: ``"longdescription"`` or ``"README.md"``."""
    value = data.get("longdescription") if type(data) is dict else None
    if type(value) is str and len(value.strip()) >= LONGDESCRIPTION_MIN:
        return "longdescription"
    return README


# ---------------------------------------------------------------------- checks


def _check_keys(data: dict[Any, Any], issues: list[Issue]) -> None:
    present = [key for key in data if type(key) is str]
    for key in data:
        if type(key) is not str:
            issues.append(Issue(MANIFEST, f"manifest keys must be strings; found {show(key)}", ERROR, "invalid-key"))
    lowered = {}
    for key in present:
        if len(key) <= 64:
            lowered.setdefault(key.lower(), key)
    present_set = set(present)
    respelled = {canonical for old, canonical in DEPRECATED_SPELLINGS.items() if old in present_set}
    for key in REQUIRED_KEYS + RECOMMENDED_KEYS:
        if key in present_set or key in respelled:
            continue
        variant = lowered.get(key)
        hint = f" (found {quote(variant)}; keys are case-sensitive)" if variant is not None else ""
        if key in REQUIRED_KEYS:
            issues.append(Issue(key, f"required key {quote(key)} is missing{hint}", ERROR, "missing-key"))
        elif key == "pluginmetadataversion":
            issues.append(
                Issue(
                    key,
                    f'"pluginmetadataversion" is missing; the Extension Manager assumes 2 and the release action '
                    f"adds it, but write it out{hint}",
                    WARNING,
                    "metadata-version-missing",
                )
            )
        else:
            issues.append(
                Issue(
                    key,
                    f"recommended key {quote(key)} is missing; the Extension Manager fills in a default{hint}",
                    WARNING,
                    "recommended-key-missing",
                )
            )
    for old, canonical in DEPRECATED_SPELLINGS.items():
        if old not in present_set:
            continue
        both = canonical in present_set
        issues.append(
            Issue(
                old,
                f"{quote(old)} is the old spelling of {quote(canonical)}"
                + (
                    "; both are present, so remove the old one (the release action drops it)"
                    if both
                    else "; rename it (the release action does this when it releases)"
                ),
                WARNING,
                "deprecated-key-spelling",
            )
        )
    unknown = [key for key in present if key not in KNOWN_KEYS and key not in DEPRECATED_SPELLINGS]
    for key in unknown[:MAX_UNKNOWN_KEYS]:
        hint = ""
        if len(key) <= 64:
            if key.lower() in KNOWN_KEYS:
                hint = f"; keys are case-sensitive, use {quote(key.lower())}"
            else:
                close = difflib.get_close_matches(key.lower(), KNOWN_KEYS, n=1, cutoff=0.8)
                if close:
                    hint = f"; did you mean {quote(close[0])}?"
        issues.append(
            Issue(
                _field("", key),
                f"unknown key {quote(key)} is not part of plugin metadata version 2 and is ignored{hint}",
                WARNING,
                "unknown-key",
            )
        )
    if len(unknown) > MAX_UNKNOWN_KEYS:
        issues.append(
            Issue(
                MANIFEST,
                f"{len(unknown) - MAX_UNKNOWN_KEYS} more unknown keys were not listed",
                WARNING,
                "unknown-key",
            )
        )


def _check_metadata_version(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("pluginmetadataversion", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not int:
        issues.append(_wrong_type("pluginmetadataversion", "the integer 2", value))
    elif value != 2:
        issues.append(
            Issue(
                "pluginmetadataversion",
                f"pluginmetadataversion must be 2, not {show(value)}; with another value the plugin is skipped",
                ERROR,
                "metadata-version",
            )
        )


def _check_name(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("name", _MISSING)
    if value is not _MISSING:
        issues.extend(name_problems(value))


def _check_types(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("type", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not list:
        issues.append(_wrong_type("type", "an array of strings", value))
        return
    if not value:
        issues.append(
            Issue("type", f"type lists no plugin type; list at least one of {', '.join(PLUGIN_TYPES)}", WARNING, "type-empty")
        )
        return
    seen: set[str] = set()
    for index, item in enumerate(_list_items("type", value, issues)):
        field = f"type[{index}]"
        if type(item) is not str:
            issues.append(_wrong_type(field, "a string", item))
        elif item not in PLUGIN_TYPES:
            issues.append(
                Issue(
                    field,
                    f"{field} {quote(item)} is not a plugin type and is ignored; use {', '.join(PLUGIN_TYPES)}"
                    f"{_choice_hint(item, PLUGIN_TYPES)}",
                    WARNING,
                    "type-invalid",
                )
            )
        elif item in seen:
            issues.append(Issue(field, f"{field} repeats {quote(item)}", WARNING, "type-duplicate"))
        if type(item) is str:
            seen.add(item)


def _check_api(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("api", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not list:
        issues.append(_wrong_type("api", 'the array ["python3"]', value))
        return
    if value == ["python3"]:
        return
    item_errors = False
    seen: set[str] = set()
    for index, item in enumerate(_list_items("api", value, issues)):
        field = f"api[{index}]"
        if type(item) is not str:
            issues.append(_wrong_type(field, "a string", item))
            item_errors = True
        elif item == "python2":
            issues.append(
                Issue(field, f'{field}: python2 plugins are no longer supported; use ["python3"]', ERROR, "api-python2")
            )
            item_errors = True
        elif item != "python3":
            issues.append(
                Issue(
                    field,
                    f'{field} {quote(item)} is not supported; api must be ["python3"]{_choice_hint(item, API_VALUES)}',
                    ERROR,
                    "api-invalid",
                )
            )
            item_errors = True
        elif item in seen:
            issues.append(Issue(field, f'{field} repeats "python3"', WARNING, "api-duplicate"))
        if type(item) is str:
            seen.add(item)
    if "python3" not in seen and not item_errors:
        issues.append(Issue("api", 'api must be ["python3"]', ERROR, "api-invalid"))


def _check_description(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("description", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not str:
        issues.append(_wrong_type("description", "a string", value))
        return
    if not value.strip():
        issues.append(Issue("description", "description is empty", ERROR, "description-empty"))
        return
    if len(value) > MAX_DESCRIPTION_LENGTH:
        issues.append(_too_long("description", value, MAX_DESCRIPTION_LENGTH, "description-too-long"))
    if "\n" in value or "\r" in value:
        issues.append(
            Issue("description", "description is shown on one line; remove the line breaks", WARNING, "description-multiline")
        )
    single_line = value.replace("\r", "").replace("\n", "")
    if CONTROL_RE.search(single_line) or BIDI_RE.search(single_line):
        issues.append(
            Issue(
                "description",
                "description contains control or bidirectional formatting characters",
                WARNING,
                "description-control-chars",
            )
        )


def _check_longdescription(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("longdescription", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not str:
        issues.append(_wrong_type("longdescription", 'a string (use "" to show README.md)', value))
        return
    length = len(value.strip())
    if length >= LONGDESCRIPTION_MIN:
        issues.append(
            Issue(
                "longdescription",
                f"longdescription has {length} characters (100 or more), so the Extension Manager shows it "
                'instead of README.md; set it to "" to show README.md',
                INFO,
                "longdescription-displayed",
            )
        )
        issues.extend(display_issues(value, "longdescription"))
    elif length:
        issues.append(
            Issue(
                "longdescription",
                f"longdescription has only {length} characters (fewer than 100), so the Extension Manager does "
                'not show it and shows README.md instead; set it to "" to make that explicit',
                INFO,
                "longdescription-short",
            )
        )


def _check_license(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("license", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not dict:
        issues.append(_wrong_type("license", 'an object with "name" and "text"', value))
        return
    for key in LICENSE_KEYS:
        if key not in value:
            issues.append(Issue(f"license.{key}", f"license.{key} is missing", ERROR, "license-missing-key"))
    keys = list(value)
    for key in keys[:MAX_UNKNOWN_KEYS]:
        if key not in LICENSE_KEYS:
            issues.append(
                Issue(_field("license", key), f"license has the unknown key {show(key)}", WARNING, "license-unknown-key")
            )
    unlisted = sum(1 for key in keys[MAX_UNKNOWN_KEYS:] if key not in LICENSE_KEYS)
    if unlisted:
        issues.append(
            Issue("license", f"{unlisted} more unknown license keys were not listed", WARNING, "license-unknown-key")
        )
    name = value.get("name", _MISSING)
    if name is not _MISSING:
        if type(name) is not str:
            issues.append(_wrong_type("license.name", "a string such as \"MIT\"", name))
        elif not name.strip():
            issues.append(Issue("license.name", "license.name is empty", ERROR, "license-name-empty"))
        elif len(name) > MAX_LICENSE_NAME_LENGTH:
            issues.append(_too_long("license.name", name, MAX_LICENSE_NAME_LENGTH, "license-name-too-long"))
    text = value.get("text", _MISSING)
    if text is not _MISSING:
        if type(text) is not str:
            issues.append(_wrong_type("license.text", "a string", text))
        elif not text.strip():
            issues.append(Issue("license.text", "license.text is empty", ERROR, "license-text-empty"))


def _check_platforms(data: dict[Any, Any], issues: list[Issue]) -> list[str]:
    value = data.get("platforms", _MISSING)
    if value is _MISSING:
        return list(PLATFORMS)
    if type(value) is not list:
        issues.append(_wrong_type("platforms", "an array of strings", value))
        return list(PLATFORMS)
    if not value:
        issues.append(
            Issue("platforms", "platforms lists no platform; list Darwin, Linux and/or Windows", WARNING, "platforms-empty")
        )
        return []
    seen: list[str] = []
    for index, item in enumerate(_list_items("platforms", value, issues)):
        field = f"platforms[{index}]"
        if type(item) is not str:
            issues.append(_wrong_type(field, "a string", item))
            continue
        if item not in PLATFORMS:
            alias = _PLATFORM_ALIASES.get(item.strip().lower()) if len(item) <= 64 else None
            hint = f" (did you mean {quote(alias)}?)" if alias else ""
            issues.append(
                Issue(
                    field,
                    f"{field} {quote(item)} is not a platform and is ignored; use Darwin, Linux or Windows{hint}",
                    WARNING,
                    "platforms-invalid",
                )
            )
        elif item in seen:
            issues.append(Issue(field, f"{field} repeats {quote(item)}", WARNING, "platforms-duplicate"))
        seen.append(item)
    return seen


def _check_install_instructions(data: dict[Any, Any], platforms: list[str], issues: list[Issue]) -> None:
    value = data.get("installinstructions", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not dict:
        issues.append(
            _wrong_type("installinstructions", "an object that maps platforms to text", value, code="wrong-type-ignored")
        )
        return
    _object_keys_cap("installinstructions", value, issues)
    written = False
    for key, text in list(value.items())[:MAX_LIST_ITEMS]:
        field = _field("installinstructions", key)
        if type(key) is not str or key not in PLATFORMS:
            alias = _PLATFORM_ALIASES.get(key.strip().lower()) if type(key) is str and len(key) <= 64 else None
            hint = f" (did you mean {quote(alias)}?)" if alias else ""
            issues.append(
                Issue(
                    field,
                    f"installinstructions has the key {show(key)}; use Darwin, Linux or Windows{hint}",
                    WARNING,
                    "installinstructions-invalid-key",
                )
            )
        elif key not in platforms and type(text) is str and text.strip():
            issues.append(
                Issue(
                    field,
                    f"installinstructions has text for {key}, which platforms does not list",
                    INFO,
                    "installinstructions-unlisted-platform",
                )
            )
        if type(text) is not str:
            issues.append(_wrong_type(field, "a string", text, code="wrong-type-ignored"))
        elif text.strip() and text.strip() != EXTENSION_MANAGER_INSTRUCTION:
            written = True  # the sentence that points to the Extension Manager is no install note to move
    if written:
        issues.append(
            Issue(
                "installinstructions",
                "the Extension Manager has not shown installinstructions since Binary Ninja 4.1; put "
                "installation notes in README.md (the key may stay or be removed)",
                INFO,
                "obsolete-installinstructions",
            )
        )


def _check_dependencies(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("dependencies", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not dict:
        issues.append(_wrong_type("dependencies", "an object (use {} for none)", value, code="wrong-type-ignored"))
        return
    _object_keys_cap("dependencies", value, issues)
    for key, entries in list(value.items())[:MAX_LIST_ITEMS]:
        field = _field("dependencies", key)
        if type(key) is not str or key not in DEPENDENCY_KEYS:
            issues.append(
                Issue(
                    field,
                    f"dependencies has the key {show(key)}; use pip, apt, installers or other"
                    f"{_choice_hint(key, DEPENDENCY_KEYS) if type(key) is str else ''}",
                    WARNING,
                    "dependencies-invalid-key",
                )
            )
        if type(entries) is not list:
            issues.append(_wrong_type(field, "an array of strings", entries, code="wrong-type-ignored"))
            continue
        for index, entry in enumerate(_list_items(field, entries, issues)):
            if type(entry) is not str:
                issues.append(_wrong_type(f"{field}[{index}]", "a string", entry, code="wrong-type-ignored"))


def _check_version(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("version", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not str:
        issues.append(_wrong_type("version", 'a string such as "1.0.0"', value))
        return
    if len(value) > MAX_MANIFEST_VERSION_LENGTH and value.strip():
        issues.append(_too_long("version", value, MAX_MANIFEST_VERSION_LENGTH, "version-too-long"))
        return
    result = check_version(value)
    if result.status == "invalid":
        issues.append(Issue("version", f"{result.message} (found {show(value)})", ERROR, "version-invalid"))
    elif result.status == "loose":
        issues.append(Issue("version", f"{result.message} (found {show(value)})", WARNING, "version-format"))


def _check_author(data: dict[Any, Any], issues: list[Issue]) -> None:
    value = data.get("author", _MISSING)
    if value is _MISSING:
        return
    if type(value) is not str:
        issues.append(_wrong_type("author", "a string", value))
        return
    if not value.strip():
        issues.append(Issue("author", "author is empty", ERROR, "author-empty"))
        return
    if len(value) > MAX_AUTHOR_LENGTH:
        issues.append(_too_long("author", value, MAX_AUTHOR_LENGTH, "author-too-long"))
    if CONTROL_RE.search(value) or BIDI_RE.search(value):
        issues.append(
            Issue("author", "author contains control or bidirectional formatting characters", WARNING, "author-control-chars")
        )


def _check_build(data: dict[Any, Any], key: str, prefix: str, issues: list[Issue]) -> int | None:
    value = data.get(key, _MISSING)
    if value is _MISSING:
        return None
    if type(value) is bool:
        issues.append(Issue(key, f"{key} must be an integer build number, not a boolean", ERROR, "wrong-type"))
        return None
    if type(value) is not int:
        hint = ""
        if type(value) is str and _DIGITS.fullmatch(value):
            hint = " (remove the quotes)"
        elif type(value) is float and value == value and value not in (float("inf"), float("-inf")) and value.is_integer():
            hint = " (write it without a decimal point)"
        issues.append(_wrong_type(key, "an integer build number", value, hint))
        return None
    if value < 0:
        issues.append(Issue(key, f"{key} must not be negative", ERROR, f"{prefix}-version-invalid"))
        return None
    if 0 < value < SUSPICIOUS_BUILD_BELOW:
        issues.append(
            Issue(
                key,
                f"{key} {value} looks like a version number, but it is a build number "
                "(for example 4911 is Binary Ninja 4.0)",
                WARNING,
                f"{prefix}-version-suspicious",
            )
        )
    elif value > SUSPICIOUS_BUILD_ABOVE:
        issues.append(
            Issue(
                key,
                f"{key} {show(value)} is not a realistic Binary Ninja build number",
                WARNING,
                f"{prefix}-version-suspicious",
            )
        )
    return value


def _check_unicode(data: dict[Any, Any], issues: list[Issue]) -> None:
    stack: list[tuple[str, Any]] = [("", data)]
    reported = 0
    unlisted = 0  # past MAX_UNICODE_REPORTS: counted (the value is already size-capped), not listed
    while stack:
        path, value = stack.pop()
        if type(value) is str:
            if not has_surrogates(value):
                continue
            if reported >= MAX_UNICODE_REPORTS:
                unlisted += 1
            else:
                issues.append(
                    Issue(
                        path or MANIFEST,
                        f"{path or 'a value'} contains unpaired surrogate escapes (\\ud800-\\udfff), "
                        "which cannot be encoded as UTF-8",
                        ERROR,
                        "invalid-unicode",
                    )
                )
                reported += 1
        elif type(value) is dict:
            items = list(value.items())
            for key, item in reversed(items):
                stack.append((_field(path, key), item))
            for key, _ in items:
                if type(key) is not str or not has_surrogates(key):
                    continue
                if reported >= MAX_UNICODE_REPORTS:
                    unlisted += 1
                else:
                    issues.append(
                        Issue(
                            path or MANIFEST,
                            f"a key in {path or 'the manifest'} contains unpaired surrogate escapes",
                            ERROR,
                            "invalid-unicode",
                        )
                    )
                    reported += 1
        elif type(value) is list:
            for index in range(len(value) - 1, -1, -1):
                stack.append((f"{path}[{index}]", value[index]))
    if unlisted:
        issues.append(
            Issue(
                MANIFEST,
                f"{unlisted} more keys or values with unpaired surrogate escapes were not listed",
                ERROR,
                "invalid-unicode",
            )
        )


def _license_lines(text: str) -> tuple[list[str], int]:
    """Lines with trailing whitespace removed and blank lines trimmed at both ends,
    plus the number of leading blank lines removed."""
    lines = [line.rstrip() for line in normalize_newlines(text.lstrip("\ufeff")).split("\n")]
    start = 0
    while start < len(lines) and not lines[start]:
        start += 1
    end = len(lines)
    while end > start and not lines[end - 1]:
        end -= 1
    return lines[start:end], start


def _compare_license(declared: str, license_file: str, issues: list[Issue]) -> None:
    file_lines, offset = _license_lines(license_file)
    declared_lines, _ = _license_lines(declared)
    if file_lines == declared_lines:
        return
    if " ".join(declared.split()) == " ".join(license_file.lstrip("\ufeff").split()):
        issues.append(
            Issue(
                "license.text",
                "license.text matches the LICENSE file only when whitespace is ignored "
                "(line breaks or spacing differ)",
                WARNING,
                "license-whitespace",
            )
        )
        return
    index = 0
    shortest = min(len(file_lines), len(declared_lines))
    while index < shortest and file_lines[index] == declared_lines[index]:
        index += 1
    if index < shortest:
        detail = (
            f"first difference at LICENSE line {index + 1 + offset}: LICENSE has {quote(file_lines[index])}, "
            f"license.text has {quote(declared_lines[index])}"
        )
    elif len(file_lines) > len(declared_lines):
        detail = f"LICENSE continues after line {index + offset} where license.text ends"
    else:
        detail = "license.text continues after the end of the LICENSE file"
    issues.append(Issue("license.text", f"license.text does not match the LICENSE file ({detail})", ERROR, "license-mismatch"))


def _check_license_file(data: dict[Any, Any], license_text: Any, issues: list[Issue]) -> None:
    text = _as_text(license_text)
    declared = data.get("license")
    declared_name = declared.get("name") if type(declared) is dict else None
    if text is None:
        issues.append(
            Issue(LICENSE, "the LICENSE file is missing; license.text must match its contents", ERROR, "license-file-missing")
        )
    elif not text.strip():
        issues.append(Issue(LICENSE, "the LICENSE file is empty", ERROR, "license-file-empty"))
        text = None
    elif type(declared) is dict:
        declared_text = declared.get("text")
        if type(declared_text) is str and declared_text.strip():
            _compare_license(declared_text, text, issues)
    if type(declared_name) is str and declared_name.strip() and len(declared_name) <= MAX_LICENSE_NAME_LENGTH:
        issues.extend(license_name_issues(declared_name, text))


def _check_readme(data: dict[Any, Any], readme_text: Any, issues: list[Issue]) -> None:
    text = _as_text(readme_text)
    shown = displayed_text(data) == README
    if text is None:
        if shown:
            value = data.get("longdescription")
            state = "empty" if not (type(value) is str and value.strip()) else "shorter than 100 characters"
            issues.append(
                Issue(
                    README,
                    f"README.md is missing and longdescription is {state}, so the Extension Manager has nothing "
                    "to show",
                    WARNING,
                    "readme-missing",
                )
            )
        return
    if shown:
        issues.extend(display_issues(text, README))


def _check_running_build(minimum: int | None, maximum: int | None, running: Any, issues: list[Issue]) -> None:
    if type(running) is not int or running <= 0:
        return
    if minimum is not None and minimum > running:
        issues.append(
            Issue(
                "minimumbinaryninjaversion",
                f"minimumbinaryninjaversion {minimum} is newer than the running Binary Ninja (build {running}); "
                "the plugin requires a newer Binary Ninja than this one",
                WARNING,
                "minimum-version-newer",
            )
        )
    if maximum is not None and 0 < maximum < running:
        issues.append(
            Issue(
                "maximumbinaryninjaversion",
                f"maximumbinaryninjaversion {maximum} is older than the running Binary Ninja (build {running})",
                WARNING,
                "maximum-version-older",
            )
        )


def _unnest(data: dict[Any, Any], issues: list[Issue]) -> dict[Any, Any]:
    nested = data.get("plugin")
    if type(nested) is not dict:
        return data
    siblings = [key for key in data if key != "plugin"]
    dropped = f"; the other top-level keys ({', '.join(show(key, 30) for key in siblings[:5])}) are ignored" if siblings else ""
    issues.append(
        Issue(
            MANIFEST,
            'plugin.json nests its metadata in a top-level "plugin" object (metadata version 1); move the keys '
            'inside "plugin" to the top level and add "pluginmetadataversion": 2 (the release action does this '
            f"when it releases){dropped}. The other findings refer to the keys inside \"plugin\"",
            ERROR,
            "legacy-plugin-nesting",
        )
    )
    return nested


# --------------------------------------------------------------------- entry


def lint_manifest(
    plugin_json: Any,
    license_text: Any,
    readme_text: Any,
    *,
    running_build: int | None = None,
    requirements_text: Any = NOT_CHECKED,
) -> list[LintError]:
    """Lint a manifest together with the LICENSE, README.md and requirements.txt texts.

    ``license_text``/``readme_text``/``requirements_text`` are the file contents,
    or ``None`` when the file does not exist (leave ``requirements_text`` out to
    skip those checks). ``running_build`` (the build number of the running
    Binary Ninja) enables the compatibility warnings. Findings come back in a
    fixed order: schema checks in key order, then the cross-file checks.
    """
    plain = to_plain(plugin_json)
    data = plain.value
    issues: list[Issue] = []
    if type(data) is not dict:
        issues.append(
            Issue(MANIFEST, f"the manifest must be a JSON object, not {json_type(data)}", ERROR, "manifest-not-object")
        )
        return issues
    if plain.truncated:
        issues.append(
            Issue(
                MANIFEST,
                "the manifest is too large or nested too deeply to be checked completely",
                WARNING,
                "manifest-too-complex",
            )
        )
    data = _unnest(data, issues)
    _check_keys(data, issues)
    _check_metadata_version(data, issues)
    _check_name(data, issues)
    _check_types(data, issues)
    _check_api(data, issues)
    _check_description(data, issues)
    _check_longdescription(data, issues)
    _check_license(data, issues)
    platforms = _check_platforms(data, issues)
    _check_install_instructions(data, platforms, issues)
    _check_dependencies(data, issues)
    _check_version(data, issues)
    _check_author(data, issues)
    minimum_key = "minimumbinaryninjaversion" if "minimumbinaryninjaversion" in data else "minimumBinaryNinjaVersion"
    minimum = _check_build(data, minimum_key, "minimum", issues)
    maximum = _check_build(data, "maximumbinaryninjaversion", "maximum", issues)
    if minimum is not None and maximum is not None and 0 < maximum < minimum:
        issues.append(
            Issue(
                "maximumbinaryninjaversion",
                f"maximumbinaryninjaversion {maximum} is lower than minimumbinaryninjaversion {minimum}",
                ERROR,
                "version-range-invalid",
            )
        )
    _check_unicode(data, issues)
    _check_license_file(data, license_text, issues)
    _check_readme(data, readme_text, issues)
    if requirements_text is not NOT_CHECKED:
        issues.extend(requirements_issues(data, _as_text(requirements_text)))
    _check_running_build(minimum, maximum, running_build, issues)
    return cap(issues)
