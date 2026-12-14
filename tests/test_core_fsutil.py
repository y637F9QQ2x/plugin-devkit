"""Filesystem helpers: capped reads, case-insensitive lookup and the safe tree writer."""

from __future__ import annotations

import os
import random
import threading
from types import SimpleNamespace

import pytest
from devkit_helpers import FUZZ_ITERATIONS

from plugin_devkit.core.errors import LimitError, UnsafePathError, WriteRefusedError
from plugin_devkit.core.fsutil import (
    MAX_TREE_FILES,
    find_entry,
    open_regular,
    read_capped,
    read_prefix,
    split_relative_path,
    write_tree,
)


class _Listing:
    """What os.scandir returns, with entries in a chosen order."""

    def __init__(self, names: list[str]) -> None:
        self.entries = [SimpleNamespace(name=name) for name in names]

    def __enter__(self):
        return iter(self.entries)

    def __exit__(self, *exc_info) -> bool:
        return False


def test_read_capped_and_prefix(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"0123456789")
    assert read_capped(str(path), 10) == b"0123456789"
    with pytest.raises(LimitError):
        read_capped(str(path), 9)
    assert read_prefix(str(path), 4) == b"0123"
    with pytest.raises(OSError):
        read_capped(str(tmp_path / "missing"), 10)


def test_find_entry(tmp_path):
    (tmp_path / "Plugin.JSON").write_text("{}")
    (tmp_path / "README.md").write_text("x")
    assert find_entry(str(tmp_path), "README.md") == "README.md"
    assert find_entry(str(tmp_path), "plugin.json") == "Plugin.JSON"
    assert find_entry(str(tmp_path), "LICENSE") is None
    assert find_entry(str(tmp_path / "missing"), "x") is None


def test_find_entry_reads_the_whole_listing(monkeypatch):
    # More than 10,000 entries, listed in reverse order with plugin.json last (as ext4 may list them).
    names = [f"file{index:05d}" for index in reversed(range(10_000))] + ["plugin.json"]
    monkeypatch.setattr(os, "scandir", lambda directory: _Listing(names))
    assert find_entry("folder", "plugin.json") == "plugin.json"
    assert find_entry("folder", "PLUGIN.JSON") == "plugin.json"
    assert find_entry("folder", "LICENSE") is None


@pytest.mark.parametrize("order", [["readme.MD", "README.MD", "Readme.md"], ["Readme.md", "readme.MD", "README.MD"]])
def test_find_entry_picks_the_sorted_first_case_variant(monkeypatch, order):
    monkeypatch.setattr(os, "scandir", lambda directory: _Listing(order))
    assert find_entry("folder", "README.md") == "README.MD"
    assert find_entry("folder", "readme.MD") == "readme.MD"  # an exact match wins


def test_only_regular_files_are_read(tmp_path):
    with pytest.raises(OSError):
        read_capped(str(tmp_path), 10)  # a directory
    with pytest.raises(OSError):
        read_prefix(str(tmp_path), 10)
    path = tmp_path / "f.bin"
    path.write_bytes(b"data")
    with open_regular(str(path)) as handle:
        assert handle.read() == b"data"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")
def test_a_fifo_is_refused_without_blocking(tmp_path):
    fifo = str(tmp_path / "README.md")
    os.mkfifo(fifo)
    outcome: list[object] = []

    def read() -> None:
        for function in (read_capped, read_prefix):
            try:
                function(fifo, 10)
            except OSError as exc:
                outcome.append(exc)

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive(), "reading a FIFO blocked"
    assert len(outcome) == 2


@pytest.mark.parametrize(
    "path",
    [
        "a/b.txt",
        "tests/fake_binaryninja/binaryninja/__init__.py",
        ".github/workflows/release.yml",
        ".gitignore",
        "x" * 128,
    ],
)
def test_safe_relative_paths(path):
    assert split_relative_path(path) == tuple(path.split("/"))


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/etc/passwd",
        "../escape",
        "a/../../b",
        "a/./b",
        "a//b",
        "a\\b",
        "C:/x",
        "c:x",
        "con",
        "aux.txt",
        "LPT1",
        "name.",
        "name ",
        "a\x00b",
        "a<b",
        "x" * 129,
        "/".join(["a"] * 33),
        None,
    ],
)
def test_unsafe_relative_paths(path):
    with pytest.raises(UnsafePathError):
        split_relative_path(path)  # type: ignore[arg-type]


def test_write_tree_round_trip(tmp_path):
    files = {"b/c.txt": "line\nnext\n", "a.txt": "caf\u00e9\n", "deep/er/x.py": ""}
    written = write_tree(str(tmp_path / "out"), files)
    assert written == ["a.txt", "b/c.txt", "deep/er/x.py"]
    for relative, content in files.items():
        with open(tmp_path / "out" / relative, "rb") as handle:
            assert handle.read() == content.encode("utf-8")  # LF kept, UTF-8


def test_write_tree_refuses_to_overwrite_and_checks_everything_first(tmp_path):
    root = tmp_path / "out"
    write_tree(str(root), {"a.txt": "one"})
    with pytest.raises(WriteRefusedError) as info:
        write_tree(str(root), {"a.txt": "two", "b.txt": "new"})
    assert info.value.paths == ("a.txt",)
    assert not (root / "b.txt").exists()  # nothing was written
    assert (root / "a.txt").read_text() == "one"
    write_tree(str(root), {"a.txt": "two"}, overwrite=True)
    assert (root / "a.txt").read_text() == "two"
    (root / "dir").mkdir()
    with pytest.raises(WriteRefusedError):
        write_tree(str(root), {"dir": "x"}, overwrite=True)


@pytest.mark.parametrize("overwrite", [False, True])
def test_write_tree_refuses_a_file_where_a_parent_folder_is_needed(tmp_path, overwrite):
    root = tmp_path / "out"
    root.mkdir()
    (root / ".github").write_text("not a folder")
    files = {".gitattributes": "* text=auto eol=lf\n", ".github/workflows/ci.yml": "x", ".github/b.yml": "y"}
    with pytest.raises(WriteRefusedError) as info:
        write_tree(str(root), files, overwrite=overwrite)
    assert info.value.paths == (".github",)
    assert sorted(os.listdir(root)) == [".github"]  # nothing was written, so a retry is not blocked
    (root / ".github").unlink()
    assert write_tree(str(root), files) == sorted(files)


def test_write_tree_never_clobbers_a_file_that_appears_late(tmp_path, monkeypatch):
    root = tmp_path / "out"
    real_lexists = os.path.lexists

    def lexists_then_race(path):
        result = real_lexists(path)
        if str(path).endswith("late.txt"):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("someone else's")
        return result

    monkeypatch.setattr(os.path, "lexists", lexists_then_race)
    with pytest.raises(WriteRefusedError) as info:
        write_tree(str(root), {"late.txt": "ours"})
    assert info.value.paths == ("late.txt",)
    assert (root / "late.txt").read_text(encoding="utf-8") == "someone else's"


def test_write_tree_rejects_bad_input(tmp_path):
    with pytest.raises(UnsafePathError):
        write_tree(str(tmp_path), {"../x": "nope"})
    with pytest.raises(UnsafePathError):
        write_tree(str(tmp_path), {"A.txt": "1", "a.txt": "2"})
    with pytest.raises(TypeError):
        write_tree(str(tmp_path), {"a.txt": b"bytes"})  # type: ignore[dict-item]
    with pytest.raises(ValueError):
        write_tree(str(tmp_path), {"a.txt": "\ud800"})
    with pytest.raises(LimitError):
        write_tree(str(tmp_path), {f"f{i}": "" for i in range(MAX_TREE_FILES + 1)})
    with pytest.raises(LimitError):
        write_tree(str(tmp_path), {"big": "x" * (17 << 20)})
    assert os.listdir(tmp_path) == []


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_write_tree_does_not_follow_symlinks_out_of_the_root(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    try:
        os.symlink(str(outside), str(root / "link"), target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks is not permitted here")
    with pytest.raises(UnsafePathError):
        write_tree(str(root), {"link/evil.txt": "x"})
    assert list(outside.iterdir()) == []


def test_fuzz_split_relative_path():
    rng = random.Random(42)
    alphabet = "ab./\\:<> \x00-_C"
    for _ in range(FUZZ_ITERATIONS):
        path = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 12)))
        try:
            parts = split_relative_path(path)
        except UnsafePathError:
            continue
        assert "/".join(parts) == path and ".." not in parts and all(parts)
