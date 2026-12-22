"""Reading and linting a plugin folder from disk."""

from __future__ import annotations

import os
import threading

import pytest
from devkit_helpers import LICENSE_TEXT, VALID_README, valid_manifest, write_file, write_plugin

from plugin_devkit.core.jsonsafe import MAX_MANIFEST_BYTES
from plugin_devkit.core.release_checker import scan_workflows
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
    many = "{" + "".join(f'"d{n}": 1, ' * 2 for n in range(30)) + __import__("json").dumps(valid_manifest())[1:]
    issues = [issue for issue in lint_folder(write_plugin(str(tmp_path / "many"), manifest=many)) if issue.code == "manifest-duplicate-key"]
    assert len(issues) == 21  # 20 listed, then the count of the rest
    assert issues[-1].message.startswith("at least 10 more keys appear more than once in one object")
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
    folder = write_plugin(str(tmp_path / "manifest_dir"), manifest=None)
    os.makedirs(os.path.join(folder, "plugin.json"))
    assert codes(lint_folder(folder)) == ["file-unreadable"]  # a directory named plugin.json is not the file


def test_nested_plugin_hint_does_not_depend_on_the_listing_order(tmp_path, monkeypatch):
    root = str(tmp_path / "repo")
    for index in range(1001):
        os.makedirs(os.path.join(root, f"d{index:04d}"))
    for index in (0, 1, 2, 3, 1000):
        write_file(os.path.join(root, f"d{index:04d}", "plugin.json"), "{}")
    real_scandir = os.scandir

    class Reversed:
        """The listing of ``root`` in reverse order (Linux filesystems list in no particular order)."""

        def __init__(self, directory: str) -> None:
            with real_scandir(directory) as iterator:
                self.entries = sorted(iterator, key=lambda entry: entry.name, reverse=True)

        def __enter__(self):
            return iter(self.entries)

        def __exit__(self, *exc_info) -> bool:
            return False

    monkeypatch.setattr(os, "scandir", lambda directory: Reversed(directory) if os.fspath(directory) == root else real_scandir(directory))
    (issue,) = lint_folder(root)
    assert issue.code == "manifest-missing"
    assert 'these subfolders contain one: "d0000", "d0001", "d0002" and 1 more' in issue.message


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")
def test_fifos_named_like_checked_files_do_not_hang(tmp_path):
    root = write_plugin(str(tmp_path / "p"), readme=None, workflow=None)
    os.mkfifo(os.path.join(root, "README.md"))
    os.makedirs(os.path.join(root, ".github", "workflows"))
    os.mkfifo(os.path.join(root, ".github", "workflows", "x.yml"))
    results: dict[str, object] = {}

    def check() -> None:
        results["lint"] = lint_folder(root)
        results["workflows"] = scan_workflows(root)

    thread = threading.Thread(target=check, daemon=True)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive(), "a FIFO blocked the check"
    assert "file-unreadable" in codes(results["lint"])
    assert "file-unreadable" in codes(results["workflows"][1])  # type: ignore[index]
