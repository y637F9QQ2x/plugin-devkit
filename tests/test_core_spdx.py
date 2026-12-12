"""The form of SPDX license expressions (from the grammar of the SPDX specification)."""

from __future__ import annotations

import random

import pytest
from devkit_helpers import FUZZ_ITERATIONS

from plugin_devkit.core import spdx
from plugin_devkit.core.spdx import MAX_EXPRESSION_DEPTH, MAX_EXPRESSION_LENGTH, is_spdx_expression


def test_the_module_bundles_no_license_list():
    # Only the grammar is implemented; the SPDX License List is not shipped.
    assert set(spdx.__all__) == {"MAX_EXPRESSION_DEPTH", "MAX_EXPRESSION_LENGTH", "is_spdx_expression"}
    assert not hasattr(spdx, "LICENSE_IDS") and not hasattr(spdx, "EXCEPTION_IDS")


@pytest.mark.parametrize(
    "name",
    [
        "MIT",
        "mit",
        "Apache-2.0",
        "GPL-2.0+",
        "GPL-3.0-or-later",
        "MIT OR Apache-2.0",
        "MIT or Apache-2.0",
        "(MIT OR Apache-2.0) AND BSD-3-Clause",
        "((MIT))",
        "GPL-2.0-or-later WITH Classpath-exception-2.0",
        "(GPL-2.0-only WITH Classpath-exception-2.0) OR MIT",
        "LicenseRef-Proprietary",
        "DocumentRef-spdx-tool-1.2:LicenseRef-MIT-Style-2",
        "LicenseRef-x WITH Some-exception-1.0",
        # Only the form is checked: an identifier that is not on the SPDX License List passes.
        "GPLv3",
        "Proprietary",
    ],
)
def test_well_formed_expressions(name):
    assert is_spdx_expression(name) is True


@pytest.mark.parametrize(
    "name",
    [
        "MIT License",  # two operands without an operator
        "Apache 2.0",
        "Apache License, Version 2.0",
        "MIT OR",
        "AND MIT",
        "MIT Apache-2.0",
        "(MIT",
        "MIT ))",
        "()",
        "MIT OR OR Apache-2.0",
        "MIT (Apache-2.0)",
        "(MIT) Apache-2.0",
        "MIT WITH",
        "WITH Classpath-exception-2.0",
        "MIT WITH Classpath-exception-2.0 Apache-2.0",
        "MIT WITH a WITH b",  # one exception per operand
        "(MIT OR Apache-2.0) WITH x",  # WITH follows a single operand only
        "MIT WITH AND",
        "MIT WITH x+",
        "LicenseRef-x+",  # "+" belongs to license identifiers only
        "LicenseRef-",
        "DocumentRef-x",
        "licenseref-a:b",
        "MIT,",
        "-",
        "+",
        "--",
        "",
        "   ",
        "x" * (MAX_EXPRESSION_LENGTH + 1),
        "(" * (MAX_EXPRESSION_DEPTH + 1) + "MIT" + ")" * (MAX_EXPRESSION_DEPTH + 1),
        None,
        5,
    ],
)
def test_malformed_expressions(name):
    assert is_spdx_expression(name) is False  # type: ignore[arg-type]


def test_nesting_up_to_the_cap_is_accepted():
    name = "(" * MAX_EXPRESSION_DEPTH + "MIT" + ")" * MAX_EXPRESSION_DEPTH
    assert len(name) <= MAX_EXPRESSION_LENGTH and is_spdx_expression(name) is True


def test_fuzz_expressions_never_raise():
    rng = random.Random(6106)
    tokens = ["MIT", "Apache-2.0", "GPL-2.0+", "LicenseRef-x", "DocumentRef-a:LicenseRef-b", "Some-exception",
              "AND", "OR", "WITH", "with", "(", ")", "nonsense!", "", " ", "+", "-", ":", "\u00e9"]
    accepted = 0
    for _ in range(FUZZ_ITERATIONS):
        name = " ".join(rng.choice(tokens) for _ in range(rng.randrange(0, 12)))
        if rng.random() < 0.2:
            name = name.replace(" ", "")
        result = is_spdx_expression(name)
        assert result in (True, False)
        accepted += result
    assert 0 < accepted < FUZZ_ITERATIONS
