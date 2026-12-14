"""Registration with Binary Ninja: the Author Devkit settings and commands.

The commands need no open binary: on Binary Ninja 6.0 and later they are
global commands (``PluginCommand.register_global``), shown in the Plugins menu
and the command palette at any time; older versions get view commands. Every
command prompts on the UI thread, does its file work in a background task, and
shows the result as a Markdown report (or logs it when headless).
"""

from __future__ import annotations

import functools
import os
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Sequence

import binaryninja as bn

from . import bn_adapter as adapter
from .core.errors import DevkitError, ScaffoldError
from .core.fsutil import find_entry, read_capped, write_tree
from .core.issues import Issue, cap
from .core.linter import PLUGIN_TYPES
from .core.options import Options
from .core.readme_checker import check_readme
from .core.release_checker import check_release_ready
from .core.repo import MAX_README_BYTES, lint_folder
from .core.report import escape_markdown, render_markdown, render_overview_markdown, render_overview_text, render_text
from .core.rules import RULES
from .core.scaffold import (
    DEFAULT_MINIMUM_BUILD,
    FEATURES,
    generate_scaffold,
    parse_requirement_lines,
    plugin_name_warnings,
    suggest_folder_name,
    suggest_package_name,
)
from .core.textutil import decode_text

__all__ = ["COMMANDS", "SETTINGS", "plugin_folders", "register", "scan_plugin_folders"]

TITLE = "Author Devkit"
MENU = "Author Devkit\\"
SETTINGS_GROUP = "plugin_devkit"
SETTING_STRICT = "plugin_devkit.warningsAsErrors"
SETTING_COMPARE_BUILD = "plugin_devkit.compareRunningBuild"
SETTING_AUTHOR = "plugin_devkit.defaultAuthor"
MAX_INSTALLED = 500
MAX_FORM_ATTEMPTS = 50
DEFAULT_SCAFFOLD_DESCRIPTION = ""

LINT_FOLDER = "Lint Plugin Folder"
CHECK_README = "Check README"
CHECK_RELEASE = "Check Release Readiness"
LINT_INSTALLED = "Lint Installed Plugins"
NEW_SCAFFOLD = "New Plugin Scaffold"
RERUN = "Re-run Last Check"
SHOW_RULES = "Show Rules"

_UI_ONLY = ["SettingsProjectScope", "SettingsResourceScope"]
SETTINGS: tuple[tuple[str, dict[str, Any]], ...] = (
    (
        SETTING_STRICT,
        {
            "title": "Treat Warnings as Errors",
            "type": "boolean",
            "default": False,
            "description": "Reports fail when there are warnings, not only when there are errors.",
            "ignore": _UI_ONLY,
        },
    ),
    (
        SETTING_COMPARE_BUILD,
        {
            "title": "Compare with the Running Build",
            "type": "boolean",
            "default": True,
            "description": "Warn when minimumbinaryninjaversion is newer (or maximumbinaryninjaversion "
            "older) than the running Binary Ninja.",
            "ignore": _UI_ONLY,
        },
    ),
    (
        SETTING_AUTHOR,
        {
            "title": "Default Author",
            "type": "string",
            "default": "",
            "description": "Author that New Plugin Scaffold fills in.",
            "ignore": _UI_ONLY,
        },
    ),
)

_REGISTERED = False
_LOCK = threading.Lock()


@dataclass
class _Memory:
    """What the commands remember within a session, so repeated checks need no browsing."""

    folder: str = ""
    readme: str = ""
    repository: str = ""
    last: tuple[str, Callable[[str], None], str] | None = None  # (title, runner, path)


_MEMORY = _Memory()


class _Cancelled(Exception):
    """The user dismissed a prompt."""


# --------------------------------------------------------------------- helpers


def _command(title: str) -> Callable[[Callable[[], None]], Callable[..., None]]:
    """Commands never raise into Binary Ninja: cancellations are silent, failures reported."""

    def decorate(func: Callable[[], None]) -> Callable[..., None]:
        @functools.wraps(func)
        def wrapper(*_context: Any) -> None:
            try:
                func()
            except _Cancelled:
                return
            except (DevkitError, OSError) as exc:
                problems = getattr(exc, "problems", None) or (str(exc),)
                adapter.notify(title, "\n".join(str(problem) for problem in problems), error=True)
            except Exception as exc:
                adapter.log_error(f"{title} failed:\n{traceback.format_exc()}")
                adapter.notify(title, f"{title} failed unexpectedly: {exc}", error=True)

        return wrapper

    return decorate


def _ask_directory(prompt: str, default: str = "") -> str:
    value = adapter.ask_directory(prompt, default)
    if value is None:
        raise _Cancelled()
    return value


def _options() -> Options:
    return adapter.load_options(SETTING_STRICT, SETTING_COMPARE_BUILD, SETTING_AUTHOR)


def _rendered(title: str, subject: str, issues: Sequence[Issue], options: Options) -> tuple[str, str]:
    strict = options.warnings_as_errors
    return (
        render_markdown(title, issues, subject=subject, warnings_as_errors=strict),
        render_text(title, issues, subject=subject, warnings_as_errors=strict),
    )


def _show(title: str) -> Callable[[tuple[str, str]], None]:
    def done(result: tuple[str, str]) -> None:
        adapter.show_report(f"{TITLE}: {title}", result[0], result[1])

    return done


def _remember(title: str, runner: Callable[[str], None], path: str) -> None:
    _MEMORY.last = (title, runner, path)


@dataclass(frozen=True)
class PluginScan:
    """The folders directly inside a plugin folder: those with a plugin.json, and what was skipped."""

    names: tuple[str, ...]
    skipped_folders: int
    skipped_files: int
    truncated: bool


def scan_plugin_folders(root: str, limit: int = MAX_INSTALLED) -> PluginScan:
    names = []
    files = 0
    try:
        with os.scandir(root) as iterator:
            for entry in iterator:
                try:
                    if entry.is_dir():
                        names.append(entry.name)
                    elif entry.name.endswith(".py") and entry.name != "__init__.py":
                        files += 1
                except OSError:  # one unreadable entry must not hide the others
                    continue
    except OSError:
        return PluginScan((), 0, 0, False)
    names.sort()
    found = []
    skipped = 0
    truncated = False
    for name in names:
        if find_entry(os.path.join(root, name), "plugin.json") is None:
            if not name.startswith((".", "__")):
                skipped += 1
            continue
        if len(found) >= limit:
            truncated = True
            break
        found.append(name)
    return PluginScan(tuple(found), skipped, files, truncated)


def plugin_folders(root: str) -> list[str]:
    """Names of the folders directly inside ``root`` that contain a plugin.json (sorted)."""
    return list(scan_plugin_folders(root).names)


# -------------------------------------------------------------------- checks


def _run_lint(path: str) -> None:
    _MEMORY.folder = path
    _remember(LINT_FOLDER, _run_lint, path)
    options = _options()

    def job(progress: Callable[[str], None]) -> tuple[str, str]:
        progress("reading plugin.json, LICENSE, README.md and requirements.txt")
        return _rendered(LINT_FOLDER, path, lint_folder(path, running_build=options.lint_build), options)

    adapter.run_in_background("Linting the plugin folder", job, _show(LINT_FOLDER))


def _run_readme(path: str) -> None:
    _MEMORY.readme = path
    _remember(CHECK_README, _run_readme, path)
    options = _options()

    def job(progress: Callable[[str], None]) -> tuple[str, str]:
        progress("checking the README")
        text = decode_text(read_capped(path, MAX_README_BYTES)).text
        issues = cap(check_readme(text, field=os.path.basename(path) or "README.md"))
        return _rendered(CHECK_README, path, issues, options)

    adapter.run_in_background("Checking the README", job, _show(CHECK_README))


def _run_release(path: str) -> None:
    _MEMORY.repository = path
    _remember(CHECK_RELEASE, _run_release, path)
    options = _options()

    def job(progress: Callable[[str], None]) -> tuple[str, str]:
        progress("checking files, workflows and git tags")
        issues = check_release_ready(path, running_build=options.lint_build, progress=progress)
        return _rendered(CHECK_RELEASE, path, issues, options)

    adapter.run_in_background("Checking release readiness", job, _show(CHECK_RELEASE))


@_command(LINT_FOLDER)
def lint_plugin_folder() -> None:
    _run_lint(_ask_directory("Plugin folder to lint (the one that contains plugin.json)", _MEMORY.folder))


@_command(CHECK_README)
def check_readme_file() -> None:
    default = _MEMORY.readme
    if not default and _MEMORY.folder:
        candidate = find_entry(_MEMORY.folder, "README.md")
        default = os.path.join(_MEMORY.folder, candidate) if candidate else ""
    path = adapter.ask_file("README file to check", "*.md", default, f"{TITLE}: {CHECK_README}")
    if path is None:
        raise _Cancelled()
    _run_readme(path)


@_command(CHECK_RELEASE)
def check_release_readiness() -> None:
    default = _MEMORY.repository or _MEMORY.folder
    _run_release(_ask_directory("Plugin repository to check (its root folder)", default))


@_command(RERUN)
def rerun_last_check() -> None:
    if _MEMORY.last is None:
        adapter.notify(TITLE, "No check has run yet in this session; run Lint Plugin Folder, Check README or "
                       "Check Release Readiness first.")
        return
    _, runner, path = _MEMORY.last
    runner(path)


def _has_last_check() -> bool:
    return _MEMORY.last is not None


@_command(LINT_INSTALLED)
def lint_installed_plugins() -> None:
    manual = adapter.user_plugin_dir()
    repositories = adapter.repository_plugin_roots()
    if manual is None and not repositories:
        adapter.notify(
            TITLE,
            "Binary Ninja reported neither a user plugin folder nor Extension Manager repositories.",
            error=True,
        )
        return
    options = _options()
    sources: list[tuple[str, str]] = ([("", manual)] if manual else []) + list(repositories)

    def job(progress: Callable[[str], None]) -> tuple[str, str]:
        rows: list[tuple[str, Sequence[Issue]]] = []
        skipped_folders = skipped_files = 0
        truncated = False
        for repository, root in sources:
            remaining = MAX_INSTALLED - len(rows)
            if remaining <= 0:
                truncated = True
                break
            scan = scan_plugin_folders(root, remaining)
            skipped_folders += scan.skipped_folders
            skipped_files += scan.skipped_files
            truncated = truncated or scan.truncated
            for name in scan.names:
                label = f"{name} ({repository} repository)" if repository else name
                progress(label)
                rows.append((label, lint_folder(os.path.join(root, name), running_build=options.lint_build)))
        notes = [f"User plugin folder (manual installs): {manual or 'none'}"]
        notes += [f"Extension Manager repository {repository}: {root}" for repository, root in repositories]
        if skipped_folders or skipped_files:
            notes.append(
                f"Skipped {skipped_folders} folder{'s' if skipped_folders != 1 else ''} without a plugin.json and "
                f"{skipped_files} single-file plugin{'s' if skipped_files != 1 else ''} (.py), which have no manifest."
            )
        if truncated:
            notes.append(f"Only the first {MAX_INSTALLED} plugin folders were linted.")
        strict = options.warnings_as_errors
        empty = "No plugin folders with a plugin.json were found in these folders."
        return (
            render_overview_markdown(LINT_INSTALLED, rows, warnings_as_errors=strict, notes=notes, empty=empty),
            render_overview_text(LINT_INSTALLED, rows, warnings_as_errors=strict, notes=notes, empty=empty),
        )

    adapter.run_in_background("Linting installed plugins", job, _show(LINT_INSTALLED))


# ------------------------------------------------------------------- scaffold


@dataclass
class _ScaffoldInput:
    name: str = ""
    package: str = ""
    author: str = ""
    description: str = DEFAULT_SCAFFOLD_DESCRIPTION
    plugin_type: int = PLUGIN_TYPES.index("helper")
    features: dict[str, bool] | None = None
    requirements: str = ""
    minimum_build: int = DEFAULT_MINIMUM_BUILD
    parent: str = ""


def _scaffold_form(values: _ScaffoldInput) -> bool:
    """Show the scaffold form pre-filled with ``values``; store the answers back."""
    # requirements.txt is added when dependencies are given; the other parts are on by default.
    features = values.features or {feature: feature != "requirements" for feature in FEATURES}
    name = bn.TextLineField("Display name (shown in the Extension Manager)", values.name)
    package = bn.TextLineField("Python package name (leave empty to derive it from the name)", values.package)
    author = bn.TextLineField("Author", values.author)
    description = bn.TextLineField("Description (one line, shown in the plugin list)", values.description)
    plugin_type = bn.ChoiceField("Plugin type", list(PLUGIN_TYPES), values.plugin_type)
    checkboxes = {feature: bn.CheckboxField(f"{feature}: {summary}", features.get(feature, True)) for feature, summary in FEATURES.items()}
    requirements = bn.TextLineField(
        "Python dependencies for requirements.txt (optional, separated by ;)", values.requirements
    )
    minimum_build = bn.IntegerField("Minimum Binary Ninja build (minimumbinaryninjaversion)", values.minimum_build)
    parent = bn.DirectoryNameField("Create the plugin repository in this folder", values.parent, values.parent)
    fields: list[Any] = [name, package, author, description, plugin_type, None, "Optional parts:"]
    fields += list(checkboxes.values())
    fields += [requirements, minimum_build, None, parent]
    if not adapter.ask_form(fields, f"{TITLE}: {NEW_SCAFFOLD}"):
        return False
    values.name = adapter.field_text(name)
    values.package = adapter.field_text(package)
    values.author = adapter.field_text(author)
    values.description = adapter.field_text(description)
    values.plugin_type = plugin_type.result if type(plugin_type.result) is int else values.plugin_type
    values.features = {feature: bool(box.result) for feature, box in checkboxes.items()}
    values.requirements = adapter.field_text(requirements)
    values.minimum_build = minimum_build.result if type(minimum_build.result) is int else values.minimum_build
    values.parent = adapter.field_text(parent)
    return True


def _scaffold_plan(values: _ScaffoldInput) -> tuple[str, str, dict[str, str], list[str]]:
    """``(package, destination, files, features)``; raises :class:`ScaffoldError` with every problem."""
    problems: list[str] = []
    package = values.package or suggest_package_name(values.name)
    features = [feature for feature, enabled in (values.features or {}).items() if enabled]
    try:
        requirements = list(parse_requirement_lines(values.requirements))
    except ScaffoldError as exc:
        problems.extend(exc.problems)
        requirements = []
    if not values.parent:
        problems.append("choose the folder in which to create the plugin repository")
    destination = os.path.join(values.parent, suggest_folder_name(values.name)) if values.parent else ""
    if destination and os.path.exists(destination) and (not os.path.isdir(destination) or os.listdir(destination)):
        problems.append(f"{destination} already exists and is not an empty folder")
    files: dict[str, str] = {}
    try:
        files = generate_scaffold(
            values.name,
            package,
            values.author,
            features,
            description=values.description,
            year=adapter.current_year(),
            minimum_build=values.minimum_build,
            plugin_types=[PLUGIN_TYPES[values.plugin_type]] if 0 <= values.plugin_type < len(PLUGIN_TYPES) else None,
            requirements=requirements,
        )
    except ScaffoldError as exc:
        problems = list(exc.problems) + problems
    if problems:
        raise ScaffoldError(problems)
    return package, destination, files, features


def _scaffold_report(name: str, package: str, destination: str, written: list[str], features: list[str]) -> tuple[str, str]:
    plugin_dir = adapter.user_plugin_dir()
    loads = adapter.is_inside(destination, plugin_dir)
    steps = [
        "Check plugin.json: the description, type, platforms and minimumbinaryninjaversion.",
        "Describe the plugin and its usage in README.md.",
        f"Write the commands in {package}/plugin.py and the logic in {package}/core/ (no binaryninja imports there).",
        "Run `python -m pytest` in the new folder.",
    ]
    if loads:
        steps.append(
            f"Restart Binary Ninja to load the plugin from the user plugin folder; it adds Plugins > {name} > "
            "Summarize Functions."
        )
    else:
        where = f" ({plugin_dir})" if plugin_dir else ""
        steps.append(f"To try it in Binary Ninja, copy or link the folder into the user plugin folder{where} and restart.")
    shown_features = ", ".join(features) if features else "none"
    warnings = plugin_name_warnings(name)
    markdown = [f"# {escape_markdown(name)}", "", f"Created {len(written)} files in {escape_markdown(destination)}.", ""]
    markdown += [f"**Optional parts:** {escape_markdown(shown_features)}", "", "## Next steps", ""]
    markdown += [f"{number}. {escape_markdown(step)}" for number, step in enumerate(steps, 1)]
    if warnings:
        markdown += ["", "## Note", ""] + [f"- {escape_markdown(warning)}" for warning in warnings]
    markdown += ["", "## Files", ""] + [f"- {escape_markdown(path)}" for path in written]
    text = [f"Created {len(written)} files in {destination} (optional parts: {shown_features}).", "", "Next steps:"]
    text += [f"  {number}. {step}" for number, step in enumerate(steps, 1)]
    text += [f"Note: {warning}" for warning in warnings]
    text += ["", "Files:"] + [f"  {path}" for path in written]
    return "\n".join(markdown) + "\n", "\n".join(text) + "\n"


@_command(NEW_SCAFFOLD)
def new_plugin_scaffold() -> None:
    options = _options()
    values = _ScaffoldInput(
        author=options.default_author,
        minimum_build=options.running_build or DEFAULT_MINIMUM_BUILD,
        parent=adapter.user_plugin_dir() or "",
    )
    for _ in range(MAX_FORM_ATTEMPTS):
        if not _scaffold_form(values):
            raise _Cancelled()
        try:
            package, destination, files, features = _scaffold_plan(values)
        except ScaffoldError as exc:
            adapter.notify(
                f"{TITLE}: {NEW_SCAFFOLD}",
                "Please correct these and submit the form again:\n" + "\n".join(f"- {problem}" for problem in exc.problems),
                error=True,
            )
            continue
        break
    else:
        raise _Cancelled()
    name = values.name

    def job(progress: Callable[[str], None]) -> tuple[str, str]:
        progress(f"writing {len(files)} files")
        written = write_tree(destination, files)
        return _scaffold_report(name, package, destination, written, features)

    adapter.run_in_background("Creating the plugin scaffold", job, _show(NEW_SCAFFOLD))


# ---------------------------------------------------------------------- rules


@_command(SHOW_RULES)
def show_rules() -> None:
    lines = [
        "# Author Devkit Rules",
        "",
        "Severities: an *error* fails the check, a *warning* fails it only with the setting *Treat Warnings "
        "as Errors*, and *info* never fails it.",
        "",
        "| Rule | Severity | Checker | Meaning |",
        "| --- | --- | --- | --- |",
    ]
    lines += [f"| `{rule.code}` | {rule.severity} | {rule.checker} | {escape_markdown(rule.summary)} |" for rule in RULES]
    text = "".join(f"{rule.code} ({rule.severity}, {rule.checker}): {rule.summary}\n" for rule in RULES)
    adapter.show_report(f"{TITLE}: Rules", "\n".join(lines) + "\n", text)


COMMANDS: tuple[tuple[str, str, Callable[..., None]], ...] = (
    (LINT_FOLDER + "...", "Lint plugin.json, LICENSE, README.md and requirements.txt of a plugin folder", lint_plugin_folder),
    (CHECK_README + "...", "Check a README the way the Extension Manager shows it", check_readme_file),
    (CHECK_RELEASE + "...", "Check files, release workflow and git tags of a plugin repository", check_release_readiness),
    (RERUN, "Run the last check again on the same path", rerun_last_check),
    (LINT_INSTALLED, "Lint the plugins in the user plugin folder and the Extension Manager repositories", lint_installed_plugins),
    (NEW_SCAFFOLD + "...", "Create a new plugin repository with tests and a fake binaryninja", new_plugin_scaffold),
    (SHOW_RULES, "List every rule the checks apply", show_rules),
)


def register() -> bool:
    """Register the settings and commands once; later calls return False and do nothing."""
    global _REGISTERED
    with _LOCK:
        if _REGISTERED:
            return False
        _REGISTERED = True
        try:
            adapter.register_settings(SETTINGS_GROUP, TITLE, SETTINGS)
        except Exception:
            adapter.log_error(f"registering the settings failed:\n{traceback.format_exc()}")
        for label, description, action in COMMANDS:
            try:
                adapter.register_command(MENU + label, description, action, _has_last_check if action is rerun_last_check else None)
            except Exception:
                adapter.log_error(f"registering {label!r} failed:\n{traceback.format_exc()}")
        return True
