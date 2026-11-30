"""bn_adapter additions: forms, the user folder, Extension Manager repositories, global commands."""

from __future__ import annotations

import os

import binaryninja as bn
from devkit_helpers import write_file

from plugin_devkit import bn_adapter as adapter


def _raiser(*args, **kwargs):
    raise RuntimeError("broken API")


def test_ask_file_with_a_default_uses_a_form(monkeypatch):
    bn.queue_answers("get_form_input", {"README": "/chosen.md"}, False, {"README": ""})
    assert adapter.ask_file("README", "*.md", "/last.md", "Title") == "/chosen.md"
    assert bn.forms[-1]["title"] == "Title" and bn.forms[-1]["fields"][0].default == "/last.md"
    assert adapter.ask_file("README", "*.md", "/last.md") is None  # cancelled
    assert adapter.ask_file("README", "*.md", "/last.md") is None  # an empty answer
    assert bn.forms[-1]["title"] == "README"
    monkeypatch.delattr(bn, "OpenFileNameField")
    bn.queue_answers("get_open_filename_input", "/picked.md")
    assert adapter.ask_file("README", "*.md", "/last.md") == "/picked.md"


def test_ask_form_and_field_text():
    field = bn.TextLineField("Name", "  padded  ")
    bn.queue_answers("get_form_input", True)
    assert adapter.ask_form([field], "T") is True and adapter.field_text(field) == "padded"
    assert adapter.ask_form([field], "T") is False
    field.result = b"bytes"
    assert adapter.field_text(field) == "bytes"
    assert adapter.field_text(object()) == ""


def test_user_directory_and_repositories(tmp_path, monkeypatch):
    assert adapter.user_directory() is None and adapter.repository_plugin_roots() == []
    bn.set_user_directory(str(tmp_path))
    assert adapter.user_directory() == str(tmp_path) and adapter.repository_plugin_roots() == []
    os.makedirs(tmp_path / "repositories" / "official" / "plugins")
    os.makedirs(tmp_path / "repositories" / "community" / "plugins")
    os.makedirs(tmp_path / "repositories" / "empty")
    write_file(str(tmp_path / "repositories" / "plugin_status.json"), "[]")
    roots = adapter.repository_plugin_roots()
    assert [name for name, _ in roots] == ["community", "official"]
    assert roots[0][1] == os.path.join(str(tmp_path), "repositories", "community", "plugins")
    bn.set_user_directory(str(tmp_path / "missing"))
    assert adapter.user_directory() is None
    monkeypatch.setattr(bn, "user_directory", _raiser)
    assert adapter.user_directory() is None
    monkeypatch.delattr(bn, "user_directory")
    assert adapter.user_directory() is None


def test_is_inside(tmp_path):
    inner = tmp_path / "a" / "b"
    inner.mkdir(parents=True)
    assert adapter.is_inside(str(inner), str(tmp_path / "a")) and adapter.is_inside(str(tmp_path), str(tmp_path))
    assert not adapter.is_inside(str(tmp_path), str(inner)) and not adapter.is_inside(str(inner), None)
    assert not adapter.is_inside(str(inner), "")


def test_register_command_prefers_global_commands(monkeypatch):
    calls = []
    assert adapter.register_command("Tool\\Global", "d", lambda: calls.append("g")) == "global"
    assert bn.PluginCommand.invoke("Tool\\Global") and calls == ["g"]
    monkeypatch.delattr(bn.PluginCommand, "register_global")
    assert adapter.register_command("Tool\\View", "d", lambda: calls.append("v"), lambda: False) == "view"
    assert adapter.register_command("Tool\\Always", "d", lambda: calls.append("a")) == "view"
    view = bn.FakeBinaryView(b"\x00")
    assert bn.PluginCommand.invoke("Tool\\View", view) is False
    assert bn.PluginCommand.invoke("Tool\\Always", view) is True and calls == ["g", "a"]
