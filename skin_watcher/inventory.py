"""Items of a public Steam inventory."""

import re
import threading
import time

from .api import ApiError, Forbidden, fetch
from .models import Item

ITEMS = "https://steamcommunity.com/inventory/{}/730/2"
PROFILE = "https://steamcommunity.com/id/{}"
PAGE_SIZE = 2000
FIRST_ACCOUNT = 76561197960265728
FRESH_SECONDS = 30 * 60
RETRY_SECONDS = 10 * 60


def steam_id(link: str) -> str:
    """Accepts a profile link, a trade link, a profile name or the number itself."""
    link = link.strip()
    if trade := re.search(r"[?&]partner=(\d+)", link):
        return str(int(trade[1]) + FIRST_ACCOUNT)
    if number := re.search(r"(?:^|/profiles/)(\d{17})(?:/|\?|$)", link):
        return number[1]
    name = re.fullmatch(r"(?:.*/id/)?([\w-]+)(?:[/?].*)?", link)
    if name is None:
        raise ApiError("Это не похоже на ссылку на профиль Steam")
    page = fetch("Steam", PROFILE.format(name[1]), headers={}, params={"xml": 1}).text
    found = re.search(r"<steamID64>(\d+)</steamID64>", page)
    if found is None:
        raise ApiError("Профиль Steam не найден, проверьте ссылку")
    return found[1]


def download(account: str) -> list[Item]:
    """Items that can be sold; medals and coins are left out."""
    counts: dict[tuple, int] = {}
    kinds: dict[tuple, dict] = {}
    params = {"l": "english", "count": PAGE_SIZE}
    while True:
        try:
            body = fetch("Steam", ITEMS.format(account), headers={}, params=params).json()
        except Forbidden:
            raise ApiError("Инвентарь закрыт. Откройте его для всех в настройках "
                           "приватности Steam") from None
        except ValueError:
            raise ApiError("Steam: непонятный ответ") from None
        try:
            for asset in body.get("assets", []):
                key = asset["classid"], asset["instanceid"]
                counts[key] = counts.get(key, 0) + int(asset["amount"])
            for kind in body.get("descriptions", []):
                kinds[kind["classid"], kind["instanceid"]] = kind
            if not body.get("more_items"):
                break
            params = {**params, "start_assetid": body["last_assetid"]}
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ApiError("Steam: непонятный ответ") from None

    items: dict[str, Item] = {}
    for key, count in counts.items():
        kind = kinds.get(key)
        if kind and kind.get("marketable"):
            name = kind["market_hash_name"]
            known = items[name].count if name in items else 0
            items[name] = Item(name, known + count, kind.get("icon_url", ""))
    return list(items.values())


class Inventory:
    """Steam quickly refuses frequent requests, so items are kept for half an hour."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._link: str | None = None
        self._items: list[Item] | None = None
        self._error: ApiError | None = None
        self._next_load = 0.0
        self._lock = threading.Lock()

    def items(self, link: str) -> list[Item]:
        with self._lock:
            if link != self._link:
                self._link, self._items, self._next_load = link, None, 0.0
            if self._clock() >= self._next_load:
                try:
                    self._items, self._error = download(steam_id(link)), None
                    self._next_load = self._clock() + FRESH_SECONDS
                except ApiError as error:
                    self._error = error
                    self._next_load = self._clock() + RETRY_SECONDS
            if self._items is None:
                raise ApiError(str(self._error))
            return self._items
