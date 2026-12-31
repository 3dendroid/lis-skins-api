"""Decides what a skin normally costs and which listings are good offers."""

from datetime import date, timedelta
from statistics import median

from .models import Deal, Listing, Offer, Quote, Reference, Sale, Watch
from .weighted import weighted_median

MIN_HISTORY_DAYS = 7
SAMPLE_SIZE = 10
MIN_SAMPLE = 5
MIN_SALES = 5
CLOSE_DISCOUNT = 0.02
MIN_DEAL = 0.05
EPS = 1e-9


def float_matches(watch: Watch, listing: Listing) -> bool:
    if watch.max_float is None:
        return True
    return listing.float_value is not None and listing.float_value <= watch.max_float


def steam_price(sales: list[Sale], today: date) -> float | None:
    """What people paid on Steam in the last week, or month if there were few sales."""
    for days in (7, 30):
        recent = [(s.price, s.count) for s in sales if s.day > today - timedelta(days=days)]
        if sum(count for _, count in recent) >= MIN_SALES:
            return weighted_median(recent)
    return None


def reference_price(watch: Watch, skinport: float | None, history: list[float],
                    listings: list[Listing], steam: float | None = None) -> Reference | None:
    """`history` holds daily minimum prices, today excluded."""
    usual = median(history) if len(history) >= MIN_HISTORY_DAYS else None

    if watch.max_float is not None:
        # Skinport and Steam have one price for all floats, so they would understate the market here.
        if usual is not None:
            return Reference(usual, False)
        prices = sorted(x.price for x in listings if float_matches(watch, x))
        if len(prices) < MIN_SAMPLE:
            return None
        return Reference(median(prices[:SAMPLE_SIZE]), True)

    known = [p for p in (skinport, usual, steam) if p is not None]
    return Reference(min(known), usual is None) if known else None


def find_offers(watch: Watch, listings: list[Listing],
                reference: Reference | None) -> list[Offer]:
    suitable = [x for x in listings if x.price <= watch.max_price and float_matches(watch, x)]
    if reference is None:
        return [Offer(watch, x, None, None) for x in sorted(suitable, key=lambda x: x.price)]

    offers = [Offer(watch, x, reference, 1 - x.price / reference.price) for x in suitable]
    offers = [o for o in offers if o.discount >= watch.min_discount - EPS]
    return _ordered(offers)


def find_deals(quotes: dict[str, Quote], sold) -> list[Deal]:
    """Skins cheaper than their usual `sold(name)`, the biggest discount first."""
    deals = []
    for name, quote in quotes.items():
        usual = sold(name)
        # The careful estimate: a price that rose lately does not count.
        if usual and 1 - quote.price / usual.low >= MIN_DEAL - EPS:
            deals.append(Deal(name, quote.price, usual.low, 1 - quote.price / usual.low,
                              usual.now / usual.quarter - 1 if usual.quarter else 0.0))
    return sorted(deals, key=lambda d: -d.discount)


def _ordered(offers: list[Offer]) -> list[Offer]:
    """Biggest discount first; close discounts are ordered by float."""
    groups: list[list[Offer]] = []
    for offer in sorted(offers, key=lambda o: -o.discount):
        if groups and groups[-1][0].discount - offer.discount < CLOSE_DISCOUNT - EPS:
            groups[-1].append(offer)
        else:
            groups.append([offer])
    return [o for group in groups for o in sorted(group, key=_float_or_last)]


def _float_or_last(offer: Offer) -> float:
    value = offer.listing.float_value
    return value if value is not None else 2.0
