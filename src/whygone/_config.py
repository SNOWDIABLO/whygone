"""Configuration."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from ._errors import ConfigError


@dataclass(frozen=True, slots=True)
class Config:
    """Settings of an investigation. The defaults suit most uses."""

    rerun: bool = True
    """Re-run the function to check causes. Set to False if it has side effects."""
    max_runs: int = 200
    """Upper bound on the number of executions."""
    max_blockers: int = 6
    """Largest chain of successive causes that is searched."""
    time_limit: float = 30.0
    """Seconds after which the search stops. The first execution is never cut."""
    copy_args: bool = True
    """Deep-copy the arguments before each execution."""
    quiet: bool = True
    """Hide what the function prints during re-executions."""
    max_result_items: int = 100_000
    """How many items to draw from a result that is a generator."""
    include: tuple[str, ...] = ()
    """Modules to follow even if they are installed packages."""
    exclude: tuple[str, ...] = ()
    """Modules never to follow."""

    def __post_init__(self) -> None:
        for name in ("max_runs", "max_blockers", "max_result_items", "time_limit"):
            if getattr(self, name) <= 0:
                raise ConfigError(f"{name} must be positive")

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> Config:
        """Build a configuration from plain values, rejecting unknown or mistyped ones."""
        defaults = {f.name: getattr(cls(), f.name) for f in fields(cls)}
        clean: dict[str, Any] = {}
        for name, value in values.items():
            if name not in defaults:
                raise ConfigError(f"unknown setting: {name}")
            expected = type(defaults[name])
            if expected is tuple and isinstance(value, list):
                value = tuple(value)
            elif expected is float and type(value) is int:
                value = float(value)
            if type(value) is not expected:
                raise ConfigError(f"{name} must be of type {expected.__name__}")
            clean[name] = value
        return cls(**clean)

    @classmethod
    def from_pyproject(cls, path: str | Path = "pyproject.toml") -> Config:
        """Read the ``[tool.whygone]`` table of a ``pyproject.toml`` file."""
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        return cls.from_mapping(data.get("tool", {}).get("whygone", {}))
