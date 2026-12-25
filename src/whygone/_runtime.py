"""The hooks called by rewritten functions, for one execution at a time.

A *focus* tells how much the running code concerns the wanted item:

====  =================================================================
3     it handles the item, or something made from it
2     it handles an object that contains the item
1     it is outside any loop, so it may matter for every item
0     it handles another item: nothing is recorded
====  =================================================================

When an operation may have lost the item, an ``Event`` is recorded. An event can be
*switched* in a later execution: the condition gives the opposite answer, the loop
goes on, the slice keeps the item... That is how causes are checked.
"""

from __future__ import annotations

import random
import sys
import sysconfig
import time
from collections import Counter, OrderedDict, defaultdict, deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import _lru_cache_wrapper, partial
from itertools import chain, islice
from pathlib import Path
from types import (
    BuiltinMethodType,
    CellType,
    CodeType,
    FunctionType,
    GeneratorType,
    MethodType,
)
from typing import Any

from ._config import Config
from ._errors import RunAborted
from ._match import Match
from ._report import Blocker, Kind
from ._text import short
from ._transform import RUNTIME, Cond, Registry, Site, rewrite

ITEM, HOLDER, OPEN, OTHER = 3, 2, 1, 0

_ATOMS = (int, float, complex, str, bytes)
_VIEWS: tuple[type, ...] = (type({}.keys()), type({}.values()), type({}.items()))
_DICTS = (dict, OrderedDict, defaultdict)
_LISTS = (list, tuple, set, frozenset, deque)
_CONTAINERS = frozenset((*_LISTS, *_DICTS, *_VIEWS))
_SETS = (set, frozenset)
_ITERATORS: tuple[type, ...] = (type(iter([])), type(iter(())))
_LAZY = frozenset((zip, islice, reversed, enumerate, chain, *_ITERATORS))
_ADDING = {"append", "appendleft", "add", "insert", "extend", "put", "put_nowait", "heappush"}
_REMOVING = {"remove", "discard"}
_PICKING = (max, min, random.choice)
_COROUTINES = 0x80 | 0x100 | 0x200

_PATHS = sysconfig.get_paths()
_LIBRARIES = tuple(
    str(Path(_PATHS[name]).resolve()).lower() for name in ("stdlib", "platstdlib", "purelib")
)

Key = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Event:
    """An operation that may have lost the item during an execution."""

    key: Key
    level: int
    switchable: bool
    blocker: Blocker


class Items:
    """What counts as the wanted item: the item itself, then what is made from it."""

    def __init__(self, targets: tuple[Any, ...], test: Match | None) -> None:
        self.targets = targets
        self.test = test
        self.atomic = test.fits_atoms if test else isinstance(targets[0], _ATOMS)
        self.seen = False
        self.kind: type | None = None
        self.tracked: dict[int, Any] = {}
        self.holders: dict[int, Any] = {}
        self.emitted: dict[int, Any] = {}
        self.tracked_atoms: set[Any] = set()
        self.holder_atoms: set[Any] = set()
        self.emitted_atoms: set[Any] = set()

    def matches(self, value: Any) -> bool:
        """Is this the wanted item itself?"""
        try:
            if self.test is not None:
                return bool(self.test(value))
            for target in self.targets:
                if value is target:
                    return True
                if type(value) is type(target) and bool(value == target):
                    return True
        except Exception:
            return False  # A comparison that fails is not a match.
        return False

    def level(self, value: Any) -> int:
        """Return ITEM, HOLDER or OTHER."""
        identity = id(value)
        if identity in self.tracked:
            return ITEM
        if identity in self.holders:
            return HOLDER
        kind = type(value)
        if kind in _ATOMS:
            if value in self.tracked_atoms:
                return ITEM
            if value in self.holder_atoms:
                return HOLDER
            if not self.atomic:
                return OTHER
        if self.matches(value):
            self.seen = True
            self.kind = kind
            self.tracked[identity] = value
            return ITEM
        return OTHER

    def element(self, value: Any) -> int:
        """Like ``level``, for an element of a collection: (key, item) is as good as the item."""
        if type(value) is tuple and 0 < len(value) <= 8:
            levels = [self.level(member) for member in value]
            if ITEM in levels:
                others = (m for m, lv in zip(value, levels, strict=True) if lv < ITEM)
                return HOLDER if any(self.is_peer(m) for m in others) else ITEM
            return max(self.level(value), *levels)
        return self.level(value)

    def is_peer(self, value: Any) -> bool:
        """Does this look like another item, rather than a part of the wanted one?"""
        return type(value) is self.kind and self.kind not in _ATOMS

    def emit(self, value: Any) -> None:
        """Record a value made from the item, on its way to some collection."""
        if value is None or isinstance(value, bool) or value == "" or self.matches(value):
            return
        if type(value) in _ATOMS:
            self.tracked_atoms.add(value)
            self.emitted_atoms.add(value)
            return
        self.tracked[id(value)] = value
        self.emitted[id(value)] = value

    def locate(self, roots: Iterable[Any], limit: int = 200_000) -> None:
        """Find the item inside the arguments and note the objects that contain it."""
        parents: dict[int, list[tuple[int, Any]]] = {}
        objects: dict[int, Any] = {}
        queue = deque(roots)
        for root in queue:
            objects[id(root)] = root
        reached: list[int] = []
        while queue and limit > 0:
            limit -= 1
            value = queue.popleft()
            if self.level(value) == ITEM:
                reached.append(id(value))
                continue
            for name, child in _children(value):
                if type(child) in _ATOMS and not self.atomic:
                    continue
                identity = id(child)
                parents.setdefault(identity, []).append((id(value), name))
                if identity not in objects:
                    objects[identity] = child
                    queue.append(child)
        done: set[int] = set()
        while reached:
            identity = reached.pop()
            if identity in done:
                continue
            done.add(identity)
            for parent, name in parents.get(identity, ()):
                if parent not in self.tracked:
                    self.holders[parent] = objects[parent]
                    if type(name) in _ATOMS:
                        self.holder_atoms.add(name)
                    reached.append(parent)

    def find_in(self, container: Any) -> tuple[int, Any] | None:
        """Position and value of the first element that is, or holds, the item."""
        for position, element in enumerate(container):
            if self.element(element) >= HOLDER:
                return position, element
        if type(container) in _DICTS:
            for position, element in enumerate(container.values()):
                if self.level(element) >= HOLDER:
                    return position, element
        return None


def _children(value: Any) -> Iterator[tuple[Any, Any]]:
    kind = type(value)
    if kind in _ATOMS or value is None or isinstance(value, type | FunctionType):
        return
    if isinstance(value, dict):
        for key, child in value.items():
            yield None, key
            yield key, child
    elif isinstance(value, _LISTS):
        for child in value:
            yield None, child
    elif isinstance(value, MethodType):
        yield None, value.__self__
    else:
        for child in getattr(value, "__dict__", {}).values():
            yield None, child
        for owner in kind.__mro__:
            slots = owner.__dict__.get("__slots__", ())
            for name in (slots,) if isinstance(slots, str) else slots:
                yield None, getattr(value, name, None)


class Runtime:
    """Holds the rewritten functions and the state of the current execution."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.registry = Registry()
        self.codes: dict[CodeType, CodeType | None] = {}
        self.deadline = float("inf")
        self.max_steps = sys.maxsize
        self.items = Items((None,), None)
        self.start(self.items, frozenset())

    def start(self, items: Items, switches: frozenset[Key]) -> None:
        """Get ready for a new execution."""
        self.items = items
        self.switches = switches
        self.events: list[Event] = []
        self.counts: Counter[int] = Counter()
        self.values: dict[int, Any] = {}
        self.reasons: dict[int, str] = {}
        self.pending: int | None = None
        self.steps = 0
        self.last_decision: tuple[int, Site, str] | None = None
        self.decisions = 0
        self.last_return: tuple[Any, str] | None = None
        self.returned = OTHER
        self.top: int | None = None
        self.ignored: set[tuple[int, int]] = set()
        self.sources: dict[int, tuple[Any, tuple[Any, ...]]] = {}

    # -- rewriting functions -------------------------------------------------------

    def instrument(self, function: FunctionType, force: bool = False) -> FunctionType:
        """Return the rewritten version of a function, or itself when out of scope."""
        code = function.__code__
        if RUNTIME in code.co_freevars:
            return function
        if code not in self.codes:
            usable = not code.co_flags & _COROUTINES
            wanted = force or self._in_scope(code.co_filename, function.__module__ or "")
            self.codes[code] = rewrite(function, self.registry) if usable and wanted else None
        new = self.codes[code]
        if new is None:
            return function
        cells = dict(zip(code.co_freevars, function.__closure__ or (), strict=True))
        cells[RUNTIME] = CellType(self)
        closure = tuple(cells[name] for name in new.co_freevars)
        result = FunctionType(
            new, function.__globals__, function.__name__, function.__defaults__, closure
        )
        result.__kwdefaults__ = function.__kwdefaults__
        result.__dict__.update(function.__dict__)
        return result

    def _in_scope(self, filename: str, module: str) -> bool:
        def listed(prefixes: tuple[str, ...]) -> bool:
            return any(module == p or module.startswith(p + ".") for p in prefixes)

        if listed(self.config.exclude) or module.partition(".")[0] == "whygone":
            return False
        if listed(self.config.include):
            return True
        if filename.startswith("<frozen"):
            return False
        path = str(Path(filename).resolve()).lower()
        return not path.startswith(_LIBRARIES) and "site-packages" not in path

    # -- recording -------------------------------------------------------------------

    def _tick(self) -> None:
        self.steps += 1
        if self.steps > self.max_steps:
            raise RunAborted("too many steps")
        if not self.steps & 1023 and time.monotonic() > self.deadline:
            raise RunAborted("out of time")

    def _event(
        self, kind: Kind, site: Site, level: int, reason: str, switchable: bool = True
    ) -> bool:
        """Record an event and tell whether it is switched in this execution."""
        self.counts[site.index] += 1
        key = (site.index, self.counts[site.index])
        blocker = Blocker(kind, site.file, site.line, site.function, site.text, reason, switchable)
        self.events.append(Event(key, level, switchable, blocker))
        return key in self.switches

    def _why(self, cond: Cond) -> list[str]:
        """List the values that made a condition true or false."""
        if cond.op == "not":
            return self._why(cond.parts[0])
        if cond.op in ("and", "or"):
            deciding = cond.op == "or"
            outcome = bool(self.values.get(cond.slot))
            if outcome is deciding:
                # One part settled it: the last one that was evaluated.
                for part in cond.parts:
                    if bool(self.values.get(part.slot)) is deciding:
                        return self._why(part)
            return [text for part in cond.parts for text in self._why(part)]
        if cond.call_site is not None and cond.call_site in self.reasons:
            return [f"{cond.text} gave {self._shown(cond.slot)}{self.reasons[cond.call_site]}"]
        found = [f"{text} = {self._shown(slot)}" for slot, text in cond.operands]
        return found or [f"{cond.text} = {self._shown(cond.slot)}"]

    def _shown(self, slot: int) -> str:
        return short(self.values.get(slot))

    def _explain(self, cond: Cond | None) -> str:
        return ", ".join(dict.fromkeys(self._why(cond))) if cond else ""

    # -- focus hooks -------------------------------------------------------------------

    def frame(self, *args: Any) -> int:
        """Focus of a function that starts."""
        self._tick()
        base = OPEN if self.pending is None else self.pending
        self.pending = None
        level = max(map(self.items.level, args), default=OTHER)
        if level < ITEM:
            level = max(base, HOLDER) if level == HOLDER and base else base
        if self.top is None:
            self.top = level
        return level

    def item(self, base: int, element: Any) -> int:
        """Focus of one turn of a ``for`` loop."""
        self._tick()
        level = self.items.element(element)
        if level or base < ITEM or self.items.is_peer(element):
            return level
        return ITEM

    def turn(self, base: int) -> int:
        """Focus at the start of one turn of a ``while`` loop."""
        self._tick()
        return ITEM if base == ITEM else OTHER

    def bind(self, focus: int, *values: Any) -> int:
        """Focus after an assignment made in a loop."""
        return focus if focus == ITEM else max(focus, *map(self.items.level, values))

    def emit(self, focus: int, value: Any) -> Any:
        """A value is added to a collection or yielded."""
        if focus == ITEM:
            self.items.emit(value)
        return value

    def keep(self, slot: int, focus: int, value: Any) -> Any:
        """A value used by a condition."""
        if focus:
            self.values[slot] = value
        return value

    # -- control flow ------------------------------------------------------------------

    def test(self, index: int, focus: int, value: Any) -> Any:
        """The outcome of a condition."""
        if not focus:
            return value
        site = self.registry.sites[index]
        truth = bool(value)
        why = self._explain(site.cond)
        self.decisions += 1
        self.last_decision = (self.decisions, site, why)
        if self._event(Kind.CONDITION, site, focus, f"was {truth}: {why}"):
            return not truth
        return value

    def leave(self, index: int, focus: int, *loops: Any) -> bool:
        """A ``break`` or ``return`` is about to leave loops: may it?"""
        site = self.registry.sites[index]
        for source, current in zip(loops[::2], loops[1::2], strict=True):
            if (index, id(source)) in self.ignored:
                # Returning is fine once the item is reached: it may be the answer.
                return site.text.startswith("return") and self.items.element(current) == ITEM
            position = self._ahead(source, current)
            if position is None:
                continue
            reason = f"left the loop before reaching the item (position {position + 1})"
            if site.guard is not None:
                values = self._explain(site.guard.cond)
                reason += f", because of `{site.guard.text}`: {values}"
            if self._event(Kind.EARLY_EXIT, site, HOLDER, reason):
                # From now on, this exit no longer exists for this loop.
                self.ignored.add((index, id(source)))
                return False
        return True

    def _ahead(self, source: Any, current: Any) -> int | None:
        """Position of the item in ``source`` if it comes after ``current``."""
        remembered = self.sources.get(id(source))
        candidates = remembered[1] if remembered else (source,)
        for container in candidates:
            if type(container) not in _CONTAINERS:
                continue
            passed = False
            for position, element in enumerate(container):
                if passed and self.items.element(element) >= HOLDER:
                    return position
                passed = passed or _same(element, current)
        return None

    def ret(self, index: int, focus: int, value: Any) -> Any:
        """A function returns a value."""
        site = self.registry.sites[index]
        if focus and (value is None or isinstance(value, bool)):
            if not site.constant:
                self.last_return = (value, f" (line {site.line}: {self._explain(site.cond)})")
            else:
                self.last_return = None
        self.returned = focus
        return value

    def caught(self, index: int, focus: int) -> None:
        """An ``except`` block starts."""
        error = sys.exc_info()[1]
        if focus < HOLDER or error is None:
            return
        line = error.__traceback__.tb_lineno if error.__traceback__ else 0
        reason = f"line {line} raised {type(error).__name__}: {short(str(error))}"
        self._event(Kind.EXCEPTION, self.registry.sites[index], focus, reason, False)

    def chose(self, index: int, focus: int) -> None:
        """A ``case`` block starts."""
        if focus >= HOLDER:
            site = self.registry.sites[index]
            self._event(Kind.CONDITION, site, focus, "the item went to this case", False)

    # -- operations on containers ------------------------------------------------------

    make_slice = staticmethod(slice)

    def cut(self, index: int, focus: int, value: Any, part: slice) -> Any:
        """``value[a:b]``"""
        result = value[part]
        if not focus or type(value) not in (list, tuple):
            return result
        found = self.items.find_in(value)
        if found is None or self.items.find_in(result) is not None:
            return result
        reason = f"the item was at position {found[0] + 1} of {len(value)}, outside the slice"
        if self._event(Kind.SLICE, self.registry.sites[index], focus, reason):
            return result + type(value)([found[1]])
        return result

    def pick(self, index: int, focus: int, container: Any, key: Any) -> Any:
        """``container[key]``, outside any loop."""
        result = container[key]
        if not focus or type(container) not in (list, tuple, *_DICTS):
            return result
        if self.items.element(result) >= HOLDER or self._holds(result):
            return result
        values = container.values() if type(container) in _DICTS else container
        for place, element in enumerate(values):
            if self.items.element(element) >= HOLDER or self._holds(element):
                where = list(container)[place] if type(container) in _DICTS else place
                reason = f"took element {short(key)}, the item is in element {short(where)}"
                if self._event(Kind.CALL, self.registry.sites[index], focus, reason):
                    return element
                return result
        return result

    def _holds(self, value: Any) -> bool:
        return type(value) in _CONTAINERS and self.items.find_in(value) is not None

    def intersection(self, index: int, focus: int, left: Any, right: Any) -> Any:
        """``left & right``"""
        return self._compare(index, focus, "&", left & right, left, right)

    def difference(self, index: int, focus: int, left: Any, right: Any) -> Any:
        """``left - right``"""
        return self._compare(index, focus, "-", left - right, left, right)

    def _compare(self, index: int, focus: int, sign: str, result: Any, *sides: Any) -> Any:
        if not focus or type(result) not in _SETS:
            return result
        return self._check(index, focus, f"`{sign}`", sides, result)

    def _check(
        self, index: int, focus: int, name: str, inputs: tuple[Any, ...], result: Any
    ) -> Any:
        """Did an operation we cannot look into lose the item?"""
        for container in inputs:
            if type(container) not in _CONTAINERS or container is result:
                continue
            found = self.items.find_in(container)
            if found is None:
                continue
            if self.items.find_in(result) is not None:
                return result
            reason = f"the item was given to {name}, but is not in what it returned"
            element = found[1]
            kind = type(result)
            switchable = kind in _LISTS and (kind not in _SETS or _hashable(element))
            site = self.registry.sites[index]
            if self._event(Kind.CALL, site, focus, reason, switchable):
                if kind in _SETS:
                    return result | {element}
                return kind([*result, element])
            return result
        return result

    def store(self, index: int, focus: int, value: Any, container: Any, key: Any) -> None:
        """``container[key] = value``"""
        if type(container) in _DICTS and key in container:
            old = container[key]
            if self._replaces(index, old, value, key):
                return
        if focus == ITEM and not isinstance(value, int | float):
            self.items.emit(value)
        container[key] = value

    def _replaces(self, index: int, old: Any, new: Any, key: Any) -> bool:
        if old is new or self.items.level(old) < ITEM or self.items.level(new) == ITEM:
            return False
        reason = f"replaced by {short(new)}, stored under the same key {short(key)}"
        return self._event(Kind.OVERWRITE, self.registry.sites[index], ITEM, reason)

    def dictcomp(self, index: int, entries: Iterable[tuple[int, Any, Any]]) -> dict[Any, Any]:
        """``{key: value for ...}``"""
        result: dict[Any, Any] = {}
        for focus, key, value in entries:
            if key in result and self._replaces(index, result[key], value, key):
                continue
            self.emit(focus, key)
            self.emit(focus, value)
            result[key] = value
        return result

    def delete(self, index: int, focus: int, container: Any, key: Any) -> None:
        """``del container[key]``"""
        if type(container) in (*_DICTS, list):
            value = container[key]
            if self.items.level(value) == ITEM:
                reason = f"deleted from the {type(container).__name__} at {short(key)}"
                if self._event(Kind.REMOVAL, self.registry.sites[index], ITEM, reason):
                    return
        del container[key]

    # -- calls -------------------------------------------------------------------------

    def call(self, index: int, focus: int, function: Any, /, *args: Any, **kwargs: Any) -> Any:
        """Any call made by a rewritten function."""
        kind = type(function)
        if kind is _lru_cache_wrapper:
            function = function.__wrapped__  # A cached answer would hide the work.
            kind = type(function)
        if kind is partial:
            merged = {**function.keywords, **kwargs}
            return self.call(index, focus, function.func, *function.args, *args, **merged)
        if kind is MethodType and type(function.__func__) is FunctionType:
            plain = self.instrument(function.__func__)
            if RUNTIME in plain.__code__.co_freevars:
                return self._enter(index, focus, plain, (function.__self__, *args), kwargs)
        elif kind is FunctionType:
            plain = self.instrument(function)
            if RUNTIME in plain.__code__.co_freevars:
                return self._enter(index, focus, plain, args, kwargs)
        if function is filter and len(args) == 2 and not kwargs:
            return self._filter(index, focus, *args)
        if function is map and args and not kwargs:
            return self._map(index, focus, *args)
        if focus and function is next and args and type(args[0]) is GeneratorType:
            return self._next(index, focus, *args)
        if focus and kind is BuiltinMethodType:
            name = function.__name__
            if name in _REMOVING and args and self._removed(index, function, args[0]):
                return None
            if focus == ITEM and name in _ADDING:
                added = args[-1:]
                if name == "extend" and type(args[0]) in _LISTS:
                    added = tuple(args[0])
                for value in added:
                    self.items.emit(value)
        result = function(*args, **kwargs)
        return self._returned(index, focus, function, args, kwargs, result) if focus else result

    def _enter(
        self, index: int, focus: int, function: Any, args: tuple[Any, ...], kwargs: Any
    ) -> Any:
        """Call Python code, and remember why it answered yes or no."""
        self.pending = focus
        self.last_return = None
        before = self.decisions
        try:
            result = function(*args, **kwargs)
        finally:
            self.pending = None
        if focus and (result is None or isinstance(result, bool)):
            reason = ""
            if self.last_return is not None and self.last_return[0] is result:
                reason = self.last_return[1]
            elif self.last_decision is not None and self.last_decision[0] > before:
                _, site, why = self.last_decision
                reason = f" (line {site.line}: `{site.text}`, {why})"
            if reason:
                self.reasons[index] = reason
            else:
                self.reasons.pop(index, None)
        return result

    def _returned(
        self, index: int, focus: int, function: Any, args: Any, kwargs: Any, result: Any
    ) -> Any:
        kind = type(result)
        if kind in _LAZY:
            if kind in (zip, islice):
                result = self._watch(index, focus, args, result)
            self.sources[id(result)] = (result, args)
            return result
        if kind in _CONTAINERS:
            owner = getattr(function, "__self__", None)
            inputs = (owner, *args, *kwargs.values())
            name = getattr(function, "__name__", "the call")
            return self._check(index, focus, f"{name}()", inputs, result)
        if function in _PICKING and len(args) == 1 and type(args[0]) in _CONTAINERS:
            found = self.items.find_in(args[0])
            if found is not None and self.items.level(result) < HOLDER:
                reason = f"{function.__name__}() picked {short(result)} instead"
                if self._event(Kind.CALL, self.registry.sites[index], focus, reason):
                    return found[1]
        return result

    def _next(self, index: int, focus: int, values: Any, *default: Any) -> Any:
        """``next(x for x in ...)`` stops at the first answer, maybe before the item."""
        result = next(values, *default)
        if self.items.element(result) >= HOLDER or values.gi_frame is None:
            return result
        hidden = values.gi_frame.f_locals
        source = hidden.get(".0")
        if type(source) in _ITERATORS:
            source = source.__reduce__()[1][0]
        current = next((v for k, v in hidden.items() if k.startswith("_wg_x")), None)
        position = self._ahead(source, current)
        if position is None:
            return result
        reason = f"next() stopped at {short(result)}, before the item (position {position + 1})"
        if self._event(Kind.EARLY_EXIT, self.registry.sites[index], focus, reason):
            for value in values:
                if self.items.element(value) == ITEM:
                    return value
        return result

    def _removed(self, index: int, function: Any, value: Any) -> bool:
        owner = function.__self__
        if type(owner) not in _LISTS or self.items.level(value) < ITEM or value not in owner:
            return False
        reason = f"taken out of the {type(owner).__name__} by {function.__name__}()"
        return self._event(Kind.REMOVAL, self.registry.sites[index], ITEM, reason)

    def _filter(self, index: int, focus: int, test: Any, values: Any) -> Iterator[Any]:
        site = self.registry.sites[index]
        for value in values:
            level = self.item(focus, value)
            answer = value if test is None else self.call(index, level, test, value)
            if level:
                name = getattr(test, "__name__", "the value")
                name = "the test" if name == "<lambda>" else name
                reason = f"{name} gave {short(answer)}{self.reasons.get(index, '')}"
                if self._event(Kind.CONDITION, site, level, reason):
                    answer = not answer
            if answer:
                yield value

    def _map(self, index: int, focus: int, function: Any, *sources: Any) -> Iterator[Any]:
        for values in zip(*sources, strict=False):
            level = max(self.item(focus, value) for value in values)
            yield self.emit(level, self.call(index, level, function, *values))

    def _watch(self, index: int, focus: int, inputs: Any, values: Any) -> Iterator[Any]:
        """Follow ``zip`` and ``islice``, which stop without a word."""
        reached = False
        for value in values:
            reached = reached or self.items.element(value) >= HOLDER
            yield value
        if reached:
            return
        direct = type(values) is islice
        remembered = self.sources.get(id(inputs[0])) if inputs and direct else None
        if remembered is not None:
            direct = type(inputs[0]) in (chain, *_ITERATORS)
            inputs = remembered[1]
        for container in inputs:
            if type(container) not in _CONTAINERS:
                continue
            found = self.items.find_in(container)
            if found is not None:
                reason = f"stopped before the item (position {found[0] + 1} of {len(container)})"
                site = self.registry.sites[index]
                if self._event(Kind.CALL, site, focus, reason, direct):
                    yield found[1]
                return


def _same(element: Any, current: Any) -> bool:
    """Is ``current`` this element, possibly wrapped as (index, element)?"""
    if element is current:
        return True
    if type(current) is not tuple:
        return False
    if type(element) is tuple and len(element) == len(current):
        return all(a is b for a, b in zip(element, current, strict=True))
    return any(element is member for member in current)


def _hashable(value: Any) -> bool:
    try:
        hash(value)
    except TypeError:
        return False
    return True
