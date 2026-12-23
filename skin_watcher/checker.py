"""One pass over the watch list."""

from dataclasses import dataclass, field
from datetime import date

from .api import ApiError, AuthError, RateLimited
from .models import Listing, Offer, Watch
from .scoring import find_offers, float_matches, reference_price


@dataclass
class WatchResult:
    watch: Watch
    offers: list[Offer] = field(default_factory=list)
    lowest: Listing | None = None
    error: str | None = None


@dataclass
class CheckResult:
    results: list[WatchResult] = field(default_factory=list)
    notify: list[Offer] = field(default_factory=list)
    auth_failed: bool = False
    rate_limited: bool = False
    warning: str | None = None


class Checker:
    def __init__(self, store, lis, skinport):
        self._store, self._lis, self._skinport = store, lis, skinport

    def run(self, today: date) -> CheckResult:
        check = CheckResult()
        for watch in self._store.watches():
            try:
                check.results.append(self._check(watch, today, check))
            except AuthError:
                check.auth_failed = True
                break
            except RateLimited:
                check.rate_limited = True
                break
            except ApiError as error:
                check.results.append(WatchResult(watch, error=str(error)))
        return check

    def _check(self, watch: Watch, today: date, check: CheckResult) -> WatchResult:
        listings = self._lis.search(watch.name, watch.max_float)
        matching = [x for x in listings if float_matches(watch, x)]
        lowest = min(matching, key=lambda x: x.price, default=None)
        if lowest:
            self._store.record_min(watch.id, today, lowest.price)

        skinport_min = None
        if watch.max_float is None:
            try:
                skinport_min = self._skinport.min_price(watch.name)
            except ApiError as error:
                check.warning = str(error)

        history = self._store.daily_minima(watch.id, today)
        offers = find_offers(watch, listings,
                             reference_price(watch, skinport_min, history, listings))
        check.notify += [o for o in offers if o.discount is not None
                         and self._store.claim_notification(o.listing.id, o.listing.price)]
        return WatchResult(watch, offers, lowest)


def next_interval(base: int, current: int, result: CheckResult) -> int:
    return current * 2 if result.rate_limited else base
