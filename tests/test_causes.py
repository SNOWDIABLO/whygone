"""Each way of losing an item is found, at the right line, and checked."""

import functools
import heapq
import itertools
from collections import deque
from dataclasses import dataclass, field

import pytest

import whygone
from whygone import Config, Investigator, Kind, Status, match


@dataclass(eq=False)
class User:
    name: str
    age: int = 30
    active: bool = True
    tags: list = field(default_factory=list)


ANN, BOB, CAT = User("ann"), User("bob"), User("cat")


def only(report, kind, source=None):
    """The report has exactly one, checked, cause."""
    assert report.status is Status.EXPLAINED, str(report)
    assert [b.kind for b in report.blockers] == [kind], str(report)
    assert report.blockers[0].verified
    if source:
        assert source in report.blockers[0].source
    return report.blockers[0]


def why(item, function, *args, **kwargs):
    return whygone.why_missing(item, function, *args, **kwargs)


# -- conditions ----------------------------------------------------------------


def test_list_comprehension():
    young = User("kid", age=12)

    def adults(users):
        return [u.name for u in users if u.active and u.age >= 18]

    blocker = only(why(young, adults, [ANN, young]), Kind.CONDITION, "u.age >= 18")
    assert blocker.reason == "was False: u.age = 12"
    assert blocker.function.endswith("adults")


def test_loop_with_continue():
    off = User("off", active=False)

    def names(users):
        out = []
        for u in users:
            if not u.active:
                continue
            out.append(u)
        return out

    assert only(why(off, names, [ANN, off]), Kind.CONDITION).reason == "was True: u.active = False"


def test_several_causes_are_all_reported():
    bad = User("bad", age=5, active=False, tags=["banned"])

    def visible(users):
        step1 = [u for u in users if u.active]
        step2 = [u for u in step1 if u.age > 17]
        return [u for u in step2 if "banned" not in u.tags]

    report = why(bad, visible, [ANN, bad, BOB])
    assert report.status is Status.EXPLAINED
    assert [b.source for b in report.blockers] == [
        "if u.active",
        "if u.age > 17",
        "if 'banned' not in u.tags",
    ]


def helper_allowed(user):
    if user.age < 18:  # noqa: SIM103
        return False
    return True


def test_reason_comes_from_the_called_function():
    kid = User("kid", age=3)

    def allowed(users):
        return list(filter(helper_allowed, users))

    blocker = only(why(kid, allowed, [ANN, kid]), Kind.CONDITION)
    assert "user.age = 3" in blocker.reason


def test_filter_with_lambda_and_generator():
    kid = User("kid", age=3)

    def names(users):
        kept = filter(lambda u: u.age > 10, users)
        for u in kept:
            yield u.name

    assert "u.age = 3" in only(why(kid, names, [ANN, kid]), Kind.CONDITION).reason


def test_or_condition_shows_every_part():
    kid = User("kid", age=3, active=False)

    def some(users):
        return [u for u in users if u.age > 10 or u.active]

    reason = only(why(kid, some, [ANN, kid]), Kind.CONDITION).reason
    assert "u.age = 3" in reason and "u.active = False" in reason


def test_duplicate_guard():
    first, twin = User("x"), User("x")

    def unique(users):
        seen, out = set(), []
        for u in users:
            if u.name in seen:
                continue
            seen.add(u.name)
            out.append(u)
        return out

    assert "u.name = 'x'" in only(why(twin, unique, [first, twin]), Kind.CONDITION).reason


def test_condition_on_the_container():
    team = {"open": False, "users": [ANN]}

    def members(teams):
        out = []
        for t in teams:
            if t["open"]:
                for u in t["users"]:
                    out.append(u)
        return out

    only(why(ANN, members, [{"open": True, "users": [BOB]}, team]), Kind.CONDITION, "t['open']")


def test_global_condition():
    def collect(users, extra, with_extra=False):
        out = list(users)
        if with_extra:
            out.extend(extra)
        return out

    only(why(CAT, collect, [ANN], [CAT]), Kind.CONDITION, "if with_extra")


def test_item_reached_by_lookup():
    off = User("off", active=False)

    def load(ids, table):
        out = []
        for i in ids:
            u = table[i]
            if u.active:
                out.append(u.name)
        return out

    only(why(off, load, ["a", "b"], {"a": ANN, "b": off}), Kind.CONDITION, "u.active")


def test_while_loop_with_a_queue():
    off = User("off", active=False)

    def drain(users):
        queue, out = deque(users), []
        while queue:
            u = queue.popleft()
            if u.active:
                out.append(u)
        return out

    only(why(off, drain, [ANN, off, BOB]), Kind.CONDITION, "u.active")


# -- other ways ------------------------------------------------------------------


def test_break_before_the_item():
    def first_two(users):
        out = []
        for i, u in enumerate(users):
            if i >= 2:
                break
            out.append(u)
        return out

    blocker = only(why(CAT, first_two, [ANN, BOB, User("d"), CAT]), Kind.EARLY_EXIT)
    assert "position 4" in blocker.reason and "i = 2" in blocker.reason


def test_return_before_the_item():
    def find(users, names):
        out = []
        for u in users:
            out.append(u)
            if len(out) == names:
                return out
        return out

    only(why(CAT, find, [ANN, BOB, CAT], 2), Kind.EARLY_EXIT, "return out")


def test_slice():
    def top(users):
        return sorted(users, key=lambda u: u.name)[:2]

    blocker = only(why(CAT, top, [CAT, ANN, BOB]), Kind.SLICE, "[:2]")
    assert "position 3 of 3" in blocker.reason


def test_dict_overwrite_in_loop_and_comprehension():
    first, twin = User("x"), User("x")

    def loop(users):
        by_name = {}
        for u in users:
            by_name[u.name] = u
        return by_name

    def comprehension(users):
        return list({u.name: u for u in users}.values())

    for function in (loop, comprehension):
        blocker = only(why(first, function, [first, twin]), Kind.OVERWRITE)
        assert "same key 'x'" in blocker.reason


def test_removal():
    def without(users, unwanted):
        users.remove(unwanted)
        return users

    only(why(ANN, without, [ANN, BOB], ANN), Kind.REMOVAL)

    def deleting(table):
        for key in list(table):
            if key.startswith("a"):
                del table[key]
        return table

    report = why(ANN, deleting, {"ann": ANN, "bob": BOB})
    assert report.status is Status.EXPLAINED
    assert report.blockers[0].kind is Kind.REMOVAL


def test_library_call():
    def oldest(users):
        return heapq.nlargest(1, users, key=lambda u: u.age)

    assert "nlargest()" in only(why(ANN, oldest, [ANN, User("old", 90)]), Kind.CALL).reason


def test_set_operations():
    def common(a, b):
        return a & b

    def other(a, b):
        return a - b

    only(why("x", common, {"x", "y"}, {"y"}), Kind.CALL)
    only(why("x", other, {"x", "y"}, {"x"}), Kind.CALL)


def test_max_picks_another():
    def best(users):
        return max(users, key=lambda u: u.age)

    assert "picked" in only(why(ANN, best, [ANN, User("old", 90)]), Kind.CALL).reason


def test_zip_truncation_is_reported_unchecked():
    def pair(users, seats):
        return [(u, s) for u, s in zip(users, seats, strict=False)]

    report = why(CAT, pair, [ANN, BOB, CAT], [1, 2])
    assert report.status is Status.PROBABLE
    assert "position 3 of 3" in report.blockers[0].reason


def test_swallowed_exception():
    def parse(rows):
        out = []
        for row in rows:
            try:
                out.append(int(row))
            except ValueError:
                continue
        return out

    report = why("4x", parse, ["1", "4x", "3"])
    assert report.status is Status.PROBABLE
    assert report.blockers[0].kind is Kind.EXCEPTION
    assert "ValueError" in report.blockers[0].reason


def test_item_given_apart_from_the_list():
    """The item is also an argument: the other users are not mistaken for it."""
    ann, dan = User("ann", tags=["x"]), User("dan", tags=["x"])

    def related(user, users):
        return [u for u in users if u.tags == user.tags and u is not user]

    only(why(ann, related, ann, [ann, BOB, dan]), Kind.CONDITION)


def test_groups_of_items():
    off = User("off", active=False)

    def flat(groups):
        return [u.name for group in groups for u in group if u.active]

    only(why(off, flat, [(ANN, off), (BOB, CAT)]), Kind.CONDITION, "u.active")


def test_first_match():
    def first(users):
        for u in users:
            if u.active:
                return u.name
        return None

    off = User("off", active=False)
    only(why(off, first, [off, ANN]), Kind.CONDITION, "u.active")
    only(why(BOB, first, [ANN, BOB]), Kind.EARLY_EXIT)


def test_grouping():
    off = User("off", age=30, active=False)

    def names_by_age(users):
        groups = {}
        for u in users:
            if u.active:
                groups.setdefault(u.age, []).append(u.name)
        return groups

    only(why(off, names_by_age, [ANN, off]), Kind.CONDITION, "u.active")


def test_next_stops_before_the_item():
    def first(users):
        return next((u for u in users if u.age > 18), None)

    blocker = only(why(BOB, first, [ANN, BOB]), Kind.EARLY_EXIT)
    assert "position 2" in blocker.reason
    kid = User("kid", age=3)
    report = why(kid, first, [ANN, kid])
    assert {b.kind for b in report.blockers} == {Kind.EARLY_EXIT, Kind.CONDITION}


def test_wrong_page():
    def page(users, number, size=2):
        pages = [users[i : i + size] for i in range(0, len(users), size)]
        return pages[number]

    blocker = only(why(CAT, page, [ANN, BOB, CAT], 0), Kind.CALL, "pages[number]")
    assert blocker.reason == "took element 0, the item is in element 1"


def test_islice_of_an_iterator():
    def two(users):
        return list(itertools.islice(itertools.chain(users), 2))

    only(why(CAT, two, [ANN, BOB, CAT]), Kind.CALL, "islice")


def test_match_statement():
    def actives(users):
        out = []
        for u in users:
            match u:
                case User(active=True):
                    out.append(u)
                case _:
                    pass
        return out

    report = why(User("off", active=False), actives, [ANN])
    assert report.status is Status.NEVER_SEEN
    off = User("off", active=False)
    report = why(off, actives, [ANN, off])
    assert report.status is Status.PROBABLE
    assert report.blockers[0].source == "case _"


# -- other outcomes ----------------------------------------------------------------


def test_present():
    assert why(ANN, lambda users: [u.name for u in users], [ANN]).status is Status.PRESENT
    assert why(ANN, lambda users: {"rows": [[1, u] for u in users]}, [ANN]).status == "present"


def test_never_seen():
    report = why(CAT, lambda users: [u for u in users if u.active], [ANN, BOB])
    assert report.status is Status.NEVER_SEEN
    assert "never came across" in str(report)


def test_equal_plain_value_does_not_hide_the_loss():
    """Another item gives the same value: the search still ends on the right cause."""
    kid = User("kid", age=30, active=False)

    def ages(users):
        return [u.age for u in users if u.active]

    only(why(kid, ages, [ANN, kid]), Kind.CONDITION, "u.active")


# -- ways to ask ---------------------------------------------------------------------


def test_match_on_dicts_and_objects():
    rows = [{"id": 1, "ok": True}, {"id": 2, "ok": False}]

    def good(rows):
        return [r for r in rows if r["ok"]]

    only(why(match(id=2), good, rows), Kind.CONDITION)
    only(why({"id": 2, "ok": False}, good, rows), Kind.CONDITION)
    only(why(match(lambda r: r["id"] > 1), good, rows), Kind.CONDITION)
    with pytest.raises(TypeError):
        match()


class Repository:
    __slots__ = ("__secret", "users")

    def __init__(self, users):
        self.users = users
        self.__secret = 18

    def __allowed(self, user):
        return user.age >= self.__secret

    def find(self):
        return [u for u in self.users if self.__allowed(u)]


class Child(Repository):
    def find(self):
        return super().find()[:10]


@pytest.mark.parametrize("cls", [Repository, Child])
def test_methods_private_names_and_super(cls):
    kid = User("kid", age=3)
    blocker = only(why(kid, cls([ANN, kid]).find), Kind.CONDITION)
    assert "user.age = 3" in blocker.reason


def logged(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        return function(*args, **kwargs)

    return wrapper


@logged
def decorated(users):
    return [u for u in users if u.active]


@functools.lru_cache
def cached(users):
    return [u for u in users if u.active]


def test_decorated_partial_and_cached_functions():
    off = User("off", active=False)
    only(why(off, decorated, [off]), Kind.CONDITION)
    only(why(off, cached, (off,)), Kind.CONDITION)
    bound = functools.partial(decorated)
    only(why(off, lambda users: bound(users), [off]), Kind.CONDITION)


def test_assert_present():
    whygone.assert_present(ANN, decorated, [ANN])
    with pytest.raises(AssertionError, match=r"u\.active = False"):
        whygone.assert_present(match(name="off"), decorated, [User("off", active=False)])


# -- behaviour -------------------------------------------------------------------------


def test_arguments_are_left_untouched():
    users = [ANN, BOB]

    def clear(users):
        users.remove(users[0])
        return users

    why(ANN, clear, users)
    assert users == [ANN, BOB]


def test_no_rerun():
    calls = []

    def filtered(users):
        calls.append(1)
        return [u for u in users if u.active]

    off = User("off", active=False)
    report = Investigator(Config(rerun=False)).why_missing(off, filtered, [off])
    assert len(calls) == 1 == report.runs
    assert report.status is Status.PROBABLE
    assert not report.blockers[0].verified


def test_arguments_that_cannot_be_copied():
    off = User("off", active=False)

    def filtered(users, _handle):
        return [u for u in users if u.active]

    with open(__file__, encoding="utf-8") as handle:
        report = why(off, filtered, [off], handle)
    assert report.status is Status.EXPLAINED
    assert "could not be copied" in report.notes[0]


def test_a_forced_condition_cannot_hang():
    def spin(users):
        out = []
        for u in users:
            if u.active:
                while True:
                    pass
        return out

    off = User("off", active=False)
    report = Investigator(Config(time_limit=2)).why_missing(off, spin, [off])
    assert report.status is Status.UNEXPLAINED


def test_unstable_function_is_flagged():
    state = []

    def unstable(users):
        state.append(1)
        out = []
        for u in users:
            if u.active and len(state) > 0:
                out.append(u)
            for _ in state:
                if u.age:
                    pass
        return out

    off = User("off", active=False)
    assert any("differently" in note for note in why(off, unstable, [off]).notes)


def test_errors_of_the_function_are_not_hidden():
    def broken(users):
        return [u.nope for u in users]

    with pytest.raises(AttributeError):
        why(ANN, broken, [ANN])


async def coroutine(users):
    return users


@pytest.mark.parametrize("function", [len, coroutine, eval("lambda x: x")])
def test_unsupported_functions(function):
    with pytest.raises(whygone.UnsupportedFunctionError):
        why(ANN, function, [ANN])


def test_report_is_json_ready():
    import json

    off = User("off", active=False)
    data = json.loads(json.dumps(why(off, decorated, [off]).to_dict()))
    assert data["status"] == "explained"
    assert data["blockers"][0]["kind"] == "condition"


def test_quiet(capsys):
    def loud(users):
        print("hello")
        return [u for u in users if u.active]

    why(User("off", active=False), loud, [User("on")])
    assert capsys.readouterr().out == "hello\n"
