"""Release readiness on mock repository structures."""

from __future__ import annotations

import os
import random
import re
import time

import pytest
from devkit_helpers import (
    FUZZ_ITERATIONS,
    OFFICIAL_WORKFLOW,
    MockRepo,
    PackBuilder,
    loose_object,
    plugin_files,
    valid_manifest,
    write_file,
    write_plugin,
)

from plugin_devkit.core import gitobjects, release_checker
from plugin_devkit.core.errors import LimitError
from plugin_devkit.core.gitrefs import find_git_dir
from plugin_devkit.core.release_checker import check_release_ready, scan_workflows
from plugin_devkit.core.rules import RULES_BY_CODE

# The pattern before it was made linear, to prove the replacement matches exactly the same lines.
_OLD_OFFICIAL = re.compile(r"""^\s*-?\s*uses:\s*["']?vector35/plugin_actions@""", re.IGNORECASE)


def codes(root: str, **kwargs) -> list[str]:
    issues = check_release_ready(root, **kwargs)
    for issue in issues:
        assert RULES_BY_CODE[issue.code].severity == issue.severity, issue
    return [issue.code for issue in issues]


def ready_repo(root: str, *, tag: str | None = "v1.0.0", annotated: bool = True) -> MockRepo:
    write_plugin(root)
    repo = MockRepo(root)
    if tag:
        if annotated:
            repo.annotated_tag(tag, repo.second)
        else:
            repo.lightweight_tag(tag, repo.second)
    return repo


def test_ready_repository_passes(tmp_path):
    ready_repo(str(tmp_path / "r"))
    assert check_release_ready(str(tmp_path / "r")) == []
    ready_repo(str(tmp_path / "plain"), tag="1.0.0", annotated=False)
    assert check_release_ready(str(tmp_path / "plain")) == []


def test_not_a_directory(tmp_path):
    assert codes(str(tmp_path / "missing")) == ["release-not-directory"]
    assert codes(None) == ["release-not-directory"]  # type: ignore[arg-type]
    write_file(str(tmp_path / "file"), "x")
    assert codes(str(tmp_path / "file")) == ["release-not-directory"]


def test_missing_files(tmp_path):
    root = str(tmp_path / "r")
    ready_repo(root)
    for name in ("plugin.json", "LICENSE", "README.md", "__init__.py", os.path.join(".github", "workflows", "release.yml")):
        os.rename(os.path.join(root, name), os.path.join(root, name + ".off"))
        expected = {
            "plugin.json": ["manifest-missing", "release-tag-skipped"],
            "LICENSE": ["license-file-missing"],
            "README.md": ["release-no-readme"],
            "__init__.py": ["release-no-entry-point"],
        }.get(name, ["release-no-workflow"])
        assert codes(root) == expected, name
        os.rename(os.path.join(root, name + ".off"), os.path.join(root, name))
    assert codes(root) == []


def test_missing_manifest_and_license_together(tmp_path):
    root = str(tmp_path / "r")
    write_plugin(root, manifest=None, license=None)
    MockRepo(root)
    assert codes(root) == ["manifest-missing", "license-file-missing", "release-tag-skipped"]


def test_manifest_and_readme_problems_are_included(tmp_path):
    root = str(tmp_path / "r")
    manifest = valid_manifest()
    manifest["name"] = "My Plugin"
    write_plugin(root, manifest=manifest, readme="# Tool for Binary Ninja\n\n![x](docs/x.png)\n")
    repo = MockRepo(root)
    repo.annotated_tag("v1.0.0", repo.second)
    assert codes(root) == [
        "name-forbidden-word",
        "image-relative",
        "readme-title-binary-ninja",
        "readme-no-usage",
        "readme-no-license",
    ]  # the README image is reported once, not by both checkers


def test_workflow_variants(tmp_path):
    root = str(tmp_path / "r")
    ready_repo(root)
    workflow = os.path.join(root, ".github", "workflows", "release.yml")
    write_file(workflow, "  \n")
    assert codes(root) == ["release-workflow-empty"]
    os.remove(workflow)
    write_file(os.path.join(root, ".github", "workflows", "release.yaml"), "name: release\n")
    assert codes(root) == []
    os.remove(os.path.join(root, ".github", "workflows", "release.yaml"))
    os.makedirs(os.path.join(root, ".github", "workflows", "release.yml"))
    assert codes(root) == ["file-unreadable"]
    os.rmdir(os.path.join(root, ".github", "workflows", "release.yml"))
    write_file(workflow, b"#" * ((1 << 20) + 1))
    assert codes(root) == ["file-too-large"]


def test_long_blank_workflow_line_is_scanned_quickly(tmp_path):
    root = str(tmp_path / "r")
    write_plugin(root, workflow="\t" * 1_000_000 + "x\n" + OFFICIAL_WORKFLOW)
    started = time.perf_counter()
    workflow, issues = scan_workflows(root)
    if os.environ.get("PLUGIN_DEVKIT_PERF"):  # wall-clock bounds are opt-in: shared CI runners vary
        assert time.perf_counter() - started < 30
    assert (workflow.kind, workflow.file, issues) == ("official", ".github/workflows/release.yml", [])


def test_official_pattern_matches_the_previous_pattern():
    rng = random.Random(5201)
    pieces = (" ", "\t", "\u00a0", "\u3000", "-", "- ", "uses:", "USES:", "uses", '"', "'", "x",
              "vector35/plugin_actions@", "Vector35/plugin_actions@v1", "#")
    for _ in range(FUZZ_ITERATIONS):
        line = "".join(rng.choice(pieces) for _ in range(rng.randrange(0, 8)))
        old = _OLD_OFFICIAL.match(line)
        new = release_checker._OFFICIAL.match(line)
        assert (old is None) == (new is None) and (old is None or old.group() == new.group()), repr(line)


def test_fuzz_scan_workflows_never_raises(tmp_path, monkeypatch):
    rng = random.Random(5150)
    root = str(tmp_path / "r")
    write_file(os.path.join(root, ".github", "workflows", "release.yml"), "")
    current = [b""]
    # The workflow is served from memory: writing 2000 files would make the run slow, not stronger.
    monkeypatch.setattr(release_checker, "read_capped", lambda path, limit: current[0])
    pieces = ["uses: Vector35/plugin_actions@v1", "- uses: ", "plugin-json: ", "gh release create", "#", "  ", "\t",
              "\n", "\r\n", "'", '"', "src/plugin.json", "softprops/action-gh-release@v2", "\x00", "\ufeff", "\u3000"]
    for _ in range(FUZZ_ITERATIONS):
        text = "".join(rng.choice(pieces) for _ in range(rng.randrange(0, 16)))
        data = text.encode("utf-8") if rng.random() < 0.8 else bytes(rng.getrandbits(8) for _ in range(rng.randrange(0, 64)))
        current[0] = data
        workflow, issues = scan_workflows(root)
        assert workflow.kind in ("official", "custom", "none")
        assert all(issue.code in RULES_BY_CODE for issue in issues)


def test_entry_point_name_case(tmp_path):
    root = str(tmp_path / "r")
    ready_repo(root)
    os.remove(os.path.join(root, "__init__.py"))
    write_file(os.path.join(root, "__INIT__.py"), "")
    assert codes(root) == ["file-name-case"]


def test_not_a_git_repository(tmp_path):
    if find_git_dir(str(tmp_path)) is not None:
        pytest.skip("the temporary directory is inside a git repository")
    root = write_plugin(str(tmp_path / "r"))
    assert codes(root) == ["release-not-git"]


def test_broken_git_repository(tmp_path):
    root = str(tmp_path / "r")
    ready_repo(root)
    write_file(os.path.join(root, ".git", "HEAD"), "garbage\n")
    (issue,) = check_release_ready(root)
    assert issue.code == "release-git-error" and "cannot be read" in issue.message


def test_tag_missing_lists_the_latest_version_tags(tmp_path):
    root = str(tmp_path / "r")
    repo = ready_repo(root, tag=None)
    assert codes(root) == ["release-tag-missing"]
    (issue,) = check_release_ready(root)
    assert "the repository has no version tags" in issue.message
    # The official release action tags the bare version.
    assert "git tag 1.0.0 && git push origin 1.0.0" in issue.message
    for name in ("v0.1.0", "v0.2.0", "0.3.0", "v0.10.0", "nightly"):
        repo.lightweight_tag(name, repo.first)
    (issue,) = check_release_ready(root)
    assert 'latest version tags: "v0.10.0", "0.3.0", "v0.2.0"' in issue.message


def test_tag_not_at_head(tmp_path):
    root = str(tmp_path / "r")
    repo = ready_repo(root, tag=None)
    repo.annotated_tag("v1.0.0", repo.first)
    (issue,) = check_release_ready(root)
    assert issue.code == "release-tag-not-head"
    assert f"points at {repo.first[:12]}, but HEAD is {repo.second[:12]}" in issue.message
    os.remove(os.path.join(root, ".git", "refs", "tags", "v1.0.0"))
    repo.lightweight_tag("1.0.0", repo.first)
    assert codes(root) == ["release-tag-not-head"]


def test_tag_objects_that_cannot_be_checked(tmp_path):
    root = str(tmp_path / "r")
    repo = ready_repo(root, tag=None)
    repo.lightweight_tag("v1.0.0", "d" * 40)  # an object that is not stored loose
    assert codes(root) == ["release-tag-unverified"]
    forged = "f" * 40
    write_file(os.path.join(repo.git_dir, "objects", "ff", forged[2:]), b"not zlib")
    repo.lightweight_tag("v1.0.0", forged)
    assert codes(root) == ["release-tag-unresolved"]
    repo.lightweight_tag("v1.0.0", repo.second)
    repo.set_head("ref: refs/heads/unborn\n")
    assert codes(root) == ["release-tag-unverified"]


def test_version_behind_tag_and_skipped_tag_check(tmp_path):
    root = str(tmp_path / "r")
    repo = ready_repo(root)
    repo.lightweight_tag("v1.2.0", repo.second)
    assert codes(root) == ["release-version-behind-tag"]
    manifest = valid_manifest()
    manifest["version"] = "latest"
    write_file(os.path.join(root, "plugin.json"), __import__("json").dumps(manifest))
    assert codes(root) == ["version-invalid", "release-tag-skipped"]


def test_ignored_refs_are_reported(tmp_path):
    root = str(tmp_path / "r")
    repo = ready_repo(root)
    write_file(os.path.join(repo.git_dir, "refs", "tags", "broken"), "zzz\n")
    assert codes(root) == ["release-git-ref-ignored"]


def test_running_build_is_passed_to_the_linter(tmp_path):
    root = str(tmp_path / "r")
    ready_repo(root)
    assert codes(root, running_build=9000) == ["minimum-version-newer"]


# ------------------------------------------------- reads that fail are reported, never dropped


def _released_at(root: str, version: str, tag: str) -> tuple[MockRepo, dict[str, bytes]]:
    """A plugin whose commit with plugin.json ``version`` is tagged ``tag``; HEAD is that commit."""
    write_plugin(root)
    manifest = valid_manifest()
    manifest["version"] = version
    write_file(os.path.join(root, "plugin.json"), __import__("json").dumps(manifest))
    repo = MockRepo(root)
    files = plugin_files(root)
    repo.lightweight_tag(tag, repo.commit_files(files, "release", repo.second))
    return repo, files


def _corrupt(repo: MockRepo, data: bytes) -> None:
    """Replace the loose object holding ``data`` by one whose contents do not match its id."""
    oid = loose_object("blob", data)[0]
    write_file(os.path.join(repo.git_dir, "objects", oid[:2], oid[2:]), loose_object("blob", b"x" * len(data))[1])


def test_corrupt_manifest_at_a_tag_is_reported_not_replaced_by_the_tag_name(tmp_path):
    # Tag 1.0.0 shipped plugin.json 1.1.0; plugin.json now says 1.0.1, which is behind the real release.
    root = str(tmp_path / "r")
    repo, files = _released_at(root, "1.1.0", "1.0.0")
    manifest = valid_manifest()
    manifest["version"] = "1.0.1"
    write_file(os.path.join(root, "plugin.json"), __import__("json").dumps(manifest))
    assert "release-version-behind-tag" in codes(root)
    _corrupt(repo, files["plugin.json"])
    issues = check_release_ready(root)
    unresolved = [issue for issue in issues if issue.code == "release-tag-unresolved"]
    assert len(unresolved) == 1 and 'plugin.json of tag "1.0.0" cannot be read' in unresolved[0].message
    assert "do not match its id" in unresolved[0].message


def test_corrupt_manifest_at_the_released_tag_is_not_reported_as_tag_not_head(tmp_path):
    root = str(tmp_path / "r")
    repo, files = _released_at(root, "1.0.0", "1.0.0")
    assert codes(root) == []
    repo.commit_files(files, "later", repo.commit_files(files, "x"))  # HEAD moves on
    _corrupt(repo, files["plugin.json"])
    assert codes(root) == ["release-tag-unresolved"]


def test_store_limit_while_reading_a_tag_manifest_is_reported(tmp_path, monkeypatch):
    root = str(tmp_path / "r")
    _released_at(root, "1.0.0", "1.0.0")
    original = gitobjects.ObjectStore.file_at

    def exhausted(self, commit, name, **kwargs):
        if name.endswith("plugin.json"):
            raise LimitError("the repository's objects inflate to more than 1073741824 bytes")
        return original(self, commit, name, **kwargs)

    monkeypatch.setattr(gitobjects.ObjectStore, "file_at", exhausted)
    issues = check_release_ready(root)
    assert [issue.code for issue in issues] == ["release-tag-unresolved"]
    assert "inflate to more than" in issues[0].message


def test_unreadable_readme_at_the_latest_release_is_reported(tmp_path):
    root = str(tmp_path / "r")
    repo, files = _released_at(root, "1.0.0", "1.0.0")
    _corrupt(repo, files["README.md"])
    issues = check_release_ready(root)
    assert [issue.code for issue in issues] == ["release-tag-unresolved"]
    assert 'README.md of the latest release tag "1.0.0" cannot be read' in issues[0].message
    oid = loose_object("blob", files["README.md"])[0]
    os.remove(os.path.join(repo.git_dir, "objects", oid[:2], oid[2:]))
    assert codes(root) == ["release-tag-unverified"]


def test_ignored_refs_past_the_listed_ones_are_counted(tmp_path):
    root = str(tmp_path / "r")
    repo = ready_repo(root)
    for number in range(250):
        write_file(os.path.join(repo.git_dir, "refs", "tags", f"broken{number:03}"), "zzz\n")
    issues = check_release_ready(root)
    ignored = [issue for issue in issues if issue.code == "release-git-ref-ignored"]
    assert len(ignored) == release_checker.MAX_LISTED_REFS + 1
    assert ignored[-1].message.startswith("at least 240 more tag refs or tag folders were ignored")


def test_deep_and_unreadable_tag_folders_are_reported(tmp_path, monkeypatch):
    root = str(tmp_path / "r")
    repo = ready_repo(root)
    repo.lightweight_tag("/".join(f"d{i}" for i in range(20)) + "/v1.2.0", repo.second)
    issues = check_release_ready(root)
    ignored = [issue.message for issue in issues if issue.code == "release-git-ref-ignored"]
    assert len(ignored) == 1 and "nested more than 16 levels deep" in ignored[0]
    os.makedirs(os.path.join(repo.git_dir, "refs", "tags", "locked"))
    scandir = os.scandir

    def denied(path):
        if os.path.basename(os.fspath(path)) == "locked":
            raise PermissionError(13, "Permission denied")
        return scandir(path)

    monkeypatch.setattr(os, "scandir", denied)
    ignored = [issue.message for issue in check_release_ready(root) if issue.code == "release-git-ref-ignored"]
    assert any("'locked/'" in message and "cannot be read (Permission denied)" in message for message in ignored)


def test_packs_past_the_cap_are_reported_not_blamed_on_the_clone(tmp_path, monkeypatch):
    root = str(tmp_path / "r")
    write_plugin(root)
    repo = MockRepo(root)
    loose = repo.commit_files(plugin_files(root), "release", repo.second)
    builder = PackBuilder()  # the released commit is stored only in a pack
    with open(os.path.join(repo.git_dir, "objects", loose[:2], loose[2:]), "rb") as handle:
        body = __import__("zlib").decompress(handle.read()).split(b"\x00", 1)[1]
    os.remove(os.path.join(repo.git_dir, "objects", loose[:2], loose[2:]))
    assert builder.add("commit", body) == loose
    builder.write(repo.git_dir)
    repo.lightweight_tag("1.0.0", loose)
    assert codes(root) == []
    monkeypatch.setattr(gitobjects, "MAX_PACKS", 0)
    issues = check_release_ready(root)
    assert [issue.code for issue in issues] == ["release-tag-unverified", "release-objects-truncated"]
    assert issues[1].message.startswith("at least 1 pack files past the cap of 0 were not read")


def test_workflows_past_the_cap_are_reported_and_release_yml_is_always_read(tmp_path):
    root = str(tmp_path / "r")
    write_plugin(root, workflow=OFFICIAL_WORKFLOW)
    directory = os.path.join(root, ".github", "workflows")
    for number in range(release_checker.MAX_WORKFLOWS):
        write_file(os.path.join(directory, f"a{number:03}.yml"), "name: x\n")
    workflow, issues = scan_workflows(root)
    assert (workflow.kind, workflow.file) == ("official", ".github/workflows/release.yml")
    assert [issue.code for issue in issues] == ["release-workflows-truncated"]
    assert "has 101 workflow files; only 101 of them were read" in issues[0].message
    os.rename(os.path.join(directory, "release.yml"), os.path.join(directory, "zz-release.yml"))
    workflow, issues = scan_workflows(root)
    assert workflow.kind == "none"  # past the cap: not seen, and the report says so
    assert [issue.code for issue in issues] == ["release-workflows-truncated", "release-no-workflow"]
    assert "only 100 of them were read" in issues[0].message
