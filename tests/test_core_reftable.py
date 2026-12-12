"""The reftable ref format and the git config file, checked against git itself."""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import time
import tracemalloc
import zlib

import pytest
from devkit_helpers import FUZZ_ITERATIONS, MockRepo, git_varint, mutate_bytes, reftable_bytes, write_file

from plugin_devkit.core.errors import LimitError, ParseError
from plugin_devkit.core.gitrefs import (
    ReftableRef,
    parse_git_config,
    parse_reftable,
    peel,
    read_refs,
    read_reftable_stack,
)

A = "a" * 40
B = "b" * 40
C = "c" * 40
GIT = shutil.which("git")


# ------------------------------------------------------------------- git config


def test_parse_git_config():
    data = (
        b"# comment\n[core]\n\trepositoryformatversion = 1\n\tbare\n"
        b'[Extensions]\n\trefStorage = "reftable" ; comment\n'
        b'[remote "origin"]\n\turl = https://example.com/x.git # comment\n\tpath = "a\\\\b\\"c\\td"\n'
        b"[section] key = inline\n; another comment\n=junk\n"
    )
    config = parse_git_config(data)
    assert config["core.repositoryformatversion"] == "1" and config["core.bare"] == "true"
    assert config["extensions.refstorage"] == "reftable"
    assert config["remote.origin.url"] == "https://example.com/x.git"
    assert config["remote.origin.path"] == 'a\\b"c\td'
    assert config["section.key"] == "inline"
    with pytest.raises(ParseError):
        parse_git_config(b"[broken\n")
    with pytest.raises(LimitError):
        parse_git_config(b"#" * ((1 << 20) + 1))
    assert parse_git_config(b"key = before any section\n") == {}
    assert parse_git_config(b"[a]\n[b] # only a comment\n") == {}


# -------------------------------------------------------------------- reftable


def test_reftable_known_layout():
    # The layout git writes: the first ref block shares its block with the 24-byte file header.
    table = reftable_bytes([[("HEAD", "symref", "refs/heads/main", ""), ("refs/heads/main", "id", A, "")]])
    assert table[:5] == b"REFT\x01" and table[24:25] == b"r"
    assert parse_reftable(table) == {
        "HEAD": ReftableRef("symref", "refs/heads/main", ""),
        "refs/heads/main": ReftableRef("id", A, ""),
    }


def test_reftable_records_and_blocks():
    records = [
        ("HEAD", "symref", "refs/heads/main", ""),
        ("refs/heads/main", "id", A, ""),
        ("refs/tags/v1.0.0", "id", B, C),
        ("refs/tags/v1.1.0", "id", C, ""),
        ("refs/tags/v2", "deletion", "", ""),
    ]
    refs = parse_reftable(reftable_bytes([records]))
    assert refs["refs/tags/v1.0.0"] == ReftableRef("id", B, C) and refs["refs/tags/v2"].kind == "deletion"
    two_blocks = reftable_bytes([records[:2], records[2:]], block_size=256)
    assert parse_reftable(two_blocks) == refs  # padding skipped, the second block read
    sha256 = reftable_bytes([[("refs/tags/x", "id", "c" * 64, "")]], version=2, hash_id=b"s256")
    assert parse_reftable(sha256)["refs/tags/x"].value == "c" * 64
    with pytest.raises(ParseError, match="hash id"):
        parse_reftable(reftable_bytes([[("refs/tags/x", "id", A, "")]], version=2, hash_id=b"md5!"))


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda data: b"XXXX" + data[4:], "REFT"),
        (lambda data: data[:4] + b"\x03" + data[5:], "version 3"),
        (lambda data: data[:30], "shorter"),
        (lambda data: data[:-1] + bytes([data[-1] ^ 1]), "checksum"),
        (lambda data: data[:-68] + b"Y" + data[-67:], "repeat the header"),
    ],
)
def test_reftable_rejects_bad_files(mutate, message):
    data = reftable_bytes([[("refs/tags/v1", "id", A, "")]])
    with pytest.raises(ParseError, match=message):
        parse_reftable(mutate(data))


def _table(body: bytes, restarts: int = 1) -> bytes:
    header = b"REFT\x01\x00\x00\x00" + (1).to_bytes(8, "big") + (1).to_bytes(8, "big")
    restart = (28).to_bytes(3, "big") * restarts + restarts.to_bytes(2, "big")
    block = b"r" + (24 + 4 + len(body) + len(restart)).to_bytes(3, "big") + body + restart
    footer = header + b"\x00" * 40
    return header + block + footer + zlib.crc32(footer).to_bytes(4, "big")


NAME = b"refs/tags/x"
GOOD = git_varint(0) + git_varint((len(NAME) << 3) | 1) + NAME + git_varint(0)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (GOOD + b"\x00" * 5, "truncated object id"),
        (git_varint(5) + git_varint((1 << 3) | 1) + b"x" + git_varint(0) + bytes(20), "corrupt ref record"),
        (git_varint(0) + git_varint((len(NAME) << 3) | 5) + NAME + git_varint(0), "unknown ref value type"),
        (git_varint(0) + git_varint((len(NAME) << 3) | 3) + NAME + git_varint(0) + git_varint(9) + b"ab", "truncated symbolic"),
        (git_varint(0) + git_varint((1 << 3) | 1) + b"\xff" + git_varint(0) + bytes(20), "not UTF-8"),
        (git_varint(0) + git_varint((len(NAME) << 3) | 3) + NAME + git_varint(0) + git_varint(1) + b"\xff", "not UTF-8"),
        (b"\x80", "varint"),
        (b"\xff" * 12, "varint"),
    ],
)
def test_reftable_rejects_bad_records(body, message):
    with pytest.raises(ParseError, match=message):
        parse_reftable(_table(body))


def test_reftable_restart_table_and_block_length():
    with pytest.raises(ParseError, match="restart table"):
        parse_reftable(_table(GOOD + bytes(20), restarts=0))
    data = bytearray(reftable_bytes([[("refs/tags/a", "id", A, "")]]))
    data[25:28] = (5000).to_bytes(3, "big")
    with pytest.raises(ParseError, match="invalid length"):
        parse_reftable(bytes(data))


def test_reftable_caps(monkeypatch):
    import plugin_devkit.core.gitrefs as gitrefs

    data = reftable_bytes([[("refs/tags/a", "id", A, ""), ("refs/tags/b", "id", B, "")]])
    monkeypatch.setattr(gitrefs, "MAX_REFS", 1)
    with pytest.raises(LimitError):
        parse_reftable(data)
    monkeypatch.setattr(gitrefs, "MAX_REFTABLE", 10)
    with pytest.raises(LimitError):
        parse_reftable(data)


def _deletions(count: int, grow: bool) -> bytes:
    """``count`` deletion records that each extend the previous name by one byte, or that all reuse one name."""
    body = bytearray(git_varint(0) + git_varint((1 << 3) | 0) + b"a" + git_varint(0))
    for index in range(1, count):
        prefix = index if grow else 1
        body += git_varint(prefix) + git_varint(((1 if grow else 0) << 3) | 0) + (b"a" if grow else b"") + git_varint(0)
    return bytes(body)


def test_reftable_names_growing_by_prefix_compression_are_capped():
    data = _table(_deletions(20_000, grow=True))  # about 0.1 MB that would build 200 MB of names
    tracemalloc.start()
    started = time.perf_counter()
    try:
        with pytest.raises(LimitError, match="longer than 1024 bytes"):
            parse_reftable(data)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    # A generous bound: only a quadratic (or worse) regression takes this long, even on a busy shared CI runner.
    assert time.perf_counter() - started < 30
    assert peak < 16 << 20
    assert len(parse_reftable(_table(_deletions(1024, grow=True)))) == 1024  # names up to the cap are kept


def test_reftable_record_count_is_capped(monkeypatch):
    import plugin_devkit.core.gitrefs as gitrefs

    monkeypatch.setattr(gitrefs, "MAX_REFTABLE_RECORDS", 10)
    assert list(parse_reftable(_table(_deletions(10, grow=False)))) == ["a"]
    with pytest.raises(LimitError, match="more than 10 ref records"):
        parse_reftable(_table(_deletions(11, grow=False)))


def test_reftable_stack_shares_one_record_budget(tmp_path, monkeypatch):
    import plugin_devkit.core.gitrefs as gitrefs

    tables = [_table(_deletions(6, grow=False)), _table(_deletions(6, grow=False))]
    repo = _reftable_repo(str(tmp_path / "repo"), tables)
    directory = os.path.join(repo.git_dir, "reftable")
    assert read_reftable_stack(directory) == {}  # every record is a deletion
    monkeypatch.setattr(gitrefs, "MAX_REFTABLE_RECORDS", 10)
    for table in tables:
        assert parse_reftable(table) == {"a": ReftableRef("deletion", "", "")}  # each table alone fits
    with pytest.raises(LimitError, match="ref records"):
        read_reftable_stack(directory)


def _growing_records(rng: random.Random) -> bytes:
    """Random records with growing, reused or impossible prefixes and inflated suffix lengths."""
    body = bytearray()
    length = 0
    for _ in range(rng.randrange(1, 120)):
        prefix = rng.choice([length, length, length + 1, rng.randrange(0, length + 2)])
        declared = rng.choice([0, 1, 1, 7, rng.randrange(0, 1 << 12), rng.getrandbits(30)])
        present = declared if rng.random() < 0.9 else rng.randrange(0, declared + 1)
        value_type = rng.choice([0, 0, 1, 3, 4])
        body += git_varint(prefix) + git_varint((declared << 3) | value_type) + b"a" * min(present, 2048) + git_varint(0)
        if value_type == 1:
            body += bytes(rng.choice([20, 20, 5]))
        elif value_type == 3:
            body += git_varint(rng.choice([4, rng.getrandbits(24)])) + b"refs"
        length = min(prefix, length) + declared
    return bytes(body)


def test_fuzz_reftable_only_raises_parse_errors():
    rng = random.Random(42)
    seed = reftable_bytes(
        [[("HEAD", "symref", "refs/heads/main", ""), ("refs/heads/main", "id", A, ""), ("refs/tags/v1", "id", B, C)]]
    )
    for iteration in range(FUZZ_ITERATIONS):
        if iteration % 3 == 2:
            data = _table(_growing_records(rng), restarts=rng.choice([1, 1, 2]))
        else:
            data = mutate_bytes(rng, seed, edits=4)
        # Fix the checksum half of the time so the record parser itself is exercised.
        if rng.random() < 0.5 and len(data) > 72:
            footer = data[-68:-4]
            data = data[:-4] + zlib.crc32(footer).to_bytes(4, "big")
        try:
            parse_reftable(data)
        except ParseError:
            pass


def test_fuzz_reftable_stacks_only_raise_parse_errors(monkeypatch):
    import plugin_devkit.core.gitrefs as gitrefs

    rng = random.Random(4711)
    directory = os.path.join("repo", ".git", "reftable")
    seed = reftable_bytes([[("HEAD", "symref", "refs/heads/main", ""), ("refs/tags/v1", "id", B, C)]])
    files: dict[str, bytes] = {}

    def read_from_memory(path: str, limit: int) -> bytes:
        # The stack is served from memory: 2000 stacks of files would make the run slow, not stronger.
        data = files[os.path.basename(path)]
        if len(data) > limit:
            raise LimitError(f"{os.path.basename(path)} is larger than {limit} bytes")
        return data

    monkeypatch.setattr(gitrefs, "read_capped", read_from_memory)
    for _ in range(FUZZ_ITERATIONS):
        files.clear()
        names = []
        for index in range(rng.randrange(1, 4)):
            if rng.random() < 0.5:
                table = _table(_growing_records(rng))
            else:
                table = mutate_bytes(rng, seed, edits=3)
                if rng.random() < 0.5 and len(table) > 72:
                    table = table[:-4] + zlib.crc32(table[-68:-4]).to_bytes(4, "big")
            name = f"0x{index + 1:012x}-0x{index + 1:012x}-{index:08x}.ref"
            files[name] = table
            names.append(name)
        rng.shuffle(names)
        files["tables.list"] = "".join(name + "\n" for name in names * rng.choice([1, 1, 2])).encode("ascii")
        try:
            refs = read_reftable_stack(directory)
        except ParseError:
            continue
        assert all(record.kind in ("id", "symref") for record in refs.values())


def test_fuzz_git_config_only_raises_parse_errors():
    rng = random.Random(1717)
    seed = (
        b'[core]\n\tbare = false\n[remote "origin"]\n\turl = "https://example.com/x.git" ; c\n'
        b"\ttagOpt = --no-tags\n[extensions]\n\trefStorage = reftable\n"
    )
    for _ in range(FUZZ_ITERATIONS):
        data = mutate_bytes(rng, seed, edits=6) if rng.random() < 0.8 else bytes(rng.getrandbits(8) for _ in range(40))
        try:
            config = parse_git_config(data)
        except ParseError:
            continue
        assert all(type(key) is str and type(value) is str for key, value in config.items())


# ---------------------------------------------------------- reftable repositories


def _reftable_repo(root: str, tables: list[bytes]) -> MockRepo:
    repo = MockRepo(root)
    shutil.rmtree(os.path.join(repo.git_dir, "refs"))
    write_file(os.path.join(repo.git_dir, "config"), "[core]\n\trepositoryformatversion = 1\n[extensions]\n\trefStorage = reftable\n")
    write_file(os.path.join(repo.git_dir, "HEAD"), "ref: refs/heads/.invalid\n")
    names = []
    for index, table in enumerate(tables):
        name = f"0x{index + 1:012x}-0x{index + 1:012x}-{index:08x}.ref"
        write_file(os.path.join(repo.git_dir, "reftable", name), table)
        names.append(name)
    write_file(os.path.join(repo.git_dir, "reftable", "tables.list"), "".join(name + "\n" for name in names))
    return repo


def test_reftable_repository(tmp_path):
    probe = MockRepo(str(tmp_path / "probe"))
    tag = probe.annotated_tag("v1.0.0", probe.second, loose_ref=False)
    first = reftable_bytes(
        [
            [
                ("HEAD", "symref", "refs/heads/main", ""),
                ("refs/heads/main", "id", probe.first, ""),
                ("refs/tags/old", "id", probe.first, ""),
                ("refs/tags/v1.0.0", "id", tag, probe.second),
            ]
        ]
    )
    second = reftable_bytes(
        [
            [
                ("refs/heads/main", "id", probe.second, ""),
                ("refs/tags/link", "symref", "refs/heads/main", ""),
                ("refs/tags/old", "deletion", "", ""),
            ]
        ]
    )
    repo = _reftable_repo(str(tmp_path / "probe"), [first, second])
    refs = read_refs(repo.root)
    assert refs is not None and refs.backend == "reftable"
    assert (refs.head_ref, refs.head) == ("refs/heads/main", probe.second)
    assert dict(refs.tags) == {"v1.0.0": tag} and dict(refs.peeled) == {"v1.0.0": probe.second}
    assert refs.problems == ("ignored the symbolic tag ref 'link'",)
    write_file(os.path.join(repo.git_dir, "reftable", "tables.list"), "../escape.ref\n")
    with pytest.raises(ParseError, match="invalid table"):
        read_refs(repo.root)
    write_file(os.path.join(repo.git_dir, "reftable", "tables.list"), "x.ref\n" * 200)
    with pytest.raises(LimitError):
        read_refs(repo.root)


def test_reftable_head_variants(tmp_path):
    detached = _reftable_repo(str(tmp_path / "detached"), [reftable_bytes([[("HEAD", "id", A, "")]])])
    assert read_refs(detached.root).head == A  # type: ignore[union-attr]
    unborn = _reftable_repo(str(tmp_path / "unborn"), [reftable_bytes([[("HEAD", "symref", "refs/heads/main", "")]])])
    refs = read_refs(unborn.root)
    assert refs is not None and (refs.head_ref, refs.head) == ("refs/heads/main", None)
    loop = _reftable_repo(
        str(tmp_path / "loop"),
        [reftable_bytes([[("HEAD", "symref", "refs/heads/a", ""), ("refs/heads/a", "symref", "refs/heads/a", "")]])],
    )
    with pytest.raises(LimitError):
        read_refs(loop.root)
    bad = _reftable_repo(str(tmp_path / "bad"), [reftable_bytes([[("HEAD", "symref", "refs/heads/a..b", "")]])])
    with pytest.raises(ParseError):
        read_refs(bad.root)
    headless = _reftable_repo(str(tmp_path / "headless"), [reftable_bytes([[("refs/heads/a", "id", A, "")]])])
    with pytest.raises(ParseError, match="no HEAD"):
        read_refs(headless.root)
    missing = _reftable_repo(str(tmp_path / "missing"), [])
    shutil.rmtree(os.path.join(missing.git_dir, "reftable"))
    with pytest.raises(ParseError, match="no reftable directory"):
        read_refs(missing.root)
    write_file(os.path.join(missing.git_dir, "config"), "[extensions]\n\trefStorage = weird\n")
    with pytest.raises(ParseError, match="unknown ref storage"):
        read_refs(missing.root)


def test_reftable_is_detected_without_a_config(tmp_path):
    repo = _reftable_repo(str(tmp_path / "repo"), [reftable_bytes([[("HEAD", "id", A, "")]])])
    os.remove(os.path.join(repo.git_dir, "config"))
    assert read_refs(repo.root).backend == "reftable"  # type: ignore[union-attr]


def test_reftable_worktree_head(tmp_path):
    main = _reftable_repo(
        str(tmp_path / "main"),
        [reftable_bytes([[("HEAD", "symref", "refs/heads/main", ""), ("refs/heads/main", "id", A, ""), ("refs/tags/t", "id", B, "")]])],
    )
    worktree_git = os.path.join(main.git_dir, "worktrees", "wt")
    write_file(os.path.join(worktree_git, "HEAD"), "ref: refs/heads/.invalid\n")
    write_file(os.path.join(worktree_git, "commondir"), "../..\n")
    write_file(os.path.join(worktree_git, "reftable", "a.ref"), reftable_bytes([[("HEAD", "id", C, "")]]))
    write_file(os.path.join(worktree_git, "reftable", "tables.list"), "a.ref\n")
    write_file(str(tmp_path / "wt" / ".git"), f"gitdir: {worktree_git}\n")
    refs = read_refs(str(tmp_path / "wt"))
    assert refs is not None and refs.head == C and dict(refs.tags) == {"t": B}  # its own HEAD, shared tags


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
def test_against_real_git_reftable(tmp_path):
    root = str(tmp_path / "real")
    os.makedirs(root)
    try:
        _git(root, "init", "-q", "-b", "main", "--ref-format=reftable")
    except subprocess.CalledProcessError:
        pytest.skip("this git does not support the reftable format")
    write_file(os.path.join(root, "a.txt"), "one\n")
    _git(root, "add", "a.txt")
    _git(root, "commit", "-q", "-m", "first")
    _git(root, "tag", "v0.9.0")
    _git(root, "tag", "-a", "v1.0.0", "-m", "release")
    _git(root, "tag", "doomed")
    write_file(os.path.join(root, "a.txt"), "two\n")
    _git(root, "commit", "-q", "-am", "second")
    _git(root, "tag", "-d", "doomed")
    for index in range(30):  # enough updates for several tables and restart points
        _git(root, "tag", f"bulk/t{index:02d}")

    def check() -> None:
        refs = read_refs(root)
        assert refs is not None and refs.backend == "reftable"
        assert refs.head == _git(root, "rev-parse", "HEAD") and refs.head_ref == "refs/heads/main"
        assert set(refs.tags) == set(_git(root, "tag", "--list").split())
        for name in refs.tags:
            assert refs.tags[name] == _git(root, "rev-parse", f"refs/tags/{name}")
        assert refs.peeled["v1.0.0"] == _git(root, "rev-parse", "v1.0.0^{commit}")
        assert peel(refs.common_dir, refs.tags["v1.0.0"]) == refs.peeled["v1.0.0"]

    check()
    _git(root, "pack-refs", "--all")  # compacts the stack into one table
    check()
    _git(root, "worktree", "add", "-q", "--detach", str(tmp_path / "wt"), "v0.9.0")
    worktree = read_refs(str(tmp_path / "wt"))
    assert worktree is not None and worktree.head == _git(root, "rev-parse", "v0.9.0^{commit}") and worktree.head_ref is None
