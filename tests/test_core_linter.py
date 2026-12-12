"""lint_manifest: a valid manifest passes, every rule fires on its own, nothing crashes."""

from __future__ import annotations

import random
from typing import Any, Callable

import pytest
from devkit_helpers import FUZZ_ITERATIONS, LICENSE_TEXT, VALID_README, mutated_manifest, random_json, valid_manifest

from plugin_devkit.core.issues import ERROR, INFO, WARNING, Issue
from plugin_devkit.core.linter import REQUIRED_KEYS, LintError, lint_manifest, name_problems
from plugin_devkit.core.rules import RULES_BY_CODE
from plugin_devkit.core.scaffold import license_text
from plugin_devkit.core.textutil import CONTROL_RE


def lint(manifest: Any, license_file: Any = LICENSE_TEXT, readme: Any = VALID_README, **kwargs: Any) -> list[Issue]:
    issues = lint_manifest(manifest, license_file, readme, **kwargs)
    for issue in issues:
        assert isinstance(issue, LintError)
        rule = RULES_BY_CODE[issue.code]
        assert rule.severity == issue.severity, issue
        assert not CONTROL_RE.search(issue.message), issue
    return issues


def codes(issues: list[Issue]) -> list[str]:
    return [issue.code for issue in issues]


def changed(**changes: Any) -> dict[str, Any]:
    manifest = valid_manifest()
    manifest.update(changes)
    return manifest


def without(key: str) -> dict[str, Any]:
    manifest = valid_manifest()
    del manifest[key]
    return manifest


def _renamed(key: str, new: str) -> dict[str, Any]:
    manifest = valid_manifest()
    manifest[new] = manifest.pop(key)
    return manifest


LONG = "A long description that the Extension Manager shows instead of the README, " * 2


def _nested(depth: int) -> list[Any]:
    value: list[Any] = [1]
    for _ in range(depth):
        value = [value]
    return value


def test_valid_manifest_passes():
    assert lint(valid_manifest()) == []
    assert lint(valid_manifest(), running_build=10601) == []
    sync = changed(type=["core", "ui", "architecture", "binaryview", "helper", "sync"], maximumbinaryninjaversion=20000)
    assert lint(sync, running_build=15000) == []


def test_reference_manifest_shaped_like_the_official_template():
    # Modelled on the plugin.json template of Vector35/sample_plugin: every field
    # used, pip dependencies listed, a long description without images.
    sample_license = (
        "Copyright (c) <year> <copyright holders>\n\nPermission is hereby granted, free of charge, to any "
        "person obtaining a copy of this software..."
    )
    manifest = {
        "pluginmetadataversion": 2,
        "name": "Sample Plugin",
        "type": ["core", "ui", "architecture", "binaryview", "helper"],
        "api": ["python3"],
        "description": "This is a short description meant to fit on one line.",
        "longdescription": "This is a longer description... see the [community-plugins repo](https://github.com/Vector35/community-plugins).",
        "license": {"name": "MIT", "text": sample_license},
        "platforms": ["Darwin", "Linux", "Windows"],
        "installinstructions": {"Darwin": "", "Linux": "", "Windows": ""},
        "dependencies": {"pip": ["pip_package1==1.2.3", "pip_package2==2.4.5"], "apt": [], "installers": [], "other": []},
        "version": "1.6.1",
        "author": "Vector 35 Inc",
        "minimumbinaryninjaversion": 3164,
    }
    issues = lint(manifest, sample_license, None)
    # The name advice ("plugin" is redundant) and a note that the long description is what is shown.
    assert codes(issues) == ["name-forbidden-word", "longdescription-displayed"]
    assert [issue.severity for issue in issues] == [WARNING, INFO]


@pytest.mark.parametrize("key", REQUIRED_KEYS)
def test_each_missing_required_key(key):
    issues = lint(without(key))
    assert "missing-key" in codes(issues)
    assert any(issue.field == key and issue.code == "missing-key" for issue in issues)


CASES: list[tuple[str, Callable[[], Any], str, str]] = [
    # (id, manifest builder, expected code, expected field)
    ("non-object", lambda: [1, 2], "manifest-not-object", "plugin.json"),
    ("int-key", lambda: {**valid_manifest(), 5: "x"}, "invalid-key", "plugin.json"),
    ("unknown-key", lambda: changed(homepage="https://x"), "unknown-key", "homepage"),
    ("odd-unknown-key", lambda: changed(**{"a b": 1}), "unknown-key", 'plugin.json["a b"]'),
    ("metadata-1", lambda: changed(pluginmetadataversion=1), "metadata-version", "pluginmetadataversion"),
    ("metadata-str", lambda: changed(pluginmetadataversion="2"), "wrong-type", "pluginmetadataversion"),
    ("metadata-bool", lambda: changed(pluginmetadataversion=True), "wrong-type", "pluginmetadataversion"),
    ("name-type", lambda: changed(name=5), "wrong-type", "name"),
    ("name-empty", lambda: changed(name="  "), "name-empty", "name"),
    ("name-long", lambda: changed(name="x" * 65), "name-too-long", "name"),
    ("name-space", lambda: changed(name=" Tool"), "name-whitespace", "name"),
    ("name-bidi", lambda: changed(name="To\u202eol"), "name-control-chars", "name"),
    ("name-binary-ninja", lambda: changed(name="Binary Ninja Tool"), "name-forbidden-word", "name"),
    ("name-binaryninja", lambda: changed(name="BinaryNinja-Tools"), "name-forbidden-word", "name"),
    ("name-binja", lambda: changed(name="Binja Helper"), "name-forbidden-word", "name"),
    ("name-plugin", lambda: changed(name="My Plugin"), "name-forbidden-word", "name"),
    ("name-plug-in", lambda: changed(name="Neat Plug-in"), "name-forbidden-word", "name"),
    ("name-extension", lambda: changed(name="Extensions Pack"), "name-forbidden-word", "name"),
    ("type-string", lambda: changed(type="helper"), "wrong-type", "type"),
    ("type-empty", lambda: changed(type=[]), "type-empty", "type"),
    ("type-unknown", lambda: changed(type=["helper", "nope"]), "type-invalid", "type[1]"),
    ("type-case", lambda: changed(type=["Helper"]), "type-invalid", "type[0]"),
    ("type-duplicate", lambda: changed(type=["helper", "helper"]), "type-duplicate", "type[1]"),
    ("type-item", lambda: changed(type=[1]), "wrong-type", "type[0]"),
    ("api-string", lambda: changed(api="python3"), "wrong-type", "api"),
    ("api-python2", lambda: changed(api=["python2"]), "api-python2", "api[0]"),
    ("api-both", lambda: changed(api=["python3", "python2"]), "api-python2", "api[1]"),
    ("api-case", lambda: changed(api=["Python3"]), "api-invalid", "api[0]"),
    ("api-empty", lambda: changed(api=[]), "api-invalid", "api"),
    ("api-duplicate", lambda: changed(api=["python3", "python3"]), "api-duplicate", "api[1]"),
    ("api-item", lambda: changed(api=[3]), "wrong-type", "api[0]"),
    ("description-type", lambda: changed(description=None), "wrong-type", "description"),
    ("description-empty", lambda: changed(description=""), "description-empty", "description"),
    ("description-long", lambda: changed(description="d" * 257), "description-too-long", "description"),
    ("description-lines", lambda: changed(description="one\ntwo"), "description-multiline", "description"),
    ("description-tab", lambda: changed(description="one\ttwo"), "description-control-chars", "description"),
    ("longdescription-type", lambda: changed(longdescription=None), "wrong-type", "longdescription"),
    ("longdescription-image", lambda: changed(longdescription=LONG + "\n\n![s](docs/s.png)"), "image-relative", "longdescription"),
    ("longdescription-link", lambda: changed(longdescription=LONG + " [docs](docs/x.md)"), "link-relative", "longdescription"),
    ("longdescription-gif", lambda: changed(longdescription=LONG + " ![a](https://x/a.gif)"), "image-gif", "longdescription"),
    ("longdescription-short", lambda: changed(longdescription="Short text."), "longdescription-short", "longdescription"),
    ("longdescription-long", lambda: changed(longdescription=LONG), "longdescription-displayed", "longdescription"),
    ("legacy-nesting", lambda: {"plugin": valid_manifest()}, "legacy-plugin-nesting", "plugin.json"),
    ("camel-minimum", lambda: _renamed("minimumbinaryninjaversion", "minimumBinaryNinjaVersion"), "deprecated-key-spelling", "minimumBinaryNinjaVersion"),
    ("no-metadata-version", lambda: without("pluginmetadataversion"), "metadata-version-missing", "pluginmetadataversion"),
    ("no-type", lambda: without("type"), "recommended-key-missing", "type"),
    ("no-platforms", lambda: without("platforms"), "recommended-key-missing", "platforms"),
    ("version-long", lambda: changed(version="12345678901234.0.0"), "version-too-long", "version"),
    ("author-long", lambda: changed(author="A" * 200), "author-too-long", "author"),
    ("license-name-long", lambda: changed(license={"name": "N" * 129, "text": LICENSE_TEXT}), "license-name-too-long", "license.name"),
    ("license-not-spdx", lambda: changed(license={"name": "Proprietary License", "text": LICENSE_TEXT}), "license-name-not-spdx", "license.name"),
    ("install-obsolete", lambda: changed(installinstructions={"Linux": "pip install it"}), "obsolete-installinstructions", "installinstructions"),
    ("install-unlisted", lambda: changed(platforms=["Linux"], installinstructions={"Windows": "copy it"}), "installinstructions-unlisted-platform", "installinstructions.Windows"),
    ("license-type", lambda: changed(license="MIT"), "wrong-type", "license"),
    ("license-no-text", lambda: changed(license={"name": "MIT"}), "license-missing-key", "license.text"),
    ("license-no-name", lambda: changed(license={"text": LICENSE_TEXT}), "license-missing-key", "license.name"),
    ("license-extra", lambda: changed(license={"name": "MIT", "text": LICENSE_TEXT, "url": "x"}), "license-unknown-key", "license.url"),
    ("license-name-empty", lambda: changed(license={"name": "", "text": LICENSE_TEXT}), "license-name-empty", "license.name"),
    ("license-name-type", lambda: changed(license={"name": 5, "text": LICENSE_TEXT}), "wrong-type", "license.name"),
    ("license-text-empty", lambda: changed(license={"name": "MIT", "text": " "}), "license-text-empty", "license.text"),
    ("license-text-type", lambda: changed(license={"name": "MIT", "text": []}), "wrong-type", "license.text"),
    ("platforms-type", lambda: changed(platforms="Windows"), "wrong-type", "platforms"),
    ("platforms-empty", lambda: changed(platforms=[]), "platforms-empty", "platforms"),
    ("platforms-alias", lambda: changed(platforms=["macOS"]), "platforms-invalid", "platforms[0]"),
    ("platforms-duplicate", lambda: changed(platforms=["Linux", "Linux"]), "platforms-duplicate", "platforms[1]"),
    ("platforms-item", lambda: changed(platforms=[None]), "wrong-type", "platforms[0]"),
    ("install-type", lambda: changed(installinstructions=[]), "wrong-type-ignored", "installinstructions"),
    ("install-key", lambda: changed(installinstructions={"macOS": ""}), "installinstructions-invalid-key", "installinstructions.macOS"),
    ("install-value", lambda: changed(installinstructions={"Linux": 5}), "wrong-type-ignored", "installinstructions.Linux"),
    ("dependencies-type", lambda: changed(dependencies=[]), "wrong-type-ignored", "dependencies"),
    ("dependencies-key", lambda: changed(dependencies={"npm": []}), "dependencies-invalid-key", "dependencies.npm"),
    ("dependencies-value", lambda: changed(dependencies={"pip": "requests"}), "wrong-type-ignored", "dependencies.pip"),
    ("dependencies-item", lambda: changed(dependencies={"pip": [1]}), "wrong-type-ignored", "dependencies.pip[0]"),
    ("version-v", lambda: changed(version="v1.0.0"), "version-format", "version"),
    ("version-garbage", lambda: changed(version="latest"), "version-invalid", "version"),
    ("version-type", lambda: changed(version=1.0), "wrong-type", "version"),
    ("author-type", lambda: changed(author=["a"]), "wrong-type", "author"),
    ("author-empty", lambda: changed(author=""), "author-empty", "author"),
    ("author-control", lambda: changed(author="Jane\x00"), "author-control-chars", "author"),
    ("minimum-string", lambda: changed(minimumbinaryninjaversion="10601"), "wrong-type", "minimumbinaryninjaversion"),
    ("minimum-float", lambda: changed(minimumbinaryninjaversion=10601.0), "wrong-type", "minimumbinaryninjaversion"),
    ("minimum-bool", lambda: changed(minimumbinaryninjaversion=True), "wrong-type", "minimumbinaryninjaversion"),
    ("minimum-negative", lambda: changed(minimumbinaryninjaversion=-1), "minimum-version-invalid", "minimumbinaryninjaversion"),
    ("minimum-small", lambda: changed(minimumbinaryninjaversion=4), "minimum-version-suspicious", "minimumbinaryninjaversion"),
    ("minimum-huge", lambda: changed(minimumbinaryninjaversion=10**30), "minimum-version-suspicious", "minimumbinaryninjaversion"),
    ("maximum-negative", lambda: changed(maximumbinaryninjaversion=-5), "maximum-version-invalid", "maximumbinaryninjaversion"),
    ("maximum-small", lambda: changed(maximumbinaryninjaversion=5), "maximum-version-suspicious", "maximumbinaryninjaversion"),
    ("maximum-type", lambda: changed(maximumbinaryninjaversion="x"), "wrong-type", "maximumbinaryninjaversion"),
    ("range", lambda: changed(maximumbinaryninjaversion=9000), "version-range-invalid", "maximumbinaryninjaversion"),
    ("surrogate", lambda: changed(description="bad \ud800"), "invalid-unicode", "description"),
    ("surrogate-key", lambda: changed(**{"\udfff": 1}), "invalid-unicode", "plugin.json"),
    ("long-list", lambda: changed(platforms=["Linux"] * 300), "list-too-long", "platforms"),
    ("too-complex", lambda: changed(extra=_nested(70)), "manifest-too-complex", "plugin.json"),
]


@pytest.mark.parametrize(("case", "build", "code", "field"), CASES, ids=[case[0] for case in CASES])
def test_each_rule_fires(case, build, code, field):
    issues = lint(build())
    matching = [issue for issue in issues if issue.code == code]
    assert matching, codes(issues)
    assert any(issue.field == field for issue in matching), [issue.field for issue in matching]


def test_rules_fire_alone_for_simple_mistakes():
    assert codes(lint(changed(name="My Plugin"))) == ["name-forbidden-word"]
    assert codes(lint(changed(api=["python2"]))) == ["api-python2"]
    assert codes(lint(changed(version="v1.0.0"))) == ["version-format"]
    assert codes(lint(changed(minimumbinaryninjaversion="10601"))) == ["wrong-type"]
    assert codes(lint(changed(pluginmetadataversion=1))) == ["metadata-version"]


def test_messages_explain_and_suggest():
    (issue,) = lint(changed(minimumbinaryninjaversion="10601"))
    assert issue.message == "minimumbinaryninjaversion must be an integer build number, not string (remove the quotes)"
    (issue,) = lint(changed(minimumbinaryninjaversion=10601.0))
    assert "without a decimal point" in issue.message
    (issue,) = lint(changed(type=["Helper"]))
    assert 'did you mean "helper"?' in issue.message
    (issue,) = lint(changed(platforms=["macOS"]))
    assert 'did you mean "Darwin"?' in issue.message
    manifest = without("minimumbinaryninjaversion")
    manifest["minimumbinaryninjaverison"] = 10601
    typo = lint(manifest)
    assert codes(typo) == ["missing-key", "unknown-key"]
    assert 'did you mean "minimumbinaryninjaversion"?' in typo[1].message
    manifest = without("name")
    manifest["Name"] = "Sample Tool"
    case = lint(manifest)
    assert '(found "Name"; keys are case-sensitive)' in case[0].message
    assert 'use "name"' in case[1].message
    (issue,) = lint(changed(dependencies={"Pip": []}))
    assert 'did you mean "pip"?' in issue.message


def test_close_matches_are_suggested_and_long_values_are_not():
    (issue,) = lint(changed(type=["helpr"]))
    assert 'did you mean "helper"?' in issue.message
    (issue,) = lint(changed(type=["h" * 100]))
    assert "did you mean" not in issue.message


def test_many_unknown_keys_are_summarised():
    manifest = valid_manifest()
    manifest.update({f"extra{i}": i for i in range(150)})
    issues = lint(manifest)
    assert len(issues) == 101 and issues[-1].message == "50 more unknown keys were not listed"


def test_issue_cap():
    manifest = changed(type=["bad"] * 256, platforms=["bad"] * 256)
    issues = lint(manifest)
    assert len(issues) == 501 and issues[-1].code == "issues-truncated" and issues[-1].severity == INFO


# ------------------------------------------------------------- LICENSE file


def test_license_file_rules():
    assert codes(lint(valid_manifest(), None)) == ["license-file-missing"]
    assert codes(lint(valid_manifest(), " \n")) == ["license-file-empty"]
    assert codes(lint(valid_manifest(), 42)) == ["license-file-missing"]
    other = license_text(2025, "Somebody Else")
    (issue,) = lint(valid_manifest(), other)
    assert issue.code == "license-mismatch" and issue.field == "license.text"
    assert 'first difference at LICENSE line 3: LICENSE has "Copyright (c) 2025 Somebody Else"' in issue.message


def test_license_comparison_tolerates_newlines_bom_and_trailing_space():
    for variant in (
        LICENSE_TEXT.replace("\n", "\r\n"),
        "\ufeff" + LICENSE_TEXT,
        "\n\n" + LICENSE_TEXT + "\n\n\n",
        LICENSE_TEXT.replace("\n", "   \n"),
        LICENSE_TEXT.encode("utf-8"),
    ):
        assert lint(valid_manifest(), variant) == []


def test_license_whitespace_only_difference_is_a_warning():
    rewrapped = " ".join(LICENSE_TEXT.split())
    (issue,) = lint(valid_manifest(), rewrapped)
    assert issue.code == "license-whitespace" and issue.severity == WARNING


def test_license_length_differences():
    (issue,) = lint(valid_manifest(), LICENSE_TEXT + "\nExtra clause.\n")
    assert issue.code == "license-mismatch" and "LICENSE continues after line 21" in issue.message
    shortened = LICENSE_TEXT.rsplit("\n", 3)[0]
    (issue,) = lint(valid_manifest(), shortened)
    assert "license.text continues after the end of the LICENSE file" in issue.message


@pytest.mark.parametrize(
    ("name", "warns"),
    [
        ("MIT", False),
        ("MIT License", False),
        ("Apache-2.0", True),
        ("GPL-3.0", True),
        ("GPLv3", True),
        ("LGPL-2.1", True),
        ("AGPL-3.0", True),
        ("BSD-3-Clause", True),
        ("ISC", True),
        ("MPL-2.0", True),
        ("Unlicense", True),
        ("Proprietary", False),
        ("0BSD", False),
    ],
)
def test_license_name_must_match_the_text(name, warns):
    manifest = changed(license={"name": name, "text": LICENSE_TEXT})
    warnings = [issue.code for issue in lint(manifest) if issue.severity != INFO]
    assert warnings == (["license-name-mismatch"] if warns else [])


# -------------------------------------------------------------------- README


def test_readme_rules():
    assert codes(lint(valid_manifest(), readme=None)) == ["readme-missing"]
    # Fewer than 100 characters: the Extension Manager shows README.md, which is missing.
    assert codes(lint(changed(longdescription="Long text."), readme=None)) == ["longdescription-short", "readme-missing"]
    assert codes(lint(changed(longdescription=LONG), readme=None)) == ["longdescription-displayed"]
    issues = lint(valid_manifest(), readme="# T\n\n## Usage\n\n![shot](docs/shot.png)\n\n## License\n")
    assert [(issue.code, issue.field, issue.line) for issue in issues] == [("image-relative", "README.md", 5)]
    assert lint(valid_manifest(), readme=b"# T\n") == []
    assert codes(lint(valid_manifest(), readme=5)) == ["readme-missing"]


# ------------------------------------------------------------- running build


def test_running_build_comparison():
    assert codes(lint(valid_manifest(), running_build=8000)) == ["minimum-version-newer"]
    window = changed(minimumbinaryninjaversion=5000, maximumbinaryninjaversion=9000)
    assert codes(lint(window, running_build=10000)) == ["maximum-version-older"]
    assert lint(window, running_build=7000) == []
    assert lint(changed(maximumbinaryninjaversion=0), running_build=20000) == []  # 0 means no maximum
    for ignored in (None, 0, -3, "10601", True, 1.5):
        assert lint(valid_manifest(), running_build=ignored) == []  # type: ignore[arg-type]


# --------------------------------------------------------------- robustness


@pytest.mark.parametrize(
    ("name", "forbidden"),
    [
        ("PlugIn Helper", True),
        ("Plug In Helper", True),
        ("Plug-In Helper", True),
        ("MyPlugin", True),
        ("Plugboard", False),
        ("Spline Tools", False),
    ],
)
def test_the_word_plugin_in_any_spelling(name, forbidden):
    assert ("name-forbidden-word" in [issue.code for issue in name_problems(name)]) is forbidden


def test_name_problems_alone():
    assert name_problems("Sample Tool") == []
    assert [issue.code for issue in name_problems("Binja Plugin Extension")] == ["name-forbidden-word"] * 3
    assert [issue.code for issue in name_problems(None)] == ["wrong-type"]


def test_hostile_python_objects_do_not_crash_the_linter():
    class Weird(dict):
        def get(self, *args):  # type: ignore[override]
            raise RuntimeError("never called")

    cyclic = valid_manifest()
    cyclic["self"] = cyclic
    for manifest in (Weird(valid_manifest()), cyclic, {"name": object()}, {(1, 2): 3}, valid_manifest() | {"x": {1, 2}}):
        assert all(isinstance(issue, Issue) for issue in lint(manifest))


def test_linting_is_deterministic():
    rng = random.Random(7)
    for _ in range(50):
        manifest = mutated_manifest(rng)
        assert lint(manifest) == lint(manifest)


def test_fuzz_lint_never_raises_and_only_emits_known_rules():
    rng = random.Random(42)
    for iteration in range(FUZZ_ITERATIONS):
        manifest = mutated_manifest(rng) if iteration % 2 else random_json(rng)
        license_file = rng.choice([LICENSE_TEXT, None, "", "junk", LICENSE_TEXT.upper(), b"\xff\xfe"])
        readme = rng.choice([VALID_README, None, "", "![x](y.png)", "<img src=//x>", "# \ud800"])
        issues = lint(manifest, license_file, readme, running_build=rng.choice([None, 1, 10601, 99999]))
        assert all(issue.severity in (ERROR, WARNING, INFO) for issue in issues)
