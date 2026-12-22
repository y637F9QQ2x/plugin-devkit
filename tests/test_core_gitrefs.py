"""Git references read from repository files, checked against git's own formats."""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import zlib

import pytest
from devkit_helpers import FUZZ_ITERATIONS, MockRepo, loose_object, mutate_bytes, store_object, tag_body, write_file

from plugin_devkit.core.errors import LimitError, ParseError
from plugin_devkit.core.gitrefs import (
    check_ref_name,
    decompress_object,
    find_git_dir,
    find_work_tree,
    is_object_id,
    object_id,
    parse_gitdir_file,
    parse_object_header,
    parse_packed_refs,
    parse_ref_file,
    parse_tag_object,
    peel,
    read_refs,
)

A = "a" * 40
B = "b" * 40
C = "c" * 40


# ---------------------------------------------------------------- known answers


@pytest.mark.parametrize(
    ("raw", "hex_length", "expected"),
    [
        # Object ids git uses for the empty blob and the empty tree.
        (b"blob 0\x00", 40, "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"),
        (b"tree 0\x00", 40, "4b825dc642cb6eb9a060e54bf8d69288fbee4904"),
        (b"blob 0\x00", 64, "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813"),
        (b"tree 0\x00", 64, "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321"),
    ],
)
def test_object_ids(raw, hex_length, expected):
    assert object_id(raw, hex_length) == expected
    assert loose_object(raw.split(b" ")[0].decode(), b"", hex_length)[0] == expected


@pytest.mark.parametrize(
    ("name", "valid"),
    [
        # The rules of git-check-ref-format(1).
        ("refs/heads/main", True),
        ("refs/tags/v1.0.0", True),
        ("refs/tags/release/v1.0", True),
        ("refs/tags/caf\u00e9", True),
        ("refs/heads/.hidden", False),  # a component may not begin with a dot
        ("refs/heads/x.lock", False),  # ...or end with .lock
        ("refs/heads/a..b", False),  # no two consecutive dots
        ("refs/heads/a b", False),  # no space or control characters
        ("refs/heads/a\x01b", False),
        ("refs/heads/a~1", False),
        ("refs/heads/a^b", False),
        ("refs/heads/a:b", False),
        ("refs/heads/a?b", False),
        ("refs/heads/a*b", False),
        ("refs/heads/a[b", False),
        ("refs/heads/", False),  # cannot end with a slash
        ("/refs/heads/x", False),  # or begin with one
        ("refs//heads", False),  # no empty components
        ("refs/heads/x.", False),  # cannot end with a dot
        ("refs/heads/a@{b", False),  # no @{
        ("@", False),  # cannot be the single character @
        ("refs/heads/a\\b", False),  # no backslash
        ("", False),
        ("r" * 1025, False),
        (None, False),
    ],
)
def test_check_ref_name(name, valid):
    assert check_ref_name(name) is valid


def test_parse_ref_file():
    assert parse_ref_file((A + "\n").encode()) == ("id", A)
    assert parse_ref_file(A.upper().encode() + b"\r\n") == ("id", A)
    assert parse_ref_file(("c" * 64).encode()) == ("id", "c" * 64)
    assert parse_ref_file(b"ref: refs/heads/main\n") == ("symref", "refs/heads/main")
    for bad in (b"", b"\n", b"ref: ../../etc/passwd", b"ref: HEAD", b"ref: refs/heads/a..b", b"xyz", b"a" * 39, b"\xff" * 40, b"ref: \xff"):
        with pytest.raises(ParseError):
            parse_ref_file(bad)
    with pytest.raises(LimitError):
        parse_ref_file(b"a" * 5000)


def test_parse_packed_refs_known_format():
    # The format written by `git pack-refs`.
    data = (
        "# pack-refs with: peeled fully-peeled sorted \n"
        f"{A} refs/heads/main\n"
        f"{B} refs/tags/v1.0.0\n"
        f"^{C}\n"
        f"{C} refs/tags/v0.9.0\n"
    ).encode()
    refs, peeled = parse_packed_refs(data)
    assert refs == {"refs/heads/main": A, "refs/tags/v1.0.0": B, "refs/tags/v0.9.0": C}
    assert peeled == {"refs/tags/v1.0.0": C}
    assert parse_packed_refs(b"") == ({}, {})
    assert parse_packed_refs(f"{A} refs/heads/main\r\n\n".encode())[0] == {"refs/heads/main": A}


@pytest.mark.parametrize(
    "data",
    [
        f"^{A}\n".encode(),
        f"{A} refs/tags/x\n^{A}\n^{B}\n".encode(),
        f"{A}\n".encode(),
        b"zzzz refs/tags/x\n",
        f"{A} refs/tags/bad..name\n".encode(),
        f"{A} refs/tags/\xff\n".encode("latin-1"),
        f"{A} refs/tags/x\n^nothex\n".encode(),
        f"\xff{A[1:]} refs/tags/x\n".encode("latin-1"),
    ],
)
def test_parse_packed_refs_rejects(data):
    with pytest.raises(ParseError):
        parse_packed_refs(data)


def test_parse_packed_refs_caps(monkeypatch):
    import plugin_devkit.core.gitrefs as gitrefs

    with pytest.raises(LimitError):
        parse_packed_refs(b"#" * (gitrefs.MAX_LINE + 2))
    monkeypatch.setattr(gitrefs, "MAX_REFS", 2)
    with pytest.raises(LimitError):
        parse_packed_refs("".join(f"{A} refs/tags/t{i}\n" for i in range(3)).encode())
    monkeypatch.setattr(gitrefs, "MAX_PACKED_REFS", 10)
    with pytest.raises(LimitError):
        parse_packed_refs(b" " * 11)


def test_gitdir_file():
    assert parse_gitdir_file(b"gitdir: ../.git/worktrees/wt\n") == "../.git/worktrees/wt"
    for bad in (b"", b"nope", b"gitdir:   ", b"gitdir: \xff", b"gitdir: a\x00b"):
        with pytest.raises(ParseError):
            parse_gitdir_file(bad)
    with pytest.raises(LimitError):
        parse_gitdir_file(b"gitdir: " + b"x" * 5000)


def test_object_parsing():
    oid, compressed = loose_object("tag", tag_body(A, "v1"))
    raw = decompress_object(compressed)
    kind, size, start = parse_object_header(raw)
    assert (kind, size) == ("tag", len(raw) - start)
    assert parse_tag_object(raw[start:]) == (A, "commit")
    assert is_object_id(oid) and not is_object_id(oid.upper()) and not is_object_id(None)  # type: ignore[arg-type]
    for bad in (b"blob", b"blub 1\x00", b"blob 01\x00", b"blob x\x00", b"blob " + b"1" * 30 + b"\x00", b"\xff 1\x00"):
        with pytest.raises(ParseError):
            parse_object_header(bad)
    for bad in (b"", b"tree x\n", b"object nothex\ntype commit\n", f"object {A}\n".encode(), f"object {A}\ntype thing\n".encode(), f"object {A}\nkind commit\n".encode()):
        with pytest.raises(ParseError):
            parse_tag_object(bad)
    with pytest.raises(ParseError):
        decompress_object(b"not zlib")
    with pytest.raises(ParseError):
        decompress_object(compressed[:-4])
    with pytest.raises(ParseError):
        decompress_object(compressed + b"trailing")
    with pytest.raises(LimitError):
        decompress_object(zlib.compress(b"\x00" * 5000), limit=4096)


# -------------------------------------------------------------- mock repositories


def test_no_repository(tmp_path):
    assert find_git_dir(str(tmp_path)) is None or not str(find_git_dir(str(tmp_path))).startswith(str(tmp_path))


def test_find_work_tree_names_the_folder_that_holds_git(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    sub = tmp_path / "repo" / "sub" / "deeper"
    sub.mkdir(parents=True)
    assert find_work_tree(str(sub)) == repo.root and find_git_dir(str(sub)) == repo.git_dir
    assert find_work_tree(repo.root) == repo.root
    linked = tmp_path / "linked"
    linked.mkdir()
    write_file(str(linked / ".git"), "gitdir: ../repo/.git\n")  # a linked worktree or submodule
    assert find_work_tree(str(linked)) == str(linked) and find_git_dir(str(linked)) == repo.git_dir
    outside = find_work_tree(str(tmp_path))
    assert outside is None or not outside.startswith(str(tmp_path))


def test_loose_refs_and_tags(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    repo.lightweight_tag("v0.9.0", repo.first)
    tag = repo.annotated_tag("v1.0.0", repo.second)
    repo.lightweight_tag("release/v2.0", repo.second)
    write_file(os.path.join(repo.git_dir, "refs", "tags", "broken"), "garbage\n")
    write_file(os.path.join(repo.git_dir, "refs", "tags", "sym"), "ref: refs/heads/main\n")
    write_file(os.path.join(repo.git_dir, "refs", "tags", "v3.lock"), repo.first + "\n")
    refs = read_refs(repo.root)
    assert refs is not None
    assert refs.git_dir == repo.git_dir and refs.common_dir == repo.git_dir
    assert refs.head_ref == "refs/heads/main" and refs.head == repo.second
    assert dict(refs.tags) == {"release/v2.0": repo.second, "v0.9.0": repo.first, "v1.0.0": tag}
    assert list(refs.tags) == sorted(refs.tags)
    assert len(refs.problems) == 2 and "broken" in refs.problems[0] and "symbolic" in refs.problems[1]
    assert peel(refs.common_dir, tag) == repo.second
    assert peel(refs.common_dir, repo.first) == repo.first
    assert peel(refs.common_dir, "d" * 40) is None
    with pytest.raises(ParseError):
        peel(refs.common_dir, "nothex")
    # Searching upwards from a subdirectory finds the same repository.
    os.makedirs(os.path.join(repo.root, "sub", "dir"))
    assert read_refs(os.path.join(repo.root, "sub", "dir")).head == repo.second  # type: ignore[union-attr]


def test_head_variants(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    repo.set_head(repo.first + "\n")
    refs = read_refs(repo.root)
    assert refs is not None and (refs.head_ref, refs.head) == (None, repo.first)
    repo.set_head("ref: refs/heads/unborn\n")
    refs = read_refs(repo.root)
    assert refs is not None and (refs.head_ref, refs.head) == ("refs/heads/unborn", None)
    write_file(os.path.join(repo.git_dir, "refs", "heads", "alias"), "ref: refs/heads/main\n")
    repo.set_head("ref: refs/heads/alias\n")
    assert read_refs(repo.root).head == repo.second  # type: ignore[union-attr]
    write_file(os.path.join(repo.git_dir, "refs", "heads", "loop"), "ref: refs/heads/loop\n")
    repo.set_head("ref: refs/heads/loop\n")
    with pytest.raises(LimitError):
        read_refs(repo.root)
    repo.set_head("ref: ../../../outside\n")
    with pytest.raises(ParseError):
        read_refs(repo.root)
    os.remove(os.path.join(repo.git_dir, "HEAD"))
    with pytest.raises(ParseError):
        read_refs(repo.root)


def test_packed_refs_and_peeling(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    os.remove(os.path.join(repo.git_dir, "refs", "heads", "main"))
    tag = repo.annotated_tag("v1.0.0", repo.second, loose_ref=False)
    other = repo.annotated_tag("v0.1.0", repo.first, loose_ref=False)
    repo.packed_refs(
        [
            "# pack-refs with: peeled fully-peeled sorted ",
            f"{repo.second} refs/heads/main",
            f"{other} refs/tags/v0.1.0",
            f"^{repo.first}",
            f"{tag} refs/tags/v1.0.0",
            f"^{repo.second}",
        ]
    )
    repo.lightweight_tag("v0.1.0", repo.second)  # a loose ref overrides the packed one
    refs = read_refs(repo.root)
    assert refs is not None and refs.head == repo.second
    assert dict(refs.tags) == {"v0.1.0": repo.second, "v1.0.0": tag}
    assert dict(refs.peeled) == {"v1.0.0": repo.second}  # the stale peel of v0.1.0 is dropped
    with open(os.path.join(repo.git_dir, "packed-refs"), "a", encoding="ascii") as handle:
        handle.write("^bad\n")
    with pytest.raises(ParseError):
        read_refs(repo.root)


def test_nested_and_broken_tag_objects(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    inner = store_object(repo.git_dir, "tag", tag_body(repo.second, "inner"))
    outer = store_object(repo.git_dir, "tag", tag_body(inner, "outer", "tag"))
    assert peel(repo.git_dir, outer) == repo.second
    chain = repo.second
    for index in range(10):
        chain = store_object(repo.git_dir, "tag", tag_body(chain, f"t{index}", "tag" if index else "commit"))
    with pytest.raises(LimitError):
        peel(repo.git_dir, chain)
    # An object whose contents do not hash to its name is corrupt.
    oid, compressed = loose_object("tag", tag_body(repo.second, "x"))
    forged = "f" * 40
    write_file(os.path.join(repo.git_dir, "objects", forged[:2], forged[2:]), compressed)
    with pytest.raises(ParseError, match="corrupt"):
        peel(repo.git_dir, forged)
    raw = b"tag 5\x00" + tag_body(repo.second, "y")
    wrong_size = object_id(raw)
    write_file(os.path.join(repo.git_dir, "objects", wrong_size[:2], wrong_size[2:]), zlib.compress(raw))
    with pytest.raises(ParseError, match="wrong size"):
        peel(repo.git_dir, wrong_size)
    junk = "e" * 40
    write_file(os.path.join(repo.git_dir, "objects", junk[:2], junk[2:]), b"not zlib at all")
    with pytest.raises(ParseError):
        peel(repo.git_dir, junk)


def test_sha256_repository(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"), hex_length=64)
    tag = repo.annotated_tag("v1.0.0", repo.second)
    refs = read_refs(repo.root)
    assert refs is not None and len(refs.head or "") == 64
    assert peel(refs.common_dir, refs.tags["v1.0.0"]) == repo.second == refs.head
    assert len(tag) == 64


def test_gitdir_files_and_commondir(tmp_path):
    main = MockRepo(str(tmp_path / "main"))
    main.annotated_tag("v1.0.0", main.second)
    worktree_git = os.path.join(main.git_dir, "worktrees", "wt")
    write_file(os.path.join(worktree_git, "HEAD"), main.first + "\n")
    write_file(os.path.join(worktree_git, "commondir"), "../..\n")
    checkout = tmp_path / "wt"
    write_file(str(checkout / ".git"), f"gitdir: {worktree_git}\n")
    refs = read_refs(str(checkout))
    assert refs is not None and refs.git_dir == os.path.normpath(worktree_git)
    assert refs.common_dir == os.path.normpath(main.git_dir) and refs.head == main.first
    assert "v1.0.0" in refs.tags
    relative = tmp_path / "rel"
    write_file(str(relative / ".git"), "gitdir: ../main/.git\n")
    assert read_refs(str(relative)).head == main.second  # type: ignore[union-attr]
    write_file(str(relative / ".git"), "gitdir: ../missing\n")
    with pytest.raises(ParseError):
        read_refs(str(relative))
    write_file(os.path.join(worktree_git, "commondir"), "../../missing\n")
    with pytest.raises(ParseError):
        read_refs(str(checkout))
    write_file(os.path.join(worktree_git, "commondir"), "\n")
    with pytest.raises(ParseError):
        read_refs(str(checkout))


def test_deep_tag_directories_are_capped(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    deep = "/".join(f"d{i}" for i in range(20)) + "/v1.0.0"
    repo.lightweight_tag(deep, repo.second)
    repo.lightweight_tag("d0/v2.0.0", repo.second)
    refs = read_refs(repo.root)
    assert refs is not None and list(refs.tags) == ["d0/v2.0.0"]
    # The skipped folder is reported, so a release tag in it is not silently missing.
    assert refs.ignored == 1 and len(refs.problems) == 1
    assert "nested more than 16 levels deep" in refs.problems[0] and "d0/d1/" in refs.problems[0]


def test_ignored_refs_are_counted_past_the_problem_cap(tmp_path):
    repo = MockRepo(str(tmp_path / "repo"))
    for number in range(150):
        write_file(os.path.join(repo.git_dir, "refs", "tags", f"bad{number:03}"), "zz\n")
    refs = read_refs(repo.root)
    assert refs is not None and len(refs.problems) == 100 and refs.ignored == 150


def test_unreadable_tag_folders_and_entries_are_reported(tmp_path, monkeypatch):
    repo = MockRepo(str(tmp_path / "repo"))
    os.makedirs(os.path.join(repo.git_dir, "refs", "tags", "locked"))
    scandir = os.scandir

    def denied(path):
        if os.path.basename(os.fspath(path)) == "locked":
            raise PermissionError(13, "Permission denied")
        return scandir(path)

    monkeypatch.setattr(os, "scandir", denied)
    refs = read_refs(repo.root)
    assert refs is not None and refs.ignored == 1
    assert refs.problems == ("ignored the tag folder 'locked/': it cannot be read (Permission denied)",)
    monkeypatch.setattr(os, "scandir", scandir)
    shutil.rmtree(os.path.join(repo.git_dir, "refs", "tags"))
    refs = read_refs(repo.root)  # no refs/tags folder at all is normal (only packed tags, or none)
    assert refs is not None and refs.problems == () and refs.ignored == 0


# ------------------------------------------------------------------- real git

GIT = shutil.which("git")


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
    result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, timeout=60, check=True)
    return result.stdout.strip()


@pytest.mark.skipif(GIT is None, reason="git is not installed")
@pytest.mark.skipif(
    not os.environ.get("PLUGIN_DEVKIT_REAL_BINARIES"),
    reason="opt-in (PLUGIN_DEVKIT_REAL_BINARIES=1): drives the uncontrolled system git; the synthetic repository tests cover the parsers",
)
def test_against_real_git(tmp_path):
    root = str(tmp_path / "real")
    os.makedirs(root)
    _git(root, "init", "-q", "-b", "main")
    write_file(os.path.join(root, "a.txt"), "one\n")
    _git(root, "add", "a.txt")
    _git(root, "commit", "-q", "-m", "first")
    _git(root, "tag", "v0.9.0")
    write_file(os.path.join(root, "a.txt"), "two\n")
    _git(root, "commit", "-q", "-am", "second")
    _git(root, "tag", "-a", "v1.0.0", "-m", "release 1.0.0")
    _git(root, "tag", "-a", "nested/v1.1.0", "-m", "nested")

    def check() -> None:
        refs = read_refs(root)
        assert refs is not None
        assert refs.head == _git(root, "rev-parse", "HEAD")
        assert refs.head_ref == "refs/heads/main"
        assert set(refs.tags) == set(_git(root, "tag", "--list").split())
        for name in refs.tags:
            assert refs.tags[name] == _git(root, "rev-parse", f"refs/tags/{name}")
            expected = _git(root, "rev-parse", f"refs/tags/{name}^{{commit}}")
            commit = refs.peeled.get(name) or peel(refs.common_dir, refs.tags[name])
            if commit is None:  # objects are packed: a lightweight tag names the commit itself
                assert refs.tags[name] == expected
            else:
                assert commit == expected

    check()  # loose refs and loose objects
    _git(root, "pack-refs", "--all")
    assert not os.path.exists(os.path.join(root, ".git", "refs", "tags", "v1.0.0"))
    check()  # packed refs with peel lines
    _git(root, "gc", "-q")
    refs = read_refs(root)
    assert refs is not None and refs.peeled["v1.0.0"] == refs.head
    check()  # packed objects: the peel lines still resolve every tag
    _git(root, "worktree", "add", "-q", "--detach", str(tmp_path / "wt"), "v0.9.0")
    worktree = read_refs(str(tmp_path / "wt"))
    assert worktree is not None and worktree.head == _git(root, "rev-parse", "v0.9.0^{commit}")
    assert worktree.head_ref is None and set(worktree.tags) == set(refs.tags)


# ----------------------------------------------------------------------- fuzz


def test_fuzz_git_parsers_only_raise_parse_errors():
    rng = random.Random(42)
    packed_seed = f"# pack-refs with: peeled\n{A} refs/heads/main\n{B} refs/tags/v1.0.0\n^{C}\n".encode()
    ref_seed = f"ref: refs/heads/main\n{A}\n".encode()
    tag_raw = zlib.decompress(loose_object("tag", tag_body(A, "v1"))[1])
    compressed_seed = loose_object("tag", tag_body(B, "v2"))[1]
    targets = (
        (parse_packed_refs, packed_seed),
        (parse_ref_file, ref_seed),
        (parse_gitdir_file, b"gitdir: ../x\n"),
        (parse_object_header, tag_raw),
        (lambda data: parse_tag_object(data[data.find(b"\x00") + 1 :]), tag_raw),
        (decompress_object, compressed_seed),
    )
    for parser, seed in targets:
        for _ in range(FUZZ_ITERATIONS):
            data = mutate_bytes(rng, seed, edits=5) if rng.random() < 0.8 else bytes(rng.getrandbits(8) for _ in range(rng.randrange(0, 50)))
            try:
                parser(data)
            except ParseError:
                pass
