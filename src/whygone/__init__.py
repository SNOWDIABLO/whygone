"""Ask why an item is missing from a function's result.

>>> import whygone
>>> print(whygone.why_missing(alice, visible_users, users))  # doctest: +SKIP
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ._config import Config
from ._errors import ConfigError, UnsupportedFunctionError, WhygoneError
from ._investigate import Investigator
from ._match import Match, match
from ._report import Blocker, Kind, Report, Status

__version__ = "0.1.0"
__all__ = [
    "Blocker",
    "Config",
    "ConfigError",
    "Investigator",
    "Kind",
    "Match",
    "Report",
    "Status",
    "UnsupportedFunctionError",
    "WhygoneError",
    "assert_present",
    "match",
    "why_missing",
]


def why_missing(item: Any, function: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Report:
    """Explain why ``item`` is not in ``function(*args, **kwargs)``.

    The function is executed several times, on copies of its arguments. Use
    ``Investigator(Config(rerun=False))`` if it must run only once.
    """
    return Investigator().why_missing(item, function, *args, **kwargs)


def assert_present(item: Any, function: Callable[..., Any], /, *args: Any, **kwargs: Any) -> None:
    """Raise ``AssertionError``, with the explanation, if the item is missing."""
    __tracebackhide__ = True
    Investigator().assert_present(item, function, *args, **kwargs)
