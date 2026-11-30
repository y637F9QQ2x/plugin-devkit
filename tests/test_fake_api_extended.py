"""The fake binaryninja beyond the basics: command types and invocation, forms, readers and
writers, view data, settings validation, and the fake binaryninjaui."""

from __future__ import annotations

import json
import sys

import binaryninja as bn
import pytest


def test_every_command_type_has_binary_ninja_values():
    assert [member.value for member in bn.PluginCommandType] == list(range(12))
    assert bn.PluginCommandType.GlobalPluginCommand == 11 and bn.PluginCommandType.HighLevelILInstructionPluginCommand == 9
    assert (bn.Endianness.LittleEndian, bn.Endianness.BigEndian) == (0, 1)
    assert bn.StringType.Utf8String == 3


def test_every_registration_kind():
    action = lambda *args: None  # noqa: E731
    registrations = [
        ("register_for_low_level_il_function", "llil_function"),
        ("register_for_low_level_il_instruction", "llil_instruction"),
        ("register_for_medium_level_il_function", "mlil_function"),
        ("register_for_medium_level_il_instruction", "mlil_instruction"),
        ("register_for_high_level_il_function", "hlil_function"),
        ("register_for_high_level_il_instruction", "hlil_instruction"),
        ("register_for_project", "project"),
        ("register_global", "global"),
    ]
    for method, _ in registrations:
        getattr(bn.PluginCommand, method)(f"Tool\\{method}", "d", action)
    assert [entry["kind"] for entry in bn.PluginCommand.registered] == [kind for _, kind in registrations]
    assert bn.PluginCommand.find("Tool\\register_global")["type"] == bn.PluginCommandType.GlobalPluginCommand


def test_invoke_honours_is_valid():
    calls = []
    bn.PluginCommand.register_for_address("Tool\\Here", "d", lambda bv, addr: calls.append(addr), lambda bv, addr: addr > 0x10)
    bn.PluginCommand.register_global("Tool\\Global", "d", lambda: calls.append("global"))
    view = bn.FakeBinaryView(b"\x00" * 0x40)
    assert bn.PluginCommand.invoke("Tool\\Here", view, 0x20) is True
    assert bn.PluginCommand.invoke("Tool\\Here", view, 0x8) is False
    assert bn.PluginCommand.invoke("Tool\\Global") is True and calls == [0x20, "global"]
    assert bn.PluginCommand.is_valid("Tool\\Global") is True
    with pytest.raises(KeyError):
        bn.PluginCommand.invoke("Tool\\Missing")


def test_form_input():
    text = bn.TextLineField("Name", "default name")
    lines = bn.MultilineTextField("Notes")
    number = bn.IntegerField("Count", 3)
    address = bn.AddressField("Where", current_address=0x1000)
    choice = bn.ChoiceField("Kind", ["a", "b"], 1)
    opened = bn.OpenFileNameField("Open", "*.md", "/x.md")
    saved = bn.SaveFileNameField("Save", "txt", "out.txt")
    folder = bn.DirectoryNameField("Folder", "/start")
    flag = bn.CheckboxField("Flag", True)
    fields = ["Label", None, bn.LabelField("L"), bn.SeparatorField(), text, lines, number, address, choice, opened, saved, folder, flag]
    bn.queue_answers("get_form_input", True)
    assert bn.get_form_input(fields, "Title") is True
    assert (text.result, lines.result, number.result, address.result, choice.result) == ("default name", "", 3, 0x1000, 1)
    assert (opened.result, saved.result, folder.result, flag.result) == ("/x.md", "", "/start", True)
    bn.queue_answers("get_form_input", ["typed", "a\nb", 7, 0x20, 0, "/y.md", "/out", "/dir", False])
    assert bn.get_form_input(fields, "Title") is True
    assert (text.result, number.result, choice.result, flag.result) == ("typed", 7, 0, False)
    bn.queue_answers("get_form_input", {"Count": 9, "Name": ...})
    assert bn.get_form_input([text, number], "T") and (text.result, number.result) == ("default name", 9)
    assert bn.get_form_input([text], "T") is False  # nothing queued: cancelled
    assert bn.forms[0]["title"] == "Title" and len(bn.forms) == 4
    for bad, error in (
        ([1], ValueError),
        ({"Nope": 1}, KeyError),
        ("text", TypeError),
        ([5, 1], TypeError),
        (["x", "y"], TypeError),
    ):
        bn.queue_answers("get_form_input", bad)
        with pytest.raises(error):
            bn.get_form_input([text, number], "T")
    bn.queue_answers("get_form_input", [5])
    with pytest.raises(ValueError):
        bn.get_form_input([choice], "T")
    bn.queue_answers("get_form_input", ["x"])
    with pytest.raises(TypeError):
        bn.get_form_input([flag], "T")
    with pytest.raises(TypeError):
        bn.get_form_input([object()], "T")
    assert bn.ChoiceField("c", ["a"])._default_result() == 0 and bn.CheckboxField("c", None)._default_result() is False
    assert bn.DirectoryNameField("d", "/a", "/b")._default_result() == "/b"
    assert bn.IntegerField("i")._default_result() == 0 and bn.AddressField("a", default=5)._default_result() == 5


def test_other_prompts():
    bn.queue_answers("get_address_input", 0x401000)
    bn.queue_answers("get_large_choice_input", 2)
    bn.queue_answers("get_checkbox_input", 1)
    assert bn.get_address_input("p", "t") == 0x401000
    assert bn.get_large_choice_input("p", "t", ["a", "b", "c"]) == 2
    assert bn.get_checkbox_input("p", "t", True) == 1
    assert [call[0] for call in bn.interaction_calls] == ["get_address_input", "get_large_choice_input", "get_checkbox_input"]


def test_reader_and_writer():
    view = bn.FakeBinaryView(bytes(range(16)), start=0x1000)
    reader = bn.BinaryReader(view)
    assert reader.offset == 0x1000 and reader.read8() == 0 and reader.read16() == 0x0201 and reader.read32le() == 0x06050403
    assert reader.read16be(0x1000) == 0x0001 and reader.read32be() == 0x02030405 and reader.offset == 0x1006
    assert reader.read64le(0x1008) == 0x0F0E0D0C0B0A0908 and reader.eof
    assert reader.read64(0x1000) == 0x0706050403020100 and reader.read64be(0x1000) == 0x0001020304050607
    assert reader.read16le(0x100F) is None and reader.read32(0x2000) is None and reader.read(4, 0x100E) is None
    reader.seek(-2, 2)
    assert reader.offset == 0x100E
    reader.seek(1, 1)
    reader.seek_relative(-1)
    assert reader.offset == 0x100E
    big = bn.BinaryReader(view, bn.Endianness.BigEndian, 0x1000)
    assert big.read16() == 0x0001
    writer = bn.BinaryWriter(view, address=0x1000)
    assert writer.write8(0xAA) and writer.write16(0xBBCC) and writer.write32le(0x11223344, 0x1004)
    assert writer.write16be(0x0102, 0x1008) and writer.write32be(0x0A0B0C0D) and writer.write64(1, 0x1000)
    assert writer.write64le(2, 0x1000) and writer.write64be(3, 0x1008) and writer.write16le(0xFFFF) is False
    assert writer.write32(0x1234, 0x1000) and view.read(0x1000, 4) == b"\x34\x12\x00\x00"
    assert writer.write(b"\x00" * 20, 0x1000) is False and writer.write8(1, 0x0FFF) is False
    assert writer.write8("x") is False  # type: ignore[arg-type]
    writer.seek(0x1001)
    writer.seek(1, 1)
    writer.seek(-1, 2)
    writer.seek_relative(-1)
    assert writer.offset == 0x100E and view.undo()


def test_architecture_platform_and_view_data():
    view = bn.FakeBinaryView(bytes(0x100), start=0x1000, arch="mips32", entry_point=0x1010)
    assert view.arch.name == "mips32" and view.endianness == bn.Endianness.BigEndian and view.address_size == 4
    assert view.platform.name == "mips32" and view.entry_point == 0x1010 and "mips32" in repr(view.arch) and repr(view.platform)
    assert "x86_64" in bn.Architecture and [arch.name for arch in bn.Architecture][:2] == ["x86", "x86_64"]
    custom = bn.FakeBinaryView(arch=bn.FakeArchitecture("riscv", 8, bn.Endianness.LittleEndian))
    assert custom.platform.name == "riscv" and bn.FakeBinaryView(arch=None).address_size == 8
    assert bn.FakeBinaryView(arch=None).platform is None and bn.FakeBinaryView(arch=None).endianness == bn.Endianness.LittleEndian
    variable = view.define_user_data_var(0x1020, "uint32_t", "counter")
    assert view.get_data_var_at(0x1020) is variable and view.data_vars[0x1020].name == "counter" and "0x1020" in repr(variable)
    view.define_user_type("point", "struct point")
    assert view.get_type_by_name("point") == "struct point"
    view.undefine_user_type("point")
    view.undefine_user_data_var(0x1020)
    assert view.types == {} and view.data_vars == {}
    assert view.undo() and view.undo() and view.get_type_by_name("point") == "struct point" and view.get_data_var_at(0x1020)
    assert view.undo() and view.undo() and view.types == {} and view.data_vars == {}
    hello = view.add_string(0x1040, "hello")
    wide = view.add_string(0x1030, "wide", bn.StringType.Utf16String)
    utf8 = view.add_string(0x1050, "\u00e9t\u00e9", bn.StringType.Utf8String)
    assert [item.value for item in view.get_strings()] == ["wide", "hello", "\u00e9t\u00e9"]
    assert (wide.length, hello.length, utf8.length) == (8, 5, 5) and str(hello) == "hello" and "AsciiString" in repr(hello)
    assert view.get_strings(0x1040, 0x10) == [hello] and view.get_strings(0x1041) == [utf8]
    function = view.add_function(0x1000, name="main", size=0x20)
    view.add_code_ref(0x1004, 0x1040)
    view.add_code_ref(0x1090, 0x1040)
    refs = view.get_code_refs(0x1040)
    assert [(ref.function, ref.address) for ref in refs] == [(function, 0x1004), (None, 0x1090)]
    assert refs[0].arch is view.arch and refs[1].arch is None and "0x1004" in repr(refs[0])
    assert view.get_code_refs_from(0x1004) == [0x1040] and view.get_code_refs(0x2000) == []
    view.update_analysis()
    view.update_analysis_and_wait()
    assert view.analysis_updates == 2 and bn.DataVariable is bn.FakeDataVariable


def test_settings_validate_defaults():
    settings = bn.Settings()
    settings.register_group("tool", "Tool")

    def register(key: str, **properties) -> bool:
        return settings.register_setting(key, json.dumps({"title": key, "description": "d", **properties}))

    assert register("tool.flag", type="boolean", default=False)
    assert not register("tool.flag2", type="boolean", default="no")
    assert register("tool.count", type="number", default=3, minValue=0, maxValue=10)
    assert not register("tool.count2", type="number", default=11, minValue=0, maxValue=10)
    assert not register("tool.count3", type="number", default=-1, minValue=0)
    assert not register("tool.count4", type="number", default=True)
    assert not register("tool.range", type="number", minValue=5, maxValue=1)
    assert not register("tool.range2", type="string", minValue=1)
    assert register("tool.mode", type="string", default="fast", enum=["fast", "slow"])
    assert not register("tool.mode2", type="string", default="other", enum=["fast", "slow"])
    assert not register("tool.mode3", type="number", enum=["a"])
    assert not register("tool.mode4", type="string", enum=[])
    assert not register("tool.mode5", type="string", enum=[1])
    assert register("tool.list", type="array", default=["a"], enum=["a", "b"])
    assert not register("tool.list2", type="array", default=["c"], enum=["a", "b"])
    assert register("tool.object", type="object", default={})
    assert not register("tool.object2", type="object", default=[])
    assert register("tool.text", type="string")  # no default at all is fine


def test_fake_binaryninjaui():
    import binaryninjaui as ui

    assert ui.FAKE
    calls = []
    ui.UIAction.registerAction("Tool\\Act", "Ctrl+Shift+A")
    with pytest.raises(TypeError):
        ui.UIAction.registerAction("")
    with pytest.raises(TypeError):
        ui.UIAction("not callable")
    with pytest.raises(TypeError):
        ui.UIAction(None, "not callable")
    handler = ui.UIActionHandler.globalActions()
    assert handler is ui.UIActionHandler.globalActions()
    with pytest.raises(KeyError):
        handler.bindAction("Tool\\Unregistered", ui.UIAction(calls.append))
    with pytest.raises(TypeError):
        handler.bindAction("Tool\\Act", calls.append)
    handler.bindAction("Tool\\Act", ui.UIAction(calls.append, lambda context: context.binaryView is not None))
    assert handler.isBoundAction("Tool\\Act") and ui.UIAction.getAllRegisteredActions() == ["Tool\\Act"]
    assert handler.executeAction("Tool\\Act") is False and calls == []
    context = ui.UIActionContext(binaryView="view", address=0x10)
    assert handler.executeAction("Tool\\Act", context) is True and calls == [context]
    ui.UIAction.registerAction("Tool\\Plain")
    handler.bindAction("Tool\\Plain", ui.UIAction())
    assert handler.executeAction("Tool\\Plain") is True and handler.isValidAction("Tool\\Missing") is False
    menu = ui.Menu.mainMenu("Plugins")
    menu.addAction("Tool\\Act", "Tool")
    menu.addAction("Tool\\Act", "Tool", 5)
    assert menu.action_names() == ["Tool\\Act"] and menu.actions == [("Tool\\Act", "Tool", 5)]
    with pytest.raises(KeyError):
        menu.addAction("Tool\\Nope")
    menu.removeAction("Tool\\Act")
    handler.unbindAction("Tool\\Act")
    ui.UIAction.unregisterAction("Tool\\Act")
    assert menu.actions == [] and not ui.UIAction.isActionRegistered("Tool\\Act")
    assert ui.UIContext.activeContext() is None and ui.UIContext.allContexts() == []
    ui.UIContext.active = ui.UIContext("the view")
    assert ui.UIContext.activeContext().getCurrentView() == "the view" and len(ui.UIContext.allContexts()) == 1


def test_fake_binaryninjaui_refuses_to_load_headless():
    bn.reset()
    bn.set_ui_enabled(False)
    with pytest.raises(bn.UIPluginInHeadlessError):
        import binaryninjaui  # noqa: F401
    sys.modules.pop("binaryninjaui", None)


def test_user_directory():
    assert bn.user_directory() == ""
    bn.set_user_directory("/home/user/.binaryninja")
    assert bn.user_directory() == "/home/user/.binaryninja"
    bn.reset()
    assert bn.user_directory() == ""
