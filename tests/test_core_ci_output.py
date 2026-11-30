"""CI output: GitHub annotations, SARIF, finding order and locations, and the new CLI options."""

from __future__ import annotations

import io
import json
import os

from devkit_helpers import MockRepo, valid_manifest, write_file, write_plugin

from plugin_devkit import __version__
from plugin_devkit.core.cli import main
from plugin_devkit.core.issues import ERROR, INFO, WARNING, Issue
from plugin_devkit.core.report import issue_file, ordered, render_github, render_markdown, render_sarif, render_text, where
from plugin_devkit.core.rules import RULES

ISSUES = [
    Issue("README.md", "image uses http://", WARNING, "image-insecure", 4),
    Issue("version", "bad, version: 100%\nnext line", ERROR, "version-invalid", 12),
    Issue("(all)", "1 more issue was not listed", INFO, "issues-truncated"),
    Issue("git", "no tag", ERROR, "release-tag-missing"),
    Issue("longdescription", "image x", ERROR, "image-relative"),
    Issue("docs.md", "image y", ERROR, "image-relative", 2),
    Issue("dependencies.pip", "disagree", WARNING, "dependencies-pip-mismatch"),
    Issue("requirements.txt", "bad", ERROR, "requirements-invalid", 3),
    Issue("plugin.json", "not JSON", ERROR, "manifest-invalid-json", 1),
    Issue(".github/workflows/release.yml", "empty", WARNING, "release-workflow-empty"),
]


def run(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = main(list(args), stdout=out, stderr=err)
    return status, out.getvalue(), err.getvalue()


def test_findings_are_ordered_by_severity():
    assert [issue.severity for issue in ordered(ISSUES)] == [ERROR] * 6 + [WARNING] * 3 + [INFO]
    assert [issue.code for issue in ordered(ISSUES)][:2] == ["version-invalid", "release-tag-missing"]  # stable
    text = render_text("T", ISSUES)
    assert text.index("error") < text.index("warning") < text.index("info     (all)")
    table = render_markdown("T", ISSUES)
    assert table.index("| error |") < table.index("| warning |") < table.index("| info |")


def test_issue_files_and_locations():
    files = [issue_file(issue) for issue in ISSUES]
    assert files == [
        "README.md",
        "plugin.json",
        None,
        None,
        "plugin.json",
        "docs.md",
        "plugin.json",
        "requirements.txt",
        "plugin.json",
        ".github/workflows/release.yml",
    ]
    assert where(ISSUES[1]) == "version (plugin.json:12)" and where(ISSUES[0]) == "README.md:4"
    assert where(ISSUES[8]) == "plugin.json:1" and where(ISSUES[3]) == "git"
    assert issue_file(Issue("", "m", ERROR, "x")) is None


def test_github_annotations():
    lines = render_github(ISSUES, base="plugins/tool").splitlines()
    assert lines[0] == "::error file=plugins/tool/plugin.json,line=12,title=version-invalid::bad, version: 100%25\\nnext line"
    assert "::error title=release-tag-missing::git: no tag" in lines
    assert "::notice title=issues-truncated::(all): 1 more issue was not listed" in lines
    assert "::warning file=plugins/tool/README.md,line=4,title=image-insecure::image uses http://" in lines
    assert render_github([Issue("a,b:c.md", "m", WARNING, "link-relative")]).startswith("::warning file=a%2Cb%3Ac.md,")
    assert render_github([], base=".") == ""
    assert render_github([Issue("README.md", "m", WARNING, "")]) == "::warning file=README.md::m\n"


def test_sarif_log():
    log = json.loads(render_sarif(ISSUES, base="tool", version="1.2.3"))
    assert log["version"] == "2.1.0" and log["$schema"].endswith("sarif-2.1.0.json")
    driver = log["runs"][0]["tool"]["driver"]
    assert driver["name"] == "Author Devkit" and driver["version"] == "1.2.3"
    assert [rule["id"] for rule in driver["rules"]] == [rule.code for rule in RULES]
    results = log["runs"][0]["results"]
    assert len(results) == len(ISSUES) and results[0]["level"] == "error"
    first = results[0]
    assert first["ruleId"] == "version-invalid" and driver["rules"][first["ruleIndex"]]["id"] == "version-invalid"
    assert first["locations"][0]["physicalLocation"] == {"artifactLocation": {"uri": "tool/plugin.json"}, "region": {"startLine": 12}}
    git = next(result for result in results if result["ruleId"] == "release-tag-missing")
    assert git["locations"] == [{"logicalLocations": [{"name": "git"}]}]
    assert {result["level"] for result in results} == {"error", "warning", "note"}
    unknown = json.loads(render_sarif([Issue("f", "m", ERROR, "")]))["runs"][0]
    assert unknown["results"][0]["ruleId"] == "unknown" and "ruleIndex" not in unknown["results"][0]
    assert "version" not in unknown["tool"]["driver"]


def test_cli_github_and_sarif_formats(tmp_path, monkeypatch):
    manifest = valid_manifest()
    manifest["api"] = ["python2"]
    root = write_plugin(str(tmp_path / "repo" / "tool"), manifest=manifest)
    monkeypatch.chdir(str(tmp_path / "repo"))
    status, out, _ = run("lint", "tool", "--format", "github")
    assert status == 1 and out.startswith("::error file=tool/plugin.json,line=")
    status, out, _ = run("lint", root, "--format", "sarif")
    assert status == 1 and json.loads(out)["runs"][0]["tool"]["driver"]["version"] == __version__
    status, out, _ = run("lint", ".", "--format", "github")
    assert status == 1 and "title=manifest-missing" in out and 'subfolder "tool"' in out
    readme = write_file(str(tmp_path / "repo" / "docs" / "GUIDE.md"), "![x](a.png)\n")
    status, out, _ = run("readme", readme, "--format", "github")
    assert status == 1 and "file=docs/GUIDE.md,line=1" in out
    MockRepo(root)
    status, out, _ = run("release", "tool", "--format", "github")
    assert status == 1 and "title=release-tag-missing" in out


def test_cli_scaffold_options(tmp_path):
    destination = str(tmp_path / "new")
    status, out, err = run(
        "scaffold",
        destination,
        "--name",
        "My UI Plugin",
        "--author",
        "Jane Doe",
        "--features",
        "none",
        "--version",
        "0.3",
        "--types",
        "ui,helper",
        "--minimum-build",
        "10905",
        "--requirement",
        "pefile>=2023.2.7",
        "--requirement",
        "capstone",
        "--description",
        "Does UI things",
        "--year",
        "2026",
    )
    assert status == 0 and "created requirements.txt" in out
    assert err.startswith("note: ") and "plugin" in err  # the name is allowed, with advice
    manifest = json.loads(open(os.path.join(destination, "plugin.json"), encoding="utf-8").read())
    assert (manifest["version"], manifest["type"], manifest["minimumbinaryninjaversion"]) == ("0.3", ["ui", "helper"], 10905)
    assert os.path.isfile(os.path.join(destination, "tests", "fake_binaryninja", "binaryninjaui", "__init__.py"))
    status, _, err = run("scaffold", str(tmp_path / "x"), "--name", "T", "--author", "A", "--types", "gui")
    assert status == 2
    status, _, err = run("scaffold", str(tmp_path / "y"), "--name", "T", "--author", "A", "--requirement", "binaryninja")
    assert status == 2 and "Binary Ninja provides it" in err
    status, _, err = run("scaffold", str(tmp_path / "z"), "--name", "T", "--author", "A", "--version", "12345678901234.0.0")
    assert status == 2 and "longer than 16" in err


def test_cli_version_and_rules(capsys):
    assert run("--version")[0] == 0
    assert __version__ in capsys.readouterr().out
    status, out, _ = run("rules")
    assert status == 0 and "requirements-invalid" in out and "requirements" in out
