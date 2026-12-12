"""Release readiness on mock repository structures."""

from __future__ import annotations

import os
import random
import re
import time

import pytest
from devkit_helpers import FUZZ_ITERATIONS, OFFICIAL_WORKFLOW, MockRepo, valid_manifest, write_file, write_plugin

from plugin_devkit.core import release_checker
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
    # A generous bound: only a quadratic (or worse) regression takes this long, even on a busy shared CI runner.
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
