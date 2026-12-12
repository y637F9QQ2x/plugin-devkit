"""The form of an SPDX license expression (``MIT``, ``MIT OR Apache-2.0``).

Implemented from the license-expression grammar of the public SPDX
specification: an expression is a license identifier (optionally followed by
``+``), a ``LicenseRef-`` reference, an identifier ``WITH`` an exception, or
such operands joined by ``AND`` and ``OR`` and grouped with parentheses. Only
the form is checked. The SPDX License List itself is not bundled, so whether
an identifier is on that list (or deprecated there) is not known here.
"""

from __future__ import annotations

import re

__all__ = ["MAX_EXPRESSION_DEPTH", "MAX_EXPRESSION_LENGTH", "is_spdx_expression"]

MAX_EXPRESSION_LENGTH = 256
MAX_EXPRESSION_DEPTH = 64  # nested parentheses

_TOKENS = re.compile(r"\(|\)|[^\s()]+")
# idstring: letters, digits, "-" and "."; a trailing "+" means "this version or later".
_IDENTIFIER = re.compile(r"[A-Za-z0-9.\-]+\+?")
_EXCEPTION = re.compile(r"[A-Za-z0-9.\-]+")
_REFERENCE = re.compile(r"(?:DocumentRef-[A-Za-z0-9.\-]+:)?LicenseRef-[A-Za-z0-9.\-]+", re.IGNORECASE)
_REFERENCE_PREFIXES = ("licenseref-", "documentref-")
_ALNUM = re.compile(r"[A-Za-z0-9]")
_OPERATORS = frozenset({"and", "or", "with"})


def _is_operand(token: str) -> bool:
    """A license identifier (``MIT``, ``GPL-2.0+``) or a ``LicenseRef-`` reference."""
    if token.casefold().startswith(_REFERENCE_PREFIXES):
        return _REFERENCE.fullmatch(token) is not None
    return _IDENTIFIER.fullmatch(token) is not None and _ALNUM.search(token) is not None


def _is_exception(token: str) -> bool:
    return _EXCEPTION.fullmatch(token) is not None and _ALNUM.search(token) is not None


def is_spdx_expression(name: str) -> bool:
    """True if ``name`` has the form of an SPDX license expression.

    Operands and the ``AND``, ``OR`` and ``WITH`` operators (in any case) must
    alternate, ``WITH`` must follow a single operand and be followed by an
    exception identifier, and parentheses must balance (at most
    :data:`MAX_EXPRESSION_DEPTH` deep). An identifier consists of letters,
    digits, ``-`` and ``.`` and contains at least one letter or digit.
    """
    if type(name) is not str or not name.strip() or len(name) > MAX_EXPRESSION_LENGTH:
        return False
    depth = 0
    expect_operand = True
    expect_exception = False
    after_operand = False  # the previous token was a single operand, which WITH may follow
    seen_operand = False
    for token in _TOKENS.findall(name):
        folded = token.casefold()
        if expect_exception:
            if folded in _OPERATORS or not _is_exception(token):
                return False
            expect_exception = False  # an operand with its exception: an operator comes next
            continue
        if token == "(":
            if not expect_operand:
                return False
            depth += 1
            if depth > MAX_EXPRESSION_DEPTH:
                return False
            after_operand = False
        elif token == ")":
            if expect_operand or depth == 0:
                return False
            depth -= 1
            after_operand = False
        elif folded in _OPERATORS:
            if expect_operand:
                return False
            if folded == "with":
                if not after_operand:
                    return False
                expect_exception = True
            else:
                expect_operand = True
            after_operand = False
        else:
            if not expect_operand or not _is_operand(token):
                return False
            expect_operand = False
            after_operand = True
            seen_operand = True
    return depth == 0 and not expect_operand and not expect_exception and seen_operand
