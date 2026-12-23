"""README checks for the Extension Manager, which renders README.md when
``longdescription`` is shorter than 100 characters (empty is the usual choice).

Checked: images must use absolute URLs (and should not be animated GIFs or
lazy-loaded), links should use absolute URLs, the first heading must not
contain "Binary Ninja", and there must be a usage section and a license section.
The image and link checks apply only to a README the Extension Manager shows
(``displayed=False`` leaves them out).
"""

from __future__ import annotations

import re

from . import markdown
from .issues import ERROR, WARNING, Issue
from .markdown import MAX_CHARS, Document, Heading, display_issues, find_headings, parse
from .textutil import decode_text
from .values import json_type, quote

__all__ = ["LICENSE_KEYWORDS", "README", "USAGE_KEYWORDS", "check_readme", "has_section"]

README = "README.md"

USAGE_KEYWORDS: tuple[str, ...] = (
    "usage",
    "how to use",
    "getting started",
    "quick start",
    "quickstart",
    "commands",
    "example",
    "examples",
    "tutorial",
    "walkthrough",
)
"""A heading containing one of these words (case-insensitive) is a usage section."""

LICENSE_KEYWORDS: tuple[str, ...] = ("license", "licence", "licensing", "copyright")
"""A heading containing one of these words (case-insensitive) is a license section."""

_BINARY_NINJA = re.compile(r"binary[\s_.\-]*ninja", re.IGNORECASE)
_NON_WORD = re.compile(r"[^\w]+")


def _words(text: str) -> str:
    return " " + " ".join(_NON_WORD.sub(" ", text.casefold()).split()) + " "


def _has_section(headings: list[Heading], keywords: tuple[str, ...]) -> bool:
    wanted = [_words(keyword) for keyword in keywords]
    for heading in headings:
        words = _words(heading.text)
        if any(keyword in words for keyword in wanted):
            return True
    return False


def has_section(document: str | Document, keywords: tuple[str, ...]) -> bool:
    """True if any heading contains one of ``keywords`` as whole words."""
    return _has_section(find_headings(document), keywords)


def check_readme(text: str, *, field: str = README, displayed: bool = True) -> list[Issue]:
    """Check README text; returns issues in a deterministic order.

    With ``displayed=False`` (plugin.json's longdescription is shown instead of
    README.md) only the structure is checked: the headings and the usage and
    license sections. Image and link findings are left out, because the
    Extension Manager never renders that README.
    """
    if isinstance(text, (bytes, bytearray)):
        decoded = decode_text(bytes(text))
        text = decoded.text
    if not isinstance(text, str):
        return [Issue(field, f"README text must be a string, not {json_type(text)}", ERROR, "readme-invalid")]
    text = str.__str__(text)
    if not text.strip():
        return [Issue(field, "README is empty; the Extension Manager would show nothing", ERROR, "readme-empty")]
    issues: list[Issue] = []
    if len(text) > MAX_CHARS:
        issues.append(
            Issue(
                field,
                f"README is longer than {MAX_CHARS} characters; only the first {MAX_CHARS} were checked",
                WARNING,
                "readme-truncated",
            )
        )
    document = parse(text)
    headings, more_headings = markdown._find_headings_capped(document)
    if more_headings:
        issues.append(
            Issue(
                field,
                f"README has more than {markdown.MAX_HEADINGS} headings; headings past that were not checked, so a usage "
                "or license section there was not seen",
                WARNING,
                "readme-truncated",
            )
        )
    if not headings:
        issues.append(Issue(field, "README has no heading; start it with '# <plugin name>'", WARNING, "readme-no-heading"))
    else:
        first = headings[0]
        if _BINARY_NINJA.search(first.text):
            issues.append(
                Issue(
                    field,
                    f"the first heading {quote(first.text)} contains \"Binary Ninja\"; the Extension Manager "
                    "already shows this is a Binary Ninja plugin, so use the plugin name alone",
                    WARNING,
                    "readme-title-binary-ninja",
                    first.line,
                )
            )
    if not _has_section(headings, USAGE_KEYWORDS):
        issues.append(
            Issue(
                field,
                "README has no usage section (a heading such as '## Usage' or '## Getting Started')",
                WARNING,
                "readme-no-usage",
            )
        )
    if not _has_section(headings, LICENSE_KEYWORDS):
        issues.append(Issue(field, "README has no license section (a heading such as '## License')", WARNING, "readme-no-license"))
    if displayed:
        issues.extend(display_issues(document, field))
    return issues
