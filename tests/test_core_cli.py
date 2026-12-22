"""The command line interface: every command, output format and exit status."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest
from devkit_helpers import MockRepo, VALID_README, valid_manifest, write_file, write_plugin

from plugin_devkit.core.cli import main
from plugin_devkit.core.issues import from_json
from plugin_devkit.core.repo import lint_folder
from plugin_devkit.core.rules import RULES

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = main(list(args), stdout=out, stderr=err)
    return status, out.getvalue(), err.getvalue()


def test_rules_command():
    status, out, _ = run("rules")
    assert status == 0 and len(out.splitlines()) == len(RULES)
    assert all(rule.code in out for rule in RULES)


def test_lint_command(tmp_path):
    root = write_plugin(str(tmp_path / "good"))
    status, out, _ = run("lint", root)
    assert status == 0 and "Result: PASS" in out
    manifest = valid_manifest()
    manifest["version"] = "v1.0"
    bad = write_plugin(str(tmp_path / "warn"), manifest=manifest)
    assert run("lint", bad)[0] == 0
    assert run("lint", bad, "--strict")[0] == 1
    status, out, _ = run("lint", bad, "--format", "json")
    assert status == 0 and [issue.code for issue in from_json(out)] == ["version-format"]
    status, out, _ = run("lint", bad, "--format", "markdown")
    assert out.startswith("# Lint Plugin Folder\n") and "`version-format`" in out
    assert run("lint", root, "--build", "5000", "--strict")[0] == 1
    manifest["api"] = ["python2"]
    failing = write_plugin(str(tmp_path / "bad"), manifest=manifest)
    assert run("lint", failing)[0] == 1
    status, _, err = run("lint", str(tmp_path / "missing"))
    assert status == 2 and "is not a directory" in err


def test_readme_command(tmp_path):
    good = write_file(str(tmp_path / "README.md"), VALID_README)
    assert run("readme", good)[0] == 0
    bad = write_file(str(tmp_path / "BAD.md"), "![x](a.png)")
    status, out, _ = run("readme", bad)
    assert status == 1 and "BAD.md:1" in out and "image-relative" in out
    status, _, err = run("readme", str(tmp_path / "missing.md"))
    assert status == 2 and err.startswith("error: ")


def test_readme_command_caps_the_findings(tmp_path):
    # Every other checker caps its findings; a README with thousands of relative images
    # must not produce an unbounded report either.
    readme = write_file(str(tmp_path / "README.md"), VALID_README + "\n![x](a.png)\n" * 2000)
    status, out, _ = run("readme", readme, "--format", "json")
    issues = from_json(out)
    assert status == 1 and len(issues) == 501
    assert issues[-1].code == "issues-truncated"


def test_release_command(tmp_path):
    root = write_plugin(str(tmp_path / "repo"))
    repo = MockRepo(root)
    assert run("release", root)[0] == 1  # no tag yet
    repo.annotated_tag("v1.0.0", repo.second)
    status, out, _ = run("release", root)
    assert status == 0 and "Result: PASS" in out


def test_scaffold_command(tmp_path):
    destination = str(tmp_path / "new")
    status, out, _ = run("scaffold", destination, "--name", "Tool Kit", "--author", "Jane Doe", "--features", "ci,settings", "--year", "2026")
    assert status == 0 and "created plugin.json" in out and "created tool_kit/plugin.py" in out
    assert os.path.isfile(os.path.join(destination, ".github", "workflows", "ci.yml"))
    assert not os.path.exists(os.path.join(destination, ".github", "workflows", "release.yml"))
    assert lint_folder(destination) == []
    status, _, err = run("scaffold", destination, "--name", "Tool Kit", "--author", "Jane Doe")
    assert status == 2 and "refusing to overwrite" in err
    status, _, err = run(
        "scaffold", str(tmp_path / "other"), "--name", "Tool\\Kit", "--author", "", "--package", "Bad", "--description", "x"
    )
    assert status == 2 and len(err.splitlines()) == 3
    status, _, err = run("scaffold", str(tmp_path / "third"), "--name", "T", "--author", "A", "--features", "bogus")
    assert status == 2 and "unknown feature" in err


def test_usage_errors(capsys):
    assert run()[0] == 2
    assert run("bogus")[0] == 2
    assert run("lint")[0] == 2
    assert run("--help")[0] == 0
    capsys.readouterr()


@pytest.mark.parametrize(
    ("command", "words"),
    [("lint", "plugin folder"), ("readme", "README file"), ("release", "git checkout")],
)
def test_positional_arguments_are_described_in_help(capsys, command, words):
    status, out, err = run(command, "--help")
    captured = capsys.readouterr()
    assert status == 0
    assert words in out + err + captured.out + captured.err


def test_output_survives_a_narrow_console_encoding(tmp_path):
    manifest = valid_manifest()
    manifest["name"] = "\u4e2d\u6587 Plugin"
    root = write_plugin(str(tmp_path / "p"), manifest=manifest)
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="ascii")
    assert main(["lint", root, "--strict"], stdout=stream, stderr=io.StringIO()) == 1
    stream.flush()
    assert b"\\u4e2d\\u6587" in raw.getvalue()


def test_module_entry_point_runs_as_a_subprocess():
    result = subprocess.run(
        [sys.executable, "-m", "plugin_devkit.core.cli", "rules"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0 and "image-relative" in result.stdout


@pytest.mark.parametrize("output_format", ["text", "markdown", "json"])
def test_all_formats_report_the_same_findings(tmp_path, output_format):
    manifest = valid_manifest()
    manifest["api"] = ["python2"]
    root = write_plugin(str(tmp_path / "p"), manifest=manifest)
    status, out, _ = run("lint", root, "--format", output_format)
    assert status == 1 and "api-python2" in out
    if output_format == "json":
        assert json.loads(out)[0]["field"] == "api[0]"
