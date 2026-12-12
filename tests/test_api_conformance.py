"""Keep the fake Binary Ninja API, and the plugin's use of it, honest against the real Python API sources.

The real sources are only parsed (``ast``), never imported, so no Binary Ninja
core or license is needed.  The module is skipped when no installation is found;
set ``BN_PYTHON_API`` to the directory that contains ``binaryninja/`` to point
it at a specific installation.
"""

from __future__ import annotations

import ast
import functools
import inspect
import os
from pathlib import Path

import binaryninja as fake
import pytest

PACKAGE = Path(__file__).resolve().parent.parent / "plugin_devkit"
SOURCES = (PACKAGE / "bn_adapter.py", PACKAGE / "plugin.py")


def _candidates():
    if os.environ.get("BN_PYTHON_API"):
        yield Path(os.environ["BN_PYTHON_API"])
    local = os.environ.get("LOCALAPPDATA")
    if local:
        yield Path(local) / "Programs" / "Vector35" / "BinaryNinja" / "python"
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(env):
            yield Path(os.environ[env]) / "Vector35" / "BinaryNinja" / "python"
    yield Path("/Applications/Binary Ninja.app/Contents/Resources/python")
    yield Path.home() / "binaryninja" / "python"
    yield Path("/opt/binaryninja/python")


API = next((p / "binaryninja" for p in _candidates() if (p / "binaryninja" / "interaction.py").is_file()), None)
pytestmark = pytest.mark.skipif(API is None, reason="no Binary Ninja Python API sources found")


@functools.lru_cache(maxsize=None)
def _tree(name: str) -> ast.Module:
    return ast.parse((API / name).read_text(encoding="utf-8"))


def _class(module: str, name: str) -> ast.ClassDef:
    return next(n for n in _tree(module).body if isinstance(n, ast.ClassDef) and n.name == name)


def _real_params(node: ast.FunctionDef) -> list[str]:
    args = node.args
    names = [a.arg for a in args.posonlyargs + args.args]
    if names and names[0] in ("self", "cls"):
        names = names[1:]
    return [n for n in names + [a.arg for a in args.kwonlyargs] if n != "handle"]


def _fake_params(func) -> list[str]:
    params = list(inspect.signature(func).parameters.values())
    names = [p.name for p in params if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)]
    if names and names[0] in ("self", "cls"):
        names = names[1:]
    return [n for n in names if n != "handle"]


MODULE_FUNCTIONS = {
    "log.py": ["log_info", "log_warn", "log_error"],
    "interaction.py": ["get_text_line_input", "get_directory_name_input", "get_open_filename_input", "get_form_input",
                       "show_message_box", "show_markdown_report"],
    "mainthread.py": ["execute_on_main_thread"],
    "__init__.py": ["core_ui_enabled", "core_version", "core_version_info", "user_plugin_path", "user_directory"],
}
CLASS_METHODS = {
    ("plugin.py", "PluginCommand"): ["register", "register_global"],
    ("settings.py", "Settings"): ["__init__", "register_group", "register_setting", "contains", "get_bool",
                                  "get_string"],
    ("plugin.py", "BackgroundTask"): ["__init__", "finish", "cancel"],
    ("plugin.py", "BackgroundTaskThread"): ["__init__", "run", "start"],
    ("interaction.py", "TextLineField"): ["__init__"],
    ("interaction.py", "ChoiceField"): ["__init__"],
    ("interaction.py", "CheckboxField"): ["__init__"],
    ("interaction.py", "IntegerField"): ["__init__"],
    ("interaction.py", "DirectoryNameField"): ["__init__"],
    ("interaction.py", "OpenFileNameField"): ["__init__"],
}
CLASS_ATTRIBUTES = {
    ("plugin.py", "BackgroundTask"): ["progress", "cancelled", "can_cancel", "finished"],
    ("interaction.py", "TextLineField"): ["result"],
    ("interaction.py", "ChoiceField"): ["result"],
    ("interaction.py", "CheckboxField"): ["result"],
    ("interaction.py", "IntegerField"): ["result"],
    ("interaction.py", "DirectoryNameField"): ["result"],
    ("interaction.py", "OpenFileNameField"): ["result"],
}
ENUMS = ["MessageBoxButtonSet", "MessageBoxIcon"]


@pytest.mark.parametrize("module, name", [(m, n) for m, names in MODULE_FUNCTIONS.items() for n in names])
def test_module_functions(module, name):
    real = next(n for n in _tree(module).body if isinstance(n, ast.FunctionDef) and n.name == name)
    assert _fake_params(getattr(fake, name)) == _real_params(real)


@pytest.mark.parametrize("module, cls, name", [(m, c, n) for (m, c), names in CLASS_METHODS.items() for n in names])
def test_class_methods(module, cls, name):
    real = next(n for n in _class(module, cls).body if isinstance(n, ast.FunctionDef) and n.name == name)
    method = inspect.getattr_static(getattr(fake, cls), name)
    if isinstance(method, (classmethod, staticmethod)):
        method = method.__func__
    fake_names = _fake_params(method)
    real_names = _real_params(real)
    assert fake_names[: len(real_names)] == real_names


def _members(module: str, cls: str) -> set[str]:
    """Names a real class defines, including through its base classes in the same module."""
    names: set[str] = set()
    pending = [cls]
    while pending:
        try:
            node = _class(module, pending.pop())
        except StopIteration:
            continue
        names |= {n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        names |= {n.target.id for n in node.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}
        pending.extend(base.id for base in node.bases if isinstance(base, ast.Name))
    return names


@pytest.mark.parametrize("module, cls, name", [(m, c, n) for (m, c), names in CLASS_ATTRIBUTES.items() for n in names])
def test_attributes_exist(module, cls, name):
    assert name in _members(module, cls), f"{cls}.{name} is not defined by the real API"


@pytest.mark.parametrize("name", ENUMS)
def test_enum_values(name):
    real = _class("enums.py", name)
    values = {t.targets[0].id: ast.literal_eval(t.value) for t in real.body
              if isinstance(t, ast.Assign) and isinstance(t.targets[0], ast.Name)}
    assert {m.name: int(m.value) for m in getattr(fake, name)}.items() <= values.items()


def _exported_names() -> set[str]:
    names: set[str] = set()
    for node in _tree("__init__.py").body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.ImportFrom) and node.level == 1 and (API / f"{node.module}.py").is_file():
            if any(alias.name == "*" for alias in node.names):
                tree = _tree(f"{node.module}.py")
                found = None
                for item in tree.body:
                    if isinstance(item, ast.Assign) and any(getattr(t, "id", "") == "__all__" for t in item.targets):
                        found = set(ast.literal_eval(item.value))
                names |= found if found is not None else {n.name for n in tree.body
                                                          if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            else:
                names.update(alias.asname or alias.name for alias in node.names)
    return names


def _uses() -> set[str]:
    """``bn.<name>`` attributes, ``getattr(bn, "<name>")`` lookups and the names given to ``_log``."""
    used = set()
    for source in SOURCES:
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "bn":
                used.add(node.attr)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args:
                first = node.args[0]
                if node.func.id == "getattr" and len(node.args) >= 2 and isinstance(first, ast.Name) and \
                        first.id == "bn" and isinstance(node.args[1], ast.Constant):
                    used.add(node.args[1].value)
                if node.func.id == "_log" and isinstance(first, ast.Constant):
                    used.add(first.value)
    return used


def test_every_binaryninja_name_the_plugin_uses_is_exported():
    used = _uses()
    assert {"PluginCommand", "Settings", "BackgroundTaskThread", "get_form_input", "execute_on_main_thread",
            "user_directory", "log_info", "log_warn", "log_error"} <= used
    assert used <= _exported_names(), used - _exported_names()
    assert used <= set(dir(fake)), used - set(dir(fake))


def test_background_tasks_are_created_cancellable():
    """The adapter passes ``can_cancel`` positionally: it must stay the second parameter."""
    real = next(n for n in _class("plugin.py", "BackgroundTaskThread").body
                if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    assert _real_params(real)[:2] == ["initial_progress_text", "can_cancel"]
    adapter = (PACKAGE / "bn_adapter.py").read_text(encoding="utf-8")
    assert 'bn.BackgroundTaskThread.__init__(self, f"{title}...", True)' in adapter
