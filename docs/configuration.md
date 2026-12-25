# Configuration

```python
from whygone import Config, Investigator

asker = Investigator(Config(max_runs=50, include=("shop",)))
asker.why_missing(item, function, *args)
asker.assert_present(item, function, *args)
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `rerun` | `True` | Re-run the function to check causes. |
| `max_runs` | `200` | Upper bound on the number of executions. |
| `max_blockers` | `6` | Largest chain of successive causes that is searched. |
| `time_limit` | `30.0` | Seconds after which the search stops. The first execution is never cut. |
| `copy_args` | `True` | Deep-copy the arguments before each execution. |
| `quiet` | `True` | Hide what the function prints during re-executions. |
| `max_result_items` | `100000` | Items drawn from a result that is a generator. |
| `include` | `()` | Modules to follow even if they are installed packages. |
| `exclude` | `()` | Modules never to follow. |

By default, your own code is followed; the standard library and installed packages are not.

The settings can live in `pyproject.toml`. The file is read only when you ask for it:

```toml
[tool.whygone]
max_runs = 50
include = ["shop"]
```

```python
Investigator(Config.from_pyproject())
```

Unknown names and wrong types raise `ConfigError`.
