# whygone

**Your function returned a list, and something is missing from it. Ask why.**

A debugger shows what your code did. It is much less help with what it did *not* do: the
product that is not in the search results, the order that never reached the report. `whygone`
answers that question, then re-runs your code to check that the answer is right.

```python
import whygone

print(whygone.why_missing(whygone.match(name="Blue lamp"), search, products, "lamp"))
```

```text
match(name='Blue lamp') is missing from the result of search(). 3 causes:
1. shop_search.py:22, in search
    if is_sellable(p)
    was False: is_sellable(p) gave False (line 17: product.stock = 0)
2. shop_search.py:25, in search
    if 'hidden' in product.tags
    was True: product.tags = ['hidden']
3. shop_search.py:29, in search
    kept[:limit]
    the item was at position 4 of 4, outside the slice
Fixing only some of them is not enough: each one blocks it.
Checked by re-running: without the above, the item is in the result.
```

(Full code: [examples/shop_search.py](https://github.com/SNOWDIABLO/whygone/blob/main/examples/shop_search.py).)

- Nothing to add to your code: no decorator, no logging.
- **All** the causes at once, not only the first one.
- Each cause is **checked**: your function is run again with those decisions reversed, and the
  item must come back.
- No dependency. Typed. Python 3.11 to 3.14.

## Install

```
pip install whygone
```

## Use

`why_missing(item, function, *args, **kwargs)` calls `function(*args, **kwargs)` for you.
The item can be:

```python
whygone.why_missing(alice, visible_users, users)  # the object, or an equal one
whygone.why_missing(whygone.match(id=42), visible_users, users)  # attributes, or dict keys
whygone.why_missing(whygone.match(lambda u: u.age > 90), visible_users, users)
```

The item is followed when it is transformed: ask about `alice` even if the function returns names.

In a test, get the reason with the failure:

```python
def test_alice_is_visible():
    whygone.assert_present(alice, visible_users, users)
```

The answer is also data: `report.status`, `report.blockers` (file, line, source, reason, kind),
`report.trail`, `report.to_dict()`.

| Status | Meaning |
| --- | --- |
| `present` | The item is in the result, or a value made from it is. |
| `explained` | Causes found and checked by re-running. |
| `probable` | A cause was seen, but could not be checked. |
| `never_seen` | The function never met the item. Look at its input. |
| `unexplained` | The item was seen, then lost in a way `whygone` does not follow. |

## What it finds

Conditions (`if`, comprehensions, `filter`, conditional expressions, inside the functions you call
too), loops left early (`break`, `return`, `next(...)`), slices, dictionary keys written twice,
`remove` and `del`, exceptions caught in silence, `case` blocks, and library calls that take a
collection and give one back without the item (`heapq.nlargest`, `zip`, `islice`, `max`, set
operations...).

## Before you use it

**Your function runs several times** (3 to 10 in general, 200 at most), and some runs take paths it
would normally not take. Do not point it at code that sends emails, writes to a database or deletes
files. For such code, run it once and get an unchecked answer:

```python
from whygone import Config, Investigator

Investigator(Config(rerun=False)).why_missing(alice, visible_users, users)
```

Arguments are copied before each run. Global variables are not.

## Limits

- `async` functions are refused.
- pandas, NumPy and SQL work inside their own code: a row dropped by `df[df.x > 1]` is not explained.
- Totals (`total += order.amount`) do not contain the item: the status is `unexplained`, with the
  last event that involved it.
- When a function returns plain values (numbers, strings) that several items share, `present` can
  be wrong. Ask with the exact value expected.
- The causes are enough to explain the loss and none is superfluous, but another set could exist.
- It is a debugging tool, not something to leave in production: see the measures below.

## Speed

`python benchmarks/bench.py`, Python 3.12, one Windows desktop PC, one measure per question:

| Function | Rows | Normal call | Question | Runs |
| --- | ---: | ---: | ---: | ---: |
| one filter | 1,000 | 0.03 ms | 0.02 s | 3 |
| one filter | 100,000 | 3.6 ms | 2.5 s | 3 |
| four stages, two causes | 1,000 | 0.12 ms | 0.09 s | 6 |
| four stages, two causes | 100,000 | 13 ms | 8.4 s | 6 |

Code that does not ask a question pays nothing.

## Where the idea comes from

The question is not new, and neither are the principles:

- [Whyline](https://www.cs.cmu.edu/~NatProg/whyline.html) (Ko and Myers) answers "why didn't"
  questions for Alice and Java programs.
- *Predicate switching*
  ([Zhang, Gupta and Gupta, 2006](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/icse06.pdf))
  reverses a branch during execution to locate a fault.
- *Why-not provenance* explains missing answers of database queries, as in
  [PUG](https://arxiv.org/pdf/1808.05752).
- [orcapod](https://github.com/metamorphic-labs/orcapod-python) has a `why_missing()` for the nodes
  of its own pipelines.

`whygone` brings them together for ordinary Python functions. In a search of PyPI, GitHub and the
web in December 2026, we found no other library doing so.

How it works: [docs/internals.md](https://github.com/SNOWDIABLO/whygone/blob/main/docs/internals.md). Settings: [docs/configuration.md](https://github.com/SNOWDIABLO/whygone/blob/main/docs/configuration.md).

## License

MIT, by SnowDiablo.
