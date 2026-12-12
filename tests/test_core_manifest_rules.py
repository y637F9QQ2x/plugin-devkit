"""The calibration against the official validators: required versus recommended keys, the
repairs the release action makes, display rules, length limits, line numbers, and
requirements.txt in a plugin folder."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from devkit_helpers import LICENSE_TEXT, VALID_README, valid_manifest, write_file, write_plugin

from plugin_devkit.core.issues import ERROR, INFO, WARNING
from plugin_devkit.core.jsonsafe import key_lines, trailing_comma_line
from plugin_devkit.core.linter import (
    EXTENSION_MANAGER_INSTRUCTION,
    LONGDESCRIPTION_MIN,
    RECOMMENDED_KEYS,
    REQUIRED_KEYS,
    displayed_text,
    lint_manifest,
    name_problems,
)
from plugin_devkit.core.repo import attach_lines, lint_folder, load_repo, nested_plugin_folders

LONG = "x" * LONGDESCRIPTION_MIN


def lint(manifest: Any, readme: Any = VALID_README, **kwargs: Any) -> list:
    return lint_manifest(manifest, LICENSE_TEXT, readme, **kwargs)


def codes(issues: list) -> list[str]:
    return [issue.code for issue in issues]


def changed(**changes: Any) -> dict[str, Any]:
    manifest = valid_manifest()
    manifest.update(changes)
    return manifest


def test_required_and_recommended_keys_follow_the_release_tools():
    assert set(REQUIRED_KEYS) == {
        "name",
        "api",
        "description",
        "license",
        "version",
        "author",
        "longdescription",
        "minimumbinaryninjaversion",
    }
    assert set(RECOMMENDED_KEYS) == {"pluginmetadataversion", "type", "platforms"}
    # installinstructions and dependencies are not checked by the official validator.
    minimal = valid_manifest()
    for key in ("installinstructions", "dependencies"):
        del minimal[key]
    assert lint(minimal) == []
    for key in RECOMMENDED_KEYS:
        manifest = valid_manifest()
        del manifest[key]
        (issue,) = lint(manifest)
        assert issue.severity == WARNING and issue.field == key


@pytest.mark.parametrize(
    "name",
    ["Shell Extension Parser", "File Extension Fixer", "Plugin Loader Analyzer", "MyPlugin", "Binja Helpers", "Binary-Ninja Tools"],
)
def test_style_words_are_warnings(name):
    (issue,) = lint(changed(name=name))
    assert issue.code == "name-forbidden-word" and issue.severity == WARNING


@pytest.mark.parametrize("name", ["Pluginator", "Extensionless Tool", "Unplugged", "Plugging Gaps", "Pre-extensions-x"[:3] + "tool"])
def test_style_words_match_whole_words_only(name):
    assert name_problems(name) == []


def test_legacy_plugin_nesting_is_explained_and_its_keys_linted():
    issues = lint({"plugin": valid_manifest()})
    assert codes(issues) == ["legacy-plugin-nesting"] and issues[0].severity == ERROR
    nested = valid_manifest()
    nested["api"] = ["python2"]
    issues = lint({"plugin": nested, "extra": 1})
    assert codes(issues) == ["legacy-plugin-nesting", "api-python2"]
    assert '"extra"' in issues[0].message and "ignored" in issues[0].message
    assert codes(lint({"plugin": "not an object", **valid_manifest()})) == ["unknown-key"]


def test_camel_case_minimum_version():
    manifest = valid_manifest()
    manifest["minimumBinaryNinjaVersion"] = manifest.pop("minimumbinaryninjaversion")
    (issue,) = lint(manifest)
    assert issue.code == "deprecated-key-spelling" and "rename it" in issue.message
    manifest["minimumBinaryNinjaVersion"] = "10601"
    assert codes(lint(manifest)) == ["deprecated-key-spelling", "wrong-type"]  # the old spelling is still validated
    manifest["minimumBinaryNinjaVersion"] = 10601
    assert codes(lint(manifest, running_build=5000)) == ["deprecated-key-spelling", "minimum-version-newer"]
    both = valid_manifest()
    both["minimumBinaryNinjaVersion"] = 1
    (issue,) = lint(both)
    assert "both are present" in issue.message


def test_metadata_version_missing_is_a_warning():
    manifest = valid_manifest()
    del manifest["pluginmetadataversion"]
    (issue,) = lint(manifest)
    assert issue.code == "metadata-version-missing" and "assumes 2" in issue.message
    manifest["PluginMetadataVersion"] = 2
    issues = lint(manifest)
    assert '(found "PluginMetadataVersion"; keys are case-sensitive)' in issues[0].message


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"type": ["nope"]}, "type-invalid"),
        ({"type": []}, "type-empty"),
        ({"platforms": ["BeOS"]}, "platforms-invalid"),
        ({"platforms": []}, "platforms-empty"),
        ({"installinstructions": {"BeOS": ""}}, "installinstructions-invalid-key"),
        ({"dependencies": {"npm": []}}, "dependencies-invalid-key"),
        ({"dependencies": []}, "wrong-type-ignored"),
    ],
)
def test_values_the_extension_manager_ignores_are_warnings(changes, code):
    (issue,) = lint(changed(**changes))
    assert (issue.code, issue.severity) == (code, WARNING)


@pytest.mark.parametrize(
    ("changes", "code", "limit"),
    [
        ({"name": "n" * 65}, "name-too-long", "64"),
        ({"description": "d" * 257}, "description-too-long", "256"),
        ({"author": "a" * 129}, "author-too-long", "128"),
        ({"version": "1.0." + "1" * 13}, "version-too-long", "16"),
        ({"license": {"name": "L" * 129, "text": LICENSE_TEXT}}, "license-name-too-long", "128"),
    ],
)
def test_length_limits_make_the_import_fail(changes, code, limit):
    issues = [issue for issue in lint(changed(**changes)) if issue.severity == ERROR]
    assert codes(issues) == [code] and f"the limit is {limit}" in issues[0].message
    assert "fail to import" in issues[0].message


def test_length_limit_boundaries():
    assert lint(changed(name="n" * 64, author="a" * 128, version="1.0." + "1" * 12)) == []


def test_longdescription_decides_what_is_displayed():
    assert displayed_text(valid_manifest()) == "README.md"
    assert displayed_text(changed(longdescription="x" * 99)) == "README.md"
    assert displayed_text(changed(longdescription=LONG)) == "longdescription"
    assert displayed_text(changed(longdescription=" " * 200)) == "README.md"
    assert displayed_text([]) == "README.md"
    # A short longdescription is not shown: its images do not matter, the README's do.
    readme = "# T\n## Usage\n## License\n![r](readme.png)\n"
    issues = lint(changed(longdescription="Short ![i](rel.png)"), readme)
    assert codes(issues) == ["longdescription-short", "image-relative"] and issues[1].field == "README.md"
    # A long one is shown: its images matter, the README's are not displayed.
    issues = lint(changed(longdescription=LONG + " ![i](rel.png)"), readme)
    assert codes(issues) == ["longdescription-displayed", "image-relative"] and issues[1].field == "longdescription"
    assert [issue.severity for issue in issues] == [INFO, ERROR]


def test_installinstructions_notes():
    issues = lint(changed(platforms=["Linux"], installinstructions={"Linux": "copy it", "Windows": "copy it", "Darwin": ""}))
    assert codes(issues) == ["installinstructions-unlisted-platform", "obsolete-installinstructions"]
    assert all(issue.severity == INFO for issue in issues)


def test_the_extension_manager_sentence_is_not_an_obsolete_install_note():
    assert EXTENSION_MANAGER_INSTRUCTION == "Install via the Extension Manager (Plugins > Manage Extensions)."
    canonical = {platform: EXTENSION_MANAGER_INSTRUCTION for platform in ("Darwin", "Linux", "Windows")}
    assert lint(changed(installinstructions=canonical, dependencies={})) == []
    padded = {platform: f"  {EXTENSION_MANAGER_INSTRUCTION}\n" for platform in ("Darwin", "Linux", "Windows")}
    assert lint(changed(installinstructions=padded)) == []
    for other in ("Copy the folder into the plugins folder.", EXTENSION_MANAGER_INSTRUCTION + " Then restart."):
        issues = lint(changed(installinstructions={**canonical, "Linux": other}))
        assert codes(issues) == ["obsolete-installinstructions"] and issues[0].severity == INFO


def test_requirements_are_checked_with_the_manifest():
    assert lint(valid_manifest(), requirements_text=None) == []
    assert lint(valid_manifest(), requirements_text="pefile>=1\n") == []
    issues = lint(changed(dependencies={"pip": ["pefile"]}), requirements_text=b"capstone\n")
    assert codes(issues) == ["dependencies-pip-mismatch"]


# ------------------------------------------------------------- line numbers


def test_key_lines():
    text = '{\n  "name": "x",\n  "type": [\n    "helper",\n    "ui"\n  ],\n  "license": {"name": "MIT",\n    "text": "t"},\n  "a b": {"c": [1]},\n  "n": null\n}\n'
    assert key_lines(text) == {
        "name": 2,
        "type": 3,
        "type[0]": 4,
        "type[1]": 5,
        "license": 7,
        "license.name": 7,
        "license.text": 8,
        "n": 10,
    }
    assert key_lines("[1, {\"a\": 2}]") == {"[0]": 1, "[1]": 1, "[1].a": 1} or key_lines("[1, {\"a\": 2}]") == {}
    assert key_lines("") == {} and key_lines("{\"x\": ") == {"x": 1}
    assert key_lines('{"\\u0078": 1}') == {"x": 1}
    assert key_lines('{"bad\\escape": 1}') == {}


def test_key_lines_are_capped(monkeypatch):
    import plugin_devkit.core.jsonsafe as jsonsafe

    monkeypatch.setattr(jsonsafe, "MAX_POSITIONS", 2)
    assert len(key_lines('{"a": 1, "b": 2, "c": 3}')) == 2


def test_trailing_comma_line():
    assert trailing_comma_line('{"a": [1, 2,],\n}') == 1
    assert trailing_comma_line('{"a": 1,\n}') == 1
    assert trailing_comma_line('{"a": ",]"}') is None
    assert trailing_comma_line('{"a": 1}') is None


def test_lint_folder_reports_lines_and_trailing_commas(tmp_path):
    manifest = valid_manifest()
    manifest["api"] = ["python2"]
    root = write_plugin(str(tmp_path / "p"), manifest=manifest)
    (issue,) = lint_folder(root)
    text = open(os.path.join(root, "plugin.json"), encoding="utf-8").read().split("\n")
    assert issue.code == "api-python2" and text[issue.line - 1].strip() == '"python2"'
    broken = json.dumps(valid_manifest(), indent=2)[:-2] + ",\n}"
    root = write_plugin(str(tmp_path / "comma"), manifest=broken)
    (issue,) = lint_folder(root)
    assert issue.code == "manifest-invalid-json" and "trailing comma" in issue.message
    legacy = write_plugin(str(tmp_path / "legacy"), manifest={"plugin": {**valid_manifest(), "api": ["python2"]}})
    issues = lint_folder(legacy)
    assert codes(issues) == ["legacy-plugin-nesting", "api-python2"] and issues[1].line is not None


def test_attach_lines_keeps_existing_lines():
    from plugin_devkit.core.issues import Issue

    issues = [Issue("name", "m", ERROR, "name-empty"), Issue("README.md", "m", ERROR, "image-relative", 3), Issue("x", "m")]
    lined = attach_lines(issues, {"name": 2, "README.md": 9}, {})
    assert [issue.line for issue in lined] == [2, 3, None]
    assert attach_lines(issues, {}, {}) == issues


# ------------------------------------------------------------ plugin folders


def test_missing_manifest_suggests_subfolders(tmp_path):
    write_plugin(str(tmp_path / "one" / "tool"))
    (issue,) = lint_folder(str(tmp_path / "one"))
    assert 'did you mean the subfolder "tool"?' in issue.message
    for name in ("a", "b", "c", "d"):
        write_plugin(str(tmp_path / "many" / name))
    os.makedirs(tmp_path / "many" / ".hidden")
    (issue,) = lint_folder(str(tmp_path / "many"))
    assert 'these subfolders contain one: "a", "b", "c" and 1 more' in issue.message
    os.makedirs(tmp_path / "none" / "sub")
    assert lint_folder(str(tmp_path / "none"))[0].message == "plugin.json is missing"
    assert nested_plugin_folders(str(tmp_path / "absent")) == []


def test_requirements_file_in_a_folder(tmp_path):
    root = write_plugin(str(tmp_path / "p"))
    write_file(os.path.join(root, "Requirements.txt"), "\xef\xbb\xbfpefile\n".encode("latin-1"))
    files = load_repo(root)
    assert files.requirements_file == "Requirements.txt" and files.requirements_text == "pefile\n"
    assert codes(lint_folder(root)) == ["file-name-case", "requirements-encoding"]
    write_file(os.path.join(root, "Requirements.txt"), b"pefile\n\xff\n")
    assert "offset 7" in lint_folder(root)[1].message
    os.remove(os.path.join(root, "Requirements.txt"))
    write_file(os.path.join(root, "requirements.txt"), "binaryninja\n")
    (issue,) = lint_folder(root)
    assert (issue.code, issue.field, issue.line) == ("requirements-binaryninja", "requirements.txt", 1)
