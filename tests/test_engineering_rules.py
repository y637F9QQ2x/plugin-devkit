"""Static checks of the engineering rules on this repository (no plugin code is run)."""

from __future__ import annotations

import ast
import os

import pytest
from devkit_helpers import entry_point_violations, rule_violations

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = "plugin_devkit"


def _python_files(base: str) -> list[str]:
    found = []
    for directory, subdirectories, files in os.walk(base):
        subdirectories[:] = [name for name in subdirectories if name != "__pycache__"]
        found.extend(os.path.join(directory, name) for name in files if name.endswith(".py"))
    return sorted(found)


def _rel(path: str) -> str:
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


PACKAGE_FILES = [os.path.join(ROOT, "__init__.py")] + _python_files(os.path.join(ROOT, PACKAGE))
CORE_FILES = _python_files(os.path.join(ROOT, PACKAGE, "core"))
TEST_FILES = _python_files(os.path.join(ROOT, "tests"))


def test_file_lists_are_complete():
    names = {_rel(path) for path in PACKAGE_FILES}
    for module in ("linter", "scaffold", "readme_checker", "release_checker"):
        assert f"{PACKAGE}/core/{module}.py" in names
    assert {f"{PACKAGE}/plugin.py", f"{PACKAGE}/bn_adapter.py", f"{PACKAGE}/__init__.py", "__init__.py"} <= names
    assert len(CORE_FILES) >= 15 and TEST_FILES


@pytest.mark.parametrize("path", PACKAGE_FILES, ids=_rel)
def test_package_sources_follow_the_rules(path):
    assert rule_violations(_rel(path), _read(path), PACKAGE) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import asyncio\n", "imports asyncio"),
        ("import subprocess\n", "imports subprocess"),
        ("import os\nos.remove('x')\n", "uses os.remove"),
        ("import os\nos.unlink('x')\n", "uses os.unlink"),
        ("import os\nos.execvp('x', [])\n", "uses os.execvp"),
        ("import os\nos.spawnlp(0, 'x')\n", "uses os.spawnlp"),
        ("import os\nos.posix_spawn('x', [], {})\n", "uses os.posix_spawn"),
        ("import os\nos.forkpty()\n", "uses os.forkpty"),
        ("import os\nrun = os.system\n", "uses os.system"),
        ("from os import system\n", "imports os.system"),
        ("from os import popen as p\n", "imports os.popen"),
        ("eval('1')\n", "calls eval"),
        ("import os as o\no.system('x')\n", "uses os.system"),
        ("import os.path\nos.remove('x')\n", "uses os.remove"),
        ("import os\ngetattr(os, 'system')('x')\n", "uses os.system"),
        ("import os as o\ngetattr(o, 'unlink')\n", "uses os.unlink"),
        ("import os\nos.rmdir('x')\n", "uses os.rmdir"),
        ("import os\nos.removedirs('x')\n", "uses os.removedirs"),
        ("import os\nos.kill(1, 9)\n", "uses os.kill"),
        ("import os\nos.killpg(1, 9)\n", "uses os.killpg"),
        ("import os\nos.truncate('x', 0)\n", "uses os.truncate"),
        ("from os import rmdir\n", "imports os.rmdir"),
        ("import shutil\nshutil.rmtree('x')\n", "uses shutil.rmtree"),
        ("import shutil as sh\nsh.move('a', 'b')\n", "uses shutil.move"),
        ("from shutil import rmtree\n", "imports shutil.rmtree"),
        ("import importlib\nimportlib.import_module('x')\n", "uses importlib.import_module"),
        ("import importlib as il\ngetattr(il, 'import_module')('x')\n", "uses importlib.import_module"),
        ("from importlib import import_module\n", "imports importlib.import_module"),
        ("import os\nos.rename('a', 'b')\n", "uses os.rename"),
        ("import os\nos.renames('a', 'b')\n", "uses os.renames"),
        ("import os as o\no.replace('a', 'b')\n", "uses os.replace"),
        ("from os import replace\n", "imports os.replace"),
        ("import pathlib\npathlib.Path('x').unlink()\n", "calls .unlink()"),
        ("from pathlib import Path\nPath('x').rmdir()\n", "calls .rmdir()"),
        ("import os\nvars(os)['system']('x')\n", "uses os.system"),
        ("import os as o\no.__dict__['unlink']('x')\n", "uses os.unlink"),
        ("import shutil\nvars(shutil)['rmtree']('x')\n", "uses shutil.rmtree"),
    ],
)
def test_the_rule_scanner_catches_forbidden_calls(source, expected):
    problems = rule_violations("plugin_devkit/core/x.py", source, PACKAGE)
    assert any(expected in problem for problem in problems), problems


def test_the_rule_scanner_allows_safe_os_functions():
    source = "import os\nos.path.join('a', 'b')\nos.scandir('.')\nos.fstat(0)\nos.open('x', os.O_RDONLY)\nos.extsep\n"
    assert rule_violations("plugin_devkit/core/x.py", source, PACKAGE) == []


def test_the_rule_scanner_allows_safe_getattr_and_aliases():
    source = (
        "import os as o\nimport shutil\nimport importlib.util as u\n"
        "getattr(o, 'O_BINARY', 0)\ngetattr(o, name)\no.path.join('a')\nshutil.copyfile('a', 'b')\n"
        "u.find_spec('x')\ngetattr(shutil, 'copy')\n"
    )
    assert rule_violations("plugin_devkit/core/x.py", source, PACKAGE) == []


def test_the_rule_scanner_allows_safe_replace_and_subscripts():
    source = (
        "import os\nimport dataclasses\n'a'.replace('a', 'b')\ndataclasses.replace(x)\n"
        "vars(os)['sep']\nos.__dict__['path']\nvars(x)['system']\nd['unlink']\n"
    )
    assert rule_violations("plugin_devkit/core/x.py", source, PACKAGE) == []


def _module_level_containers(tree: ast.Module) -> list[str]:
    found = []
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names = [target.id for target in targets if isinstance(target, ast.Name)]
        if names == ["__all__"]:
            continue
        value = node.value
        mutable = isinstance(value, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp))
        if isinstance(value, ast.Call) and getattr(value.func, "id", "") in ("dict", "list", "set", "bytearray"):
            mutable = True
        if mutable:
            found.append(f"{', '.join(names) or '?'} (line {node.lineno})")
    return found


@pytest.mark.parametrize("path", CORE_FILES, ids=_rel)
def test_core_keeps_no_module_level_mutable_containers(path):
    # Constants are tuples, frozensets or MappingProxyType views: nothing a caller could change for everyone.
    assert _module_level_containers(ast.parse(_read(path))) == []


@pytest.mark.parametrize("path", CORE_FILES, ids=_rel)
def test_core_never_imports_binaryninja(path):
    tree = ast.parse(_read(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name.split(".")[0] != "binaryninja" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level > 0 or (node.module or "").split(".")[0] != "binaryninja"


def test_entry_point_shape():
    assert entry_point_violations(_read(os.path.join(ROOT, "__init__.py")), PACKAGE) == []


@pytest.mark.parametrize("path", TEST_FILES, ids=_rel)
def test_tests_parse_with_the_python_310_grammar(path):
    ast.parse(_read(path), filename=path, feature_version=(3, 10))


def test_the_fake_api_is_the_one_under_test():
    import binaryninja

    assert getattr(binaryninja, "FAKE", False)
    assert os.path.abspath(binaryninja.__file__).startswith(os.path.join(ROOT, "tests", "fake_binaryninja"))


@pytest.mark.parametrize("path", PACKAGE_FILES + TEST_FILES, ids=_rel)
def test_sources_are_ascii(path):
    # Non-ASCII text must be written as escapes: no invisible or bidi characters in source.
    with open(path, "rb") as handle:
        assert handle.read().isascii(), _rel(path)


def test_templates_are_utf8_text_without_stray_carriage_returns():
    directory = os.path.join(ROOT, PACKAGE, "templates")
    names = sorted(os.listdir(directory))
    assert names and all(name.endswith(".tmpl") for name in names)
    for name in names:
        with open(os.path.join(directory, name), "rb") as handle:
            data = handle.read()
        assert data.isascii(), name
        assert b"\r" not in data.replace(b"\r\n", b""), name  # CRLF checkouts are normalised by the loader
