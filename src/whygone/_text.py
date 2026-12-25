"""Short, safe text for values of the analysed program."""

from __future__ import annotations

import reprlib

_LIMIT = 80


def short(value: object) -> str:
    """Return a one-line ``repr`` that never raises and never gets long."""
    helper = reprlib.Repr()
    helper.maxstring = helper.maxother = _LIMIT
    helper.maxdict = helper.maxlist = helper.maxtuple = helper.maxset = 4
    try:
        text = " ".join(helper.repr(value).split())
    except Exception:
        text = f"<{type(value).__name__}>"
    return text if len(text) <= _LIMIT else text[: _LIMIT - 3] + "..."


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"
