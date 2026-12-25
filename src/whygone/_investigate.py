"""Running a function, then searching for what kept an item out of its result."""

from __future__ import annotations

import contextlib
import copy
import heapq
import io
import time
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from functools import _lru_cache_wrapper
from itertools import count, islice
from types import FunctionType, MethodType
from typing import Any

from ._config import Config
from ._errors import RunAborted, UnsupportedFunctionError
from ._match import Match
from ._report import Blocker, Kind, Report, Status
from ._runtime import _ATOMS, HOLDER, ITEM, Event, Items, Key, Runtime
from ._text import short

_COLLECTIONS = (dict, list, tuple, set, frozenset, deque)
_DEPTH = 5
_NODES = 200_000


@dataclass(slots=True)
class _Run:
    """What one execution gave."""

    present: bool
    events: list[Event]
    atoms: Counter[Any]
    seen: bool
    steps: int

    @property
    def keys(self) -> list[Key]:
        return [event.key for event in self.events]


class Investigator:
    """Answers "why is it missing?" questions with a given configuration."""

    def __init__(self, config: Config | None = None) -> None:
        self.config = config or Config()

    def why_missing(
        self, item: Any, function: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Report:
        """Explain why ``item`` is not in ``function(*args, **kwargs)``.

        ``item`` is the object itself, an equal one, or a ``match(...)``. The function
        is executed several times, on copies of its arguments.
        """
        return _Investigation(self.config, item, function, args, kwargs).report()

    def assert_present(
        self, item: Any, function: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> None:
        """Raise ``AssertionError`` with the explanation if the item is missing."""
        __tracebackhide__ = True
        report = self.why_missing(item, function, *args, **kwargs)
        if report.status is not Status.PRESENT:
            raise AssertionError(str(report))


class _Investigation:
    def __init__(
        self,
        config: Config,
        item: Any,
        function: Callable[..., Any],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> None:
        self.config = config
        self.item = item
        self.name = getattr(function, "__qualname__", type(function).__name__)
        self.runtime = Runtime(config)
        self.plain, owner = self._unwrap(function)
        self.args = (*owner, *args)
        self.kwargs = kwargs
        self.runs = 0
        self.notes: list[str] = []
        self.usual: Counter[Any] | None = None

    def _unwrap(self, function: Any) -> tuple[FunctionType, tuple[Any, ...]]:
        """Return the plain function to rewrite, and the object it is bound to."""
        owner: tuple[Any, ...] = ()
        if isinstance(function, _lru_cache_wrapper):
            function = function.__wrapped__
        if isinstance(function, MethodType):
            owner = (function.__self__,)
            function = function.__func__
        if not isinstance(function, FunctionType):
            raise UnsupportedFunctionError(f"{self.name} is not a function written in Python")
        plain = self.runtime.instrument(function, force=True)
        if plain is function:
            raise UnsupportedFunctionError(
                f"{self.name} cannot be analysed: it is async, or its source code is not available"
            )
        return plain, owner

    # -- executing -----------------------------------------------------------------

    def _inputs(self) -> tuple[tuple[Any, ...], dict[str, Any], Any]:
        original = (self.args, self.kwargs, self.item)
        if not self.config.copy_args:
            return original
        if isinstance(self.item, Match):
            # Its test may refer to anything: leave it alone.
            args, kwargs = copy.deepcopy((self.args, self.kwargs))
            return args, kwargs, self.item
        return copy.deepcopy(original)

    def _run(self, switches: frozenset[Key] = frozenset()) -> _Run:
        self.runs += 1
        try:
            args, kwargs, item = self._inputs()
        except Exception as error:
            self.config = replace(self.config, copy_args=False)
            self.notes.append(
                f"the arguments could not be copied ({type(error).__name__}), "
                "so every execution shared them"
            )
            args, kwargs, item = self.args, self.kwargs, self.item
        items = Items((None,), item) if isinstance(item, Match) else Items((item, self.item), None)
        runtime = self.runtime
        runtime.start(items, switches)
        items.locate([*args, *kwargs.values()])
        result = self.plain(*args, **kwargs)
        if isinstance(result, Iterator):
            result = list(islice(result, self.config.max_result_items))
        return self._judge(result)

    def _judge(self, result: Any) -> _Run:
        """Is the item, or something made from it, in the result?"""
        runtime, items = self.runtime, self.runtime.items
        values = list(_walk(result))
        atoms = Counter(value for value in values if type(value) in _ATOMS)
        present = any(items.matches(v) or id(v) in items.emitted for v in values)
        if not present and runtime.returned == ITEM and runtime.top != ITEM:
            # ``return user.name`` in a loop, while handling the item.
            present = (
                result is not None
                and not isinstance(result, bool)
                and not isinstance(result, _COLLECTIONS)
            )
        if not present:
            # A plain value may also come from another item: look for one more than usual.
            usual = self.usual or Counter()
            present = any(atoms[value] > usual[value] for value in items.emitted_atoms)
        return _Run(present, runtime.events, atoms, items.seen, runtime.steps)

    def _try(self, switches: frozenset[Key]) -> _Run | None:
        """Run with some events switched. None if that execution failed."""
        hide = contextlib.redirect_stdout(io.StringIO())
        with hide if self.config.quiet else contextlib.nullcontext():
            try:
                return self._run(switches)
            except (Exception, RunAborted):
                return None  # Forced into an impossible situation: a dead end.

    # -- searching -------------------------------------------------------------------

    def report(self) -> Report:
        first = self._run()
        if first.present:
            return self._report(Status.PRESENT, [], first)
        suspects = [e.blocker for e in first.events if e.level >= HOLDER]
        swallowed = [b for b in suspects if b.kind is Kind.EXCEPTION]
        if suspects and suspects[-1].kind is Kind.EXCEPTION:
            return self._report(Status.PROBABLE, swallowed[-1:], first)
        if self.config.rerun:
            self._limit(first)
            found = self._search(first)
            if found:
                return self._report(Status.EXPLAINED, found, first)
        if swallowed:
            return self._report(Status.PROBABLE, swallowed[-1:], first)
        if not first.seen:
            return self._report(Status.NEVER_SEEN, [], first)
        if suspects and not self.config.rerun:
            last = replace(suspects[-1], verified=False)
            return self._report(Status.PROBABLE, [last], first)
        unchecked = [e.blocker for e in first.events if not e.switchable]
        if unchecked:
            return self._report(Status.PROBABLE, unchecked[-1:], first)
        return self._report(Status.UNEXPLAINED, [], first)

    def _report(self, status: Status, blockers: list[Blocker], first: _Run) -> Report:
        trail = tuple(e.blocker for e in first.events if e.level >= HOLDER)
        return Report(
            short(self.item),
            self.name,
            status,
            tuple(blockers),
            tuple(replace(blocker, verified=False) for blocker in trail),
            self.runs,
            tuple(self.notes),
        )

    def _limit(self, first: _Run) -> None:
        self.usual = first.atoms
        self.runtime.deadline = time.monotonic() + self.config.time_limit
        self.runtime.max_steps = first.steps * 20 + 100_000

    def _spent(self) -> bool:
        late = time.monotonic() > self.runtime.deadline
        return late or self.runs >= self.config.max_runs

    def _search(self, first: _Run) -> list[Blocker]:
        """Find a smallest set of events that, once switched, brings the item back.

        Best-first search. The likeliest cause is the last event that involved the
        item, so events are tried from the last one, and chains grow from there.
        """
        again = self._try(frozenset())
        if again is None or again.keys != first.keys or again.present:
            self.notes.append(
                "two identical executions behaved differently: treat the causes with caution"
            )
        order = count()
        heap: list[tuple[float, int, frozenset[Key]]] = []
        known: set[frozenset[Key]] = set()

        def expand(run: _Run, switches: frozenset[Key], cost: float) -> None:
            if len(switches) >= self.config.max_blockers:
                return
            start = max((i for i, k in enumerate(run.keys) if k in switches), default=-1)
            later = [e for e in run.events[start + 1 :] if e.switchable]
            later.sort(key=lambda e: e.level >= HOLDER)  # Stable: keeps the order of time.
            for rank, event in enumerate(reversed(later)):
                chain = switches | {event.key}
                if chain not in known:
                    known.add(chain)
                    heapq.heappush(heap, (cost + 1 + 0.3 * rank, next(order), chain))

        expand(first, frozenset(), 0)
        while heap:
            if self._spent():
                self.notes.append("the search stopped at its limit (see Config)")
                break
            cost, _, switches = heapq.heappop(heap)
            run = self._try(switches)
            if run is None:
                continue
            if run.present:
                switches, run = self._shrink(switches, run)
                return [e.blocker for e in run.events if e.key in switches]
            expand(run, switches, cost)
        return []

    def _shrink(self, switches: frozenset[Key], run: _Run) -> tuple[frozenset[Key], _Run]:
        """Drop the switches that turn out to be useless."""
        for key in sorted(switches):
            smaller = switches - {key}
            if smaller and (shorter := self._try(smaller)) and shorter.present:
                switches, run = smaller, shorter
        return switches, run


def _top(result: Any) -> Iterable[Any]:
    """The direct elements of a result."""
    if isinstance(result, dict):
        return [*result.keys(), *result.values()]
    if isinstance(result, list | tuple | set | frozenset | deque):
        return result
    return [result]


def _walk(result: Any) -> Iterator[Any]:
    """Every value of a result, through containers and its own attributes."""
    if not isinstance(result, _COLLECTIONS):
        yield result
        result = list(getattr(result, "__dict__", {}).values())
    queue: deque[tuple[int, Any]] = deque([(0, result)])
    left = _NODES
    while queue and left:
        left -= 1
        depth, value = queue.popleft()
        yield value
        if depth < _DEPTH and isinstance(value, _COLLECTIONS):
            queue.extend((depth + 1, child) for child in _top(value))
