"""What an investigation returns."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from ._text import plural


class Status(StrEnum):
    """Outcome of an investigation."""

    PRESENT = "present"
    """The item is in the result: there is nothing to explain."""
    EXPLAINED = "explained"
    """The causes were checked: without them, the item is in the result."""
    PROBABLE = "probable"
    """A cause was observed but could not be checked."""
    NEVER_SEEN = "never_seen"
    """The function never came across the item: look at its input."""
    UNEXPLAINED = "unexplained"
    """The item was seen, then lost in a way whygone does not follow."""


class Kind(StrEnum):
    """What made the item disappear."""

    CONDITION = "condition"
    EARLY_EXIT = "early_exit"
    SLICE = "slice"
    CALL = "call"
    OVERWRITE = "overwrite"
    REMOVAL = "removal"
    EXCEPTION = "exception"


@dataclass(frozen=True, slots=True)
class Blocker:
    """One place in the code that kept the item out of the result."""

    kind: Kind
    file: str
    line: int
    function: str
    source: str
    reason: str
    verified: bool

    def __str__(self) -> str:
        where = f"{os.path.basename(self.file)}:{self.line}, in {self.function}"
        return f"{where}\n    {self.source}\n    {self.reason}"


@dataclass(frozen=True, slots=True)
class Report:
    """The answer. Print it, or read its fields."""

    item: str
    function: str
    status: Status
    blockers: tuple[Blocker, ...]
    trail: tuple[Blocker, ...]
    """Every event that involved the item during the normal execution."""
    runs: int
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the report as plain, JSON-ready values."""
        data = asdict(self)
        data["status"] = self.status.value
        for name in ("blockers", "trail"):
            data[name] = [{**b, "kind": b["kind"].value} for b in data[name]]
        return data

    def __str__(self) -> str:
        head = f"{self.item} is missing from the result of {self.function}()"
        lines: list[str]
        if self.status is Status.PRESENT:
            lines = [f"{self.item} is in the result of {self.function}(), or a value made from it."]
        elif self.status is Status.NEVER_SEEN:
            lines = [f"{head}.", "The function never came across it. Check what it is given."]
        elif self.status is Status.UNEXPLAINED:
            lines = [f"{head}.", "It was seen, but no cause could be established."]
            if self.trail:
                lines.append("Last event that involved it:")
                lines += self._numbered(self.trail[-1:])
        elif self.status is Status.PROBABLE:
            lines = [f"{head}. Probable cause (not checked):", *self._numbered(self.blockers)]
        else:
            count = len(self.blockers)
            lines = [f"{head}. {plural(count, 'cause')}:", *self._numbered(self.blockers)]
            if count > 1:
                lines.append("Fixing only some of them is not enough: each one blocks it.")
            lines.append("Checked by re-running: without the above, the item is in the result.")
        lines += [f"Note: {note}" for note in self.notes]
        return "\n".join(lines)

    @staticmethod
    def _numbered(blockers: tuple[Blocker, ...]) -> list[str]:
        return [f"{n}. {blocker}" for n, blocker in enumerate(blockers, 1)]
