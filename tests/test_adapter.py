"""bn_adapter against the fake binaryninja: conversions in, results back out."""

from __future__ import annotations

import datetime
import json

import binaryninja as bn
import pytest

from plugin_devkit import bn_adapter as adapter
from plugin_devkit.core.options import Options


def _raiser(*args, **kwargs):
    raise RuntimeError("broken API")


# ---------------------------------------------------------------------- logging


def test_logging_uses_the_logger_name_and_falls_back(monkeypatch):
    adapter.log_info("hello")
    adapter.log_warn("careful")
    adapter.log_error("bad")
    assert bn.log_messages == [
        ("info", adapter.LOGGER, "hello"),
        ("warn", adapter.LOGGER, "careful"),
        ("error", adapter.LOGGER, "bad"),
    ]
    seen = []
    monkeypatch.setattr(bn, "log_info", lambda message: seen.append(message))
    adapter.log_info("one-argument API")
    assert seen == ["one-argument API"]
    monkeypatch.delattr(bn, "log_warn")
    adapter.log_warn("dropped quietly")


# ------------------------------------------------------------------- UI plumbing


def test_ui_enabled(monkeypatch):
    assert adapter.ui_enabled() is True
    bn.set_ui_enabled(False)
    assert adapter.ui_enabled() is False
    monkeypatch.setattr(bn, "core_ui_enabled", _raiser)
    assert adapter.ui_enabled() is False


def test_on_main_thread(monkeypatch):
    calls = []
    adapter.on_main_thread(lambda: calls.append("ui"))
    assert calls == ["ui"] and len(bn.main_thread_calls) == 1
    bn.set_ui_enabled(False)
    adapter.on_main_thread(lambda: calls.append("headless"))
    assert calls == ["ui", "headless"] and len(bn.main_thread_calls) == 1
    bn.set_ui_enabled(True)
    monkeypatch.delattr(bn, "execute_on_main_thread")
    adapter.on_main_thread(lambda: calls.append("no runner"))
    assert calls[-1] == "no runner"


@pytest.mark.parametrize(
    ("value", "text"),
    [(None, None), (b"bytes", "bytes"), (b"bad \xff", "bad \ufffd"), ("str", "str"), (5, "5"), (bytearray(b"x"), "x")],
)
def test_as_text(value, text):
    assert adapter.as_text(value) == text


def test_prompts():
    bn.queue_answers("get_text_line_input", "typed", None)
    assert adapter.ask_text("Prompt", "Title") == "typed"  # the fake returns bytes, like the real API
    assert adapter.ask_text("Prompt", "Title") is None
    bn.queue_answers("get_directory_name_input", "/some/dir", "", None)
    assert adapter.ask_directory("Pick", "/default") == "/some/dir"
    assert adapter.ask_directory("Pick") is None
    assert adapter.ask_directory("Pick") is None
    bn.queue_answers("get_open_filename_input", "/a/README.md", "")
    assert adapter.ask_file("File", "*.md") == "/a/README.md"
    assert adapter.ask_file("File") is None
    assert bn.interaction_calls[2] == ("get_directory_name_input", ("Pick", "/default"))


def test_notify(monkeypatch):
    adapter.notify("Title", "all good")
    adapter.notify("Title", "it broke", error=True)
    assert [box["icon"] for box in bn.message_boxes] == [bn.MessageBoxIcon.InformationIcon, bn.MessageBoxIcon.ErrorIcon]
    assert bn.logged("info", "Title: all good") and bn.logged("error", "Title: it broke")
    bn.set_ui_enabled(False)
    adapter.notify("Title", "headless")
    assert len(bn.message_boxes) == 2
    bn.set_ui_enabled(True)
    monkeypatch.setattr(bn, "show_message_box", _raiser)
    adapter.notify("Title", "box fails")
    assert bn.logged("error", "could not show a message box")


def test_show_report():
    adapter.show_report("Report", "# md", "plain")
    assert bn.reports == [{"kind": "markdown", "title": "Report", "contents": "# md", "plaintext": "plain"}]
    bn.set_ui_enabled(False)
    adapter.show_report("Report", "# md", "plain text")
    assert bn.logged("info", "Report\nplain text") and len(bn.reports) == 1


# ------------------------------------------------------- environment -> core data


def test_running_build(monkeypatch):
    assert adapter.running_build() == 10601
    bn.set_core_version("4.2.6455-stable")
    assert adapter.running_build() == 6455
    bn.set_core_version("garbage")  # core_version_info() reports build 0, the string is unparsable
    assert adapter.running_build() is None
    monkeypatch.setattr(bn, "core_version_info", _raiser)
    bn.set_core_version("3.5.4526 Personal")
    assert adapter.running_build() == 4526
    monkeypatch.delattr(bn, "core_version_info")
    monkeypatch.setattr(bn, "core_version", _raiser)
    assert adapter.running_build() is None
    monkeypatch.delattr(bn, "core_version")
    assert adapter.running_build() is None


def test_user_plugin_dir(tmp_path, monkeypatch):
    assert adapter.user_plugin_dir() is None  # the fake reports "" by default
    bn.set_user_plugin_path(str(tmp_path))
    assert adapter.user_plugin_dir() == str(tmp_path)
    bn.set_user_plugin_path(str(tmp_path / "missing"))
    assert adapter.user_plugin_dir() is None
    monkeypatch.setattr(bn, "user_plugin_path", lambda: str(tmp_path).encode())
    assert adapter.user_plugin_dir() == str(tmp_path)
    monkeypatch.setattr(bn, "user_plugin_path", _raiser)
    assert adapter.user_plugin_dir() is None
    monkeypatch.delattr(bn, "user_plugin_path")
    assert adapter.user_plugin_dir() is None


def test_current_year():
    assert adapter.current_year() == datetime.date.today().year


def test_settings(monkeypatch):
    settings = (
        ("devkit_test.flag", {"title": "Flag", "type": "boolean", "default": True, "description": "d"}),
        ("devkit_test.name", {"title": "Name", "type": "string", "default": "x", "description": "d"}),
        ("devkit_test.bad", {"title": "Bad", "type": "nonsense", "description": "d"}),
    )
    assert adapter.register_settings("devkit_test", "Devkit Test", settings) == ["devkit_test.flag", "devkit_test.name"]
    assert bn.logged("warn", "could not register the setting devkit_test.bad")
    assert bn.Settings.groups == {"devkit_test": "Devkit Test"}
    assert adapter.register_settings("devkit_test", "Devkit Test", settings[:2]) == ["devkit_test.flag", "devkit_test.name"]
    assert json.loads(json.dumps(bn.Settings.schema["devkit_test.flag"]))["default"] is True
    assert adapter.get_bool_setting("devkit_test.flag", False) is True
    assert adapter.get_bool_setting("devkit_test.unknown", True) is True
    assert adapter.get_string_setting("devkit_test.name", "default") == "x"
    assert adapter.get_string_setting("devkit_test.unknown", "default") == "default"
    bn.Settings().set_bool("devkit_test.flag", False)
    bn.Settings().set_string("devkit_test.name", "  Jane  ")
    options = adapter.load_options("devkit_test.flag", "devkit_test.unknown", "devkit_test.name")
    assert options == Options(warnings_as_errors=False, compare_running_build=True, default_author="Jane", running_build=10601)
    monkeypatch.setattr(bn, "Settings", _raiser)
    assert adapter.get_bool_setting("devkit_test.flag", True) is True
    assert adapter.get_string_setting("devkit_test.name", "fallback") == "fallback"


# ------------------------------------------------------------- background work


def test_run_in_background_delivers_results():
    results = []

    def job(progress):
        progress("step one")
        return 42

    task = adapter.run_in_background("Working", job, results.append)
    assert results == [42] and task.finished
    assert task.progress_history == ["Working...", "Working: step one"]
    assert bn.BackgroundTaskThread.started == [task]
    assert task.can_cancel is True


def test_cancelled_background_task_shows_nothing():
    results = []
    steps = []

    def job(progress):
        steps.append("started")
        progress("step one")
        steps.append("went on")
        return 42

    task = adapter._Task("Working", job, results.append)
    assert task.can_cancel is True
    task.cancel()  # the user cancels before the job reports its first step
    task.start()
    assert steps == ["started"] and results == [] and task.finished
    assert task.progress_history == ["Working..."]
    assert bn.logged("info", "Working was cancelled")
    assert bn.reports == [] and bn.message_boxes == [] and not bn.logged("error")


def test_run_in_background_reports_failures():
    def failing_job(progress):
        raise ValueError("no luck")

    task = adapter.run_in_background("Working", failing_job, lambda result: None)
    assert task.finished
    assert bn.logged("error", "Working failed:\nTraceback")
    assert bn.message_boxes[-1]["text"] == "Working failed: no luck"

    def failing_done(result):
        raise KeyError("display")

    adapter.run_in_background("Showing", lambda progress: 1, failing_done)
    assert bn.logged("error", "Showing: showing the result failed")
