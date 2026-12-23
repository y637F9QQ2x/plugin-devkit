"""Just enough CommonMark (plus the HTML GitHub READMEs use) to find headings, images and links.

Block structure is tracked the way a renderer does it, as far as it matters for
finding images: fenced code blocks (opened and closed at most three columns
into their container), indented code blocks (four columns, which cannot
interrupt a paragraph or an HTML block), block quotes and list items as
containers, HTML blocks and HTML comments. Inline code spans, images and links
are scanned over whole paragraphs, so they may span lines. Every scan runs in
(near) linear time and is capped, so an adversarial README cannot stall a
check; bracket and parenthesis matching uses precomputed tables instead of
rescanning.

Known simplifications (documented, deterministic): link labels and reference
definitions are recognised within one line; list items and block quotes are
tracked as one stack per line (a block quote inside a list item resets the
list); Markdown inside HTML blocks is scanned as well.
"""

from __future__ import annotations

import bisect
import html
import re
from dataclasses import dataclass

from .issues import ERROR, WARNING, Issue
from .textutil import split_lines
from .values import show

__all__ = [
    "Document",
    "Heading",
    "Image",
    "Link",
    "MAX_CHARS",
    "classify_image",
    "classify_link",
    "display_issues",
    "find_headings",
    "find_images",
    "find_links",
    "first_heading",
    "heading_text",
    "image_issues",
    "image_problems",
    "link_issues",
    "parse",
    "url_kind",
]

MAX_CHARS = 1_000_000
MAX_LABEL = 999  # CommonMark: a link label has at most 999 characters
MAX_IMAGES = 10_000
MAX_LINKS = 10_000
MAX_HEADINGS = 10_000
MAX_DEFINITIONS = 10_000
MAX_SETEXT_LINES = 50
MAX_LIST_DEPTH = 32

ASCII_PUNCTUATION = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")

_INTERESTING = re.compile(r"[\\`<]")
_FENCE = re.compile(r"`{3,}|~{3,}")
_ATX_OPEN = re.compile(r"(#{1,6})(?=[ \t]|$)")
_ATX_CLOSE = re.compile(r"(?:^|[ \t])#+$")
_SETEXT = re.compile(r" {0,3}(=+|-+)[ \t]*")
_LIST_ITEM = re.compile(r"(?:[-+*]|[0-9]{1,9}[.)])(?=[ \t]|$)")
_THEMATIC = re.compile(r"(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,}")
_HTML_START = re.compile(r"<(?:[A-Za-z][A-Za-z0-9\-]*|/[A-Za-z]|!|\?)")
# Every part of _HTML_HEADING is bounded, so a match is at most 2+1+501+1+300+4+64+1 = 874 characters
# long. find_headings matches it only at _HTML_HEADING_START candidates, each within a window of
# _HTML_HEADING_SPAN characters, so no single regex call scans the whole document.
_HTML_HEADING = re.compile(r"<h([1-6])(?:\s[^<>]{0,500})?>([\s\S]{0,300}?)</h\1\s{0,64}>", re.IGNORECASE)
_HTML_HEADING_START = re.compile(r"<h[1-6]", re.IGNORECASE)
_HTML_HEADING_SPAN = 1024  # at least the longest possible _HTML_HEADING match
_HTML_TAG = re.compile(r"<(img|source|object|embed|a)\b([^<>]{0,4096})>", re.IGNORECASE)
_HTML_URL_ATTR = re.compile(
    r"""(?:^|[\s/])(data-src|srcset|src|href|data)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""", re.IGNORECASE
)
# Target and title, a title alone (after at least one blank), or neither. The alternatives do not
# compete for the same run of blanks, so a long run followed by a non-blank character stays linear.
_DEFINITION = re.compile(
    r" {0,3}\[((?:[^\[\]\\]|\\.){1,999})\]:"
    r"(?:[ \t]*(?:<([^<>]*)>|(\S+))(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?"
    r"|[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?[ \t]*"
)
_DEFINITION_TARGET = re.compile(r"[ \t]*(?:<([^<>]*)>|(\S+))(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?[ \t]*")
_SPECIALS = re.compile(r"[\[\]()<>\"']")
_BACKSLASHES = re.compile(r"\\+")
_WHITESPACE = re.compile(r"[ \t\n]")
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]{0,31}):")
_GITHUB_PAGE = re.compile(r"https://github\.com/[^/?#\s]+/[^/?#\s]+/(?:blob|tree)/", re.IGNORECASE)
_RAW_QUERY = re.compile(r"[?&]raw=(?:true|1)(?:[&#]|$)", re.IGNORECASE)
_GIF_PATH = re.compile(r"\.gif$", re.IGNORECASE)
_GIF_DATA = re.compile(r"data:image/gif[;,]", re.IGNORECASE)
_MD_IMAGE = re.compile(r"!\[([^\[\]]{0,999})\]\([^()]{0,2048}\)")
_MD_LINK = re.compile(r"\[([^\[\]]{0,999})\](?:\([^()]{0,2048}\)|\[[^\[\]]{0,999}\])")
_TAGS = re.compile(r"<[^<>]{0,500}>")
_MARKUP = re.compile(r"[*`~]+")
# The second alternative may start only at the first underscore of a run, so a long run costs O(run)
# instead of backtracking from every underscore inside it; the matches are the same.
_UNDERSCORES = re.compile(r"(?<!\w)_+|(?<!_)_+(?!\w)")
_HTML_BLOCK_TAGS = frozenset(
    "address article aside base basefont blockquote body caption center col colgroup dd details dialog dir div "
    "dl dt fieldset figcaption figure footer form frame frameset h1 h2 h3 h4 h5 h6 head header hr html iframe "
    "legend li link main menu menuitem nav noframes ol optgroup option p param search section summary table "
    "tbody td tfoot th thead title tr track ul pre script style textarea".split()
)


@dataclass(frozen=True)
class Heading:
    """A heading: ``text`` has inline markup removed and whitespace collapsed."""

    level: int
    text: str
    line: int
    style: str  # "atx", "setext" or "html"


@dataclass(frozen=True)
class Image:
    """An image reference and the URL a renderer would load."""

    url: str
    line: int
    syntax: str  # "inline", "reference", "html" or "html-lazy" (an <img> with data-src but no src)
    alt: str = ""


@dataclass(frozen=True)
class Link:
    """A (non-image) link and its destination."""

    url: str
    line: int
    syntax: str  # "inline", "reference" or "html"
    text: str = ""


@dataclass(frozen=True)
class Document:
    """Lines of a Markdown document prepared for scanning.

    ``text_lines`` is ``None`` for lines inside fenced or indented code blocks
    and has HTML comments blanked out; ``code_free`` additionally blanks inline
    code spans. Blanking replaces characters with spaces, so columns are
    preserved. ``blocks`` lists ``(first, last + 1)`` line index ranges of the
    paragraph-like runs that inline content (code spans, images, links) may
    span; ``prefixes`` holds, per line, the length of its block quote prefix.
    """

    lines: tuple[str, ...]
    text_lines: tuple[str | None, ...]
    code_free: tuple[str | None, ...]
    truncated: bool
    blocks: tuple[tuple[int, int], ...] = ()
    prefixes: tuple[int, ...] = ()


# ----------------------------------------------------------------- preparation


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    """Replace the characters of ``spans`` with spaces, keeping line breaks."""
    if not spans:
        return text
    parts = []
    last = 0
    for start, end in spans:
        parts.append(text[last:start])
        chunk = text[start:end]
        parts.append(" " * len(chunk) if "\n" not in chunk else re.sub(r"[^\n]", " ", chunk))
        last = end
    parts.append(text[last:])
    return "".join(parts)


_BACKTICK_RUN = re.compile(r"`+")


def _backtick_runs(text: str) -> dict[int, list[int]]:
    """Start offsets of every maximal backtick run in ``text``, grouped by run length."""
    runs: dict[int, list[int]] = {}
    for match in _BACKTICK_RUN.finditer(text):
        runs.setdefault(match.end() - match.start(), []).append(match.start())
    return runs


def _closing_backticks(runs: dict[int, list[int]], start: int, run: int) -> int:
    """Start of the next run of exactly ``run`` backticks at or after ``start``, or -1.

    ``runs`` comes from :func:`_backtick_runs`; a binary search keeps a text with
    many distinct run lengths linear-logarithmic instead of quadratic."""
    starts = runs.get(run)
    if not starts:
        return -1
    position = bisect.bisect_left(starts, start)
    return starts[position] if position < len(starts) else -1


def _mask_text(text: str, in_comment: bool) -> tuple[str, str, bool]:
    """Blank HTML comments (both results) and code spans (second result) of a run of lines."""
    length = len(text)
    comments: list[tuple[int, int]] = []
    code: list[tuple[int, int]] = []
    index = 0
    if in_comment:
        end = text.find("-->")
        if end < 0:
            blank = _blank(text, [(0, length)])
            return blank, blank, True
        comments.append((0, end + 3))
        index = end + 3
        in_comment = False
    # Backtick runs that found no partner: later runs of the same length cannot either.
    unmatched: set[int] = set()
    runs: dict[int, list[int]] | None = None
    while index < length:
        match = _INTERESTING.search(text, index)
        if match is None:
            break
        index = match.start()
        char = text[index]
        if char == "\\":
            index += 2
        elif char == "`":
            run_end = index
            while run_end < length and text[run_end] == "`":
                run_end += 1
            run = run_end - index
            if run in unmatched:
                close = -1
            else:
                if runs is None:
                    runs = _backtick_runs(text)
                close = _closing_backticks(runs, run_end, run)
            if close < 0:
                unmatched.add(run)
                index = run_end
            else:
                code.append((index, close + run))
                index = close + run
        elif text.startswith("<!--", index):
            end = text.find("-->", index + 2)
            if end < 0:
                comments.append((index, length))
                in_comment = True
                break
            comments.append((index, end + 3))
            index = end + 3
        else:
            index += 1
    without_comments = _blank(text, comments)
    return without_comments, _blank(without_comments, code), in_comment


def _mask_line(line: str, in_comment: bool) -> tuple[str, str, bool]:
    """Single-line masking (used while classifying lines)."""
    return _mask_text(line, in_comment)


def _quote_prefix(line: str, max_depth: int = MAX_LIST_DEPTH) -> tuple[int, int, int]:
    """``(depth, index, column)`` after up to ``max_depth`` block quote markers."""
    index = 0
    column = 0
    depth = 0
    length = len(line)
    while depth < max_depth:
        probe = index
        spaces = 0
        while probe < length and line[probe] == " " and spaces < 3:
            probe += 1
            spaces += 1
        if probe >= length or line[probe] != ">":
            break
        depth += 1
        probe += 1
        column += spaces + 1
        if probe < length and line[probe] in " \t":
            column = column + 1 if line[probe] == " " else (column // 4 + 1) * 4
            probe += 1
        index = probe
    return depth, index, column


def _indent(line: str, index: int, column: int) -> tuple[int, int]:
    """``(index, column)`` of the first non-blank character at or after ``index``."""
    length = len(line)
    while index < length and line[index] in " \t":
        column = column + 1 if line[index] == " " else (column // 4 + 1) * 4
        index += 1
    return index, column


def _opening_fence(text: str) -> tuple[str, int] | None:
    match = _FENCE.match(text)
    if match is None:
        return None
    marker = match.group()
    if marker[0] == "`" and "`" in text[match.end() :]:
        return None  # a backtick fence's info string cannot contain backticks
    return marker[0], len(marker)


def _closes_fence(text: str, fence: tuple[str, int]) -> bool:
    match = _FENCE.match(text)
    if match is None:
        return False
    marker = match.group()
    return marker[0] == fence[0] and len(marker) >= fence[1] and not text[match.end() :].strip(" \t")


def _list_content_column(text: str, index: int, column: int) -> int | None:
    """The content column of a list item that starts at ``text[index]``, if one does."""
    match = _LIST_ITEM.match(text, index)
    if match is None or _THEMATIC.fullmatch(text[index:].rstrip()):
        return None
    marker_end = column + (match.end() - match.start())
    after, after_column = _indent(text, match.end(), marker_end)
    if after >= len(text):
        return marker_end + 1
    spaces = after_column - marker_end
    return marker_end + 1 if spaces > 4 else after_column


def _html_block_start(rest: str, interrupts_paragraph: bool) -> str | None:
    """How an HTML block starting with ``rest`` ends: ``"blank"`` (a blank line), a
    closing tag such as ``"</pre>"``, or ``None`` when no HTML block starts here.
    Comments are tracked separately; ``<?`` and ``<!`` blocks are treated as one line."""
    if rest.startswith(("<!--", "<?", "<!")):
        return None
    match = _HTML_START.match(rest)
    if match is None:
        return None
    name = re.match(r"</?([A-Za-z][A-Za-z0-9\-]*)", rest)
    tag = name.group(1).lower() if name is not None else ""
    if tag in ("pre", "script", "style", "textarea") and not rest.startswith("</"):
        closing = f"</{tag}>"
        return None if closing in rest.lower() else closing
    if interrupts_paragraph and tag not in _HTML_BLOCK_TAGS:
        return None
    return "blank"


class _Classifier:
    """Assigns every line to code (``None``) or text, and groups text lines into runs."""

    def __init__(self) -> None:
        self.fence: tuple[str, int, int, int] | None = None  # (char, length, quote depth, list column)
        self.paragraph = False
        self.html_block: str | None = None  # how the current HTML block ends
        self.lists: list[int] = []
        self.depth = 0
        self.in_comment = False

    def _text(self, line: str, kind: str, index: int) -> tuple[str, int]:
        self.in_comment = _mask_line(line, False)[2]
        return kind, index

    def classify(self, line: str) -> tuple[str, int]:
        """``(kind, prefix length)``; kind is code, blank, text (continues a run),
        start (starts a run) or heading (a run of its own)."""
        if self.fence is not None:
            char, size, fence_depth, base = self.fence
            depth, index, column = _quote_prefix(line, fence_depth)
            first, first_column = _indent(line, index, column)
            blank = first >= len(line)
            if depth < fence_depth or (not blank and base and first_column < base):
                self.fence = None  # the container ended, and the fence with it
            else:
                if not blank and first_column - base <= 3 and _closes_fence(line[first:], (char, size)):
                    self.fence = None
                return "code", index
        depth, index, column = _quote_prefix(line)
        first, first_column = _indent(line, index, column)
        rest = line[first:]
        if self.in_comment:
            self.in_comment = _mask_line(line, True)[2]
            return "text", index
        if not rest:
            self.paragraph = False
            if self.html_block == "blank":
                self.html_block = None
            return "blank", index
        if self.paragraph:
            relative = first_column - (self.lists[-1] if self.lists else 0)
            if depth <= self.depth and not self._starts_block(rest, relative):
                return self._text(line, "text", index)  # a continuation line (lazy, at any indentation)
            self.paragraph = False
        if depth != self.depth:
            self.lists = []
            self.html_block = None
            self.depth = depth
        while self.lists and first_column < self.lists[-1]:
            self.lists.pop()
        relative = first_column - (self.lists[-1] if self.lists else 0)
        if self.html_block is not None:
            if self.html_block != "blank" and self.html_block in line.lower():
                self.html_block = None
            return self._text(line, "text", index)  # an HTML block runs until its end condition
        if relative >= 4:
            return "code", index
        content = _list_content_column(line, first, first_column)
        if content is not None:
            if len(self.lists) < MAX_LIST_DEPTH:
                self.lists.append(content)
            marker = _LIST_ITEM.match(line, first)
            after, _ = _indent(line, marker.end() if marker is not None else first, 0)
            rest = line[after:]
            if not rest:
                return "start", index
        opening = _opening_fence(rest)
        if opening is not None:
            self.fence = (opening[0], opening[1], depth, self.lists[-1] if self.lists else 0)
            return "code", index
        if _atx(rest) is not None or _THEMATIC.fullmatch(rest.rstrip()):
            return self._text(line, "heading", index)
        ending = _html_block_start(rest, False)
        if ending is not None:
            self.html_block = ending
            return self._text(line, "start", index)
        self.paragraph = True
        return self._text(line, "start", index)

    @staticmethod
    def _starts_block(rest: str, relative: int) -> bool:
        """Whether a line can interrupt a paragraph."""
        if relative > 3:
            return False
        if _atx(rest) is not None or _opening_fence(rest) is not None or _THEMATIC.fullmatch(rest.rstrip()):
            return True
        if _list_content_column(rest, 0, 0) is not None and rest.strip() not in ("-", "*", "+"):
            return True
        return _html_block_start(rest, True) is not None or rest.startswith("<!--")


def parse(text: str) -> Document:
    """Prepare ``text`` (truncated to :data:`MAX_CHARS`) for scanning."""
    source = str.__str__(text)
    truncated = len(source) > MAX_CHARS
    lines = split_lines(source[:MAX_CHARS])
    classifier = _Classifier()
    kinds: list[str] = []
    prefixes: list[int] = []
    for line in lines:
        kind, prefix = classifier.classify(line)
        kinds.append(kind)
        prefixes.append(prefix)
    blocks: list[tuple[int, int]] = []
    start: int | None = None
    for index, kind in enumerate(kinds):
        if kind in ("code", "blank") or kind in ("start", "heading"):
            if start is not None:
                blocks.append((start, index))
                start = None
        if kind in ("text", "start"):
            if start is None:
                start = index
        elif kind == "heading":
            blocks.append((index, index + 1))
    if start is not None:
        blocks.append((start, len(kinds)))
    text_lines: list[str | None] = [None] * len(lines)
    code_free: list[str | None] = [None] * len(lines)
    in_comment = False
    position = 0
    for first, end in blocks:
        for index in range(position, first):
            if kinds[index] == "blank":
                text_lines[index] = code_free[index] = lines[index]
                if in_comment and "-->" in lines[index]:
                    in_comment = False
        joined = "\n".join(lines[first:end])
        without_comments, without_code, in_comment = _mask_text(joined, in_comment)
        text_lines[first:end] = without_comments.split("\n")
        code_free[first:end] = without_code.split("\n")
        position = end
    for index in range(position, len(lines)):
        if kinds[index] == "blank":
            text_lines[index] = code_free[index] = lines[index]
    return Document(tuple(lines), tuple(text_lines), tuple(code_free), truncated, tuple(blocks), tuple(prefixes))


def _document(source: str | Document) -> Document:
    return source if isinstance(source, Document) else parse(source)


def _joined(document: Document, lines: tuple[str | None, ...]) -> tuple[str, list[int]]:
    """The whole document as one string (code lines empty) and each line's start offset."""
    parts = [line if line is not None else "" for line in lines]
    starts = [0]
    for part in parts[:-1]:
        starts.append(starts[-1] + len(part) + 1)
    return "\n".join(parts), starts


# -------------------------------------------------------------------- headings


def heading_text(raw: str) -> str:
    """Heading content without inline markup (images keep their alt text)."""
    text = _MD_IMAGE.sub(lambda match: match.group(1), raw)
    text = _MD_LINK.sub(lambda match: match.group(1), text)
    text = _TAGS.sub(" ", text)
    text = _MARKUP.sub("", text)
    text = _UNDERSCORES.sub("", text)
    text = html.unescape(text)
    return " ".join(text.split())


def _atx(line: str) -> tuple[int, str] | None:
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3:
        return None
    match = _ATX_OPEN.match(stripped)
    if match is None:
        return None
    content = stripped[match.end() :].strip(" \t")
    closing = _ATX_CLOSE.search(content)
    if closing is not None:
        content = content[: closing.start()].rstrip(" \t")
    return len(match.group(1)), content


def _strip_prefix(line: str | None, prefix: int) -> str | None:
    return None if line is None else line[prefix:]


def _is_paragraph_line(line: str | None) -> bool:
    if line is None or not line.strip():
        return False
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) >= 4:
        return False
    if _atx(line) is not None or stripped[:1] in (">", "<"):
        return False
    if _LIST_ITEM.match(stripped) or _THEMATIC.fullmatch(stripped.rstrip()):
        return False
    return True


def find_headings(source: str | Document) -> list[Heading]:
    """Every ATX (``# x``), setext (underlined) and HTML (``<h1>``, may span lines) heading."""
    return _collect_headings(_document(source), MAX_HEADINGS)[:MAX_HEADINGS]


def _find_headings_capped(source: str | Document) -> tuple[list[Heading], bool]:
    """:func:`find_headings` plus whether a heading past :data:`MAX_HEADINGS` was left out."""
    document = _document(source)
    headings = find_headings(document)
    more = len(headings) >= MAX_HEADINGS and len(_collect_headings(document, MAX_HEADINGS + 1)) > MAX_HEADINGS
    return headings, more


def _collect_headings(document: Document, limit: int) -> list[Heading]:
    """Up to ``limit`` headings, sorted by line."""
    headings: list[Heading] = []
    used: set[int] = set()
    prefixes = document.prefixes or (0,) * len(document.lines)
    code_free = [_strip_prefix(line, prefixes[index]) for index, line in enumerate(document.code_free)]
    text_lines = [_strip_prefix(line, prefixes[index]) for index, line in enumerate(document.text_lines)]
    for index, line in enumerate(code_free):
        if len(headings) >= limit:
            break
        full = text_lines[index]
        if line is None or full is None:
            continue
        if _atx(line) is not None:
            parsed = _atx(full)
            if parsed is not None:
                used.add(index)
                headings.append(Heading(parsed[0], heading_text(parsed[1]), index + 1, "atx"))
                continue
        underline = _SETEXT.fullmatch(line)
        if underline is not None and index > 0 and index - 1 not in used:
            first = index - 1
            while (
                first - 1 >= 0
                and index - first < MAX_SETEXT_LINES
                and first - 1 not in used
                and _is_paragraph_line(code_free[first - 1])
            ):
                first -= 1
            if _is_paragraph_line(code_free[index - 1]):
                content = " ".join((text_lines[i] or "").strip() for i in range(first, index))
                level = 1 if underline.group(1)[0] == "=" else 2
                used.update(range(first, index + 1))
                headings.append(Heading(level, heading_text(content), first + 1, "setext"))
                continue
    joined, starts = _joined(document, document.code_free)
    if "<" in joined:
        position = 0
        for candidate in _HTML_HEADING_START.finditer(joined):
            if len(headings) >= limit:
                break
            start = candidate.start()
            if start < position:
                continue  # inside the previous heading, as finditer would skip it
            match = _HTML_HEADING.match(joined, start, start + _HTML_HEADING_SPAN)
            if match is None:
                continue
            position = match.end()
            number = bisect.bisect_right(starts, match.start())
            headings.append(Heading(int(match.group(1)), heading_text(match.group(2)), number, "html"))
    headings.sort(key=lambda heading: heading.line)
    return headings


def first_heading(source: str | Document) -> Heading | None:
    headings = find_headings(source)
    return headings[0] if headings else None


# ------------------------------------------------------------- images, links


def _label_key(label: str) -> str:
    return " ".join(label.split()).casefold()


def _definitions(document: Document) -> tuple[dict[str, str], set[int]]:
    """Link reference definitions (``[label]: url "title"``; the first one wins) and their lines."""
    definitions, used_lines, _more = _definitions_capped(document)
    return definitions, used_lines


def _definitions_capped(document: Document) -> tuple[dict[str, str], set[int], bool]:
    """:func:`_definitions` plus whether a definition with a new label past :data:`MAX_DEFINITIONS` was left out."""
    definitions: dict[str, str] = {}
    used_lines: set[int] = set()
    lines = document.text_lines
    prefixes = document.prefixes or (0,) * len(lines)
    for index, raw in enumerate(lines):
        full = len(definitions) >= MAX_DEFINITIONS
        if raw is None or "]:" not in raw:
            continue
        line = raw[prefixes[index] :]
        match = _DEFINITION.fullmatch(line)
        if match is None:
            continue
        target = match.group(2) if match.group(2) is not None else match.group(3)
        if target is None and index + 1 < len(lines) and lines[index + 1] is not None:
            follow = _DEFINITION_TARGET.fullmatch((lines[index + 1] or "")[prefixes[index + 1] :])
            if follow is not None:
                target = follow.group(1) if follow.group(1) is not None else follow.group(2)
                if not full:
                    used_lines.add(index + 1)
        key = _label_key(match.group(1))
        if target is not None and key:
            if full:
                if key not in definitions:
                    return definitions, used_lines, True  # this one and any later ones were not read
                continue  # a repeated label: the first definition wins, so nothing is lost
            used_lines.add(index)
            if key not in definitions:
                definitions[key] = target
    return definitions, used_lines, False


class _TextIndex:
    """Precomputed matching tables for one run of text, so each image costs O(log n)."""

    def __init__(self, text: str) -> None:
        self.line = text
        self.length = len(text)
        escaped: set[int] = set()
        for match in _BACKSLASHES.finditer(text):
            end = match.end()
            if (end - match.start()) % 2 == 1 and end < self.length and text[end] in ASCII_PUNCTUATION:
                escaped.add(end)
        self.escaped = escaped
        self.brackets: dict[int, int] = {}
        self.parens: dict[int, int] = {}
        self.positions: dict[str, list[int]] = {"<": [], ">": [], '"': [], "'": []}
        bracket_stack: list[int] = []
        paren_stack: list[int] = []
        for match in _SPECIALS.finditer(text):
            position = match.start()
            if position in escaped:
                continue
            char = match.group()
            if char == "[":
                bracket_stack.append(position)
            elif char == "]":
                if bracket_stack:
                    self.brackets[bracket_stack.pop()] = position
            elif char == "(":
                paren_stack.append(position)
            elif char == ")":
                if paren_stack:
                    self.parens[paren_stack.pop()] = position
            else:
                self.positions[char].append(position)
        self.whitespace = [match.start() for match in _WHITESPACE.finditer(text)]
        self._skips: dict[int, int] = {}

    def next_of(self, positions: list[int], start: int) -> int:
        index = bisect.bisect_left(positions, start)
        return positions[index] if index < len(positions) else self.length

    def skip_whitespace(self, start: int) -> int:
        cached = self._skips.get(start)
        if cached is not None:
            return cached
        index = start
        while index < self.length and self.line[index] in " \t\n":
            index += 1
        self._skips[start] = index
        return index


_LineIndex = _TextIndex  # the former name


def _inline_target(index: _TextIndex, opening: int) -> tuple[str, int] | None:
    """Parse ``(destination "title")`` starting at ``opening``; (url, end) or None."""
    line = index.line
    length = index.length
    position = index.skip_whitespace(opening + 1)
    if position >= length:
        return None
    if line[position] == "<":
        close = index.next_of(index.positions[">"], position + 1)
        if close >= length or index.next_of(index.positions["<"], position + 1) < close:
            return None
        url = line[position + 1 : close]
        if "\n" in url:
            return None
        position = close + 1
    else:
        closing = index.parens.get(opening)
        if closing is None:
            return None
        space = index.next_of(index.whitespace, position)
        if closing < space:
            return line[position:closing], closing + 1
        url = line[position:space]
        position = space
    position = index.skip_whitespace(position)
    if position < length and line[position] in "\"'":
        close = index.next_of(index.positions[line[position]], position + 1)
        if close >= length:
            return None
        position = index.skip_whitespace(close + 1)
    elif position < length and line[position] == "(":
        close = index.parens.get(position)
        if close is None:
            return None
        position = index.skip_whitespace(close + 1)
    if position < length and line[position] == ")" and position not in index.escaped:
        return url, position + 1
    return None


def _reference_target(
    index: _TextIndex, close: int, label_start: int, definitions: dict[str, str]
) -> tuple[str, int, str] | None:
    """The target of the bracketed text ``line[label_start:close]``: inline, full, collapsed or
    shortcut reference. The label is sliced only when it is short enough to be one, so nested
    brackets cannot make the scan quadratic."""
    line = index.line
    after = close + 1
    short = close - label_start <= MAX_LABEL
    if after < index.length and line[after] == "(":
        target = _inline_target(index, after)
        if target is not None:
            return target[0], target[1], "inline"
    if after < index.length and line[after] == "[":
        label_close = index.brackets.get(after)
        if label_close is not None and label_close - after - 1 <= MAX_LABEL:
            label = line[after + 1 : label_close]
            if label.strip():
                key = _label_key(label)
            elif short:
                key = _label_key(line[label_start:close])
            else:
                key = ""
            if key and key in definitions:
                return definitions[key], label_close + 1, "reference"
    if not short:
        return None
    key = _label_key(line[label_start:close])
    if key and key in definitions:
        return definitions[key], after, "reference"
    return None


_image_target = _reference_target  # the former name


def _runs(document: Document, skip: set[int]) -> list[tuple[str, list[int], int]]:
    """``(text, line starts, first line index)`` per run, block quote prefixes blanked."""
    runs = []
    prefixes = document.prefixes or (0,) * len(document.lines)
    blocks = document.blocks or tuple((index, index + 1) for index in range(len(document.lines)))
    for first, end in blocks:
        parts = []
        for index in range(first, end):
            line = document.code_free[index]
            if line is None or index in skip:
                parts.append("")
                continue
            prefix = prefixes[index]
            parts.append(" " * prefix + line[prefix:] if prefix else line)
        text = "\n".join(parts)
        if "[" not in text:
            continue
        starts = [0]
        for part in parts[:-1]:
            starts.append(starts[-1] + len(part) + 1)
        runs.append((text, starts, first))
    return runs


def _markdown_images(text: str, starts: list[int], first: int, definitions: dict[str, str], found: list[Image]) -> None:
    start = text.find("![")
    if start < 0:
        return
    index = _TextIndex(text)
    while start >= 0 and len(found) <= MAX_IMAGES:  # one past the cap tells the caller there are more
        resume = start + 2
        close = index.brackets.get(start + 1)
        if start not in index.escaped and close is not None:
            target = _reference_target(index, close, start + 2, definitions)
            if target is not None:
                url, end, syntax = target
                alt = text[start + 2 : close]  # found images do not overlap, so slicing stays O(n)
                number = first + bisect.bisect_right(starts, start)
                found.append(Image(url.strip(), number, syntax, " ".join(alt.split())))
                resume = max(resume, end)
        start = text.find("![", resume)


def _markdown_links(text: str, starts: list[int], first: int, definitions: dict[str, str], found: list[Link]) -> None:
    index = _TextIndex(text)
    for start, close in sorted(index.brackets.items()):
        if len(found) > MAX_LINKS:  # one past the cap tells the caller there are more
            return
        if start in index.escaped or (start > 0 and text[start - 1] == "!" and start - 1 not in index.escaped):
            continue
        if text[start + 1 : start + 2] == "^" or close - start - 1 > MAX_LABEL:
            continue  # a footnote reference, or too long to be a label (tested before slicing it)
        if start > 0 and text[start - 1] == "]":
            continue  # the second part of a full reference link, handled with the first
        target = _reference_target(index, close, start + 1, definitions)
        if target is None:
            continue
        label = text[start + 1 : close]
        url, _, syntax = target
        number = first + bisect.bisect_right(starts, start)
        found.append(Link(url.strip(), number, syntax, " ".join(heading_text(label).split())))


def _html_urls(document: Document) -> tuple[list[Image], list[Link]]:
    """HTML images and links, each list capped on its own at one past its cap (so a full
    list of one kind never stops the scan for the other)."""
    images: list[Image] = []
    links: list[Link] = []
    joined, starts = _joined(document, document.code_free)
    if "<" not in joined:
        return images, links
    for tag in _HTML_TAG.finditer(joined):
        if len(images) > MAX_IMAGES and len(links) > MAX_LINKS:
            break
        number = bisect.bisect_right(starts, tag.start())
        name = tag.group(1).lower()
        attributes: dict[str, str] = {}
        for attribute in _HTML_URL_ATTR.finditer(tag.group(2)):
            key = attribute.group(1).lower()
            value = next(group for group in attribute.groups()[1:] if group is not None)
            attributes.setdefault(key, html.unescape(value))
        if name == "a":
            if "href" in attributes:
                links.append(Link(attributes["href"].strip(), number, "html"))
            continue
        if name == "img":
            if "src" in attributes:
                images.append(Image(attributes["src"].strip(), number, "html"))
            elif "data-src" in attributes:
                images.append(Image(attributes["data-src"].strip(), number, "html-lazy"))
        elif name == "source" and "src" in attributes:
            images.append(Image(attributes["src"].strip(), number, "html"))
        elif name == "object" and "data" in attributes:
            images.append(Image(attributes["data"].strip(), number, "html"))
        elif name == "embed" and "src" in attributes:
            images.append(Image(attributes["src"].strip(), number, "html"))
        if name in ("img", "source") and "srcset" in attributes:
            for candidate in re.split(r",\s+", attributes["srcset"].strip()):
                url = candidate.strip().split()[0] if candidate.strip() else ""
                images.append(Image(url, number, "html"))
    return images[: MAX_IMAGES + 1], links[: MAX_LINKS + 1]


def _scan_images(document: Document) -> tuple[list[Image], bool]:
    """The first :data:`MAX_IMAGES` images, and whether there were more."""
    definitions, definition_lines = _definitions(document)
    found: list[Image] = []
    for text, starts, first in _runs(document, definition_lines):
        if len(found) > MAX_IMAGES:
            break
        _markdown_images(text, starts, first, definitions, found)
    found.extend(_html_urls(document)[0])
    found.sort(key=lambda image: image.line)
    return found[:MAX_IMAGES], len(found) > MAX_IMAGES


def _scan_links(document: Document) -> tuple[list[Link], bool]:
    """The first :data:`MAX_LINKS` links, and whether there were more."""
    definitions, definition_lines = _definitions(document)
    found: list[Link] = []
    for text, starts, first in _runs(document, definition_lines):
        if len(found) > MAX_LINKS:
            break
        _markdown_links(text, starts, first, definitions, found)
    found.extend(_html_urls(document)[1])
    found.sort(key=lambda link: link.line)
    return found[:MAX_LINKS], len(found) > MAX_LINKS


def find_images(source: str | Document) -> list[Image]:
    """Every Markdown (inline and reference) and HTML (``<img>``, ``srcset``,
    ``<object>``, ``<embed>``) image (at most :data:`MAX_IMAGES`)."""
    return _scan_images(_document(source))[0]


def find_links(source: str | Document) -> list[Link]:
    """Every Markdown (inline and reference) and HTML (``<a href>``) link that is not an image
    (at most :data:`MAX_LINKS`)."""
    return _scan_links(_document(source))[0]


# -------------------------------------------------------------- classification


def url_kind(url: str) -> tuple[str, str]:
    """``(kind, scheme)``; kind is https, http, data, relative, protocol-relative,
    local, other or empty."""
    value = url.strip()
    if not value:
        return "empty", ""
    if value.startswith("\\"):
        return "local", ""
    if value.startswith("//"):
        return "protocol-relative", ""
    match = _SCHEME.match(value)
    if match is None:
        return "relative", ""
    scheme = match.group(1).lower()
    if len(scheme) == 1:
        return "local", scheme  # a Windows drive letter such as C:
    if scheme in ("https", "http", "data"):
        return scheme, scheme
    if scheme == "file":
        return "local", scheme
    return "other", scheme


def classify_image(image: Image, field: str) -> Issue | None:
    """The main problem with one image URL for the Extension Manager, if any."""
    kind, scheme = url_kind(image.url)
    shown = show(image.url)
    if kind == "empty":
        return Issue(field, "an image has an empty URL", ERROR, "image-empty-url", image.line)
    if kind in ("relative", "protocol-relative"):
        return Issue(
            field,
            f"image {shown} uses a relative URL, which the Extension Manager cannot resolve; use an "
            "absolute https:// URL such as https://raw.githubusercontent.com/OWNER/REPO/BRANCH/PATH",
            ERROR,
            "image-relative",
            image.line,
        )
    if kind == "local":
        return Issue(
            field,
            f"image {shown} points at a local file; use an absolute https:// URL",
            ERROR,
            "image-local-path",
            image.line,
        )
    if kind == "other":
        return Issue(
            field,
            f"image {shown} uses the unsupported scheme {show(scheme + ':')}; use https://",
            ERROR,
            "image-unsupported-scheme",
            image.line,
        )
    if kind == "http":
        return Issue(field, f"image {shown} uses http://; use https://", WARNING, "image-insecure", image.line)
    if kind == "https" and _GITHUB_PAGE.match(image.url.strip()) and not _RAW_QUERY.search(image.url):
        return Issue(
            field,
            f"image {shown} points at a GitHub page, not at the image file; use "
            "raw.githubusercontent.com or append ?raw=true",
            WARNING,
            "image-github-page",
            image.line,
        )
    return None


def _path_of(url: str) -> str:
    return url.strip().split("#", 1)[0].split("?", 1)[0]


def image_problems(image: Image, field: str) -> list[Issue]:
    """Every problem with one image: :func:`classify_image`, lazy loading and animated GIFs."""
    problems = []
    if image.syntax == "html-lazy":
        problems.append(
            Issue(
                field,
                f"<img> has only data-src {show(image.url)}, which needs JavaScript to load; the Extension "
                "Manager shows nothing, so add a src attribute",
                WARNING,
                "image-lazy-only",
                image.line,
            )
        )
    main = classify_image(image, field)
    if main is not None:
        problems.append(main)
    if main is None or main.severity != ERROR:
        if _GIF_PATH.search(_path_of(image.url)) or _GIF_DATA.match(image.url.strip()):
            problems.append(
                Issue(
                    field,
                    f"image {show(image.url)} is a GIF; the Extension Manager shows only the first frame of "
                    "animated GIFs",
                    WARNING,
                    "image-gif",
                    image.line,
                )
            )
    return problems


def image_issues(source: str | Document, field: str) -> list[Issue]:
    """Issues for every image in ``source`` that the Extension Manager cannot show properly."""
    issues = []
    for image in find_images(source):
        issues.extend(image_problems(image, field))
    return issues


def classify_link(link: Link, field: str) -> Issue | None:
    """The problem with one link for the Extension Manager, if any (anchors are fine)."""
    url = link.url.strip()
    if not url or url.startswith("#"):
        return None
    kind, _ = url_kind(url)
    if kind in ("relative", "protocol-relative", "local"):
        what = "a local file" if kind == "local" else "a relative URL"
        return Issue(
            field,
            f"link {show(url)} uses {what}, which does not work in the Extension Manager; use an absolute "
            "https:// URL such as https://github.com/OWNER/REPO/blob/BRANCH/PATH",
            WARNING,
            "link-relative",
            link.line,
        )
    return None


def link_issues(source: str | Document, field: str) -> list[Issue]:
    issues = []
    for link in find_links(source):
        issue = classify_link(link, field)
        if issue is not None:
            issues.append(issue)
    return issues


def display_issues(source: str | Document, field: str) -> list[Issue]:
    """Image and link findings for text the Extension Manager displays, ordered by line."""
    document = _document(source)
    images, more_images = _scan_images(document)
    links, more_links = _scan_links(document)
    issues = [problem for image in images for problem in image_problems(image, field)]
    for link in links:
        issue = classify_link(link, field)
        if issue is not None:
            issues.append(issue)
    issues.sort(key=lambda issue: issue.line or 0)
    if _definitions_capped(document)[2]:
        issues.append(
            Issue(
                field,
                f"the text has more than {MAX_DEFINITIONS} link reference definitions; definitions past that were "
                "not read, so links that use them were not checked",
                WARNING,
                "list-too-long",
            )
        )
    for more, cap, kind in ((more_images, MAX_IMAGES, "images"), (more_links, MAX_LINKS, "links")):
        if more:
            issues.append(
                Issue(
                    field,
                    f"the text has more than {cap} {kind}; only the first {cap} were checked, so at least one "
                    f"more was not",
                    WARNING,
                    "list-too-long",
                )
            )
    return issues
