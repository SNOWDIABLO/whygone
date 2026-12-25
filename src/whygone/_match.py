"""Describing which item is being looked for."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ._text import short

_ABSENT = object()


class Match:
    """Recognises the wanted item by a test instead of by the object itself."""

    def __init__(self, test: Callable[[Any], bool] | None, fields: dict[str, Any]) -> None:
        if test is None and not fields:
            raise TypeError("match() needs a function or at least one field")
        self._test = test
        self._fields = fields
        self.fits_atoms = not fields
        """Can a number or a string match? Not when fields are given."""

    def __call__(self, value: Any) -> bool:
        for name, wanted in self._fields.items():
            if isinstance(value, dict):
                found = value.get(name, _ABSENT)
            else:
                found = getattr(value, name, _ABSENT)
            if found is _ABSENT or found != wanted:
                return False
        return self._test is None or bool(self._test(value))

    def __repr__(self) -> str:
        parts = [f"{name}={short(value)}" for name, value in self._fields.items()]
        if self._test is not None:
            parts.insert(0, getattr(self._test, "__name__", "test"))
        return f"match({', '.join(parts)})"


def match(test: Callable[[Any], bool] | None = None, /, **fields: Any) -> Match:
    """Describe the wanted item: ``match(id=42)`` or ``match(lambda u: u.age > 90)``.

    Fields are read as attributes, or as keys when the value is a dict.
    """
    return Match(test, fields)
