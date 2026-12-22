"""Read git references (HEAD and tags) directly from a repository's files.

No git executable is run. Supported: ``.git`` directories and ``gitdir:`` files
(worktrees and submodules, including ``commondir``), repositories found by
searching parent directories like git does, the ``files`` ref backend (loose
refs and ``packed-refs``) and the ``reftable`` backend (``extensions.refStorage
= reftable``, format versions 1 and 2), annotated tags in loose or packed
objects (see :mod:`.gitobjects`), and SHA-1 or SHA-256 object names. Every
read is capped and malformed data raises :class:`~.errors.ParseError`.
"""

from __future__ import annotations

import os
import re
import zlib
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Mapping

from .byteio import ByteReader
from .errors import LimitError, ParseError
from .fsutil import read_capped
from .gitobjects import ObjectStore, decompress_object, object_id, parse_object_header, parse_tag_object

__all__ = [
    "GitRefs",
    "ReftableRef",
    "check_ref_name",
    "decompress_object",
    "find_git_dir",
    "find_work_tree",
    "is_object_id",
    "object_id",
    "parse_git_config",
    "parse_gitdir_file",
    "parse_object_header",
    "parse_packed_refs",
    "parse_ref_file",
    "parse_reftable",
    "parse_tag_object",
    "peel",
    "read_refs",
    "read_reftable_stack",
    "remote_names",
]

MAX_REF_FILE = 4096
MAX_PACKED_REFS = 32 << 20
MAX_REFS = 100_000
MAX_LINE = 4096
MAX_REF_NAME = 1024
MAX_TAG_DEPTH = 16
MAX_SYMREF_DEPTH = 5
MAX_PARENT_SEARCH = 64
MAX_PROBLEMS = 100
MAX_CONFIG = 1 << 20
MAX_REFTABLE = 32 << 20
MAX_REFTABLES = 128
MAX_REFTABLE_RECORDS = 1_000_000  # ref records of one table, or of a whole stack together

_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_FORBIDDEN_REF_CHARS = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
_CONFIG_SECTION = re.compile(r'\[\s*([A-Za-z0-9.\-]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\]')
_CONFIG_ENTRY = re.compile(r"([A-Za-z][A-Za-z0-9\-]*)\s*(?:=(.*))?")
_TABLE_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,200}\.ref")
_HASH_IDS: Mapping[int, int] = MappingProxyType({0x73686131: 20, 0x73323536: 32})  # "sha1", "s256"


@dataclass(frozen=True)
class GitRefs:
    """References read from one repository.

    ``tags`` maps tag names (without ``refs/tags/``) to the object id stored in
    the ref; ``peeled`` maps tag names to the commit id recorded by
    ``packed-refs`` peel lines or reftable peeled values. ``problems`` lists
    refs (and tag folders) that were ignored, at most :data:`MAX_PROBLEMS` of
    them; ``ignored`` counts them all, also past that cap; ``backend`` is
    ``files`` or ``reftable``.

    What the repository says about how complete its tags are: ``shallow`` is
    true for a shallow clone (git keeps a ``shallow`` file listing the cut-off
    commits), ``remotes`` names the configured remotes that have a URL, and
    ``no_tag_remotes`` those of them configured to fetch no tags
    (``remote.<name>.tagOpt = --no-tags``, which ``git clone --no-tags`` sets).
    """

    git_dir: str
    common_dir: str
    head_ref: str | None
    head: str | None
    tags: Mapping[str, str]
    peeled: Mapping[str, str]
    problems: tuple[str, ...]
    backend: str = "files"
    shallow: bool = False
    remotes: tuple[str, ...] = ()
    no_tag_remotes: tuple[str, ...] = ()
    ignored: int = 0


class _Problems:
    """Ignored refs: the first :data:`MAX_PROBLEMS` descriptions, and how many there were in all."""

    def __init__(self) -> None:
        self.items: list[str] = []
        self.total = 0

    def add(self, text: str) -> None:
        self.total += 1
        if len(self.items) < MAX_PROBLEMS:
            self.items.append(text)


@dataclass(frozen=True)
class ReftableRef:
    """One ref record: ``kind`` is ``deletion``, ``id`` or ``symref``; ``peeled``
    is the peeled object id of an annotated tag, when recorded."""

    kind: str
    value: str
    peeled: str


# --------------------------------------------------------------------- parsing


def is_object_id(text: str) -> bool:
    """True for a lowercase 40 (SHA-1) or 64 (SHA-256) digit hex object name."""
    return type(text) is str and _OBJECT_ID.fullmatch(text) is not None


def check_ref_name(name: str) -> bool:
    """True if ``name`` is a valid ref name (the rules of ``git check-ref-format``)."""
    if type(name) is not str or not name or len(name) > MAX_REF_NAME:
        return False
    if name == "@" or "@{" in name or ".." in name or "//" in name:
        return False
    if name.startswith("/") or name.endswith(("/", ".")):
        return False
    if _FORBIDDEN_REF_CHARS.search(name):
        return False
    for part in name.split("/"):
        if part.startswith(".") or part.endswith(".lock"):
            return False
    return True


def _ascii(data: bytes, what: str) -> str:
    try:
        return data.decode("ascii")
    except UnicodeDecodeError:
        raise ParseError(f"{what} is not ASCII") from None


def parse_ref_file(data: bytes) -> tuple[str, str]:
    """Parse a loose ref file: ``("id", object id)`` or ``("symref", "refs/...")``."""
    if len(data) > MAX_REF_FILE:
        raise LimitError(f"ref file is larger than {MAX_REF_FILE} bytes")
    reader = ByteReader(data, "ref file")
    line = reader.read_line(limit=MAX_LINE).rstrip(b"\r")
    if line.startswith(b"ref:"):
        try:
            target = line[4:].decode("utf-8").strip()
        except UnicodeDecodeError:
            raise ParseError("symbolic ref target is not UTF-8") from None
        if not target.startswith("refs/") or not check_ref_name(target):
            raise ParseError(f"invalid symbolic ref target {target[:80]!r}")
        return "symref", target
    value = _ascii(line, "ref file").strip().lower()
    if not is_object_id(value):
        raise ParseError("ref file does not contain an object id")
    return "id", value


def parse_packed_refs(data: bytes) -> tuple[dict[str, str], dict[str, str]]:
    """Parse ``packed-refs``: ``(refs, peeled)`` keyed by full ref name."""
    if len(data) > MAX_PACKED_REFS:
        raise LimitError(f"packed-refs is larger than {MAX_PACKED_REFS} bytes")
    reader = ByteReader(data, "packed-refs")
    refs: dict[str, str] = {}
    peeled: dict[str, str] = {}
    last: str | None = None
    number = 0
    while not reader.at_end():
        number += 1
        line = reader.read_line(limit=MAX_LINE).rstrip(b"\r")
        if not line or line.startswith(b"#"):
            continue
        if line.startswith(b"^"):
            if last is None:
                raise ParseError(f"packed-refs line {number}: peel line without a ref", line=number)
            value = _ascii(line[1:], f"packed-refs line {number}").strip().lower()
            if not is_object_id(value):
                raise ParseError(f"packed-refs line {number}: invalid object id", line=number)
            peeled[last] = value
            last = None
            continue
        space = line.find(b" ")
        if space < 0:
            raise ParseError(f"packed-refs line {number}: expected '<object id> <ref>'", line=number)
        value = _ascii(line[:space], f"packed-refs line {number}").lower()
        try:
            name = line[space + 1 :].decode("utf-8")
        except UnicodeDecodeError:
            raise ParseError(f"packed-refs line {number}: ref name is not UTF-8", line=number) from None
        if not is_object_id(value):
            raise ParseError(f"packed-refs line {number}: invalid object id", line=number)
        if not check_ref_name(name):
            raise ParseError(f"packed-refs line {number}: invalid ref name", line=number)
        if name not in refs and len(refs) >= MAX_REFS:
            raise LimitError(f"packed-refs has more than {MAX_REFS} refs")
        refs[name] = value
        last = name
    return refs, peeled


def parse_gitdir_file(data: bytes) -> str:
    """The path in a ``.git`` file (``gitdir: <path>``)."""
    if len(data) > MAX_REF_FILE:
        raise LimitError(f".git file is larger than {MAX_REF_FILE} bytes")
    reader = ByteReader(data, ".git file")
    line = reader.read_line(limit=MAX_LINE).rstrip(b"\r")
    if not line.startswith(b"gitdir:"):
        raise ParseError(".git file does not start with 'gitdir:'")
    try:
        path = line[7:].decode("utf-8").strip()
    except UnicodeDecodeError:
        raise ParseError(".git file path is not UTF-8") from None
    if not path or "\x00" in path:
        raise ParseError(".git file has an empty or invalid path")
    return path


def _config_value(raw: str) -> str:
    """A git config value: quotes removed, escapes resolved, comments dropped."""
    result = []
    quoted = False
    index = 0
    length = len(raw)
    while index < length:
        char = raw[index]
        if char == '"':
            quoted = not quoted
        elif char == "\\" and index + 1 < length:
            index += 1
            result.append({"n": "\n", "t": "\t", "b": "\b"}.get(raw[index], raw[index]))
        elif char in "#;" and not quoted:
            break
        else:
            result.append(char)
        index += 1
    return "".join(result).strip()


def parse_git_config(data: bytes) -> dict[str, str]:
    """``{"section.key": value}`` (``section.subsection.key`` for subsections) of a git config file.

    Section and key names are lowercased, as git compares them; the last value
    wins. Raises :class:`ParseError` for malformed section headers.
    """
    if len(data) > MAX_CONFIG:
        raise LimitError(f"the git config is larger than {MAX_CONFIG} bytes")
    text = data.decode("utf-8", "replace")
    values: dict[str, str] = {}
    section = ""
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("["):
            match = _CONFIG_SECTION.match(line)
            if match is None:
                raise ParseError(f"git config line {number}: invalid section header", line=number)
            section = match.group(1).lower()
            if match.group(2) is not None:
                section += "." + match.group(2).replace('\\"', '"').replace("\\\\", "\\")
            line = line[match.end() :].strip()
            if not line or line.startswith(("#", ";")):
                continue
        entry = _CONFIG_ENTRY.match(line)
        if entry is None or not section:
            continue  # git would refuse such a line; it cannot affect the keys read here
        value = "true" if entry.group(2) is None else _config_value(entry.group(2))
        values[f"{section}.{entry.group(1).lower()}"] = value
    return values


def _varint(data: bytes, position: int, end: int) -> tuple[int, int]:
    """A reftable varint (the offset encoding of git's pack files)."""
    if position >= end:
        raise ParseError("reftable: truncated varint")
    byte = data[position]
    position += 1
    value = byte & 0x7F
    count = 1
    while byte & 0x80:
        if position >= end or count >= 10:
            raise ParseError("reftable: truncated or oversized varint")
        byte = data[position]
        position += 1
        count += 1
        value = ((value + 1) << 7) | (byte & 0x7F)
    return value, position


def parse_reftable(data: bytes) -> dict[str, ReftableRef]:
    """Every ref record of one reftable file (``.ref``), by ref name.

    Reads the file header and footer (checking the footer's CRC-32) and the ref
    blocks with their prefix-compressed records; log, object and index blocks
    are not needed for reading refs and are skipped. A ref name longer than
    :data:`MAX_REF_NAME` bytes, or more than :data:`MAX_REFTABLE_RECORDS`
    records, raise :class:`LimitError`.
    """
    return _parse_reftable(data, MAX_REFTABLE_RECORDS)[0]


def _parse_reftable(data: bytes, max_records: int) -> tuple[dict[str, ReftableRef], int]:
    """:func:`parse_reftable`, plus the number of ref records read (at most ``max_records``)."""
    if len(data) > MAX_REFTABLE:
        raise LimitError(f"reftable is larger than {MAX_REFTABLE} bytes")
    if len(data) < 24 or data[:4] != b"REFT":
        raise ParseError("reftable: missing 'REFT' header")
    version = data[4]
    if version not in (1, 2):
        raise ParseError(f"reftable: unsupported version {version}")
    header_size = 24 if version == 1 else 28
    footer_size = 68 if version == 1 else 72
    if len(data) < header_size + footer_size:
        raise ParseError("reftable: the file is shorter than its header and footer")
    hash_size = 20
    if version == 2:
        hash_id = int.from_bytes(data[24:28], "big")
        if hash_id not in _HASH_IDS:
            raise ParseError(f"reftable: unknown hash id {hash_id:#x}")
        hash_size = _HASH_IDS[hash_id]
    footer = data[-footer_size:]
    if footer[:header_size] != data[:header_size]:
        raise ParseError("reftable: the footer does not repeat the header")
    if zlib.crc32(footer[:-4]) != int.from_bytes(footer[-4:], "big"):
        raise ParseError("reftable: footer checksum mismatch")
    block_size = int.from_bytes(data[5:8], "big")
    limit = len(data) - footer_size
    refs: dict[str, ReftableRef] = {}
    records = 0
    block_start = 0
    first = True
    while block_start < limit:
        type_at = block_start + (header_size if first else 0)
        if type_at + 4 > limit or data[type_at : type_at + 1] != b"r":
            break
        block_len = int.from_bytes(data[type_at + 1 : type_at + 4], "big")
        block_end = block_start + block_len
        if block_len < 6 or block_end > limit or block_end <= type_at + 4:
            raise ParseError(f"reftable: ref block at offset {block_start} has an invalid length")
        restart_count = int.from_bytes(data[block_end - 2 : block_end], "big")
        records_end = block_end - 2 - 3 * restart_count
        if restart_count == 0 or records_end < type_at + 4:
            raise ParseError(f"reftable: ref block at offset {block_start} has an invalid restart table")
        position = type_at + 4
        previous = b""
        while position < records_end:
            prefix, position = _varint(data, position, records_end)
            packed, position = _varint(data, position, records_end)
            suffix_length, value_type = packed >> 3, packed & 7
            if prefix > len(previous) or position + suffix_length > records_end:
                raise ParseError(f"reftable: corrupt ref record at offset {position}")
            # Prefix compression lets each tiny record extend the previous name, so without these caps a
            # small table could build names (and keep them) of quadratic total size.
            if prefix + suffix_length > MAX_REF_NAME:
                raise LimitError(f"reftable: a ref name at offset {position} is longer than {MAX_REF_NAME} bytes")
            records += 1
            if records > max_records:
                raise LimitError(f"reftable: more than {max_records} ref records")
            name_bytes = previous[:prefix] + data[position : position + suffix_length]
            position += suffix_length
            _, position = _varint(data, position, records_end)  # update_index delta
            try:
                name = name_bytes.decode("utf-8")
            except UnicodeDecodeError:
                raise ParseError("reftable: a ref name is not UTF-8") from None
            if value_type == 0:
                record = ReftableRef("deletion", "", "")
            elif value_type in (1, 2):
                count = value_type
                if position + count * hash_size > records_end:
                    raise ParseError(f"reftable: truncated object id at offset {position}")
                value = data[position : position + hash_size].hex()
                peeled = data[position + hash_size : position + 2 * hash_size].hex() if count == 2 else ""
                position += count * hash_size
                record = ReftableRef("id", value, peeled)
            elif value_type == 3:
                length, position = _varint(data, position, records_end)
                if position + length > records_end:
                    raise ParseError(f"reftable: truncated symbolic ref at offset {position}")
                try:
                    target = data[position : position + length].decode("utf-8")
                except UnicodeDecodeError:
                    raise ParseError("reftable: a symbolic ref target is not UTF-8") from None
                position += length
                record = ReftableRef("symref", target, "")
            else:
                raise ParseError(f"reftable: unknown ref value type {value_type}")
            if name not in refs and len(refs) >= MAX_REFS:
                raise LimitError(f"reftable has more than {MAX_REFS} refs")
            refs[name] = record
            previous = name_bytes
        first = False
        block_start = block_end
        if block_size and block_start < limit and data[block_start] == 0:
            block_start = -(-block_start // block_size) * block_size  # skip the padding
    return refs, records


def read_reftable_stack(directory: str) -> dict[str, ReftableRef]:
    """The refs of a reftable stack (``tables.list`` and its tables, newest last).

    A ref in a newer table replaces the one in an older table; deletions remove it.
    All tables together may hold at most :data:`MAX_REFTABLE_RECORDS` ref records.
    """
    listing = read_capped(os.path.join(directory, "tables.list"), 64 << 10).decode("utf-8", "replace")
    names = [line.strip() for line in listing.splitlines() if line.strip()]
    if len(names) > MAX_REFTABLES:
        raise LimitError(f"the reftable stack has more than {MAX_REFTABLES} tables")
    merged: dict[str, ReftableRef] = {}
    remaining = MAX_REFTABLE_RECORDS
    for name in names:
        if not _TABLE_NAME.fullmatch(name):
            raise ParseError(f"tables.list names an invalid table {name[:80]!r}")
        table, count = _parse_reftable(read_capped(os.path.join(directory, name), MAX_REFTABLE), remaining)
        remaining -= count
        for ref, record in table.items():
            if record.kind == "deletion":
                merged.pop(ref, None)
            else:
                merged[ref] = record
    return merged


# ------------------------------------------------------------------ repository


def _first_line_path(path: str) -> str:
    data = read_capped(path, MAX_REF_FILE)
    reader = ByteReader(data, os.path.basename(path))
    try:
        value = reader.read_line(limit=MAX_LINE).rstrip(b"\r").decode("utf-8").strip()
    except UnicodeDecodeError:
        raise ParseError(f"{os.path.basename(path)} is not UTF-8") from None
    if not value or "\x00" in value:
        raise ParseError(f"{os.path.basename(path)} is empty")
    return value


def find_git_dir(repo_path: str) -> str | None:
    """The git directory for ``repo_path`` or one of its parents, or ``None``."""
    found = _locate(repo_path)
    return None if found is None else found[1]


def find_work_tree(repo_path: str) -> str | None:
    """The folder holding the ``.git`` that :func:`find_git_dir` uses: ``repo_path``
    itself or the parent whose repository contains it (``None`` if there is none)."""
    found = _locate(repo_path)
    return None if found is None else found[0]


def _locate(repo_path: str) -> tuple[str, str] | None:
    """``(folder holding .git, git directory)`` for ``repo_path`` or one of its parents."""
    current = os.path.abspath(repo_path)
    for _ in range(MAX_PARENT_SEARCH):
        dot_git = os.path.join(current, ".git")
        if os.path.isdir(dot_git):
            return current, dot_git
        if os.path.isfile(dot_git):
            target = parse_gitdir_file(read_capped(dot_git, MAX_REF_FILE))
            resolved = os.path.normpath(target if os.path.isabs(target) else os.path.join(current, target))
            if not os.path.isdir(resolved):
                raise ParseError(f".git points at {target[:200]!r}, which is not a directory")
            return current, resolved
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    return None


def _common_dir(git_dir: str) -> str:
    path = os.path.join(git_dir, "commondir")
    if not os.path.isfile(path):
        return git_dir
    target = _first_line_path(path)
    resolved = os.path.normpath(target if os.path.isabs(target) else os.path.join(git_dir, target))
    if not os.path.isdir(resolved):
        raise ParseError(f"commondir points at {target[:200]!r}, which is not a directory")
    return resolved


def _loose_ref(bases: tuple[str, ...], name: str) -> tuple[str, str] | None:
    for base in bases:
        path = os.path.join(base, *name.split("/"))
        if os.path.isfile(path):
            return parse_ref_file(read_capped(path, MAX_REF_FILE))
    return None


def _resolve(bases: tuple[str, ...], packed: Mapping[str, str], name: str) -> str | None:
    for _ in range(MAX_SYMREF_DEPTH):
        if not check_ref_name(name):
            raise ParseError(f"invalid ref name {name[:80]!r}")
        loose = _loose_ref(bases, name)
        if loose is None:
            return packed.get(name)
        kind, value = loose
        if kind == "id":
            return value
        name = value
    raise LimitError("symbolic refs nest too deeply")


def _loose_tags(common_dir: str, problems: _Problems) -> dict[str, str]:
    tags: dict[str, str] = {}
    pending: list[tuple[str, str, int]] = [(os.path.join(common_dir, "refs", "tags"), "", 0)]
    while pending:
        directory, prefix, depth = pending.pop()
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except FileNotFoundError:
            if depth:  # a tag folder removed while it was read
                problems.add(f"ignored the tag folder {prefix[:80]!r}: it disappeared while it was read")
            continue  # a repository without refs/tags has only packed tags (or none)
        except OSError as exc:
            shown = prefix if depth else "refs/tags"
            problems.add(f"ignored the tag folder {shown[:80]!r}: it cannot be read ({exc.strerror or type(exc).__name__})")
            continue
        for entry in entries:
            name = prefix + entry.name
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError as exc:
                problems.add(f"ignored the tag ref {name[:80]!r}: it cannot be read ({exc.strerror or type(exc).__name__})")
                continue
            if is_dir:
                if depth + 1 < MAX_TAG_DEPTH:
                    pending.append((entry.path, name + "/", depth + 1))
                else:
                    problems.add(f"ignored the tag folder {name[:80]!r}: it is nested more than {MAX_TAG_DEPTH} levels deep")
                continue
            if not is_file or not check_ref_name("refs/tags/" + name):
                continue
            try:
                kind, value = parse_ref_file(read_capped(entry.path, MAX_REF_FILE))
            except (ParseError, OSError) as exc:
                problems.add(f"ignored the broken tag ref {name[:80]!r}: {exc}")
                continue
            if kind != "id":
                problems.add(f"ignored the symbolic tag ref {name[:80]!r}")
                continue
            if len(tags) >= MAX_REFS:
                raise LimitError(f"more than {MAX_REFS} tags")
            tags[name] = value
    return tags


def _read_config(common_dir: str) -> dict[str, str] | None:
    """The repository config (``None`` when there is no config file)."""
    path = os.path.join(common_dir, "config")
    if not os.path.isfile(path):
        return None
    return parse_git_config(read_capped(path, MAX_CONFIG))


def _ref_storage(common_dir: str, config: Mapping[str, str] | None) -> str:
    """``files`` or ``reftable`` (``extensions.refStorage`` in the repository config)."""
    if config is not None:
        storage = config.get("extensions.refstorage", "files").lower()
        if storage not in ("files", "reftable"):
            raise ParseError(f"unknown ref storage {storage[:40]!r} in the git config")
        return storage
    if os.path.isdir(os.path.join(common_dir, "reftable")):
        return "reftable"
    return "files"


def remote_names(config: Mapping[str, str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The remotes with a URL, and those of them that fetch no tags, from a parsed config."""
    remotes: list[str] = []
    no_tags: list[str] = []
    for key, value in config.items():
        if not key.startswith("remote.") or not key.endswith(".url"):
            continue
        name = key[len("remote.") : -len(".url")]
        if not name or not value.strip():
            continue
        remotes.append(name)
        if config.get(f"remote.{name}.tagopt", "").strip().lower() == "--no-tags":
            no_tags.append(name)
    return tuple(sorted(remotes)), tuple(sorted(no_tags))


def _read_reftable_refs(git_dir: str, common: str) -> GitRefs:
    shared_dir = os.path.join(common, "reftable")
    if not os.path.isdir(shared_dir):
        raise ParseError("the repository uses reftable but has no reftable directory")
    shared = read_reftable_stack(shared_dir)
    own: dict[str, ReftableRef] = {}
    worktree_dir = os.path.join(git_dir, "reftable")
    if git_dir != common and os.path.isdir(worktree_dir):
        own = read_reftable_stack(worktree_dir)  # per-worktree refs such as HEAD

    def lookup(name: str) -> ReftableRef | None:
        return own.get(name) if name in own else shared.get(name)

    head_ref: str | None = None
    head: str | None = None
    record = lookup("HEAD")
    if record is None:
        raise ParseError("the reftable has no HEAD")
    for _ in range(MAX_SYMREF_DEPTH):
        if record is None:
            break
        if record.kind == "id":
            head = record.value
            break
        if head_ref is None:
            head_ref = record.value
        if not check_ref_name(record.value):
            raise ParseError(f"invalid symbolic ref target {record.value[:80]!r}")
        record = lookup(record.value)
    else:
        raise LimitError("symbolic refs nest too deeply")
    tags: dict[str, str] = {}
    peeled: dict[str, str] = {}
    problems = _Problems()
    for name, entry in shared.items():
        if not name.startswith("refs/tags/"):
            continue
        short = name[len("refs/tags/") :]
        if not check_ref_name(name) or entry.kind != "id" or not is_object_id(entry.value):
            problems.add(f"ignored the {'symbolic' if entry.kind == 'symref' else 'broken'} tag ref {short[:80]!r}")
            continue
        tags[short] = entry.value
        if entry.peeled:
            peeled[short] = entry.peeled
    return GitRefs(
        git_dir=git_dir,
        common_dir=common,
        head_ref=head_ref,
        head=head,
        tags=MappingProxyType(dict(sorted(tags.items()))),
        peeled=MappingProxyType(dict(sorted(peeled.items()))),
        problems=tuple(problems.items),
        backend="reftable",
        ignored=problems.total,
    )


def read_refs(repo_path: str) -> GitRefs | None:
    """HEAD and tags of the repository containing ``repo_path`` (``None`` if none).

    Raises :class:`ParseError` for malformed repository files and ``OSError``
    for unreadable ones.
    """
    git_dir = find_git_dir(repo_path)
    if git_dir is None:
        return None
    common = _common_dir(git_dir)
    config = _read_config(common)
    if _ref_storage(common, config) == "reftable":
        refs = _read_reftable_refs(git_dir, common)
    else:
        refs = _read_files_refs(git_dir, common)
    remotes, no_tag_remotes = remote_names(config or {})
    shallow = any(os.path.isfile(os.path.join(base, "shallow")) for base in (git_dir, common))
    return replace(refs, shallow=shallow, remotes=remotes, no_tag_remotes=no_tag_remotes)


def _read_files_refs(git_dir: str, common: str) -> GitRefs:
    bases = (git_dir,) if common == git_dir else (git_dir, common)
    packed: dict[str, str] = {}
    packed_peeled: dict[str, str] = {}
    packed_path = os.path.join(common, "packed-refs")
    if os.path.isfile(packed_path):
        packed, packed_peeled = parse_packed_refs(read_capped(packed_path, MAX_PACKED_REFS))
    head_path = os.path.join(git_dir, "HEAD")
    if not os.path.isfile(head_path):
        raise ParseError("the git directory has no HEAD file")
    kind, value = parse_ref_file(read_capped(head_path, MAX_REF_FILE))
    head_ref = value if kind == "symref" else None
    head = _resolve(bases, packed, value) if kind == "symref" else value
    problems = _Problems()
    tags: dict[str, str] = {}
    peeled: dict[str, str] = {}
    for name, target in packed.items():
        if name.startswith("refs/tags/"):
            tags[name[len("refs/tags/") :]] = target
    loose = _loose_tags(common, problems)
    tags.update(loose)
    for name, target in tags.items():
        full = "refs/tags/" + name
        if packed.get(full) == target and full in packed_peeled:
            peeled[name] = packed_peeled[full]
    ordered = dict(sorted(tags.items()))
    return GitRefs(
        git_dir=git_dir,
        common_dir=common,
        head_ref=head_ref,
        head=head,
        tags=MappingProxyType(ordered),
        peeled=MappingProxyType(dict(sorted(peeled.items()))),
        problems=tuple(problems.items),
        ignored=problems.total,
    )


def peel(common_dir: str, oid: str) -> str | None:
    """Follow annotated tags from ``oid`` to the object they finally name.

    Loose and packed objects (and alternates) are read; returns ``None`` when
    an object on the way does not exist in the repository.
    """
    if not is_object_id(oid):
        raise ParseError("invalid object id")
    return ObjectStore(common_dir, len(oid) // 2).peel(oid)
