"""Daily sale prices from Steam Community Market pages.

Steam has no public API for this. The data is embedded in the page of a skin,
so this may need a fix whenever Steam changes the page.
"""

import json
import threading
import time
import urllib.parse
from datetime import datetime, date, timedelta, timezone

from .api import ApiError, fetch
from .models import Sale
from .weighted import weighted_median

PAGE = "https://steamcommunity.com/market/listings/730/"
DAYS = 90
FRESH_SECONDS = 6 * 60 * 60
MAX_AGE_SECONDS = 3 * 24 * 60 * 60
RETRY_SECONDS = 10 * 60
USD = 1


def parse_page(text: str, name: str) -> list[tuple[float, float, int]]:
    """(time, median price, purchases) for each period with sales."""
    # The data is JSON nested in JavaScript strings, so its quotes are escaped several times.
    key = f'"pricehistory",730,"{name}"'
    for _ in range(4):
        end = text.find(key)
        if end >= 0:
            break
        text = text.replace("\\\\", "\0").replace('\\"', '"').replace("\0", "\\")
    start = text.rfind('{"ecurrency":', 0, max(end, 0))
    if start < 0:
        raise ApiError("Steam: не нашёл историю цен")
    try:
        data = json.JSONDecoder().raw_decode(text, start)[0]
        if data["ecurrency"] != USD:
            raise ApiError("Steam: цены не в долларах")
        return [(p["time"], p["price_median"], p["purchases"]) for p in data["prices"]]
    except (KeyError, TypeError, ValueError):
        raise ApiError("Steam: непонятный ответ") from None


def by_day(points: list[tuple[float, float, int]], first: date) -> list[Sale]:
    days: dict[date, list[tuple[float, int]]] = {}
    for moment, price, count in points:
        day = datetime.fromtimestamp(moment, timezone.utc).date()
        if day >= first:
            days.setdefault(day, []).append((price, count))
    return [Sale(day, round(weighted_median(values), 2), sum(c for _, c in values))
            for day, values in sorted(days.items())]


class Steam:
    """Keeps downloaded sales in the store: the pages are several megabytes each."""

    def __init__(self, store, clock=time.time):
        self._store, self._clock = store, clock
        self._quiet_until = 0.0
        self._failed: dict[str, tuple[float, str]] = {}
        self._reason = ""
        self._lock = threading.Lock()

    def sales(self, name: str) -> list[Sale]:
        with self._lock:
            now = self._clock()
            saved = self._store.steam_sales(name)
            if saved and now - saved[0] < FRESH_SECONDS:
                return saved[1]
            try:
                return self._download(name, now)
            except ApiError:
                if saved and now - saved[0] < MAX_AGE_SECONDS:
                    return saved[1]
                raise

    def _download(self, name: str, now: float) -> list[Sale]:
        if now < self._quiet_until:
            raise ApiError(self._reason)
        retry_at, reason = self._failed.get(name, (0.0, ""))
        if now < retry_at:
            raise ApiError(reason)
        try:
            text = fetch("Steam", PAGE + urllib.parse.quote(name), headers={}).text
        except ApiError as error:
            self._quiet_until, self._reason = now + RETRY_SECONDS, str(error)
            raise
        try:
            points = parse_page(text, name)
        except ApiError as error:
            self._failed[name] = (now + FRESH_SECONDS, str(error))
            raise
        today = datetime.fromtimestamp(now, timezone.utc).date()
        sales = by_day(points, today - timedelta(days=DAYS))
        self._store.save_steam_sales(name, now, sales)
        return sales
