"""The bridge between Binary Ninja and the pure core of Author Devkit.

It converts Binary Ninja state (version information, settings, prompt answers)
into core inputs and applies core results back (reports, message boxes, log
lines, background tasks). Only this module and plugin.py import binaryninja.
"""

from __future__ import annotations

import datetime
import json
import os
import traceback
from typing import Any, Callable

import binaryninja as bn

from .core.options import Options
from .core.versions import parse_core_version

__all__ = [
    "LOGGER",
    "JobCancelled",
    "as_text",
    "ask_directory",
    "ask_file",
    "ask_form",
    "ask_text",
    "current_year",
    "field_text",
    "get_bool_setting",
    "get_string_setting",
    "is_inside",
    "load_options",
    "register_command",
    "repository_plugin_roots",
    "user_directory",
    "log_error",
    "log_info",
    "log_warn",
    "notify",
    "on_main_thread",
    "register_settings",
    "run_in_background",
    "running_build",
    "show_report",
    "ui_enabled",
    "user_plugin_dir",
]

LOGGER = "Author Devkit"


# ---------------------------------------------------------------------- logging


def _log(function_name: str, message: str) -> None:
    function = getattr(bn, function_name, None)
    if not callable(function):
        return
    try:
        function(message, LOGGER)
    except TypeError:  # an API without the logger-name parameter
        function(message)


def log_info(message: str) -> None:
    _log("log_info", message)


def log_warn(message: str) -> None:
    _log("log_warn", message)


def log_error(message: str) -> None:
    _log("log_error", message)


# ----------------------------------------------------------------- UI plumbing


def ui_enabled() -> bool:
    try:
        return bool(bn.core_ui_enabled())
    except Exception:
        return False


def on_main_thread(func: Callable[[], None]) -> None:
    """Run ``func`` on the UI thread when there is a UI, otherwise right away."""
    runner = getattr(bn, "execute_on_main_thread", None)
    if ui_enabled() and callable(runner):
        runner(func)
    else:
        func()


def as_text(value: Any) -> str | None:
    """Prompt results as ``str`` (some APIs return ``bytes``); ``None`` stays ``None``."""
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def ask_text(prompt: str, title: str) -> str | None:
    return as_text(bn.get_text_line_input(prompt, title))


def ask_directory(prompt: str, default: str = "") -> str | None:
    """A directory chosen by the user, or ``None`` when the dialog was cancelled."""
    return as_text(bn.get_directory_name_input(prompt, default)) or None


def ask_file(prompt: str, extension: str = "", default: str = "", title: str = "") -> str | None:
    """A file chosen by the user (``None`` when cancelled); ``default`` pre-fills the path."""
    form_field = getattr(bn, "OpenFileNameField", None)
    if default and callable(form_field) and callable(getattr(bn, "get_form_input", None)):
        field = form_field(prompt, extension, default)
        if not bn.get_form_input([field], title or prompt):
            return None
        return as_text(field.result) or None
    return as_text(bn.get_open_filename_input(prompt, extension)) or None


def ask_form(fields: list[Any], title: str) -> bool:
    """Show a form (``bn.get_form_input``); True when the user submitted it."""
    return bool(bn.get_form_input(fields, title))


def field_text(field: Any) -> str:
    """A form field's text result (``""`` when it has none)."""
    return (as_text(getattr(field, "result", None)) or "").strip()


def notify(title: str, text: str, *, error: bool = False) -> None:
    """Log ``text`` and, in the UI, show it in a message box."""
    (log_error if error else log_info)(f"{title}: {text}")
    if not ui_enabled():
        return
    icon = bn.MessageBoxIcon.ErrorIcon if error else bn.MessageBoxIcon.InformationIcon
    try:
        bn.show_message_box(title, text, bn.MessageBoxButtonSet.OKButtonSet, icon)
    except Exception:
        log_error(f"could not show a message box:\n{traceback.format_exc()}")


def show_report(title: str, markdown: str, plaintext: str) -> None:
    """A Markdown report in the UI; the plain text in the log when headless."""
    if not ui_enabled():
        log_info(f"{title}\n{plaintext}")
        return
    on_main_thread(lambda: bn.show_markdown_report(title, markdown, plaintext))


# ----------------------------------------------------- environment -> core data


def running_build() -> int | None:
    """The build number of the running Binary Ninja, or ``None`` if unknown."""
    info_function = getattr(bn, "core_version_info", None)
    if callable(info_function):
        try:
            build = getattr(info_function(), "build", None)
            if type(build) is int and build > 0:
                return build
        except Exception:
            pass
    version_function = getattr(bn, "core_version", None)
    if callable(version_function):
        try:
            build = parse_core_version(str(version_function()))
        except Exception:
            return None
        return build if build else None
    return None


def user_plugin_dir() -> str | None:
    """The user plugin folder, if Binary Ninja reports one that exists."""
    function = getattr(bn, "user_plugin_path", None)
    if not callable(function):
        return None
    try:
        path = as_text(function())
    except Exception:
        return None
    return path if path and os.path.isdir(path) else None


def user_directory() -> str | None:
    """The Binary Ninja user folder (it holds plugins/ and repositories/), if it exists."""
    function = getattr(bn, "user_directory", None)
    if not callable(function):
        return None
    try:
        path = as_text(function())
    except Exception:
        return None
    return path if path and os.path.isdir(path) else None


def repository_plugin_roots() -> list[tuple[str, str]]:
    """``(repository name, folder)`` for each Extension Manager repository with installed plugins.

    The Extension Manager installs plugins into
    ``<user folder>/repositories/<repository>/plugins/<plugin>``, not into the
    user plugin folder.
    """
    base = user_directory()
    if base is None:
        return []
    repositories = os.path.join(base, "repositories")
    found = []
    try:
        with os.scandir(repositories) as iterator:
            for entry in iterator:
                try:
                    if entry.is_dir():
                        found.append(entry.name)
                except OSError:  # one unreadable entry must not hide the other repositories
                    continue
    except OSError:
        return []
    names = sorted(found)
    roots = []
    for name in names:
        plugins = os.path.join(repositories, name, "plugins")
        if os.path.isdir(plugins):
            roots.append((name, plugins))
    return roots


def is_inside(path: str, root: str | None) -> bool:
    """True when ``path`` is ``root`` or lies below it."""
    if not root:
        return False
    try:
        real_root = os.path.realpath(root)
        return os.path.commonpath([os.path.realpath(path), real_root]) == real_root
    except ValueError:  # different drives on Windows
        return False


def register_command(name: str, description: str, action: Callable[[], None], is_valid: Callable[[], bool] | None = None) -> str:
    """Register a command that needs no binary view; returns ``global`` or ``view``.

    Binary Ninja 6.0 and later offer ``PluginCommand.register_global``, which
    shows the command in the Plugins menu and the command palette with no file
    open. Older versions only have view commands, which need an open view.
    """
    command = bn.PluginCommand
    register_global = getattr(command, "register_global", None)
    if callable(register_global):
        register_global(name, description, action, is_valid)
        return "global"
    view_valid = None if is_valid is None else (lambda bv: is_valid())
    command.register(name, description, lambda bv: action(), view_valid)
    return "view"


def current_year() -> int:
    return datetime.date.today().year


def get_bool_setting(key: str, default: bool) -> bool:
    try:
        settings = bn.Settings()
        return bool(settings.get_bool(key)) if settings.contains(key) else default
    except Exception:
        return default


def get_string_setting(key: str, default: str) -> str:
    try:
        settings = bn.Settings()
        if not settings.contains(key):
            return default
        return as_text(settings.get_string(key)) or ""
    except Exception:
        return default


def register_settings(group: str, title: str, settings: tuple[tuple[str, dict[str, Any]], ...]) -> list[str]:
    """Register a settings group and its settings; returns the keys that are available."""
    instance = bn.Settings()
    instance.register_group(group, title)
    available = []
    for key, properties in settings:
        if instance.contains(key) or instance.register_setting(key, json.dumps(properties)):
            available.append(key)
        else:
            log_warn(f"could not register the setting {key}")
    return available


def load_options(strict_key: str, compare_key: str, author_key: str) -> Options:
    """Read the user's settings and the running build into a core :class:`Options`."""
    return Options(
        warnings_as_errors=get_bool_setting(strict_key, False),
        compare_running_build=get_bool_setting(compare_key, True),
        default_author=get_string_setting(author_key, "").strip(),
        running_build=running_build(),
    )


# ------------------------------------------------------------ background work


class JobCancelled(Exception):
    """The user cancelled a background task; raised by its progress callback."""


class _Task(bn.BackgroundTaskThread):  # type: ignore[misc]
    """Runs ``job(progress)`` off the UI thread, then ``done(result)`` on it.

    The task can be cancelled: ``progress`` raises :class:`JobCancelled` once the
    user has cancelled it, which ends the job without a report.

    Attribute names carry a ``devkit_`` prefix so they cannot collide with the
    private attributes of Binary Ninja's own task classes.
    """

    def __init__(self, title: str, job: Callable[[Callable[[str], None]], Any], done: Callable[[Any], None]) -> None:
        bn.BackgroundTaskThread.__init__(self, f"{title}...", True)
        self.devkit_title = title
        self.devkit_job = job
        self.devkit_done = done

    def devkit_progress(self, text: str) -> None:
        if bool(getattr(self, "cancelled", False)):
            raise JobCancelled()
        self.progress = f"{self.devkit_title}: {text}"

    def devkit_deliver(self, result: Any) -> None:
        try:
            self.devkit_done(result)
        except Exception:
            log_error(f"{self.devkit_title}: showing the result failed:\n{traceback.format_exc()}")

    def run(self) -> None:
        title = self.devkit_title
        try:
            result = self.devkit_job(self.devkit_progress)
        except JobCancelled:
            log_info(f"{title} was cancelled")
        except Exception as exc:
            log_error(f"{title} failed:\n{traceback.format_exc()}")
            message = f"{title} failed: {exc}"
            on_main_thread(lambda: notify(title, message, error=True))
        else:
            on_main_thread(lambda: self.devkit_deliver(result))
        finally:
            self.finish()


def run_in_background(
    title: str, job: Callable[[Callable[[str], None]], Any], done: Callable[[Any], None]
) -> bn.BackgroundTaskThread:
    task = _Task(title, job, done)
    task.start()
    return task
