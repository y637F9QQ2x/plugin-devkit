"""Render findings as Markdown (Binary Ninja reports), plain text (logs, CLI),
GitHub Actions workflow commands or SARIF 2.1.0 (CI code scanning).

All untrusted text (messages quote manifest values and file contents) is
escaped: control characters become escapes, HTML special characters become
entities and Markdown punctuation is backslash-escaped, so a hostile manifest
cannot inject markup or remote images into a report. Findings are listed by
severity (errors first), keeping the order of the checks within a severity.
"""

from __future__ import annotations

import json
import posixpath
import re
from types import MappingProxyType
from typing import Iterable, Sequence

from .issues import ERROR, INFO, SEVERITIES, WARNING, Issue, counts, failed
from .rules import RULES, RULES_BY_CODE
from .textutil import escape_controls

__all__ = [
    "escape_markdown",
    "issue_file",
    "ordered",
    "render_github",
    "render_markdown",
    "render_overview_markdown",
    "render_overview_text",
    "render_sarif",
    "render_text",
    "summary_line",
    "verdict",
    "where",
]

MAX_CELL = 2000
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]|~])")
_LABELS = MappingProxyType({ERROR: "error", WARNING: "warning", INFO: "info"})
_RANK = MappingProxyType({severity: index for index, severity in enumerate(SEVERITIES)})
_NOT_FILES = frozenset({"git", "version", "repository", "folder", "(all)"})
_SARIF_LEVELS = MappingProxyType({ERROR: "error", WARNING: "warning", INFO: "note"})
_GITHUB_LEVELS = MappingProxyType({ERROR: "error", WARNING: "warning", INFO: "notice"})
TOOL_NAME = "Author Devkit"
TOOL_URI = "https://github.com/y637F9QQ2x/plugin-devkit"


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def escape_markdown(text: str) -> str:
    """Escape ``text`` for a Markdown table cell or paragraph (single line)."""
    cleaned = escape_controls(str.__str__(text))
    if len(cleaned) > MAX_CELL:
        cleaned = cleaned[:MAX_CELL] + "..."
    cleaned = cleaned.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return _MARKDOWN_SPECIAL.sub(r"\\\1", cleaned)


def ordered(issues: Iterable[Issue]) -> list[Issue]:
    """Errors first, then warnings, then info; the check order is kept within each."""
    return sorted(issues, key=lambda issue: _RANK[issue.severity])


def where(issue: Issue) -> str:
    """Where a finding is: ``field:line`` for files, ``key (plugin.json:line)`` for manifest keys."""
    if issue.line is not None and issue_file(issue) == "plugin.json" and issue.field != "plugin.json":
        return f"{issue.field} (plugin.json:{issue.line})"
    return issue.location


def summary_line(issues: Sequence[Issue]) -> str:
    """For example ``1 error, 2 warnings, 0 info``."""
    tally = counts(issues)
    return ", ".join((_plural(tally[ERROR], "error"), _plural(tally[WARNING], "warning"), f"{tally[INFO]} info"))


def verdict(issues: Sequence[Issue], *, warnings_as_errors: bool = False) -> str:
    """``PASS`` or ``FAIL``."""
    return "FAIL" if failed(issues, warnings_as_errors=warnings_as_errors) else "PASS"


def _issue_table(issues: Sequence[Issue]) -> list[str]:
    lines = ["| Severity | Where | Problem | Rule |", "| --- | --- | --- | --- |"]
    for issue in ordered(issues):
        code = f"`{issue.code}`" if issue.code and re.fullmatch(r"[a-z0-9\-]+", issue.code) else escape_markdown(issue.code)
        lines.append(
            f"| {_LABELS[issue.severity]} | {escape_markdown(where(issue))} | {escape_markdown(issue.message)} | {code} |"
        )
    return lines


def render_markdown(
    title: str,
    issues: Sequence[Issue],
    *,
    subject: str = "",
    warnings_as_errors: bool = False,
    notes: Sequence[str] = (),
) -> str:
    """A Markdown report: title, what was checked, the verdict and a table of findings."""
    lines = [f"# {escape_markdown(title)}", ""]
    if subject:
        lines += [f"**Checked:** {escape_markdown(subject)}", ""]
    result = verdict(issues, warnings_as_errors=warnings_as_errors)
    lines += [f"**Result: {result}** ({summary_line(issues)})", ""]
    if warnings_as_errors:
        lines += ["Warnings count as failures (setting *Treat Warnings as Errors*).", ""]
    for note in notes:
        lines += [escape_markdown(note), ""]
    if issues:
        lines += _issue_table(issues)
    else:
        lines.append("No problems found.")
    return "\n".join(lines) + "\n"


def _text_lines(issues: Sequence[Issue], indent: str = "") -> list[str]:
    lines = []
    for issue in ordered(issues):
        code = f" [{escape_controls(issue.code)}]" if issue.code else ""
        lines.append(
            f"{indent}{_LABELS[issue.severity]:<8} {escape_controls(where(issue))}: {escape_controls(issue.message)}{code}"
        )
    return lines


def render_text(
    title: str,
    issues: Sequence[Issue],
    *,
    subject: str = "",
    warnings_as_errors: bool = False,
    notes: Sequence[str] = (),
) -> str:
    """A plain-text report with one finding per line."""
    lines = [escape_controls(title)]
    if subject:
        lines.append(f"Checked: {escape_controls(subject)}")
    lines.append(f"Result: {verdict(issues, warnings_as_errors=warnings_as_errors)} ({summary_line(issues)})")
    lines += [escape_controls(note) for note in notes]
    if issues:
        lines.append("")
        lines += _text_lines(issues)
    return "\n".join(lines) + "\n"


def render_overview_markdown(
    title: str,
    results: Iterable[tuple[str, Sequence[Issue]]],
    *,
    subject: str = "",
    warnings_as_errors: bool = False,
    notes: Sequence[str] = (),
    empty: str = "No plugin folders with a plugin.json were found.",
) -> str:
    """One summary row per checked folder, then the findings of each folder that has any."""
    rows = list(results)
    lines = [f"# {escape_markdown(title)}", ""]
    if subject:
        lines += [f"**Checked:** {escape_markdown(subject)}", ""]
    for note in notes:
        lines += [escape_markdown(note), ""]
    if not rows:
        lines.append(escape_markdown(empty))
        return "\n".join(lines) + "\n"
    passed = sum(1 for _, issues in rows if not failed(issues, warnings_as_errors=warnings_as_errors))
    lines += [f"**{passed} of {_plural(len(rows), 'folder')} passed.**", ""]
    lines += ["| Folder | Result | Errors | Warnings | Info |", "| --- | --- | --- | --- | --- |"]
    for name, issues in rows:
        tally = counts(issues)
        lines.append(
            f"| {escape_markdown(name)} | {verdict(issues, warnings_as_errors=warnings_as_errors)} | "
            f"{tally[ERROR]} | {tally[WARNING]} | {tally[INFO]} |"
        )
    for name, issues in rows:
        if issues:
            lines += ["", f"## {escape_markdown(name)}", ""]
            lines += _issue_table(issues)
    return "\n".join(lines) + "\n"


def render_overview_text(
    title: str,
    results: Iterable[tuple[str, Sequence[Issue]]],
    *,
    subject: str = "",
    warnings_as_errors: bool = False,
    notes: Sequence[str] = (),
    empty: str = "No plugin folders with a plugin.json were found.",
) -> str:
    """One summary line per folder, then the findings of every folder that has any."""
    rows = list(results)
    lines = [escape_controls(title)]
    if subject:
        lines.append(f"Checked: {escape_controls(subject)}")
    lines += [escape_controls(note) for note in notes]
    if not rows:
        lines.append(escape_controls(empty))
        return "\n".join(lines) + "\n"
    for name, issues in rows:
        lines.append(
            f"{verdict(issues, warnings_as_errors=warnings_as_errors)} {escape_controls(name)} ({summary_line(issues)})"
        )
    for name, issues in rows:
        if issues:
            lines += ["", f"{escape_controls(name)}:"]
            lines += _text_lines(issues, "  ")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------- CI formats


def issue_file(issue: Issue) -> str | None:
    """The repository file a finding is about (``plugin.json`` for manifest keys), or None."""
    field = issue.field
    rule = RULES_BY_CODE.get(issue.code)
    checker = rule.checker if rule is not None else ""
    if field in _NOT_FILES and checker != "manifest" or not field or field == "(all)":
        return None
    if issue.code.startswith(("image-", "link-")):
        # Display rules apply to longdescription (in plugin.json) and to README files of any name.
        return "plugin.json" if field == "longdescription" else field
    if checker == "manifest" and field not in ("README.md", "LICENSE"):
        return "plugin.json"
    if checker == "requirements" and field != "requirements.txt":
        return "plugin.json"
    if checker == "files" and issue.code.startswith("manifest-"):
        return "plugin.json"
    return field


def _github_escape(text: str, *, property_value: bool = False) -> str:
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if property_value:
        text = text.replace(":", "%3A").replace(",", "%2C")
    return text


def _joined(base: str, file: str) -> str:
    if not base or base in (".", "./"):
        return file
    return posixpath.normpath(posixpath.join(base.replace("\\", "/"), file))


def render_github(issues: Sequence[Issue], *, base: str = "") -> str:
    """GitHub Actions workflow commands (``::error file=...,line=...::message``), one per finding.

    ``base`` is the checked folder relative to the repository root, so the
    annotations point at the right files in the pull request view.
    """
    lines = []
    for issue in ordered(issues):
        properties = []
        file = issue_file(issue)
        if file is not None:
            properties.append(f"file={_github_escape(_joined(base, file), property_value=True)}")
            if issue.line is not None:
                properties.append(f"line={issue.line}")
        if issue.code:
            properties.append(f"title={_github_escape(issue.code, property_value=True)}")
        message = escape_controls(f"{issue.location}: {issue.message}" if file is None else issue.message)
        lines.append(f"::{_GITHUB_LEVELS[issue.severity]} {','.join(properties)}::{_github_escape(message)}")
    return "".join(line + "\n" for line in lines)


def render_sarif(issues: Sequence[Issue], *, base: str = "", version: str = "") -> str:
    """A SARIF 2.1.0 log of the findings (for GitHub code scanning and other viewers)."""
    rules = [
        {
            "id": rule.code,
            "shortDescription": {"text": rule.summary},
            "defaultConfiguration": {"level": _SARIF_LEVELS[rule.severity]},
            "properties": {"checker": rule.checker},
        }
        for rule in RULES
    ]
    index = {rule.code: position for position, rule in enumerate(RULES)}
    results = []
    for issue in ordered(issues):
        result: dict[str, object] = {
            "ruleId": issue.code or "unknown",
            "level": _SARIF_LEVELS[issue.severity],
            "message": {"text": issue.message},
        }
        if issue.code in index:
            result["ruleIndex"] = index[issue.code]
        file = issue_file(issue)
        if file is not None:
            location: dict[str, object] = {"artifactLocation": {"uri": _joined(base, file)}}
            if issue.line is not None:
                location["region"] = {"startLine": issue.line}
            result["locations"] = [{"physicalLocation": location}]
        else:
            result["locations"] = [{"logicalLocations": [{"name": issue.field or "repository"}]}]
        results.append(result)
    driver: dict[str, object] = {"name": TOOL_NAME, "informationUri": TOOL_URI, "rules": rules}
    if version:
        driver["version"] = version
    log = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{"tool": {"driver": driver}, "results": results}],
    }
    return json.dumps(log, indent=2, ensure_ascii=True) + "\n"
