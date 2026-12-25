"""Random pipelines whose causes are known in advance."""

import random

import pytest

import whygone
from whygone import Kind, Status


class Row:
    def __init__(self, rng, size):
        self.flags = [rng.random() < 0.7 for _ in range(size)]
        self.key = rng.randrange(1000)


def by_comprehension(rows, i):
    return [r for r in rows if r.flags[i]]


def by_loop(rows, i):
    out = []
    for r in rows:
        if not r.flags[i]:
            continue
        out.append(r)
    return out


def by_filter(rows, i):
    return list(filter(lambda r: r.flags[i], rows))


def by_generator(rows, i):
    for r in rows:
        if r.flags[i]:
            yield r


def by_sorting(rows, i):
    return by_comprehension(sorted(rows, key=lambda r: r.key), i)


STAGES = [by_comprehension, by_loop, by_filter, by_generator, by_sorting]


def pipeline(rows, stages):
    for i, stage in enumerate(stages):
        rows = stage(rows, i)
    return list(rows)


@pytest.mark.parametrize("seed", range(60))
def test_pipeline(seed):
    rng = random.Random(seed)
    stages = [rng.choice(STAGES) for _ in range(rng.randint(1, 6))]
    rows = [Row(rng, len(stages)) for _ in range(30)]
    wanted = rng.choice(rows)
    report = whygone.why_missing(wanted, pipeline, rows, stages)
    failing = wanted.flags.count(False)
    if failing == 0:
        assert report.status is Status.PRESENT
    else:
        assert report.status is Status.EXPLAINED, str(report)
        assert len(report.blockers) == failing, str(report)
        assert {b.kind for b in report.blockers} == {Kind.CONDITION}
