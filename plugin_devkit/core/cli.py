"""Command line interface; runs without Binary Ninja (for example in CI).

Usage, from the Author Devkit folder::

    python -m plugin_devkit.core.cli lint PATH [--format FORMAT] [--strict] [--build N]
    python -m plugin_devkit.core.cli readme FILE [--format FORMAT] [--strict]
    python -m plugin_devkit.core.cli release PATH [--format FORMAT] [--strict] [--build N]
    python -m plugin_devkit.core.cli scaffold DEST --name NAME --author AUTHOR [--package PKG]
            [--features LIST] [--description TEXT] [--year YEAR] [--version VERSION]
            [--types LIST] [--minimum-build N] [--requirement SPEC ...]
    python -m plugin_devkit.core.cli rules

FORMAT is ``text`` (default), ``markdown``, ``json``, ``github`` (GitHub Actions
annotations) or ``sarif`` (SARIF 2.1.0 for code scanning).

Exit status: 0 when the check passes, 1 when it fails (an error, or a warning
with ``--strict``), 2 for usage errors and unreadable input.
"""

from __future__ import annotations

import argparse
import os
import sys
from types import MappingProxyType
from typing import Mapping, Sequence, TextIO

from .. import __version__
from .errors import DevkitError, ParseError
from .fsutil import read_capped, write_tree
from .issues import Issue, cap, failed, to_json
from .linter import PLUGIN_TYPES
from .readme_checker import check_readme
from .release_checker import check_release_ready
from .repo import MAX_README_BYTES, lint_folder
from .report import render_github, render_markdown, render_sarif, render_text
from .rules import RULES
from .scaffold import (
    DEFAULT_MINIMUM_BUILD,
    DEFAULT_VERSION,
    FEATURES,
    generate_scaffold,
    parse_features,
    plugin_name_warnings,
    suggest_package_name,
)
from .textutil import decode_text, escape_controls

__all__ = ["FORMATS", "TITLES", "main"]

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
FORMATS: tuple[str, ...] = ("text", "markdown", "json", "github", "sarif")
TITLES: Mapping[str, str] = MappingProxyType(
    {"lint": "Lint Plugin Folder", "readme": "Check README", "release": "Check Release Readiness"}
)
"""Report titles: the same names as the Binary Ninja commands."""


def _emit(stream: TextIO, text: str) -> None:
    """Write text even to consoles whose encoding cannot represent all of it."""
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(encoding, "backslashreplace").decode(encoding, "replace"))


def _types(text: str) -> list[str]:
    values = [token for token in text.replace(";", ",").replace(" ", ",").split(",") if token]
    unknown = [value for value in values if value not in PLUGIN_TYPES]
    if unknown or not values:
        raise argparse.ArgumentTypeError(f"choose from {', '.join(PLUGIN_TYPES)} (comma separated)")
    return values


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m plugin_devkit.core.cli",
        description="Lint and scaffold Binary Ninja plugins without Binary Ninja.",
    )
    parser.add_argument("--version", action="version", version=f"Author Devkit {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    def add_output(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--format",
            choices=FORMATS,
            default="text",
            help="text (default), markdown, json, github (workflow annotations) or sarif",
        )
        command.add_argument("--strict", action="store_true", help="fail on warnings too")

    lint = commands.add_parser("lint", help="lint plugin.json, LICENSE, README.md and requirements.txt in a plugin folder")
    lint.add_argument("path", help="plugin folder (the one that holds plugin.json)")
    lint.add_argument("--build", type=int, default=None, help="compare with this Binary Ninja build number")
    add_output(lint)

    readme = commands.add_parser("readme", help="check a README file")
    readme.add_argument("path", help="README file to check")
    add_output(readme)

    release = commands.add_parser("release", help="check that a plugin repository is ready to release")
    release.add_argument("path", help="plugin folder inside a git checkout")
    release.add_argument("--build", type=int, default=None, help="compare with this Binary Ninja build number")
    add_output(release)

    scaffold = commands.add_parser("scaffold", help="generate a new plugin repository")
    scaffold.add_argument("dest", help="folder to create the files in (existing files are never overwritten)")
    scaffold.add_argument("--name", required=True, help="display name for plugin.json")
    scaffold.add_argument("--author", required=True)
    scaffold.add_argument("--package", default=None, help="Python package name (derived from --name by default)")
    scaffold.add_argument(
        "--features",
        default="all",
        help=f"comma separated from {', '.join(FEATURES)}; 'all' (default) or 'none'",
    )
    scaffold.add_argument("--description", default=None, help="the one-line plugin.json description")
    scaffold.add_argument("--year", type=int, default=None, help="copyright year for LICENSE (default: this year)")
    scaffold.add_argument("--version", dest="plugin_version", default=DEFAULT_VERSION, help="plugin version (default 1.0.0)")
    scaffold.add_argument(
        "--types", type=_types, default=None, help=f"plugin types, comma separated from {', '.join(PLUGIN_TYPES)} (default helper)"
    )
    scaffold.add_argument(
        "--minimum-build",
        type=int,
        default=DEFAULT_MINIMUM_BUILD,
        help=f"minimumbinaryninjaversion (default {DEFAULT_MINIMUM_BUILD})",
    )
    scaffold.add_argument(
        "--requirement",
        action="append",
        default=None,
        metavar="SPEC",
        help="a requirements.txt line such as pefile>=2023.2.7 (repeat for more)",
    )

    commands.add_parser("rules", help="list every rule code")
    return parser


def _report(
    title: str, subject: str, issues: list[Issue], output_format: str, strict: bool, stdout: TextIO, base: str = ""
) -> int:
    if output_format == "json":
        _emit(stdout, to_json(issues))
    elif output_format == "markdown":
        _emit(stdout, render_markdown(title, issues, subject=subject, warnings_as_errors=strict))
    elif output_format == "github":
        _emit(stdout, render_github(issues, base=base))
    elif output_format == "sarif":
        _emit(stdout, render_sarif(issues, base=base, version=__version__))
    else:
        _emit(stdout, render_text(title, issues, subject=subject, warnings_as_errors=strict))
    return EXIT_FAIL if failed(issues, warnings_as_errors=strict) else EXIT_PASS


def _base(path: str) -> str:
    """The checked folder relative to the working directory (the repository root in CI)."""
    try:
        relative = os.path.relpath(path)
    except ValueError:  # another drive on Windows
        return path.replace("\\", "/")
    return "" if relative == "." else relative.replace("\\", "/")


def _readme(path: str) -> list[Issue]:
    data = read_capped(path, MAX_README_BYTES)
    return cap(check_readme(decode_text(data).text, field=os.path.basename(path) or "README.md"))


def main(argv: Sequence[str] | None = None, *, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    try:
        args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    except SystemExit as exc:
        return EXIT_USAGE if exc.code not in (0, None) else EXIT_PASS
    try:
        if args.command == "lint":
            if not os.path.isdir(args.path):
                _emit(err, f"error: {escape_controls(args.path)} is not a directory\n")
                return EXIT_USAGE
            issues = lint_folder(args.path, running_build=args.build)
            return _report(TITLES["lint"], args.path, issues, args.format, args.strict, out, _base(args.path))
        if args.command == "readme":
            issues = _readme(args.path)
            base = _base(os.path.dirname(args.path) or ".")
            return _report(TITLES["readme"], args.path, issues, args.format, args.strict, out, base)
        if args.command == "release":
            issues = check_release_ready(args.path, running_build=args.build)
            return _report(TITLES["release"], args.path, issues, args.format, args.strict, out, _base(args.path))
        if args.command == "scaffold":
            files = generate_scaffold(
                args.name,
                args.package or suggest_package_name(args.name),
                args.author,
                list(parse_features(args.features)),
                **({"description": args.description} if args.description is not None else {}),
                year=args.year,
                version=args.plugin_version,
                minimum_build=args.minimum_build,
                plugin_types=args.types,
                requirements=args.requirement,
            )
            written = write_tree(args.dest, files)
            _emit(out, "".join(f"created {escape_controls(path)}\n" for path in written))
            for warning in plugin_name_warnings(args.name):
                _emit(err, f"note: {escape_controls(warning)}\n")
            return EXIT_PASS
        for rule in RULES:
            _emit(out, f"{rule.code:<38} {rule.severity:<8} {rule.checker:<13} {rule.summary}\n")
        return EXIT_PASS
    except (DevkitError, ParseError, OSError, ValueError) as exc:
        problems = getattr(exc, "problems", None) or (str(exc),)
        for problem in problems:
            _emit(err, f"error: {escape_controls(str(problem))}\n")
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover - exercised through a subprocess test
    raise SystemExit(main())
