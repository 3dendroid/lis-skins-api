import pytest
import requests

from skin_watcher import api
from skin_watcher.api import (
    ApiError, AuthError, LisSkins, PriceList, Quote, RateLimited, Skinport, market_url)

TOKEN = "secret-token"


class Response:
    def __init__(self, body=None, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        if self.body is None:
            raise requests.exceptions.JSONDecodeError("bad", "", 0)
        return self.body


@pytest.fixture
def server(monkeypatch):
    """Answers requests.get with `server.reply` and remembers the calls."""
    class Server:
        reply = Response({"data": []})
        calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

    server = Server()
    server.calls = []
    monkeypatch.setattr(api.requests, "get", server.get)
    return server


def lot(**changes):
    return {"id": 7, "name": "AK", "price": 25.85, "unlock_at": None,
            "item_float": "0.361084550619130", **changes}


def test_search_asks_for_cheapest_lots(server):
    LisSkins(TOKEN).search("AK", None)
    url, kwargs = server.calls[0]
    assert url == "https://api.lis-skins.com/v1/market/search"
    assert kwargs["params"] == {"game": "csgo", "names[]": ["AK"], "sort_by": "lowest_price"}
    assert kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert kwargs["timeout"] == 15


def test_search_sends_float_limit(server):
    LisSkins(TOKEN).search("AK", 0.2)
    assert server.calls[0][1]["params"]["float_to"] == 0.2


def test_search_parses_lots(server):
    server.reply = Response({"data": [lot(), lot(id=8, item_float=None)]})
    first, second = LisSkins(TOKEN).search("AK", None)
    assert (first.id, first.price, first.float_value) == (7, 25.85, 0.36108455061913)
    assert second.float_value is None


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_token(server, status):
    server.reply = Response({}, status)
    with pytest.raises(AuthError):
        LisSkins(TOKEN).search("AK", None)


def test_rate_limit(server):
    server.reply = Response({}, 429, {"retry-after": "30"})
    with pytest.raises(RateLimited) as error:
        LisSkins(TOKEN).search("AK", None)
    assert error.value.retry_after == 30


@pytest.mark.parametrize("reply", [
    requests.Timeout(f"slow {TOKEN}"), Response({}, 500), Response(None), Response({"data": [{}]}),
    Response([]),
])
def test_other_failures_are_api_errors_without_the_token(server, reply):
    server.reply = reply
    with pytest.raises(ApiError) as error:
        LisSkins(TOKEN).search("AK", None)
    assert TOKEN not in str(error.value)


def test_token_is_checked_on_an_endpoint_that_requires_it(server):
    LisSkins(TOKEN).check_token()
    assert server.calls[0][0] == "https://api.lis-skins.com/v1/user/balance"
    server.reply = Response({}, 401)
    with pytest.raises(AuthError):
        LisSkins(TOKEN).check_token()


def price(name, value, volume=20, week=None, version=None, quarter=None,
          week_volume=1):
    """Skinport sales of a skin."""
    volume = volume if value else 0
    return {"market_hash_name": name, "version": version,
            "last_7_days": {"median": week, "volume": week_volume if week else 0},
            "last_30_days": {"median": value, "volume": volume},
            "last_90_days": {"median": quarter or value, "volume": volume}}


def test_skinport_uses_lowest_known_version(server):
    server.reply = Response([price("K (FN)", None, version="Ruby"), price("K (FN)", 900, version="Phase 1"),
                             price("K (FN)", 700, version="Phase 2"), price("A", None)])
    skinport = Skinport()
    assert skinport.price("K (FN)") == 700
    assert skinport.price("A") is None
    assert skinport.price("unknown") is None
    assert skinport.names() == ["A", "K (FN)"]


def test_skinport_prices_are_cached_for_thirty_minutes(server):
    now = [1000.0]
    server.reply = Response([price("K", 900)])
    skinport = Skinport(clock=lambda: now[0])
    skinport.price("K")
    now[0] += 29 * 60
    skinport.price("K")
    assert len(server.calls) == 1
    server.reply = Response([price("K", 800)])
    now[0] += 2 * 60
    assert skinport.price("K") == 800


def test_skinport_keeps_old_prices_when_refresh_fails(server):
    now = [1000.0]
    server.reply = Response([price("K", 900)])
    skinport = Skinport(clock=lambda: now[0])
    skinport.price("K")
    now[0] += 31 * 60
    server.reply = Response({}, 500)
    assert skinport.price("K") == 900


def test_skinport_prices_older_than_two_hours_are_not_used(server):
    now = [1000.0]
    server.reply = Response([price("K", 900)])
    skinport = Skinport(clock=lambda: now[0])
    skinport.price("K")
    now[0] += 121 * 60
    server.reply = Response({}, 500)
    with pytest.raises(ApiError):
        skinport.price("K")
    assert skinport.names() == ["K"]


def test_failed_skinport_is_not_asked_again_at_once(server):
    now = [1000.0]
    server.reply = Response({}, 429)
    skinport = Skinport(clock=lambda: now[0])
    for _ in range(3):
        with pytest.raises(ApiError):
            skinport.price("K")
    assert len(server.calls) == 1
    now[0] += 61
    server.reply = Response([price("K", 900)])
    assert skinport.price("K") == 900


@pytest.mark.parametrize("name, page", [
    ("★ Butterfly Knife | Forest DDPAT (Field-Tested)",
     "%E2%98%85-butterfly-knife-forest-ddpat-field-tested"),
    ("StatTrak™ MAC-10 | Light Box (Factory New)", "stattrak-mac-10-light-box-factory-new"),
    ("M4A4 | 龍王 (Dragon King) (Field-Tested)", "m4a4-dragon-king-field-tested"),
    ("CS:GO Weapon Case 2", "cs-go-weapon-case-2"),
    ("Sticker | NBK- | Cologne 2015", "sticker-nbk-cologne-2015")])
def test_market_url(name, page):
    assert market_url(name) == f"https://lis-skins.com/market/csgo/{page}/"


def test_skinport_refusal_does_not_blame_the_token(server):
    server.reply = Response({}, 403)
    with pytest.raises(ApiError) as error:
        Skinport().price("K")
    assert "токен" not in str(error.value)


def listed(name, price, count):
    return {"name": name, "price": price, "count": count}


def test_price_list_has_price_and_count_of_every_skin(server):
    server.reply = Response([listed("A", 980.2, 130), listed("B", None, 0)])
    prices = PriceList()
    assert prices.quotes() == {"A": Quote(980.2, 130)}
    assert server.calls[0][0] == "https://lis-skins.com/market_export_json/csgo.json"


def test_price_list_is_refreshed_every_five_minutes(server):
    now = [1000.0]
    server.reply = Response([listed("A", 1, 1)])
    prices = PriceList(clock=lambda: now[0])
    prices.quotes()
    now[0] += 299
    prices.quotes()
    assert len(server.calls) == 1
    now[0] += 2
    server.reply = Response({}, 500)
    with pytest.raises(ApiError):
        prices.quotes()


def test_skinport_price_is_what_people_paid(server):
    server.reply = Response([
        price("Busy", 356, week=476, week_volume=5, quarter=372), price("Thin week", 50, week=90),
        price("Rare", 50, volume=9), price("Unsold", None)])
    skinport = Skinport()
    assert [skinport.price(n) for n in ("Busy", "Thin week", "Rare", "Unsold", "?")] == [
        476, 50, None, None, None]
    assert [skinport.low_price(n) for n in ("Busy", "Thin week", "Rare")] == [356, 50, None]
    assert server.calls[0][0] == "https://api.skinport.com/v1/sales/history"


def test_doppler_phases_have_their_own_prices(server):
    server.reply = Response([price("K | Doppler (Factory New)", 4000, version="Ruby"),
                             price("K | Doppler (Factory New)", 900, version="Phase 1")])
    skinport = Skinport()
    assert skinport.price("K | Doppler Ruby (Factory New)") == 4000
    assert skinport.price("K | Doppler (Factory New)") == 900
    assert skinport.names() == ["K | Doppler (Factory New)"]


def test_rare_pattern_does_not_price_the_ordinary_skin(server):
    server.reply = Response([price("Five | Case Hardened (Well-Worn)", 8, volume=3),
                             price("Five | Case Hardened (Well-Worn)", 26, version="Blue Gem")])
    assert Skinport().price("Five | Case Hardened (Well-Worn)") is None
