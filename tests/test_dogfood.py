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
    "release-tag-misnamed",
    "release-tags-truncated",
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
    # plugin.json has a longdescription of 100 or more characters, which the Extension Manager
    # shows instead of README.md: the one (info) finding says so, and its links are checked too.
    assert [(issue.code, issue.severity) for issue in lint_folder(ROOT)] == [("longdescription-displayed", "info")]
    # The README is shown on GitHub, not in the Extension Manager, so its relative LICENSE link is fine.
    assert check_readme(_readme(), displayed=False) == []
    assert [issue.code for issue in check_readme(_readme())] == ["link-relative"]


def test_readme_ends_with_the_license_line_and_has_no_byline():
    readme = _readme()
    assert readme.endswith("\nMIT, see [LICENSE](LICENSE).\n")
    assert "Kazuma Matsumoto" not in readme


def _section(readme: str, title: str) -> str:
    """The text of one ``##`` section, with line breaks folded into spaces."""
    start = readme.index(f"\n## {title}\n")
    end = readme.find("\n## ", start + 1)
    return " ".join(readme[start : end if end >= 0 else len(readme)].split())


def test_prior_art_credits_the_projects_it_follows():
    prior_art = _section(_readme(), "Prior art")
    for name in (
        "Vector35/sample_plugin",
        "Vector35/community-plugins",
        "generate_plugininfo.py",
        "Vector35/plugin_actions",
        "Vector35/release_helper",
        "CommonMark Spec",
        "John MacFarlane",
        "Git documentation",
        "PEP 508",
        "PEP 440",
        "SPDX Specification",
    ):
        assert name in prior_art, name
    for license_name in ("MIT license", "CC BY-SA 4.0", "GPL-2.0", "public domain", "Community Specification License 1.0"):
        assert license_name in prior_art, license_name
    assert "No code from these projects is used; this implementation follows the public" in prior_art
    assert "not affiliated with or endorsed by Vector 35" in prior_art
    words = set(re.findall(r"[a-z]+", prior_art.casefold()))
    assert not words & {"first", "only", "best", "better", "faster", "superior"}
    # The one copied file is named, with its origin and license, in the License section.
    license_section = _section(_readme(), "License")
    assert ".github/workflows/release.yml" in license_section and "Vector35/sample_plugin" in license_section
    assert "MIT" in license_section


def test_this_repository_is_release_ready_apart_from_git_state():
    # Whether the checkout is a git repository with a v1.0.0 tag depends on where it lives.
    issues = check_release_ready(ROOT)
    # Apart from git state, the one finding is the note that longdescription is shown instead of README.md.
    assert {issue.code for issue in issues} - GIT_STATE_CODES == {"longdescription-displayed"}, issues
    assert all(issue.severity == "info" for issue in issues if issue.code == "longdescription-displayed")


def test_readme_tables_end_with_a_blank_line():
    # In GitHub Flavored Markdown a table ends only at a blank line: a paragraph right after the
    # last row would render as one more row of the table.
    lines = _readme().split("\n")
    for number, line in enumerate(lines[:-1]):
        if line.startswith("|"):
            following = lines[number + 1]
            assert following.startswith("|") or not following.strip(), f"README.md line {number + 2}"
    readme_rules = _readme().index("| `readme-no-license` |")
    assert readme_rules < _readme().index("A usage section is a heading containing") < _readme().index("#### Release readiness")


def test_readme_rule_tables_match_the_catalogue():
    documented = dict(re.findall(r"^\| `([a-z0-9-]+)` \| (error|warning|info) \|", _readme(), re.MULTILINE))
    assert documented == {rule.code: rule.severity for rule in RULES}
    assert len(documented) == len(RULES_BY_CODE)


def test_readme_documents_every_command_setting_and_feature():
    readme = _readme()
    for label, _, _ in COMMANDS:
        assert f"**{label}**" in readme, label
    for key, properties in SETTINGS:
        assert f"| {properties['title']} | `{key}` |" in readme, properties["title"]
    assert "\n## Installation\n" in readme and "Plugins > Manage Extensions" in readme
    assert "PLUGIN_DEVKIT_REAL_BINARIES" in readme  # the opt-in variable of the real-git tests
    for feature in FEATURES:
        assert f"| `{feature}` |" in readme, feature
    for command in ("lint", "readme", "release", "scaffold", "rules"):
        assert f"python -m plugin_devkit.core.cli {command}" in readme
