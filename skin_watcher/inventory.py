"""Items of a public Steam inventory."""

import json
import re
import threading
import time
from dataclasses import astuple
from datetime import datetime

from .api import ApiError, Forbidden, RateLimited, fetch
from .models import Item

ITEMS = "https://steamcommunity.com/inventory/{}/730/2"
PROFILE = "https://steamcommunity.com/id/{}"
PAGE_SIZE = 2000
FIRST_ACCOUNT = 76561197960265728
FRESH_SECONDS = 6 * 60 * 60
RETRY_SECONDS = 10 * 60
QUIET_SECONDS = 30 * 60  # doubles with every refusal, as asking again prolongs the limit
MAX_QUIET_SECONDS = 12 * 60 * 60
LIMITED = "Steam временно ограничил запросы, программа повторит сама после {:%H:%M %d.%m}"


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


def browser_url(link: str) -> str:
    return f"{ITEMS.format(steam_id(link))}?l=english&count={PAGE_SIZE}"


def download(account: str) -> list[Item]:
    pages, params = [], {"l": "english", "count": PAGE_SIZE}
    while True:
        try:
            page = fetch("Steam", ITEMS.format(account), headers={}, params=params).json()
            pages.append(page)
            if not page.get("more_items"):
                break
            params = {**params, "start_assetid": page["last_assetid"]}
        except Forbidden:
            raise ApiError("Инвентарь закрыт. Откройте его для всех в настройках "
                           "приватности Steam") from None
        except (AttributeError, KeyError, ValueError):
            raise ApiError("Steam: непонятный ответ") from None
    return parse(pages)


def parse_copied(text: str) -> list[Item]:
    """The page of `browser_url`, copied as text; browsers may add words of their own."""
    try:
        page = json.loads(text[text.index("{"):text.rindex("}") + 1], strict=False)
        if "assets" not in page:
            raise ValueError
    except ValueError:
        raise ApiError("Скопирован не инвентарь. На открывшейся странице нажмите "
                       "Ctrl+A, затем Ctrl+C") from None
    return parse([page])


def parse(pages: list[dict]) -> list[Item]:
    """Items that can be sold; medals and coins are left out."""
    counts: dict[tuple, int] = {}
    kinds: dict[tuple, dict] = {}
    items: dict[str, Item] = {}
    try:
        for page in pages:
            for asset in page.get("assets", []):
                key = asset["classid"], asset["instanceid"]
                counts[key] = counts.get(key, 0) + int(asset["amount"])
            for kind in page.get("descriptions", []):
                kinds[kind["classid"], kind["instanceid"]] = kind
        for key, count in counts.items():
            kind = kinds.get(key)
            if kind and kind.get("marketable"):
                name = kind["market_hash_name"]
                known = items[name].count if name in items else 0
                items[name] = Item(name, known + count, kind.get("icon_url", ""))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ApiError("Steam: непонятный ответ") from None
    return list(items.values())


class Inventory:
    """Keeps the items in the store.

    Steam limits requests by address for a long time, so it is asked rarely, and a refusal
    or a restart of the app must not lose the known items.
    """

    def __init__(self, store, clock=time.time):
        self._store, self._clock = store, clock
        self._retry_at = 0.0
        self._problem = ""
        self._link = ""
        self._lock = threading.Lock()

    def items(self, link: str, force: bool = False) -> tuple[list[Item], str]:
        """The items and a note if they could not be refreshed. `force` is the user's click."""
        with self._lock:
            now = self._clock()
            if link != self._link:
                self._link, self._retry_at, self._problem = link, 0.0, ""
            saved = json.loads(self._store.get("steam_items", "{}"))
            if saved.get("link") != link:
                saved = None
            quiet_until = float(self._store.get("steam_quiet_until", "0"))
            due = force or saved is None or now - saved["time"] >= FRESH_SECONDS
            if due and now < quiet_until:
                self._problem = LIMITED.format(datetime.fromtimestamp(quiet_until))
            elif due and (force or now >= self._retry_at):
                try:
                    items = download(steam_id(link))
                except RateLimited:
                    refusals = int(self._store.get("steam_refusals", "0"))
                    self._store.set("steam_refusals", str(refusals + 1))
                    quiet_until = now + min(QUIET_SECONDS * 2 ** refusals, MAX_QUIET_SECONDS)
                    self._store.set("steam_quiet_until", str(quiet_until))
                    self._problem = LIMITED.format(datetime.fromtimestamp(quiet_until))
                except ApiError as error:
                    self._retry_at, self._problem = now + RETRY_SECONDS, str(error)
                else:
                    self._problem = ""
                    self._store.set("steam_refusals", "0")
                    saved = self._save(link, now, items)
            if saved is None:
                raise ApiError(self._problem)
            note = self._problem and (
                f"{self._problem}. Показаны предметы от "
                f"{datetime.fromtimestamp(saved['time']):%d.%m %H:%M}")
            return [Item(*item) for item in saved["items"]], note

    def paste(self, link: str, text: str) -> None:
        """Takes the items the user copied from the browser."""
        items = parse_copied(text)
        with self._lock:
            self._save(link, self._clock(), items)
            self._problem = ""

    def _save(self, link: str, now: float, items: list[Item]) -> dict:
        saved = {"link": link, "time": now, "items": [astuple(i) for i in items]}
        self._store.set("steam_items", json.dumps(saved))
        return saved
