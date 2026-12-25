"""Rewritten code must compute exactly what the original computes.

The rewriting is applied to real modules of the standard library, then the outputs
are compared with those of the untouched functions.
"""

import base64
import colorsys
import csv
import difflib
import fnmatch
import graphlib
import heapq
import io
import json.decoder
import json.encoder
import shlex
import statistics
import string
import textwrap
import tokenize

import pytest

from whygone import Config
from whygone._runtime import ITEM, Items, Runtime

TEXT = "The quick brown fox, it's said, jumps over the lazy dog. " * 6
MODULES = (
    "difflib textwrap json statistics shlex fnmatch csv graphlib base64 heapq string "
    "tokenize colorsys re fractions"
)


def diff(a, b):
    return list(difflib.unified_diff(a.split(), b.split(), lineterm=""))


def order(graph):
    return list(graphlib.TopologicalSorter(graph).static_order())


def tokens(source):
    return [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline)]


CASES = {
    "diff": (diff, TEXT, TEXT.replace("fox", "cat").replace("lazy ", "")),
    "close": (difflib.get_close_matches, "appel", ["ape", "apple", "peach", "puppy"]),
    "ndiff": (lambda a, b: list(difflib.ndiff(a, b)), ["one\n", "two\n"], ["ore\n", "tree\n"]),
    "wrap": (textwrap.wrap, TEXT, 31),
    "dedent": (textwrap.dedent, "   a\n     b\n   c"),
    "shorten": (textwrap.shorten, TEXT, 40),
    "decode": (json.decoder.py_scanstring, r'a\n\u00e9\ud83d\ude00b" tail', 0),
    "encode": (json.encoder.py_encode_basestring_ascii, "é\n\U0001f600"),
    "dump": (lambda v: json.dumps(v, indent=2, sort_keys=True), {"b": [1, None, {"c": 2.5}]}),
    "stats": (lambda v: (statistics.median(v), statistics.stdev(v), statistics.mode(v)), [3, 1, 3]),
    "quantiles": (statistics.quantiles, [1, 5, 2, 8, 9, 3]),
    "shlex": (shlex.split, "run 'a b' --x=\"c d\" e\\ f"),
    "fnmatch": (fnmatch.filter, ["a.py", "b.txt", "c.py"], "*.py"),
    "csv": (lambda t: list(csv.DictReader(io.StringIO(t))), "a,b\n1,2\n3,4\n"),
    "graph": (order, {"d": {"b", "c"}, "b": {"a"}, "c": {"b"}}),
    "base85": (lambda b: base64.b85decode(base64.b85encode(b)), b"hello world"),
    "merge": (lambda a, b: list(heapq.merge(a, b, reverse=True)), [9, 5, 1], [8, 5, 2]),
    "template": (lambda t: string.Template(t).substitute(x=1), "$x and ${x} $$"),
    "tokenize": (tokens, "def f(x):\n    return [x, 1.5]\n"),
    "color": (colorsys.rgb_to_hls, 0.2, 0.4, 0.6),
}


@pytest.mark.parametrize("focus_on", [None, "a", 5])
@pytest.mark.parametrize("name", CASES)
def test_standard_library(name, focus_on):
    function, *args = CASES[name]
    runtime = Runtime(Config(include=tuple(MODULES.split())))
    runtime.start(Items((focus_on,), None), frozenset())
    rewritten = runtime.instrument(function, force=True)
    assert rewritten is not function
    assert rewritten(*args) == function(*args)
    assert sum(code is not None for code in runtime.codes.values()) >= 1


def tricky(items, *, start=0, **options):
    total, log = start, []

    def bump(by=1):
        nonlocal total
        total += by
        return total

    for i, (key, value) in enumerate(items.items()):
        try:
            if value is None:
                raise KeyError(key)
            if i > 5:
                break
        except KeyError as error:
            log.append(("error", str(error)))
            continue
        else:
            log += [bump(value)]
        finally:
            log.append(i)
    else:
        log.append("done")
    n = 0
    while (n := n + 1) < 4:
        if n == 2:
            continue
        log.append(n)
    else:
        log.append("over")
    match options:
        case {"mode": str(mode)} if mode:
            log.append(mode)
        case _:
            log.append("none")
    a = b = [x * y for x in range(3) if x for y in range(x + 1) if y % 2 == 0]
    first, *rest = a
    table = {k: v for k, v in zip("aab", range(3), strict=True)}
    del table["b"]
    b[0:1] = [7]
    log.append((0 < len(rest) <= 3 and not table.get("z")) or "never")
    log.append((lambda p, *q, r=2: (p, q, r) if p else q)(1, 5))
    return total, log, a, first, rest, table, sorted({c for c in "hello"}), 7 & 3, 7 - 3


@pytest.mark.parametrize("focus_on", [None, 2, "a", 1])
def test_syntax(focus_on):
    items = {"a": 1, "b": None, "c": 2}
    runtime = Runtime(Config())
    runtime.start(Items((focus_on,), None), frozenset())
    rewritten = runtime.instrument(tricky)
    assert rewritten(items, start=3, mode="x") == tricky(items, start=3, mode="x")
    assert rewritten({str(i): i for i in range(9)}) == tricky({str(i): i for i in range(9)})


def test_levels():
    items = Items(("x",), None)
    box = {"k": ["x"]}
    items.locate([box])
    assert items.level("x") == ITEM
    assert items.element((0, "x")) == ITEM
    assert 0 < items.level(box["k"]) < ITEM
