"""license.name: SPDX identifiers and the license family and version it names."""

from __future__ import annotations

import pytest
from devkit_helpers import LICENSE_TEXT

from plugin_devkit.core.licenses import LicenseName, is_spdx_expression, license_name_issues, parse_license_name
from plugin_devkit.core.spdx import DEPRECATED_LICENSE_IDS, EXCEPTION_IDS, LICENSE_IDS

GPL2 = "GNU GENERAL PUBLIC LICENSE\nVersion 2, June 1991\n..."
GPL3 = "GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007\n..."
LGPL21 = "GNU LESSER GENERAL PUBLIC LICENSE\nVersion 2.1, February 1999\n..."
LGPL2 = "GNU LIBRARY GENERAL PUBLIC LICENSE\nVersion 2, June 1991\n..."
AGPL3 = "GNU AFFERO GENERAL PUBLIC LICENSE\nVersion 3, 19 November 2007\n..."
APACHE2 = "Apache License\nVersion 2.0, January 2004\n..."
APACHE11 = "The Apache Software License, Version 1.1\n..."
MPL2 = "Mozilla Public License Version 2.0\n..."
BSD = "Redistribution and use in source and binary forms, with or without modification, are permitted..."
BSD3 = BSD + " 3. Neither the name of the copyright holder nor the names of its contributors may be used to endorse or promote products"
BSD4 = BSD3 + " All advertising materials mentioning features or use of this software"


def codes(name: str, text: str | None) -> list[str]:
    return [issue.code for issue in license_name_issues(name, text)]


def test_spdx_data():
    assert {"MIT", "Apache-2.0", "GPL-3.0-only", "BSD-3-Clause", "0BSD", "Unlicense"} <= LICENSE_IDS
    assert {"GPL-3.0", "GPL-2.0+"} <= DEPRECATED_LICENSE_IDS <= LICENSE_IDS
    assert "Classpath-exception-2.0" in EXCEPTION_IDS and len(LICENSE_IDS) > 500


@pytest.mark.parametrize(
    ("name", "valid"),
    [
        ("MIT", True),
        ("mit", True),
        ("Apache-2.0", True),
        ("MIT OR Apache-2.0", True),
        ("(MIT OR Apache-2.0) AND BSD-3-Clause", True),
        ("GPL-2.0-or-later WITH Classpath-exception-2.0", True),
        ("GPL-2.0+", True),
        ("LicenseRef-Proprietary", True),
        ("DocumentRef-spdx-tool-1.2:LicenseRef-MIT-Style-2", True),
        ("MIT License", False),
        ("Apache 2.0", False),
        ("GPL-3.0 WITH Nonsense", False),
        ("MIT WITH", False),
        ("AND", False),
        ("", False),
        ("x" * 300, False),
        (None, False),
    ],
)
def test_is_spdx_expression(name, valid):
    assert is_spdx_expression(name) is valid


@pytest.mark.parametrize(
    ("name", "family", "version"),
    [
        ("MIT", "mit", ""),
        ("MIT License", "mit", ""),
        ("Apache-2.0", "apache", "2"),
        ("Apache License 2.0", "apache", "2"),
        ("ASL 1.1", "apache", "1.1"),
        ("GPLv3", "gpl", "3"),
        ("GPL-3.0-or-later", "gpl", "3"),
        ("GNU GPL v2", "gpl", "2"),
        ("GNU General Public License version 3", "gpl", "3"),
        ("LGPL-2.1", "lgpl", "2.1"),
        ("GNU Lesser General Public License v3.0", "lgpl", "3"),
        ("AGPL-3.0-only", "agpl", "3"),
        ("BSD-3-Clause", "bsd", "3"),
        ("BSD 2-Clause", "bsd", "2"),
        ("New BSD", "bsd", "3"),
        ("Simplified BSD License", "bsd", "2"),
        ("BSD", "bsd", ""),
        ("MPL-2.0", "mpl", "2"),
        ("Mozilla Public License 1.1", "mpl", "1.1"),
        ("GPL-9.0", "gpl", ""),  # a version without a known text: only the family is compared
        ("The Unlicense", "unlicense", ""),
        ("ISC", "isc", ""),
    ],
)
def test_parse_license_name(name, family, version):
    parsed = parse_license_name(name)
    assert parsed is not None and (parsed.family, parsed.version) == (family, version)
    assert isinstance(parsed, LicenseName) and parsed.label


@pytest.mark.parametrize("name", ["Proprietary", "MITx", "GPLish", "0BSD", "", "x" * 300, None])
def test_names_without_a_known_family(name):
    assert parse_license_name(name) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("MIT", LICENSE_TEXT, []),
        ("GPL-3.0-only", GPL3, []),
        ("GPL-3.0-only", GPL2, ["license-name-mismatch"]),
        ("GPL-2.0-only", GPL3, ["license-name-mismatch"]),
        ("GPL-3.0-or-later", LICENSE_TEXT, ["license-name-mismatch"]),
        ("LGPL-2.1-only", LGPL21, []),
        ("LGPL-2.0-only", LGPL2, []),
        ("LGPL-2.1-only", LGPL2, ["license-name-mismatch"]),
        ("AGPL-3.0-only", AGPL3, []),
        ("Apache-2.0", APACHE2, []),
        ("Apache-2.0", APACHE11, ["license-name-mismatch"]),
        ("Apache-1.1", APACHE11, []),
        ("MPL-2.0", MPL2, []),
        ("BSD-3-Clause", BSD3, []),
        ("BSD-2-Clause", BSD3, ["license-name-mismatch"]),
        ("BSD-2-Clause", BSD, []),
        ("BSD-3-Clause", BSD, ["license-name-mismatch"]),
        ("BSD-4-Clause", BSD4, []),
        ("BSD-3-Clause", BSD4, ["license-name-mismatch"]),
    ],
)
def test_family_and_version_must_match_the_text(name, text, expected):
    assert codes(name, text) == expected


def test_mismatch_messages_name_the_other_version():
    (issue,) = license_name_issues("GPL-3.0-only", GPL2)
    assert "GPL version 3" in issue.message and "it looks like version 2" in issue.message
    (issue,) = license_name_issues("BSD-2-Clause", BSD3)
    assert "2-clause BSD license" in issue.message and "3-clause text" in issue.message
    (issue,) = license_name_issues("Apache-2.0", LICENSE_TEXT)
    assert "names the Apache license" in issue.message


def test_spdx_notes_and_suggestions():
    (issue,) = license_name_issues("Apache 2.0", None)
    assert issue.code == "license-name-not-spdx" and '"Apache-2.0"' in issue.message
    (issue,) = license_name_issues("GPLv3", None)
    assert '"GPL-3.0-only" or GPL-3.0-or-later' in issue.message
    (issue,) = license_name_issues("MIT License", None)
    assert 'did you mean "MIT"?' in issue.message
    (issue,) = license_name_issues("Apache-2.1", None)
    assert issue.code == "license-name-not-spdx" and 'did you mean "Apache-2.0"?' in issue.message  # a close match
    (issue,) = license_name_issues("Proprietary", None)
    assert "did you mean" not in issue.message
    (issue,) = license_name_issues("GPL-3.0", GPL3)
    assert issue.code == "license-name-spdx-deprecated" and "GPL-3.0-only" in issue.message
    (issue,) = license_name_issues("GPL-2.0 OR GPL-3.0", None)
    assert issue.code == "license-name-spdx-deprecated" and "did you mean" not in issue.message
    assert license_name_issues("", None) == [] and license_name_issues(5, None) == []  # type: ignore[arg-type]
