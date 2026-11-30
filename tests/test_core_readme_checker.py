"""README checks: relative images, the first heading, usage and license sections."""

from __future__ import annotations

import random

import pytest
from devkit_helpers import FUZZ_ITERATIONS, VALID_README

from plugin_devkit.core.issues import ERROR, WARNING
from plugin_devkit.core.markdown import MAX_CHARS
from plugin_devkit.core.readme_checker import LICENSE_KEYWORDS, USAGE_KEYWORDS, check_readme, has_section
from plugin_devkit.core.rules import RULES_BY_CODE


def codes(text, **kwargs) -> list[str]:
    issues = check_readme(text, **kwargs)
    for issue in issues:
        assert RULES_BY_CODE[issue.code].severity == issue.severity
    return [issue.code for issue in issues]


def test_valid_readme_passes():
    assert check_readme(VALID_README) == []
    assert check_readme(VALID_README.encode("utf-8")) == []
    assert check_readme(VALID_README.replace("\n", "\r\n")) == []


def test_relative_images_are_caught():
    text = VALID_README + '\n![a](docs/a.png)\n<p><img src="images/b.gif"></p>\n'
    issues = check_readme(text)
    assert [(i.code, i.severity, i.line) for i in issues] == [
        ("image-relative", ERROR, 19),
        ("image-relative", ERROR, 20),
    ]
    assert 'image "docs/a.png" uses a relative URL' in issues[0].message


def test_first_heading_must_not_say_binary_ninja():
    text = VALID_README.replace("# Sample Tool", "# Sample Tool for Binary Ninja")
    issues = check_readme(text)
    assert [(i.code, i.severity, i.line) for i in issues] == [("readme-title-binary-ninja", WARNING, 1)]
    assert codes(VALID_README.replace("# Sample Tool", "Binary-Ninja Helper\n=====")) == ["readme-title-binary-ninja"]
    assert codes(VALID_README.replace("# Sample Tool", '<h1 align="center">BinaryNinja Helper</h1>')) == [
        "readme-title-binary-ninja"
    ]
    # Only the first heading matters.
    assert check_readme(VALID_README + "\n## Binary Ninja versions\n") == []


def test_sections():
    assert codes("# Tool\n\nText.\n\n## License\nMIT\n") == ["readme-no-usage"]
    assert codes("# Tool\n\n## Usage\nRun it.\n") == ["readme-no-license"]
    assert codes("# Tool\n\nText.\n") == ["readme-no-usage", "readme-no-license"]
    assert codes("Just text, no headings.\n") == ["readme-no-heading", "readme-no-usage", "readme-no-license"]
    for heading in ("## How to use", "### Getting Started", "## Quick start", "## Quickstart", "## Commands", "## Examples"):
        assert codes(f"# Tool\n\n{heading}\n\n## Licence\n") == [], heading
    for heading in ("## Copyright", "## Licensing", "## :page_facing_up: License"):
        assert codes(f"# Tool\n\n## Usage\n\n{heading}\n") == [], heading
    # Words, not substrings: "Unlicensed builds" is not "license"; "Misusage" is not "usage".
    assert codes("# Tool\n\n## Misusage\n\n## Unlicensed builds\n") == ["readme-no-usage", "readme-no-license"]
    # Headings inside code blocks do not count.
    assert codes("# Tool\n\n```\n## Usage\n## License\n```\n") == ["readme-no-usage", "readme-no-license"]


def test_has_section_and_keywords():
    assert has_section("# x\n## Usage", USAGE_KEYWORDS)
    assert not has_section("# x\n## Usage", LICENSE_KEYWORDS)


def test_empty_invalid_and_huge_readmes():
    assert codes("") == ["readme-empty"]
    assert codes(" \n\t\n") == ["readme-empty"]
    assert codes(None) == ["readme-invalid"]  # type: ignore[arg-type]
    assert codes(12) == ["readme-invalid"]  # type: ignore[arg-type]
    huge = VALID_README + "x" * MAX_CHARS
    assert codes(huge) == ["readme-truncated"]


def test_custom_field_name():
    (issue,) = check_readme("# T\n## Usage\n## License\n![x](a.png)", field="docs/README.md")
    assert issue.field == "docs/README.md" and issue.location == "docs/README.md:4"


def test_fuzz_check_readme_never_raises():
    rng = random.Random(42)
    pieces = ["# T", "## Usage", "## License", "![a](b.png)", "<img src=x>", "```", "<!--", "-->", "Binary Ninja", "\n", "===", "\ud800"]
    for _ in range(FUZZ_ITERATIONS):
        text = "\n".join(rng.choice(pieces) for _ in range(rng.randrange(0, 15)))
        for issue in check_readme(text):
            assert issue.code in RULES_BY_CODE


@pytest.mark.parametrize("value", [b"\xff\xfe#\x00 \x00T\x00", b"\xef\xbb\xbf# T\n## Usage\n## License\n"])
def test_bytes_are_decoded(value):
    assert "readme-invalid" not in codes(value)
