"""Read git objects (commits, trees, blobs, tags) directly from a repository's files.

No git executable is run. Supported: loose objects, pack files through their
version 1 and 2 indexes (fan-out table plus binary search, 64-bit offsets),
every pack object type including ``OFS_DELTA`` and ``REF_DELTA`` with delta
application, ``objects/info/alternates``, and SHA-1 or SHA-256 object names.
Every read is bounds-checked and capped (object size, delta chain depth, number
of packs and alternates); every object read by its id is verified against that
id, so a corrupt repository raises :class:`~.errors.ParseError` instead of
returning wrong data.
"""

from __future__ import annotations

import hashlib
import os
import re
import zlib
from types import MappingProxyType
from typing import BinaryIO, Callable, Mapping

from .errors import LimitError, ParseError
from .fsutil import open_regular, read_capped, read_prefix

__all__ = [
    "MAX_OBJECT_SIZE",
    "MissingObjectError",
    "ObjectStore",
    "apply_delta",
    "decompress_object",
    "object_id",
    "parse_commit_tree",
    "parse_object_header",
    "parse_tag_object",
    "parse_tree",
]

MAX_OBJECT_SIZE = 8 << 20
MAX_OBJECT_FILE = 8 << 20
MAX_DELTA_DEPTH = 64  # OFS_DELTA and REF_DELTA links of one read together
MAX_INFLATED_PER_READ = 256 << 20  # inflated pack data (bases and deltas) held by one read
MAX_INFLATED_PER_STORE = 1 << 30  # inflated pack data over the lifetime of one ObjectStore
MAX_PACKS = 256
MAX_ALTERNATES = 16
MAX_ALTERNATE_DEPTH = 5
MAX_TREE_ENTRIES = 100_000
MAX_INDEX_OBJECTS = 1 << 28
MAX_LINE = 4096
MAX_PEEL_DEPTH = 8
MAX_PATH_DEPTH = 64  # folders in a path given to ObjectStore.file_at
CHECK_EVERY = 1 << 16  # delta instructions applied between two calls of the cancellation check
_CHUNK = 1 << 16
_HEADER_PREFIX = 4096
_HEADER_BYTES = 64

OBJECT_TYPES: tuple[str, ...] = ("commit", "tree", "blob", "tag")
_PACK_TYPES: Mapping[int, str] = MappingProxyType({1: "commit", 2: "tree", 3: "blob", 4: "tag"})
_OFS_DELTA = 6
_REF_DELTA = 7
_IDX_MAGIC = b"\xfftOc"
_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


# --------------------------------------------------------------------- parsing


def _ascii(data: bytes, what: str) -> str:
    try:
        return data.decode("ascii")
    except UnicodeDecodeError:
        raise ParseError(f"{what} is not ASCII") from None


def object_id(data: bytes, hex_length: int = 40) -> str:
    """The object id of complete object bytes (SHA-1 for 40 digits, SHA-256 for 64)."""
    if hex_length == 64:
        return hashlib.sha256(data).hexdigest()
    return hashlib.sha1(data).hexdigest()


def parse_object_header(data: bytes) -> tuple[str, int, int]:
    """``(type, size, body offset)`` from the start of a decompressed loose object."""
    space = data.find(b" ", 0, 17)
    if space < 0:
        raise ParseError("git object: missing ' ' after the object type")
    kind = _ascii(data[:space], "object type")
    if kind not in OBJECT_TYPES:
        raise ParseError(f"unknown object type {kind[:16]!r}")
    end = data.find(b"\x00", space + 1, space + 22)
    if end < 0:
        raise ParseError("git object: missing NUL after the object size")
    size_text = data[space + 1 : end]
    if not size_text.isdigit() or (len(size_text) > 1 and size_text.startswith(b"0")):
        raise ParseError("invalid object size")
    return kind, int(size_text), end + 1


def decompress_object(compressed: bytes, *, limit: int = MAX_OBJECT_SIZE) -> bytes:
    """Inflate a complete loose object, refusing output beyond ``limit`` bytes."""
    decompressor = zlib.decompressobj()
    try:
        data = decompressor.decompress(compressed, limit + 1)
    except zlib.error as exc:
        raise ParseError(f"corrupt zlib data ({exc})") from None
    if len(data) > limit:
        raise LimitError(f"object is larger than {limit} bytes")
    if not decompressor.eof:
        raise ParseError("truncated zlib data")
    if decompressor.unused_data:
        raise ParseError("trailing data after the zlib stream")
    return data


def _decompress_prefix(compressed: bytes, count: int) -> bytes:
    try:
        return zlib.decompressobj().decompress(compressed, count)
    except zlib.error as exc:
        raise ParseError(f"corrupt zlib data ({exc})") from None


def parse_tag_object(body: bytes) -> tuple[str, str]:
    """``(object id, object type)`` that an annotated tag object points at."""
    lines = body.split(b"\n", 2)
    first = lines[0]
    if len(first) > MAX_LINE or not first.startswith(b"object "):
        raise ParseError("tag object does not start with 'object'")
    target = _ascii(first[7:], "tag target").strip().lower()
    if not _OBJECT_ID.fullmatch(target):
        raise ParseError("tag object has an invalid target id")
    if len(lines) < 2 or len(lines[1]) > MAX_LINE or not lines[1].startswith(b"type "):
        raise ParseError("tag object has no 'type' line")
    kind = _ascii(lines[1][5:], "tag target type").strip()
    if kind not in OBJECT_TYPES:
        raise ParseError(f"tag object has an unknown target type {kind[:16]!r}")
    return target, kind


def parse_commit_tree(body: bytes) -> str:
    """The tree id named by the first line of a commit object."""
    first = body.split(b"\n", 1)[0]
    if len(first) > MAX_LINE or not first.startswith(b"tree "):
        raise ParseError("commit object does not start with 'tree'")
    tree = _ascii(first[5:], "commit tree").strip().lower()
    if not _OBJECT_ID.fullmatch(tree):
        raise ParseError("commit object has an invalid tree id")
    return tree


def parse_tree(body: bytes, hash_length: int) -> list[tuple[str, bytes, str]]:
    """``(mode, name, object id)`` for every entry of a tree object."""
    entries: list[tuple[str, bytes, str]] = []
    position = 0
    length = len(body)
    while position < length:
        if len(entries) >= MAX_TREE_ENTRIES:
            raise LimitError(f"tree has more than {MAX_TREE_ENTRIES} entries")
        space = body.find(b" ", position, position + 8)
        if space < 0:
            raise ParseError(f"tree entry at offset {position} has no mode")
        mode = _ascii(body[position:space], "tree entry mode")
        if not mode.isdigit():
            raise ParseError(f"tree entry at offset {position} has an invalid mode")
        end = body.find(b"\x00", space + 1, space + 1 + 4097)
        if end < 0:
            raise ParseError(f"tree entry at offset {position} has no name terminator")
        name = body[space + 1 : end]
        if not name or b"/" in name:
            raise ParseError(f"tree entry at offset {position} has an invalid name")
        if end + 1 + hash_length > length:
            raise ParseError(f"tree entry at offset {position} is truncated")
        entries.append((mode, name, body[end + 1 : end + 1 + hash_length].hex()))
        position = end + 1 + hash_length
    return entries


def _varint_le(data: bytes, position: int) -> tuple[int, int]:
    """A little-endian base-128 number (delta sizes); ``(value, next position)``."""
    value = 0
    shift = 0
    while True:
        if position >= len(data):
            raise ParseError("delta is truncated inside a size")
        byte = data[position]
        position += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, position
        shift += 7
        if shift > 63:
            raise ParseError("delta size is too large")


class MissingObjectError(ParseError):
    """An object the repository refers to is not in it (e.g. a partial or shallow clone)."""


def apply_delta(
    base: bytes, delta: bytes, *, limit: int = MAX_OBJECT_SIZE, check: Callable[[], None] | None = None
) -> bytes:
    """Apply a git delta to ``base``; :class:`ParseError` for any inconsistency.

    ``check``, when given, is called every :data:`CHECK_EVERY` instructions; an
    exception it raises (e.g. a cancellation) stops the work and propagates.
    """
    source_size, position = _varint_le(delta, 0)
    target_size, position = _varint_le(delta, position)
    if source_size != len(base):
        raise ParseError(f"delta expects a {source_size}-byte base, not {len(base)} bytes")
    if target_size > limit:
        raise LimitError(f"object is larger than {limit} bytes")
    output = bytearray()
    length = len(delta)
    countdown = CHECK_EVERY
    while position < length:
        if check is not None:
            countdown -= 1
            if not countdown:
                countdown = CHECK_EVERY
                check()
        opcode = delta[position]
        position += 1
        if opcode & 0x80:
            offset = 0
            size = 0
            for bit, shift in ((0x01, 0), (0x02, 8), (0x04, 16), (0x08, 24)):
                if opcode & bit:
                    if position >= length:
                        raise ParseError("delta copy instruction is truncated")
                    offset |= delta[position] << shift
                    position += 1
            for bit, shift in ((0x10, 0), (0x20, 8), (0x40, 16)):
                if opcode & bit:
                    if position >= length:
                        raise ParseError("delta copy instruction is truncated")
                    size |= delta[position] << shift
                    position += 1
            if size == 0:
                size = 0x10000
            if offset + size > len(base):
                raise ParseError("delta copies beyond the end of its base")
            output += base[offset : offset + size]
        elif opcode:
            if position + opcode > length:
                raise ParseError("delta insert instruction is truncated")
            output += delta[position : position + opcode]
            position += opcode
        else:
            raise ParseError("delta uses the reserved opcode 0")
        if len(output) > target_size:
            raise ParseError("delta produces more data than it declares")
    if len(output) != target_size:
        raise ParseError(f"delta produces {len(output)} bytes but declares {target_size}")
    return bytes(output)


# ------------------------------------------------------------------- pack files


def _read_exact(handle: BinaryIO, offset: int, count: int, what: str) -> bytes:
    handle.seek(offset)
    data = handle.read(count)
    if len(data) != count:
        raise ParseError(f"{what} is truncated at offset {offset}")
    return data


class _Pack:
    """One ``pack-*.pack`` with its ``.idx``."""

    def __init__(self, index_path: str, hash_length: int) -> None:
        self.index_path = index_path
        self.pack_path = index_path[: -len(".idx")] + ".pack"
        self.hash_length = hash_length
        self._fanout: list[int] | None = None
        self._version = 0
        self._index_size = 0

    def _load_fanout(self, handle: BinaryIO) -> list[int]:
        if self._fanout is not None:
            return self._fanout
        self._index_size = os.fstat(handle.fileno()).st_size
        head = _read_exact(handle, 0, 8, "pack index")
        if head[:4] == _IDX_MAGIC:
            version = int.from_bytes(head[4:8], "big")
            if version != 2:
                raise ParseError(f"pack index version {version} is not supported")
            self._version = 2
            raw = _read_exact(handle, 8, 1024, "pack index")
        else:
            self._version = 1
            raw = _read_exact(handle, 0, 1024, "pack index")
        fanout = [int.from_bytes(raw[i : i + 4], "big") for i in range(0, 1024, 4)]
        if any(fanout[i] > fanout[i + 1] for i in range(255)) or fanout[255] > MAX_INDEX_OBJECTS:
            raise ParseError("pack index fan-out table is not monotonic")
        count = fanout[255]
        if self._version == 2:
            needed = 8 + 1024 + count * (self.hash_length + 8) + 2 * self.hash_length
        else:
            needed = 1024 + count * (self.hash_length + 4) + 2 * self.hash_length
        if self._index_size < needed:
            raise ParseError("pack index is shorter than its object count requires")
        self._fanout = fanout
        return fanout

    def find(self, raw_id: bytes) -> int | None:
        """The pack offset of an object, or ``None`` when this pack lacks it."""
        with open_regular(self.index_path) as handle:
            fanout = self._load_fanout(handle)
            first = raw_id[0]
            low = fanout[first - 1] if first else 0
            high = fanout[first]
            if low >= high:
                return None
            count = fanout[255]
            size = self.hash_length
            if self._version == 2:
                names = _read_exact(handle, 8 + 1024 + low * size, (high - low) * size, "pack index")
                stride, skip = size, 0
            else:
                names = _read_exact(handle, 1024 + low * (size + 4), (high - low) * (size + 4), "pack index")
                stride, skip = size + 4, 4
            lo, hi = 0, high - low
            while lo < hi:
                middle = (lo + hi) // 2
                name = names[middle * stride + skip : middle * stride + skip + size]
                if name < raw_id:
                    lo = middle + 1
                elif name > raw_id:
                    hi = middle
                else:
                    position = low + middle
                    if self._version == 1:
                        return int.from_bytes(names[middle * stride : middle * stride + 4], "big")
                    base = 8 + 1024 + count * (size + 4)
                    offset = int.from_bytes(_read_exact(handle, base + position * 4, 4, "pack index"), "big")
                    if offset & 0x80000000:
                        large = base + count * 4 + (offset & 0x7FFFFFFF) * 8
                        if large + 8 > self._index_size - 2 * size:
                            raise ParseError("pack index refers to a missing 64-bit offset")
                        offset = int.from_bytes(_read_exact(handle, large, 8, "pack index"), "big")
                    return offset
            return None

    def _inflate(self, handle: BinaryIO, offset: int, size: int, limit: int) -> bytes:
        if size > limit:
            raise LimitError(f"object is larger than {limit} bytes")
        decompressor = zlib.decompressobj()
        output = bytearray()
        handle.seek(offset)
        while not decompressor.eof:
            chunk = handle.read(_CHUNK)
            if not chunk:
                raise ParseError(f"pack data is truncated at offset {offset}")
            try:
                output += decompressor.decompress(chunk, size + 1 - len(output))
                while decompressor.unconsumed_tail and len(output) <= size and not decompressor.eof:
                    output += decompressor.decompress(decompressor.unconsumed_tail, size + 1 - len(output))
            except zlib.error as exc:
                raise ParseError(f"corrupt zlib data in a pack ({exc})") from None
            if len(output) > size:
                raise ParseError("a packed object inflates to more than its declared size")
        if len(output) != size:
            raise ParseError("a packed object inflates to less than its declared size")
        return bytes(output)

    def read_entry(self, handle: BinaryIO, offset: int, limit: int) -> tuple[int, int, bytes, int | bytes | None]:
        """``(type, data offset, inflated data, delta base)`` of the entry at ``offset``."""
        if offset < 12:
            raise ParseError(f"invalid pack offset {offset}")
        if offset >= os.fstat(handle.fileno()).st_size:
            # A 64-bit offset of 2**63 or more would make seek() raise ValueError.
            raise ParseError(f"pack offset {offset} is beyond the end of the pack")
        handle.seek(offset)
        header = handle.read(64)
        if not header:
            raise ParseError(f"pack data is truncated at offset {offset}")
        byte = header[0]
        kind = (byte >> 4) & 7
        size = byte & 15
        shift = 4
        position = 1
        while byte & 0x80:
            if position >= len(header) or shift > 60:
                raise ParseError(f"invalid object header at pack offset {offset}")
            byte = header[position]
            position += 1
            size |= (byte & 0x7F) << shift
            shift += 7
        base: int | bytes | None = None
        if kind == _OFS_DELTA:
            if position >= len(header):
                raise ParseError(f"truncated delta offset at pack offset {offset}")
            byte = header[position]
            position += 1
            distance = byte & 0x7F
            while byte & 0x80:
                if position >= len(header):
                    raise ParseError(f"truncated delta offset at pack offset {offset}")
                byte = header[position]
                position += 1
                distance = ((distance + 1) << 7) | (byte & 0x7F)
            if distance <= 0 or distance >= offset:
                raise ParseError(f"delta at pack offset {offset} points outside the pack")
            base = offset - distance
        elif kind == _REF_DELTA:
            if position + self.hash_length > len(header):
                raise ParseError(f"truncated delta base at pack offset {offset}")
            base = header[position : position + self.hash_length]
            position += self.hash_length
        elif kind not in _PACK_TYPES:
            raise ParseError(f"invalid object type {kind} at pack offset {offset}")
        data = self._inflate(handle, offset + position, size, limit)
        return kind, offset + position, data, base


class ObjectStore:
    """The objects of one repository: its ``objects`` directory and its alternates.

    ``truncated`` describes what was left unread (alternates past :data:`MAX_ALTERNATES`,
    unreadable or quoted alternates entries, packs past :data:`MAX_PACKS`); objects stored
    there look missing, so a caller reporting missing objects should say so.
    """

    def __init__(self, common_dir: str, hash_length: int = 20, *, check: Callable[[], None] | None = None) -> None:
        """``check``, when given, is called during long pack reads (once per delta link and every
        :data:`CHECK_EVERY` delta instructions); an exception it raises stops the read and propagates."""
        if hash_length not in (20, 32):
            raise ValueError("hash_length must be 20 (SHA-1) or 32 (SHA-256)")
        self.hash_length = hash_length
        self._check = check
        self.truncated: list[str] = []
        self.directories = self._directories(os.path.join(common_dir, "objects"), self.truncated)
        self._packs: list[_Pack] | None = None
        self._inflated = 0  # pack data inflated by every read of this store (MAX_INFLATED_PER_STORE)

    # -- discovery ---------------------------------------------------------------

    @staticmethod
    def _directories(primary: str, truncated: list[str]) -> list[str]:
        found = [os.path.normpath(primary)]
        pending = [(found[0], 0)]
        quoted = 0
        dropped = 0
        while pending:
            directory, depth = pending.pop(0)
            path = os.path.join(directory, "info", "alternates")
            if depth >= MAX_ALTERNATE_DEPTH or not os.path.isfile(path):
                continue
            try:
                text = read_capped(path, 64 << 10).decode("utf-8", "replace")
            except (OSError, ParseError) as exc:
                reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc) or type(exc).__name__
                truncated.append(f"the alternates file {path} cannot be read ({reason}), so its object folders were not read")
                continue
            for line in text.splitlines():
                entry = line.strip()
                if not entry or entry.startswith("#"):
                    continue
                if entry.startswith('"'):
                    quoted += 1
                    continue
                resolved = os.path.normpath(entry if os.path.isabs(entry) else os.path.join(directory, entry))
                if resolved not in found and os.path.isdir(resolved):
                    if len(found) >= MAX_ALTERNATES + 1:
                        dropped += 1
                        continue
                    found.append(resolved)
                    pending.append((resolved, depth + 1))
        if quoted:
            truncated.append(f"at least {quoted} quoted alternates entries were not read")
        if dropped:
            truncated.append(f"at least {dropped} alternate object folders past the cap of {MAX_ALTERNATES} were not read")
        return found

    def packs(self) -> list[_Pack]:
        if self._packs is None:
            packs = []
            dropped = 0
            for directory in self.directories:
                pack_dir = os.path.join(directory, "pack")
                try:
                    names = sorted(name for name in os.listdir(pack_dir) if name.endswith(".idx"))
                except OSError:
                    continue
                for name in names:
                    if not os.path.isfile(os.path.join(pack_dir, name[: -len(".idx")] + ".pack")):
                        continue
                    if len(packs) >= MAX_PACKS:
                        dropped += 1
                        continue
                    packs.append(_Pack(os.path.join(pack_dir, name), self.hash_length))
            if dropped:
                self.truncated.append(f"at least {dropped} pack files past the cap of {MAX_PACKS} were not read")
            self._packs = packs
        return self._packs

    # -- reading -----------------------------------------------------------------

    def _check_id(self, oid: str) -> bytes:
        if type(oid) is not str or not _OBJECT_ID.fullmatch(oid) or len(oid) != self.hash_length * 2:
            raise ParseError("invalid object id")
        return bytes.fromhex(oid)

    def _loose_path(self, oid: str) -> str | None:
        for directory in self.directories:
            path = os.path.join(directory, oid[:2], oid[2:])
            if os.path.isfile(path):
                return path
        return None

    def _verify(self, oid: str, kind: str, body: bytes) -> None:
        raw = kind.encode("ascii") + b" " + str(len(body)).encode("ascii") + b"\x00" + body
        if object_id(raw, self.hash_length * 2) != oid:
            raise ParseError(f"object {oid[:12]} is corrupt: its contents do not match its id")

    def _read_loose(self, path: str, oid: str, limit: int) -> tuple[str, bytes]:
        raw = decompress_object(read_capped(path, MAX_OBJECT_FILE), limit=limit + 64)
        kind, size, start = parse_object_header(raw)
        if size != len(raw) - start:
            raise ParseError(f"object {oid[:12]} has the wrong size")
        if size > limit:
            raise LimitError(f"object {oid[:12]} is larger than {limit} bytes")
        body = raw[start:]
        self._verify(oid, kind, body)
        return kind, body

    def _charge(self, budget: list[int], size: int) -> None:
        """Count ``size`` inflated bytes against the read's budget and the store's total."""
        budget[0] -= size
        self._inflated += size
        if budget[0] < 0:
            raise LimitError(f"reading one object inflates more than {MAX_INFLATED_PER_READ} bytes of pack data")
        if self._inflated > MAX_INFLATED_PER_STORE:
            raise LimitError(f"the repository's objects inflate to more than {MAX_INFLATED_PER_STORE} bytes")

    def _read_packed(
        self, pack: _Pack, offset: int, limit: int, depth: int, budget: list[int], visiting: set[str]
    ) -> tuple[str, bytes]:
        chain: list[bytes] = []
        with open_regular(pack.pack_path) as handle:
            current = offset
            while True:
                # ``depth`` counts the delta links of the reads this one is nested in (REF_DELTA bases),
                # so OFS_DELTA and REF_DELTA links share one cap.
                if depth + len(chain) > MAX_DELTA_DEPTH:
                    raise LimitError(f"delta chain longer than {MAX_DELTA_DEPTH}")
                kind, _, data, base = pack.read_entry(handle, current, limit)
                self._charge(budget, len(data))
                if kind in _PACK_TYPES:
                    result_kind, result = _PACK_TYPES[kind], data
                    break
                chain.append(data)
                if self._check is not None:
                    self._check()
                if isinstance(base, int):
                    current = base
                    continue
                assert isinstance(base, bytes)
                found = self._read(base.hex(), limit, depth + len(chain), budget, visiting)
                if found is None:
                    raise ParseError(f"the delta base {base.hex()[:12]} is missing")
                result_kind, result = found
                break
        for delta in reversed(chain):
            result = apply_delta(result, delta, limit=limit, check=self._check)
        return result_kind, result

    def _read(
        self,
        oid: str,
        limit: int,
        depth: int = 0,
        budget: list[int] | None = None,
        visiting: set[str] | None = None,
    ) -> tuple[str, bytes] | None:
        raw_id = self._check_id(oid)
        if budget is None:
            budget = [MAX_INFLATED_PER_READ]
        if visiting is None:
            visiting = set()
        if oid in visiting:
            raise ParseError(f"object {oid[:12]} is its own delta base")
        visiting.add(oid)
        path = self._loose_path(oid)
        if path is not None:
            return self._read_loose(path, oid, limit)
        for pack in self.packs():
            offset = pack.find(raw_id)
            if offset is not None:
                kind, body = self._read_packed(pack, offset, limit, depth, budget, visiting)
                self._verify(oid, kind, body)
                return kind, body
        return None

    def read(self, oid: str, *, limit: int = MAX_OBJECT_SIZE) -> tuple[str, bytes] | None:
        """``(type, body)`` of an object, ``None`` if the repository does not have it."""
        try:
            return self._read(oid, limit)
        except OSError as exc:
            raise ParseError(f"object {str(oid)[:12]} cannot be read: {exc.strerror or type(exc).__name__}") from None

    def kind(self, oid: str) -> str | None:
        """The type of an object (cheap for loose objects), or ``None`` if it is missing."""
        self._check_id(oid)
        path = self._loose_path(oid)
        if path is not None:
            try:
                header = _decompress_prefix(read_prefix(path, _HEADER_PREFIX), _HEADER_BYTES)
            except OSError as exc:
                raise ParseError(f"object {oid[:12]} cannot be read: {exc.strerror or type(exc).__name__}") from None
            return parse_object_header(header)[0]
        found = self.read(oid)
        return None if found is None else found[0]

    def peel(self, oid: str) -> str | None:
        """Follow annotated tags from ``oid`` to the object they finally name (``None`` if missing)."""
        current = oid
        for _ in range(MAX_PEEL_DEPTH):
            kind = self.kind(current)
            if kind is None:
                return None
            if kind != "tag":
                return current
            found = self.read(current)
            if found is None:  # pragma: no cover - kind() just found it
                return None
            target, target_type = parse_tag_object(found[1])
            if target_type != "tag":
                return target
            current = target
        raise LimitError("tags nest too deeply")

    def file_at(self, commit: str, name: str, *, limit: int = MAX_OBJECT_SIZE) -> bytes | None:
        """The contents of the file ``name`` in ``commit`` (``None`` if absent).

        ``name`` is a path relative to the top of the repository; ``/`` separates
        folders (``"plugin.json"``, ``"sub/plugin.json"``). Raises
        :class:`MissingObjectError` when the commit, a tree on the way or the
        file's blob is not in the repository, and :class:`ParseError` when one is corrupt.
        """
        parts = name.split("/")
        if len(parts) > MAX_PATH_DEPTH or any(part in ("", ".", "..") for part in parts):
            raise ParseError(f"invalid path {name[:200]!r}")
        found = self.read(commit)
        if found is None:
            raise MissingObjectError(f"commit {commit[:12]} is missing")
        if found[0] != "commit":
            raise ParseError(f"object {commit[:12]} is a {found[0]}, not a commit")
        tree_id = parse_commit_tree(found[1])
        tree = self.read(tree_id)
        if tree is None:
            raise MissingObjectError(f"tree {tree_id[:12]} of commit {commit[:12]} is missing")
        if tree[0] != "tree":
            raise ParseError(f"tree {tree_id[:12]} of commit {commit[:12]} is a {tree[0]}, not a tree")
        for index, part in enumerate(parts):
            wanted = part.encode("utf-8")
            last = index == len(parts) - 1
            for mode, entry, entry_id in parse_tree(tree[1], self.hash_length):
                if entry != wanted:
                    continue
                if not last:
                    if mode not in ("40000", "040000"):
                        return None
                    subtree = self.read(entry_id)
                    if subtree is None:
                        raise MissingObjectError(f"tree {entry_id[:12]} ({'/'.join(parts[: index + 1])}) is missing")
                    if subtree[0] != "tree":
                        raise ParseError(f"tree {entry_id[:12]} ({'/'.join(parts[: index + 1])}) is a {subtree[0]}")
                    tree = subtree
                    break
                if not mode.startswith("100"):
                    return None
                blob = self.read(entry_id, limit=limit)
                if blob is None:
                    raise MissingObjectError(f"blob {entry_id[:12]} ({name}) is missing")
                if blob[0] != "blob":
                    raise ParseError(f"blob {entry_id[:12]} ({name}) is a {blob[0]}, not a blob")
                return blob[1]
            else:
                return None
        return None  # pragma: no cover - the loop returns on the last part
