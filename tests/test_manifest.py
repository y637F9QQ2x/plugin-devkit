"""plugin.json and the repository files must satisfy the Extension Manager rules."""

from __future__ import annotations

import json
import os
import re

import pytest

from plugin_devkit import __version__
from plugin_devkit.core.markdown import display_issues
from plugin_devkit.plugin import COMMANDS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REQUIRED = {
    "pluginmetadataversion": int,
    "name": str,
    "type": list,
    "api": list,
    "description": str,
    "longdescription": str,
    "license": dict,
    "platforms": list,
    "installinstructions": dict,
    "dependencies": dict,
    "version": str,
    "author": str,
    "minimumbinaryninjaversion": int,
}
VERSION_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*))?")
ALLOWED_TYPES = {"core", "ui", "architecture", "binaryview", "helper", "sync"}
FORBIDDEN_NAME_WORDS = ("binary ninja", "binja", "plugin", "extension")
PLATFORMS = ["Darwin", "Linux", "Windows"]
INSTALL_INSTRUCTION = "Install via the Extension Manager (Plugins > Manage Extensions)."


def _read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8", newline="") as handle:
        return handle.read()


@pytest.fixture(scope="module")
def manifest() -> dict:
    return json.loads(_read("plugin.json"))


def test_required_keys_and_types(manifest):
    for key, kind in REQUIRED.items():
        assert key in manifest, f"missing key {key}"
        value = manifest[key]
        assert isinstance(value, kind) and not isinstance(value, bool), f"{key} has type {type(value).__name__}"
    assert set(manifest) == set(REQUIRED), "unexpected keys in plugin.json"


def test_plugin_json_is_canonical_lf_text(manifest):
    with open(os.path.join(ROOT, "plugin.json"), "rb") as handle:
        raw = handle.read()
    assert b"\r" not in raw
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert raw.decode("utf-8") == json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def test_metadata_version_and_api(manifest):
    assert manifest["pluginmetadataversion"] == 2
    assert manifest["api"] == ["python3"]


def test_types(manifest):
    assert manifest["type"] == ["helper"]
    assert set(manifest["type"]) <= ALLOWED_TYPES


def test_platforms_install_instructions_and_dependencies(manifest):
    assert manifest["platforms"] == PLATFORMS
    # Not shown since Binary Ninja 4.1, but the key is kept with the one sentence that points to the
    # Extension Manager; there are no dependencies (standard library only).
    assert manifest["installinstructions"] == {platform: INSTALL_INSTRUCTION for platform in PLATFORMS}
    assert manifest["dependencies"] == {}


def test_name(manifest):
    name = manifest["name"]
    assert 1 <= len(name) <= 64 and name.strip() == name
    for word in FORBIDDEN_NAME_WORDS:
        assert word not in name.lower(), f"name must not contain {word!r}"
    assert name == "Author Devkit"


def test_descriptions(manifest):
    assert manifest["description"] == "Lints plugin.json and READMEs, checks releases, scaffolds tested plugins"
    assert 0 < len(manifest["description"]) <= 80 and "\n" not in manifest["description"]


def test_longdescription_is_what_the_extension_manager_shows(manifest):
    # 100 or more characters: the Extension Manager shows it instead of README.md, whose relative
    # LICENSE link would not resolve there. It must describe only what the plugin does.
    text = manifest["longdescription"]
    assert len(text) >= 100 and text == text.strip()
    assert "\n\n## Features\n\n" in text and "\n\n## Usage\n\n" in text
    assert display_issues(text, "longdescription") == []  # absolute image and link URLs only
    for label, _, _ in COMMANDS:
        assert label in text, label
    assert "`Plugins > Author Devkit`" in text and "`Settings > Author Devkit`" in text
    assert "python -m plugin_devkit.core.cli lint PATH" in text
    # The Extension Manager shows this text, not the README, so it credits the projects too.
    for name in ("Vector35/community-plugins", "Vector35/plugin_actions", "Vector35/sample_plugin"):
        assert name in text, name
    assert "not affiliated with or endorsed by Vector 35" in text
    assert "Kazuma" not in text  # no byline in shipped prose


def test_version(manifest):
    assert VERSION_RE.fullmatch(manifest["version"])
    assert manifest["version"] == "1.1.3" == __version__


def test_author_minimum_version_and_dependencies(manifest):
    assert manifest["author"] == "Kazuma Matsumoto"
    minimum = manifest["minimumbinaryninjaversion"]
    assert type(minimum) is int and minimum == 10601
    assert not os.path.exists(os.path.join(ROOT, "requirements.txt"))  # standard library only


def test_license_matches_the_license_file(manifest):
    assert manifest["license"] == {"name": "MIT", "text": _read("LICENSE")}
    assert _read("LICENSE").startswith("MIT License\n\nCopyright (c) 2026 Kazuma Matsumoto\n\nPermission is hereby granted")


def test_manifest_file_encoding():
    raw = _read("plugin.json")
    assert not raw.startswith("\ufeff") and raw.endswith("\n")


def test_readme_images_use_absolute_urls():
    readme = _read("README.md")
    for target in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", readme):
        assert target.startswith("https://"), target


def test_repository_files():
    for name in ("plugin.json", "LICENSE", "README.md", "__init__.py", ".gitignore", "pyproject.toml"):
        assert os.path.isfile(os.path.join(ROOT, name)), name
    for name in ("__init__.py", "plugin.py", "bn_adapter.py", "core/__init__.py"):
        assert os.path.isfile(os.path.join(ROOT, "plugin_devkit", name)), name
    ignored = set(_read(".gitignore").split())
    assert {"__pycache__/", "*.pyc", ".pytest_cache/", "*.bndb", "dist/", "*.egg-info/", ".coverage", "htmlcov/"} <= ignored
    pyproject = _read("pyproject.toml")
    assert "[tool.pytest.ini_options]" in pyproject
    assert 'testpaths = ["tests"]' in pyproject
    assert 'addopts = "--import-mode=importlib -q"' in pyproject


def test_engineering_files_are_pinned():
    assert _read(".gitattributes") == "* text=auto eol=lf\n"
    pyproject = _read("pyproject.toml")
    assert "[tool.coverage.report]" in pyproject
    assert "fail_under = 90" in pyproject and 'include = ["plugin_devkit/core/*"]' in pyproject
    ci = _read(os.path.join(".github", "workflows", "ci.yml"))
    # The 2-OS matrix on every supported Python; a cancelled macOS job fails the whole run.
    assert "      fail-fast: false\n" in ci
    assert "        os: [ubuntu-latest, windows-latest]\n" in ci
    assert '        python-version: ["3.10", "3.11", "3.12", "3.13"]\n' in ci
    assert "macos" not in ci.lower()
    assert "coverage run -m pytest" in ci and "Core coverage (at least 90%)" in ci and "coverage report" in ci
    release = _read(os.path.join(".github", "workflows", "release.yml"))
    assert "Vector35/plugin_actions@v1" in release and "workflow_dispatch" in release


def test_timing_assertions_are_opt_in():
    # Wall-clock bounds go red on busy shared CI runners although the code is correct, so every one
    # is checked only when PLUGIN_DEVKIT_PERF is set.
    tests = os.path.join(ROOT, "tests")
    for name in sorted(os.listdir(tests)):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(tests, name), encoding="utf-8") as handle:
            lines = handle.read().split("\n")
        for number, line in enumerate(lines):
            if re.search(r"perf_counter\(\)\s*-\s*\w+\s*<", line) and "re.search" not in line:
                assert 'os.environ.get("PLUGIN_DEVKIT_PERF")' in lines[number - 1], f"{name}:{number + 1}"
