"""Load and lint the files a plugin folder is judged by: plugin.json, LICENSE,
README.md and requirements.txt."""

from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from .errors import LimitError, ParseError
from .fsutil import find_entry, read_capped
from .issues import ERROR, WARNING, Issue, cap, dedupe
from .jsonsafe import MAX_MANIFEST_BYTES, key_lines, loads, trailing_comma_line
from .linter import LICENSE, MANIFEST, README, lint_manifest
from .requirements import MAX_REQUIREMENTS_BYTES, REQUIREMENTS
from .textutil import decode_text
from .values import quote

__all__ = [
    "LICENSE_ALTERNATIVES",
    "MAX_LICENSE_BYTES",
    "MAX_README_BYTES",
    "RepoFiles",
    "attach_lines",
    "lint_folder",
    "load_repo",
    "nested_plugin_folders",
]

MAX_LICENSE_BYTES = 1 << 20
MAX_README_BYTES = 4 << 20
MAX_DUPLICATE_REPORTS = 20
MAX_SUGGESTIONS = 3
MAX_SUBFOLDERS = 1000
LICENSE_ALTERNATIVES: tuple[str, ...] = (
    "LICENSE.md",
    "LICENSE.txt",
    "LICENCE",
    "LICENCE.md",
    "LICENCE.txt",
    "COPYING",
)
_EMPTY: Mapping[str, int] = MappingProxyType({})


@dataclass(frozen=True)
class RepoFiles:
    """What :func:`load_repo` found.

    ``manifest`` is the parsed plugin.json value, or ``None`` when the file is
    missing or unparseable; ``manifest_lines`` maps manifest paths (``name``,
    ``license.text``) to their line in plugin.json; ``requirements_text`` is
    ``None`` when there is no requirements.txt; ``issues`` holds the problems
    met while reading.
    """

    root: str
    manifest: Any
    license_text: str | None
    license_file: str | None
    readme_text: str | None
    readme_file: str | None
    issues: tuple[Issue, ...]
    requirements_text: str | None = None
    requirements_file: str | None = None
    manifest_lines: Mapping[str, int] = field(default_factory=lambda: _EMPTY)


def _read_bytes(root: str, entry: str, limit: int, issues: list[Issue]) -> bytes | None:
    try:
        return read_capped(os.path.join(root, entry), limit)
    except LimitError:
        issues.append(Issue(entry, f"{entry} is larger than {limit} bytes", ERROR, "file-too-large"))
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        issues.append(Issue(entry, f"{entry} cannot be read: {reason}", ERROR, "file-unreadable"))
    return None


def _read_text(root: str, entry: str, limit: int, issues: list[Issue], code: str = "file-encoding") -> str | None:
    data = _read_bytes(root, entry, limit, issues)
    if data is None:
        return None
    decoded = decode_text(data)
    if decoded.encoding in ("utf-16", "utf-32"):
        issues.append(Issue(entry, f"{entry} is {decoded.encoding.upper()} encoded; save it as UTF-8", WARNING, code))
    elif decoded.error_offset is not None:
        issues.append(
            Issue(
                entry,
                f"{entry} is not valid UTF-8 (first bad byte at offset {decoded.error_offset})",
                WARNING,
                code,
            )
        )
    elif decoded.encoding == "utf-8-sig" and code != "file-encoding":
        issues.append(
            Issue(entry, f"{entry} starts with a UTF-8 byte order mark; save it as UTF-8 without one", WARNING, code)
        )
    return decoded.text


def _locate(root: str, expected: str, issues: list[Issue]) -> str | None:
    entry = find_entry(root, expected)
    if entry is not None and entry != expected:
        issues.append(
            Issue(
                entry,
                f"{quote(entry)} should be named {quote(expected)}; file names are case-sensitive on GitHub and Linux",
                WARNING,
                "file-name-case",
            )
        )
    return entry


def nested_plugin_folders(root: str) -> list[str]:
    """Names of the subfolders of ``root`` that contain a plugin.json (sorted).

    Only the first :data:`MAX_SUBFOLDERS` subfolders in sorted order are looked
    into, so the result does not depend on the order the filesystem lists them in.
    """
    return _nested_plugin_folders(root)[0]


def _nested_plugin_folders(root: str) -> tuple[list[str], int]:
    """:func:`nested_plugin_folders` plus the number of subfolders past the cap that were not searched."""
    names = []
    try:
        with os.scandir(root) as iterator:
            for entry in iterator:
                try:
                    if entry.is_dir() and not entry.name.startswith("."):
                        names.append(entry.name)
                except OSError:
                    continue
    except OSError:
        return [], 0
    names.sort()
    found = [name for name in names[:MAX_SUBFOLDERS] if find_entry(os.path.join(root, name), MANIFEST) is not None]
    return found, max(0, len(names) - MAX_SUBFOLDERS)


def _missing_manifest(root: str) -> Issue:
    nested, unsearched = _nested_plugin_folders(root)
    hint = ""
    if len(nested) == 1:
        hint = f"; did you mean the subfolder {quote(nested[0])}? It contains a plugin.json"
    elif nested:
        shown = ", ".join(quote(name) for name in nested[:MAX_SUGGESTIONS])
        more = f" and {len(nested) - MAX_SUGGESTIONS} more" if len(nested) > MAX_SUGGESTIONS else ""
        hint = f"; these subfolders contain one: {shown}{more}. Choose the folder of one plugin"
    if unsearched:
        hint += f" (only the first {MAX_SUBFOLDERS} subfolders were searched; {unsearched} more were not)"
    return Issue(MANIFEST, f"plugin.json is missing{hint}", ERROR, "manifest-missing")


def _load_manifest(root: str, issues: list[Issue]) -> tuple[Any, Mapping[str, int]]:
    entry = _locate(root, MANIFEST, issues)
    if entry is None:
        issues.append(_missing_manifest(root))
        return None, _EMPTY
    data = _read_bytes(root, entry, MAX_MANIFEST_BYTES, issues)
    if data is None:
        return None, _EMPTY
    try:
        parsed = loads(data)
    except ParseError as exc:
        hint = ""
        text = decode_text(data).text
        comma = trailing_comma_line(text)
        if comma is not None:
            hint = f"; line {comma} has a trailing comma before }} or ], which JSON does not allow"
        issues.append(
            Issue(MANIFEST, f"plugin.json is not valid JSON: {exc.message}{hint}", ERROR, "manifest-invalid-json", exc.line)
        )
        return None, _EMPTY
    if parsed.had_bom:
        issues.append(
            Issue(
                MANIFEST,
                "plugin.json starts with a UTF-8 byte order mark, which some JSON parsers reject",
                WARNING,
                "manifest-bom",
            )
        )
    for key in parsed.duplicate_keys[:MAX_DUPLICATE_REPORTS]:
        issues.append(
            Issue(
                MANIFEST,
                f"the key {quote(key)} appears more than once in one object; JSON parsers disagree on "
                "which value wins",
                ERROR,
                "manifest-duplicate-key",
            )
        )
    unlisted = max(parsed.duplicate_count, len(parsed.duplicate_keys)) - MAX_DUPLICATE_REPORTS
    if unlisted > 0:
        issues.append(
            Issue(
                MANIFEST,
                f"at least {unlisted} more keys appear more than once in one object; only the first "
                f"{MAX_DUPLICATE_REPORTS} are listed",
                ERROR,
                "manifest-duplicate-key",
            )
        )
    return parsed.value, MappingProxyType(key_lines(decode_text(data).text))


def _load_license(root: str, issues: list[Issue]) -> tuple[str | None, str | None]:
    entry = _locate(root, LICENSE, issues)
    if entry is None:
        for alternative in LICENSE_ALTERNATIVES:
            entry = find_entry(root, alternative)
            if entry is not None:
                issues.append(
                    Issue(
                        entry,
                        f"the license file is named {quote(entry)}; name it {quote(LICENSE)}",
                        WARNING,
                        "license-file-name",
                    )
                )
                break
    if entry is None:
        return None, None
    return _read_text(root, entry, MAX_LICENSE_BYTES, issues), entry


def load_repo(root: str) -> RepoFiles:
    """Read plugin.json, LICENSE, README.md and requirements.txt from ``root`` without ever raising."""
    issues: list[Issue] = []
    try:
        path = os.fspath(root)
    except TypeError:
        path = None
    if not isinstance(path, str) or not os.path.isdir(path):
        shown = quote(path) if isinstance(path, str) else "the given path"
        issues.append(Issue("folder", f"{shown} is not a directory", ERROR, "folder-missing"))
        return RepoFiles(path if isinstance(path, str) else "", None, None, None, None, None, tuple(issues))
    manifest, lines = _load_manifest(path, issues)
    license_text, license_file = _load_license(path, issues)
    readme_file = _locate(path, README, issues)
    readme_text = _read_text(path, readme_file, MAX_README_BYTES, issues) if readme_file else None
    requirements_file = _locate(path, REQUIREMENTS, issues)
    requirements_text = (
        _read_text(path, requirements_file, MAX_REQUIREMENTS_BYTES, issues, "requirements-encoding")
        if requirements_file
        else None
    )
    return RepoFiles(
        path,
        manifest,
        license_text,
        license_file,
        readme_text,
        readme_file,
        tuple(issues),
        requirements_text,
        requirements_file,
        lines,
    )


def attach_lines(issues: list[Issue], lines: Mapping[str, int], manifest: Any) -> list[Issue]:
    """Give manifest findings the plugin.json line of the key they are about."""
    if not lines:
        return issues
    legacy = type(manifest) is dict and type(manifest.get("plugin")) is dict
    result = []
    for issue in issues:
        line = None
        if issue.line is None:
            if legacy:
                line = lines.get("plugin." + issue.field)
            if line is None:
                line = lines.get(issue.field)
        result.append(dataclasses.replace(issue, line=line) if line is not None else issue)
    return result


def lint_manifest_files(files: RepoFiles, *, running_build: int | None = None) -> list[Issue]:
    """:func:`lint_manifest` for loaded files, with plugin.json line numbers."""
    if files.manifest is None:
        return []
    linted = lint_manifest(
        files.manifest,
        files.license_text,
        files.readme_text,
        running_build=running_build,
        requirements_text=files.requirements_text,
    )
    # Findings about other files keep their own fields (README.md, LICENSE, requirements.txt).
    others = {LICENSE, README, REQUIREMENTS, MANIFEST}
    manifest_issues = [issue for issue in linted if issue.field not in others]
    lined = iter(attach_lines(manifest_issues, files.manifest_lines, files.manifest))
    return [next(lined) if issue.field not in others else issue for issue in linted]


def lint_folder(root: str, *, running_build: int | None = None) -> list[Issue]:
    """Lint the plugin in ``root``: file problems first, then :func:`lint_manifest`."""
    files = load_repo(root)
    issues = list(files.issues)
    issues.extend(lint_manifest_files(files, running_build=running_build))
    return cap(dedupe(issues))
