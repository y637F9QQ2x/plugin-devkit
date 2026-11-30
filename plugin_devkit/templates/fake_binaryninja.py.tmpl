"""A small, inspectable stand-in for the Binary Ninja Python API, for tests.

Only the parts plugins commonly touch are modelled. Names, signatures and enum
values follow the real ``binaryninja`` module; ``get_text_line_input`` returns
``bytes`` like the real function does. Everything records what happened
(registered commands, settings, log messages, prompts, reports) so tests can
assert on it, and :func:`reset` forgets all of it.

Script the answers of interactive prompts with :func:`queue_answers`; a queued
exception is raised instead of returned. ``get_form_input`` takes one queued
answer per form (see its docstring). :class:`PluginCommand` ``invoke`` runs a
command the way the UI does, honouring its ``is_valid`` callback.

A fake ``binaryninjaui`` (``UIAction``, ``UIActionHandler``, ``Menu``,
``UIContext``) lives next to this package for UI plugins; like the real one, it
refuses to import while ``core_ui_enabled()`` is false.
"""

from __future__ import annotations

import contextlib
import enum
import json
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable, Iterator

FAKE = True
DEFAULT_CORE_VERSION = "5.3.10601"


# ---------------------------------------------------------------------- enums


class LogLevel(enum.IntEnum):
    DebugLog = 0
    InfoLog = 1
    WarningLog = 2
    ErrorLog = 3
    AlertLog = 4


class MessageBoxButtonSet(enum.IntEnum):
    OKButtonSet = 0
    YesNoButtonSet = 1
    YesNoCancelButtonSet = 2


class MessageBoxIcon(enum.IntEnum):
    InformationIcon = 0
    QuestionIcon = 1
    WarningIcon = 2
    ErrorIcon = 3


class MessageBoxButtonResult(enum.IntEnum):
    NoButton = 0
    YesButton = 1
    OKButton = 2
    CancelButton = 3


class SettingsScope(enum.IntFlag):
    SettingsInvalidScope = 0
    SettingsAutoScope = 1
    SettingsDefaultScope = 2
    SettingsUserScope = 4
    SettingsProjectScope = 8
    SettingsResourceScope = 16


class SymbolType(enum.IntEnum):
    FunctionSymbol = 0
    ImportAddressSymbol = 1
    ImportedFunctionSymbol = 2
    DataSymbol = 3
    ImportedDataSymbol = 4
    ExternalSymbol = 5
    LibraryFunctionSymbol = 6
    SymbolicFunctionSymbol = 7
    LocalLabelSymbol = 8


class SymbolBinding(enum.IntEnum):
    NoBinding = 0
    LocalBinding = 1
    GlobalBinding = 2
    WeakBinding = 3


class HighlightStandardColor(enum.IntEnum):
    NoHighlightColor = 0
    BlueHighlightColor = 1
    GreenHighlightColor = 2
    CyanHighlightColor = 3
    RedHighlightColor = 4
    MagentaHighlightColor = 5
    YellowHighlightColor = 6
    OrangeHighlightColor = 7
    WhiteHighlightColor = 8
    BlackHighlightColor = 9


class SegmentFlag(enum.IntFlag):
    SegmentExecutable = 1
    SegmentWritable = 2
    SegmentReadable = 4
    SegmentContainsData = 8
    SegmentContainsCode = 16
    SegmentDenyWrite = 32
    SegmentDenyExecute = 64


class SectionSemantics(enum.IntEnum):
    DefaultSectionSemantics = 0
    ReadOnlyCodeSectionSemantics = 1
    ReadOnlyDataSectionSemantics = 2
    ReadWriteDataSectionSemantics = 3
    ExternalSectionSemantics = 4


class PluginCommandType(enum.IntEnum):
    DefaultPluginCommand = 0
    AddressPluginCommand = 1
    RangePluginCommand = 2
    FunctionPluginCommand = 3
    LowLevelILFunctionPluginCommand = 4
    LowLevelILInstructionPluginCommand = 5
    MediumLevelILFunctionPluginCommand = 6
    MediumLevelILInstructionPluginCommand = 7
    HighLevelILFunctionPluginCommand = 8
    HighLevelILInstructionPluginCommand = 9
    ProjectPluginCommand = 10
    GlobalPluginCommand = 11


class Endianness(enum.IntEnum):
    LittleEndian = 0
    BigEndian = 1


class StringType(enum.IntEnum):
    AsciiString = 0
    Utf16String = 1
    Utf32String = 2
    Utf8String = 3


class UIPluginInHeadlessError(Exception):
    """Raised by ``import binaryninjaui`` when Binary Ninja runs without a UI."""


# -------------------------------------------------------------------- logging

log_messages: list[tuple[str, str, str]] = []
"""``(level, logger name, text)`` for every message logged."""


def _log(level: str, text: Any, logger: str = "") -> None:
    log_messages.append((level, str(logger), str(text)))


def log_debug(text: Any, logger: str = "") -> None:
    _log("debug", text, logger)


def log_info(text: Any, logger: str = "") -> None:
    _log("info", text, logger)


def log_warn(text: Any, logger: str = "") -> None:
    _log("warn", text, logger)


def log_error(text: Any, logger: str = "") -> None:
    _log("error", text, logger)


def log_alert(text: Any, logger: str = "") -> None:
    _log("alert", text, logger)


def logged(level: str | None = None, contains: str = "") -> list[str]:
    """Texts of the logged messages, filtered by level and substring."""
    return [text for lvl, _, text in log_messages if (level is None or lvl == level) and contains in text]


# ------------------------------------------------------- versions, paths, UI


@dataclass(frozen=True)
class CoreVersionInfo:
    major: int
    minor: int
    build: int
    channel: str = ""


_state: dict[str, Any] = {"version": DEFAULT_CORE_VERSION, "plugin_path": "", "user_directory": "", "ui": True}


def set_core_version(text: str) -> None:
    """Test hook: what ``core_version()`` returns (for example ``"4.2.6455"``)."""
    _state["version"] = str(text)


def core_version() -> str:
    return str(_state["version"])


def core_version_info() -> CoreVersionInfo:
    match = re.match(r"(\d+)\.(\d+)\.(\d+)(?:-(\w+))?", core_version())
    if match is None:
        return CoreVersionInfo(0, 0, 0, "")
    return CoreVersionInfo(int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4) or "")


def core_build_id() -> int:
    return core_version_info().build


def set_user_plugin_path(path: str) -> None:
    """Test hook: what ``user_plugin_path()`` returns."""
    _state["plugin_path"] = str(path)


def user_plugin_path() -> str:
    return str(_state["plugin_path"])


def set_user_directory(path: str) -> None:
    """Test hook: what ``user_directory()`` returns (the folder that holds plugins/ and repositories/)."""
    _state["user_directory"] = str(path)


def user_directory() -> str:
    return str(_state["user_directory"])


def set_ui_enabled(value: bool) -> None:
    """Test hook: what ``core_ui_enabled()`` returns."""
    _state["ui"] = bool(value)


def core_ui_enabled() -> bool:
    return bool(_state["ui"])


main_thread_calls: list[Callable[[], Any]] = []


def execute_on_main_thread(func: Callable[[], Any]) -> None:
    main_thread_calls.append(func)
    func()


def execute_on_main_thread_and_wait(func: Callable[[], Any]) -> None:
    main_thread_calls.append(func)
    func()


def is_main_thread() -> bool:
    return True


# ------------------------------------------------------------- PluginCommand


class PluginCommand:
    """Records every registration in ``PluginCommand.registered``."""

    registered: list[dict[str, Any]] = []

    @classmethod
    def _record(
        cls,
        kind: str,
        command_type: PluginCommandType,
        name: str,
        description: str,
        action: Callable[..., Any],
        is_valid: Callable[..., bool] | None,
    ) -> None:
        if not isinstance(name, str) or not name:
            raise TypeError("name must be a non-empty str")
        if not isinstance(description, str):
            raise TypeError("description must be a str")
        if not callable(action):
            raise TypeError("action must be callable")
        if is_valid is not None and not callable(is_valid):
            raise TypeError("is_valid must be callable or None")
        cls.registered.append(
            {
                "kind": kind,
                "type": command_type,
                "name": name,
                "description": description,
                "action": action,
                "is_valid": is_valid,
            }
        )

    @classmethod
    def register(cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None) -> None:
        cls._record("view", PluginCommandType.DefaultPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_address(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record("address", PluginCommandType.AddressPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_range(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record("range", PluginCommandType.RangePluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_function(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record("function", PluginCommandType.FunctionPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_low_level_il_function(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record("llil_function", PluginCommandType.LowLevelILFunctionPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_low_level_il_instruction(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record(
            "llil_instruction", PluginCommandType.LowLevelILInstructionPluginCommand, name, description, action, is_valid
        )

    @classmethod
    def register_for_medium_level_il_function(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record("mlil_function", PluginCommandType.MediumLevelILFunctionPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_medium_level_il_instruction(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record(
            "mlil_instruction", PluginCommandType.MediumLevelILInstructionPluginCommand, name, description, action, is_valid
        )

    @classmethod
    def register_for_high_level_il_function(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record("hlil_function", PluginCommandType.HighLevelILFunctionPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_high_level_il_instruction(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record(
            "hlil_instruction", PluginCommandType.HighLevelILInstructionPluginCommand, name, description, action, is_valid
        )

    @classmethod
    def register_for_project(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record("project", PluginCommandType.ProjectPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_global(cls, name: str, description: str, action: Callable[[], Any], is_valid: Any = None) -> None:
        """A command that needs no view (Binary Ninja 6.0 and later): ``action()`` takes no arguments."""
        cls._record("global", PluginCommandType.GlobalPluginCommand, name, description, action, is_valid)

    @classmethod
    def is_valid(cls, name: str, *context: Any) -> bool:
        """What the UI asks before it enables a menu item: ``is_valid(*context)``, True without one."""
        entry = cls.find(name)
        if entry["is_valid"] is None:
            return True
        return bool(entry["is_valid"](*context))

    @classmethod
    def invoke(cls, name: str, *context: Any) -> bool:
        """Run a command the way the UI does: only when ``is_valid`` accepts the context.

        ``context`` is what the command type receives: nothing for a global
        command, ``(view,)`` for a view command, ``(view, address)``,
        ``(view, address, length)``, ``(view, function)`` or ``(view, il)``.
        Returns whether the action ran.
        """
        if not cls.is_valid(name, *context):
            return False
        cls.find(name)["action"](*context)
        return True

    @classmethod
    def names(cls) -> list[str]:
        return [entry["name"] for entry in cls.registered]

    @classmethod
    def find(cls, name: str) -> dict[str, Any]:
        for entry in cls.registered:
            if entry["name"] == name:
                return entry
        raise KeyError(name)

    @classmethod
    def _clear(cls) -> None:
        cls.registered.clear()


# ------------------------------------------------------------------ Settings


class Settings:
    """Dict-backed settings shared by every instance, like the default schema."""

    groups: dict[str, str] = {}
    schema: dict[str, dict[str, Any]] = {}
    values: dict[str, Any] = {}
    _TYPES = ("array", "boolean", "number", "string", "object")

    def __init__(self, instance_id: str = "default") -> None:
        self.instance_id = instance_id

    def register_group(self, group: str, title: str) -> bool:
        if not isinstance(group, str) or not group or not isinstance(title, str):
            return False
        Settings.groups[group] = title
        return True

    def register_setting(self, key: str, properties: str) -> bool:
        if not isinstance(key, str) or "." not in key or key in Settings.schema:
            return False
        if key.split(".", 1)[0] not in Settings.groups:
            return False
        try:
            parsed = json.loads(properties)
        except (TypeError, ValueError):
            return False
        if not isinstance(parsed, dict):
            return False
        if not all(isinstance(parsed.get(field), str) for field in ("title", "type", "description")):
            return False
        if parsed["type"] not in self._TYPES or not self._valid_schema(parsed):
            return False
        Settings.schema[key] = parsed
        return True

    @staticmethod
    def _matches(kind: str, value: Any) -> bool:
        if kind == "boolean":
            return type(value) is bool
        if kind == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if kind == "string":
            return isinstance(value, str)
        if kind == "array":
            return isinstance(value, list)
        return isinstance(value, dict)

    @classmethod
    def _valid_schema(cls, parsed: dict[str, Any]) -> bool:
        """Binary Ninja rejects a setting whose default does not fit its type, enum or range."""
        kind = parsed["type"]
        low, high = parsed.get("minValue"), parsed.get("maxValue")
        for bound in (low, high):
            if bound is not None and (kind != "number" or not cls._matches("number", bound)):
                return False
        if low is not None and high is not None and low > high:
            return False
        enum_values = parsed.get("enum")
        if enum_values is not None:
            if kind not in ("string", "array") or not isinstance(enum_values, list) or not enum_values:
                return False
            if not all(isinstance(item, str) for item in enum_values):
                return False
        if "default" not in parsed:
            return True
        default = parsed["default"]
        if not cls._matches(kind, default):
            return False
        if kind == "number" and ((low is not None and default < low) or (high is not None and default > high)):
            return False
        if enum_values is not None:
            members = default if kind == "array" else [default]
            if not all(member in enum_values for member in members):
                return False
        return True

    def contains(self, key: str) -> bool:
        return key in Settings.schema

    def keys(self) -> list[str]:
        return sorted(Settings.schema)

    def _get(self, key: str, fallback: Any) -> Any:
        if key in Settings.values:
            return Settings.values[key]
        if key in Settings.schema:
            return Settings.schema[key].get("default", fallback)
        return fallback

    def _set(self, key: str, kind: str, value: Any) -> bool:
        if key not in Settings.schema or Settings.schema[key]["type"] != kind:
            return False
        Settings.values[key] = value
        return True

    def get_bool(self, key: str, resource: Any = None) -> bool:
        return bool(self._get(key, False))

    def get_string(self, key: str, resource: Any = None) -> str:
        return str(self._get(key, ""))

    def get_integer(self, key: str, resource: Any = None) -> int:
        return int(self._get(key, 0))

    def get_double(self, key: str, resource: Any = None) -> float:
        return float(self._get(key, 0.0))

    def get_string_list(self, key: str, resource: Any = None) -> list[str]:
        return [str(item) for item in self._get(key, [])]

    def get_json(self, key: str, resource: Any = None) -> str:
        return json.dumps(self._get(key, None))

    def set_bool(self, key: str, value: bool, resource: Any = None, scope: Any = SettingsScope.SettingsAutoScope) -> bool:
        return self._set(key, "boolean", bool(value))

    def set_string(self, key: str, value: str, resource: Any = None, scope: Any = SettingsScope.SettingsAutoScope) -> bool:
        return self._set(key, "string", str(value))

    def set_integer(self, key: str, value: int, resource: Any = None, scope: Any = SettingsScope.SettingsAutoScope) -> bool:
        return self._set(key, "number", int(value))

    def set_double(self, key: str, value: float, resource: Any = None, scope: Any = SettingsScope.SettingsAutoScope) -> bool:
        return self._set(key, "number", float(value))

    def set_string_list(
        self, key: str, value: list[str], resource: Any = None, scope: Any = SettingsScope.SettingsAutoScope
    ) -> bool:
        return self._set(key, "array", [str(item) for item in value])

    def reset(self, key: str, resource: Any = None, scope: Any = SettingsScope.SettingsAutoScope) -> bool:
        Settings.values.pop(key, None)
        return key in Settings.schema

    @classmethod
    def _clear(cls) -> None:
        cls.groups.clear()
        cls.schema.clear()
        cls.values.clear()


# ----------------------------------------------------------- background tasks


class BackgroundTask:
    def __init__(self, initial_progress_text: str = "", can_cancel: bool = False) -> None:
        self._progress = initial_progress_text
        self.progress_history = [initial_progress_text]
        self.can_cancel = can_cancel
        self.cancelled = False
        self.finished = False

    @property
    def progress(self) -> str:
        return self._progress

    @progress.setter
    def progress(self, value: str) -> None:
        self._progress = str(value)
        self.progress_history.append(self._progress)

    def cancel(self) -> None:
        self.cancelled = True

    def finish(self) -> None:
        self.finished = True


class BackgroundTaskThread(BackgroundTask):
    """``start()`` runs ``run()`` synchronously so tests stay deterministic."""

    started: list[BackgroundTaskThread] = []

    def __init__(self, initial_progress_text: str = "", can_cancel: bool = False) -> None:
        BackgroundTask.__init__(self, initial_progress_text, can_cancel)

    def run(self) -> None:
        pass

    def start(self) -> None:
        BackgroundTaskThread.started.append(self)
        self.run()

    def join(self) -> None:
        pass


# --------------------------------------------------------------- interaction

_answers: dict[str, list[Any]] = {}
interaction_calls: list[tuple[str, tuple[Any, ...]]] = []
reports: list[dict[str, Any]] = []
message_boxes: list[dict[str, Any]] = []


def queue_answers(function_name: str, *values: Any) -> None:
    """Script the next return values of an interaction function."""
    _answers.setdefault(function_name, []).extend(values)


def _answer(function_name: str, default: Any = None) -> Any:
    queue = _answers.get(function_name)
    value = queue.pop(0) if queue else default
    if isinstance(value, BaseException):
        raise value
    return value


def get_text_line_input(prompt: str, title: str) -> bytes | None:
    interaction_calls.append(("get_text_line_input", (prompt, title)))
    value = _answer("get_text_line_input")
    return value.encode("utf-8") if isinstance(value, str) else value


def get_int_input(prompt: str, title: str) -> int | None:
    interaction_calls.append(("get_int_input", (prompt, title)))
    return _answer("get_int_input")


def get_choice_input(prompt: str, title: str, choices: list[str]) -> int | None:
    interaction_calls.append(("get_choice_input", (prompt, title, list(choices))))
    return _answer("get_choice_input")


def get_address_input(prompt: str, title: str) -> int | None:
    interaction_calls.append(("get_address_input", (prompt, title)))
    return _answer("get_address_input")


def get_large_choice_input(prompt: str, title: str, choices: list[str]) -> int | None:
    interaction_calls.append(("get_large_choice_input", (prompt, title, list(choices))))
    return _answer("get_large_choice_input")


def get_checkbox_input(prompt: str, title: str, default: bool = False) -> int | None:
    interaction_calls.append(("get_checkbox_input", (prompt, title, default)))
    return _answer("get_checkbox_input")


def get_open_filename_input(prompt: str, ext: str = "") -> str | None:
    interaction_calls.append(("get_open_filename_input", (prompt, ext)))
    return _answer("get_open_filename_input")


def get_save_filename_input(prompt: str, ext: str = "", default_name: str = "") -> str | None:
    interaction_calls.append(("get_save_filename_input", (prompt, ext, default_name)))
    return _answer("get_save_filename_input")


def get_directory_name_input(prompt: str, default_name: str = "") -> str | None:
    interaction_calls.append(("get_directory_name_input", (prompt, default_name)))
    return _answer("get_directory_name_input")


def show_message_box(
    title: str,
    text: str,
    buttons: MessageBoxButtonSet = MessageBoxButtonSet.OKButtonSet,
    icon: MessageBoxIcon = MessageBoxIcon.InformationIcon,
) -> MessageBoxButtonResult:
    message_boxes.append({"title": title, "text": text, "buttons": buttons, "icon": icon})
    default = MessageBoxButtonResult.OKButton if buttons == MessageBoxButtonSet.OKButtonSet else MessageBoxButtonResult.NoButton
    return _answer("show_message_box", default)


# ------------------------------------------------------------------------ forms


class LabelField:
    def __init__(self, text: str) -> None:
        self.text = text


class SeparatorField:
    pass


class _InputField:
    """The shared shape of the form fields: ``prompt``, ``default`` and ``result``."""

    kind = "text"

    def __init__(self, prompt: str, default: Any = None) -> None:
        self.prompt = prompt
        self.default = default
        self.result: Any = None

    def _accept(self, value: Any) -> Any:
        if not isinstance(value, str):
            raise TypeError(f"{type(self).__name__} answers must be str, not {type(value).__name__}")
        return value

    def _default_result(self) -> Any:
        return "" if self.default is None else self.default


class TextLineField(_InputField):
    pass


class MultilineTextField(_InputField):
    pass


class IntegerField(_InputField):
    def _accept(self, value: Any) -> Any:
        if type(value) is not int:
            raise TypeError("IntegerField answers must be int")
        return value

    def _default_result(self) -> Any:
        return 0 if self.default is None else self.default


class AddressField(IntegerField):
    def __init__(self, prompt: str, view: Any = None, current_address: int = 0, default: int | None = None) -> None:
        IntegerField.__init__(self, prompt, default)
        self.view = view
        self.current_address = current_address

    def _default_result(self) -> Any:
        return self.current_address if self.default is None else self.default


class ChoiceField(_InputField):
    def __init__(self, prompt: str, choices: list[str], default: int | None = None) -> None:
        _InputField.__init__(self, prompt, default)
        self.choices = list(choices)

    def _accept(self, value: Any) -> Any:
        if type(value) is not int or not 0 <= value < len(self.choices):
            raise ValueError(f"ChoiceField answers must be an index below {len(self.choices)}")
        return value

    def _default_result(self) -> Any:
        return 0 if self.default is None else self.default


class OpenFileNameField(_InputField):
    def __init__(self, prompt: str, ext: str = "", default: str | None = None) -> None:
        _InputField.__init__(self, prompt, default)
        self.ext = ext


class SaveFileNameField(_InputField):
    def __init__(self, prompt: str, ext: str = "", default_name: str = "", default: str | None = None) -> None:
        _InputField.__init__(self, prompt, default)
        self.ext = ext
        self.default_name = default_name


class DirectoryNameField(_InputField):
    def __init__(self, prompt: str, default_name: str = "", default: str | None = None) -> None:
        _InputField.__init__(self, prompt, default)
        self.default_name = default_name

    def _default_result(self) -> Any:
        if self.default is not None:
            return self.default
        return self.default_name


class CheckboxField(_InputField):
    def __init__(self, prompt: str, default: bool | None) -> None:
        _InputField.__init__(self, prompt, default)

    def _accept(self, value: Any) -> Any:
        if type(value) is not bool:
            raise TypeError("CheckboxField answers must be bool")
        return value

    def _default_result(self) -> Any:
        return bool(self.default)


forms: list[dict[str, Any]] = []
"""Every form shown: ``{"title", "fields"}`` (the field objects, after the answer was applied)."""


def get_form_input(fields: list[Any], title: str) -> bool:
    """Script the answer with ``queue_answers("get_form_input", answer)``.

    The answer is ``True`` (accept every default), ``False``/``None`` (cancel),
    a list with one value per input field (labels, separators, strings and
    ``None`` entries are not input fields; ``...`` keeps a field's default), or a
    dict mapping prompts to values. Like the real API, results are set on the
    fields and the call returns whether the user submitted the form.
    """
    inputs = [field for field in fields if isinstance(field, _InputField)]
    for field in fields:
        if not (field is None or isinstance(field, (str, LabelField, SeparatorField, _InputField))):
            raise TypeError(f"get_form_input does not support {type(field).__name__}")
    interaction_calls.append(("get_form_input", (title, [getattr(field, "prompt", field) for field in fields])))
    answer = _answer("get_form_input", False)
    forms.append({"title": title, "fields": list(fields)})
    if answer is False or answer is None:
        return False
    if answer is True:
        values: list[Any] = [...] * len(inputs)
    elif isinstance(answer, dict):
        unknown = set(answer) - {field.prompt for field in inputs}
        if unknown:
            raise KeyError(f"the form has no fields {sorted(unknown)}")
        values = [answer.get(field.prompt, ...) for field in inputs]
    elif isinstance(answer, (list, tuple)):
        if len(answer) != len(inputs):
            raise ValueError(f"the form has {len(inputs)} input fields, but {len(answer)} answers were queued")
        values = list(answer)
    else:
        raise TypeError("a form answer must be True, False, None, a list or a dict")
    for field, value in zip(inputs, values):
        field.result = field._default_result() if value is ... else field._accept(value)
    return True


def show_markdown_report(title: str, contents: str, plaintext: str = "") -> None:
    reports.append({"kind": "markdown", "title": title, "contents": contents, "plaintext": plaintext})


def show_plain_text_report(title: str, contents: str) -> None:
    reports.append({"kind": "text", "title": title, "contents": contents, "plaintext": contents})


def show_html_report(title: str, contents: str, plaintext: str = "") -> None:
    reports.append({"kind": "html", "title": title, "contents": contents, "plaintext": plaintext})


# -------------------------------------------------------------- binary views


class Symbol:
    """Mirror of ``binaryninja.Symbol(sym_type, addr, short_name, ...)``."""

    def __init__(
        self,
        sym_type: SymbolType | str,
        addr: int,
        short_name: str,
        full_name: str | None = None,
        raw_name: str | None = None,
        binding: SymbolBinding | None = None,
        namespace: Any = None,
        ordinal: int = 0,
    ) -> None:
        self.type = SymbolType[sym_type] if isinstance(sym_type, str) else SymbolType(sym_type)
        self.address = int(addr)
        self.short_name = short_name
        self.full_name = short_name if full_name is None else full_name
        self.raw_name = self.full_name if raw_name is None else raw_name
        self.binding = SymbolBinding.NoBinding if binding is None else SymbolBinding(binding)
        self.namespace = namespace
        self.ordinal = ordinal

    @property
    def name(self) -> str:
        return self.full_name

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Symbol):
            return NotImplemented
        return (self.type, self.address, self.raw_name) == (other.type, other.address, other.raw_name)

    def __hash__(self) -> int:
        return hash((self.type, self.address, self.raw_name))

    def __repr__(self) -> str:
        return f"<{self.type.name}: \"{self.full_name}\" @ {self.address:#x}>"


class FakeSegment:
    """Mirror of ``binaryninja.Segment``."""

    def __init__(self, start: int, length: int, flags: int = SegmentFlag.SegmentReadable) -> None:
        self.start = start
        self.length = length
        self.end = start + length
        self.flags = int(flags)

    @property
    def readable(self) -> bool:
        return bool(self.flags & SegmentFlag.SegmentReadable)

    @property
    def writable(self) -> bool:
        return bool(self.flags & SegmentFlag.SegmentWritable)

    @property
    def executable(self) -> bool:
        return bool(self.flags & SegmentFlag.SegmentExecutable)

    def __contains__(self, addr: int) -> bool:
        return self.start <= addr < self.end

    def __repr__(self) -> str:
        return f"<segment: {self.start:#x}-{self.end:#x}>"


class FakeSection:
    """Mirror of ``binaryninja.Section``."""

    def __init__(
        self,
        name: str,
        start: int,
        length: int,
        semantics: SectionSemantics = SectionSemantics.DefaultSectionSemantics,
    ) -> None:
        self.name = name
        self.start = start
        self.length = length
        self.end = start + length
        self.semantics = SectionSemantics(semantics)

    def __repr__(self) -> str:
        return f"<section {self.name}: {self.start:#x}-{self.end:#x}>"


class FakeFileMetadata:
    def __init__(self, filename: str = "") -> None:
        self.filename = filename
        self.original_filename = filename


class FakeFunction:
    """Mirror of ``binaryninja.Function`` (name, start, total_bytes, comments, highlights)."""

    def __init__(self, view: FakeBinaryView, start: int, name: str, size: int) -> None:
        self.view = view
        self.start = start
        self.name = name
        self.total_bytes = size
        self.comments: dict[int, str] = {}
        self.highlights: dict[int, HighlightStandardColor] = {}

    @property
    def lowest_address(self) -> int:
        return self.start

    @property
    def highest_address(self) -> int:
        return self.start + max(int(self.total_bytes), 1) - 1

    @property
    def symbol(self) -> Symbol:
        return Symbol(SymbolType.FunctionSymbol, self.start, self.name)

    @property
    def comment(self) -> str:
        return self.comments.get(self.start, "")

    @comment.setter
    def comment(self, value: str) -> None:
        self.set_comment_at(self.start, value)

    def get_comment_at(self, addr: int) -> str:
        return self.comments.get(addr, "")

    def set_comment_at(self, addr: int, comment: str) -> None:
        old = self.comments.get(addr, "")
        self.view._apply(lambda: self._put(self.comments, addr, comment), lambda: self._put(self.comments, addr, old))

    def set_user_instr_highlight(self, addr: int, color: HighlightStandardColor) -> None:
        old = self.highlights.get(addr, HighlightStandardColor.NoHighlightColor)
        new = HighlightStandardColor(color)
        self.view._apply(lambda: self._put(self.highlights, addr, new), lambda: self._put(self.highlights, addr, old))

    def get_instr_highlight(self, addr: int) -> HighlightStandardColor:
        return self.highlights.get(addr, HighlightStandardColor.NoHighlightColor)

    @staticmethod
    def _put(store: dict[int, Any], addr: int, value: Any) -> None:
        if value in ("", HighlightStandardColor.NoHighlightColor):
            store.pop(addr, None)
        else:
            store[addr] = value

    def __repr__(self) -> str:
        return f"<func: {self.name}@{self.start:#x}>"


class FakeBinaryView:
    """Bytearray-backed view: address ``start + i`` holds ``data[i]``."""

    def __init__(
        self,
        data: bytes = b"",
        *,
        start: int = 0,
        view_type: str = "Raw",
        filename: str = "",
        segments: Any = None,
        sections: Any = None,
        parent: FakeBinaryView | None = None,
        arch: FakeArchitecture | str | None = "x86_64",
        entry_point: int | None = None,
    ) -> None:
        self.arch = Architecture[arch] if isinstance(arch, str) else arch
        self.platform = (
            Platform._items.get(self.arch.name) or FakePlatform(self.arch.name, self.arch) if self.arch is not None else None
        )
        self.entry_point = start if entry_point is None else entry_point
        self.data_vars: dict[int, FakeDataVariable] = {}
        self.types: dict[str, Any] = {}
        self._strings: list[FakeStringReference] = []
        self._code_refs: list[tuple[int, int]] = []
        self.analysis_updates = 0
        self._data = bytearray(data)
        self._start = start
        self.view_type = view_type
        self.file = FakeFileMetadata(filename)
        self.parent_view = parent
        self._segments = list(segments) if segments is not None else ([FakeSegment(start, len(data))] if data else [])
        self._sections = {section.name: section for section in (sections or [])}
        self._functions: dict[int, FakeFunction] = {}
        self._symbols: list[Symbol] = []
        self._comments: dict[int, str] = {}
        self.metadata: dict[str, Any] = {}
        self._journal: list[tuple[Callable[[], None], Callable[[], None]]] | None = None
        self._journal_id = 0
        self._undo: list[list[tuple[Callable[[], None], Callable[[], None]]]] = []
        self._redo: list[list[tuple[Callable[[], None], Callable[[], None]]]] = []

    def __repr__(self) -> str:
        return f"<FakeBinaryView {self.view_type} {self.start:#x}-{self.end:#x}>"

    def __len__(self) -> int:
        return len(self._data)

    # -- geometry -------------------------------------------------------------

    @property
    def start(self) -> int:
        return self._start

    @property
    def end(self) -> int:
        return self._start + len(self._data)

    @property
    def length(self) -> int:
        return len(self._data)

    @property
    def endianness(self) -> Endianness:
        return self.arch.endianness if self.arch is not None else Endianness.LittleEndian

    @property
    def address_size(self) -> int:
        return self.arch.address_size if self.arch is not None else 8

    @property
    def segments(self) -> list[FakeSegment]:
        return list(self._segments)

    @property
    def sections(self) -> dict[str, FakeSection]:
        return dict(self._sections)

    def add_user_segment(self, start: int, length: int, data_offset: int = 0, data_length: int = 0, flags: int = SegmentFlag.SegmentReadable) -> None:
        self._segments.append(FakeSegment(start, length, flags))

    def add_user_section(self, name: str, start: int, length: int, semantics: SectionSemantics = SectionSemantics.DefaultSectionSemantics) -> None:
        self._sections[name] = FakeSection(name, start, length, semantics)

    def get_sections_at(self, addr: int) -> list[FakeSection]:
        return [section for section in self._sections.values() if section.start <= addr < section.end]

    def get_segment_at(self, addr: int) -> FakeSegment | None:
        return next((segment for segment in self._segments if addr in segment), None)

    def is_valid_offset(self, addr: int) -> bool:
        return self._start <= addr < self.end

    # -- bytes ------------------------------------------------------------------

    def read(self, addr: int, length: int) -> bytes:
        if length < 0:
            raise ValueError("length must be non-negative")
        if addr < self._start or addr >= self.end:
            return b""
        offset = addr - self._start
        return bytes(self._data[offset : offset + length])

    def write(self, addr: int, data: bytes | bytearray | str) -> int:
        if not isinstance(data, (bytes, bytearray, str)):
            raise TypeError("Must be bytes, bytearray, or str")
        payload = data.encode("charmap") if isinstance(data, str) else bytes(data)
        if addr < self._start or addr >= self.end:
            return 0
        offset = addr - self._start
        count = min(len(payload), len(self._data) - offset)
        old = bytes(self._data[offset : offset + count])
        new = payload[:count]

        def put(value: bytes) -> Callable[[], None]:
            def apply() -> None:
                self._data[offset : offset + count] = value

            return apply

        self._apply(put(new), put(old))
        return count

    # -- functions and symbols --------------------------------------------------

    @property
    def functions(self) -> list[FakeFunction]:
        return [self._functions[addr] for addr in sorted(self._functions)]

    def add_function(self, addr: int, plat: Any = None, *, name: str | None = None, size: int = 1) -> FakeFunction:
        """Create a function (the real method takes ``(addr, plat=None)`` and returns None)."""
        function = FakeFunction(self, addr, name or f"sub_{addr:x}", size)
        self._functions[addr] = function
        return function

    def remove_function(self, func: FakeFunction) -> None:
        self._functions.pop(func.start, None)

    def get_function_at(self, addr: int) -> FakeFunction | None:
        return self._functions.get(addr)

    def get_functions_at(self, addr: int) -> list[FakeFunction]:
        function = self._functions.get(addr)
        return [function] if function is not None else []

    def get_functions_containing(self, addr: int) -> list[FakeFunction]:
        return [f for f in self.functions if f.lowest_address <= addr <= f.highest_address]

    @property
    def symbols(self) -> dict[str, list[Symbol]]:
        result: dict[str, list[Symbol]] = {}
        for symbol in self._symbols:
            result.setdefault(symbol.raw_name, []).append(symbol)
        return result

    def get_symbols(self, start: int | None = None, length: int | None = None) -> list[Symbol]:
        if start is None:
            return list(self._symbols)
        end = start + (length if length is not None else 1)
        return [symbol for symbol in self._symbols if start <= symbol.address < end]

    def get_symbol_at(self, addr: int) -> Symbol | None:
        return next((symbol for symbol in self._symbols if symbol.address == addr), None)

    def get_symbols_by_name(self, name: str) -> list[Symbol]:
        return [symbol for symbol in self._symbols if name in (symbol.short_name, symbol.full_name, symbol.raw_name)]

    def define_user_symbol(self, sym: Symbol) -> None:
        before = list(self._symbols)
        after = [symbol for symbol in self._symbols if symbol.address != sym.address] + [sym]
        self._apply(lambda: self._set_symbols(after), lambda: self._set_symbols(before))

    define_auto_symbol = define_user_symbol

    def undefine_user_symbol(self, sym: Symbol) -> None:
        before = list(self._symbols)
        after = [symbol for symbol in self._symbols if symbol != sym]
        self._apply(lambda: self._set_symbols(after), lambda: self._set_symbols(before))

    def _set_symbols(self, symbols: list[Symbol]) -> None:
        self._symbols = list(symbols)

    # -- comments and metadata ------------------------------------------------------

    def get_comment_at(self, addr: int) -> str:
        return self._comments.get(addr, "")

    def set_comment_at(self, addr: int, comment: str) -> None:
        old = self._comments.get(addr, "")
        self._apply(lambda: FakeFunction._put(self._comments, addr, comment), lambda: FakeFunction._put(self._comments, addr, old))

    def store_metadata(self, key: str, md: Any, isAuto: bool = False) -> None:
        if not isinstance(key, str):
            raise TypeError("key must be a str")
        json.dumps(md)  # the real API only stores plain data
        self.metadata[key] = md

    def query_metadata(self, key: str) -> Any:
        if key not in self.metadata:
            raise KeyError(key)
        return self.metadata[key]

    def remove_metadata(self, key: str) -> None:
        self.metadata.pop(key, None)

    # -- data variables, types, strings, references, analysis ------------------------

    def define_user_data_var(self, addr: int, var_type: Any, name: str | None = None) -> FakeDataVariable:
        variable = FakeDataVariable(self, addr, var_type, name)
        old = self.data_vars.get(addr)
        self._apply(lambda: self.data_vars.__setitem__(addr, variable), lambda: self._restore_var(addr, old))
        return variable

    def undefine_user_data_var(self, addr: int) -> None:
        old = self.data_vars.get(addr)
        self._apply(lambda: self.data_vars.pop(addr, None), lambda: self._restore_var(addr, old))

    def _restore_var(self, addr: int, variable: FakeDataVariable | None) -> None:
        if variable is None:
            self.data_vars.pop(addr, None)
        else:
            self.data_vars[addr] = variable

    def get_data_var_at(self, addr: int) -> FakeDataVariable | None:
        return self.data_vars.get(addr)

    def define_user_type(self, name: str, type_obj: Any) -> None:
        old = self.types.get(name)
        self._apply(lambda: self.types.__setitem__(name, type_obj), lambda: self._restore_type(name, old))

    def undefine_user_type(self, name: str) -> None:
        old = self.types.get(name)
        self._apply(lambda: self.types.pop(name, None), lambda: self._restore_type(name, old))

    def _restore_type(self, name: str, type_obj: Any) -> None:
        if type_obj is None:
            self.types.pop(name, None)
        else:
            self.types[name] = type_obj

    def get_type_by_name(self, name: str) -> Any:
        return self.types.get(name)

    def add_string(self, start: int, value: str, string_type: StringType = StringType.AsciiString) -> FakeStringReference:
        """Test hook: a string the analysis "found" (the real view finds them itself)."""
        width = {StringType.Utf16String: 2, StringType.Utf32String: 4}.get(StringType(string_type), 1)
        length = len(value.encode("utf-8")) if string_type == StringType.Utf8String else len(value) * width
        reference = FakeStringReference(self, start, length, StringType(string_type), value)
        self._strings.append(reference)
        self._strings.sort(key=lambda item: item.start)
        return reference

    def get_strings(self, start: int | None = None, length: int | None = None) -> list[FakeStringReference]:
        if start is None:
            return list(self._strings)
        end = start + (length if length is not None else self.end - start)
        return [item for item in self._strings if start <= item.start < end]

    def add_code_ref(self, from_addr: int, to_addr: int) -> None:
        """Test hook: an instruction at ``from_addr`` references ``to_addr``."""
        self._code_refs.append((from_addr, to_addr))

    def get_code_refs(self, addr: int, length: int | None = None) -> list[FakeReferenceSource]:
        end = addr + (length if length is not None else 1)
        result = []
        for source, target in self._code_refs:
            if addr <= target < end:
                functions = self.get_functions_containing(source)
                result.append(FakeReferenceSource(functions[0] if functions else None, source))
        return result

    def get_code_refs_from(self, addr: int) -> list[int]:
        return [target for source, target in self._code_refs if source == addr]

    def update_analysis(self) -> None:
        self.analysis_updates += 1

    def update_analysis_and_wait(self) -> None:
        self.analysis_updates += 1

    # -- undo -------------------------------------------------------------------------

    def _apply(self, do: Callable[[], None], undo: Callable[[], None]) -> None:
        do()
        if self._journal is not None:
            self._journal.append((do, undo))
        else:
            self._undo.append([(do, undo)])
            self._redo.clear()

    def begin_undo_actions(self, anonymous_allowed: bool = True) -> str:
        if self._journal is not None:
            raise RuntimeError("the fake does not model nested undo actions")
        self._journal = []
        self._journal_id += 1
        return f"undo-{self._journal_id}"

    def commit_undo_actions(self, id: str | None = None) -> None:
        if self._journal is None:
            raise RuntimeError("no undo actions in progress")
        if self._journal:
            self._undo.append(self._journal)
            self._redo.clear()
        self._journal = None

    def revert_undo_actions(self, id: str | None = None) -> None:
        if self._journal is None:
            raise RuntimeError("no undo actions in progress")
        for _, undo in reversed(self._journal):
            undo()
        self._journal = None

    @contextlib.contextmanager
    def undoable_transaction(self) -> Iterator[str]:
        state = self.begin_undo_actions(False)
        try:
            yield state
        except BaseException:
            self.revert_undo_actions(state)
            raise
        self.commit_undo_actions(state)

    def undo(self) -> bool:
        if not self._undo:
            return False
        group = self._undo.pop()
        for _, undo in reversed(group):
            undo()
        self._redo.append(group)
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        group = self._redo.pop()
        for do, _ in group:
            do()
        self._undo.append(group)
        return True


class FakeArchitecture:
    """Mirror of ``binaryninja.Architecture`` (name, sizes, endianness)."""

    def __init__(self, name: str, address_size: int, endianness: Endianness, default_int_size: int = 4) -> None:
        self.name = name
        self.address_size = address_size
        self.default_int_size = default_int_size
        self.endianness = Endianness(endianness)

    def __repr__(self) -> str:
        return f"<arch: {self.name}>"


class _Registry(type):
    """``Architecture["x86_64"]`` and ``Platform["linux-x86_64"]`` lookups, like the real API."""

    def __getitem__(cls, name: str) -> Any:
        return cls._items[name]  # type: ignore[attr-defined]

    def __iter__(cls) -> Iterator[Any]:
        return iter(cls._items.values())  # type: ignore[attr-defined]

    def __contains__(cls, name: object) -> bool:
        return name in cls._items  # type: ignore[attr-defined]


class Architecture(metaclass=_Registry):
    _items: dict[str, FakeArchitecture] = {
        arch.name: arch
        for arch in (
            FakeArchitecture("x86", 4, Endianness.LittleEndian),
            FakeArchitecture("x86_64", 8, Endianness.LittleEndian),
            FakeArchitecture("armv7", 4, Endianness.LittleEndian),
            FakeArchitecture("aarch64", 8, Endianness.LittleEndian),
            FakeArchitecture("mips32", 4, Endianness.BigEndian),
            FakeArchitecture("ppc", 4, Endianness.BigEndian),
        )
    }


class FakePlatform:
    """Mirror of ``binaryninja.Platform`` (a name and its architecture)."""

    def __init__(self, name: str, arch: FakeArchitecture) -> None:
        self.name = name
        self.arch = arch

    def __repr__(self) -> str:
        return f"<platform: {self.name}>"


class Platform(metaclass=_Registry):
    _items: dict[str, FakePlatform] = {arch.name: FakePlatform(arch.name, arch) for arch in Architecture._items.values()}


class FakeDataVariable:
    """Mirror of ``binaryninja.DataVariable``."""

    def __init__(self, view: FakeBinaryView, address: int, var_type: Any, name: str | None = None) -> None:
        self.view = view
        self.address = address
        self.type = var_type
        self.name = name

    def __repr__(self) -> str:
        return f"<var {self.address:#x}: {self.type}>"


class FakeStringReference:
    """Mirror of ``binaryninja.StringReference``."""

    def __init__(self, view: FakeBinaryView, start: int, length: int, string_type: StringType, value: str) -> None:
        self.view = view
        self.start = start
        self.length = length
        self.type = string_type
        self.value = value

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return f"<{self.type.name}: {self.start:#x}, len {self.length:#x}>"


class FakeReferenceSource:
    """Mirror of ``binaryninja.ReferenceSource`` (``function`` may be None)."""

    def __init__(self, function: FakeFunction | None, address: int) -> None:
        self.function = function
        self.address = address
        self.arch = function.view.arch if function is not None else None

    def __repr__(self) -> str:
        return f"<ref: {self.address:#x}>"


class BinaryReader:
    """Mirror of ``binaryninja.BinaryReader`` over a view; failed reads return None."""

    def __init__(self, view: FakeBinaryView, endian: Endianness | None = None, address: int | None = None) -> None:
        self.view = view
        self.endianness = view.endianness if endian is None else Endianness(endian)
        self.offset = view.start if address is None else address

    @property
    def eof(self) -> bool:
        return self.offset >= self.view.end

    def seek(self, offset: int, whence: int = 0) -> None:
        self.offset = offset if whence == 0 else (self.offset + offset if whence == 1 else self.view.end + offset)

    def seek_relative(self, offset: int) -> None:
        self.offset += offset

    def read(self, length: int, address: int | None = None) -> bytes | None:
        if address is not None:
            self.offset = address
        data = self.view.read(self.offset, length)
        if len(data) != length:
            return None
        self.offset += length
        return data

    def _int(self, size: int, endian: Endianness | None, address: int | None) -> int | None:
        data = self.read(size, address)
        if data is None:
            return None
        order = "little" if (self.endianness if endian is None else endian) == Endianness.LittleEndian else "big"
        return int.from_bytes(data, order)

    def read8(self, address: int | None = None) -> int | None:
        return self._int(1, None, address)

    def read16(self, address: int | None = None) -> int | None:
        return self._int(2, None, address)

    def read32(self, address: int | None = None) -> int | None:
        return self._int(4, None, address)

    def read64(self, address: int | None = None) -> int | None:
        return self._int(8, None, address)

    def read16le(self, address: int | None = None) -> int | None:
        return self._int(2, Endianness.LittleEndian, address)

    def read32le(self, address: int | None = None) -> int | None:
        return self._int(4, Endianness.LittleEndian, address)

    def read64le(self, address: int | None = None) -> int | None:
        return self._int(8, Endianness.LittleEndian, address)

    def read16be(self, address: int | None = None) -> int | None:
        return self._int(2, Endianness.BigEndian, address)

    def read32be(self, address: int | None = None) -> int | None:
        return self._int(4, Endianness.BigEndian, address)

    def read64be(self, address: int | None = None) -> int | None:
        return self._int(8, Endianness.BigEndian, address)


class BinaryWriter:
    """Mirror of ``binaryninja.BinaryWriter``; writes go through the view (and its undo)."""

    def __init__(self, view: FakeBinaryView, endian: Endianness | None = None, address: int | None = None) -> None:
        self.view = view
        self.endianness = view.endianness if endian is None else Endianness(endian)
        self.offset = view.start if address is None else address

    def seek(self, offset: int, whence: int = 0) -> None:
        self.offset = offset if whence == 0 else (self.offset + offset if whence == 1 else self.view.end + offset)

    def seek_relative(self, offset: int) -> None:
        self.offset += offset

    def write(self, value: bytes, address: int | None = None, except_on_relocation: bool = True) -> bool:
        if address is not None:
            self.offset = address
        if self.offset < self.view.start or self.offset + len(value) > self.view.end:
            return False
        written = self.view.write(self.offset, bytes(value))
        self.offset += written
        return written == len(value)

    def _int(self, value: int, size: int, endian: Endianness | None, address: int | None) -> bool:
        order = "little" if (self.endianness if endian is None else endian) == Endianness.LittleEndian else "big"
        try:
            data = (value & ((1 << (8 * size)) - 1)).to_bytes(size, order)
        except (OverflowError, TypeError):
            return False
        return self.write(data, address)

    def write8(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 1, None, address)

    def write16(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 2, None, address)

    def write32(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 4, None, address)

    def write64(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 8, None, address)

    def write16le(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 2, Endianness.LittleEndian, address)

    def write32le(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 4, Endianness.LittleEndian, address)

    def write64le(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 8, Endianness.LittleEndian, address)

    def write16be(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 2, Endianness.BigEndian, address)

    def write32be(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 4, Endianness.BigEndian, address)

    def write64be(self, value: int, address: int | None = None) -> bool:
        return self._int(value, 8, Endianness.BigEndian, address)


BinaryView = FakeBinaryView
Function = FakeFunction
DataVariable = FakeDataVariable
StringReference = FakeStringReference
ReferenceSource = FakeReferenceSource
Segment = FakeSegment
Section = FakeSection
FileMetadata = FakeFileMetadata


def reset() -> None:
    """Forget every registration, setting, answer, report and log message."""
    PluginCommand._clear()
    Settings._clear()
    BackgroundTaskThread.started.clear()
    _answers.clear()
    interaction_calls.clear()
    reports.clear()
    message_boxes.clear()
    log_messages.clear()
    main_thread_calls.clear()
    forms.clear()
    _state.update(version=DEFAULT_CORE_VERSION, plugin_path="", user_directory="", ui=True)
    # binaryninjaui decides at import time whether it may load (see UIPluginInHeadlessError),
    # so forget the fake module: the next import sees the current UI state.
    sys.modules.pop("binaryninjaui", None)
