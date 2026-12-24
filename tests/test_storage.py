from dataclasses import replace
from datetime import date, timedelta

import pytest

from skin_watcher.models import Watch
from skin_watcher.storage import Store

TODAY = date(2026, 12, 23)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


def test_watches_and_settings_survive_reopening(tmp_path):
    path = tmp_path / "test.db"
    saved = Store(path).save_watch(Watch(None, "★ Нож", 26, 0.2, 0.15))
    Store(path).set("interval", "10")
    assert saved.id is not None
    assert Store(path).watches() == [saved]
    assert Store(path).get("interval", "5") == "10"
    assert Store(path).get("missing", "5") == "5"


def test_saving_existing_watch_updates_it(store):
    saved = store.save_watch(Watch(None, "AK", 26))
    changed = store.save_watch(replace(saved, max_price=30))
    assert store.watches() == [changed]


def test_lowest_price_of_the_day_is_kept(store):
    watch = store.save_watch(Watch(None, "AK", 26))
    for price in (25, 24, 26):
        store.record_min(watch, TODAY, price)
    assert store.daily_minima(watch, TODAY + timedelta(days=1)) == [24]


def test_history_covers_fourteen_days_before_today(store):
    watch = store.save_watch(Watch(None, "AK", 26))
    for ago in (0, 1, 14, 15):
        store.record_min(watch, TODAY - timedelta(days=ago), 10 + ago)
    assert sorted(store.daily_minima(watch, TODAY)) == [11, 24]


def test_lows_for_the_chart_include_today(store):
    watch = store.save_watch(Watch(None, "AK", 26))
    for ago in (0, 90, 91):
        store.record_min(watch, TODAY - timedelta(days=ago), 10 + ago)
    assert store.lows(watch, TODAY - timedelta(days=90)) == [
        (TODAY - timedelta(days=90), 100), (TODAY, 10)]


def test_only_a_float_change_clears_history(store):
    watch = store.save_watch(Watch(None, "AK", 26, 0.2))
    store.record_min(watch, TODAY, 25)
    tomorrow = TODAY + timedelta(days=1)
    watch = store.save_watch(replace(watch, max_price=30))
    assert store.daily_minima(watch, tomorrow) == [25]
    store.save_watch(replace(watch, max_float=None))
    assert store.daily_minima(watch, tomorrow) == []


def test_deleting_a_watch_deletes_its_history(store):
    watch = store.save_watch(Watch(None, "AK", 26))
    store.record_min(watch, TODAY, 25)
    store.delete_watch(watch.id)
    assert store.watches() == []
    assert store.daily_minima(watch, TODAY + timedelta(days=1)) == []


def test_price_for_a_deleted_watch_is_not_recorded(store):
    watch = store.save_watch(Watch(None, "AK", 26))
    store.delete_watch(watch.id)
    store.record_min(watch, TODAY, 25)
    assert store.daily_minima(watch, TODAY + timedelta(days=1)) == []


def test_notification_repeats_only_when_cheaper(store):
    claims = [store.claim_notifications([(1, p)]) for p in (25, 25, 26, 24, 24.5)]
    assert claims == [[True], [False], [False], [True], [False]]
    assert store.claim_notifications([(1, 24), (2, 30)]) == [False, True]


def test_price_found_with_an_old_float_limit_is_not_recorded(store):
    old = store.save_watch(Watch(None, "AK", 50, 0.2))
    new = store.save_watch(replace(old, max_float=0.1))
    store.record_min(old, TODAY, 24)
    store.record_min(new, TODAY, 41)
    assert store.daily_minima(new, TODAY + timedelta(days=1)) == [41]


def test_market_prices_fill_the_history_of_a_new_watch(store):
    store.record_market(TODAY - timedelta(days=1), {"AK": 30, "Other": 5})
    store.record_market(TODAY - timedelta(days=1), {"AK": 28})
    store.record_market(TODAY, {"AK": 27})
    watch = store.save_watch(Watch(None, "AK", 50))
    store.record_min(watch, TODAY, 26)
    first = TODAY - timedelta(days=90)
    assert store.lows(watch, first) == [(TODAY - timedelta(days=1), 28), (TODAY, 26)]
    assert store.market_lows("AK", first) == [(TODAY - timedelta(days=1), 28), (TODAY, 27)]
    assert store.daily_minima(watch, TODAY) == [28]


def test_market_prices_do_not_mix_with_a_float_limit(store):
    store.record_market(TODAY, {"AK": 27})
    watch = store.save_watch(Watch(None, "AK", 50, 0.2))
    assert store.lows(watch, TODAY) == []


def test_market_prices_are_kept_for_half_a_year(store):
    store.record_market(TODAY - timedelta(days=181), {"AK": 1})
    store.record_market(TODAY, {"AK": 2})
    assert store.market_lows("AK", TODAY - timedelta(days=400)) == [(TODAY, 2)]


def test_alerts_repeat_after_a_quiet_week_or_when_cheaper(store):
    def claim(day, price):
        return store.claim_alerts(TODAY + timedelta(days=day), [("deal:AK", price)])[0]
    assert claim(0, 100)
    assert not claim(0, 100)
    assert not claim(5, 96)
    assert not claim(10, 100)  # was there five days ago
    assert claim(10, 95)
    assert claim(18, 95)


def test_price_a_week_ago(store):
    watch = store.save_watch(Watch(None, "AK", 50))
    store.record_min(watch, TODAY - timedelta(days=4), 90)
    assert store.week_ago(watch, TODAY) is None
    store.record_min(watch, TODAY - timedelta(days=6), 100)
    store.record_min(watch, TODAY - timedelta(days=8), 120)
    assert store.week_ago(watch, TODAY) == 100
