"""A small, inspectable stand-in for the ``binaryninjaui`` module, for tests of UI plugins.

Modelled: ``UIAction`` (the global action registry), ``UIActionHandler`` (the
global handler that binds actions to callbacks and executes them),
``UIActionContext``, ``Menu`` (main menus and the actions added to them) and
``UIContext``. Like the real module it refuses to import while
``binaryninja.core_ui_enabled()`` is false; ``binaryninja.reset()`` forgets
the imported module, so every test starts with empty registries.
"""

from __future__ import annotations

from typing import Any, Callable

import binaryninja

FAKE = True

if not binaryninja.core_ui_enabled():
    raise binaryninja.UIPluginInHeadlessError("Cannot load binaryninjaui module from headless context.")


class UIActionContext:
    """What an action callback receives; every attribute may be None."""

    def __init__(
        self,
        binaryView: Any = None,
        view: Any = None,
        address: int = 0,
        length: int = 0,
        function: Any = None,
        context: Any = None,
    ) -> None:
        self.binaryView = binaryView
        self.view = view
        self.address = address
        self.length = length
        self.function = function
        self.context = context


class UIAction:
    """An action callback pair; ``registerAction`` adds a name to the global registry."""

    registered: dict[str, Any] = {}

    def __init__(
        self,
        activate: Callable[[UIActionContext], Any] | None = None,
        isValid: Callable[[UIActionContext], bool] | None = None,
    ) -> None:
        if activate is not None and not callable(activate):
            raise TypeError("activate must be callable")
        if isValid is not None and not callable(isValid):
            raise TypeError("isValid must be callable")
        self.activate = activate
        self.isValid = isValid

    @staticmethod
    def registerAction(name: str, keybinding: Any = None) -> None:
        if not isinstance(name, str) or not name:
            raise TypeError("an action name must be a non-empty str")
        UIAction.registered[name] = keybinding

    @staticmethod
    def unregisterAction(name: str) -> None:
        UIAction.registered.pop(name, None)

    @staticmethod
    def isActionRegistered(name: str) -> bool:
        return name in UIAction.registered

    @staticmethod
    def getAllRegisteredActions() -> list[str]:
        return sorted(UIAction.registered)


class UIActionHandler:
    """Binds registered action names to :class:`UIAction` callbacks."""

    _global: UIActionHandler | None = None

    def __init__(self) -> None:
        self.bindings: dict[str, UIAction] = {}

    @staticmethod
    def globalActions() -> UIActionHandler:
        if UIActionHandler._global is None:
            UIActionHandler._global = UIActionHandler()
        return UIActionHandler._global

    def bindAction(self, name: str, action: UIAction) -> None:
        if name not in UIAction.registered:
            raise KeyError(f"{name!r} is not a registered action; call UIAction.registerAction first")
        if not isinstance(action, UIAction):
            raise TypeError("bindAction needs a UIAction")
        self.bindings[name] = action

    def unbindAction(self, name: str) -> None:
        self.bindings.pop(name, None)

    def isBoundAction(self, name: str) -> bool:
        return name in self.bindings

    def isValidAction(self, name: str, context: UIActionContext | None = None) -> bool:
        action = self.bindings.get(name)
        if action is None:
            return False
        if action.isValid is None:
            return True
        return bool(action.isValid(context if context is not None else UIActionContext()))

    def executeAction(self, name: str, context: UIActionContext | None = None) -> bool:
        """Run a bound action the way the UI does (only when ``isValid`` accepts the context)."""
        context = context if context is not None else UIActionContext()
        if not self.isValidAction(name, context):
            return False
        action = self.bindings[name]
        if action.activate is not None:
            action.activate(context)
        return True


class Menu:
    """A menu: ``mainMenu(title)`` returns the shared main menu of that title."""

    _main: dict[str, Menu] = {}

    def __init__(self) -> None:
        self.actions: list[tuple[str, str, int]] = []

    @staticmethod
    def mainMenu(title: str) -> Menu:
        return Menu._main.setdefault(title, Menu())

    def addAction(self, name: str, group: str = "", priority: int = 0) -> None:
        if name not in UIAction.registered:
            raise KeyError(f"{name!r} is not a registered action")
        self.actions = [entry for entry in self.actions if entry[0] != name] + [(name, group, priority)]

    def removeAction(self, name: str) -> None:
        self.actions = [entry for entry in self.actions if entry[0] != name]

    def action_names(self) -> list[str]:
        """Test helper: the names of the actions in this menu, in the order they were added."""
        return [entry[0] for entry in self.actions]


class UIContext:
    """The UI window context; tests set ``UIContext.active`` to simulate an open window."""

    active: UIContext | None = None

    def __init__(self, view: Any = None) -> None:
        self.view = view

    @staticmethod
    def activeContext() -> UIContext | None:
        return UIContext.active

    @staticmethod
    def allContexts() -> list[UIContext]:
        return [UIContext.active] if UIContext.active is not None else []

    def getCurrentView(self) -> Any:
        return self.view
