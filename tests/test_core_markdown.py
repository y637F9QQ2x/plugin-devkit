"""Markdown scanning: known answers for the CommonMark image forms, code/comment skipping,
URL rules, caps."""

from __future__ import annotations

import bisect
import os
import random
import re
import time

import pytest
from devkit_helpers import FUZZ_ITERATIONS, VALID_README, write_plugin

from plugin_devkit.core import markdown
from plugin_devkit.core.issues import ERROR, WARNING
from plugin_devkit.core.markdown import (
    MAX_CHARS,
    Image,
    classify_image,
    find_headings,
    find_images,
    find_links,
    first_heading,
    heading_text,
    image_issues,
    parse,
    url_kind,
)
from plugin_devkit.core.readme_checker import check_readme
from plugin_devkit.core.repo import lint_folder

# The patterns before they were made linear, to prove the replacements match exactly the same.
_OLD_UNDERSCORES = re.compile(r"(?<!\w)_+|_+(?!\w)")
_OLD_DEFINITION = re.compile(
    r" {0,3}\[((?:[^\[\]\\]|\\.){1,999})\]:[ \t]*(?:<([^<>]*)>|(\S+))?"
    r"(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?[ \t]*"
)
_LONG_DEFINITION = "[a]:" + " " * 200_000 + "\f"


def urls(text: str) -> list[str]:
    return [image.url for image in find_images(text)]


# Known answers for the image forms the CommonMark specification defines (inline images, full,
# collapsed and shortcut references, nesting and escapes). The inputs were written for this
# test suite; none is taken from the specification's examples.
@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ('![logo](img/logo.png "The logo")', ["img/logo.png"]),
        ('![a _bold_ name]\n\n[a _bold_ name]: pics/name.png "Caption"', ["pics/name.png"]),
        ("![outer ![inner](in.png) text](out.png)", ["out.png"]),
        ("![outer [link](page.html) text](out.png)", ["out.png"]),
        ('![a _bold_ name][]\n\n[a _bold_ name]: pics/name.png "Caption"', ["pics/name.png"]),
        ("![a _bold_ name][Shot-Ref]\n\n[SHOT-ref]: pics/name.png 'Caption'", ["pics/name.png"]),
        ("![chart](charts/q1.svg)", ["charts/q1.svg"]),
        ('Text ![two words](/static/two.png   "caption"    ) more text', ["/static/two.png"]),
        ("![pointy](<diagram 1.png>)", ["diagram 1.png"]),
        ("![](/blank-alt.png)", ["/blank-alt.png"]),
        ("![icon][ref-1]\n\n[ref-1]: /icons/a.png", ["/icons/a.png"]),
        ("![icon][ref-1]\n\n[REF-1]: /icons/b.png", ["/icons/b.png"]),
        ("![icon][]\n\n[icon]: /icons/c.png (Icon)", ["/icons/c.png"]),
        ('![_em_ icon][]\n\n[_em_ icon]: /icons/d.png "Icon"', ["/icons/d.png"]),
        ("![ICON][]\n\n[icon]: /icons/e.png", ["/icons/e.png"]),
        ("![icon]\n\n[icon]: /icons/f.png 'Icon'", ["/icons/f.png"]),
        ("![_em_ icon]\n\n[_em_ icon]: /icons/g.png", ["/icons/g.png"]),
        ("![[icon]]\n\n[[icon]]: /icons/h.png", []),  # an unescaped bracket cannot be in a label
        ("![Icon]\n\n[ICON]: /icons/i.png", ["/icons/i.png"]),
        ("!\\[icon]\n\n[icon]: /icons/j.png", []),  # an escaped "[" starts no image
        ("\\![icon]\n\n[icon]: /icons/k.png", []),  # an escaped "!" leaves a link, not an image
    ],
)
def test_image_forms_known_answers(markdown, expected):
    assert urls(markdown) == expected


def test_more_inline_forms():
    assert urls("![a](x.png 'single') ![b](y.png (paren)) ![c]( <z w.png> )") == ["x.png", "y.png", "z w.png"]
    assert urls("![a](u(1).png)") == ["u(1).png"]
    assert urls("![a](x.png \"unterminated)") == []
    assert urls("![a](x.png junk)") == []
    assert urls("![a](<x.png>junk)") == []
    assert urls("![a](<x<y.png>)") == []
    assert urls("![a](") == [] and urls("![a]") == [] and urls("![a") == []
    assert urls("![a](unclosed") == []
    assert urls("![a](x.png (title)") == []
    assert urls("![undefined][nope]") == []
    assert urls("[![badge](https://img.shields.io/x.svg)](https://example.com)") == ["https://img.shields.io/x.svg"]
    assert urls('[logo]:\n  https://example.com/logo.png\n\n![logo]') == ["https://example.com/logo.png"]
    assert urls("[first]: one.png\n[first]: two.png\n\n![first]") == ["one.png"]


def test_code_and_comments_are_skipped():
    text = "\n".join(
        [
            "`![inline](code.png)` and ``![double `tick`](code2.png)``",
            "```",
            "![fenced](fence.png)",
            "```",
            "~~~~",
            "![tilde](tilde.png)",
            "~~~",
            "still in the tilde fence ![x](still.png)",
            "~~~~",
            "<!-- ![commented](comment.png) -->",
            "<!--",
            "![multi](multi.png)",
            "-->![after](after.png)",
            "> ```",
            "> ![quoted](quoted-code.png)",
            "> ```",
            "\\`![not code](real.png)\\`",
            "``unmatched ![x](unmatched.png)",
        ]
    )
    assert urls(text) == ["after.png", "real.png", "unmatched.png"]


def test_unclosed_fence_hides_the_rest():
    assert urls("![a](before.png)\n```python\n![b](inside.png)\n") == ["before.png"]
    assert urls("```` x\n```\n![b](inside.png)\n````\n![c](after.png)") == ["after.png"]
    assert urls("``` info `with` backticks\n![b](not-a-fence.png)") == ["not-a-fence.png"]


def test_html_images():
    text = "\n".join(
        [
            '<p align="center"><img src="docs/logo.png" width="200"></p>',
            "<IMG SRC='https://example.com/a.png'>",
            "<img alt=x src=unquoted.png/>",
            '<img data-src="lazy.png" src="https://example.com/b.png">',
            "<img",
            '  src="multi-line.png"',
            ">",
            "<picture>",
            '  <source media="(prefers-color-scheme: dark)" srcset="dark.png 1x, dark@2x.png 2x">',
            '  <source srcset="">',
            "</picture>",
            '<img src="&#104;ttps://example.com/entity.png">',
            "`<img src='code.png'>`",
        ]
    )
    found = find_images(text)
    assert [(image.url, image.line, image.syntax) for image in found] == [
        ("docs/logo.png", 1, "html"),
        ("https://example.com/a.png", 2, "html"),
        ("unquoted.png/", 3, "html"),
        ("https://example.com/b.png", 4, "html"),
        ("multi-line.png", 5, "html"),
        ("dark.png", 9, "html"),
        ("dark@2x.png", 9, "html"),
        ("", 10, "html"),
        ("https://example.com/entity.png", 12, "html"),
    ]


def test_line_numbers_and_syntax():
    found = find_images("intro\n\n![a](a.png)\r\n![b][ref]\r[ref]: b.png")
    assert [(image.url, image.line, image.syntax, image.alt) for image in found] == [
        ("a.png", 3, "inline", "a"),
        ("b.png", 4, "reference", "b"),
    ]


def test_atx_headings():
    text = "\n".join(
        [
            "# Title",
            "#NotAHeading",
            "####### seven",
            "   ### Indented three ###",
            "    # code block",
            "## Closing #not-a-closer",
            "#",
            "## Usage <!-- hidden -->",
            "`# not a heading`",
        ]
    )
    headings = [(h.level, h.text, h.line, h.style) for h in find_headings(text)]
    assert headings == [
        (1, "Title", 1, "atx"),
        (3, "Indented three", 4, "atx"),
        (2, "Closing #not-a-closer", 6, "atx"),
        (1, "", 7, "atx"),
        (2, "Usage", 8, "atx"),
    ]


def test_setext_and_html_headings():
    text = "\n".join(
        [
            "Main Title",
            "==========",
            "",
            "Two line",
            "heading",
            "---",
            "",
            "---",
            "- list item",
            "---",
            '<h2 align="center">HTML <em>Heading</em></h2>',
            "# Title",
            "---",
            "Sub",
            "-",
        ]
    )
    headings = [(h.level, h.text, h.line, h.style) for h in find_headings(text)]
    assert headings == [
        (1, "Main Title", 1, "setext"),
        (2, "Two line heading", 4, "setext"),
        (2, "HTML Heading", 11, "html"),
        (1, "Title", 12, "atx"),
        (2, "Sub", 14, "setext"),
    ]


def test_headings_in_code_and_comments_are_ignored():
    text = "```sh\n# install\n```\n<!--\n# hidden\n-->\n~~~\n# also code\n~~~\n# Real"
    assert first_heading(text) is not None and first_heading(text).text == "Real"
    assert first_heading("no headings here") is None


def test_heading_text_removes_markup():
    raw = "[Link](http://x) and ![img](a.png) `code` **bold** _it_ ~~gone~~ snake_case &amp; <b>tag</b>"
    assert heading_text(raw) == "Link and img code bold it gone snake_case & tag"


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://example.com/a.png", "https"),
        ("HTTPS://EXAMPLE.COM/A.PNG", "https"),
        ("http://example.com/a.png", "http"),
        ("data:image/png;base64,AAAA", "data"),
        ("docs/a.png", "relative"),
        ("./a.png", "relative"),
        ("/abs/a.png", "relative"),
        ("#anchor", "relative"),
        ("//cdn.example.com/a.png", "protocol-relative"),
        ("C:\\images\\a.png", "local"),
        ("c:/images/a.png", "local"),
        ("\\\\server\\share\\a.png", "local"),
        ("file:///tmp/a.png", "local"),
        ("javascript:alert(1)", "other"),
        ("ftp://example.com/a.png", "other"),
        ("   ", "empty"),
    ],
)
def test_url_kind(url, kind):
    assert url_kind(url)[0] == kind


@pytest.mark.parametrize(
    ("url", "code", "severity"),
    [
        ("", "image-empty-url", ERROR),
        ("docs/a.png", "image-relative", ERROR),
        ("//cdn/a.png", "image-relative", ERROR),
        ("C:\\a.png", "image-local-path", ERROR),
        ("javascript:x", "image-unsupported-scheme", ERROR),
        ("http://example.com/a.png", "image-insecure", WARNING),
        ("https://github.com/jane/tool/blob/main/a.png", "image-github-page", WARNING),
    ],
)
def test_classify_image(url, code, severity):
    issue = classify_image(Image(url, 3, "inline"), "README.md")
    assert issue is not None and (issue.code, issue.severity, issue.line, issue.field) == (code, severity, 3, "README.md")


@pytest.mark.parametrize(
    "url",
    [
        "https://raw.githubusercontent.com/jane/tool/main/a.png",
        "https://github.com/jane/tool/blob/main/a.png?raw=true",
        "https://github.com/jane/tool/raw/main/a.png",
        "https://github.com/user-attachments/assets/0f4c6a5b",
        "data:image/png;base64,AAAA",
    ],
)
def test_acceptable_images(url):
    assert classify_image(Image(url, 1, "inline"), "README.md") is None


def test_image_issues_quote_the_url_safely():
    (issue,) = image_issues("![x](<docs/a\u202eb.png>)", "longdescription")
    assert issue.code == "image-relative" and "\\u202e" in issue.message and issue.field == "longdescription"


def test_document_is_truncated_at_the_cap():
    document = parse("x" * (MAX_CHARS + 10))
    assert document.truncated and sum(len(line) for line in document.lines) == MAX_CHARS


@pytest.mark.parametrize(
    "text",
    [
        "![a](" * 40_000,
        "[" * 200_000,
        "![" * 100_000,
        "`" * 200_000,
        "` " * 100_000 + "``",
        "".join("`" * n + "x" for n in range(1, 600)),
        "<!--" * 50_000,
        "<img " * 40_000,
        "<h1>" * 50_000,
        "![x](" + " " * 200_000 + "y",
        "\n".join(["Para", "==="] * 20_000),
        "![a](<" + "x" * 200_000,
        '![a](b "' * 30_000,
        "\\" * 200_000,
        "\n" * 200_000,
        "# " + "#" * 200_000,
        "- - " * 50_000 + "x",
        "# a" + "_" * 200_000 + "a",
        "a" + "_" * 200_000 + "a\n===",
        ("[a" + "_" * 900 + "a](https://x) ") * 1000,
        _LONG_DEFINITION,
        "[a]:" + "\t" * 200_000 + "\u3000",
        "<h1>" * 250_000,
        "<H2 " + "a" * 500 + ">" * 200_000,
        "![" * 250_000 + "]" * 250_000,
        "[" * 500_000 + "]" * 500_000,
    ],
)
def test_pathological_inputs_finish_quickly(text):
    started = time.perf_counter()
    find_images(text)
    find_headings(text)
    find_links(text)
    if os.environ.get("PLUGIN_DEVKIT_PERF"):  # wall-clock bounds are opt-in: shared CI runners vary
        assert time.perf_counter() - started < 30


def test_long_underscore_heading_is_checked_quickly():
    text = "# a" + "_" * 200_000 + "a"
    started = time.perf_counter()
    issues = check_readme(text)
    if os.environ.get("PLUGIN_DEVKIT_PERF"):  # wall-clock bounds are opt-in: shared CI runners vary
        assert time.perf_counter() - started < 30
    assert "readme-no-usage" in {issue.code for issue in issues}
    assert find_headings(text)[0].text == "a" + "_" * 200_000 + "a"


def test_long_blank_reference_definition_is_linted_quickly(tmp_path):
    readme = VALID_README + "\n" + _LONG_DEFINITION + "\n"
    root = write_plugin(str(tmp_path / "plugin"), readme=readme)
    started = time.perf_counter()
    links = find_links(readme)
    issues = lint_folder(root)
    if os.environ.get("PLUGIN_DEVKIT_PERF"):  # wall-clock bounds are opt-in: shared CI runners vary
        assert time.perf_counter() - started < 30
    assert [link.url for link in links] == ["https://github.com/jane/sample-tool/blob/main/LICENSE"]
    assert isinstance(issues, list)


def test_heading_text_underscores_match_the_previous_pattern(monkeypatch):
    rng = random.Random(1092)
    alphabet = "_a1 .\u00e9\t-*`"
    samples = []
    for _ in range(FUZZ_ITERATIONS):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 40)))
        samples.append(text)
        assert markdown._UNDERSCORES.sub("", text) == _OLD_UNDERSCORES.sub("", text), text
    new = [heading_text(text) for text in samples]
    monkeypatch.setattr(markdown, "_UNDERSCORES", _OLD_UNDERSCORES)
    assert new == [heading_text(text) for text in samples]


def test_definition_pattern_matches_the_previous_pattern():
    rng = random.Random(1075)
    pieces = [" ", "\t", " ", "\t", "<u>", "<a b>", "<", ">", "url", "x", '"t"', "'t'", "(t)", '"', "'", "(", ")",
              "\f", "\u3000", "\u00a0", "]:", "[", "\\]", "a"]
    heads = ["[a]:", " [a]:", "   [b c]:", "    [a]:", "[a\\]b]:", "[]:", "[a]", "x[a]:"]
    for _ in range(FUZZ_ITERATIONS):
        line = rng.choice(heads) + "".join(rng.choice(pieces) for _ in range(rng.randrange(0, 10)))
        old = _OLD_DEFINITION.fullmatch(line)
        new = markdown._DEFINITION.fullmatch(line)
        assert (old is None) == (new is None), repr(line)
        if old is not None:
            assert old.groups() == new.groups(), repr(line)


def test_windowed_html_heading_scan_matches_one_finditer_over_the_document():
    old = re.compile(r"<h([1-6])(?:\s[^<>]{0,500})?>([\s\S]{0,300}?)</h\1\s*>", re.IGNORECASE)
    rng = random.Random(8128)
    pieces = ["<h1>", "<H2 class='x'>", "</h1>", "</H2 >", "</h2\n>", "<h3>", "</h3>", "<h7>", "text", " ", "\n",
              "<", ">", "x" * 120, "`<h1>code</h1>`", "<!-- <h1>c</h1> -->", "\n```\n<h1>f</h1>\n```\n"]
    compared = 0
    for _ in range(FUZZ_ITERATIONS):
        text = "".join(rng.choice(pieces) for _ in range(rng.randrange(0, 30)))
        document = parse(text)
        joined, starts = markdown._joined(document, document.code_free)
        expected = [
            (int(match.group(1)), heading_text(match.group(2)), bisect.bisect_right(starts, match.start()))
            for match in old.finditer(joined)
        ]
        found = [(h.level, h.text, h.line) for h in find_headings(document) if h.style == "html"]
        assert found == expected, repr(text)
        compared += len(expected)
    assert compared > FUZZ_ITERATIONS // 10  # the inputs really contain headings


def test_html_headings_with_spaced_or_multiline_markup():
    text = 'intro\n\n<h2>Title</h2   >\n\n<H3 class="x">A\nB</h3>'
    assert [(h.level, h.text, h.line, h.style) for h in find_headings(text)] == [
        (2, "Title", 3, "html"),
        (3, "A B", 5, "html"),
    ]


def test_long_alt_text_and_collapsed_references():
    (image,) = find_images("![" + "a" * 5000 + "](https://example.com/y.png)")
    assert (image.url, image.syntax, image.alt) == ("https://example.com/y.png", "inline", "a" * 5000)
    (link,) = find_links("[x][]\n\n[x]: https://example.com/x")
    assert (link.url, link.line, link.syntax, link.text) == ("https://example.com/x", 1, "reference", "x")
    (image,) = find_images("![x][]\n\n[x]: https://example.com/x.png")
    assert (image.url, image.line, image.syntax, image.alt) == ("https://example.com/x.png", 1, "reference", "x")


def test_fuzz_scanning_never_raises():
    rng = random.Random(42)
    alphabet = "![]()<>`~#=-*_ \n\\\"'abc:/.hsrcimg"
    snippets = ["![a](b.png)", "<img src=x>", "```", "<!--", "-->", "# H", "\n===\n", "[r]: u.png", "![r]"]
    for _ in range(FUZZ_ITERATIONS):
        parts = []
        for _ in range(rng.randrange(1, 12)):
            if rng.random() < 0.5:
                parts.append(rng.choice(snippets))
            else:
                parts.append("".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 12))))
        text = "".join(parts)
        for image in find_images(text):
            assert isinstance(image.url, str) and image.line >= 1
            classify_image(image, "README.md")
        for heading in find_headings(text):
            assert 1 <= heading.level <= 6 and heading.line >= 1


def test_image_and_link_caps_are_independent_and_reported(monkeypatch):
    monkeypatch.setattr(markdown, "MAX_LINKS", 5)
    text = "# T\n\n" + "<a href='https://example.com/x'>x</a>\n" * 10 + "<img src=\"docs/shot.png\">\n"
    assert [image.url for image in find_images(text)] == ["docs/shot.png"]  # a full link list does not stop it
    assert len(find_links(text)) == 5
    issues = check_readme(text)
    assert "image-relative" in {issue.code for issue in issues}
    (truncated,) = [issue for issue in issues if issue.code == "list-too-long"]
    assert truncated.severity == WARNING and "more than 5 links" in truncated.message
    monkeypatch.setattr(markdown, "MAX_LINKS", 10)
    assert "list-too-long" not in {issue.code for issue in check_readme(text)}  # exactly at the cap: complete
    monkeypatch.setattr(markdown, "MAX_IMAGES", 2)
    images = "# T\n\n![a](https://x/a.png) ![b](https://x/b.png)\n<img src='https://x/c.png'>\n"
    assert len(find_images(images)) == 2
    (truncated,) = [issue for issue in check_readme(images) if issue.code == "list-too-long"]
    assert "more than 2 images" in truncated.message
