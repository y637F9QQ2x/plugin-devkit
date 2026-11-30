"""Filesystem helpers with hard caps and path-safety checks (standard library only)."""

from __future__ import annotations

import os
import re
from typing import Mapping

from .errors import LimitError, UnsafePathError, WriteRefusedError

__all__ = [
    "MAX_TREE_FILES",
    "MAX_WRITE_BYTES",
    "find_entry",
    "read_capped",
    "read_prefix",
    "split_relative_path",
    "write_tree",
]

MAX_TREE_FILES = 1000
MAX_WRITE_BYTES = 16 << 20
MAX_PATH_COMPONENTS = 32
MAX_COMPONENT_LENGTH = 128
MAX_LISTING = 10_000

_WINDOWS_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9]|conin\$|conout\$)(?:\..*)?", re.IGNORECASE)
_BAD_CHARS = re.compile(r'[\x00-\x1f\x7f<>:"|?*\\]')


def read_capped(path: str, limit: int) -> bytes:
    """Read a whole file, raising :class:`LimitError` if it is larger than ``limit`` bytes.

    ``OSError`` (missing file, permissions, a directory...) propagates.
    """
    with open(path, "rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise LimitError(f"{os.path.basename(path) or path} is larger than {limit} bytes")
    return data


def read_prefix(path: str, count: int) -> bytes:
    """The first ``count`` bytes of a file (fewer if the file is shorter)."""
    with open(path, "rb") as handle:
        return handle.read(count)


def find_entry(directory: str, name: str) -> str | None:
    """The directory entry named ``name``, matched exactly or else case-insensitively.

    Returns the entry's real name (so callers can warn about wrong case), or
    ``None``. Case-insensitive matches are resolved deterministically (sorted).
    """
    try:
        with os.scandir(directory) as entries:
            names = []
            for entry in entries:
                names.append(entry.name)
                if len(names) >= MAX_LISTING:
                    break
    except OSError:
        return None
    if name in names:
        return name
    folded = name.casefold()
    matches = sorted(entry for entry in names if entry.casefold() == folded)
    return matches[0] if matches else None


def split_relative_path(path: str) -> tuple[str, ...]:
    """Validate a portable relative path using ``/`` separators and return its parts.

    Rejects absolute paths, ``.``/``..`` components, empty components, backslashes,
    drive letters, characters Windows forbids, reserved device names and names
    ending in a dot or space. Raises :class:`UnsafePathError`.
    """
    if type(path) is not str or not path:
        raise UnsafePathError("a path must be a non-empty string")
    if path.startswith("/"):
        raise UnsafePathError(f"{path!r} is absolute")
    parts = path.split("/")
    if len(parts) > MAX_PATH_COMPONENTS:
        raise UnsafePathError(f"{path!r} has more than {MAX_PATH_COMPONENTS} components")
    for part in parts:
        if part in ("", ".", ".."):
            raise UnsafePathError(f"{path!r} contains an empty, '.' or '..' component")
        if len(part) > MAX_COMPONENT_LENGTH:
            raise UnsafePathError(f"{path!r} has a component longer than {MAX_COMPONENT_LENGTH} characters")
        if _BAD_CHARS.search(part):
            raise UnsafePathError(f"{path!r} contains a character that is not portable")
        if _WINDOWS_RESERVED.fullmatch(part):
            raise UnsafePathError(f"{path!r} uses a reserved Windows device name")
        if part.endswith((".", " ")):
            raise UnsafePathError(f"{path!r} has a component ending in a dot or space")
    return tuple(parts)


def _inside(root: str, target: str) -> bool:
    try:
        return os.path.commonpath([root, target]) == root
    except ValueError:  # different drives on Windows
        return False


def write_tree(root: str, files: Mapping[str, str], *, overwrite: bool = False) -> list[str]:
    """Write ``{relative path: text}`` under ``root`` as UTF-8 with LF line endings.

    Every path is validated and every conflict is detected before anything is
    written: an unsafe path raises :class:`UnsafePathError`, existing files
    raise :class:`WriteRefusedError` unless ``overwrite`` is true. Returns the
    written relative paths in sorted order.
    """
    if len(files) > MAX_TREE_FILES:
        raise LimitError(f"refusing to write more than {MAX_TREE_FILES} files")
    real_root = os.path.realpath(root)
    planned: list[tuple[str, str, bytes]] = []
    total = 0
    seen: set[str] = set()
    for relative in sorted(files):
        parts = split_relative_path(relative)
        content = files[relative]
        if type(content) is not str:
            raise TypeError(f"content for {relative!r} must be a str")
        folded = "/".join(parts).casefold()
        if folded in seen:
            raise UnsafePathError(f"{relative!r} differs from another path only by case")
        seen.add(folded)
        try:
            data = content.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(f"content for {relative!r} is not encodable as UTF-8") from None
        total += len(data)
        if total > MAX_WRITE_BYTES:
            raise LimitError(f"refusing to write more than {MAX_WRITE_BYTES} bytes")
        target = os.path.join(real_root, *parts)
        if not _inside(real_root, os.path.realpath(target)):
            raise UnsafePathError(f"{relative!r} resolves outside {root!r}")
        planned.append((relative, target, data))
    existing = [relative for relative, target, _ in planned if os.path.lexists(target)]
    if existing and not overwrite:
        raise WriteRefusedError(existing)
    blocked = [relative for relative, target, _ in planned if os.path.isdir(target)]
    if blocked:
        raise WriteRefusedError(blocked)
    written = []
    for relative, target, data in planned:
        directory = os.path.dirname(target)
        os.makedirs(directory, exist_ok=True)
        if not _inside(real_root, os.path.realpath(directory)):
            raise UnsafePathError(f"{relative!r} resolves outside {root!r}")
        try:
            # Exclusive creation: a file that appeared after the checks above is never clobbered.
            with open(target, "wb" if overwrite else "xb") as handle:
                handle.write(data)
        except FileExistsError:
            raise WriteRefusedError([relative]) from None
        written.append(relative)
    return written
