"""One pass over the watch list."""

from dataclasses import dataclass, field
from datetime import date

from .api import ApiError, AuthError, RateLimited
from .models import Drop, Listing, Offer, Reference, Watch
from .scoring import find_offers, float_matches, reference_price, steam_price

MAX_INTERVAL = 60 * 60


@dataclass
class WatchResult:
    watch: Watch
    offers: list[Offer] = field(default_factory=list)
    lowest: Listing | None = None
    error: str | None = None
    reference: Reference | None = None
    drop: Drop | None = None  # against last week; the price may also have risen


@dataclass
class CheckResult:
    results: list[WatchResult] = field(default_factory=list)
    auth_failed: bool = False
    rate_limited: bool = False
    warning: str | None = None


class Checker:
    def __init__(self, store, lis, skinport, steam):
        self._store, self._lis, self._skinport, self._steam = store, lis, skinport, steam

    def run(self, today: date) -> CheckResult:
        check = CheckResult()
        for watch in self._store.watches():
            try:
                check.results.append(self._check(watch, today, check))
            except AuthError:
                if not self._token_works():
                    check.auth_failed = True
                    break
                check.results.append(WatchResult(watch, error="LIS-SKINS отклонил запрос"))
            except RateLimited:
                check.rate_limited = True
                break
            except ApiError as error:
                check.results.append(WatchResult(watch, error=str(error)))
            except Exception as error:  # one skin must not spoil the check of the others
                check.results.append(WatchResult(watch, error=f"Ошибка: {type(error).__name__}"))
        return check

    def _token_works(self) -> bool:
        """A refused search may be a network block rather than a bad token."""
        try:
            self._lis.check_token()
        except AuthError:
            return False
        except ApiError:
            pass
        return True

    def _check(self, watch: Watch, today: date, check: CheckResult) -> WatchResult:
        listings = self._lis.search(watch.name, watch.max_float)
        matching = [x for x in listings if float_matches(watch, x)]
        lowest = min(matching, key=lambda x: x.price, default=None)
        if lowest:
            self._store.record_min(watch, today, lowest.price)

        skinport = steam = None
        if watch.max_float is None:
            try:
                skinport = self._skinport.price(watch.name)
            except ApiError as error:
                check.warning = str(error)
            try:
                steam = steam_price(self._steam.sales(watch.name), today)
            except ApiError as error:
                check.warning = check.warning or str(error)

        history = self._store.daily_minima(watch, today)
        reference = reference_price(watch, skinport, history, listings, steam)
        offers = find_offers(watch, listings, reference)
        before = self._store.week_ago(watch, today)
        drop = Drop(watch.name, lowest.price, before) if lowest and before else None
        return WatchResult(watch, offers, lowest, reference=reference, drop=drop)


def next_interval(base: int, current: int, result: CheckResult) -> int:
    return max(base, min(current * 2, MAX_INTERVAL)) if result.rate_limited else base
