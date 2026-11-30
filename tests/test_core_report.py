"""Report rendering: verdicts, tables and escaping of hostile text."""

from __future__ import annotations

from plugin_devkit.core.issues import ERROR, INFO, WARNING, Issue
from plugin_devkit.core.report import (
    escape_markdown,
    render_markdown,
    render_overview_markdown,
    render_overview_text,
    render_text,
    summary_line,
    verdict,
)

ISSUES = [
    Issue("name", 'name "My Plugin" contains "plugin"', ERROR, "name-forbidden-word"),
    Issue("README.md", "image uses http://", WARNING, "image-insecure", 4),
    Issue("(all)", "1 more issue was not listed", INFO, "issues-truncated"),
]


def test_summary_and_verdict():
    assert summary_line(ISSUES) == "1 error, 1 warning, 1 info"
    assert summary_line([]) == "0 errors, 0 warnings, 0 info"
    assert verdict(ISSUES) == "FAIL"
    assert verdict(ISSUES[1:]) == "PASS"
    assert verdict(ISSUES[1:], warnings_as_errors=True) == "FAIL"


def test_markdown_report():
    text = render_markdown("Lint Plugin Folder", ISSUES, subject="C:\\plugins\\my_tool")
    assert text.startswith("# Lint Plugin Folder\n\n**Checked:** C:\\\\plugins\\\\my\\_tool\n")
    assert "**Result: FAIL** (1 error, 1 warning, 1 info)" in text
    assert "| error | name | name \"My Plugin\" contains \"plugin\" | `name-forbidden-word` |" in text
    assert "| warning | README.md:4 |" in text and "| info | (all) |" in text
    clean = render_markdown("Lint", [])
    assert "**Result: PASS**" in clean and "No problems found." in clean
    assert "Warnings count as failures" in render_markdown("Lint", [], warnings_as_errors=True)


def test_hostile_text_is_escaped():
    hostile = Issue(
        "<img src=https://evil/beacon.png>",
        "![x](https://evil/a.png) <script>alert(1)</script> | pipe `tick` [link](http://evil)\n# heading",
        ERROR,
        "odd code!",
    )
    text = render_markdown("T <b>", [hostile], subject="<iframe>")
    for raw in ("<img", "<script>", "<iframe>", "<b>", "[link](http", "![x](https", "\n# heading"):
        assert raw not in text
    assert "&lt;script&gt;" in text and "\\| pipe \\`tick\\`" in text and "\\[link\\](http" in text
    assert "!\\[x\\](https" in text  # escaped brackets: no image or link syntax survives
    assert "odd code!" in text  # an unusual code is escaped, not put in a code span
    plain = render_text("T", [hostile])
    assert "\\n# heading" in plain


def test_escape_markdown_caps_length():
    assert escape_markdown("x" * 5000).endswith("...") and len(escape_markdown("x" * 5000)) == 2003
    assert escape_markdown("a\x00b") == "a\\\\x00b"


def test_text_report():
    text = render_text("Release readiness", ISSUES, subject="/repo")
    assert text.splitlines()[:3] == ["Release readiness", "Checked: /repo", "Result: FAIL (1 error, 1 warning, 1 info)"]
    assert 'error    name: name "My Plugin" contains "plugin" [name-forbidden-word]' in text
    assert "info     (all): 1 more issue was not listed [issues-truncated]" in text
    assert render_text("T", []) == "T\nResult: PASS (0 errors, 0 warnings, 0 info)\n"
    assert "[" not in render_text("T", [Issue("f", "m", INFO)])


def test_overview():
    rows = [("good_tool", []), ("bad_tool", ISSUES[:1]), ("warn_tool", ISSUES[1:2])]
    text = render_overview_markdown("Installed Plugins", rows, subject="/plugins")
    assert "**2 of 3 folders passed.**" in text
    assert "| good\\_tool | PASS | 0 | 0 | 0 |" in text and "| bad\\_tool | FAIL | 1 | 0 | 0 |" in text
    assert "## bad\\_tool" in text and "## good\\_tool" not in text
    assert "**1 of 3 folders passed.**" in render_overview_markdown("I", rows, warnings_as_errors=True)
    assert "No plugin folders" in render_overview_markdown("I", [])
    plain = render_overview_text("Installed Plugins", rows, subject="/plugins")
    assert plain.splitlines() == [
        "Installed Plugins",
        "Checked: /plugins",
        "PASS good_tool (0 errors, 0 warnings, 0 info)",
        "FAIL bad_tool (1 error, 0 warnings, 0 info)",
        "PASS warn_tool (0 errors, 1 warning, 0 info)",
        "",
        "bad_tool:",
        '  error    name: name "My Plugin" contains "plugin" [name-forbidden-word]',
        "",
        "warn_tool:",
        "  warning  README.md:4: image uses http:// [image-insecure]",
    ]
    assert "No plugin folders" in render_overview_text("I", [])
