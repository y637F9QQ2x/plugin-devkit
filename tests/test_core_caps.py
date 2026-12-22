"""Every cap that drops data says so: one extra finding per cap, with an existing rule code."""

from __future__ import annotations

import os
from typing import Any

from devkit_helpers import LICENSE_TEXT, VALID_README, valid_manifest, write_plugin

from plugin_devkit.core import linter as linter_module
from plugin_devkit.core import markdown as markdown_module
from plugin_devkit.core import readme_checker as readme_module
from plugin_devkit.core import repo as repo_module
from plugin_devkit.core import requirements as requirements_module
from plugin_devkit.core.issues import ERROR, WARNING
from plugin_devkit.core.linter import lint_manifest
from plugin_devkit.core.markdown import display_issues
from plugin_devkit.core.readme_checker import check_readme
from plugin_devkit.core.repo import lint_folder, nested_plugin_folders
from plugin_devkit.core.requirements import requirements_issues


def changed(**changes: Any) -> dict[str, Any]:
    manifest = valid_manifest()
    manifest.update(changes)
    return manifest


def lint(manifest: Any) -> list:
    return lint_manifest(manifest, LICENSE_TEXT, VALID_README)


def test_unknown_license_keys_past_the_cap_are_counted(monkeypatch):
    monkeypatch.setattr(linter_module, "MAX_UNKNOWN_KEYS", 3)
    license_value = {"name": "MIT", "text": LICENSE_TEXT}
    license_value.update({f"k{index}": 1 for index in range(5)})
    found = [issue for issue in lint(changed(license=license_value)) if issue.code == "license-unknown-key"]
    # name and text are among the first 3 keys, so k0 is listed and k1 to k4 are counted
    assert [issue.field for issue in found[:-1]] == ["license.k0"]
    assert found[-1].field == "license" and found[-1].severity == WARNING
    assert found[-1].message == "4 more unknown license keys were not listed"


def test_unknown_license_keys_under_the_cap_get_no_note():
    license_value = {"name": "MIT", "text": LICENSE_TEXT, "url": "x"}
    found = [issue for issue in lint(changed(license=license_value)) if issue.code == "license-unknown-key"]
    assert [issue.field for issue in found] == ["license.url"]


def test_objects_with_too_many_keys_are_noted(monkeypatch):
    monkeypatch.setattr(linter_module, "MAX_LIST_ITEMS", 2)
    install = {"Darwin": "a", "Linux": "b", "Windows": "c"}
    dependencies = {"pip": [], "apt": [], "other": []}
    issues = lint(changed(installinstructions=install, dependencies=dependencies))
    # platforms (a list of 3) gets the list note; the two objects get theirs
    notes = [issue for issue in issues if issue.code == "list-too-long" and issue.field != "platforms"]
    assert [(issue.field, issue.severity) for issue in notes] == [
        ("installinstructions", WARNING),
        ("dependencies", WARNING),
    ]
    assert notes[0].message == "installinstructions has 3 keys; only the first 2 were checked"
    assert notes[1].message == "dependencies has 3 keys; only the first 2 were checked"


def test_objects_within_the_cap_get_no_note():
    assert not [issue for issue in lint(valid_manifest()) if issue.code == "list-too-long"]


def test_invalid_unicode_past_the_report_cap_is_counted(monkeypatch):
    monkeypatch.setattr(linter_module, "MAX_UNICODE_REPORTS", 2)
    manifest = changed(description="a \ud800", author="b \ud800", longdescription="c \ud800")
    manifest["\udfff"] = 1
    found = [issue for issue in lint(manifest) if issue.code == "invalid-unicode"]
    assert len(found) == 3
    assert found[-1].severity == ERROR and found[-1].field == "plugin.json"
    assert found[-1].message == "2 more keys or values with unpaired surrogate escapes were not listed"


def test_invalid_unicode_at_the_cap_gets_no_note(monkeypatch):
    monkeypatch.setattr(linter_module, "MAX_UNICODE_REPORTS", 2)
    found = [issue for issue in lint(changed(description="a \ud800", author="b \ud800")) if issue.code == "invalid-unicode"]
    assert len(found) == 2 and all("more" not in issue.message for issue in found)


def test_requirements_problems_past_the_cap_keep_the_worst_severity(monkeypatch):
    monkeypatch.setattr(requirements_module, "MAX_REPORTED", 2)
    text = "--index-url x\n--extra-index-url y\n--pre\n"
    issues = requirements_issues({}, text)
    assert [issue.code for issue in issues] == ["requirements-unsupported-option"] * 3
    assert issues[-1].severity == WARNING and issues[-1].message.startswith("1 more requirements.txt problems")
    issues = requirements_issues({}, "--index-url x\n--pre\n--find-links z\nbad name ===\n")
    assert issues[-1].code == "requirements-invalid" and issues[-1].severity == ERROR
    assert issues[-1].message == "2 more requirements.txt problems were not listed (from line 3)"


def test_requirements_problems_within_the_cap_get_no_note(monkeypatch):
    monkeypatch.setattr(requirements_module, "MAX_REPORTED", 2)
    issues = requirements_issues({}, "--index-url x\n--pre\n")
    assert len(issues) == 2 and all("more" not in issue.message for issue in issues)


def test_dependencies_pip_past_the_cap_is_noted(monkeypatch):
    monkeypatch.setattr(requirements_module, "MAX_REQUIREMENTS", 2)
    issues = requirements_issues({"dependencies": {"pip": ["a", "b", "c"]}}, "a\nb\nc\n")
    notes = [issue for issue in issues if issue.code == "list-too-long"]
    assert len(notes) == 1 and notes[0].field == "dependencies.pip" and notes[0].severity == WARNING
    assert "has 3 entries; only the first 2 were compared" in notes[0].message
    issues = requirements_issues({"dependencies": {"pip": ["a", "b"]}}, "a\nb\n")
    assert not [issue for issue in issues if issue.code == "list-too-long"]


def test_subfolders_past_the_cap_are_noted(tmp_path, monkeypatch):
    monkeypatch.setattr(repo_module, "MAX_SUBFOLDERS", 2)
    for name in ("a", "b", "c", "d"):
        os.makedirs(tmp_path / "many" / name)
    write_plugin(str(tmp_path / "many" / "a"))
    (issue,) = lint_folder(str(tmp_path / "many"))
    assert issue.code == "manifest-missing"
    assert issue.message == (
        'plugin.json is missing; did you mean the subfolder "a"? It contains a plugin.json '
        "(only the first 2 subfolders were searched; 2 more were not)"
    )
    assert nested_plugin_folders(str(tmp_path / "many")) == ["a"]
    os.makedirs(tmp_path / "few" / "x")
    assert lint_folder(str(tmp_path / "few"))[0].message == "plugin.json is missing"


def test_headings_past_the_cap_are_noted(monkeypatch):
    monkeypatch.setattr(markdown_module, "MAX_HEADINGS", 2)
    monkeypatch.setattr(readme_module, "MAX_HEADINGS", 2)
    issues = check_readme(VALID_README, displayed=False)
    notes = [issue for issue in issues if issue.code == "readme-truncated"]
    assert len(notes) == 1 and notes[0].severity == WARNING
    assert notes[0].message.startswith("README has at least 2 headings; headings past that were not checked")


def test_headings_under_the_cap_get_no_note():
    assert check_readme(VALID_README, displayed=False) == []


def test_reference_definitions_past_the_cap_are_noted(monkeypatch):
    text = "# T\n\n[a]: https://example.com/a\n[b]: https://example.com/b\n"
    assert not [issue for issue in display_issues(text, "README.md") if issue.code == "list-too-long"]
    monkeypatch.setattr(markdown_module, "MAX_DEFINITIONS", 2)
    notes = [issue for issue in display_issues(text, "README.md") if issue.code == "list-too-long"]
    assert len(notes) == 1 and notes[0].severity == WARNING
    assert "at least 2 link reference definitions" in notes[0].message


def test_severities_reuse_the_catalogued_rules():
    from plugin_devkit.core.rules import RULES_BY_CODE

    assert RULES_BY_CODE["list-too-long"].severity == WARNING
    assert RULES_BY_CODE["readme-truncated"].severity == WARNING
    assert RULES_BY_CODE["license-unknown-key"].severity == WARNING
    assert RULES_BY_CODE["invalid-unicode"].severity == ERROR


def test_invalid_unicode_keys_past_the_report_cap_are_counted(monkeypatch):
    monkeypatch.setattr(linter_module, "MAX_UNICODE_REPORTS", 0)
    manifest = valid_manifest()
    manifest["\udfff"] = 1
    found = [issue for issue in lint(manifest) if issue.code == "invalid-unicode"]
    assert [issue.message for issue in found] == ["1 more keys or values with unpaired surrogate escapes were not listed"]
