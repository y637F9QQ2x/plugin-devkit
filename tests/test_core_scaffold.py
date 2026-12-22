"""The scaffold: layout, every feature combination, validation, and generated tests that pass."""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys

import pytest
from devkit_helpers import MockRepo, entry_point_violations, rule_violations

import plugin_devkit
from plugin_devkit.core.errors import ScaffoldError
from plugin_devkit.core.fsutil import write_tree
from plugin_devkit.core.linter import lint_manifest
from plugin_devkit.core.readme_checker import check_readme
from plugin_devkit.core.release_checker import check_release_ready
from plugin_devkit.core.repo import lint_folder
from plugin_devkit.core.scaffold import (
    ALL_FEATURES,
    DEVKIT_REF,
    FEATURES,
    MIT_LICENSE,
    generate_scaffold,
    load_template,
    package_name_problems,
    parse_features,
    plugin_name_problems,
    render_template,
    suggest_folder_name,
    suggest_package_name,
)

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
COMBINATIONS = [
    list(combination) for size in range(len(ALL_FEATURES) + 1) for combination in itertools.combinations(ALL_FEATURES, size)
]
BASE_FILES = {
    "__init__.py",
    "tool_kit/__init__.py",
    "tool_kit/core/__init__.py",
    "tool_kit/core/errors.py",
    "tool_kit/core/reader.py",
    "tool_kit/core/summary.py",
    "tool_kit/bn_adapter.py",
    "tool_kit/plugin.py",
    "tests/conftest.py",
    "tests/fake_binaryninja/binaryninja/__init__.py",
    "tests/test_core_reader.py",
    "tests/test_core_summary.py",
    "tests/test_adapter.py",
    "tests/test_manifest.py",
    "tests/test_registration.py",
    "plugin.json",
    "LICENSE",
    "README.md",
    "pyproject.toml",
    ".gitignore",
    ".gitattributes",
}


def scaffold(features=None, **kwargs):
    kwargs.setdefault("year", 2026)
    return generate_scaffold("Tool Kit", "tool_kit", "Jane Doe", list(ALL_FEATURES if features is None else features), **kwargs)


def test_layout_without_and_with_every_feature():
    assert set(scaffold([])) == BASE_FILES
    assert set(scaffold()) == BASE_FILES | {
        "tool_kit/core/hexdump.py",
        "tests/test_core_hexdump.py",
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        "requirements.txt",
    }
    files = scaffold()
    assert list(files) == sorted(files)


def test_repository_hygiene_files():
    files = scaffold()
    assert files[".gitattributes"] == "* text=auto eol=lf\n"  # LF checkouts on Windows runners too
    assert "htmlcov/" in files[".gitignore"].split()
    assert scaffold([])[".gitattributes"] == "* text=auto eol=lf\n"


def test_generated_ci_pins_the_devkit_release():
    ci = scaffold(["ci"])[".github/workflows/ci.yml"]
    assert f"          path: .devkit\n          ref: {DEVKIT_REF}\n" in ci
    # DEVKIT_REF is a version spot: a release that bumps the version must bump it too.
    assert DEVKIT_REF == plugin_devkit.__version__


def test_generated_ci_runs_ubuntu_and_windows_only():
    # A cancelled macOS job fails the whole run even when ubuntu and windows pass.
    ci = scaffold(["ci"])[".github/workflows/ci.yml"]
    assert "        os: [ubuntu-latest, windows-latest]\n" in ci
    assert '        python-version: ["3.10", "3.11", "3.12", "3.13"]\n' in ci
    assert "macos" not in ci.lower()


def test_plugin_json_and_license():
    files = scaffold()
    manifest = json.loads(files["plugin.json"])
    assert list(manifest) == [
        "pluginmetadataversion",
        "name",
        "type",
        "api",
        "description",
        "longdescription",
        "license",
        "platforms",
        "installinstructions",
        "dependencies",
        "version",
        "author",
        "minimumbinaryninjaversion",
    ]
    assert manifest["pluginmetadataversion"] == 2 and manifest["api"] == ["python3"]
    assert manifest["platforms"] == ["Darwin", "Linux", "Windows"] and manifest["type"] == ["helper"]
    # Not shown since Binary Ninja 4.1: only the sentence that points to the Extension Manager, which
    # the linter does not report as obsolete. Python dependencies come from requirements.txt.
    sentence = "Install via the Extension Manager (Plugins > Manage Extensions)."
    assert manifest["installinstructions"] == {platform: sentence for platform in manifest["platforms"]}
    assert manifest["dependencies"] == {}
    assert (manifest["version"], manifest["minimumbinaryninjaversion"], manifest["longdescription"]) == ("1.0.0", 10601, "")
    assert manifest["author"] == "Jane Doe"
    assert lint_manifest(manifest, files["LICENSE"], files["README.md"]) == []
    assert files["LICENSE"] == MIT_LICENSE.format(year=2026, author="Jane Doe") == manifest["license"]["text"]
    assert files["LICENSE"].startswith("MIT License\n\nCopyright (c) 2026 Jane Doe\n\nPermission is hereby granted")
    assert files["tool_kit/__init__.py"] == '"""Plugin package (Binary Ninja loads it through the folder\'s top-level __init__.py)."""\n\n__version__ = "1.0.0"\n'


@pytest.mark.parametrize("features", COMBINATIONS, ids=lambda features: "+".join(features) or "none")
def test_every_feature_combination(features):
    files = scaffold(features)
    for path, content in files.items():
        assert "@@" not in content, path
        assert "\r" not in content and content.endswith("\n"), path
        if path.endswith(".py"):
            compile(content, path, "exec")
            if not path.startswith("tests/"):
                assert rule_violations(path, content, "tool_kit") == [], path
    assert entry_point_violations(files["__init__.py"], "tool_kit") == []
    manifest = json.loads(files["plugin.json"])
    assert lint_manifest(manifest, files["LICENSE"], files["README.md"]) == []
    assert check_readme(files["README.md"]) == []
    plugin = files["tool_kit/plugin.py"]
    assert ("BackgroundTaskThread" in plugin) == ("background" in features)
    assert ("register_setting" in plugin) == ("settings" in features)
    assert ("register_for_address" in plugin) == ("address" in features)
    assert (".github/workflows/release.yml" in files) == ("release" in features)
    assert (".github/workflows/ci.yml" in files) == ("ci" in features)


def test_output_is_deterministic():
    assert scaffold() == scaffold()
    later = scaffold(year=2030)
    assert {path for path in scaffold() if scaffold()[path] != later[path]} == {"LICENSE", "plugin.json"}
    assert generate_scaffold("Tool Kit", "tool_kit", "Jane Doe", ["ci", "settings", "ci"], year=2026) == scaffold(
        ["settings", "ci"]
    )


def test_options():
    files = scaffold(
        [], description="Does one thing", version="2.1", minimum_build=4911, plugin_types=["ui", "helper", "ui"]
    )
    manifest = json.loads(files["plugin.json"])
    assert (manifest["description"], manifest["version"], manifest["minimumbinaryninjaversion"]) == ("Does one thing", "2.1", 4911)
    assert manifest["type"] == ["ui", "helper"]
    assert '__version__ = "2.1"' in files["tool_kit/__init__.py"]
    assert "Does one thing" in files["README.md"]


def test_unusual_names_are_embedded_safely():
    name = 'J\u00fcrgen\'s "Quoted" Tool \u2713'
    files = generate_scaffold(name, "jurgen_tool", "J\u00fcrgen \u4e2d", [], year=2026)
    for path, content in files.items():
        if path.endswith(".py"):
            compile(content, path, "exec")
            assert content.isascii(), path  # names reach Python sources as escaped literals
    assert json.loads(files["plugin.json"])["name"] == name
    assert files["README.md"].startswith(f"# {name}\n")
    assert "Copyright (c) 2026 J\u00fcrgen \u4e2d" in files["LICENSE"]
    assert lint_manifest(json.loads(files["plugin.json"]), files["LICENSE"], files["README.md"]) == []


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"plugin_name": "\u202eTool"}, "control"),
        ({"plugin_name": ""}, "name is empty"),
        ({"plugin_name": " Tool"}, "whitespace"),
        ({"plugin_name": "x" * 65}, "65 characters"),
        ({"plugin_name": "Tool\\Sub"}, "backslash"),
        ({"plugin_name": "Tool\ud800"}, "surrogate"),
        ({"plugin_name": 5}, "must be a string"),
        ({"pkg_name": "Tool"}, "a-z, 0-9 and _"),
        ({"pkg_name": "1tool"}, "a-z, 0-9 and _"),
        ({"pkg_name": "class"}, "keyword"),
        ({"pkg_name": "match"}, "keyword"),
        ({"pkg_name": "json"}, "standard library"),
        ({"pkg_name": "binaryninja"}, "reserved"),
        ({"pkg_name": "tests"}, "reserved"),
        ({"pkg_name": None}, "must be a string"),
        ({"author": ""}, "author is empty"),
        ({"author": "a" * 129}, "longer than 128"),
        ({"author": " Jane"}, "whitespace"),
        ({"author": "Jane\nDoe"}, "control"),
        ({"author": 3}, "must be a string"),
        ({"features": ["nope"]}, "unknown feature"),
        ({"features": "settings"}, "list of feature names"),
        ({"features": [1]}, "unknown feature"),
        ({"description": ""}, "description is empty"),
        ({"description": "d" * 257}, "longer than 256"),
        ({"description": "two\nlines"}, "line breaks"),
        ({"description": None}, "must be a string"),
        ({"version": "v1.0"}, "MAJOR.MINOR"),
        ({"version": 1}, "MAJOR.MINOR"),
        ({"version": "12345678901234.0.0"}, "longer than 16"),
        ({"requirements": "pefile"}, "list of requirement strings"),
        ({"requirements": ["two\nlines"]}, "one non-empty line"),
        ({"requirements": ["bad name here"]}, "not a version specifier"),
        ({"requirements": ["binaryninja"]}, "Binary Ninja provides it"),
        ({"requirements": ["-r other.txt"]}, "pip option"),
        ({"requirements": ["x"] * 101}, "more than 100"),
        ({"year": 1969}, "year"),
        ({"year": True}, "year"),
        ({"minimum_build": -1}, "minimum build"),
        ({"minimum_build": 10**7}, "minimum build"),
        ({"plugin_types": ["nope"]}, "unknown plugin type"),
        ({"plugin_types": []}, "non-empty list"),
        ({"plugin_types": "helper"}, "non-empty list"),
    ],
)
def test_invalid_inputs(kwargs, message):
    arguments = {"plugin_name": "Tool Kit", "pkg_name": "tool_kit", "author": "Jane Doe", "features": []}
    arguments.update(kwargs)
    with pytest.raises(ScaffoldError) as info:
        generate_scaffold(
            arguments.pop("plugin_name"), arguments.pop("pkg_name"), arguments.pop("author"), arguments.pop("features"), **arguments
        )
    assert any(message in problem for problem in info.value.problems), info.value.problems


def test_every_problem_is_reported_at_once():
    with pytest.raises(ScaffoldError) as info:
        generate_scaffold("Tool\\Kit", "Bad", "", ["nope"])
    assert len(info.value.problems) == 4 and "; " in str(info.value)


def test_parse_features():
    assert parse_features("") == ALL_FEATURES
    assert parse_features("all") == ALL_FEATURES
    assert parse_features("  settings, ci;ci  ") == ("settings", "ci")
    assert parse_features("CI release") == ("release", "ci")
    assert parse_features("none") == ()
    with pytest.raises(ScaffoldError, match="unknown feature 'nope'"):
        parse_features("settings, nope")
    with pytest.raises(ScaffoldError):
        parse_features("none, ci")
    with pytest.raises(ScaffoldError):
        parse_features(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("name", "package", "folder"),
    [
        ("Function Stats", "function_stats", "function-stats"),
        ("MyCoolTool", "my_cool_tool", "my-cool-tool"),
        ("3D Viewer", "p_3d_viewer", "3d-viewer"),
        ("J\u00fcrgen's T\u00f6\u00f6l", "jurgen_s_tool", "jurgen-s-tool"),
        ("!!!", "my_tool", "my-tool"),
        ("Json", "json_bn", "json"),
        ("Class", "class_bn", "class"),
        ("\u4e2d\u6587", "my_tool", "my-tool"),
        ("x" * 100, "x" * 64, "x" * 64),
    ],
)
def test_name_suggestions(name, package, folder):
    assert suggest_package_name(name) == package
    assert package_name_problems(package) == []
    assert suggest_folder_name(name) == folder


@pytest.mark.parametrize("name", ["Aux", "Con", "Nul", "PRN", "Com1", "Lpt9"])
def test_windows_device_names_are_not_package_names(tmp_path, name):
    # write_tree refuses '<pkg>/__init__.py' for these, so the form must refuse them first.
    package = name.lower()
    assert "reserved Windows device name" in package_name_problems(package)[0]
    with pytest.raises(ScaffoldError):
        generate_scaffold(name, package, "A", [])
    suggested = suggest_package_name(name)
    assert suggested == package + "_bn" and package_name_problems(suggested) == []
    assert f"{suggested}/__init__.py" in write_tree(str(tmp_path), generate_scaffold(name, suggested, "A", []))


def test_validators_accept_good_values():
    assert plugin_name_problems("Tool Kit") == []
    assert package_name_problems("tool_kit2") == []


def test_render_template_directives():
    template = "a\n@@IF settings@@\nb @@PKG@@\n@@ELSE@@\nc\n@@ENDIF@@\n@@IF !ci@@\nd\n@@IF address@@\ne\n@@ENDIF@@\n@@ENDIF@@\nz"
    assert render_template(template, {"PKG": "p"}, ["settings"]) == "a\nb p\nd\nz"
    assert render_template(template, {"PKG": "p"}, ["ci", "address"]) == "a\nc\nz"
    assert render_template(template, {"PKG": "p"}, ["address"]) == "a\nc\nd\ne\nz"
    assert render_template("@@A@@ @@B@@", {"A": "@@B@@", "B": "x"}, []) == "@@B@@ x"  # one pass only


@pytest.mark.parametrize(
    "template",
    ["@@IF nope@@\n@@ENDIF@@", "@@IF@@", "@@ELSE@@", "@@IF ci@@\n@@ELSE@@\n@@ELSE@@\n@@ENDIF@@", "@@ENDIF@@", "@@IF ci@@", "@@MISSING@@", "@@ENDIF ci@@"],
)
def test_render_template_errors(template):
    with pytest.raises(ScaffoldError):
        render_template(template, {}, ["ci"])


def test_load_template_errors():
    assert load_template("gitignore.tmpl").startswith("__pycache__/")
    for name in ("../plugin.py", "missing.tmpl", "x.txt"):
        with pytest.raises(ScaffoldError):
            load_template(name)


def test_features_are_documented():
    assert set(FEATURES) == set(ALL_FEATURES) == {"settings", "background", "address", "release", "ci", "requirements"}
    assert all(FEATURES[name] for name in FEATURES)


def test_the_generated_fake_api_is_the_one_these_tests_use():
    with open(os.path.join(TESTS_DIR, "fake_binaryninja", "binaryninja", "__init__.py"), encoding="utf-8") as handle:
        ours = handle.read().replace("\r\n", "\n")
    assert scaffold()["tests/fake_binaryninja/binaryninja/__init__.py"] == ours


def _run_pytest(root: str) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment.pop("PYTEST_ADDOPTS", None)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider"],  # pyproject.toml adds -q
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )


@pytest.mark.parametrize("features", [list(ALL_FEATURES), [], ["settings"], ["background", "address"]], ids=lambda f: "+".join(f) or "none")
def test_generated_test_suite_passes(tmp_path, features):
    root = str(tmp_path / "tool-kit")
    write_tree(root, scaffold(features))
    result = _run_pytest(root)
    assert result.returncode == 0, result.stdout + result.stderr
    assert " passed" in result.stdout and "failed" not in result.stdout


def test_generated_core_meets_its_coverage_gate(tmp_path):
    pytest.importorskip("coverage")
    root = str(tmp_path / "tool-kit")
    write_tree(root, scaffold())
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    run = subprocess.run(
        [sys.executable, "-m", "coverage", "run", "-m", "pytest", "-p", "no:cacheprovider"],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    report = subprocess.run(
        [sys.executable, "-m", "coverage", "report"], cwd=root, env=environment, capture_output=True, text=True, timeout=120
    )
    assert report.returncode == 0, report.stdout + report.stderr  # pyproject.toml sets fail_under = 90


def test_generated_repository_lints_clean_and_is_release_ready(tmp_path):
    root = str(tmp_path / "tool-kit")
    write_tree(root, scaffold())
    assert lint_folder(root) == []
    repo = MockRepo(root)
    repo.annotated_tag("v1.0.0", repo.second)
    assert check_release_ready(root) == []
