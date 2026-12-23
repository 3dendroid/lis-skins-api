from datetime import date, timedelta

import pytest

from skin_watcher.api import ApiError, AuthError, RateLimited
from skin_watcher.checker import Checker, CheckResult, next_interval
from skin_watcher.models import Listing, Watch
from skin_watcher.storage import Store

TODAY = date(2026, 12, 23)


class FakeLis:
    def __init__(self, lots):
        self.lots = lots
        self.asked = []

    def search(self, name, max_float):
        self.asked.append((name, max_float))
        reply = self.lots[name]
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeSkinport:
    def __init__(self, prices=None, error=None):
        self.prices, self.error = prices or {}, error

    def min_price(self, name):
        if self.error:
            raise self.error
        return self.prices.get(name)


def lot(price, fl=0.18, id=1):
    return Listing(id, "x", price, fl, None)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


def test_lowest_matching_price_is_recorded(store):
    watch = store.save_watch(Watch(None, "A", 5, 0.2))
    lis = FakeLis({"A": [lot(20, 0.3), lot(24, 0.1), lot(26, 0.1)]})
    result = Checker(store, lis, FakeSkinport()).run(TODAY)
    assert lis.asked == [("A", 0.2)]
    assert store.daily_minima(watch.id, TODAY + timedelta(days=1)) == [24]
    assert result.results[0].lowest.price == 24
    assert result.results[0].offers == []


def test_skin_without_listings(store):
    store.save_watch(Watch(None, "A", 5))
    result = Checker(store, FakeLis({"A": []}), FakeSkinport({"A": 10})).run(TODAY)
    assert result.results[0].lowest is None
    assert result.results[0].error is None


def test_offer_is_announced_once(store):
    store.save_watch(Watch(None, "A", 50))
    checker = Checker(store, FakeLis({"A": [lot(20)]}), FakeSkinport({"A": 30}))
    assert [o.listing.price for o in checker.run(TODAY).notify] == [20]
    second = checker.run(TODAY)
    assert second.notify == []
    assert len(second.results[0].offers) == 1


def test_offer_without_market_price_is_shown_but_not_announced(store):
    store.save_watch(Watch(None, "A", 50))
    result = Checker(store, FakeLis({"A": [lot(20)]}), FakeSkinport()).run(TODAY)
    assert result.results[0].offers[0].discount is None
    assert result.notify == []


def test_one_failed_skin_does_not_stop_the_others(store):
    for name in "ABC":
        store.save_watch(Watch(None, name, 50))
    lis = FakeLis({"A": ApiError("нет связи"), "B": [lot(20, id=2)], "C": [lot(20, id=3)]})
    result = Checker(store, lis, FakeSkinport({"B": 30, "C": 30})).run(TODAY)
    assert [r.error for r in result.results] == ["нет связи", None, None]
    assert len(result.notify) == 2


def test_skinport_outage(store):
    by_float = store.save_watch(Watch(None, "F", 50, 0.2))
    old = store.save_watch(Watch(None, "OLD", 50))
    new = store.save_watch(Watch(None, "NEW", 50))
    for ago in range(1, 8):
        store.record_min(old.id, TODAY - timedelta(days=ago), 30)
    many = [lot(20, id=10)] + [lot(30, id=11 + i) for i in range(5)]
    lis = FakeLis({"F": many, "OLD": [lot(20, id=2)], "NEW": [lot(20, id=3)]})
    result = Checker(store, lis, FakeSkinport(error=ApiError("Skinport: нет связи"))).run(TODAY)
    discounts = {r.watch.id: [o.discount for o in r.offers] for r in result.results}
    assert discounts[by_float.id] == [pytest.approx(1 / 3)]
    assert discounts[old.id] == [pytest.approx(1 / 3)]
    assert discounts[new.id] == [None]
    assert result.warning == "Skinport: нет связи"


@pytest.mark.parametrize("error, field", [
    (AuthError("x"), "auth_failed"), (RateLimited("x", 30), "rate_limited")])
def test_token_and_limit_problems_stop_the_run(store, error, field):
    store.save_watch(Watch(None, "A", 50))
    store.save_watch(Watch(None, "B", 50))
    lis = FakeLis({"A": error, "B": []})
    result = Checker(store, lis, FakeSkinport()).run(TODAY)
    assert getattr(result, field) is True
    assert len(lis.asked) == 1


def test_interval_doubles_while_limited():
    ok, limited = CheckResult(), CheckResult(rate_limited=True)
    assert next_interval(300, 300, limited) == 600
    assert next_interval(300, 600, limited) == 1200
    assert next_interval(300, 1200, ok) == 300
