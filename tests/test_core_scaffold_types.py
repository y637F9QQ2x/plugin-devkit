"""Scaffold options: plugin types (the ui variant), requirements, the release workflow and names."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from devkit_helpers import rule_violations

from plugin_devkit.core.errors import ScaffoldError
from plugin_devkit.core.fsutil import write_tree
from plugin_devkit.core.linter import lint_manifest
from plugin_devkit.core.repo import lint_folder
from plugin_devkit.core.requirements import parse_requirements
from plugin_devkit.core.scaffold import (
    REQUIREMENTS_HEADER,
    TYPE_CONDITIONS,
    generate_scaffold,
    parse_requirement_lines,
    plugin_name_warnings,
    render_template,
)

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))


def scaffold(features=(), **kwargs):
    kwargs.setdefault("year", 2026)
    return generate_scaffold("Tool Kit", "tool_kit", "Jane Doe", list(features), **kwargs)


def test_ui_type_adds_a_ui_action_and_the_fake_binaryninjaui():
    files = scaffold(plugin_types=["ui"])
    assert json.loads(files["plugin.json"])["type"] == ["ui"]
    plugin = files["tool_kit/plugin.py"]
    adapter = files["tool_kit/bn_adapter.py"]
    assert "UIAction.registerAction(UI_ACTION)" in plugin and 'Menu.mainMenu("Plugins")' in plugin
    # binaryninjaui is imported before PySide6.
    assert adapter.index("import binaryninjaui") < adapter.index("from PySide6.QtGui import QGuiApplication")
    assert "tests/fake_binaryninja/binaryninjaui/__init__.py" in files
    assert "Copy Function Summary" in files["README.md"]
    for path in ("tool_kit/plugin.py", "tool_kit/bn_adapter.py"):
        assert rule_violations(path, files[path], "tool_kit") == []
    helper = scaffold()
    assert "UIAction" not in helper["tool_kit/plugin.py"] and "tests/fake_binaryninja/binaryninjaui/__init__.py" not in helper


def test_the_generated_fake_binaryninjaui_is_the_one_these_tests_use():
    with open(os.path.join(TESTS_DIR, "fake_binaryninja", "binaryninjaui", "__init__.py"), encoding="utf-8") as handle:
        ours = handle.read().replace("\r\n", "\n")
    assert scaffold(plugin_types=["ui"])["tests/fake_binaryninja/binaryninjaui/__init__.py"] == ours


def test_type_conditions_in_templates():
    assert "type_ui" in TYPE_CONDITIONS and len(TYPE_CONDITIONS) == 6
    assert render_template("@@IF type_ui@@\nui\n@@ELSE@@\nother\n@@ENDIF@@", {}, ["type_ui"]) == "ui"
    with pytest.raises(ScaffoldError):
        render_template("@@IF type_gui@@\n@@ENDIF@@", {}, [])


def test_requirements_file():
    files = scaffold(["requirements"])
    assert files["requirements.txt"] == REQUIREMENTS_HEADER
    files = scaffold(requirements=["pefile>=2023.2.7", "capstone; python_version >= '3.10'"])
    text = files["requirements.txt"]
    assert text.endswith("pefile>=2023.2.7\ncapstone; python_version >= '3.10'\n")
    parsed = parse_requirements(text)
    assert parsed.problems == () and [requirement.key for requirement in parsed.requirements] == ["pefile", "capstone"]
    assert "requirements.txt" in files["README.md"]
    manifest = json.loads(files["plugin.json"])
    assert lint_manifest(manifest, files["LICENSE"], files["README.md"], requirements_text=text) == []


def test_parse_requirement_lines():
    assert parse_requirement_lines("") == ()
    assert parse_requirement_lines("pefile; capstone ;;") == ("pefile", "capstone")
    assert parse_requirement_lines('x; python_version < "3.11"; y') == ('x; python_version < "3.11"', "y")
    assert parse_requirement_lines("a\nb; sys_platform == 'win32'") == ("a", "b; sys_platform == 'win32'")
    with pytest.raises(ScaffoldError):
        parse_requirement_lines(None)  # type: ignore[arg-type]


def test_release_workflow_is_the_official_wrapper():
    workflow = scaffold(["release"])[".github/workflows/release.yml"]
    assert "workflow_dispatch:" in workflow and "uses: Vector35/plugin_actions@v1" in workflow
    assert "dry-run:" in workflow and "concurrency:" in workflow and "contents: write" in workflow
    assert "needs: test" in workflow and "python -m pytest tests/" in workflow
    assert "tags:" not in workflow  # releases are not triggered by pushing tags


def test_scaffold_workflows_use_the_action_majors_of_this_repository():
    import re

    files = scaffold(["ci", "release"])
    with open(os.path.join(TESTS_DIR, "..", ".github", "workflows", "ci.yml"), encoding="utf-8") as handle:
        own = handle.read()
    own_majors = dict(re.findall(r"uses: (actions/[a-z-]+)@(v\d+)", own))
    assert own_majors.get("actions/checkout") and own_majors.get("actions/setup-python")
    with open(os.path.join(TESTS_DIR, "..", "README.md"), encoding="utf-8") as handle:
        readme = handle.read()
    for text in (files[".github/workflows/ci.yml"], files[".github/workflows/release.yml"], readme):
        used = re.findall(r"uses: (actions/[a-z-]+)@(v\d+)", text)
        assert used
        for action, major in used:
            assert own_majors.get(action) == major, (action, major)


def test_names_with_style_words_are_allowed_with_advice():
    files = generate_scaffold("Shell Extension Parser", "shell_parser", "Jane Doe", [], year=2026)
    assert json.loads(files["plugin.json"])["name"] == "Shell Extension Parser"
    assert plugin_name_warnings("Shell Extension Parser") and plugin_name_warnings("Tool Kit") == []
    assert plugin_name_warnings(" Tool") == []  # whitespace is a problem, not advice


def _run_pytest(root: str) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment.pop("PYTEST_ADDOPTS", None)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider"],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )


def test_generated_ui_plugin_passes_its_own_tests(tmp_path):
    root = str(tmp_path / "tool-kit")
    write_tree(root, scaffold(["settings", "requirements", "release"], plugin_types=["ui", "helper"], requirements=["pefile"]))
    assert lint_folder(root) == []
    result = _run_pytest(root)
    assert result.returncode == 0, result.stdout + result.stderr
    assert " passed" in result.stdout
