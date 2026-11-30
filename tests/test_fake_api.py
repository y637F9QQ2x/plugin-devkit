"""The fake binaryninja module (also shipped by the scaffold) behaves like the real API."""

from __future__ import annotations

import json

import binaryninja as bn
import pytest


def test_enum_values_match_binary_ninja():
    assert [member.value for member in bn.SymbolType] == list(range(9))
    assert bn.SymbolType.FunctionSymbol == 0 and bn.SymbolType.ImportedFunctionSymbol == 2 and bn.SymbolType.LocalLabelSymbol == 8
    assert bn.HighlightStandardColor.NoHighlightColor == 0 and bn.HighlightStandardColor.RedHighlightColor == 4
    assert bn.HighlightStandardColor.BlackHighlightColor == 9
    assert (bn.MessageBoxButtonSet.YesNoButtonSet, bn.MessageBoxIcon.ErrorIcon, bn.MessageBoxButtonResult.YesButton) == (1, 3, 1)
    assert bn.SettingsScope.SettingsUserScope == 4 and bn.SettingsScope.SettingsResourceScope == 16
    assert bn.SegmentFlag.SegmentExecutable == 1 and bn.SegmentFlag.SegmentReadable == 4
    assert bn.SectionSemantics.ReadOnlyCodeSectionSemantics == 1 and bn.LogLevel.ErrorLog == 3
    assert bn.PluginCommandType.AddressPluginCommand == 1


def test_plugin_command_records_and_validates():
    action = lambda bv: None  # noqa: E731
    bn.PluginCommand.register("Tool\\A", "desc", action)
    bn.PluginCommand.register_for_address("Tool\\B", "desc", action, lambda bv, addr: True)
    bn.PluginCommand.register_for_range("Tool\\C", "desc", action)
    bn.PluginCommand.register_for_function("Tool\\D", "desc", action)
    assert bn.PluginCommand.names() == ["Tool\\A", "Tool\\B", "Tool\\C", "Tool\\D"]
    assert [entry["kind"] for entry in bn.PluginCommand.registered] == ["view", "address", "range", "function"]
    assert bn.PluginCommand.find("Tool\\B")["type"] == bn.PluginCommandType.AddressPluginCommand
    with pytest.raises(KeyError):
        bn.PluginCommand.find("missing")
    for bad in (("", "d", action), ("n", 5, action), ("n", "d", "not callable"), ("n", "d", action, "nope")):
        with pytest.raises(TypeError):
            bn.PluginCommand.register(*bad)


def test_settings_schema_types_and_reset():
    settings = bn.Settings()
    assert settings.register_group("tool", "Tool") and not settings.register_group("", "x")
    definition = {"title": "T", "type": "boolean", "default": True, "description": "d"}
    assert settings.register_setting("tool.flag", json.dumps(definition))
    assert not settings.register_setting("tool.flag", json.dumps(definition))  # already registered
    assert not settings.register_setting("other.flag", json.dumps(definition))  # unknown group
    assert not settings.register_setting("nodot", json.dumps(definition))
    assert not settings.register_setting("tool.bad", "{not json")
    assert not settings.register_setting("tool.bad", "[]")
    assert not settings.register_setting("tool.bad", json.dumps({"title": "T", "type": "weird", "description": "d"}))
    assert not settings.register_setting("tool.bad", json.dumps({"type": "string"}))
    for kind, key in (("string", "tool.s"), ("number", "tool.n"), ("array", "tool.a")):
        assert settings.register_setting(key, json.dumps({"title": key, "type": kind, "description": "d"}))
    assert settings.get_bool("tool.flag") is True and settings.contains("tool.flag")
    assert settings.set_bool("tool.flag", False) and settings.get_bool("tool.flag") is False
    assert not settings.set_string("tool.flag", "x")  # wrong type
    assert settings.set_string("tool.s", "text") and settings.get_string("tool.s") == "text"
    assert settings.set_integer("tool.n", 7) and settings.get_integer("tool.n") == 7
    assert settings.set_double("tool.n", 1.5) and settings.get_double("tool.n") == 1.5
    assert settings.set_string_list("tool.a", ["a", 1]) and settings.get_string_list("tool.a") == ["a", "1"]
    assert json.loads(settings.get_json("tool.a")) == ["a", "1"]
    assert settings.reset("tool.flag") and settings.get_bool("tool.flag") is True
    assert not settings.reset("tool.unknown")
    assert settings.keys() == ["tool.a", "tool.flag", "tool.n", "tool.s"]
    assert bn.Settings("other").get_string("tool.s") == "text"  # shared like the default schema


def test_logging_and_versions():
    bn.log_debug("d")
    bn.log_alert("a", "Logger")
    assert bn.log_messages == [("debug", "", "d"), ("alert", "Logger", "a")]
    assert bn.logged() == ["d", "a"] and bn.logged("alert") == ["a"] and bn.logged(contains="d") == ["d"]
    assert bn.core_version() == bn.DEFAULT_CORE_VERSION
    bn.set_core_version("4.2.6455-stable")
    assert bn.core_version_info() == bn.CoreVersionInfo(4, 2, 6455, "stable") and bn.core_build_id() == 6455
    bn.set_core_version("weird")
    assert bn.core_version_info() == bn.CoreVersionInfo(0, 0, 0, "")
    bn.set_user_plugin_path("/plugins")
    assert bn.user_plugin_path() == "/plugins" and bn.is_main_thread()
    calls = []
    bn.execute_on_main_thread_and_wait(lambda: calls.append(1))
    assert calls == [1] and len(bn.main_thread_calls) == 1


def test_background_tasks_run_synchronously():
    class Task(bn.BackgroundTaskThread):
        def run(self):
            self.progress = "half"
            self.finish()

    task = Task("start", True)
    task.start()
    task.join()
    assert task.finished and task.progress == "half" and task.progress_history == ["start", "half"]
    assert bn.BackgroundTaskThread.started == [task] and task.can_cancel
    task.cancel()
    assert task.cancelled
    bn.BackgroundTaskThread().run()


def test_interaction_queue_and_reports():
    bn.queue_answers("get_text_line_input", "text", b"raw", None)
    assert bn.get_text_line_input("p", "t") == b"text"
    assert bn.get_text_line_input("p", "t") == b"raw"
    assert bn.get_text_line_input("p", "t") is None
    assert bn.get_text_line_input("p", "t") is None  # an empty queue answers None
    bn.queue_answers("get_int_input", 5)
    bn.queue_answers("get_choice_input", 1)
    bn.queue_answers("get_save_filename_input", "/out.txt")
    bn.queue_answers("get_open_filename_input", OSError("dialog failed"))
    assert bn.get_int_input("p", "t") == 5
    assert bn.get_choice_input("p", "t", ["a", "b"]) == 1
    assert bn.get_save_filename_input("p", "txt", "out.txt") == "/out.txt"
    with pytest.raises(OSError):
        bn.get_open_filename_input("p")
    assert bn.show_message_box("T", "x") == bn.MessageBoxButtonResult.OKButton
    assert bn.show_message_box("T", "x", bn.MessageBoxButtonSet.YesNoButtonSet) == bn.MessageBoxButtonResult.NoButton
    bn.show_plain_text_report("A", "plain")
    bn.show_html_report("B", "<p>x</p>", "x")
    assert [report["kind"] for report in bn.reports] == ["text", "html"]
    assert [call[0] for call in bn.interaction_calls][:4] == ["get_text_line_input"] * 4


def test_binary_view_bytes_segments_and_sections():
    view = bn.FakeBinaryView(bytes(range(16)), start=0x1000, filename="sample.bin")
    assert (view.start, view.end, view.length, len(view), view.file.filename) == (0x1000, 0x1010, 16, 16, "sample.bin")
    assert view.read(0x100E, 8) == b"\x0e\x0f" and view.read(0x2000, 4) == b"" and view.read(0xFFF, 1) == b""
    with pytest.raises(ValueError):
        view.read(0x1000, -1)
    assert view.write(0x100F, b"\xaa\xbb") == 1 and view.read(0x100F, 1) == b"\xaa"
    assert view.write(0x5000, b"x") == 0 and view.write(0x1000, "AB") == 2
    with pytest.raises(TypeError):
        view.write(0x1000, 5)  # type: ignore[arg-type]
    assert view.is_valid_offset(0x100F) and not view.is_valid_offset(0x1010)
    (segment,) = view.segments
    assert segment.readable and not segment.writable and not segment.executable and 0x1000 in segment
    view.add_user_segment(0x4000, 0x100, flags=bn.SegmentFlag.SegmentReadable | bn.SegmentFlag.SegmentExecutable)
    assert view.get_segment_at(0x4010).executable and view.get_segment_at(0x9000) is None
    view.add_user_section(".text", 0x1000, 0x10, bn.SectionSemantics.ReadOnlyCodeSectionSemantics)
    assert list(view.sections) == [".text"] and view.get_sections_at(0x1004)[0].name == ".text"
    assert repr(segment).startswith("<segment") and repr(view.sections[".text"]).startswith("<section")
    assert bn.FakeBinaryView().segments == [] and "Raw" in repr(view)


def test_functions_symbols_comments_and_metadata():
    view = bn.FakeBinaryView(bytes(0x100), start=0x1000)
    main = view.add_function(0x1010, name="main", size=0x20)
    helper = view.add_function(0x1000)
    assert [f.name for f in view.functions] == ["sub_1000", "main"] and helper.total_bytes == 1
    assert view.get_function_at(0x1010) is main and view.get_functions_at(0x1010) == [main] and view.get_functions_at(0) == []
    assert view.get_functions_containing(0x102F) == [main] and main.highest_address == 0x102F
    assert main.symbol == bn.Symbol(bn.SymbolType.FunctionSymbol, 0x1010, "main") and "main" in repr(main)
    view.remove_function(helper)
    assert view.functions == [main]
    symbol = bn.Symbol("DataSymbol", 0x1050, "table", "ns::table")
    view.define_user_symbol(symbol)
    assert view.get_symbol_at(0x1050) == symbol and view.symbols == {"ns::table": [symbol]}
    assert view.get_symbols_by_name("table") == [symbol] and view.get_symbols(0x1000, 0x100) == [symbol]
    assert symbol.name == "ns::table" and symbol.binding == bn.SymbolBinding.NoBinding and "table" in repr(symbol)
    assert len({symbol, bn.Symbol(bn.SymbolType.DataSymbol, 0x1050, "x", raw_name="ns::table")}) == 1
    assert symbol != "table"
    view.undefine_user_symbol(symbol)
    assert view.get_symbols() == []
    view.set_comment_at(0x1010, "entry")
    main.set_comment_at(0x1012, "inside")
    main.comment = "function comment"
    main.set_user_instr_highlight(0x1014, bn.HighlightStandardColor.RedHighlightColor)
    assert view.get_comment_at(0x1010) == "entry" and main.get_comment_at(0x1012) == "inside" and main.comment == "function comment"
    assert main.get_instr_highlight(0x1014) == bn.HighlightStandardColor.RedHighlightColor
    view.set_comment_at(0x1010, "")
    assert view.get_comment_at(0x1010) == ""
    view.store_metadata("tool.data", {"a": [1, 2]})
    assert view.query_metadata("tool.data") == {"a": [1, 2]}
    with pytest.raises(TypeError):
        view.store_metadata("tool.bad", object())
    with pytest.raises(TypeError):
        view.store_metadata(5, 1)  # type: ignore[arg-type]
    view.remove_metadata("tool.data")
    with pytest.raises(KeyError):
        view.query_metadata("tool.data")


def test_undo_transactions():
    view = bn.FakeBinaryView(b"\x00\x00", start=0)
    with view.undoable_transaction():
        view.write(0, b"\x01\x02")
        view.set_comment_at(0, "patched")
    assert view.read(0, 2) == b"\x01\x02" and view.undo() is True
    assert view.read(0, 2) == b"\x00\x00" and view.get_comment_at(0) == ""
    assert view.redo() is True and view.read(0, 2) == b"\x01\x02" and view.get_comment_at(0) == "patched"
    with pytest.raises(RuntimeError):
        with view.undoable_transaction():
            view.write(0, b"\xff")
            raise RuntimeError("abort")
    assert view.read(0, 1) == b"\x01"  # reverted
    state = view.begin_undo_actions()
    with pytest.raises(RuntimeError):
        view.begin_undo_actions()
    view.commit_undo_actions(state)  # an empty transaction adds no undo step
    for action in (view.commit_undo_actions, view.revert_undo_actions):
        with pytest.raises(RuntimeError):
            action()
    view.write(1, b"\x09")  # outside a transaction: its own undo step
    assert view.undo() and view.read(1, 1) == b"\x02"
    assert view.undo() and view.undo() is False and view.redo() and view.redo() and view.redo() is False


def test_reset_forgets_everything():
    bn.PluginCommand.register("x", "d", lambda bv: None)
    bn.Settings().register_group("g", "G")
    bn.log_info("x")
    bn.queue_answers("get_int_input", 1)
    bn.set_ui_enabled(False)
    bn.set_core_version("1.2.3")
    bn.reset()
    assert bn.PluginCommand.registered == [] and bn.Settings.groups == {} and bn.log_messages == []
    assert bn.get_int_input("p", "t") is None and bn.core_ui_enabled() and bn.core_version() == bn.DEFAULT_CORE_VERSION
    assert bn.BinaryView is bn.FakeBinaryView and bn.Function is bn.FakeFunction and bn.FileMetadata is bn.FakeFileMetadata
