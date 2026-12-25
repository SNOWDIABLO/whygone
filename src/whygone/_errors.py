"""Exceptions raised by whygone."""


class WhygoneError(Exception):
    """Base class of every error raised on purpose by whygone."""


class UnsupportedFunctionError(WhygoneError):
    """The function cannot be analysed (built-in, async, or no source code)."""


class ConfigError(WhygoneError):
    """A configuration value is unknown or out of range."""


class RunAborted(BaseException):
    """Internal: a counterfactual run went over its step or time budget.

    It derives from ``BaseException`` so that ``except Exception`` in the
    analysed code does not swallow it.
    """
