"""Release readiness against the official release pipeline: workflows, versions recorded at
tags, reuse and ordering, refused version forms, and the README the Extension Manager shows."""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest
from devkit_helpers import OFFICIAL_WORKFLOW, VALID_README, MockRepo, PackBuilder, plugin_files, valid_manifest, write_file, write_plugin

from plugin_devkit.core.issues import ERROR, INFO, WARNING
from plugin_devkit.core.release_checker import check_release_ready, scan_workflows
from plugin_devkit.core.rules import RULES_BY_CODE

GIT = shutil.which("git")


def codes(root: str) -> list[str]:
    issues = check_release_ready(root)
    for issue in issues:
        assert RULES_BY_CODE[issue.code].severity == issue.severity, issue
    return [issue.code for issue in issues]


def set_version(root: str, version: str) -> None:
    manifest = valid_manifest()
    manifest["version"] = version
    write_file(os.path.join(root, "plugin.json"), json.dumps(manifest, indent=2) + "\n")


def released(root: str, workflow: str | None = None) -> tuple[MockRepo, str]:
    """A repository whose HEAD commit holds the plugin files and is tagged 1.0.0."""
    write_plugin(root, workflow=workflow) if workflow is not None else write_plugin(root)
    repo = MockRepo(root)
    commit = repo.commit_files(plugin_files(root), "release 1.0.0", repo.second)
    repo.lightweight_tag("1.0.0", commit)
    return repo, commit


# ------------------------------------------------------------------ workflows


def test_scan_workflows(tmp_path):
    root = str(tmp_path / "r")
    directory = os.path.join(root, ".github", "workflows")
    workflow, issues = scan_workflows(root)
    assert workflow.kind == "none" and [issue.code for issue in issues] == ["release-no-workflow"]
    assert issues[0].severity == WARNING and "made by hand" in issues[0].message
    write_file(os.path.join(directory, "ci.yml"), "name: tests\non: push\n")
    assert scan_workflows(root)[0].kind == "none"
    write_file(os.path.join(directory, "publish.yaml"), "steps:\n  - run: gh release create $TAG\n")
    workflow, issues = scan_workflows(root)
    assert (workflow.kind, workflow.file, issues) == ("custom", ".github/workflows/publish.yaml", [])
    write_file(os.path.join(directory, "zz-release.yml"), "# uses: Vector35/plugin_actions@v1 (commented out)\n")
    assert scan_workflows(root)[0].kind == "custom"
    write_file(os.path.join(directory, "zz-release.yml"), OFFICIAL_WORKFLOW)
    workflow, issues = scan_workflows(root)
    assert (workflow.kind, workflow.manifest_path, issues) == ("official", "", [])
    write_file(os.path.join(directory, "zz-release.yml"), OFFICIAL_WORKFLOW + "        with:\n          plugin-json: 'src/plugin.json'\n")
    workflow, issues = scan_workflows(root)
    assert workflow.manifest_path == "src/plugin.json" and [issue.code for issue in issues] == ["release-workflow-manifest-path"]
    write_file(os.path.join(directory, "zz-release.yml"), OFFICIAL_WORKFLOW + "        with:\n          plugin-json: ./plugin.json\n")
    assert scan_workflows(root)[1] == []


def test_custom_release_actions_are_recognized(tmp_path):
    for index, line in enumerate(
        ["uses: softprops/action-gh-release@v2", "uses: ncipollo/release-action@v1", "uses: actions/create-release@v1"]
    ):
        root = str(tmp_path / str(index))
        write_file(os.path.join(root, ".github", "workflows", "x.yml"), f"steps:\n  - {line}\n")
        assert scan_workflows(root)[0].kind == "custom"


# ------------------------------------------------------------------- versions


def test_released_head_is_ready(tmp_path):
    root = str(tmp_path / "r")
    released(root)
    assert codes(root) == []


def test_version_reuse_without_the_release_workflow(tmp_path):
    root = str(tmp_path / "r")
    repo, commit = released(root)
    write_file(os.path.join(root, "notes.txt"), "more work\n")
    head = repo.commit_files(plugin_files(root), "more work", commit)
    (issue,) = check_release_ready(root)
    assert issue.code == "release-version-reused" and issue.severity == ERROR
    assert f"(commit {commit[:12]})" in issue.message and head[:12] in issue.message and "bump version" in issue.message
    set_version(root, "1.0.1")
    repo.commit_files(plugin_files(root), "bump", head)
    (issue,) = check_release_ready(root)  # the next version is not tagged yet
    assert issue.code == "release-tag-missing" and '"1.0.0"' in issue.message and "git tag 1.0.1" in issue.message


def test_the_release_workflow_bumps_and_tags(tmp_path):
    root = str(tmp_path / "r")
    repo, commit = released(root, workflow=OFFICIAL_WORKFLOW)
    repo.commit_files(plugin_files(root), "more work", commit)
    (issue,) = check_release_ready(root)
    assert issue.code == "release-next-bump" and issue.severity == INFO
    set_version(root, "1.1.0")
    (issue,) = check_release_ready(root)
    assert issue.code == "release-tag-pending" and "with version 1.1.0" in issue.message


def test_versions_are_read_from_plugin_json_at_each_tag(tmp_path):
    root = str(tmp_path / "r")
    repo, commit = released(root)
    # A tag that is not named after a version still releases the version in its plugin.json.
    set_version(root, "2.0.0")
    newer = repo.commit_files(plugin_files(root), "2.0", commit)
    repo.lightweight_tag("release-two", newer)
    set_version(root, "1.5.0")
    repo.commit_files(plugin_files(root), "back", newer)
    (issue,) = check_release_ready(root)  # no advice to tag 1.5.0 as well: it could not be released
    assert issue.code == "release-version-behind-tag" and issue.severity == ERROR
    assert 'version "2.0.0" of tag "release-two"' in issue.message
    assert "set version in plugin.json to 2.0.1 (or higher)" in issue.message


def test_a_tag_named_after_the_version_with_another_version_inside(tmp_path):
    root = str(tmp_path / "r")
    write_plugin(root)
    repo = MockRepo(root)
    set_version(root, "0.9.0")
    old = repo.commit_files(plugin_files(root), "old", repo.second)
    repo.lightweight_tag("1.0.0", old)  # misnamed: its plugin.json says 0.9.0
    set_version(root, "1.0.0")
    repo.commit_files(plugin_files(root), "now", old)
    misnamed, issue = check_release_ready(root)
    assert issue.code == "release-tag-missing" and 'tag "1.0.0" exists, but its plugin.json has another version' in issue.message
    assert misnamed.code == "release-tag-misnamed" and misnamed.severity == WARNING
    assert 'tag "1.0.0" names version 1.0.0, but its plugin.json says "0.9.0"' in misnamed.message


@pytest.mark.parametrize(
    ("tag", "version", "misnamed"),
    [("1.0.0", "1.1.0", True), ("v1.1.0", "1.1.0", False), ("1.1", "1.1.0", False), ("stable", "1.1.0", False)],
)
def test_tags_whose_name_and_plugin_json_disagree(tmp_path, tag, version, misnamed):
    root = str(tmp_path / "r")
    write_plugin(root)
    repo = MockRepo(root)
    set_version(root, version)
    repo.lightweight_tag(tag, repo.commit_files(plugin_files(root), "release", repo.second))
    found = [issue for issue in check_release_ready(root) if issue.code == "release-tag-misnamed"]
    if misnamed:
        (issue,) = found
        assert issue.severity == WARNING and issue.field == "git"
        assert f'its plugin.json says "{version}"' in issue.message
    else:
        assert found == []


def test_the_newest_version_tags_are_read_first(tmp_path, monkeypatch):
    import plugin_devkit.core.release_checker as release_checker

    root = str(tmp_path / "r")
    write_plugin(root)
    repo = MockRepo(root)
    commit = repo.second
    for version in ("1.0.1", "1.0.2", "9.0.0", "1.0.0"):  # tag names sort 9.0.0 last
        set_version(root, version)
        commit = repo.commit_files(plugin_files(root), version, commit)
        repo.lightweight_tag(version, commit)
    assert codes(root) == ["release-version-behind-tag"]
    monkeypatch.setattr(release_checker, "MAX_SCANNED_TAGS", 3)
    issues = check_release_ready(root)
    assert [issue.code for issue in issues] == ["release-tags-truncated", "release-version-behind-tag"]
    assert issues[0].severity == INFO and "only the 3 newest version tags of 4 were checked" in issues[0].message
    assert 'version "9.0.0" of tag "9.0.0"' in issues[1].message


@pytest.mark.parametrize(
    ("version", "fragment"),
    [("1.0.0-beta", "suffixes"), ("1.2.3.4", "four-part"), ("1234567890123.0.1", "17 characters long")],
)
def test_versions_the_release_action_refuses(tmp_path, version, fragment):
    root = str(tmp_path / "r")
    write_plugin(root)
    MockRepo(root)
    set_version(root, version)
    issues = [issue for issue in check_release_ready(root) if issue.code == "release-version-refused"]
    assert len(issues) == 1 and fragment in issues[0].message and issues[0].severity == ERROR


def test_loose_versions_the_server_accepts(tmp_path):
    root = str(tmp_path / "r")
    repo, commit = released(root)
    set_version(root, "v1.1")  # a warning for plugin.json, but the server parses it
    head = repo.commit_files(plugin_files(root), "v1.1", commit)
    repo.lightweight_tag("1.1", head)
    assert codes(root) == ["version-format"]


def test_readme_at_the_latest_release(tmp_path):
    root = str(tmp_path / "r")
    released(root)
    write_file(os.path.join(root, "README.md"), VALID_README + "\nNew section.\n")
    (issue,) = check_release_ready(root)
    assert issue.code == "release-readme-changed" and "has a different README.md" in issue.message
    write_file(os.path.join(root, "README.md"), VALID_README.replace("\n", "\r\n"))
    assert codes(root) == []  # line endings do not count
    other = str(tmp_path / "noreadme")
    write_plugin(other)
    repo = MockRepo(other)
    files = plugin_files(other)
    del files["README.md"]
    repo.lightweight_tag("1.0.0", repo.commit_files(files, "no readme", repo.second))
    (issue,) = check_release_ready(other)
    assert "has no README.md" in issue.message


def test_packed_release_commits(tmp_path):
    root = str(tmp_path / "r")
    write_plugin(root)
    repo = MockRepo(root)
    builder = PackBuilder()
    entries = []
    for name, data in sorted(plugin_files(root).items()):
        entries.append(b"100644 " + name.encode() + b"\x00" + bytes.fromhex(builder.add("blob", data)))
    tree = builder.add("tree", b"".join(entries))
    from devkit_helpers import commit_body, tag_body

    commit = builder.add("commit", commit_body(tree, "packed release", repo.second))
    tag = builder.add("tag", tag_body(commit, "1.0.0"))
    builder.write(repo.git_dir)
    repo.lightweight_tag("1.0.0", tag)
    repo.set_branch("main", commit)
    assert codes(root) == []  # the annotated tag and the files are read from the pack


# ------------------------------------------------------------------- real git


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
@pytest.mark.parametrize("ref_format", ["files", "reftable"])
def test_release_readiness_against_real_git(tmp_path, ref_format):
    root = str(tmp_path / "plugin")
    write_plugin(root, workflow=OFFICIAL_WORKFLOW)
    try:
        _git(root, "init", "-q", "-b", "main", f"--ref-format={ref_format}")
    except subprocess.CalledProcessError:
        pytest.skip(f"this git does not support --ref-format={ref_format}")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "release")
    _git(root, "tag", "-a", "1.0.0", "-m", "1.0.0")
    _git(root, "gc", "-q")
    assert codes(root) == []
    write_file(os.path.join(root, "extra.txt"), "x\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "after the release")
    assert codes(root) == ["release-next-bump"]
