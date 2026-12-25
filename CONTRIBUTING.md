# Contributing

You need [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run pytest
uv run mypy
uv run ruff check .
uv run ruff format .
```

All four must pass, on Python 3.11 to 3.14 (`uv run --isolated -p 3.14 pytest`).

**Reporting a wrong answer.** The best report is a short function, its arguments, the item, and the
cause you expected. It becomes a test in `tests/test_causes.py`.

**Following a new way of losing an item.** Add a hook in `_transform.py` and its method in
`_runtime.py`. The hook must keep the original behaviour exactly: same values, same order of
evaluation. Add a case to `test_equivalence.py` (behaviour) and to `test_causes.py` (answer).

The library has no dependency, and should stay that way.
