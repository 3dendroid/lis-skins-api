from datetime import date, timedelta

import pytest

from skin_watcher.api import ApiError, AuthError, RateLimited
from skin_watcher.checker import Checker, CheckResult, next_interval
from skin_watcher.models import Drop, Listing, Sale, Watch
from skin_watcher.storage import Store

TODAY = date(2026, 12, 23)


class FakeLis:
    def __init__(self, lots):
        self.lots = lots
        self.asked = []
        self.token_error = None

    def search(self, name, max_float):
        self.asked.append((name, max_float))
        reply = self.lots[name]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def check_token(self):
        if self.token_error:
            raise self.token_error


class FakeSkinport:
    def __init__(self, prices=None, error=None):
        self.prices, self.error = prices or {}, error

    def price(self, name):
        if self.error:
            raise self.error
        return self.prices.get(name)


class FakeSteam:
    def __init__(self, sales=(), error=None):
        self.reply, self.error, self.asked = list(sales), error, []

    def sales(self, name):
        self.asked.append(name)
        if self.error:
            raise self.error
        return self.reply


def lot(price, fl=0.18, id=1):
    return Listing(id, "x", price, fl, None)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


def test_lowest_matching_price_is_recorded(store):
    watch = store.save_watch(Watch(None, "A", 5, 0.2))
    lis = FakeLis({"A": [lot(20, 0.3), lot(24, 0.1), lot(26, 0.1)]})
    result = Checker(store, lis, FakeSkinport(), FakeSteam()).run(TODAY)
    assert lis.asked == [("A", 0.2)]
    assert store.daily_minima(watch, TODAY + timedelta(days=1)) == [24]
    assert result.results[0].lowest.price == 24
    assert result.results[0].offers == []


def test_skin_without_listings(store):
    store.save_watch(Watch(None, "A", 5))
    result = Checker(store, FakeLis({"A": []}), FakeSkinport({"A": 10}), FakeSteam()).run(TODAY)
    assert result.results[0].lowest is None
    assert result.results[0].error is None


def test_offer_without_market_price_has_no_discount(store):
    store.save_watch(Watch(None, "A", 50))
    result = Checker(store, FakeLis({"A": [lot(20)]}), FakeSkinport(), FakeSteam()).run(TODAY)
    assert result.results[0].offers[0].discount is None


def test_one_failed_skin_does_not_stop_the_others(store):
    for name in "ABC":
        store.save_watch(Watch(None, name, 50))
    lis = FakeLis({"A": ApiError("нет связи"), "B": RuntimeError("boom"), "C": [lot(20, id=3)]})
    result = Checker(store, lis, FakeSkinport({"C": 30}), FakeSteam()).run(TODAY)
    assert [r.error for r in result.results] == ["нет связи", "Ошибка: RuntimeError", None]
    assert len(result.results[2].offers) == 1


def test_skinport_outage(store):
    by_float = store.save_watch(Watch(None, "F", 50, 0.2))
    old = store.save_watch(Watch(None, "OLD", 50))
    new = store.save_watch(Watch(None, "NEW", 50))
    for ago in range(1, 8):
        store.record_min(old, TODAY - timedelta(days=ago), 30)
    many = [lot(20, id=10)] + [lot(30, id=11 + i) for i in range(5)]
    lis = FakeLis({"F": many, "OLD": [lot(20, id=2)], "NEW": [lot(20, id=3)]})
    result = Checker(store, lis, FakeSkinport(error=ApiError("Skinport: нет связи")),
                     FakeSteam()).run(TODAY)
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
    lis.token_error = AuthError("x")
    result = Checker(store, lis, FakeSkinport(), FakeSteam()).run(TODAY)
    assert getattr(result, field) is True
    assert len(lis.asked) == 1


def test_refused_search_with_a_good_token_is_an_ordinary_error(store):
    store.save_watch(Watch(None, "A", 50))
    store.save_watch(Watch(None, "B", 50))
    result = Checker(store, FakeLis({"A": AuthError("x"), "B": []}), FakeSkinport(), FakeSteam()).run(TODAY)
    assert result.auth_failed is False
    assert [r.error for r in result.results] == ["LIS-SKINS отклонил запрос", None]


def test_steam_sales_expose_an_inflated_market(store):
    store.save_watch(Watch(None, "A", 50))
    steam = FakeSteam([Sale(TODAY, 33, 9)])
    result = Checker(store, FakeLis({"A": [lot(35.72)]}), FakeSkinport({"A": 47.65}), steam).run(TODAY)
    assert result.results[0].offers == []
    assert result.results[0].reference.price == 33


def test_steam_outage_leaves_the_other_prices(store):
    store.save_watch(Watch(None, "A", 50))
    result = Checker(store, FakeLis({"A": [lot(20)]}), FakeSkinport({"A": 30}),
                     FakeSteam(error=ApiError("Steam: нет связи"))).run(TODAY)
    assert result.results[0].reference.price == 30
    assert result.warning == "Steam: нет связи"


def test_steam_is_not_asked_for_float_watches(store):
    store.save_watch(Watch(None, "A", 50, 0.2))
    steam = FakeSteam()
    Checker(store, FakeLis({"A": [lot(20)]}), FakeSkinport(), steam).run(TODAY)
    assert steam.asked == []


def test_interval_doubles_while_limited():
    ok, limited = CheckResult(), CheckResult(rate_limited=True)
    assert next_interval(300, 300, limited) == 600
    assert next_interval(300, 600, limited) == 1200
    assert next_interval(300, 1200, ok) == 300
    assert next_interval(300, 2400, limited) == 3600
    assert next_interval(7200, 7200, limited) == 7200


def test_change_since_last_week(store):
    watch = store.save_watch(Watch(None, "A", 5))
    store.record_min(watch, TODAY - timedelta(days=7), 100)
    result = Checker(store, FakeLis({"A": [lot(90)]}), FakeSkinport(), FakeSteam()).run(TODAY)
    assert result.results[0].drop == Drop("A", 90, 100)
