"""Rewriting a function so that it reports its decisions to a ``Runtime``.

The rewritten function computes the same thing as the original. Hooks are added
around the places where an item can get lost: conditions, early exits, slices,
calls, dictionary writes, removals and exception handlers.

Each function keeps a local variable, ``_wg_f``, holding its *focus*: how much the
code being executed concerns the wanted item (see ``_runtime``).
"""

from __future__ import annotations

import ast
import linecache
from collections.abc import Iterator
from dataclasses import dataclass, field
from types import CodeType, FunctionType
from typing import Any

RUNTIME = "__wg__"
FOCUS = "_wg_f"

# Calls that look at the frame of their caller: they must stay direct.
_FRAME_CALLS = {"super", "locals", "globals", "vars", "dir", "eval", "exec", "breakpoint"}
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


@dataclass(slots=True)
class Cond:
    """Shape of a condition, used to tell which part of it decided."""

    op: str  # "and", "or", "not", "leaf"
    slot: int
    text: str
    parts: list[Cond] = field(default_factory=list)
    operands: list[tuple[int, str]] = field(default_factory=list)
    call_site: int | None = None


@dataclass(slots=True)
class Site:
    """A hooked place in the source code."""

    index: int
    file: str
    line: int
    function: str
    text: str
    cond: Cond | None = None
    guard: Site | None = None
    constant: bool = False


@dataclass(slots=True)
class Registry:
    """Sites and value slots shared by all the functions of an investigation."""

    sites: list[Site] = field(default_factory=list)
    slots: int = 0

    def slot(self) -> int:
        self.slots += 1
        return self.slots


def find_node(code: CodeType, module_globals: dict[str, Any]) -> tuple[ast.AST, str | None] | None:
    """Locate the syntax tree of ``code`` and the class it was written in."""
    lines = linecache.getlines(code.co_filename, module_globals)
    try:
        tree = ast.parse("".join(lines))
    except (SyntaxError, ValueError):
        return None
    found = [
        (node, owner)
        for node, owner in _walk(tree, None)
        if _starts_at(node) == code.co_firstlineno and _name(node) == code.co_name
    ]
    if len(found) > 1:
        found = [pair for pair in found if _covers(pair[0], code)]
    return found[0] if len(found) == 1 else None


def _walk(node: ast.AST, owner: str | None) -> Iterator[tuple[ast.AST, str | None]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, _FUNCTIONS):
            yield child, owner
        yield from _walk(child, child.name if isinstance(child, ast.ClassDef) else owner)


def _starts_at(node: Any) -> int:
    decorators = getattr(node, "decorator_list", [])
    first: int = min([node.lineno, *(d.lineno for d in decorators)])
    return first


def _name(node: Any) -> str:
    return "<lambda>" if isinstance(node, ast.Lambda) else node.name


def _covers(node: Any, code: CodeType) -> bool:
    """Tell apart several lambdas written on one line."""
    if not isinstance(node, ast.Lambda):
        return False
    body = node.body
    spans = [p for p in code.co_positions() if p[2] is not None and p[2] != p[3]]
    start = min(((p[0], p[2]) for p in spans), default=None)
    end = max(((p[1], p[3]) for p in spans), default=None)
    return start == (body.lineno, body.col_offset) and end == (
        body.end_lineno,
        body.end_col_offset,
    )


def rewrite(function: FunctionType, registry: Registry) -> CodeType | None:
    """Return the instrumented code of ``function``, or None if it has no usable source."""
    code = function.__code__
    located = find_node(code, function.__globals__)
    if located is None:
        return None
    node, owner = located
    if owner is not None:
        node = _Mangler(owner).visit(node)
    writer = _Rewriter(registry, code.co_filename, function.__qualname__)
    if isinstance(node, ast.Lambda):
        arguments = node.args
        built: ast.expr = writer.visit(node)
        body: list[ast.stmt] = [ast.Return(built)]
    else:
        assert isinstance(node, ast.FunctionDef)
        node.decorator_list = []
        arguments = node.args
        # Under its own name, it would hide the global a recursive call refers to.
        node.name = "_wg_function"
        body = [writer.function(node), ast.Return(_load(node.name))]
    # Defaults are taken from the original function: do not evaluate them again.
    arguments.defaults = [ast.Constant(None) for _ in arguments.defaults]
    arguments.kw_defaults = [d and ast.Constant(None) for d in arguments.kw_defaults]
    outer = ast.parse("def factory(): pass").body[0]
    assert isinstance(outer, ast.FunctionDef)
    outer.args.args = [ast.arg(name) for name in (RUNTIME, *code.co_freevars)]
    outer.body = body
    module = ast.fix_missing_locations(ast.Module([outer], []))
    space: dict[str, Any] = {}
    exec(compile(module, code.co_filename, "exec", dont_inherit=True), space)
    result: CodeType = space["factory"](*[None] * len(outer.args.args)).__code__
    return result.replace(co_name=code.co_name, co_qualname=code.co_qualname)


class _Mangler(ast.NodeTransformer):
    """Apply the renaming of ``__private`` names, normally done inside a class."""

    def __init__(self, owner: str) -> None:
        self.prefix = "_" + owner.lstrip("_") if owner.strip("_") else ""

    def _mangle(self, name: str) -> str:
        private = name.startswith("__") and not name.endswith("__")
        return self.prefix + name if private and self.prefix else name

    def visit_Name(self, node: ast.Name) -> ast.AST:
        node.id = self._mangle(node.id)
        return node

    def visit_arg(self, node: ast.arg) -> ast.AST:
        node.arg = self._mangle(node.arg)
        return node

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        self.generic_visit(node)
        node.attr = self._mangle(node.attr)
        return node


def _load(name: str) -> ast.Name:
    return ast.Name(name, ast.Load())


def _assign(name: str, value: ast.expr) -> ast.Assign:
    return ast.Assign([ast.Name(name, ast.Store())], value)


def _hook(name: str, *args: ast.expr | int) -> ast.Call:
    return ast.Call(
        ast.Attribute(_load(RUNTIME), name, ast.Load()),
        [ast.Constant(a) if isinstance(a, int) else a for a in args],
        [],
    )


def _parameters(args: ast.arguments) -> list[ast.expr]:
    named = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    return [_load(a.arg) for a in named]


def _leaves_loop(statements: list[ast.stmt]) -> bool:
    """Does this branch contain a ``break`` or ``return`` of its own?"""
    return any(isinstance(s, ast.Break | ast.Return) for s in statements)


class _Rewriter(ast.NodeTransformer):
    def __init__(self, registry: Registry, file: str, function: str) -> None:
        self.registry = registry
        self.file = file
        self.function_name = function
        self.focus = FOCUS
        self.temporaries = 0
        # Enclosing loops: names of (source, current element), or None for ``while``.
        self.loops: list[tuple[str, str] | None] = []
        self.guard: Site | None = None

    # -- helpers ---------------------------------------------------------------

    def site(self, node: Any, text: str | None = None, **extra: Any) -> Site:
        sites = self.registry.sites
        shown = " ".join((text or ast.unparse(node)).split())
        site = Site(len(sites), self.file, node.lineno, self.function_name, shown, **extra)
        sites.append(site)
        return site

    def temporary(self, prefix: str) -> str:
        self.temporaries += 1
        return f"_wg_{prefix}{self.temporaries}"

    def block(self, statements: list[ast.stmt]) -> list[ast.stmt]:
        result: list[ast.stmt] = []
        for statement in statements:
            new = self.visit(statement)
            result.extend(new if isinstance(new, list) else [new])
        return result

    # -- functions ---------------------------------------------------------------

    def function(self, node: ast.FunctionDef) -> ast.FunctionDef:
        """Rewrite a function body; annotations are dropped, as nothing reads them."""
        saved = self.loops, self.focus, self.guard
        self.loops, self.focus, self.guard = [], FOCUS, None
        entry = _assign(FOCUS, _hook("frame", *_parameters(node.args)))
        node.body = [entry, *self.block(node.body)]
        self.loops, self.focus, self.guard = saved
        node.returns = None
        every = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        for argument in [*every, node.args.vararg, node.args.kwarg]:
            if argument is not None:
                argument.annotation = None
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self.function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        return node

    def visit_Lambda(self, node: ast.Lambda) -> ast.AST:
        if any(isinstance(n, ast.Yield | ast.YieldFrom) for n in ast.walk(node.body)):
            return node
        saved, self.focus = self.focus, FOCUS
        site = self.site(node.body)
        body, site.cond = self.condition(node.body)
        self.focus = saved
        # (lambda _wg_f: body)(frame(...)): a lambda cannot assign its focus.
        inner = ast.Lambda(
            ast.arguments([], [ast.arg(FOCUS)], None, [], [], None, []),
            _hook("ret", site.index, _load(FOCUS), body),
        )
        node.body = ast.Call(inner, [_hook("frame", *_parameters(node.args))], [])
        return node

    def visit_Return(self, node: ast.Return) -> Any:
        guard = self._exit_guard(node)
        if node.value is not None:
            site = self.site(node, constant=isinstance(node.value, ast.Constant))
            value, site.cond = self.condition(node.value)
            node.value = _hook("ret", site.index, _load(self.focus), value)
        if guard is None:
            return node
        return ast.If(guard, [node], [])

    def visit_Yield(self, node: ast.Yield) -> ast.AST:
        if node.value is not None:
            node.value = _hook("emit", _load(self.focus), self.visit(node.value))
        return node

    # -- loops -------------------------------------------------------------------

    def _exit_guard(self, node: ast.stmt) -> ast.expr | None:
        """Ask the runtime before leaving loops that may not have reached the item."""
        loops = self.loops[-1:] if isinstance(node, ast.Break) else self.loops
        names = [_load(name) for loop in loops if loop for name in loop]
        if not names:
            return None
        site = self.site(node, guard=self.guard)
        return _hook("leave", site.index, _load(self.focus), *names)

    def visit_Break(self, node: ast.Break) -> ast.AST:
        guard = self._exit_guard(node)
        return node if guard is None else ast.If(guard, [node], [])

    def visit_For(self, node: ast.For) -> list[ast.stmt]:
        source, element, before = (self.temporary(p) for p in "sxb")
        iterable = self.visit(node.iter)
        target = node.target
        outer = self.focus
        self.loops.append((source, element))
        body = self.block(node.body)
        self.loops.pop()
        restore = _assign(outer, _load(before))
        node.iter = _load(source)
        node.target = ast.Name(element, ast.Store())
        node.body = [
            _assign(outer, _hook("item", _load(before), _load(element))),
            ast.copy_location(ast.Assign([target], _load(element)), target),
            *body,
        ]
        if node.orelse:
            node.orelse = [restore, *self.block(node.orelse)]
        return [
            ast.copy_location(_assign(source, iterable), node),
            _assign(before, _load(outer)),
            node,
            restore,
        ]

    def visit_While(self, node: ast.While) -> list[ast.stmt]:
        before = self.temporary("b")
        node.test = self.visit(node.test)
        self.loops.append(None)
        body = self.block(node.body)
        self.loops.pop()
        node.body = [_assign(self.focus, _hook("turn", _load(before))), *body]
        restore = _assign(self.focus, _load(before))
        if node.orelse:
            node.orelse = [restore, *self.block(node.orelse)]
        return [_assign(before, _load(self.focus)), node, restore]

    def _generators(self, generators: list[ast.comprehension]) -> list[ast.comprehension]:
        result: list[ast.comprehension] = []
        for generator in generators:
            element, focus = self.temporary("x"), self.temporary("g")
            iterable = self.visit(generator.iter)
            level = _hook("item", _load(self.focus), _load(element))
            self.focus = focus
            result += [
                ast.comprehension(ast.Name(element, ast.Store()), iterable, [], 0),
                _once(ast.Name(focus, ast.Store()), level),
                _once(generator.target, _load(element)),
            ]
            result[-1].ifs = [self.test(test, None) for test in generator.ifs]
        return result

    def _comprehension(self, node: Any) -> ast.AST:
        if any(g.is_async for g in node.generators):
            return node  # type: ignore[no-any-return]
        saved = self.focus
        node.generators = self._generators(node.generators)
        node.elt = _hook("emit", _load(self.focus), self.visit(node.elt))
        self.focus = saved
        return node  # type: ignore[no-any-return]

    visit_ListComp = _comprehension
    visit_SetComp = _comprehension
    visit_GeneratorExp = _comprehension

    def visit_DictComp(self, node: ast.DictComp) -> ast.AST:
        if any(g.is_async for g in node.generators):
            return node
        site = self.site(node)
        saved = self.focus
        generators = self._generators(node.generators)
        entry = ast.Tuple(
            [_load(self.focus), self.visit(node.key), self.visit(node.value)], ast.Load()
        )
        self.focus = saved
        return _hook("dictcomp", site.index, ast.GeneratorExp(entry, generators))

    # -- conditions --------------------------------------------------------------

    def keep(self, slot: int, value: ast.expr) -> ast.expr:
        """Remember a value so that the condition can be explained."""
        # A condition guarding an exit is always remembered: it stops *other* items.
        focus = ast.Constant(1) if self.guard is not None else _load(self.focus)
        return _hook("keep", slot, focus, value)

    def condition(self, node: ast.expr) -> tuple[ast.expr, Cond]:
        """Rewrite a condition, keeping the values it is made of."""
        cond = Cond("leaf", self.registry.slot(), ast.unparse(node))
        if isinstance(node, ast.BoolOp):
            cond.op = "and" if isinstance(node.op, ast.And) else "or"
            pairs = [self.condition(value) for value in node.values]
            node.values = [pair[0] for pair in pairs]
            cond.parts = [pair[1] for pair in pairs]
            return self.keep(cond.slot, node), cond
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            cond.op = "not"
            node.operand, part = self.condition(node.operand)
            cond.parts = [part]
            return self.keep(cond.slot, node), cond
        if isinstance(node, ast.Compare):
            node.left = self.operand(node.left, cond)
            node.comparators = [self.operand(c, cond) for c in node.comparators]
            return self.keep(cond.slot, node), cond
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                text = ast.unparse(node.func.value)
                if text != "self":
                    slot = self.registry.slot()
                    cond.operands.append((slot, text))
                    node.func.value = self.keep(slot, self.visit(node.func.value))
                    return self.keep(cond.slot, self.call(node, cond, visited=True)), cond
            return self.keep(cond.slot, self.call(node, cond)), cond
        return self.keep(cond.slot, self.visit(node)), cond

    def operand(self, node: ast.expr, cond: Cond) -> ast.expr:
        if isinstance(node, ast.Constant):
            return node
        slot = self.registry.slot()
        cond.operands.append((slot, ast.unparse(node)))
        return self.keep(slot, self.visit(node))

    def test(self, node: ast.expr, guard_of: Site | None, text: str | None = None) -> ast.expr:
        site = guard_of or self.site(node, text or f"if {ast.unparse(node)}")
        value, site.cond = self.condition(node)
        return _hook("test", site.index, _load(self.focus), value)

    def visit_If(self, node: ast.If) -> ast.AST:
        site = self.site(node.test, f"if {ast.unparse(node.test)}")
        exits = any(self.loops) and (_leaves_loop(node.body) or _leaves_loop(node.orelse))
        saved = self.guard
        self.guard = site if exits else None
        node.test = self.test(node.test, site)
        node.body = self.block(node.body)
        node.orelse = self.block(node.orelse)
        self.guard = saved
        return node

    def visit_Match(self, node: ast.Match) -> ast.AST:
        node.subject = self.visit(node.subject)
        for case in node.cases:
            pattern = ast.unparse(case.pattern)
            site = self.site(case.pattern, f"case {pattern}")
            if case.guard is not None:
                case.guard = self.test(case.guard, None)
            case.body = [
                ast.Expr(_hook("chose", site.index, _load(self.focus))),
                *self.block(case.body),
            ]
        return node

    def visit_IfExp(self, node: ast.IfExp) -> ast.AST:
        node.test = self.test(node.test, None, ast.unparse(node))
        node.body = self.visit(node.body)
        node.orelse = self.visit(node.orelse)
        return node

    # -- operations that can lose an item ----------------------------------------

    def call(self, node: ast.Call, cond: Cond | None = None, visited: bool = False) -> ast.expr:
        direct = isinstance(node.func, ast.Name) and node.func.id in _FRAME_CALLS
        site = self.site(node)
        if cond is not None:
            cond.call_site = site.index
        function = node.func if visited else self.visit(node.func)
        args = [self.visit(a) for a in node.args]
        keywords = [ast.keyword(k.arg, self.visit(k.value)) for k in node.keywords]
        if direct:
            return ast.copy_location(ast.Call(function, args, keywords), node)
        call = _hook("call", site.index, _load(self.focus), function, *args)
        call.keywords = keywords
        return ast.copy_location(call, node)

    def visit_Call(self, node: ast.Call) -> ast.AST:
        return self.call(node)

    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
        if not isinstance(node.ctx, ast.Load):
            return self.generic_visit(node)
        if not isinstance(node.slice, ast.Slice):
            if self.loops or isinstance(node.slice, ast.Constant | ast.Tuple):
                return self.generic_visit(node)
            site = self.site(node)
            value, key = self.visit(node.value), self.visit(node.slice)
            return _hook("pick", site.index, _load(self.focus), value, key)
        site = self.site(node)
        part = node.slice
        bounds = [b and self.visit(b) for b in (part.lower, part.upper, part.step)]
        value = self.visit(node.value)
        cut = ast.Call(
            ast.Attribute(_load(RUNTIME), "make_slice", ast.Load()),
            [b or ast.Constant(None) for b in bounds],
            [],
        )
        return _hook("cut", site.index, _load(self.focus), value, cut)

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        if not isinstance(node.op, ast.BitAnd | ast.Sub):
            return self.generic_visit(node)
        site = self.site(node)
        name = "difference" if isinstance(node.op, ast.Sub) else "intersection"
        left, right = self.visit(node.left), self.visit(node.right)
        return _hook(name, site.index, _load(self.focus), left, right)

    def visit_Assign(self, node: ast.Assign) -> Any:
        target = node.targets[0]
        single = len(node.targets) == 1
        if single and isinstance(target, ast.Subscript) and not isinstance(target.slice, ast.Slice):
            site = self.site(node)
            # Same order of evaluation as an assignment: value, container, key.
            parts = [self.visit(e) for e in (node.value, target.value, target.slice)]
            call = _hook("store", site.index, _load(self.focus), *parts)
            return ast.copy_location(ast.Expr(call), node)
        self.generic_visit(node)
        names = [n for n in ast.walk(target) if isinstance(n, ast.Name)]
        if not self.loops or not single or not isinstance(target, ast.Name | ast.Tuple):
            return node
        # In a loop, picking the item up (``user = by_id[key]``) puts it in focus.
        stored = [_load(n.id) for n in names if isinstance(n.ctx, ast.Store)]
        return [node, _assign(self.focus, _hook("bind", _load(self.focus), *stored))]

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node.op, ast.Add) and isinstance(node.value, ast.List):
            node.value.elts = [
                e if isinstance(e, ast.Starred) else _hook("emit", _load(self.focus), e)
                for e in node.value.elts
            ]
        return node

    def visit_Delete(self, node: ast.Delete) -> ast.AST:
        target = node.targets[0]
        if len(node.targets) > 1 or not isinstance(target, ast.Subscript):
            return self.generic_visit(node)
        if isinstance(target.slice, ast.Slice):
            return self.generic_visit(node)
        site = self.site(node)
        parts = [self.visit(target.value), self.visit(target.slice)]
        call = _hook("delete", site.index, _load(self.focus), *parts)
        return ast.copy_location(ast.Expr(call), node)

    def visit_Try(self, node: ast.Try) -> Any:
        before = self.temporary("b")
        node.body = self.block(node.body)
        for handler in node.handlers:
            caught = ast.unparse(handler.type) if handler.type else ""
            site = self.site(handler, f"except {caught}".strip())
            hook = ast.Expr(_hook("caught", site.index, _load(self.focus)))
            handler.body = [hook, *self.block(handler.body)]
        node.orelse = self.block(node.orelse)
        node.finalbody = self.block(node.finalbody)
        if self.loops:
            return node
        # An exception can leave a loop in the middle: forget the focus it had.
        return [_assign(before, _load(self.focus)), node, _assign(self.focus, _load(before))]


def _once(target: ast.expr, value: ast.expr) -> ast.comprehension:
    """``for target in (value,)``: an assignment inside a comprehension."""
    return ast.comprehension(target, ast.Tuple([value], ast.Load()), [], 0)
