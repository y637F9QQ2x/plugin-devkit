"""Git objects from loose files, pack files (with deltas) and alternates."""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import tracemalloc
import zlib

import pytest
from devkit_helpers import (
    FUZZ_ITERATIONS,
    MockRepo,
    PackBuilder,
    commit_body,
    copy_op,
    delta_size,
    insert_ops,
    loose_object,
    make_delta,
    mutate_bytes,
    store_object,
    tag_body,
    write_file,
    write_plugin,
)

from plugin_devkit.core import gitobjects
from plugin_devkit.core.errors import LimitError, ParseError
from plugin_devkit.core.gitobjects import (
    CHECK_EVERY,
    MissingObjectError,
    ObjectStore,
    apply_delta,
    parse_commit_tree,
    parse_tag_object,
    parse_tree,
)
from plugin_devkit.core.release_checker import check_release_ready

GIT = shutil.which("git")
MIB = 1 << 20


def _peak_while(action) -> tuple[BaseException | None, int]:
    """``(the exception action() raised, peak traced memory in bytes)``."""
    tracemalloc.start()
    raised: BaseException | None = None
    try:
        action()
    except Exception as exc:  # the caller asserts on the exact type
        raised = exc
    finally:
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    return raised, peak


def _self_referencing_bomb(builder: PackBuilder, links: int = 4, size: int = MIB) -> str:
    """An OFS_DELTA chain of zero-filled deltas whose last base is a REF_DELTA naming the top object itself."""
    top_body = b"the top of the chain"
    top = loose_object("blob", top_body)[0]
    current = builder.add_ref_delta(top, b"link 0", kind="blob", delta=bytes(size))
    for index in range(1, links):
        current = builder.add_ofs_delta(current, b"link %d" % index, delta=bytes(size))
    assert builder.add_ofs_delta(current, top_body, delta=bytes(size)) == top
    return top


def _with_large_offset(builder: PackBuilder, index: bytes, oid: str, value: int) -> bytes:
    """A version 2 index written with 64-bit offsets whose entry for ``oid`` is replaced by ``value``."""
    count = len(builder.entries)
    rows = sorted(bytes.fromhex(entry_oid) for entry_oid, _ in builder.entries)
    large = 8 + 1024 + count * (20 + 4) + count * 4 + rows.index(bytes.fromhex(oid)) * 8
    patched = bytearray(index)
    patched[large : large + 8] = value.to_bytes(8, "big")
    return bytes(patched)


def _write_pack(git_dir: str, pack: bytes, index: bytes, name: str = "custom") -> None:
    directory = os.path.join(git_dir, "objects", "pack")
    write_file(os.path.join(directory, f"pack-{name}.pack"), pack)
    write_file(os.path.join(directory, f"pack-{name}.idx"), index)


def tree(entries: dict[str, str], mode: str = "100644") -> bytes:
    return b"".join(f"{mode} ".encode() + name.encode() + b"\x00" + bytes.fromhex(oid) for name, oid in sorted(entries.items()))


# ------------------------------------------------------------------------ deltas


def test_apply_delta_known_answers():
    base = b"0123456789abcdef"
    # copy 4 bytes from offset 2, insert "XY", copy the last 3 bytes
    delta = delta_size(len(base)) + delta_size(9) + copy_op(2, 4) + insert_ops(b"XY") + copy_op(13, 3)
    assert apply_delta(base, delta) == b"2345XYdef"
    big = bytes(range(256)) * 300  # 76800 bytes: one copy of 0x10000 (encoded as size 0) and one more
    assert apply_delta(big, make_delta(big, big + b"!")) == big + b"!"
    assert apply_delta(b"", delta_size(0) + delta_size(3) + insert_ops(b"new")) == b"new"


@pytest.mark.parametrize(
    ("delta", "message"),
    [
        (b"", "truncated inside a size"),
        (b"\x80", "truncated inside a size"),
        (b"\xff" * 12, "too large"),
        (delta_size(5) + delta_size(1) + b"x", "expects a 5-byte base"),
        (delta_size(3) + delta_size(1) + b"\x00", "reserved opcode"),
        (delta_size(3) + delta_size(4) + b"\x05ab", "insert instruction is truncated"),
        (delta_size(3) + delta_size(4) + b"\x81", "copy instruction is truncated"),
        (delta_size(3) + delta_size(4) + b"\x91\x00", "copy instruction is truncated"),
        (delta_size(3) + delta_size(4) + copy_op(2, 4), "beyond the end"),
        (delta_size(3) + delta_size(1) + insert_ops(b"ab"), "more data than it declares"),
        (delta_size(3) + delta_size(5) + insert_ops(b"ab"), "produces 2 bytes but declares 5"),
    ],
)
def test_apply_delta_rejects(delta, message):
    with pytest.raises(ParseError, match=message):
        apply_delta(b"abc", delta)


def test_apply_delta_size_cap():
    with pytest.raises(LimitError):
        apply_delta(b"", delta_size(0) + delta_size(100), limit=10)


# --------------------------------------------------------------- object parsing


def test_parse_commit_and_tree():
    oid = "a" * 40
    assert parse_commit_tree(commit_body(oid)) == oid
    for bad in (b"", b"parent x\n", b"tree nothex\n", b"tree " + b"a" * 5000 + b"\n", b"tree \xff\n"):
        with pytest.raises(ParseError):
            parse_commit_tree(bad)
    entries = parse_tree(tree({"b.txt": "b" * 40, "a.txt": "a" * 40}), 20)
    assert entries == [("100644", b"a.txt", "a" * 40), ("100644", b"b.txt", "b" * 40)]
    assert parse_tree(b"", 20) == []
    for bad in (
        b"100644",
        b"10x644 a\x00" + b"\x00" * 20,
        b"100644 a" + b"\x00" * 3,
        b"100644 \x00" + b"\x00" * 20,
        b"100644 a/b\x00" + b"\x00" * 20,
        b"100644 a\x00" + b"\x00" * 5,
        b"\xff\xfe a\x00" + b"\x00" * 20,
    ):
        with pytest.raises(ParseError):
            parse_tree(bad, 20)


def test_tree_entry_cap(monkeypatch):
    import plugin_devkit.core.gitobjects as gitobjects

    monkeypatch.setattr(gitobjects, "MAX_TREE_ENTRIES", 1)
    with pytest.raises(LimitError):
        parse_tree(tree({"a": "a" * 40, "b": "b" * 40}), 20)


# ----------------------------------------------------------------- loose objects


def test_store_reads_loose_objects_and_files(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    commit = repo.commit_files({"plugin.json": '{"version": "1.0.0"}', "README.md": "# T\n"}, "c", repo.second)
    store = ObjectStore(repo.git_dir)
    assert store.kind(commit) == "commit" and store.read(commit)[0] == "commit"  # type: ignore[index]
    assert store.file_at(commit, "plugin.json") == b'{"version": "1.0.0"}'
    assert store.file_at(commit, "missing") is None
    assert store.read("d" * 40) is None and store.kind("d" * 40) is None and store.peel("d" * 40) is None
    with pytest.raises(ParseError, match="is missing"):
        store.file_at("d" * 40, "plugin.json")
    blob = store_object(repo.git_dir, "blob", b"x")
    with pytest.raises(ParseError, match="not a commit"):
        store.file_at(blob, "plugin.json")
    with pytest.raises(ParseError):
        store.read("nothex")
    with pytest.raises(ParseError):
        store.read("a" * 64)  # a SHA-256 id in a SHA-1 store
    with pytest.raises(ValueError):
        ObjectStore(repo.git_dir, 16)


def test_file_at_rejects_broken_trees(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    missing_tree = store_object(repo.git_dir, "commit", commit_body("e" * 40))
    store = ObjectStore(repo.git_dir)
    with pytest.raises(ParseError, match="tree"):
        store.file_at(missing_tree, "plugin.json")
    pointing_at_missing_blob = store_object(repo.git_dir, "tree", tree({"plugin.json": "e" * 40}))
    commit = store_object(repo.git_dir, "commit", commit_body(pointing_at_missing_blob))
    with pytest.raises(ParseError, match="blob"):
        store.file_at(commit, "plugin.json")
    directory = store_object(repo.git_dir, "tree", tree({"plugin.json": "e" * 40}, "40000"))
    commit = store_object(repo.git_dir, "commit", commit_body(directory))
    assert store.file_at(commit, "plugin.json") is None  # a folder named plugin.json is not the file


def test_file_at_follows_subfolders(tmp_path):
    # A plugin in a subfolder of its repository: its files are read there in every tag.
    repo = MockRepo(str(tmp_path / "repo"))
    files = {"sub/deeper/plugin.json": "{}", "sub/README.md": "# S\n", "top.txt": "t"}
    commit = repo.commit_files(files, "c", repo.second)
    store = ObjectStore(repo.git_dir)
    assert store.file_at(commit, "sub/deeper/plugin.json") == b"{}"
    assert store.file_at(commit, "sub/README.md") == b"# S\n"
    assert store.file_at(commit, "sub/missing.json") is None
    assert store.file_at(commit, "nope/plugin.json") is None
    assert store.file_at(commit, "top.txt/plugin.json") is None  # a file is not a folder
    assert store.file_at(commit, "sub") is None  # a folder is not a file
    for bad in ("", "sub//x", "../x", "./x", "sub/", "/".join(["a"] * 65)):
        with pytest.raises(ParseError, match="invalid path"):
            store.file_at(commit, bad)


def test_file_at_tells_missing_objects_from_corrupt_ones(tmp_path):
    # A partial clone (git clone --filter=blob:none) lacks blobs; that is not "no such file".
    repo = MockRepo(str(tmp_path / "repo"))
    store = ObjectStore(repo.git_dir)
    blob = store_object(repo.git_dir, "blob", b"x")
    folder = store_object(repo.git_dir, "tree", tree({"a": blob}))

    def commit_of(entries: dict[str, str], mode: str = "100644") -> str:
        return store_object(repo.git_dir, "commit", commit_body(store_object(repo.git_dir, "tree", tree(entries, mode))))

    missing = [
        ("d" * 40, "plugin.json", "commit"),
        (store_object(repo.git_dir, "commit", commit_body("e" * 40)), "plugin.json", "tree"),
        (commit_of({"plugin.json": "e" * 40}), "plugin.json", "blob"),
        (commit_of({"sub": "e" * 40}, "40000"), "sub/plugin.json", "sub"),
    ]
    for commit, path, message in missing:
        with pytest.raises(MissingObjectError, match=message):
            store.file_at(commit, path)
    corrupt = [
        (store_object(repo.git_dir, "commit", commit_body(blob)), "plugin.json", "not a tree"),
        (commit_of({"plugin.json": folder}), "plugin.json", "not a blob"),
        (commit_of({"sub": blob}, "40000"), "sub/plugin.json", "is a blob"),
    ]
    for commit, path, message in corrupt:
        with pytest.raises(ParseError, match=message) as info:
            store.file_at(commit, path)
        assert not isinstance(info.value, MissingObjectError)


class _Stop(Exception):
    """Stands in for the plugin's JobCancelled."""


def _stop() -> None:
    raise _Stop()


def test_apply_delta_polls_its_check_during_long_deltas():
    # Millions of 1-byte copy instructions take seconds; the cancellation check must run meanwhile.
    count = CHECK_EVERY * 2 + 5
    delta = delta_size(1) + delta_size(count) + b"\x91\x00\x01" * count
    calls: list[int] = []
    assert apply_delta(b"x", delta, check=lambda: calls.append(1)) == b"x" * count
    assert len(calls) == 2
    with pytest.raises(_Stop):
        apply_delta(b"x", delta, check=_stop)
    assert apply_delta(b"x", delta) == b"x" * count  # no check: unchanged


def test_object_store_check_runs_per_delta_link_and_can_stop_a_read(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    text = b"line\n" * 200
    base = builder.add("blob", text)
    first = builder.add_ofs_delta(base, text + b"one\n")
    second = builder.add_ofs_delta(first, text + b"two\n")
    builder.write(repo.git_dir)
    calls: list[int] = []
    store = ObjectStore(repo.git_dir, check=lambda: calls.append(1))
    assert store.read(base) == ("blob", text) and calls == []  # no delta, no call
    assert store.read(second) == ("blob", text + b"two\n") and len(calls) == 2
    with pytest.raises(_Stop):
        ObjectStore(repo.git_dir, check=_stop).read(second)


def test_release_check_can_be_stopped_inside_a_long_packed_read(tmp_path):
    root = str(tmp_path / "r")
    write_plugin(root, workflow=None)
    repo = MockRepo(root)
    builder = PackBuilder()
    with open(os.path.join(root, "plugin.json"), "rb") as handle:
        manifest = handle.read()
    base = builder.add("blob", manifest + b" ")
    blob = builder.add_ofs_delta(base, manifest)
    commit = builder.add("commit", commit_body(builder.add("tree", tree({"plugin.json": blob})), "release", repo.second))
    builder.write(repo.git_dir)
    repo.lightweight_tag("release-1", commit)
    texts: list[str] = []
    check_release_ready(root, progress=texts.append)
    assert texts.count("tag release-1") >= 2  # once for the tag, again while the delta is applied

    def stop_after_the_tag(text: str) -> None:
        texts.append(text)
        if texts.count(text) > 1:
            raise _Stop()

    texts.clear()
    with pytest.raises(_Stop):
        check_release_ready(root, progress=stop_after_the_tag)


def test_oversized_and_unreadable_loose_objects(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    blob = store_object(repo.git_dir, "blob", b"x" * 1000)
    store = ObjectStore(repo.git_dir)
    with pytest.raises(LimitError):
        store.read(blob, limit=100)
    path = os.path.join(repo.git_dir, "objects", blob[:2], blob[2:])
    os.remove(path)
    os.makedirs(path)  # a directory where the object file should be: not a file, so not found
    assert store.read(blob) is None


# --------------------------------------------------------------------- packs


@pytest.mark.parametrize(("version", "large_offsets"), [(1, False), (2, False), (2, True)], ids=["v1", "v2", "v2-64bit"])
def test_packed_objects_with_deltas(tmp_path, version, large_offsets):
    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    text = b"line\n" * 200
    base = builder.add("blob", text)
    first = builder.add_ofs_delta(base, text + b"one more\n")
    second = builder.add_ofs_delta(first, text + b"one more\nand another\n")  # a delta of a delta
    by_ref = builder.add_ref_delta(base, b"prefix " + text)
    readme = builder.add("blob", b"# Packed\n")
    root = builder.add("tree", tree({"README.md": readme, "plugin.json": second}))
    commit = builder.add("commit", commit_body(root, "packed"))
    tag = builder.add("tag", tag_body(commit, "1.0.0"))
    builder.write(repo.git_dir, version=version, large_offsets=large_offsets)
    store = ObjectStore(repo.git_dir)
    for oid, (kind, body) in builder.bodies.items():
        assert store.read(oid) == (kind, body)
    assert store.kind(tag) == "tag" and store.peel(tag) == commit
    assert store.file_at(commit, "plugin.json") == text + b"one more\nand another\n"
    assert store.file_at(commit, "README.md") == b"# Packed\n"
    assert store.read(by_ref) == ("blob", b"prefix " + text)
    assert store.read("0" * 40) is None and store.read("f" * 40) is None  # fan-out edges


def test_ref_delta_against_a_loose_base_and_missing_bases(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    loose = store_object(repo.git_dir, "blob", b"loose base\n")
    builder = PackBuilder()
    thin = builder.add_ref_delta(loose, b"loose base\nplus\n", kind="blob", base_body=b"loose base\n")
    orphan = builder.add_ref_delta("e" * 40, b"orphan", kind="blob", base_body=b"")
    builder.write(repo.git_dir)
    store = ObjectStore(repo.git_dir)
    assert store.read(thin) == ("blob", b"loose base\nplus\n")
    with pytest.raises(ParseError, match="delta base"):
        store.read(orphan)


def test_corrupt_packs_are_parse_errors(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    blob = builder.add("blob", b"payload " * 50)
    pack_path, index_path = builder.write(repo.git_dir)
    with open(pack_path, "rb") as handle:
        pack = handle.read()
    with open(index_path, "rb") as handle:
        index = handle.read()

    def check(new_pack: bytes, new_index: bytes, match: str | None = None) -> None:
        write_file(pack_path, new_pack)
        write_file(index_path, new_index)
        with pytest.raises(ParseError, match=match):
            ObjectStore(repo.git_dir).read(blob)

    check(pack[:20], index, "truncated")  # the object is cut off
    check(pack[:12] + bytes([0x00]) + pack[13:], index, "invalid object type 0")
    check(pack[:12] + bytes([pack[12] | 0x80]) + b"\xff" * 20, index)  # endless size varint
    check(pack[:14] + b"\x00" * 40 + pack[54:], index, "zlib")  # deflate data destroyed
    check(pack, index[:600], "truncated")
    check(pack, index[: 8 + 1024 + 10], "shorter than its object count")
    check(pack, index[:4] + (3).to_bytes(4, "big") + index[8:], "version 3")
    bad_fanout = bytearray(index)
    bad_fanout[8:12] = (5).to_bytes(4, "big")  # larger than the next entry: not monotonic
    check(pack, bytes(bad_fanout), "monotonic")
    wrong_offset = bytearray(index)
    offsets_at = 8 + 1024 + 20 + 4
    wrong_offset[offsets_at : offsets_at + 4] = (5).to_bytes(4, "big")  # inside the pack header
    check(pack, bytes(wrong_offset), "invalid pack offset")
    missing_large = bytearray(index)
    missing_large[offsets_at : offsets_at + 4] = (0x80000007).to_bytes(4, "big")
    check(pack, bytes(missing_large), "64-bit offset")
    # A packed object whose contents do not hash to its id is reported as corrupt.
    other = PackBuilder()
    other.add("blob", b"payload " * 50)
    forged = other.pack_bytes().replace(zlib.compress(b"payload " * 50), zlib.compress(b"PAYLOAD " * 50))
    check(forged, other.index_bytes(forged), "corrupt")


def test_wrong_sizes_and_deep_delta_chains(tmp_path, monkeypatch):
    import plugin_devkit.core.gitobjects as gitobjects

    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    current = builder.add("blob", b"0")
    for index in range(5):
        current = builder.add_ofs_delta(current, b"0" + str(index).encode() * 3)
    builder.write(repo.git_dir)
    store = ObjectStore(repo.git_dir)
    assert store.read(current) is not None
    monkeypatch.setattr(gitobjects, "MAX_DELTA_DEPTH", 2)
    with pytest.raises(LimitError):
        ObjectStore(repo.git_dir).read(current)
    with pytest.raises(LimitError):
        ObjectStore(repo.git_dir).read(current, limit=1)


def test_inflated_size_must_match_the_header(tmp_path):
    from devkit_helpers import _pack_header  # type: ignore[attr-defined]

    repo = MockRepo(str(tmp_path / "repo"))
    for declared, match in ((3, "more than its declared size"), (50, "less than its declared size")):
        builder = PackBuilder()
        oid = builder.add("blob", b"0123456789")
        builder.entries[0] = (oid, _pack_header(3, declared) + zlib.compress(b"0123456789"))
        pack_path, index_path = builder.write(repo.git_dir, name="sizes")
        with pytest.raises(ParseError, match=match):
            ObjectStore(repo.git_dir).read(oid)
        os.remove(pack_path)
        os.remove(index_path)


def test_ofs_delta_pointing_outside_the_pack(tmp_path):
    from devkit_helpers import _pack_header, git_varint  # type: ignore[attr-defined]

    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    oid = builder.add("blob", b"x")
    builder.entries[0] = (oid, _pack_header(6, 4) + git_varint(500) + zlib.compress(b"\x00\x01\x01x"))
    builder.write(repo.git_dir)
    with pytest.raises(ParseError, match="outside the pack"):
        ObjectStore(repo.git_dir).read(oid)


def test_self_referencing_ref_delta_fails_at_once(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    top = _self_referencing_bomb(builder)
    builder.write(repo.git_dir)
    raised, peak = _peak_while(lambda: ObjectStore(repo.git_dir).read(top))
    assert isinstance(raised, ParseError) and not isinstance(raised, LimitError), raised
    assert "its own delta base" in str(raised)
    assert peak < 64 * MIB  # the cycle is caught before it is unrolled 64 times


def test_long_delta_chains_hit_the_caps_with_bounded_memory(tmp_path, monkeypatch):
    import plugin_devkit.core.gitobjects as gitobjects

    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    current = builder.add("blob", b"base")
    for index in range(66):
        current = builder.add_ofs_delta(current, b"link %d" % index, delta=bytes(MIB))
    builder.write(repo.git_dir)
    raised, peak = _peak_while(lambda: ObjectStore(repo.git_dir).read(current))
    assert isinstance(raised, LimitError) and "delta chain" in str(raised), raised
    assert peak < 128 * MIB
    # The inflated data one read may hold, and the total over one store, are capped as well.
    monkeypatch.setattr(gitobjects, "MAX_INFLATED_PER_READ", 4 * MIB)
    with pytest.raises(LimitError, match="inflates more than"):
        ObjectStore(repo.git_dir).read(current)
    monkeypatch.setattr(gitobjects, "MAX_INFLATED_PER_READ", 256 * MIB)
    monkeypatch.setattr(gitobjects, "MAX_INFLATED_PER_STORE", 8 * MIB)
    with pytest.raises(LimitError, match="repository's objects inflate"):
        ObjectStore(repo.git_dir).read(current)


def test_ref_delta_chains_share_the_depth_cap(tmp_path, monkeypatch):
    import plugin_devkit.core.gitobjects as gitobjects

    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    current = builder.add("blob", b"0")
    for index in range(4):
        current = builder.add_ref_delta(current, b"0" + str(index).encode() * 3)
    builder.write(repo.git_dir)
    assert ObjectStore(repo.git_dir).read(current) == builder.bodies[current]
    monkeypatch.setattr(gitobjects, "MAX_DELTA_DEPTH", 2)
    with pytest.raises(LimitError):
        ObjectStore(repo.git_dir).read(current)


def test_huge_64_bit_pack_offsets_are_parse_errors(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    blob = builder.add("blob", b"payload " * 50)
    pack = builder.pack_bytes()
    index = builder.index_bytes(pack, large_offsets=True)
    for value in (0xFFFFFFFFFFFFFFF0, 1 << 63, len(pack)):
        _write_pack(repo.git_dir, pack, _with_large_offset(builder, index, blob, value))
        with pytest.raises(ParseError, match="beyond the end of the pack"):
            ObjectStore(repo.git_dir).read(blob)


@pytest.mark.parametrize("damage", ["self-referencing delta", "huge pack offset"])
def test_release_check_reports_broken_tag_objects(tmp_path, damage):
    root = str(tmp_path / "r")
    write_plugin(root)
    repo = MockRepo(root)
    builder = PackBuilder()
    if damage == "self-referencing delta":
        target = _self_referencing_bomb(builder)
        builder.write(repo.git_dir)
    else:
        target = builder.add("blob", b"payload " * 50)
        pack = builder.pack_bytes()
        index = builder.index_bytes(pack, large_offsets=True)
        _write_pack(repo.git_dir, pack, _with_large_offset(builder, index, target, 0xFFFFFFFFFFFFFFF0))
    repo.lightweight_tag("v1.0.0", target)
    assert [issue.code for issue in check_release_ready(root)] == ["release-tag-unresolved"]


def test_alternates(tmp_path):
    shared = MockRepo(str(tmp_path / "shared"))
    blob = store_object(shared.git_dir, "blob", b"shared object")
    builder = PackBuilder()
    packed = builder.add("blob", b"shared and packed")
    builder.write(shared.git_dir)
    borrower = MockRepo(str(tmp_path / "borrower"))
    write_file(
        os.path.join(borrower.git_dir, "objects", "info", "alternates"),
        "# comment\n\n" + os.path.relpath(os.path.join(shared.git_dir, "objects"), os.path.join(borrower.git_dir, "objects"))
        + "\n/does/not/exist\n\"quoted/path\"\n",
    )
    store = ObjectStore(borrower.git_dir)
    assert store.read(blob) == ("blob", b"shared object") and store.read(packed) == ("blob", b"shared and packed")
    assert len(store.directories) == 2
    assert store.truncated == ["at least 1 quoted alternates entries were not read"]
    # Alternates that point back at each other do not loop.
    write_file(os.path.join(shared.git_dir, "objects", "info", "alternates"), os.path.join(borrower.git_dir, "objects") + "\n")
    assert len(ObjectStore(borrower.git_dir).directories) == 2


def test_sha256_packs(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"), hex_length=64)
    builder = PackBuilder(64)
    blob = builder.add("blob", b"sha256 world")
    delta = builder.add_ref_delta(blob, b"sha256 world!")
    builder.write(repo.git_dir)
    store = ObjectStore(repo.git_dir, 32)
    assert store.read(delta) == ("blob", b"sha256 world!")


def test_fuzz_packs_and_indexes_only_raise_parse_errors(tmp_path):
    rng = random.Random(42)
    repo = MockRepo(str(tmp_path / "repo"))
    builder = PackBuilder()
    base = builder.add("blob", b"fuzz " * 40)
    delta = builder.add_ofs_delta(base, b"fuzz " * 41)
    pack = builder.pack_bytes()
    index = builder.index_bytes(pack)
    large_index = builder.index_bytes(pack, large_offsets=True)
    directory = os.path.join(repo.git_dir, "objects", "pack")
    written: dict[str, bytes] = {}

    def write_if_changed(name: str, data: bytes) -> None:
        if written.get(name) != data:  # half of the files stay the same: skip rewriting them
            write_file(os.path.join(directory, name), data)
            written[name] = data

    for iteration in range(FUZZ_ITERATIONS):
        source_index = large_index if iteration % 4 >= 2 else index
        mutated_pack = mutate_bytes(rng, pack, edits=4) if iteration % 2 else pack
        if iteration % 2:
            mutated_index = source_index
        elif source_index is large_index and rng.random() < 0.5:
            value = rng.choice([rng.getrandbits(64), rng.getrandbits(16), 1 << 63, (1 << 64) - 16, len(pack)])
            mutated_index = _with_large_offset(builder, large_index, rng.choice([base, delta]), value)
        else:
            mutated_index = mutate_bytes(rng, source_index, edits=4)
        write_if_changed("pack-fuzz.pack", mutated_pack)
        write_if_changed("pack-fuzz.idx", mutated_index)
        store = ObjectStore(repo.git_dir)
        for oid in (base, delta):
            try:
                result = store.read(oid)
            except ParseError:
                continue
            assert result is None or result == builder.bodies[oid]  # never wrong data: ids are verified


def test_fuzz_object_parsers_only_raise_parse_errors():
    rng = random.Random(4242)
    tree_body = tree({"plugin.json": "a" * 40, "README.md": "b" * 40, "LICENSE": "c" * 40})
    commit = commit_body("c" * 40, "fuzz", "d" * 40)
    tag = tag_body("d" * 40, "1.0.0")
    base = b"line\n" * 40
    ops = copy_op(0, len(base)) + insert_ops(b"more\n")
    delta = delta_size(len(base)) + delta_size(len(base) + 5) + ops
    assert apply_delta(base, delta) == base + b"more\n"
    for _ in range(FUZZ_ITERATIONS):
        try:
            for mode, name, oid in parse_tree(mutate_bytes(rng, tree_body), 20):
                assert mode.isdigit() and name and b"/" not in name and len(oid) == 40
        except ParseError:
            pass
        try:
            assert len(parse_commit_tree(mutate_bytes(rng, commit))) in (40, 64)
        except ParseError:
            pass
        try:
            target, kind = parse_tag_object(mutate_bytes(rng, tag))
            assert len(target) in (40, 64) and kind in ("commit", "tree", "blob", "tag")
        except ParseError:
            pass
        if rng.random() < 0.5:
            mutated = mutate_bytes(rng, delta)
        else:  # inflated length fields
            mutated = delta_size(rng.choice([len(base), rng.getrandbits(20)])) + delta_size(rng.getrandbits(40)) + ops
        try:
            assert len(apply_delta(base, mutated, limit=1 << 16)) <= 1 << 16
        except ParseError:
            pass


# ------------------------------------------------------------------- real git


def _git(cwd: str, *args: str) -> str:
    empty_config = os.path.join(os.path.dirname(cwd), "empty.gitconfig")
    if not os.path.exists(empty_config):
        write_file(empty_config, "")
    environment = dict(os.environ)
    environment.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=empty_config,
        GIT_AUTHOR_NAME="Jane Doe",
        GIT_AUTHOR_EMAIL="jane@example.com",
        GIT_COMMITTER_NAME="Jane Doe",
        GIT_COMMITTER_EMAIL="jane@example.com",
    )
    command = [GIT or "git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-c", "core.autocrlf=false", *args]
    result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, timeout=120, check=True)
    return result.stdout.strip()


@pytest.mark.skipif(GIT is None, reason="git is not installed")
@pytest.mark.skipif(
    not os.environ.get("PLUGIN_DEVKIT_REAL_BINARIES"),
    reason="opt-in (PLUGIN_DEVKIT_REAL_BINARIES=1): drives the uncontrolled system git; the synthetic repository tests cover the parsers",
)
@pytest.mark.parametrize("offset_deltas", [True, False], ids=["ofs-delta", "ref-delta"])
def test_against_real_git_packs(tmp_path, offset_deltas):
    root = str(tmp_path / "real")
    os.makedirs(root)
    _git(root, "init", "-q", "-b", "main")
    for number in range(6):
        write_file(os.path.join(root, "plugin.json"), '{"version": "1.0.%d", "text": "%s"}\n' % (number, "lorem " * 300))
        write_file(os.path.join(root, "README.md"), "# Tool\n" + "line\n" * (100 + number))
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", f"commit {number}")
        _git(root, "tag", "-a", f"1.0.{number}", "-m", "release")
    _git(root, "-c", f"repack.useDeltaBaseOffset={'true' if offset_deltas else 'false'}", "repack", "-a", "-d", "-f", "-q", "--depth=50", "--window=50")
    _git(root, "prune-packed")
    assert not [name for name in os.listdir(os.path.join(root, ".git", "objects")) if len(name) == 2]
    store = ObjectStore(os.path.join(root, ".git"))
    for number in range(6):
        tag = _git(root, "rev-parse", f"refs/tags/1.0.{number}")
        commit = store.peel(tag)
        assert commit == _git(root, "rev-parse", f"1.0.{number}^{{commit}}")
        manifest = store.file_at(commit, "plugin.json")
        assert manifest is not None and manifest.decode().startswith('{"version": "1.0.%d"' % number)
        assert store.file_at(commit, "README.md") == ("# Tool\n" + "line\n" * (100 + number)).encode()
    # A shared clone borrows its objects through objects/info/alternates.
    clone = str(tmp_path / "clone")
    _git(str(tmp_path), "clone", "-q", "--shared", root, clone)
    borrowed = ObjectStore(os.path.join(clone, ".git"))
    assert borrowed.peel(_git(clone, "rev-parse", "refs/tags/1.0.5")) == _git(clone, "rev-parse", "HEAD")


def test_dropped_alternates_and_packs_are_recorded(tmp_path, monkeypatch):
    shared = MockRepo(str(tmp_path / "shared"))
    builder = PackBuilder()
    packed = builder.add("blob", b"in the second pack")
    builder.write(shared.git_dir)
    first = PackBuilder()
    first.add("blob", b"in the first pack")
    first.write(shared.git_dir)
    borrower = MockRepo(str(tmp_path / "borrower"))
    write_file(os.path.join(borrower.git_dir, "objects", "info", "alternates"), os.path.join(shared.git_dir, "objects") + "\n")
    assert ObjectStore(borrower.git_dir).truncated == []
    monkeypatch.setattr(gitobjects, "MAX_ALTERNATES", 0)
    store = ObjectStore(borrower.git_dir)
    assert store.truncated == ["at least 1 alternate object folders past the cap of 0 were not read"]
    assert store.read(packed) is None  # looks missing: the note above says why
    monkeypatch.setattr(gitobjects, "MAX_ALTERNATES", 16)
    monkeypatch.setattr(gitobjects, "MAX_PACKS", 1)
    store = ObjectStore(shared.git_dir)
    store.packs()
    assert store.truncated == ["at least 1 pack files past the cap of 1 were not read"]
    write_file(os.path.join(borrower.git_dir, "objects", "info", "alternates"), b"x" * (64 << 10) + b"y")
    (note,) = ObjectStore(borrower.git_dir).truncated
    assert note.startswith("the alternates file ") and "so its object folders were not read" in note
