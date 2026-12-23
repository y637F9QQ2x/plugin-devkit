"""Shared test helpers: manifests, plugin folders, git repositories, fuzz data and
the AST checks of the engineering rules."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
import random
import sys
import zlib
from typing import Any

from plugin_devkit.core.scaffold import license_text

FUZZ_ITERATIONS = 2000
LICENSE_TEXT = license_text(2026, "Jane Doe")

VALID_README = """# Sample Tool

Summarizes things.

![screenshot](https://raw.githubusercontent.com/jane/sample-tool/main/docs/screenshot.png)

## Usage

Choose *Plugins > Sample Tool > Run*.

```sh
# not a heading, and ![not](an-image.png) either
```

## License

MIT, see [LICENSE](https://github.com/jane/sample-tool/blob/main/LICENSE).
"""

_VALID_MANIFEST: dict[str, Any] = {
    "pluginmetadataversion": 2,
    "name": "Sample Tool",
    "type": ["helper"],
    "api": ["python3"],
    "description": "Summarizes things",
    "longdescription": "",
    "license": {"name": "MIT", "text": LICENSE_TEXT},
    "platforms": ["Darwin", "Linux", "Windows"],
    "installinstructions": {"Darwin": "", "Linux": "", "Windows": ""},
    "dependencies": {},
    "version": "1.0.0",
    "author": "Jane Doe",
    "minimumbinaryninjaversion": 10601,
}


def valid_manifest() -> dict[str, Any]:
    """A manifest that passes every rule (together with LICENSE_TEXT and VALID_README)."""
    return copy.deepcopy(_VALID_MANIFEST)


def write_file(path: str, content: str | bytes) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    with open(path, "wb") as handle:
        handle.write(data)
    return path


_DEFAULT = object()


def write_plugin(
    root: str,
    *,
    manifest: Any = _DEFAULT,
    license: str | bytes | None = LICENSE_TEXT,
    readme: str | bytes | None = VALID_README,
    entry_point: bool = True,
    workflow: str | None = "name: release\non:\n  push:\n    tags: ['v*']\n",
) -> str:
    """A plugin folder; pass ``None`` to leave a file out, bytes/str for raw content."""
    os.makedirs(root, exist_ok=True)
    if manifest is not None:
        if manifest is _DEFAULT:
            manifest = valid_manifest()
        content = manifest if isinstance(manifest, (str, bytes)) else json.dumps(manifest, indent=2) + "\n"
        write_file(os.path.join(root, "plugin.json"), content)
    if license is not None:
        write_file(os.path.join(root, "LICENSE"), license)
    if readme is not None:
        write_file(os.path.join(root, "README.md"), readme)
    if entry_point:
        write_file(os.path.join(root, "__init__.py"), "")
    if workflow is not None:
        write_file(os.path.join(root, ".github", "workflows", "release.yml"), workflow)
    return root


# ------------------------------------------------------------------------- git


def loose_object(kind: str, body: bytes, hex_length: int = 40) -> tuple[str, bytes]:
    """``(object id, zlib-compressed loose object)`` exactly as git stores it."""
    raw = kind.encode("ascii") + b" " + str(len(body)).encode("ascii") + b"\x00" + body
    digest = hashlib.sha256(raw) if hex_length == 64 else hashlib.sha1(raw)
    return digest.hexdigest(), zlib.compress(raw)


def store_object(git_dir: str, kind: str, body: bytes, hex_length: int = 40) -> str:
    oid, compressed = loose_object(kind, body, hex_length)
    write_file(os.path.join(git_dir, "objects", oid[:2], oid[2:]), compressed)
    return oid


def commit_body(tree: str, message: str = "commit", parent: str | None = None) -> bytes:
    lines = [f"tree {tree}"]
    if parent:
        lines.append(f"parent {parent}")
    lines += ["author Jane Doe <jane@example.com> 1700000000 +0000", "committer Jane Doe <jane@example.com> 1700000000 +0000", "", message]
    return ("\n".join(lines) + "\n").encode("utf-8")


def tag_body(target: str, name: str, target_type: str = "commit") -> bytes:
    return (
        f"object {target}\ntype {target_type}\ntag {name}\n"
        "tagger Jane Doe <jane@example.com> 1700000000 +0000\n\nrelease\n"
    ).encode("utf-8")


class MockRepo:
    """A git repository written file by file (no git executable needed)."""

    def __init__(self, root: str, hex_length: int = 40) -> None:
        self.root = root
        self.git_dir = os.path.join(root, ".git")
        self.hex_length = hex_length
        os.makedirs(os.path.join(self.git_dir, "refs", "heads"), exist_ok=True)
        os.makedirs(os.path.join(self.git_dir, "refs", "tags"), exist_ok=True)
        tree = store_object(self.git_dir, "tree", b"", hex_length)
        self.first = store_object(self.git_dir, "commit", commit_body(tree, "first"), hex_length)
        self.second = store_object(self.git_dir, "commit", commit_body(tree, "second", self.first), hex_length)
        self.set_branch("main", self.second)
        self.set_head("ref: refs/heads/main\n")

    def set_head(self, content: str) -> None:
        write_file(os.path.join(self.git_dir, "HEAD"), content)

    def set_branch(self, name: str, oid: str) -> None:
        write_file(os.path.join(self.git_dir, "refs", "heads", *name.split("/")), oid + "\n")

    def lightweight_tag(self, name: str, oid: str) -> None:
        write_file(os.path.join(self.git_dir, "refs", "tags", *name.split("/")), oid + "\n")

    def annotated_tag(self, name: str, oid: str, *, loose_ref: bool = True) -> str:
        tag = store_object(self.git_dir, "tag", tag_body(oid, name), self.hex_length)
        if loose_ref:
            self.lightweight_tag(name, tag)
        return tag

    def packed_refs(self, lines: list[str]) -> None:
        write_file(os.path.join(self.git_dir, "packed-refs"), "\n".join(lines) + "\n")

    def commit_files(self, files: dict[str, str | bytes], message: str = "commit", parent: str | None = None) -> str:
        """A commit whose tree holds ``files`` (``/`` in a name makes subfolders); the branch moves to it."""
        tree = self._store_tree(files)
        commit = store_object(self.git_dir, "commit", commit_body(tree, message, parent), self.hex_length)
        self.set_branch("main", commit)
        return commit

    def _store_tree(self, files: dict[str, str | bytes]) -> str:
        folders: dict[str, dict[str, str | bytes]] = {}
        entries = []
        for name, content in files.items():
            head, slash, rest = name.partition("/")
            if slash:
                folders.setdefault(head, {})[rest] = content
                continue
            data = content.encode("utf-8") if isinstance(content, str) else content
            entries.append((name, b"100644", store_object(self.git_dir, "blob", data, self.hex_length)))
        for name, inner in folders.items():
            entries.append((name, b"40000", self._store_tree(inner)))
        entries.sort(key=lambda entry: entry[0] + ("/" if entry[1] == b"40000" else ""))  # git's tree order
        body = b"".join(mode + b" " + name.encode("utf-8") + b"\x00" + bytes.fromhex(oid) for name, mode, oid in entries)
        return store_object(self.git_dir, "tree", body, self.hex_length)


def plugin_files(root: str) -> dict[str, bytes]:
    """The top-level files of a plugin folder, to commit them with :meth:`MockRepo.commit_files`."""
    found = {}
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                found[name] = handle.read()
    return found


# ------------------------------------------------------- pack files and reftables

PACK_TYPES = {"commit": 1, "tree": 2, "blob": 3, "tag": 4}


def git_varint(value: int) -> bytes:
    """The offset encoding of OFS_DELTA (also the varint of reftable)."""
    out = [value & 0x7F]
    value >>= 7
    while value:
        value -= 1
        out.insert(0, 0x80 | (value & 0x7F))
        value >>= 7
    return bytes(out)


def delta_size(value: int) -> bytes:
    """The little-endian base-128 sizes at the start of a delta."""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def copy_op(offset: int, size: int) -> bytes:
    """A delta copy instruction (size 0x10000 is written as 0, like git does)."""
    opcode = 0x80
    tail = bytearray()
    for index in range(4):
        byte = (offset >> (8 * index)) & 0xFF
        if byte:
            opcode |= 1 << index
            tail.append(byte)
    encoded = 0 if size == 0x10000 else size
    for index in range(3):
        byte = (encoded >> (8 * index)) & 0xFF
        if byte:
            opcode |= 0x10 << index
            tail.append(byte)
    return bytes([opcode]) + bytes(tail)


def insert_ops(data: bytes) -> bytes:
    out = bytearray()
    for start in range(0, len(data), 127):
        chunk = data[start : start + 127]
        out.append(len(chunk))
        out += chunk
    return bytes(out)


def make_delta(base: bytes, target: bytes) -> bytes:
    """A valid delta: copy the common prefix of ``base`` (in 0x10000 pieces), insert the rest."""
    common = 0
    while common < min(len(base), len(target)) and base[common] == target[common]:
        common += 1
    ops = bytearray()
    position = 0
    while position < common:
        size = min(0x10000, common - position)
        ops += copy_op(position, size)
        position += size
    ops += insert_ops(target[common:])
    return delta_size(len(base)) + delta_size(len(target)) + bytes(ops)


def _pack_header(kind: int, size: int) -> bytes:
    byte = (kind << 4) | (size & 15)
    size >>= 4
    out = bytearray()
    while size:
        out.append(byte | 0x80)
        byte = size & 0x7F
        size >>= 7
    out.append(byte)
    return bytes(out)


class PackBuilder:
    """Writes a pack file and its index the way git lays them out."""

    def __init__(self, hex_length: int = 40) -> None:
        self.hex_length = hex_length
        self.entries: list[tuple[str, bytes]] = []  # (object id, encoded entry)
        self.bodies: dict[str, tuple[str, bytes]] = {}

    def _oid(self, kind: str, body: bytes) -> str:
        return loose_object(kind, body, self.hex_length)[0]

    def _offset(self, oid: str) -> int:
        offset = 12
        for entry_oid, data in self.entries:
            if entry_oid == oid:
                return offset
            offset += len(data)
        raise KeyError(oid)

    def add(self, kind: str, body: bytes) -> str:
        oid = self._oid(kind, body)
        self.entries.append((oid, _pack_header(PACK_TYPES[kind], len(body)) + zlib.compress(body)))
        self.bodies[oid] = (kind, body)
        return oid

    def add_ofs_delta(self, base: str, body: bytes, delta: bytes | None = None) -> str:
        kind, base_body = self.bodies[base]
        delta = make_delta(base_body, body) if delta is None else delta
        oid = self._oid(kind, body)
        distance = sum(len(data) for _, data in self.entries) + 12 - self._offset(base)
        self.entries.append((oid, _pack_header(6, len(delta)) + git_varint(distance) + zlib.compress(delta)))
        self.bodies[oid] = (kind, body)
        return oid

    def add_ref_delta(self, base: str, body: bytes, kind: str | None = None, delta: bytes | None = None, base_body: bytes | None = None) -> str:
        known = self.bodies.get(base)
        kind = kind or (known[0] if known else "blob")
        source = base_body if base_body is not None else (known[1] if known else b"")
        delta = make_delta(source, body) if delta is None else delta
        oid = self._oid(kind, body)
        self.entries.append((oid, _pack_header(7, len(delta)) + bytes.fromhex(base) + zlib.compress(delta)))
        self.bodies[oid] = (kind, body)
        return oid

    def pack_bytes(self) -> bytes:
        content = b"PACK" + (2).to_bytes(4, "big") + len(self.entries).to_bytes(4, "big")
        content += b"".join(data for _, data in self.entries)
        digest = hashlib.sha256 if self.hex_length == 64 else hashlib.sha1
        return content + digest(content).digest()

    def index_bytes(self, pack: bytes, *, version: int = 2, large_offsets: bool = False) -> bytes:
        digest = hashlib.sha256 if self.hex_length == 64 else hashlib.sha1
        rows = []
        offset = 12
        for oid, data in self.entries:
            rows.append((bytes.fromhex(oid), offset, zlib.crc32(data)))
            offset += len(data)
        rows.sort()
        fanout = [0] * 256
        for raw, _, _ in rows:
            for index in range(raw[0], 256):
                fanout[index] += 1
        trailer = pack[-digest().digest_size :]
        if version == 1:
            body = b"".join(count.to_bytes(4, "big") for count in fanout)
            body += b"".join(entry_offset.to_bytes(4, "big") + raw for raw, entry_offset, _ in rows)
        else:
            body = b"\xfftOc" + (2).to_bytes(4, "big") + b"".join(count.to_bytes(4, "big") for count in fanout)
            body += b"".join(raw for raw, _, _ in rows)
            body += b"".join(crc.to_bytes(4, "big") for _, _, crc in rows)
            large = b""
            for index, (_, entry_offset, _) in enumerate(rows):
                if large_offsets:
                    body += (0x80000000 | index).to_bytes(4, "big")
                    large += entry_offset.to_bytes(8, "big")
                else:
                    body += entry_offset.to_bytes(4, "big")
            body += large
        body += trailer
        return body + digest(body).digest()

    def write(self, git_dir: str, *, version: int = 2, large_offsets: bool = False, name: str = "") -> tuple[str, str]:
        pack = self.pack_bytes()
        name = name or hashlib.sha1(pack).hexdigest()
        directory = os.path.join(git_dir, "objects", "pack")
        pack_path = write_file(os.path.join(directory, f"pack-{name}.pack"), pack)
        index_path = write_file(
            os.path.join(directory, f"pack-{name}.idx"), self.index_bytes(pack, version=version, large_offsets=large_offsets)
        )
        return pack_path, index_path


def reftable_record(name: bytes, previous: bytes, value_type: int, value: bytes, update_delta: int = 0) -> bytes:
    prefix = 0
    while prefix < min(len(name), len(previous)) and name[prefix] == previous[prefix]:
        prefix += 1
    suffix = name[prefix:]
    return git_varint(prefix) + git_varint((len(suffix) << 3) | value_type) + suffix + git_varint(update_delta) + value


def reftable_value(kind: str, value: str = "", peeled: str = "") -> tuple[int, bytes]:
    if kind == "deletion":
        return 0, b""
    if kind == "symref":
        target = value.encode("utf-8")
        return 3, git_varint(len(target)) + target
    if peeled:
        return 2, bytes.fromhex(value) + bytes.fromhex(peeled)
    return 1, bytes.fromhex(value)


def reftable_bytes(
    blocks: list[list[tuple[str, str, str, str]]],
    *,
    version: int = 1,
    hash_id: bytes = b"sha1",
    block_size: int = 0,
    restarts: int = 1,
) -> bytes:
    """A reftable file with the given ref blocks of ``(name, kind, value, peeled)`` records."""
    header = b"REFT" + bytes([version]) + block_size.to_bytes(3, "big") + (1).to_bytes(8, "big") + (9).to_bytes(8, "big")
    if version == 2:
        header += hash_id
    data = bytearray(header)
    for number, records in enumerate(blocks):
        start = 0 if number == 0 else len(data)
        body = bytearray()
        previous = b""
        offsets = []
        for name, kind, value, peeled in records:
            offsets.append(len(data) + 4 + len(body) - start)
            value_type, encoded = reftable_value(kind, value, peeled)
            raw = name.encode("utf-8")
            body += reftable_record(raw, previous, value_type, encoded)
            previous = raw
        restart_table = b"".join(offset.to_bytes(3, "big") for offset in offsets[:restarts]) + min(restarts, len(offsets)).to_bytes(2, "big")
        block_len = (len(data) - start) + 4 + len(body) + len(restart_table)
        data += b"r" + block_len.to_bytes(3, "big") + body + restart_table
        if block_size and number + 1 < len(blocks):
            data += b"\x00" * (-len(data) % block_size)
    footer = header + b"\x00" * 40
    footer += zlib.crc32(footer).to_bytes(4, "big")
    return bytes(data) + footer


OFFICIAL_WORKFLOW = (
    "name: Release\non:\n  workflow_dispatch:\npermissions:\n  contents: write\njobs:\n  release:\n"
    "    runs-on: ubuntu-latest\n    steps:\n      - uses: Vector35/plugin_actions@v1\n"
)


# ------------------------------------------------------------------------ fuzz

_STRINGS = (
    "",
    " ",
    "name",
    "Binary Ninja Plugin",
    "python3",
    "python2",
    "helper",
    "Windows",
    "1.0.0",
    "v1.0",
    "MIT",
    "\x00",
    "\ud800",
    "\u202e",
    "a" * 300,
    "![x](img.png)",
    "<img src=x.png>",
)


def random_json(rng: random.Random, depth: int = 0) -> Any:
    """Random JSON-like values that favour the shapes manifests use."""
    choice = rng.randrange(10 if depth < 4 else 6)
    if choice == 0:
        return rng.choice([None, True, False])
    if choice == 1:
        return rng.choice([0, 2, -1, 10601, 1 << 70, 3164.0, float("nan"), float("inf")])
    if choice in (2, 3):
        return rng.choice(_STRINGS)
    if choice == 4:
        return "".join(chr(rng.randrange(0, 0x3000)) for _ in range(rng.randrange(0, 12)))
    if choice == 5:
        return rng.randrange(-5, 20000)
    if choice in (6, 7):
        return [random_json(rng, depth + 1) for _ in range(rng.randrange(0, 5))]
    keys = list(_VALID_MANIFEST) + ["name", "text", "pip", "Windows", "unknown", "", "Name"]
    return {rng.choice(keys): random_json(rng, depth + 1) for _ in range(rng.randrange(0, 8))}


def mutated_manifest(rng: random.Random) -> Any:
    manifest = valid_manifest()
    for _ in range(rng.randrange(1, 4)):
        action = rng.randrange(3)
        key = rng.choice(list(_VALID_MANIFEST))
        if action == 0:
            manifest.pop(key, None)
        elif action == 1:
            manifest[key] = random_json(rng)
        else:
            manifest[rng.choice(["extra", "Name", key.upper()])] = random_json(rng)
    return manifest


def random_text(rng: random.Random, alphabet: str, length: int) -> str:
    return "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, length)))


def mutate_bytes(rng: random.Random, data: bytes, edits: int = 4) -> bytes:
    buffer = bytearray(data)
    for _ in range(rng.randrange(1, edits + 1)):
        if not buffer or rng.random() < 0.3:
            buffer.insert(rng.randrange(len(buffer) + 1), rng.getrandbits(8))
        elif rng.random() < 0.5:
            buffer[rng.randrange(len(buffer))] = rng.getrandbits(8)
        else:
            del buffer[rng.randrange(len(buffer))]
    return bytes(buffer)


# ----------------------------------------------------------- engineering rules

BINARY_NINJA_MODULES = {"binaryninja", "binaryninjaui", "PySide6"}
DANGEROUS_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint", "input"}
DANGEROUS_MODULES = {
    "subprocess",
    "socket",
    "ssl",
    "urllib",
    "http",
    "ftplib",
    "smtplib",
    "telnetlib",
    "requests",
    "pickle",
    "marshal",
    "shelve",
    "ctypes",
    "multiprocessing",
    "webbrowser",
    "asyncio",
}
DANGEROUS_OS = {
    "system",
    "popen",
    "startfile",
    "fork",
    "forkpty",
    "remove",
    "unlink",
    "rmdir",
    "removedirs",
    "kill",
    "killpg",
    "truncate",
    "rename",
    "renames",
    "replace",
}
# Method names that delete files whatever object they are called on (pathlib.Path(...).unlink()).
DANGEROUS_METHODS = {"unlink", "rmdir"}
DANGEROUS_OS_PREFIXES = ("spawn", "exec", "posix_spawn")
# Functions of other standard modules that delete or move files or import code by name.
DANGEROUS_MODULE_FUNCTIONS = {
    "shutil": {"rmtree", "move"},
    "importlib": {"import_module"},
}


def dangerous_os_name(name: str) -> bool:
    """True for an ``os`` function plugin code must not use (process creation, deleting files)."""
    return name in DANGEROUS_OS or name.startswith(DANGEROUS_OS_PREFIXES)


def dangerous_module_function(module: str, name: str) -> bool:
    """True for ``module.name`` that plugin code must not use (``os`` and :data:`DANGEROUS_MODULE_FUNCTIONS`)."""
    if module == "os":
        return dangerous_os_name(name)
    return name in DANGEROUS_MODULE_FUNCTIONS.get(module, ())


def _module_aliases(tree: ast.AST) -> dict[str, str]:
    """Local names bound to a watched module: ``import os`` and ``import os as o`` both count."""
    watched = {"os"} | set(DANGEROUS_MODULE_FUNCTIONS)
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname is None:
                    top = alias.name.split(".")[0]
                    if top in watched:
                        aliases[top] = top  # ``import os.path`` binds ``os`` too
                elif alias.name in watched:
                    aliases[alias.asname] = alias.name
    return aliases
NEWER_NAMES = {
    ("typing", "Self"),
    ("typing", "override"),
    ("typing", "Never"),
    ("typing", "LiteralString"),
    ("typing", "assert_never"),
    ("typing", "reveal_type"),
    ("typing", "TypeVarTuple"),
    ("typing", "Unpack"),
    ("datetime", "UTC"),
    ("itertools", "batched"),
    ("enum", "StrEnum"),
    ("contextlib", "chdir"),
    ("hashlib", "file_digest"),
    ("asyncio", "TaskGroup"),
}


def imports(tree: ast.AST) -> list[tuple[int, str, list[str]]]:
    """(level, module, imported names) for every import statement."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((0, alias.name, []) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.append((node.level, node.module or "", [alias.name for alias in node.names]))
    return found


def rule_violations(path: str, source: str, package: str) -> list[str]:
    """Engineering-rule violations of one plugin source file (``path`` is repo-relative)."""
    problems: list[str] = []
    try:
        tree = ast.parse(source, filename=path, feature_version=(3, 10))
    except SyntaxError as exc:
        return [f"{path}: not Python 3.10 syntax ({exc})"]
    may_import_bn = path in (f"{package}/plugin.py", f"{package}/bn_adapter.py")
    for level, module, names in imports(tree):
        top = module.split(".")[0]
        if level == 0:
            if top == package:
                problems.append(f"{path}: absolute import of the package")
            elif top in BINARY_NINJA_MODULES:
                # binaryninja, and for UI plugins binaryninjaui and the PySide6 it ships, belong
                # in the adapter and the registration module only.
                if not may_import_bn:
                    problems.append(f"{path}: imports {top}")
            elif top not in sys.stdlib_module_names:
                problems.append(f"{path}: imports the non-standard module {module}")
            if top in DANGEROUS_MODULES:
                problems.append(f"{path}: imports {module}")
        for name in names:
            if (module, name) in NEWER_NAMES:
                problems.append(f"{path}: imports {module}.{name}, newer than Python 3.10")
            if level == 0 and dangerous_module_function(module, name):
                problems.append(f"{path}: imports {module}.{name}")
        if module.split(".")[0] == "tomllib":
            problems.append(f"{path}: imports tomllib")
    aliases = _module_aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            function = node.func
            if isinstance(function, ast.Name) and function.id in DANGEROUS_CALLS:
                problems.append(f"{path}:{node.lineno}: calls {function.id}")
            if (
                isinstance(function, ast.Name)
                and function.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[0], ast.Name)
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
            ):
                # Only a literal dangerous name: ``getattr(os, "O_BINARY", 0)`` stays allowed.
                module = aliases.get(node.args[0].id, node.args[0].id)
                if dangerous_module_function(module, node.args[1].value):
                    problems.append(f"{path}:{node.lineno}: uses {module}.{node.args[1].value}")
            if (
                isinstance(function, ast.Attribute)
                and function.attr in DANGEROUS_METHODS
                and not (isinstance(function.value, ast.Name) and function.value.id in aliases)
            ):
                # A watched module (os.unlink) is reported below; this catches Path(...).unlink().
                problems.append(f"{path}:{node.lineno}: calls .{function.attr}()")
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            # vars(os)["system"] and os.__dict__["system"] reach the same function by name.
            holder = node.value
            target = None
            if (
                isinstance(holder, ast.Call)
                and isinstance(holder.func, ast.Name)
                and holder.func.id == "vars"
                and len(holder.args) == 1
                and isinstance(holder.args[0], ast.Name)
            ):
                target = holder.args[0].id
            elif isinstance(holder, ast.Attribute) and holder.attr == "__dict__" and isinstance(holder.value, ast.Name):
                target = holder.value.id
            if target is not None:
                module = aliases.get(target, target)
                if dangerous_module_function(module, node.slice.value):
                    problems.append(f"{path}:{node.lineno}: uses {module}.{node.slice.value}")
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if (node.value.id, node.attr) in NEWER_NAMES:
                problems.append(f"{path}:{node.lineno}: uses {node.value.id}.{node.attr}")
            module = aliases.get(node.value.id, node.value.id)
            if dangerous_module_function(module, node.attr):
                # Called or not: a reference such as ``run = os.system`` is as dangerous as a call.
                problems.append(f"{path}:{node.lineno}: uses {module}.{node.attr}")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and getattr(node, "type_params", None):
            problems.append(f"{path}:{node.lineno}: uses PEP 695 generics")
        if type(node).__name__ in {"TypeAlias", "TryStar"}:
            problems.append(f"{path}:{node.lineno}: uses {type(node).__name__}")
    has_code = any(isinstance(node, (ast.FunctionDef, ast.ClassDef)) for node in tree.body)
    future = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(alias.name == "annotations" for alias in node.names)
        for node in tree.body
    )
    if has_code and not future:
        problems.append(f"{path}: lacks 'from __future__ import annotations'")
    return problems


_CANONICAL_ENTRY_HANDLER = ast.dump(
    ast.parse(
        "try:\n"
        "    pass\n"
        "except ImportError as _exc:\n"
        '    if __package__ and (_exc.name or "").partition(".")[0] != "binaryninja":\n'
        "        raise\n"
    ).body[0].handlers[0]  # type: ignore[attr-defined]
)


def entry_point_violations(source: str, package: str) -> list[str]:
    """The root __init__.py must be::

        try:
            from .<pkg>.plugin import register as _r

            _r()
        except ImportError as _exc:
            if __package__ and (_exc.name or "").partition(".")[0] != "binaryninja":
                raise

    Only a missing Binary Ninja API is tolerated; ``except ImportError: pass`` would
    also hide real import bugs (a broken relative import, a renamed symbol).
    """
    tree = ast.parse(source)
    handlers = [node for node in tree.body if isinstance(node, ast.Try)]
    if len(handlers) != 1:
        return ["the entry point needs exactly one try statement"]
    handler = handlers[0]
    first = handler.body[0]
    problems = []
    if not (isinstance(first, ast.ImportFrom) and first.level == 1 and first.module == f"{package}.plugin"):
        problems.append("the entry point must import .<pkg>.plugin relatively")
    elif [(alias.name, alias.asname) for alias in first.names] != [("register", "_r")]:
        problems.append("the entry point must import register as _r")
    call = handler.body[1] if len(handler.body) > 1 else None
    if not (isinstance(call, ast.Expr) and isinstance(call.value, ast.Call) and getattr(call.value.func, "id", "") == "_r"):
        problems.append("the entry point must call _r()")
    if not (len(handler.handlers) == 1 and getattr(handler.handlers[0].type, "id", "") == "ImportError"):
        problems.append("the entry point must catch ImportError only")
        return problems
    caught = handler.handlers[0]
    guard = caught.body[0] if len(caught.body) == 1 else None
    if caught.name != "_exc":
        problems.append("the entry point must bind the ImportError as _exc")
    if not (
        isinstance(guard, ast.If)
        and len(guard.body) == 1
        and isinstance(guard.body[0], ast.Raise)
        and guard.body[0].exc is None
        and not guard.orelse
    ):
        problems.append("the entry point's handler must be one 'if' whose body is a bare 'raise'")
    if ast.dump(caught) != _CANONICAL_ENTRY_HANDLER:
        problems.append(
            "the entry point must re-raise every ImportError except a missing binaryninja: "
            "if __package__ and (_exc.name or \"\").partition(\".\")[0] != \"binaryninja\": raise"
        )
    return problems
