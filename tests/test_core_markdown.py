"""Markdown scanning: CommonMark known answers, code/comment skipping, URL rules, caps."""

from __future__ import annotations

import random
import time

import pytest
from devkit_helpers import FUZZ_ITERATIONS

from plugin_devkit.core.issues import ERROR, WARNING
from plugin_devkit.core.markdown import (
    MAX_CHARS,
    Image,
    classify_image,
    find_headings,
    find_images,
    first_heading,
    heading_text,
    image_issues,
    parse,
    url_kind,
)


def urls(text: str) -> list[str]:
    return [image.url for image in find_images(text)]


# Known answers: image examples from the CommonMark 0.31.2 specification, section 6.4.
@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ('![foo](/url "title")', ["/url"]),
        ('![foo *bar*]\n\n[foo *bar*]: train.jpg "train & tracks"', ["train.jpg"]),
        ("![foo ![bar](/url)](/url2)", ["/url2"]),
        ("![foo [bar](/url)](/url2)", ["/url2"]),
        ('![foo *bar*][]\n\n[foo *bar*]: train.jpg "train & tracks"', ["train.jpg"]),
        ('![foo *bar*][foobar]\n\n[FOOBAR]: train.jpg "train & tracks"', ["train.jpg"]),
        ("![foo](train.jpg)", ["train.jpg"]),
        ('My ![foo bar](/path/to/train.jpg  "title"   )', ["/path/to/train.jpg"]),
        ("![foo](<url>)", ["url"]),
        ("![](/url)", ["/url"]),
        ("![foo][bar]\n\n[bar]: /url", ["/url"]),
        ("![foo][bar]\n\n[BAR]: /url", ["/url"]),
        ('![foo][]\n\n[foo]: /url "title"', ["/url"]),
        ('![*foo* bar][]\n\n[*foo* bar]: /url "title"', ["/url"]),
        ('![Foo][]\n\n[foo]: /url "title"', ["/url"]),
        ('![foo]\n\n[foo]: /url "title"', ["/url"]),
        ('![*foo* bar]\n\n[*foo* bar]: /url "title"', ["/url"]),
        ('![[foo]]\n\n[[foo]]: /url "title"', []),
        ('![Foo]\n\n[foo]: /url "title"', ["/url"]),
        ('!\\[foo]\n\n[foo]: /url "title"', []),
        ('\\![foo]\n\n[foo]: /url "title"', []),
    ],
)
def test_commonmark_image_examples(markdown, expected):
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
    ],
)
def test_pathological_inputs_finish_quickly(text):
    started = time.perf_counter()
    find_images(text)
    find_headings(text)
    # A generous bound: only a quadratic (or worse) regression takes this long, even on a busy shared CI runner.
    assert time.perf_counter() - started < 30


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
