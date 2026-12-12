"""Markdown block structure (code blocks, containers, HTML blocks), multi-line inlines,
links and the display rules, checked against the rules of the CommonMark 0.31.2
specification. The inputs were written for this test suite; comments name the
specification sections and examples whose rule they exercise."""

from __future__ import annotations

import pytest

from plugin_devkit.core.issues import WARNING
from plugin_devkit.core.markdown import (
    Image,
    Link,
    classify_link,
    display_issues,
    find_headings,
    find_images,
    find_links,
    image_problems,
    link_issues,
    parse,
)


def urls(text: str) -> list[str]:
    return [image.url for image in find_images(text)]


def links(text: str) -> list[str]:
    return [link.url for link in find_links(text)]


# ------------------------------------------------------------ indented code


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        # CommonMark 4.4: four spaces start an indented code block...
        ("    ![a](code.png)", []),
        ("\t![a](tab.png)", []),
        ("para\n\n    ![a](code.png)\n\n![b](after.png)", ["after.png"]),
        # ...which cannot interrupt a paragraph (example 113: a lazy continuation line).
        ("Foo\n    ![a](continuation.png)", ["continuation.png"]),
        # Inside a list item the code starts four columns after the item's content (example 288).
        ("1.  A paragraph\n\n        ![c](code-in-item.png)\n\n    ![p](para-in-item.png)", ["para-in-item.png"]),
        ("- item\n\n      ![c](code.png)\n\n  ![p](para.png)", ["para.png"]),
        # Four spaces after an HTML block line are still HTML (the block runs to a blank line).
        ('<p align="center">\n    <img src="logo.png">\n</p>', ["logo.png"]),
        ('<div>\n\n    ![c](code-after-blank.png)\n</div>', []),
        # Block quotes are containers too.
        (">     ![c](quoted-code.png)\n> ![p](quoted.png)", ["quoted.png"]),
    ],
)
def test_indented_code_blocks(markdown, expected):
    assert urls(markdown) == expected


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        # A fence must be indented by at most three spaces (examples 131-133)...
        ("   ```\n![a](fenced.png)\n```\n![b](after.png)", ["after.png"]),
        ("    ```\n![a](not-fenced.png)", ["not-fenced.png"]),  # an indented code block, not a fence
        ("para\n    ```\n![a](lazy.png)", ["lazy.png"]),  # a paragraph continuation line, not a fence
        # ...relative to its container, and it ends with the container (example 128).
        ("- item\n  ```\n  ![a](fenced.png)\n  ```\n- ![b](next-item.png)", ["next-item.png"]),
        ("- item\n  ```\n  ![a](fenced.png)\n- ![b](item-ends-the-fence.png)", ["item-ends-the-fence.png"]),
        ("> ```\n> ![a](fenced.png)\n\n![b](quote-ends-the-fence.png)", ["quote-ends-the-fence.png"]),
        # A closing fence indented four spaces does not close (example 133).
        ("```\n    ```\n![a](still-fenced.png)", []),
        ("~~~\n![a](x.png)\n   ~~~\n![b](closed.png)", ["closed.png"]),
    ],
)
def test_fences_and_containers(markdown, expected):
    assert urls(markdown) == expected


def test_html_blocks_end_where_commonmark_ends_them():
    # <pre> runs to its closing tag, a comment to -->, other blocks to a blank line.
    assert urls("<pre>\n    ![a](in-pre.png)\n</pre>\n\n    ![b](code.png)") == ["in-pre.png"]
    assert urls("<pre>one line</pre>\n    ![a](continuation.png)") == ["continuation.png"]
    assert urls("<!--\n    ![a](commented.png)\n-->\n![b](after.png)") == ["after.png"]
    assert urls("text\n<span>inline</span>\n    ![a](lazy.png)") == ["lazy.png"]  # type 7 cannot interrupt
    assert urls("text\n<div>\n    ![a](html.png)") == ["html.png"]


# --------------------------------------------------------------- multi-line


def test_inline_images_may_span_lines():
    # CommonMark allows a line ending between "(" and the destination and around the title.
    assert urls("![x](\nshot.png)") == ["shot.png"]
    assert urls("![x](shot.png\n'title')") == ["shot.png"]
    assert urls("![alt\ntext](two-line-alt.png)") == ["two-line-alt.png"]
    assert urls("> ![x](\n> quoted.png)") == ["quoted.png"]
    assert urls("![x](<a\nb.png>)") == []  # a pointy destination cannot contain a line ending
    assert urls("![x](\n\nshot.png)") == []  # a blank line ends the paragraph
    found = find_images("intro\n\n![x](\nshot.png)")
    assert found[0].line == 3 and found[0].alt == "x"


def test_code_spans_may_span_lines():
    assert urls("`code\nspan ![x](no.png)` ![y](yes.png)") == ["yes.png"]
    document = parse("`a\nb` c")
    assert document.code_free[0].strip() == "" and document.code_free[1].strip() == "c"


def test_multi_line_html_headings():
    headings = [(heading.text, heading.line, heading.style) for heading in find_headings("<h2>\nUsage\n</h2>\n\n# Next")]
    assert headings == [("Usage", 1, "html"), ("Next", 5, "atx")]
    assert [heading.text for heading in find_headings('<h1 align="center">\n  <img src="x.png"> Tool\n</h1>')] == ["Tool"]


# --------------------------------------------------------------------- links


def test_links():
    text = "\n".join(
        [
            "[LICENSE](LICENSE) [anchor](#usage) [site](https://example.com)",
            "[![badge](https://img.shields.io/b.svg)](docs/badge.md)",
            "[full][ref] [collapsed][] [shortcut] [missing][nope] [^1] [ ]",
            "",
            "[ref]: docs/ref.md",
            "[collapsed]: https://example.com/c",
            "[shortcut]: ./s.md",
            '<a href="page.html">x</a> <a name="no-href">y</a> <A HREF=\'https://x.org\'>z</A>',
            "`[code](not-a-link.md)`",
            "",
            "    [indented](code.md)",
        ]
    )
    found = find_links(text)
    assert [(link.url, link.line, link.syntax) for link in found] == [
        ("LICENSE", 1, "inline"),
        ("#usage", 1, "inline"),
        ("https://example.com", 1, "inline"),
        ("docs/badge.md", 2, "inline"),
        ("docs/ref.md", 3, "reference"),
        ("https://example.com/c", 3, "reference"),
        ("./s.md", 3, "reference"),
        ("page.html", 8, "html"),
        ("https://x.org", 8, "html"),
    ]
    assert found[3].text == "badge"


def test_classify_link():
    assert classify_link(Link("#usage", 1, "inline"), "README.md") is None
    assert classify_link(Link("", 1, "inline"), "README.md") is None
    assert classify_link(Link("https://x", 1, "inline"), "README.md") is None
    assert classify_link(Link("mailto:me@example.com", 1, "inline"), "README.md") is None
    issue = classify_link(Link("docs/x.md", 4, "inline"), "README.md")
    assert issue is not None and (issue.code, issue.severity, issue.line) == ("link-relative", WARNING, 4)
    assert "a relative URL" in issue.message
    issue = classify_link(Link("C:\\docs\\x.md", 1, "inline"), "README.md")
    assert issue is not None and "a local file" in issue.message
    assert [issue.code for issue in link_issues("[a](//cdn/x)", "README.md")] == ["link-relative"]


# ------------------------------------------------------------- image display


@pytest.mark.parametrize(
    ("url", "syntax", "expected"),
    [
        ("https://example.com/anim.gif", "inline", ["image-gif"]),
        ("https://example.com/anim.GIF?raw=true#x", "inline", ["image-gif"]),
        ("data:image/gif;base64,R0lG", "inline", ["image-gif"]),
        ("http://example.com/anim.gif", "inline", ["image-insecure", "image-gif"]),
        ("docs/anim.gif", "inline", ["image-relative"]),  # the error is enough
        ("https://example.com/lazy.png", "html-lazy", ["image-lazy-only"]),
        ("https://github.com/o/r/tree/main/docs", "inline", ["image-github-page"]),
        ("https://github.com/o/r/raw/main/a.png", "inline", []),  # redirects to the file
        ("https://example.com/a.png", "inline", []),
    ],
)
def test_image_problems(url, syntax, expected):
    assert [issue.code for issue in image_problems(Image(url, 1, syntax), "README.md")] == expected


def test_html_image_sources():
    text = '<object data="diagram.svg"></object>\n<embed src="https://x/e.svg">\n<img data-src="lazy.png">\n<video><source src="clip.mp4"></video>'
    assert [(image.url, image.syntax) for image in find_images(text)] == [
        ("diagram.svg", "html"),
        ("https://x/e.svg", "html"),
        ("lazy.png", "html-lazy"),
        ("clip.mp4", "html"),
    ]


def test_display_issues_are_ordered_by_line():
    issues = display_issues("[a](docs/a.md)\n\n![b](b.png)\n\n[c](c.md)", "README.md")
    assert [(issue.code, issue.line) for issue in issues] == [("link-relative", 1), ("image-relative", 3), ("link-relative", 5)]
