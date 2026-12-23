import json
from datetime import date, datetime, timezone

import pytest
import requests

from skin_watcher import api
from skin_watcher.api import ApiError
from skin_watcher.steam import Sale, Steam, parse_page
from skin_watcher.storage import Store

NAME = "★ StatTrak™ Bayonet | Night (Field-Tested)"
NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc).timestamp()
HOUR = 3600


def page(prices, currency=1, name=NAME):
    """Steam puts the data into the page as JSON inside a JS string."""
    queries = [
        {"state": {"data": {"ecurrency": 1, "prices": [point(1, 999)]}},
         "queryKey": ["market", "pricehistory", 730, "Other (Factory New)"]},
        {"state": {"data": {"ecurrency": currency, "prices": prices}},
         "queryKey": ["market", "pricehistory", 730, name]},
    ]
    data = json.dumps({"queries": queries}, ensure_ascii=False, separators=(",", ":"))
    return f"<script>window.data = {json.dumps(json.dumps(data, ensure_ascii=False), ensure_ascii=False)};</script>"


def point(days_ago, price, count=1):
    return {"time": NOW - days_ago * 24 * HOUR, "price_median": price, "purchases": count}


class Response:
    def __init__(self, text="", status=200):
        self.text, self.status_code, self.headers = text, status, {}

    def json(self):
        return json.loads(self.text)


@pytest.fixture
def server(monkeypatch):
    class Server:
        reply = Response(page([point(1, 30)]))
        calls = 0

        rates = Response(json.dumps({"result": "success", "rates": {"USD": 1, "EUR": 0.8}}))
        rate_calls = 0

        def get(self, url, **kwargs):
            if "er-api" in url:
                self.rate_calls += 1
                return self.rates
            self.calls += 1
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

    server = Server()
    monkeypatch.setattr(api.requests, "get", server.get)
    return server


@pytest.fixture
def now():
    return [NOW]


@pytest.fixture
def steam(tmp_path, now):
    return Steam(Store(tmp_path / "t.db"), clock=lambda: now[0])


def test_page_gives_currency_and_prices_of_the_asked_skin_only():
    assert parse_page(page([point(0, 30, 2)], currency=3), NAME) == (3, [(NOW, 30, 2)])


def test_page_without_the_skin_is_refused():
    with pytest.raises(ApiError):
        parse_page("<html></html>", NAME)


def test_prices_in_another_currency_are_converted_to_dollars(server, steam):
    server.reply = Response(page([point(0, 20)], currency=3))
    assert steam.sales(NAME) == [Sale(date(2026, 12, 23), 25, 1)]


def test_exchange_rates_are_loaded_once(server, steam):
    server.reply = Response(page([point(0, 20)], currency=3))
    steam.sales(NAME)
    steam._store.save_steam_sales(NAME, 0, [])
    steam.sales(NAME)
    assert (server.calls, server.rate_calls) == (2, 1)


@pytest.mark.parametrize("currency, rates", [
    (3, Response("", 500)), (3, Response("{}")), (5, None), (999, None)])
def test_missing_exchange_rate_does_not_load_the_page_again(server, steam, currency, rates):
    server.reply = Response(page([point(0, 20)], currency=currency))
    server.rates = rates or server.rates
    for _ in range(2):
        with pytest.raises(ApiError, match="курс"):
            steam.sales(NAME)
    assert server.calls == 1


def test_sales_are_grouped_by_day_for_the_whole_history(server, steam):
    server.reply = Response(page([point(100, 5), point(1, 30, 1), point(1.01, 40, 3), point(0, 50)]))
    assert steam.sales(NAME) == [Sale(date(2026, 9, 14), 5, 1),
                                 Sale(date(2026, 12, 22), 40, 4), Sale(date(2026, 12, 23), 50, 1)]


def test_sales_are_downloaded_every_six_hours(server, steam, now):
    steam.sales(NAME)
    now[0] += 5 * HOUR
    steam.sales(NAME)
    assert server.calls == 1
    now[0] += 2 * HOUR
    steam.sales(NAME)
    assert server.calls == 2


def test_sales_survive_a_restart(server, tmp_path):
    store = Store(tmp_path / "t.db")
    first = Steam(store, clock=lambda: NOW).sales(NAME)
    assert Steam(store, clock=lambda: NOW).sales(NAME) == first
    assert server.calls == 1


@pytest.mark.parametrize("failure", [
    requests.Timeout(), Response("", 429), Response("", 500), Response("<html></html>")])
def test_old_sales_are_used_for_three_days_when_steam_fails(server, steam, now, failure):
    known = steam.sales(NAME)
    server.reply = failure
    now[0] += 71 * HOUR
    assert steam.sales(NAME) == known
    now[0] += 2 * HOUR
    with pytest.raises(ApiError):
        steam.sales(NAME)


def test_steam_is_left_alone_for_ten_minutes_after_a_refusal(server, steam, now):
    server.reply = Response("", 429)
    for name in (NAME, "Another"):
        with pytest.raises(ApiError):
            steam.sales(name)
    assert server.calls == 1
    now[0] += 11 * 60
    server.reply = Response(page([point(1, 30)]))
    assert len(steam.sales(NAME)) == 1


def test_unreadable_page_does_not_block_other_skins(server, steam):
    server.reply = Response("<html></html>")
    for _ in range(2):
        with pytest.raises(ApiError):
            steam.sales("Another")
    assert server.calls == 1
    server.reply = Response(page([point(1, 30)]))
    assert len(steam.sales(NAME)) == 1
