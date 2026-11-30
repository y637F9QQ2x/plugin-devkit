"""Options: validation and the build number the linters compare against."""

from __future__ import annotations

import pytest

from plugin_devkit.core.options import Options


def test_defaults_and_lint_build():
    assert Options() == Options(False, True, "", None)
    assert Options(running_build=10601).lint_build == 10601
    assert Options(compare_running_build=False, running_build=10601).lint_build is None


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"warnings_as_errors": 1}, TypeError),
        ({"compare_running_build": "yes"}, TypeError),
        ({"default_author": None}, TypeError),
        ({"running_build": 0}, ValueError),
        ({"running_build": True}, ValueError),
        ({"running_build": "10601"}, ValueError),
    ],
)
def test_invalid_options(kwargs, error):
    with pytest.raises(error):
        Options(**kwargs)
