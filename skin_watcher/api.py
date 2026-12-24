"""Read-only clients for the LIS-SKINS and Skinport price APIs."""

import re
import threading
import time
import urllib.parse

import requests

from .models import Listing, Quote

LIS_SKINS = "https://api.lis-skins.com/v1"
PRICE_LIST = "https://lis-skins.com/market_export_json/csgo.json"
SKINPORT = "https://api.skinport.com/v1/sales/history"
TIMEOUT = 15
CACHE_SECONDS = 30 * 60
LIST_CACHE_SECONDS = 5 * 60
RETRY_SECONDS = 60
MIN_SOLD = 10  # sales in a month
MIN_SOLD_WEEK = 5
MAX_AGE_SECONDS = 2 * 60 * 60


class ApiError(Exception):
    pass


class AuthError(ApiError):
    pass


class Forbidden(ApiError):
    pass


class RateLimited(ApiError):
    def __init__(self, site: str, retry_after: int):
        super().__init__(f"{site}: слишком много запросов")
        self.retry_after = retry_after


def fetch(site: str, url: str, headers: dict, params: dict | None = None):
    # `from None`: request errors may quote headers and URLs, keep them out of messages.
    try:
        response = requests.get(url, headers=headers, params=params, timeout=TIMEOUT)
    except requests.RequestException:
        raise ApiError(f"{site}: нет связи") from None
    if response.status_code in (401, 403) and "Authorization" in headers:
        raise AuthError(f"{site}: доступ отклонён, проверьте токен")
    if response.status_code == 429:
        retry = response.headers.get("retry-after", "")
        raise RateLimited(site, int(retry) if retry.isdigit() else 60)
    if response.status_code in (401, 403):
        raise Forbidden(f"{site}: ошибка сервера {response.status_code}")
    if response.status_code != 200:
        raise ApiError(f"{site}: ошибка сервера {response.status_code}")
    return response


def _get(site: str, url: str, headers: dict, params: dict | None = None):
    try:
        return fetch(site, url, headers, params).json()
    except ValueError:
        raise ApiError(f"{site}: непонятный ответ") from None


class LisSkins:
    def __init__(self, token: str):
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    def search(self, name: str, max_float: float | None) -> list[Listing]:
        """The 200 cheapest listings of a skin."""
        params = {"game": "csgo", "names[]": [name], "sort_by": "lowest_price"}
        if max_float is not None:
            params["float_to"] = max_float
        body = _get("LIS-SKINS", f"{LIS_SKINS}/market/search",
                    headers=self._headers, params=params)
        try:
            return [_listing(item) for item in body["data"]]
        except (KeyError, TypeError, ValueError):
            raise ApiError("LIS-SKINS: непонятный ответ") from None

    def check_token(self) -> None:
        """Search answers without a valid token, so ask for something that needs one."""
        _get("LIS-SKINS", f"{LIS_SKINS}/user/balance", headers=self._headers)


def _listing(item: dict) -> Listing:
    raw_float = item.get("item_float")
    return Listing(item["id"], item["name"], float(item["price"]),
                   None if raw_float is None else float(raw_float), item.get("unlock_at"))


class PriceList:
    """Lowest LIS-SKINS price of every skin on sale, from one public file."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._quotes: dict[str, Quote] = {}
        self._expires: float | None = None
        self._lock = threading.Lock()

    def quotes(self) -> dict[str, Quote]:
        with self._lock:
            if self._expires is None or self._clock() >= self._expires:
                body = _get("LIS-SKINS", PRICE_LIST, headers={"Accept": "application/json"})
                try:
                    self._quotes = {x["name"]: Quote(float(x["price"]), x["count"])
                                    for x in body if x["price"] is not None}
                except (KeyError, TypeError, ValueError):
                    raise ApiError("LIS-SKINS: непонятный ответ") from None
                self._expires = self._clock() + LIST_CACHE_SECONDS
            return self._quotes


class Skinport:
    """What people paid for every skin lately, downloaded at once and cached."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._prices: dict[str, tuple[float, float] | None] = {}
        self._phases: set[str] = set()
        self._loaded_at = 0.0
        self._next_load: float | None = None
        self._error: ApiError | None = None
        self._lock = threading.Lock()

    def price(self, name: str) -> float | None:
        """What the skin costs now."""
        return self._known(name)[0]

    def low_price(self, name: str) -> float | None:
        """A careful estimate: a price that rose lately does not count."""
        return self._known(name)[1]

    def _known(self, name: str) -> tuple[float | None, float | None]:
        prices = self._load()
        if self._error and self._clock() - self._loaded_at > MAX_AGE_SECONDS:
            raise ApiError(str(self._error))
        return prices.get(name) or (None, None)

    def names(self) -> list[str]:
        return sorted(self._load().keys() - self._phases)

    def _load(self) -> dict[str, tuple[float, float] | None]:
        with self._lock:
            if self._next_load is None or self._clock() >= self._next_load:
                try:
                    self._prices = self._download()
                    self._error = None
                    self._loaded_at = self._clock()
                    self._next_load = self._clock() + CACHE_SECONDS
                except ApiError as error:
                    self._error = error
                    self._next_load = self._clock() + RETRY_SECONDS
            if self._error and not self._prices:
                raise ApiError(str(self._error))
            return self._prices

    def _download(self) -> dict[str, tuple[float, float] | None]:
        body = _get("Skinport", SKINPORT, headers={"Accept-Encoding": "br"},
                    params={"app_id": 730, "currency": "USD"})
        prices: dict[str, tuple[float, float] | None] = {}
        phases = set()
        cheapest: dict[str, tuple[float, float] | None] = {}  # phase, for names sold only by phase
        try:
            for item in body:
                name, price = item["market_hash_name"], _sold_prices(item)
                if item["version"]:  # LIS-SKINS writes it as "Doppler Ruby (Factory New)"
                    phase = name.replace(" (", f" {item['version']} (")
                    prices[phase] = price
                    phases.add(phase)
                    known = cheapest.get(name)
                    if known is None or (price is not None and price < known):
                        cheapest[name] = price
                else:
                    prices[name] = price
        except (KeyError, TypeError):
            raise ApiError("Skinport: непонятный ответ") from None
        self._phases = phases
        return cheapest | prices


def _sold_prices(item: dict) -> tuple[float, float] | None:
    """The current price and the lowest of the week, month and quarter medians."""
    if item["last_30_days"]["volume"] < MIN_SOLD:
        return None
    week, month = item["last_7_days"], item["last_30_days"]
    current = (week if week["volume"] >= MIN_SOLD_WEEK else month)["median"]
    medians = [item[f"last_{days}_days"]["median"] for days in (7, 30, 90)]
    return current, min(p for p in medians if p is not None)


def market_url(name: str) -> str:
    """Follows the addresses in the LIS-SKINS price list."""
    slug = re.sub(r"[|()™?龍王]", "", name.lower())
    slug = re.sub(r"[\s:-]+", "-", slug)
    return f"https://lis-skins.com/market/csgo/{urllib.parse.quote(slug)}/"
