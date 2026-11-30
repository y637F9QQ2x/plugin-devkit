"""Author Devkit applied to itself: its own repository passes its own checks, and the
README documents exactly what the code does."""

from __future__ import annotations

import os
import re

from plugin_devkit.core.readme_checker import check_readme
from plugin_devkit.core.release_checker import check_release_ready
from plugin_devkit.core.repo import lint_folder
from plugin_devkit.core.rules import RULES, RULES_BY_CODE
from plugin_devkit.core.scaffold import FEATURES
from plugin_devkit.plugin import COMMANDS, SETTINGS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GIT_STATE_CODES = {
    "release-not-git",
    "release-git-error",
    "release-git-ref-ignored",
    "release-tag-missing",
    "release-tag-unverified",
    "release-tag-unresolved",
    "release-tag-not-head",
    "release-version-behind-tag",
    "release-tag-pending",
    "release-tags-incomplete",
    "release-version-reused",
    "release-next-bump",
    "release-readme-changed",
}


def _readme() -> str:
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as handle:
        return handle.read()


def test_this_repository_lints_clean():
    assert lint_folder(ROOT) == []
    assert check_readme(_readme()) == []


def test_this_repository_is_release_ready_apart_from_git_state():
    # Whether the checkout is a git repository with a v1.0.0 tag depends on where it lives.
    issues = check_release_ready(ROOT)
    assert {issue.code for issue in issues} <= GIT_STATE_CODES, issues


def test_readme_rule_tables_match_the_catalogue():
    documented = dict(re.findall(r"^\| `([a-z0-9-]+)` \| (error|warning|info) \|", _readme(), re.MULTILINE))
    assert documented == {rule.code: rule.severity for rule in RULES}
    assert len(documented) == len(RULES_BY_CODE)


def test_readme_documents_every_command_setting_and_feature():
    readme = _readme()
    for label, _, _ in COMMANDS:
        assert f"**{label}**" in readme, label
    for _, properties in SETTINGS:
        assert f"| {properties['title']} |" in readme, properties["title"]
    for feature in FEATURES:
        assert f"| `{feature}` |" in readme, feature
    for command in ("lint", "readme", "release", "scaffold", "rules"):
        assert f"python -m plugin_devkit.core.cli {command}" in readme
