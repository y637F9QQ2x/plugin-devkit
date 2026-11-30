"""User options of the checks, as plain data (the adapter fills them from Binary Ninja)."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Options"]


@dataclass(frozen=True)
class Options:
    """``warnings_as_errors`` makes warnings fail a report; ``compare_running_build``
    enables the comparison of build-number fields with ``running_build``."""

    warnings_as_errors: bool = False
    compare_running_build: bool = True
    default_author: str = ""
    running_build: int | None = None

    def __post_init__(self) -> None:
        if type(self.warnings_as_errors) is not bool or type(self.compare_running_build) is not bool:
            raise TypeError("the boolean options must be bools")
        if type(self.default_author) is not str:
            raise TypeError("default_author must be a str")
        if self.running_build is not None and (type(self.running_build) is not int or self.running_build <= 0):
            raise ValueError("running_build must be None or a positive int")

    @property
    def lint_build(self) -> int | None:
        """The build number the linters should compare against, if any."""
        return self.running_build if self.compare_running_build else None
