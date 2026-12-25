"""Cost of a question, compared with one normal call. Run: python benchmarks/bench.py"""

import time
from dataclasses import dataclass

import whygone


@dataclass
class Row:
    id: int
    price: float
    active: bool


def one_filter(rows):
    return [r.id for r in rows if r.active and r.price > 10]


def four_stages(rows):
    rows = [r for r in rows if r.active]
    rows = [r for r in rows if r.price > 10]
    rows = sorted(rows, key=lambda r: r.price)
    return [r.id for r in rows[:50]]


def best(function, repeat=3):
    times = []
    for _ in range(repeat):
        start = time.perf_counter()
        function()
        times.append(time.perf_counter() - start)
    return min(times)


print(
    f"{'function':<12} {'rows':>7} {'normal call':>12} {'question':>10} {'runs':>5} {'causes':>7}"
)
for function in (one_filter, four_stages):
    for size in (100, 1_000, 10_000, 100_000):
        rows = [Row(i, 20 + i % 7, True) for i in range(size)]
        rows[size // 2] = Row(size // 2, 5, False)
        wanted = whygone.match(id=size // 2)
        normal = best(lambda f=function, r=rows: f(r))
        question = best(lambda f=function, r=rows, w=wanted: whygone.why_missing(w, f, r), 1)
        report = whygone.why_missing(wanted, function, rows)
        print(
            f"{function.__name__:<12} {size:>7} {normal * 1000:>9.2f} ms {question:>8.3f} s "
            f"{report.runs:>5} {len(report.blockers):>7}"
        )
