"""Reading and linting a plugin folder from disk."""

from __future__ import annotations

import os

from devkit_helpers import LICENSE_TEXT, VALID_README, valid_manifest, write_file, write_plugin

from plugin_devkit.core.jsonsafe import MAX_MANIFEST_BYTES
from plugin_devkit.core.repo import lint_folder, load_repo


def codes(issues) -> list[str]:
    return [issue.code for issue in issues]


def test_valid_folder(tmp_path):
    root = write_plugin(str(tmp_path / "p"))
    files = load_repo(root)
    assert files.manifest == valid_manifest()
    assert files.license_text == LICENSE_TEXT and files.license_file == "LICENSE"
    assert files.readme_text == VALID_README and files.readme_file == "README.md"
    assert files.issues == ()
    assert lint_folder(root) == []


def test_missing_folder_and_files(tmp_path):
    assert codes(lint_folder(str(tmp_path / "nope"))) == ["folder-missing"]
    assert codes(load_repo(12).issues) == ["folder-missing"]  # type: ignore[arg-type]
    root = write_plugin(str(tmp_path / "p"), manifest=None, license=None, readme=None)
    files = load_repo(root)
    assert codes(files.issues) == ["manifest-missing"]
    assert (files.manifest, files.license_text, files.readme_text) == (None, None, None)


def test_manifest_problems(tmp_path):
    root = write_plugin(str(tmp_path / "bad"), manifest='{"name": ,}')
    (issue,) = lint_folder(root)
    assert issue.code == "manifest-invalid-json" and issue.line == 1
    root = write_plugin(str(tmp_path / "utf16"), manifest='{"a": 1}'.encode("utf-16"))
    assert codes(lint_folder(root)) == ["manifest-invalid-json"]
    root = write_plugin(str(tmp_path / "big"), manifest=b" " * (MAX_MANIFEST_BYTES + 1))
    assert codes(lint_folder(root)) == ["file-too-large"]
    text = '{"name": "x", ' + __import__("json").dumps(valid_manifest())[1:]
    root = write_plugin(str(tmp_path / "dup"), manifest=text)
    assert codes(lint_folder(root)) == ["manifest-duplicate-key"]
    root = write_plugin(str(tmp_path / "bom"), manifest=b"\xef\xbb\xbf" + __import__("json").dumps(valid_manifest()).encode())
    assert codes(lint_folder(root)) == ["manifest-bom"]
    root = write_plugin(str(tmp_path / "list"), manifest="[]")
    assert codes(lint_folder(root)) == ["manifest-not-object"]


def test_file_name_case_and_license_alternatives(tmp_path):
    root = str(tmp_path / "case")
    write_plugin(root, readme=None, license=None)
    write_file(os.path.join(root, "Readme.MD"), VALID_README)
    write_file(os.path.join(root, "LICENSE.txt"), LICENSE_TEXT)
    files = load_repo(root)
    assert files.readme_file == "Readme.MD" and files.license_file == "LICENSE.txt"
    assert codes(files.issues) == ["license-file-name", "file-name-case"]
    assert codes(lint_folder(root)) == ["license-file-name", "file-name-case"]


def test_encodings(tmp_path):
    root = write_plugin(str(tmp_path / "enc"), license=LICENSE_TEXT.encode("utf-16"), readme=b"# T\n\xff\n")
    issues = lint_folder(root)
    assert codes(issues) == ["file-encoding", "file-encoding"]
    assert "UTF-16" in issues[0].message and "offset 4" in issues[1].message


def test_unreadable_entries(tmp_path):
    root = write_plugin(str(tmp_path / "dir"), license=None)
    os.makedirs(os.path.join(root, "LICENSE"))
    issues = lint_folder(root)
    assert codes(issues)[0] == "file-unreadable"
    assert "license-file-missing" in codes(issues)
