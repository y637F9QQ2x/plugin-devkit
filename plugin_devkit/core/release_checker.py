"""Release readiness of a plugin repository, modelled on the official release pipeline.

The Extension Manager server reads plugin.json and README.md from the commit
the latest release tag points at; it never parses tag names, and it silently
skips a release whose version it already has. The official release action
(Vector35/plugin_actions) tags the bare version, refuses versions it cannot
parse (suffixes, four parts, more than 16 characters) and versions that are not
greater than the current one, detecting reuse by reading plugin.json at every
tag. :func:`check_release_ready` checks the same things: plugin.json, LICENSE,
README.md and requirements.txt lint clean, ``__init__.py`` exists, a release
workflow exists (or releases are made by hand), and the plugin.json version
relates correctly to the versions recorded at the existing tags. Git data is
read from the repository files; no git executable is run.

When plugin.json's longdescription has 100 or more characters the Extension
Manager shows it instead of README.md, so only the README's structure is
checked then, not its images and links. A shallow clone, or one made without
tags, may lack the tags that record earlier releases; then a version without a
tag is reported as unknown rather than as unreleased.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Callable

from .errors import ParseError
from .fsutil import find_entry, read_capped
from .gitobjects import MissingObjectError, ObjectStore
from .gitrefs import GitRefs, find_work_tree, read_refs
from .issues import ERROR, INFO, WARNING, Issue, cap, dedupe
from .jsonsafe import MAX_MANIFEST_BYTES, loads
from .linter import LICENSE, MANIFEST, README, displayed_text
from .readme_checker import check_readme
from .repo import MAX_README_BYTES, lint_manifest_files, load_repo
from .textutil import decode_text, normalize_newlines
from .values import quote, to_plain
from .versions import check_version, release_refusal, server_version, tag_candidates, tag_version

__all__ = ["ENTRY_POINT", "WORKFLOW", "WORKFLOW_NAMES", "Workflow", "check_release_ready", "scan_workflows"]

ENTRY_POINT = "__init__.py"
WORKFLOW_DIR = ".github/workflows"
WORKFLOW = ".github/workflows/release.yml"
WORKFLOW_NAMES: tuple[str, ...] = ("release.yml", "release.yaml")
MAX_WORKFLOW_BYTES = 1 << 20
MAX_WORKFLOWS = 100
MAX_LISTED_TAGS = 3
MAX_LISTED_REFS = 10  # ignored tag refs listed one by one; the rest are counted in one issue
MAX_SCANNED_TAGS = 500

# No two blank runs touch (the optional "-" carries the blanks that follow it), so a long blank line
# followed by another character is rejected in linear time.
_OFFICIAL = re.compile(r"""^\s*(?:-\s*)?uses:\s*["']?vector35/plugin_actions@""", re.IGNORECASE)
_PLUGIN_JSON_INPUT = re.compile(r"""^\s*plugin-json:\s*["']?([^"'#\s]+)""")
_CUSTOM = re.compile(
    r"""gh\s+release\s+create|uses:\s*["']?(?:softprops/action-gh-release|ncipollo/release-action|"""
    r"""actions/create-release|svenstaro/upload-release-action)@""",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Workflow:
    """What :func:`scan_workflows` found: ``kind`` is ``official`` (uses
    Vector35/plugin_actions), ``custom`` (another workflow that creates releases,
    or a non-empty release.yml) or ``none``; ``manifest_path`` is the
    ``plugin-json`` input of the official action, when set."""

    kind: str
    file: str
    manifest_path: str


@dataclass(frozen=True)
class _Release:
    tag: str
    commit: str | None
    version: tuple[int, int, int] | None
    raw_version: str
    from_manifest: bool  # the version was read from plugin.json at the tag (not from the tag name)
    unresolved: bool = False  # the tag's objects are corrupt (already reported)


def _check_entry_point(root: str) -> list[Issue]:
    entry = find_entry(root, ENTRY_POINT)
    if entry is None:
        return [
            Issue(
                ENTRY_POINT,
                "__init__.py is missing; Binary Ninja imports the plugin folder as a Python package through it",
                ERROR,
                "release-no-entry-point",
            )
        ]
    if entry != ENTRY_POINT:
        return [
            Issue(
                entry,
                f"{quote(entry)} should be named {quote(ENTRY_POINT)}; file names are case-sensitive on GitHub and Linux",
                WARNING,
                "file-name-case",
            )
        ]
    return []


def _workflow_lines(text: str) -> list[str]:
    lines = []
    for line in normalize_newlines(text).split("\n"):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        lines.append(line)
    return lines


def scan_workflows(root: str, *, manifest: str = MANIFEST) -> tuple[Workflow, list[Issue]]:
    """Find the release workflow among ``.github/workflows/*.yml|*.yaml`` (read line by line).

    ``root`` is the top of the repository; ``manifest`` is the path of the checked
    plugin.json relative to it (``sub/plugin.json`` for a plugin in a subfolder).
    """
    directory = os.path.join(root, ".github", "workflows")
    issues: list[Issue] = []
    try:
        names = sorted(name for name in os.listdir(directory) if name.lower().endswith((".yml", ".yaml")))
    except OSError:
        names = []
    found = Workflow("none", "", "")
    scanned = names[:MAX_WORKFLOWS]
    if len(names) > MAX_WORKFLOWS:
        # release.yml and release.yaml are always read, whatever their place in the sorted names.
        scanned += [name for name in names[MAX_WORKFLOWS:] if name.lower() in WORKFLOW_NAMES]
        issues.append(
            Issue(
                WORKFLOW_DIR,
                f"{WORKFLOW_DIR} has {len(names)} workflow files; only {len(scanned)} of them were read "
                f"(the first {MAX_WORKFLOWS} by name, and release.yml or release.yaml), so a release workflow "
                "among the rest was not seen",
                WARNING,
                "release-workflows-truncated",
            )
        )
    for name in scanned:
        field = f"{WORKFLOW_DIR}/{name}"
        path = os.path.join(directory, name)
        try:
            data = read_capped(path, MAX_WORKFLOW_BYTES)
        except ParseError:
            issues.append(Issue(field, f"{field} is larger than {MAX_WORKFLOW_BYTES} bytes", ERROR, "file-too-large"))
            continue
        except OSError as exc:
            issues.append(Issue(field, f"{field} cannot be read: {exc.strerror or type(exc).__name__}", ERROR, "file-unreadable"))
            continue
        text = decode_text(data).text
        if not text.strip():
            if name.lower() in WORKFLOW_NAMES:
                issues.append(Issue(field, f"{field} is empty", WARNING, "release-workflow-empty"))
            continue
        lines = _workflow_lines(text)
        if any(_OFFICIAL.match(line) for line in lines):
            manifest_path = ""
            for line in lines:
                match = _PLUGIN_JSON_INPUT.match(line)
                if match is not None:
                    manifest_path = match.group(1)
                    break
            found = Workflow("official", field, manifest_path)
            break
        if found.kind == "none" and (any(_CUSTOM.search(line) for line in lines) or name.lower() in WORKFLOW_NAMES):
            found = Workflow("custom", field, "")
    release_files = {f"{WORKFLOW_DIR}/{name}" for name in names if name.lower() in WORKFLOW_NAMES}
    if found.kind == "none" and any(issue.field in release_files for issue in issues):
        pass  # the broken or empty release workflow is the finding; until it is fixed, releases are made by hand
    elif found.kind == "none":
        issues.append(
            Issue(
                WORKFLOW,
                "no release workflow was found in .github/workflows; releases must be made by hand (tag the "
                "commit with the plugin.json version and publish a GitHub release from the tag), or add the "
                "official workflow that uses Vector35/plugin_actions",
                WARNING,
                "release-no-workflow",
            )
        )
    elif found.kind == "official" and found.manifest_path and found.manifest_path.strip("./") != manifest:
        read = "plugin.json at the repository root" if manifest == MANIFEST else quote(manifest)
        issues.append(
            Issue(
                found.file,
                f"the release workflow releases {quote(found.manifest_path)}, but this check read {read}",
                INFO,
                "release-workflow-manifest-path",
            )
        )
    return found, issues


def _manifest_version(store: ObjectStore, commit: str, path: str = MANIFEST) -> str | None:
    """The plugin.json version string at ``commit`` (``None`` if absent or not valid JSON).

    Raises :class:`MissingObjectError` when the repository lacks the objects to tell, and
    :class:`ParseError` when an object on the way is corrupt or a read cap is hit.
    """
    data = store.file_at(commit, path, limit=MAX_MANIFEST_BYTES)
    if data is None:
        return None
    try:
        manifest = loads(data).value
    except ParseError:
        return None
    version = manifest.get("version") if type(manifest) is dict else None
    if type(version) is not str and type(manifest) is dict and type(manifest.get("plugin")) is dict:
        version = manifest["plugin"].get("version")  # the legacy nesting
    return version if type(version) is str else None


def _hash_length(refs: GitRefs) -> int:
    for oid in [refs.head or "", *refs.tags.values()]:
        if len(oid) in (40, 64):
            return len(oid) // 2
    return 20


def _scanned_tags(refs: GitRefs, issues: list[Issue]) -> list[tuple[str, str]]:
    """The tags to read: all of them, or when there are more than :data:`MAX_SCANNED_TAGS`, the
    newest version tags first (then the other tags by name), so the cap never hides the latest release."""
    tags = list(refs.tags.items())
    if len(tags) <= MAX_SCANNED_TAGS:
        return tags
    versioned: list[tuple[tuple[int, int, int], str, str]] = []
    others: list[tuple[str, str]] = []
    for name, target in tags:
        named = tag_version(name)
        if named is not None:
            versioned.append((named, name, target))
        else:
            others.append((name, target))
    versioned.sort(reverse=True)
    others.sort()
    issues.append(
        Issue(
            "git",
            f"only the {MAX_SCANNED_TAGS} newest version tags of {len(tags)} were checked",
            INFO,
            "release-tags-truncated",
        )
    )
    return ([(name, target) for _, name, target in versioned] + others)[:MAX_SCANNED_TAGS]


def _releases(
    refs: GitRefs,
    store: ObjectStore,
    issues: list[Issue],
    missing: list[tuple[str, str]],
    progress: Callable[[str], None] | None = None,
    path: str = MANIFEST,
) -> list[_Release]:
    """The releases the tags make.

    Tags whose plugin.json cannot be read for lack of objects go to ``missing`` as
    (tag name, reason); the caller reports them in one issue, so that a partial clone
    with many tags cannot fill the issue cap and push real errors out of the report.
    """
    releases = []
    for name, target in _scanned_tags(refs, issues):
        if progress is not None:
            progress(f"tag {name}")  # outside the try blocks: the callback may stop the check by raising
        commit = refs.peeled.get(name)
        unresolved = False
        if commit is None:
            try:
                commit = store.peel(target)
            except ParseError as exc:
                issues.append(Issue("git", f"tag {quote(name)} cannot be resolved: {exc}", WARNING, "release-tag-unresolved"))
                unresolved = True
        try:
            raw = _manifest_version(store, commit, path) if commit is not None else None
        except MissingObjectError as exc:
            raw = None
            missing.append((name, str(exc)))
        except ParseError as exc:  # a corrupt object or a read cap: the version at this tag is unknown
            raw = None
            issues.append(
                Issue("git", f"{path} of tag {quote(name)} cannot be read: {exc}", WARNING, "release-tag-unresolved")
            )
            unresolved = True
        version = server_version(raw) if raw is not None else None
        if version is not None:
            named = tag_version(name)
            if named is not None and named != version:
                issues.append(
                    Issue(
                        "git",
                        f"tag {quote(name)} names version {name}, but its plugin.json says {quote(raw)}; the "
                        "GitHub release and the Extension Manager show different versions",
                        WARNING,
                        "release-tag-misnamed",
                    )
                )
            releases.append(_Release(name, commit, version, raw or "", True))
            continue
        named = tag_version(name)
        if named is not None:
            releases.append(_Release(name, commit, named, name, False, unresolved))
    return releases


def _latest_tags(releases: list[_Release]) -> str:
    ordered = sorted(releases, key=lambda release: (release.version or (0, 0, 0), release.tag))
    return ", ".join(quote(release.tag) for release in reversed(ordered[-MAX_LISTED_TAGS:]))


def _readme_displayed(manifest: object) -> bool:
    """True if the Extension Manager shows README.md (not longdescription) for ``manifest``."""
    data = to_plain(manifest).value if manifest is not None else None
    if type(data) is dict and type(data.get("plugin")) is dict:
        data = data["plugin"]  # the legacy nesting, as the linter reads it
    return displayed_text(data) == README


def _full_path(path: str) -> str:
    """``path`` quoted in full: a shortened path would not say which folder was checked."""
    return quote(path, len(path))


def _work_tree(root: str) -> tuple[str, str]:
    """The top of the git repository holding ``root`` and the path of ``root`` inside it.

    The path is '' when ``root`` is the top (or not in a readable repository, which
    the tag check reports), else like ``sub/plugin`` (``/``-separated): the files of
    a plugin in a subfolder are read there in every tag.
    """
    try:
        top = find_work_tree(root)
    except (ParseError, OSError):
        top = None
    if top is None:
        return root, ""
    relative = os.path.relpath(os.path.abspath(root), top)
    if relative == ".":
        return top, ""
    if relative.startswith(".."):  # pragma: no cover - top is root or one of its parents
        return root, ""
    return top, relative.replace(os.sep, "/")


def _tags_incomplete(refs: GitRefs) -> str:
    """Why this clone may lack tags of the repository it came from ('' if there is no reason)."""
    if refs.shallow:
        return "this is a shallow clone"
    if refs.no_tag_remotes:
        return f"remote {quote(refs.no_tag_remotes[0])} is configured to fetch no tags (tagOpt --no-tags)"
    if not refs.tags and refs.remotes:
        return f"this clone has no tags although it has a remote ({quote(refs.remotes[0])})"
    return ""


def _next_version(version: tuple[int, int, int] | None) -> str:
    major, minor, patch = version or (0, 0, 0)
    return f"{major}.{minor}.{patch + 1}"


def _readme_changed(store: ObjectStore, release: _Release, readme: str | None, path: str = README) -> list[Issue]:
    if release.commit is None or not release.from_manifest or readme is None:
        return []
    try:
        tagged = store.file_at(release.commit, path, limit=MAX_README_BYTES)
    except MissingObjectError as exc:
        return [
            Issue(
                "git",
                f"{path} of the latest release tag {quote(release.tag)} cannot be read because objects are missing "
                f"from the repository (a partial or shallow clone?): {exc}",
                INFO,
                "release-tag-unverified",
            )
        ]
    except ParseError as exc:
        return [
            Issue("git", f"{path} of the latest release tag {quote(release.tag)} cannot be read: {exc}", WARNING, "release-tag-unresolved")
        ]
    if tagged is not None and normalize_newlines(decode_text(tagged).text) == normalize_newlines(readme):
        return []
    state = "has no README.md" if tagged is None else "has a different README.md"
    return [
        Issue(
            README,
            f"the latest release tag {quote(release.tag)} {state}; the Extension Manager shows the README of the "
            "latest release tag, so this README.md appears only after the next release",
            INFO,
            "release-readme-changed",
        )
    ]


def _compare(refs: GitRefs, release: _Release, version: str, workflow: Workflow) -> list[Issue]:
    if release.unresolved:
        return []
    if refs.head is None:
        return [
            Issue("git", f"tag {quote(release.tag)} exists, but HEAD has no commit to compare it with", INFO, "release-tag-unverified")
        ]
    if release.commit is None:
        return [
            Issue(
                "git",
                f"tag {quote(release.tag)} could not be compared with HEAD because its objects are missing from "
                "the repository (a shallow or partial clone?)",
                INFO,
                "release-tag-unverified",
            )
        ]
    if release.commit == refs.head:
        return []
    if workflow.kind == "official":
        return [
            Issue(
                "version",
                f"version {quote(version)} was released by tag {quote(release.tag)}; HEAD has newer commits, which "
                "the release workflow publishes as the next version (leave its version box empty to bump the last "
                "number)",
                INFO,
                "release-next-bump",
            )
        ]
    if not release.from_manifest:
        return [
            Issue(
                "git",
                f"tag {quote(release.tag)} points at {release.commit[:12]}, but HEAD is {refs.head[:12]}; commits "
                "after the tag are not part of the release",
                WARNING,
                "release-tag-not-head",
            )
        ]
    return [
        Issue(
            "version",
            f"version {quote(version)} was already released by tag {quote(release.tag)} (commit "
            f"{release.commit[:12]}), and HEAD ({refs.head[:12]}) has newer commits; the Extension Manager skips a "
            "release whose version it already has, so bump version in plugin.json before releasing",
            ERROR,
            "release-version-reused",
        )
    ]


def _check_tag(
    root: str,
    manifest: object,
    workflow: Workflow,
    readme: str | None,
    progress: Callable[[str], None] | None = None,
    prefix: str = "",
) -> list[Issue]:
    """``prefix`` is the checked folder's path inside its repository ('' at the top)."""
    try:
        refs = read_refs(root)
    except (ParseError, OSError) as exc:
        return [Issue("git", f"the git repository cannot be read: {exc}", ERROR, "release-git-error")]
    if refs is None:
        return [
            Issue(
                "git",
                f"{_full_path(root)} is not inside a git repository; releases are published from git tags",
                ERROR,
                "release-not-git",
            )
        ]
    issues = [Issue("git", problem, WARNING, "release-git-ref-ignored") for problem in refs.problems[:MAX_LISTED_REFS]]
    unlisted = max(refs.ignored, len(refs.problems)) - MAX_LISTED_REFS
    if unlisted > 0:
        issues.append(
            Issue(
                "git",
                f"at least {unlisted} more tag refs or tag folders were ignored; each may hide an earlier release",
                WARNING,
                "release-git-ref-ignored",
            )
        )
    if type(manifest) is dict and type(manifest.get("plugin")) is dict:
        manifest = manifest["plugin"]
    version = manifest.get("version") if type(manifest) is dict else None
    if type(version) is not str or check_version(version).status == "invalid":
        issues.append(
            Issue("git", "the release tag was not checked because plugin.json has no valid version", INFO, "release-tag-skipped")
        )
        return issues
    refusal = release_refusal(version)
    current = server_version(version)
    if refusal is not None or current is None:
        issues.append(
            Issue(
                "version",
                f"plugin.json version {quote(version)} cannot be released: {refusal}",
                ERROR,
                "release-version-refused",
            )
        )
        return issues
    manifest_path = f"{prefix}/{MANIFEST}" if prefix else MANIFEST
    report: Callable[[str], None] | None = None
    poll: Callable[[], None] | None = None
    if progress is not None:
        shown = ["reading git objects"]
        call = progress

        def report(text: str) -> None:
            shown[0] = text
            call(text)

        def poll() -> None:  # long reads of packed objects call this, so the check can be cancelled
            call(shown[0])

    store = ObjectStore(refs.common_dir, _hash_length(refs), check=poll)
    missing: list[tuple[str, str]] = []
    releases = _releases(refs, store, issues, missing, report, manifest_path)
    if missing:
        first_name, reason = missing[0]
        which = (
            f"tag {quote(first_name)}"
            if len(missing) == 1
            else f"{len(missing)} tags (the first: tag {quote(first_name)})"
        )
        issues.append(
            Issue(
                "git",
                f"{manifest_path} of {which} cannot be read because objects are missing from the repository "
                f"(a partial or shallow clone?): {reason}",
                INFO,
                "release-tag-unverified",
            )
        )
    newer = [release for release in releases if release.version is not None and release.version > current]
    if newer:
        top = max(newer, key=lambda release: (release.version or (0, 0, 0), release.tag))
        following = _next_version(top.version)
        how = (
            f"run the release workflow with version {following} (or higher)"
            if workflow.kind == "official"
            else f"set version in plugin.json to {following} (or higher) and tag that commit"
        )
        issues.append(
            Issue(
                "version",
                f"plugin.json version {quote(version)} is lower than version {quote(top.raw_version)} of tag "
                f"{quote(top.tag)}; a release must have a greater version than the current one, so {how}",
                ERROR,
                "release-version-behind-tag",
            )
        )
    matching = [release for release in releases if release.version == current]
    incomplete = _tags_incomplete(refs)
    tag = tag_candidates(version)[0]
    first = (
        f"run the release workflow with version {version}"
        if workflow.kind == "official"
        else f"release it with: git tag {tag} && git push origin {tag}, then publish a GitHub release from the tag"
    )
    if matching:
        by_name = {name: index for index, name in enumerate(tag_candidates(version))}
        matching.sort(key=lambda release: (release.commit != refs.head, by_name.get(release.tag, 9), release.tag))
        compared = _compare(refs, matching[0], version, workflow)
        if newer:  # bumping the last number of this version would still not exceed the newer tag
            compared = [issue for issue in compared if issue.code != "release-next-bump"]
        issues.extend(compared)
    elif newer:
        pass  # release-version-behind-tag says which version to release; this one cannot be released
    elif missing and not incomplete:
        issues.append(
            Issue(
                "git",
                f"{manifest_path} of tag {quote(missing[0][0])} cannot be read because objects are missing from this "
                f"clone (a partial clone?), so whether version {quote(version)} was already released cannot be "
                f"checked; check again in a complete clone (locally: git fetch --refetch). If version {version} has "
                f"never been released, {first}",
                INFO,
                "release-tags-incomplete",
            )
        )
    elif incomplete:
        fetch = "git fetch --tags --unshallow" if refs.shallow else "git fetch --tags"
        issues.append(
            Issue(
                "git",
                f"{incomplete}, so tags of earlier releases may be missing and whether version {quote(version)} "
                f"was already released cannot be checked; fetch all tags (actions/checkout: fetch-depth: 0; "
                f"locally: {fetch}) and check again. If version {version} has never been released, {first}",
                INFO,
                "release-tags-incomplete",
            )
        )
    elif workflow.kind == "official":
        issues.append(
            Issue(
                "git",
                f"no tag has released version {quote(version)} yet; run the release workflow with version "
                f"{version} to tag HEAD and publish the release",
                INFO,
                "release-tag-pending",
            )
        )
    else:
        latest = _latest_tags(releases)
        detail = f" (latest version tags: {latest})" if latest else " (the repository has no version tags)"
        named = [name for name in tag_candidates(version) if name in refs.tags]
        if named:
            detail += f"; tag {quote(named[0])} exists, but its plugin.json has another version"
        issues.append(
            Issue(
                "git",
                f"no git tag releases plugin.json version {quote(version)}{detail}; release it with: "
                f"git tag {tag} && git push origin {tag}, then publish a GitHub release from the tag",
                ERROR,
                "release-tag-missing",
            )
        )
    released = [release for release in releases if release.from_manifest and release.version is not None]
    if released:
        latest_release = max(released, key=lambda release: (release.version or (0, 0, 0), release.tag))
        readme_path = f"{prefix}/{README}" if prefix else README
        issues.extend(_readme_changed(store, latest_release, readme, readme_path))
    for note in store.truncated:  # objects stored there look missing: say why, so no clone is blamed
        issues.append(
            Issue("git", f"{note}; objects stored there were treated as missing", WARNING, "release-objects-truncated")
        )
    return issues


def check_release_ready(
    repo_path: str, *, running_build: int | None = None, progress: Callable[[str], None] | None = None
) -> list[Issue]:
    """Everything that would block or spoil a release of the plugin in ``repo_path``.

    README.md is checked as the Extension Manager uses it: when longdescription
    is displayed instead, its images and links are not checked. ``progress``, when
    given, is called once per git tag read (``"tag <name>"``) and again with the
    same text during long reads of packed objects; an exception it raises stops
    the check and propagates. For a plugin in a subfolder of its repository, its
    files are read in that subfolder of every tag, and workflows at the top.
    """
    try:
        root = os.fspath(repo_path)
    except TypeError:
        root = None
    if not isinstance(root, str) or not os.path.isdir(root):
        shown = _full_path(root) if isinstance(root, str) else "the given path"
        return [Issue("repository", f"{shown} is not a directory", ERROR, "release-not-directory")]
    files = load_repo(root)
    issues = list(files.issues)
    if files.manifest is not None:
        linted = lint_manifest_files(files, running_build=running_build)
        issues.extend(issue for issue in linted if issue.code != "readme-missing")
    elif files.license_text is None:
        issues.append(Issue(LICENSE, "the LICENSE file is missing", ERROR, "license-file-missing"))
    shown = _readme_displayed(files.manifest)
    if files.readme_text is None:
        issues.append(Issue(README, "README.md is missing", ERROR, "release-no-readme"))
    else:
        issues.extend(check_readme(files.readme_text, displayed=shown))
    issues.extend(_check_entry_point(root))
    top, prefix = _work_tree(root)
    # GitHub runs only the workflows at the top of the repository.
    workflow, workflow_issues = scan_workflows(top, manifest=f"{prefix}/{MANIFEST}" if prefix else MANIFEST)
    issues.extend(workflow_issues)
    # The README of the latest release matters only while the Extension Manager shows README.md.
    readme = files.readme_text if shown else None
    issues.extend(_check_tag(root, files.manifest, workflow, readme, progress, prefix))
    return cap(dedupe(issues))
