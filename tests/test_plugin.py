"""The registered commands end to end, driven through the fake binaryninja."""

from __future__ import annotations

import os

import binaryninja as bn
import pytest
from devkit_helpers import MockRepo, VALID_README, valid_manifest, write_file, write_plugin

from plugin_devkit import plugin
from plugin_devkit.core.repo import lint_folder
from plugin_devkit.core.rules import RULES
from plugin_devkit.core.scaffold import FEATURES


@pytest.fixture
def registered(monkeypatch):
    monkeypatch.setattr(plugin, "_REGISTERED", False)
    monkeypatch.setattr(plugin, "_MEMORY", plugin._Memory())
    assert plugin.register() is True


def run(label: str) -> bool:
    return bn.PluginCommand.invoke(plugin.MENU + label)


def last_report() -> dict:
    assert bn.reports, "no report was shown"
    return bn.reports[-1]


def form_answer(**overrides):
    """One answer per input field of the scaffold form, in its order."""
    answer = {
        "Display name (shown in the Extension Manager)": "Function Stats",
        "Python package name (leave empty to derive it from the name)": "",
        "Author": "Jane Doe",
        "Description (one line, shown in the plugin list)": "Counts functions",
        "Plugin type": 4,  # helper
        "Python dependencies for requirements.txt (optional, separated by ;)": "",
        "Minimum Binary Ninja build (minimumbinaryninjaversion)": 10601,
    }
    for feature, summary in FEATURES.items():
        answer[f"{feature}: {summary}"] = feature in ("settings", "ci")
    answer.update(overrides)
    return answer


def test_lint_plugin_folder(tmp_path, registered):
    root = write_plugin(str(tmp_path / "good"))
    bn.queue_answers("get_directory_name_input", root)
    assert run("Lint Plugin Folder...")
    report = last_report()
    assert report["title"] == "Author Devkit: Lint Plugin Folder"
    assert report["contents"].startswith("# Lint Plugin Folder\n")
    assert "**Result: PASS**" in report["contents"] and "Result: PASS" in report["plaintext"]
    manifest = valid_manifest()
    manifest["api"] = ["python2"]
    bad = write_plugin(str(tmp_path / "bad"), manifest=manifest)
    bn.queue_answers("get_directory_name_input", bad)
    run("Lint Plugin Folder...")
    assert "**Result: FAIL**" in last_report()["contents"] and "`api-python2`" in last_report()["contents"]
    assert "api\\[0\\] (plugin.json:" in last_report()["contents"]  # the line of the key
    assert len(bn.BackgroundTaskThread.started) == 2 and all(task.finished for task in bn.BackgroundTaskThread.started)


def test_the_last_folder_is_offered_again_and_rerun(tmp_path, registered):
    assert bn.PluginCommand.is_valid(plugin.MENU + "Re-run Last Check") is False
    root = write_plugin(str(tmp_path / "good"))
    bn.queue_answers("get_directory_name_input", root, root)
    run("Lint Plugin Folder...")
    run("Lint Plugin Folder...")
    prompts = [call for call in bn.interaction_calls if call[0] == "get_directory_name_input"]
    assert prompts[0][1][1] == "" and prompts[1][1][1] == root  # the second prompt starts at the last folder
    write_file(os.path.join(root, "README.md"), VALID_README + "\n![x](docs/x.png)\n")
    assert run("Re-run Last Check")  # no prompt: the same folder again
    assert "`image-relative`" in last_report()["contents"] and last_report()["title"] == "Author Devkit: Lint Plugin Folder"
    # Check README offers the README of the last folder; Check Release Readiness the folder itself.
    bn.queue_answers("get_form_input", True)
    run("Check README...")
    form = bn.forms[-1]["fields"][0]
    assert isinstance(form, bn.OpenFileNameField) and form.default == os.path.join(root, "README.md")
    assert last_report()["title"] == "Author Devkit: Check README"
    bn.queue_answers("get_directory_name_input", None)
    run("Check Release Readiness...")
    assert bn.interaction_calls[-1] == ("get_directory_name_input", ("Plugin repository to check (its root folder)", root))


def test_rerun_without_a_check(registered):
    plugin.rerun_last_check()
    assert "No check has run yet" in bn.message_boxes[-1]["text"]


def test_wrong_folder_suggests_the_subfolder(tmp_path, registered):
    write_plugin(str(tmp_path / "repo" / "my_tool"))
    bn.queue_answers("get_directory_name_input", str(tmp_path / "repo"))
    run("Lint Plugin Folder...")
    assert 'did you mean the subfolder "my\\_tool"?' in last_report()["contents"]


def test_cancelled_prompts_do_nothing(registered):
    for label in ("Lint Plugin Folder...", "Check README...", "Check Release Readiness...", "New Plugin Scaffold..."):
        run(label)
    assert bn.reports == [] and bn.message_boxes == [] and not bn.logged("error")


def test_settings_change_the_verdict_and_the_build_check(tmp_path, registered):
    manifest = valid_manifest()
    manifest["version"] = "v1.0"
    root = write_plugin(str(tmp_path / "warn"), manifest=manifest)
    bn.queue_answers("get_directory_name_input", root, root, root)
    run("Lint Plugin Folder...")
    assert "**Result: PASS**" in last_report()["contents"]
    bn.Settings().set_bool(plugin.SETTING_STRICT, True)
    run("Lint Plugin Folder...")
    assert "**Result: FAIL**" in last_report()["contents"] and "Warnings count as failures" in last_report()["contents"]
    bn.set_core_version("4.2.6455")
    bn.Settings().set_bool(plugin.SETTING_STRICT, False)
    run("Lint Plugin Folder...")
    assert "`minimum-version-newer`" in last_report()["contents"]
    bn.Settings().set_bool(plugin.SETTING_COMPARE_BUILD, False)
    bn.queue_answers("get_directory_name_input", root)
    run("Lint Plugin Folder...")
    assert "minimum-version-newer" not in last_report()["contents"]


def test_check_readme(tmp_path, registered):
    readme = write_file(str(tmp_path / "README.md"), VALID_README + "\n![x](docs/x.png)\n")
    bn.queue_answers("get_open_filename_input", readme)
    run("Check README...")
    report = last_report()
    assert report["title"] == "Author Devkit: Check README" and "README.md:19" in report["contents"]
    assert bn.interaction_calls[-1] == ("get_open_filename_input", ("README file to check", "*.md"))
    bn.queue_answers("get_form_input", {"README file to check": str(tmp_path / "missing.md")})
    run("Check README...")  # the last README is now the default, so the form is used
    assert bn.message_boxes[-1]["icon"] == bn.MessageBoxIcon.ErrorIcon
    assert bn.logged("error", "Checking the README failed")
    bn.queue_answers("get_form_input", False)
    run("Check README...")
    assert len(bn.reports) == 1


def test_check_readme_caps_the_findings(tmp_path, registered):
    readme = write_file(str(tmp_path / "README.md"), VALID_README + "\n![x](a.png)\n" * 2000)
    bn.queue_answers("get_open_filename_input", readme)
    run("Check README...")
    contents = last_report()["contents"]
    assert "`issues-truncated`" in contents and contents.count("`image-relative`") <= 500


def test_check_release_readiness(tmp_path, registered):
    root = write_plugin(str(tmp_path / "repo"))
    repo = MockRepo(root)
    repo.annotated_tag("1.0.0", repo.second)
    bn.queue_answers("get_directory_name_input", root)
    run("Check Release Readiness...")
    assert last_report()["title"] == "Author Devkit: Check Release Readiness"
    assert "**Result: PASS**" in last_report()["contents"]


def test_lint_installed_plugins(tmp_path, registered):
    run("Lint Installed Plugins")
    assert "neither a user plugin folder nor Extension Manager repositories" in bn.message_boxes[-1]["text"]
    user = tmp_path / "user"
    plugins = user / "plugins"
    write_plugin(str(plugins / "alpha"))
    manifest = valid_manifest()
    manifest["api"] = ["python2"]
    write_plugin(str(plugins / "beta"), manifest=manifest)
    os.makedirs(plugins / "not_a_plugin")
    write_file(str(plugins / "loose_file.py"), "")
    write_plugin(str(user / "repositories" / "community" / "plugins" / "gamma"))
    os.makedirs(user / "repositories" / "empty")
    bn.set_user_plugin_path(str(plugins))
    bn.set_user_directory(str(user))
    run("Lint Installed Plugins")
    report = last_report()
    assert report["title"] == "Author Devkit: Lint Installed Plugins"
    assert "**2 of 3 folders passed.**" in report["contents"] and "| gamma (community repository) | PASS |" in report["contents"]
    assert "Skipped 1 folder without a plugin.json and 1 single-file plugin (.py)" in report["contents"]
    lines = report["plaintext"].splitlines()
    assert "PASS alpha (0 errors, 0 warnings, 0 info)" in lines and "FAIL beta (1 error, 0 warnings, 0 info)" in lines
    # Headless users see why a plugin fails, not only that it fails.
    assert "beta:" in lines and any("api-python2" in line for line in lines)
    assert plugin.plugin_folders(str(tmp_path / "missing")) == []


def test_lint_installed_plugins_cap_and_empty(tmp_path, registered, monkeypatch):
    plugins = tmp_path / "plugins"
    os.makedirs(plugins / "nothing_here")
    bn.set_user_plugin_path(str(plugins))
    run("Lint Installed Plugins")
    assert "No plugin folders with a plugin.json were found in these folders." in last_report()["contents"]
    for name in ("a", "b", "c"):
        write_plugin(str(plugins / name))
    monkeypatch.setattr(plugin, "MAX_INSTALLED", 2)
    run("Lint Installed Plugins")
    assert "Only the first 2 plugin folders were linted." in last_report()["contents"]
    scan = plugin.scan_plugin_folders(str(plugins), 2)
    assert scan.names == ("a", "b") and scan.truncated and scan.skipped_folders == 0


def test_lint_installed_plugins_can_be_cancelled(tmp_path, registered, monkeypatch):
    plugins = tmp_path / "plugins"
    write_plugin(str(plugins / "alpha"))
    write_plugin(str(plugins / "beta"))
    bn.set_user_plugin_path(str(plugins))
    linted = []
    real_lint = plugin.lint_folder

    def counting_lint(path, **kwargs):
        linted.append(path)
        return real_lint(path, **kwargs)

    real_progress = plugin.adapter._Task.devkit_progress

    def cancel_on_progress(self, text):
        self.cancel()  # the user presses Cancel while the first folder is being announced
        real_progress(self, text)

    monkeypatch.setattr(plugin, "lint_folder", counting_lint)
    monkeypatch.setattr(plugin.adapter._Task, "devkit_progress", cancel_on_progress)
    run("Lint Installed Plugins")
    (task,) = bn.BackgroundTaskThread.started
    assert task.can_cancel is True and task.cancelled and task.finished
    assert len(linted) <= 1 and bn.reports == [] and bn.message_boxes == []
    assert bn.logged("info", "Linting installed plugins was cancelled") and not bn.logged("error")


def test_release_check_reports_progress_per_tag_and_can_be_cancelled(tmp_path, registered, monkeypatch):
    root = write_plugin(str(tmp_path / "repo"))
    repo = MockRepo(root)
    repo.lightweight_tag("v0.9.0", repo.first)
    repo.annotated_tag("1.0.0", repo.second)
    bn.queue_answers("get_directory_name_input", root, root)
    run("Check Release Readiness...")
    (task,) = bn.BackgroundTaskThread.started
    assert task.can_cancel is True
    assert task.progress_history[-2:] == ["Checking release readiness: tag 1.0.0", "Checking release readiness: tag v0.9.0"]
    real_progress = plugin.adapter._Task.devkit_progress

    def cancel_at_the_first_tag(self, text):
        if text.startswith("tag "):
            self.cancel()
        real_progress(self, text)

    monkeypatch.setattr(plugin.adapter._Task, "devkit_progress", cancel_at_the_first_tag)
    reports = len(bn.reports)
    run("Check Release Readiness...")
    assert len(bn.reports) == reports and bn.logged("info", "Checking release readiness was cancelled")


def test_new_plugin_scaffold(tmp_path, registered):
    parent = tmp_path / "plugins"
    parent.mkdir()
    bn.set_user_plugin_path(str(parent))
    bn.queue_answers("get_form_input", form_answer())
    run("New Plugin Scaffold...")
    destination = parent / "function-stats"
    assert (destination / "function_stats" / "plugin.py").is_file()
    assert (destination / ".github" / "workflows" / "ci.yml").is_file()
    assert not (destination / "function_stats" / "core" / "hexdump.py").exists()
    assert lint_folder(str(destination)) == []
    report = last_report()
    assert report["title"] == "Author Devkit: New Plugin Scaffold" and "function\\_stats/plugin.py" in report["contents"]
    assert "**Optional parts:** settings, ci" in report["contents"]
    assert "Restart Binary Ninja to load the plugin" in report["contents"]  # created inside the user plugin folder
    assert "Check plugin.json" in report["plaintext"]
    form = bn.forms[-1]["fields"]
    parent_field = next(field for field in form if isinstance(field, bn.DirectoryNameField))
    assert parent_field.result == str(parent)  # the user plugin folder is the default
    build_field = next(field for field in form if isinstance(field, bn.IntegerField))
    assert build_field.default == 10601  # the running build
    boxes = {field.prompt.split(":")[0]: field.default for field in form if isinstance(field, bn.CheckboxField)}
    assert boxes == {feature: feature != "requirements" for feature in FEATURES}


def test_scaffold_form_keeps_values_after_a_mistake(tmp_path, registered):
    parent = tmp_path / "elsewhere"
    parent.mkdir()
    bn.Settings().set_string(plugin.SETTING_AUTHOR, "Default Author")
    first = form_answer(**{"Python package name (leave empty to derive it from the name)": "Bad-Package"})
    first["Create the plugin repository in this folder"] = str(parent)
    second = {"Python package name (leave empty to derive it from the name)": "neat"}
    bn.queue_answers("get_form_input", first, second)
    run("New Plugin Scaffold...")
    assert "a-z, 0-9 and _" in bn.message_boxes[-1]["text"] and "submit the form again" in bn.message_boxes[-1]["text"]
    retry = bn.forms[-1]["fields"]
    name_field = next(field for field in retry if isinstance(field, bn.TextLineField))
    assert name_field.default == "Function Stats"  # the user's values are kept
    assert (parent / "function-stats" / "neat" / "plugin.py").is_file()
    assert "copy or link the folder into the user plugin folder" in last_report()["contents"]


def test_scaffold_form_defaults_and_dependencies(tmp_path, registered):
    bn.Settings().set_string(plugin.SETTING_AUTHOR, "Default Author")
    answer = form_answer(
        **{
            "Author": ...,
            "Plugin type": 1,  # ui
            "Python dependencies for requirements.txt (optional, separated by ;)": "pefile>=2023.2.7; capstone",
            "Create the plugin repository in this folder": str(tmp_path),
            "Display name (shown in the Extension Manager)": "My Plugin Tool",
        }
    )
    bn.queue_answers("get_form_input", answer)
    run("New Plugin Scaffold...")
    root = tmp_path / "my-plugin-tool"
    assert "Default Author" in (root / "LICENSE").read_text(encoding="utf-8")
    assert (root / "requirements.txt").read_text(encoding="utf-8").endswith("pefile>=2023.2.7\ncapstone\n")
    assert (root / "tests" / "fake_binaryninja" / "binaryninjaui" / "__init__.py").is_file()
    assert '"ui"' in (root / "plugin.json").read_text(encoding="utf-8")
    # The name works but is advice-worthy: the report says so instead of refusing it.
    assert "## Note" in last_report()["contents"] and "plugin" in last_report()["contents"]


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"Display name (shown in the Extension Manager)": "Tool\\Sub"}, "backslash"),
        ({"Author": ""}, "the author is empty"),
        ({"Description (one line, shown in the plugin list)": ""}, "the description is empty"),
        ({"Python dependencies for requirements.txt (optional, separated by ;)": "binaryninja"}, "Binary Ninja provides it"),
        ({"Create the plugin repository in this folder": ""}, "choose the folder"),
    ],
)
def test_new_plugin_scaffold_rejects_bad_input(tmp_path, registered, override, message):
    answer = form_answer(**{"Create the plugin repository in this folder": str(tmp_path)})
    answer.update(override)
    bn.queue_answers("get_form_input", answer)  # the second form is cancelled
    run("New Plugin Scaffold...")
    assert message in bn.message_boxes[-1]["text"] and bn.message_boxes[-1]["icon"] == bn.MessageBoxIcon.ErrorIcon
    assert os.listdir(tmp_path) == [] and len(bn.forms) == 2 and bn.reports == []


def test_scaffold_refuses_a_folder_with_content(tmp_path, registered):
    write_file(str(tmp_path / "function-stats" / "keep.txt"), "x")
    bn.queue_answers("get_form_input", form_answer(**{"Create the plugin repository in this folder": str(tmp_path)}))
    run("New Plugin Scaffold...")
    assert "already exists and is not an empty folder" in bn.message_boxes[-1]["text"]


def test_scaffold_gives_up_after_many_attempts(tmp_path, registered, monkeypatch):
    monkeypatch.setattr(plugin, "MAX_FORM_ATTEMPTS", 2)
    bad = form_answer(**{"Author": "", "Create the plugin repository in this folder": str(tmp_path)})
    bn.queue_answers("get_form_input", bad, bad, bad)
    run("New Plugin Scaffold...")
    assert len(bn.forms) == 2 and bn.reports == []


def test_show_rules(registered):
    run("Show Rules")
    report = last_report()
    assert all(f"`{rule.code}`" in report["contents"] for rule in RULES)
    assert "*info* never fails it" in report["contents"]
    assert len(report["plaintext"].splitlines()) == len(RULES)


def test_unexpected_errors_are_reported_not_raised(tmp_path, registered, monkeypatch):
    monkeypatch.setattr(plugin.adapter, "ask_directory", lambda *args: (_ for _ in ()).throw(RuntimeError("boom")))
    run("Lint Plugin Folder...")
    assert "failed unexpectedly: boom" in bn.message_boxes[-1]["text"]
    assert bn.logged("error", "Lint Plugin Folder failed:\nTraceback")


def test_headless_reports_go_to_the_log(tmp_path, registered):
    bn.set_ui_enabled(False)
    root = write_plugin(str(tmp_path / "good"))
    bn.queue_answers("get_directory_name_input", root)
    run("Lint Plugin Folder...")
    assert bn.reports == [] and bn.logged("info", "Result: PASS")
