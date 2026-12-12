"""Release readiness edge cases: the README that longdescription replaces, clones that lack
tags (shallow or tagless), consistent advice for a version behind a released tag, and
messages that name the checked folder in full."""

from __future__ import annotations

import io
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
from devkit_helpers import OFFICIAL_WORKFLOW, VALID_README, MockRepo, plugin_files, valid_manifest, write_file, write_plugin

import plugin_devkit.core.release_checker as release_checker
from plugin_devkit.core.cli import main
from plugin_devkit.core.fsutil import write_tree
from plugin_devkit.core.gitrefs import parse_git_config, read_refs, remote_names
from plugin_devkit.core.issues import ERROR, INFO
from plugin_devkit.core.readme_checker import check_readme
from plugin_devkit.core.release_checker import check_release_ready
from plugin_devkit.core.repo import lint_folder
from plugin_devkit.core.rules import RULES_BY_CODE
from plugin_devkit.core.scaffold import generate_scaffold

GIT = shutil.which("git")
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LONG = ("A long description that the Extension Manager shows in place of the README file. " * 3)[:170]
README_WITH_RELATIVE = VALID_README.replace(
    "## Usage", "![shot](docs/shot.png)\n\nSee [the guide](docs/guide.md).\n\n## Usage"
)


def codes(root: str) -> list[str]:
    issues = check_release_ready(root)
    for issue in issues:
        assert RULES_BY_CODE[issue.code].severity == issue.severity, issue
    return [issue.code for issue in issues]


def manifest_with(**changes: object) -> dict:
    manifest = valid_manifest()
    manifest.update(changes)
    return manifest


def released_plugin(root: str, *, manifest: object = None, readme: str = VALID_README, workflow: str | None = None) -> MockRepo:
    """A plugin folder whose HEAD commit holds its files and is tagged 1.0.0."""
    kwargs = {} if workflow is None else {"workflow": workflow}
    write_plugin(root, manifest=manifest if manifest is not None else valid_manifest(), readme=readme, **kwargs)
    repo = MockRepo(root)
    commit = repo.commit_files(plugin_files(root), "release", repo.second)
    repo.lightweight_tag("1.0.0", commit)
    return repo


def set_config(repo: MockRepo, text: str) -> None:
    write_file(os.path.join(repo.git_dir, "config"), text)


# ------------------------------------------- the README that longdescription replaces


def test_readme_images_and_links_are_not_checked_when_longdescription_is_shown(tmp_path):
    assert len(LONG) == 170
    root = str(tmp_path / "r")
    released_plugin(root, manifest=manifest_with(longdescription=LONG), readme=README_WITH_RELATIVE)
    assert [issue.code for issue in lint_folder(root)] == ["longdescription-displayed"]
    assert codes(root) == ["longdescription-displayed"]  # release agrees with lint: no image-relative


def test_readme_structure_is_still_checked_when_longdescription_is_shown(tmp_path):
    root = str(tmp_path / "r")
    readme = "# Tool for Binary Ninja\n\n![x](docs/x.png) [a](docs/a.md)\n"
    released_plugin(root, manifest=manifest_with(longdescription=LONG), readme=readme)
    assert codes(root) == [
        "longdescription-displayed",
        "readme-title-binary-ninja",
        "readme-no-usage",
        "readme-no-license",
    ]


@pytest.mark.parametrize(
    ("longdescription", "shown"),
    [("", True), ("x" * 99, True), (" " * 200, True), ("x" * 100, False), (LONG, False)],
)
def test_the_100_character_rule_decides_which_readme_findings_count(tmp_path, longdescription, shown):
    root = str(tmp_path / "r")
    released_plugin(root, manifest=manifest_with(longdescription=longdescription), readme=README_WITH_RELATIVE)
    found = codes(root)
    assert ("image-relative" in found) is shown and ("link-relative" in found) is shown
    assert found.count("image-relative") <= 1  # lint and the README check never report it twice


def test_longdescription_inside_the_legacy_nesting_is_honoured(tmp_path):
    root = str(tmp_path / "r")
    released_plugin(root, manifest={"plugin": manifest_with(longdescription=LONG)}, readme=README_WITH_RELATIVE)
    found = codes(root)
    assert "legacy-plugin-nesting" in found and "longdescription-displayed" in found
    assert "image-relative" not in found and "link-relative" not in found


def test_a_changed_readme_is_not_reported_when_it_is_never_shown(tmp_path):
    root = str(tmp_path / "r")
    released_plugin(root, manifest=manifest_with(longdescription=LONG))
    write_file(os.path.join(root, "README.md"), VALID_README + "\nMore.\n")
    assert codes(root) == ["longdescription-displayed"]  # no release-readme-changed
    shown = str(tmp_path / "shown")
    released_plugin(shown)
    write_file(os.path.join(shown, "README.md"), VALID_README + "\nMore.\n")
    assert codes(shown) == ["release-readme-changed"]


def test_without_a_manifest_the_readme_counts_as_shown(tmp_path):
    root = str(tmp_path / "r")
    write_plugin(root, manifest=None, readme=README_WITH_RELATIVE)
    MockRepo(root)
    found = codes(root)
    assert "manifest-missing" in found and "image-relative" in found and "link-relative" in found


def test_check_readme_displayed_flag():
    readme = "# Tool\n\n![x](docs/x.png)\n\n[a](docs/a.md)\n"
    shown = [issue.code for issue in check_readme(readme)]
    hidden = [issue.code for issue in check_readme(readme, displayed=False)]
    assert shown == ["readme-no-usage", "readme-no-license", "image-relative", "link-relative"]
    assert hidden == ["readme-no-usage", "readme-no-license"]
    assert [issue.code for issue in check_readme("  \n", displayed=False)] == ["readme-empty"]
    assert check_readme(VALID_README, displayed=False) == []


def test_cli_release_passes_like_cli_lint(tmp_path):
    root = str(tmp_path / "r")
    released_plugin(root, manifest=manifest_with(longdescription=LONG), readme=README_WITH_RELATIVE)
    for command in ("lint", "release"):
        out = io.StringIO()
        status = main([command, root], stdout=out, stderr=io.StringIO())
        assert status == 0 and "Result: PASS" in out.getvalue() and "image-relative" not in out.getvalue(), command


# ------------------------------------------------------------- clones without tags


def test_remote_names():
    config = parse_git_config(
        b'[remote "origin"]\n\turl = https://example.com/a.git\n\ttagOpt = --no-tags\n'
        b'[remote "up.stream"]\n\turl = git@example.com:b.git\n'
        b'[remote "blank"]\n\turl =\n'
        b'[remote "nourl"]\n\tfetch = +refs/heads/*:refs/remotes/nourl/*\n'
    )
    assert remote_names(config) == (("origin", "up.stream"), ("origin",))
    assert remote_names({}) == ((), ())
    assert remote_names({"remote.x.url": "u", "remote.x.tagopt": "--tags"}) == (("x",), ())


def test_read_refs_reports_shallow_clones_and_remotes(tmp_path):
    root = str(tmp_path / "r")
    repo = MockRepo(root)
    refs = read_refs(root)
    assert refs is not None and (refs.shallow, refs.remotes, refs.no_tag_remotes) == (False, (), ())
    write_file(os.path.join(repo.git_dir, "shallow"), repo.second + "\n")
    set_config(repo, '[core]\n\tbare = false\n[remote "origin"]\n\turl = https://example.com/p.git\n')
    refs = read_refs(root)
    assert refs is not None and (refs.shallow, refs.remotes, refs.no_tag_remotes) == (True, ("origin",), ())


@pytest.mark.parametrize("workflow", [None, OFFICIAL_WORKFLOW])
def test_a_shallow_clone_without_the_release_tag(tmp_path, workflow):
    # actions/checkout by default: one commit, no tags, and a .git/shallow file.
    root = str(tmp_path / "r")
    repo = released_plugin(root, workflow=workflow)
    os.remove(os.path.join(repo.git_dir, "refs", "tags", "1.0.0"))
    write_file(os.path.join(repo.git_dir, "shallow"), repo.second + "\n")
    (issue,) = check_release_ready(root)
    assert issue.code == "release-tags-incomplete" and issue.severity == INFO
    assert "this is a shallow clone" in issue.message and "fetch-depth: 0" in issue.message
    assert "git fetch --tags --unshallow" in issue.message
    hint = "run the release workflow with version 1.0.0" if workflow else "release it with: git tag 1.0.0 && git push origin 1.0.0"
    assert f"If version 1.0.0 has never been released, {hint}" in issue.message


def test_a_clone_made_with_no_tags(tmp_path):
    root = str(tmp_path / "r")
    repo = released_plugin(root)
    os.remove(os.path.join(repo.git_dir, "refs", "tags", "1.0.0"))
    repo.lightweight_tag("nightly", repo.first)  # a tag fetched some other way
    set_config(repo, '[remote "origin"]\n\turl = https://example.com/p.git\n\ttagOpt = --no-tags\n')
    (issue,) = check_release_ready(root)
    assert issue.code == "release-tags-incomplete"
    assert 'remote "origin" is configured to fetch no tags' in issue.message and "--unshallow" not in issue.message


def test_no_tags_at_all_but_a_remote(tmp_path):
    root = str(tmp_path / "r")
    repo = released_plugin(root)
    os.remove(os.path.join(repo.git_dir, "refs", "tags", "1.0.0"))
    set_config(repo, '[remote "origin"]\n\turl = https://example.com/p.git\n')
    (issue,) = check_release_ready(root)
    assert issue.code == "release-tags-incomplete" and 'no tags although it has a remote ("origin")' in issue.message


def test_complete_clones_still_report_a_missing_tag(tmp_path):
    root = str(tmp_path / "r")
    repo = released_plugin(root)
    os.remove(os.path.join(repo.git_dir, "refs", "tags", "1.0.0"))
    assert codes(root) == ["release-tag-missing"]  # no remote: a local repository has every tag it has
    repo.lightweight_tag("0.9.0", repo.first)
    set_config(repo, '[remote "origin"]\n\turl = https://example.com/p.git\n')
    assert codes(root) == ["release-tag-missing"]  # tags were fetched; 1.0.0 is not among them
    set_config(repo, '[remote "origin"]\n\turl =\n')
    os.remove(os.path.join(repo.git_dir, "refs", "tags", "0.9.0"))
    assert codes(root) == ["release-tag-missing"]  # a remote without a URL fetches nothing


def test_a_shallow_clone_with_the_tags_it_needs_is_judged_normally(tmp_path):
    root = str(tmp_path / "r")
    repo = released_plugin(root)
    write_file(os.path.join(repo.git_dir, "shallow"), repo.second + "\n")
    assert codes(root) == []  # HEAD carries the release tag
    repo.lightweight_tag("2.0.0", repo.first)
    assert codes(root) == ["release-version-behind-tag"]  # a tag that is present is definitive


def _git(cwd: str, *args: str) -> str:
    empty_config = os.path.join(os.path.dirname(cwd), "empty.gitconfig")
    if not os.path.exists(empty_config):
        write_file(empty_config, "")
    environment = dict(os.environ)
    environment.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=empty_config,
        GIT_AUTHOR_NAME="Jane Doe",
        GIT_AUTHOR_EMAIL="jane@example.com",
        GIT_COMMITTER_NAME="Jane Doe",
        GIT_COMMITTER_EMAIL="jane@example.com",
    )
    command = [GIT or "git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-c", "core.autocrlf=false", *args]
    result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, timeout=120, check=True)
    return result.stdout.strip()


@pytest.mark.skipif(GIT is None, reason="git is not installed")
@pytest.mark.skipif(
    not os.environ.get("PLUGIN_DEVKIT_REAL_BINARIES"),
    reason="opt-in (PLUGIN_DEVKIT_REAL_BINARIES=1): drives the uncontrolled system git; the synthetic repository tests cover the parsers",
)
@pytest.mark.parametrize("workflow", [None, OFFICIAL_WORKFLOW])
def test_real_shallow_clone_of_a_released_plugin(tmp_path, workflow):
    origin = str(tmp_path / "origin")
    write_plugin(origin, workflow=workflow) if workflow else write_plugin(origin)
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "add", ".")
    _git(origin, "commit", "-q", "-m", "release")
    _git(origin, "tag", "-a", "1.0.0", "-m", "1.0.0")
    assert codes(origin) == []
    clone = str(tmp_path / "clone")
    _git(str(tmp_path), "clone", "-q", "--depth", "1", "--no-tags", pathlib.Path(origin).as_uri(), clone)
    assert codes(clone) == ["release-tags-incomplete"]  # not release-tag-pending, not release-tag-missing
    _git(clone, "fetch", "-q", "--tags", "--unshallow")
    _git(clone, "config", "--unset", "remote.origin.tagOpt")
    assert codes(clone) == []


# --------------------------------------------------- a version behind a released tag


def test_behind_a_tag_with_the_release_workflow(tmp_path):
    root = str(tmp_path / "r")
    repo = released_plugin(root, workflow=OFFICIAL_WORKFLOW)
    manifest = valid_manifest()
    manifest["version"] = "0.9.0"
    write_file(os.path.join(root, "plugin.json"), json.dumps(manifest, indent=2) + "\n")
    repo.commit_files(plugin_files(root), "back", repo.second)
    (issue,) = check_release_ready(root)  # no release-tag-pending telling to release 0.9.0
    assert issue.code == "release-version-behind-tag" and issue.severity == ERROR
    assert "run the release workflow with version 1.0.1 (or higher)" in issue.message


def test_behind_a_tag_no_bump_advice_for_the_released_older_version(tmp_path):
    root = str(tmp_path / "r")
    repo = released_plugin(root, workflow=OFFICIAL_WORKFLOW)
    head = repo.commit_files(plugin_files(root), "more work", repo.second)
    (issue,) = check_release_ready(root)
    assert issue.code == "release-next-bump"  # alone, bumping 1.0.0 is the right advice
    repo.lightweight_tag("1.5.0", repo.first)
    repo.set_branch("main", head)
    (issue,) = check_release_ready(root)  # 1.0.1 would still be lower than 1.5.0
    assert issue.code == "release-version-behind-tag" and "version 1.5.1 (or higher)" in issue.message


def test_behind_a_tag_in_a_shallow_clone(tmp_path):
    root = str(tmp_path / "r")
    repo = released_plugin(root, workflow=OFFICIAL_WORKFLOW)
    write_file(os.path.join(repo.git_dir, "shallow"), repo.second + "\n")
    manifest = valid_manifest()
    manifest["version"] = "0.9.0"
    write_file(os.path.join(root, "plugin.json"), json.dumps(manifest, indent=2) + "\n")
    assert codes(root) == ["release-version-behind-tag"]  # not also release-tags-incomplete


def test_behind_a_tag_that_also_releases_this_version(tmp_path):
    root = str(tmp_path / "r")
    repo = released_plugin(root)
    repo.lightweight_tag("1.2.0", repo.first)  # a newer release elsewhere in the history
    assert codes(root) == ["release-version-behind-tag"]
    (issue,) = check_release_ready(root)
    assert "set version in plugin.json to 1.2.1 (or higher)" in issue.message


# --------------------------------------------------------- the checked folder in full


def test_release_not_git_names_the_whole_path(tmp_path, monkeypatch):
    root = write_plugin(str(tmp_path / ("a-rather-long-folder-name-" * 4) / "plugin"))
    assert len(root) > 100
    monkeypatch.setattr(release_checker, "read_refs", lambda _path: None)
    (issue,) = check_release_ready(root)
    assert issue.code == "release-not-git"
    assert f'"{root}" is not inside a git repository' in issue.message and "..." not in issue.message


def test_release_not_directory_names_the_whole_path(tmp_path):
    missing = str(tmp_path / ("missing-folder-" * 8))
    (issue,) = check_release_ready(missing)
    assert issue.code == "release-not-directory" and f'"{missing}" is not a directory' == issue.message


# ------------------------------------------------------------------ the CI recipe


def test_the_scaffold_ci_workflow_lints_with_the_devkit(tmp_path):
    files = generate_scaffold("Sample Tool", "sample_tool", "Jane Doe", ["ci"])
    ci = files[".github/workflows/ci.yml"]
    assert "repository: y637F9QQ2x/plugin-devkit" in ci and "path: .devkit" in ci
    assert "PYTHONPATH: .devkit" in ci and "python -m plugin_devkit.core.cli lint . --format github" in ci
    root = str(tmp_path / "plugin")
    write_tree(root, files)
    assert lint_folder(root) == []
    assert release_checker.scan_workflows(root)[0].kind == "none"  # the lint job is not a release workflow


def test_the_readme_ci_job_runs_outside_the_devkit_folder(tmp_path):
    with open(os.path.join(REPO_ROOT, "README.md"), encoding="utf-8") as handle:
        readme = handle.read()
    assert "repository: y637F9QQ2x/plugin-devkit" in readme and "PYTHONPATH: .devkit" in readme
    plugin = write_plugin(str(tmp_path / "work" / "plugin"))
    devkit = os.path.join(str(tmp_path), "work", "plugin", ".devkit")
    shutil.copytree(os.path.join(REPO_ROOT, "plugin_devkit"), os.path.join(devkit, "plugin_devkit"))
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    command = [sys.executable, "-m", "plugin_devkit.core.cli", "lint", ".", "--format", "github"]
    without = subprocess.run(command, cwd=plugin, env=environment, capture_output=True, text=True, timeout=120)
    assert without.returncode != 0 and "No module named 'plugin_devkit'" in without.stderr
    environment["PYTHONPATH"] = ".devkit"
    with_path = subprocess.run(command, cwd=plugin, env=environment, capture_output=True, text=True, timeout=120)
    assert with_path.returncode == 0, with_path.stderr
