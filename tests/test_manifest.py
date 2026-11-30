"""plugin.json and the repository files must satisfy the Extension Manager rules."""

from __future__ import annotations

import json
import os
import re

import pytest

from plugin_devkit import __version__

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
    "version": str,
    "author": str,
    "minimumbinaryninjaversion": int,
}
VERSION_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*))?")
ALLOWED_TYPES = {"core", "ui", "architecture", "binaryview", "helper", "sync"}
FORBIDDEN_NAME_WORDS = ("binary ninja", "binja", "plugin", "extension")
PLATFORMS = ["Darwin", "Linux", "Windows"]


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


def test_metadata_version_and_api(manifest):
    assert manifest["pluginmetadataversion"] == 2
    assert manifest["api"] == ["python3"]


def test_types(manifest):
    assert manifest["type"] == ["helper"]
    assert set(manifest["type"]) <= ALLOWED_TYPES


def test_platforms_and_no_obsolete_keys(manifest):
    assert manifest["platforms"] == PLATFORMS
    # installinstructions is not shown since Binary Ninja 4.1, and Python dependencies
    # come from requirements.txt, so neither key is written.
    assert "installinstructions" not in manifest and "dependencies" not in manifest


def test_name(manifest):
    name = manifest["name"]
    assert 1 <= len(name) <= 64 and name.strip() == name
    for word in FORBIDDEN_NAME_WORDS:
        assert word not in name.lower(), f"name must not contain {word!r}"
    assert name == "Author Devkit"


def test_descriptions(manifest):
    assert manifest["description"] == "Lints plugin.json and READMEs, checks releases, scaffolds tested plugins"
    assert 0 < len(manifest["description"]) <= 80 and "\n" not in manifest["description"]
    assert manifest["longdescription"] == ""  # the Extension Manager then shows README.md


def test_version(manifest):
    assert VERSION_RE.fullmatch(manifest["version"])
    assert manifest["version"] == "1.0.0" == __version__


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
    assert {"__pycache__/", "*.pyc", ".pytest_cache/", "*.bndb", "dist/", "*.egg-info/", ".coverage"} <= ignored
    pyproject = _read("pyproject.toml")
    assert "[tool.pytest.ini_options]" in pyproject
    assert 'testpaths = ["tests"]' in pyproject
    assert 'addopts = "--import-mode=importlib -q"' in pyproject
