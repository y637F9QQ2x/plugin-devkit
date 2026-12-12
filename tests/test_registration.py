"""The entry point must work under whatever folder name Binary Ninja installs it as."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import uuid

import binaryninja as bn
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MENU = "Author Devkit\\"
EXPECTED_COMMANDS = [
    MENU + "Lint Plugin Folder...",
    MENU + "Check README...",
    MENU + "Check Release Readiness...",
    MENU + "Re-run Last Check",
    MENU + "Lint Installed Plugins",
    MENU + "New Plugin Scaffold...",
    MENU + "Show Rules",
]


def _load_root(name: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "__init__.py"), submodule_search_locations=[ROOT])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def package_name():
    name = "installed_" + uuid.uuid4().hex[:12]
    yield name
    for key in [key for key in sys.modules if key == name or key.startswith(name + ".")]:
        del sys.modules[key]


def _plugin(package_name: str):
    return sys.modules[f"{package_name}.plugin_devkit.plugin"]


def test_registers_under_a_random_package_name(package_name):
    _load_root(package_name)
    assert bn.PluginCommand.names() == EXPECTED_COMMANDS
    # Global commands (Binary Ninja 6.0+): available with no binary view open.
    assert {entry["kind"] for entry in bn.PluginCommand.registered} == {"global"}
    assert all(entry["description"] for entry in bn.PluginCommand.registered)
    assert _plugin(package_name)._REGISTERED is True
    # The modules really live under the random name: nothing is hardcoded.
    for module in ("plugin_devkit.core.linter", "plugin_devkit.core.scaffold", "plugin_devkit.bn_adapter"):
        assert f"{package_name}.{module}" in sys.modules
    assert not bn.logged("warn") and not bn.logged("error")


def test_settings_are_registered(package_name):
    _load_root(package_name)
    assert bn.Settings.groups == {"plugin_devkit": "Author Devkit"}
    assert sorted(bn.Settings.schema) == [
        "plugin_devkit.compareRunningBuild",
        "plugin_devkit.defaultAuthor",
        "plugin_devkit.warningsAsErrors",
    ]
    for properties in bn.Settings.schema.values():
        assert properties["ignore"] == ["SettingsProjectScope", "SettingsResourceScope"]
        json.dumps(properties)
    settings = bn.Settings()
    assert settings.get_bool("plugin_devkit.warningsAsErrors") is False
    assert settings.get_bool("plugin_devkit.compareRunningBuild") is True
    assert settings.get_string("plugin_devkit.defaultAuthor") == ""


def test_second_register_call_is_a_no_op(package_name):
    _load_root(package_name)
    plugin = _plugin(package_name)
    registered = list(bn.PluginCommand.registered)
    schema = dict(bn.Settings.schema)
    assert plugin.register() is False
    assert plugin.register() is False
    assert bn.PluginCommand.registered == registered
    assert bn.Settings.schema == schema


def test_missing_binaryninja_is_tolerated(package_name, monkeypatch):
    monkeypatch.setitem(sys.modules, "binaryninja", None)
    _load_root(package_name)  # the entry point tolerates only an ImportError for binaryninja itself
    assert bn.PluginCommand.registered == []


def test_real_import_errors_are_raised(package_name, monkeypatch):
    # A broken import inside the plugin (here: its plugin module cannot be imported) must not be hidden.
    monkeypatch.setitem(sys.modules, f"{package_name}.plugin_devkit.plugin", None)
    with pytest.raises(ImportError):
        _load_root(package_name)
    assert bn.PluginCommand.registered == []


def test_registration_failures_are_logged_not_raised(package_name, monkeypatch):
    def broken_register(*args, **kwargs):
        raise RuntimeError("no commands today")

    def broken_settings(*args, **kwargs):
        raise RuntimeError("no settings today")

    monkeypatch.setattr(bn.PluginCommand, "register_global", broken_register)
    monkeypatch.setattr(bn, "Settings", broken_settings)
    _load_root(package_name)
    assert _plugin(package_name)._REGISTERED is True
    assert bn.logged("error", "registering the settings failed")
    assert len(bn.logged("error", "registering")) == 1 + len(EXPECTED_COMMANDS)


def test_registered_actions_are_wrapped_and_need_no_view(package_name):
    _load_root(package_name)
    for entry in bn.PluginCommand.registered:
        assert hasattr(entry["action"], "__wrapped__"), entry["name"]
        if entry["name"] == MENU + "Re-run Last Check":
            assert entry["is_valid"]() is False  # disabled until a check has run
        else:
            assert entry["is_valid"] is None
    assert bn.PluginCommand.invoke(MENU + "Show Rules") is True
    assert bn.reports and bn.reports[-1]["title"] == "Author Devkit: Rules"
    assert bn.PluginCommand.invoke(MENU + "Re-run Last Check") is False


def test_older_binary_ninja_gets_view_commands(package_name, monkeypatch):
    # Before Binary Ninja 6.0 there is no register_global: the commands become view commands.
    monkeypatch.delattr(bn.PluginCommand, "register_global")
    _load_root(package_name)
    assert bn.PluginCommand.names() == EXPECTED_COMMANDS
    assert {entry["kind"] for entry in bn.PluginCommand.registered} == {"view"}
    view = bn.FakeBinaryView(b"\x00")
    assert bn.PluginCommand.invoke(MENU + "Show Rules", view) is True
    assert bn.reports[-1]["title"] == "Author Devkit: Rules"
    assert bn.PluginCommand.is_valid(MENU + "Re-run Last Check", view) is False
