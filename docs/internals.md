# How it works

```
why_missing(item, function, ...)
   |
   |  _transform   rewrites the function, adding hooks where an item can get lost
   |  _runtime     receives the hooks during one execution, records events
   |  _investigate runs, decides whether the item is in the result, searches for causes
   |  _report      the answer
```

## 1. Rewriting

The source of the function is parsed, hooks are added, and the result is compiled with the original
file name and line numbers. The original function is never modified. Functions it calls are rewritten
when they are first called, if they are in scope.

For example, `if user.age >= 18:` becomes, in short:

```python
if __wg__.test(site, focus, __wg__.keep(1, focus, user.age) >= 18):
```

Every expression is still evaluated once, in the same order. `tests/test_equivalence.py` checks this
by rewriting parts of the standard library and comparing results.

## 2. Focus

Recording everything would be slow and unreadable. Each function keeps a local *focus*:

| Focus | The running code... |
| --- | --- |
| 3 | handles the item, or something made from it |
| 2 | handles an object that contains the item |
| 1 | is outside any loop, so it may matter for every item |
| 0 | handles another item: nothing is recorded |

The objects that contain the item are found before the run, by walking through the arguments. Values
appended, yielded or stored while the focus is 3 are treated as made from the item.

## 3. Events and switches

An event is an operation that may have lost the item. It is identified by its place in the code and
by its rank at that place, so the same event can be found again in another execution. A *switched*
event goes the other way: the condition gives the opposite answer, the loop goes on, the slice keeps
the item, the second write to a key is skipped.

Exceptions, `case` blocks and `zip` cannot be switched. They give a `probable` answer.

## 4. Search

If the item is missing, the function is run again with one event switched, then two, and so on. The
order is best first: the last event that involved the item is the likeliest cause. After a switch,
only later events are added to the chain.

When the item comes back, switches that turn out to be useless are removed. What remains is the
answer: together they bring the item back, and none can be left out.

A run that raises, or that goes far beyond the number of steps of the first one, is a dead end. The
function is also run once unchanged: if it behaves differently, the report says so.

## Security

The rewritten code is the code you asked to run, with the same rights. Nothing is written to disk or
sent anywhere. Reports contain values from your program (shortened `repr`): mind them in public logs.
