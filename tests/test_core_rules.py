"""The rule catalogue is complete: every code is emitted by some scenario, with its severity."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from devkit_helpers import (
    LICENSE_TEXT,
    OFFICIAL_WORKFLOW,
    VALID_README,
    MockRepo,
    PackBuilder,
    plugin_files,
    valid_manifest,
    write_file,
    write_plugin,
)

import plugin_devkit.core.gitobjects as gitobjects
import plugin_devkit.core.release_checker as release_checker
from plugin_devkit.core.issues import SEVERITIES, Issue
from plugin_devkit.core.jsonsafe import MAX_MANIFEST_BYTES
from plugin_devkit.core.linter import lint_manifest
from plugin_devkit.core.markdown import MAX_CHARS
from plugin_devkit.core.readme_checker import check_readme
from plugin_devkit.core.release_checker import check_release_ready
from plugin_devkit.core.repo import lint_folder
from plugin_devkit.core.rules import CHECKERS, RULES, RULES_BY_CODE
from plugin_devkit.core.scaffold import license_text


def test_catalogue_is_well_formed():
    assert len(RULES_BY_CODE) == len(RULES)
    for rule in RULES:
        assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", rule.code), rule.code
        assert rule.severity in SEVERITIES
        assert rule.checker in CHECKERS
        assert rule.summary and rule.summary == rule.summary.strip()


def _changed(**changes: Any) -> dict[str, Any]:
    manifest = valid_manifest()
    manifest.update(changes)
    return manifest


def _nested(depth: int) -> list[Any]:
    value: list[Any] = []
    for _ in range(depth):
        value = [value]
    return value


def _manifest_scenarios() -> list[list[Issue]]:
    readme = "# T\n## Usage\n## License\n"
    lints = [
        lint_manifest([], LICENSE_TEXT, readme),
        lint_manifest({}, LICENSE_TEXT, readme),
        lint_manifest({**valid_manifest(), 5: 1}, LICENSE_TEXT, readme),
        lint_manifest(None, None, None),
    ]
    variants = [
        _changed(extra=_nested(70)),
        _changed(name=5, type=["helper"] * 300, pluginmetadataversion=1),
        _changed(name=""),
        _changed(name=" " + "x" * 70 + "\u202e"),
        _changed(name="My Plugin", type=[], api=["Python3"], description=""),
        _changed(type=["nope", "helper", "helper"], api=["python2", "python3", "python3"]),
        _changed(description="d" * 257 + "\n\t\ud800"),
        _changed(license={"name": "", "text": " ", "url": 1}, platforms=[]),
        _changed(license={"name": "MIT"}, platforms=["macOS", "Linux", "Linux"]),
        _changed(installinstructions={"mac": ""}, dependencies={"npm": []}, version="latest", author=""),
        _changed(version="v1", author="Jane\x00", minimumbinaryninjaversion=-1, maximumbinaryninjaversion=-1),
        _changed(minimumbinaryninjaversion=4, maximumbinaryninjaversion=5),
        _changed(maximumbinaryninjaversion=9000),
        _changed(license={"name": "Apache-2.0", "text": LICENSE_TEXT}),
        _changed(type=["bad"] * 256, platforms=["bad"] * 256),
    ]
    lints += [lint_manifest(variant, LICENSE_TEXT, readme) for variant in variants]
    lints.append(lint_manifest(valid_manifest(), None, None))
    lints.append(lint_manifest(valid_manifest(), "", readme))
    lints.append(lint_manifest(valid_manifest(), license_text(2000, "Other"), readme))
    lints.append(lint_manifest(valid_manifest(), " ".join(LICENSE_TEXT.split()), readme))
    lints.append(lint_manifest(valid_manifest(), LICENSE_TEXT, readme, running_build=5000))
    window = _changed(minimumbinaryninjaversion=5000, maximumbinaryninjaversion=9000)
    lints.append(lint_manifest(window, LICENSE_TEXT, readme, running_build=20000))
    images = "\n".join(
        [
            "![a]()",
            "![b](docs/b.png)",
            "![c](C:/c.png)",
            "![d](javascript:alert)",
            "![e](http://example.com/e.png)",
            "![f](https://github.com/o/r/blob/main/f.png)",
        ]
    )
    lints.append(lint_manifest(valid_manifest(), LICENSE_TEXT, images))
    long_text = "A description long enough to be shown by the Extension Manager. " * 2
    shown = long_text + "[docs](docs/x.md) ![g](https://x/a.gif) <img data-src='https://x/lazy.png'>"
    renamed = valid_manifest()
    renamed["minimumBinaryNinjaVersion"] = renamed.pop("minimumbinaryninjaversion")
    bare = valid_manifest()
    for key in ("pluginmetadataversion", "type"):
        del bare[key]
    more = [
        {"plugin": valid_manifest()},
        renamed,
        bare,
        _changed(installinstructions=[], longdescription=shown),
        _changed(longdescription="Too short."),
        _changed(version="12345678901234.0.0", author="A" * 200),
        _changed(license={"name": "N" * 129, "text": LICENSE_TEXT}),
        _changed(license={"name": "Proprietary License", "text": LICENSE_TEXT}),
        _changed(platforms=["Windows"], installinstructions={"Linux": "copy it"}),
    ]
    lints += [lint_manifest(variant, LICENSE_TEXT, readme) for variant in more]
    requirements = "-r other.txt\nbinaryninja\nbad name here\n"
    lints.append(lint_manifest(_changed(dependencies={"pip": ["requests"]}), LICENSE_TEXT, readme, requirements_text=requirements))
    return lints


def _readme_scenarios() -> list[list[Issue]]:
    return [
        check_readme(None),  # type: ignore[arg-type]
        check_readme(""),
        check_readme(VALID_README + "x" * MAX_CHARS),
        check_readme("no heading"),
        check_readme("# Tool for Binary Ninja\n"),
    ]


def _file_scenarios(root: str) -> list[list[Issue]]:
    results = [lint_folder(os.path.join(root, "missing"))]
    results.append(lint_folder(write_plugin(os.path.join(root, "nomanifest"), manifest=None)))
    results.append(lint_folder(write_plugin(os.path.join(root, "badjson"), manifest="{")))
    bom = b"\xef\xbb\xbf" + ('{"name": "Sample Tool", ' + json.dumps(valid_manifest())[1:]).encode()
    results.append(lint_folder(write_plugin(os.path.join(root, "bom"), manifest=bom)))
    results.append(lint_folder(write_plugin(os.path.join(root, "big"), manifest=b" " * (MAX_MANIFEST_BYTES + 1))))
    unreadable = write_plugin(os.path.join(root, "unreadable"), license=None)
    os.makedirs(os.path.join(unreadable, "LICENSE"))
    results.append(lint_folder(unreadable))
    results.append(lint_folder(write_plugin(os.path.join(root, "utf16"), readme=VALID_README.encode("utf-16"))))
    renamed = write_plugin(os.path.join(root, "renamed"), license=None, readme=None)
    write_file(os.path.join(renamed, "COPYING"), LICENSE_TEXT)
    write_file(os.path.join(renamed, "readme.md"), VALID_README)
    results.append(lint_folder(renamed))
    encoded = write_plugin(os.path.join(root, "encoded"))
    write_file(os.path.join(encoded, "requirements.txt"), "pefile\n".encode("utf-16"))
    results.append(lint_folder(encoded))
    return results


def _release_scenarios(root: str, monkeypatch: Any) -> list[list[Issue]]:
    def repo(name: str, **kwargs: Any) -> tuple[str, MockRepo]:
        path = write_plugin(os.path.join(root, name), **kwargs)
        return path, MockRepo(path)

    results = [check_release_ready(os.path.join(root, "absent"))]
    path, _ = repo("noreadme", readme=None, entry_point=False, workflow=None)
    results.append(check_release_ready(path))
    path, _ = repo("emptyworkflow", workflow=" ")
    results.append(check_release_ready(path))
    path, mock = repo("broken")
    mock.set_head("junk\n")
    results.append(check_release_ready(path))
    path, mock = repo("tags")
    write_file(os.path.join(mock.git_dir, "refs", "tags", "bad"), "zz\n")
    mock.lightweight_tag("v1.0.0", mock.first)
    mock.lightweight_tag("v2.0.0", mock.second)
    results.append(check_release_ready(path))
    path, mock = repo("unverified")
    mock.lightweight_tag("v1.0.0", "d" * 40)
    results.append(check_release_ready(path))
    path, mock = repo("unresolved")
    forged = "f" * 40
    write_file(os.path.join(mock.git_dir, "objects", "ff", forged[2:]), b"junk")
    mock.lightweight_tag("v1.0.0", forged)
    results.append(check_release_ready(path))
    path, _ = repo("notag", manifest=_changed(version="nope"))
    results.append(check_release_ready(path))
    path, _ = repo("missingtag")
    results.append(check_release_ready(path))
    path, mock = repo("shallow")
    write_file(os.path.join(mock.git_dir, "shallow"), mock.second + "\n")
    results.append(check_release_ready(path))  # a shallow clone: the tags may not have been fetched
    path, _ = repo("refused", manifest=_changed(version="1.0.0-beta"))
    results.append(check_release_ready(path))
    path, mock = repo("official", workflow=OFFICIAL_WORKFLOW + "        with:\n          plugin-json: src/plugin.json\n")
    results.append(check_release_ready(path))  # no tag yet: the workflow creates it
    released = mock.commit_files(plugin_files(path), "release", mock.second)
    mock.lightweight_tag("1.0.0", released)
    mock.commit_files(plugin_files(path), "later", released)
    results.append(check_release_ready(path))  # HEAD moved on: the workflow bumps the version
    path, mock = repo("reused")
    released = mock.commit_files(plugin_files(path), "release", mock.second)
    mock.lightweight_tag("1.0.0", released)
    write_file(os.path.join(path, "README.md"), VALID_README + "\nMore.\n")
    mock.commit_files(plugin_files(path), "later", released)
    results.append(check_release_ready(path))  # same version, newer commits; README changed
    path, mock = repo("misnamed", manifest=_changed(version="1.1.0"))
    mock.lightweight_tag("1.0.0", mock.commit_files(plugin_files(path), "release", mock.second))
    results.append(check_release_ready(path))  # tag 1.0.0 carries plugin.json 1.1.0
    monkeypatch.setattr(release_checker, "MAX_SCANNED_TAGS", 1)
    path, mock = repo("manytags")
    mock.lightweight_tag("v0.9.0", mock.first)
    mock.lightweight_tag("v1.0.0", mock.second)
    results.append(check_release_ready(path))  # more tags than the cap: only the newest is read
    path, mock = repo("manyworkflows")
    for number in range(release_checker.MAX_WORKFLOWS + 1):
        write_file(os.path.join(path, ".github", "workflows", f"w{number:03}.yml"), "name: x\n")
    results.append(check_release_ready(path))  # more workflow files than the scan cap
    monkeypatch.setattr(gitobjects, "MAX_PACKS", 0)
    path, mock = repo("manypacks")
    builder = PackBuilder()
    mock.lightweight_tag("v1.0.0", builder.add("blob", b"packed"))
    builder.write(mock.git_dir)
    results.append(check_release_ready(path))  # a pack past the cap is not read
    plain = write_plugin(os.path.join(root, "notgit"))
    monkeypatch.setattr(release_checker, "read_refs", lambda _path: None)
    results.append(check_release_ready(plain))
    return results


def test_every_rule_is_emitted_with_its_severity(tmp_path, monkeypatch):
    results = _manifest_scenarios() + _readme_scenarios() + _file_scenarios(str(tmp_path / "files"))
    results += _release_scenarios(str(tmp_path / "release"), monkeypatch)
    emitted: dict[str, set[str]] = {}
    for issues in results:
        for issue in issues:
            emitted.setdefault(issue.code, set()).add(issue.severity)
    assert set(emitted) - set(RULES_BY_CODE) == set(), "codes missing from the catalogue"
    assert set(RULES_BY_CODE) - set(emitted) == set(), "catalogued codes no scenario emits"
    for code, severities in emitted.items():
        assert severities == {RULES_BY_CODE[code].severity}, code
