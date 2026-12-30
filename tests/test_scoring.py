import pytest
from datetime import date, timedelta

from skin_watcher.models import Deal, Listing, Reference, Sale, Watch, Quote, Sold
from skin_watcher.scoring import find_deals, find_offers, reference_price, steam_price

W = Watch(1, "AK", max_price=100)
WF = Watch(1, "AK", max_price=100, max_float=0.20)


def lot(price, fl=0.18, id=1):
    return Listing(id, "AK", price, fl, None)


def test_skinport_is_the_reference_without_history():
    assert reference_price(W, 30, [], []) == Reference(30, True)


def test_history_counts_only_from_seven_days():
    assert reference_price(W, 30, [25] * 6, []) == Reference(30, True)
    assert reference_price(W, 30, [25] * 7, []) == Reference(25, False)
    assert reference_price(W, None, [25] * 6, []) is None


def test_lower_of_skinport_and_history_wins():
    assert reference_price(W, 30, [40] * 7, []) == Reference(30, False)


def test_history_works_without_skinport():
    assert reference_price(W, None, [25] * 7, []) == Reference(25, False)


def test_float_watch_ignores_skinport():
    assert reference_price(WF, 30, [41] * 7, []) == Reference(41, False)


def test_float_watch_without_history_uses_ten_cheapest_matching_lots():
    lots = [lot(p) for p in range(52, 40, -1)]
    assert reference_price(WF, 30, [], lots) == Reference(45.5, True)
    assert reference_price(WF, 30, [], lots[:4]) is None


def test_lots_without_float_do_not_count_for_float_watch():
    lots = [lot(p) for p in (41, 42, 43, 44)] + [lot(1, None)]
    assert reference_price(WF, 30, [], lots) is None


def test_discount_boundary_is_inclusive():
    offers = find_offers(W, [lot(27), lot(27.01)], Reference(30, False))
    assert [o.listing.price for o in offers] == [27]
    assert round(offers[0].discount, 6) == 0.1


def test_max_price_and_float_limits_are_inclusive():
    watch = Watch(1, "AK", max_price=20, max_float=0.20)
    lots = [lot(20, 0.20), lot(20.01, 0.10), lot(10, 0.2001), lot(10, None)]
    offers = find_offers(watch, lots, Reference(100, False))
    assert [(o.listing.price, o.listing.float_value) for o in offers] == [(20, 0.20)]


def test_missing_float_is_fine_without_float_limit():
    assert len(find_offers(W, [lot(10, None)], Reference(30, False))) == 1


def test_without_reference_offers_have_no_discount():
    offers = find_offers(W, [lot(50), lot(101)], None)
    assert [(o.listing.price, o.discount) for o in offers] == [(50, None)]


def test_close_discounts_are_ordered_by_float():
    lots = [lot(80, 0.19), lot(81, 0.16), lot(85, 0.10)]
    offers = find_offers(W, lots, Reference(100, False))
    assert [o.listing.price for o in offers] == [81, 80, 85]


def test_missing_float_is_last_among_close_discounts():
    offers = find_offers(W, [lot(80, None), lot(81, 0.3)], Reference(100, False))
    assert [o.listing.price for o in offers] == [81, 80]


TODAY = date(2026, 12, 23)


def sale(days_ago, price, count=1):
    return Sale(TODAY - timedelta(days=days_ago), price, count)


def test_steam_price_is_the_weekly_median_of_purchases():
    assert steam_price([sale(1, 30, 1), sale(2, 40, 4), sale(20, 99, 50)], TODAY) == 40


def test_steam_price_falls_back_to_thirty_days():
    sales = [sale(1, 10, 4), sale(20, 50, 6), sale(40, 99, 50)]
    assert steam_price(sales, TODAY) == 50


def test_steam_price_needs_five_purchases():
    assert steam_price([sale(1, 10, 2), sale(20, 50, 2)], TODAY) is None
    assert steam_price([], TODAY) is None


def test_steam_price_lowers_the_reference():
    assert reference_price(W, 47.65, [], [], 33) == Reference(33, True)
    assert reference_price(W, 30, [25] * 7, [], 33) == Reference(25, False)
    assert reference_price(W, None, [], [], 33) == Reference(33, True)


def test_float_watch_ignores_steam():
    assert reference_price(WF, 30, [41] * 7, [], 10) == Reference(41, False)


def test_deals_are_the_skins_cheapest_against_their_usual_price():
    quotes = {"A": Quote(80, 3), "B": Quote(70, 1), "Same": Quote(97, 1), "Unknown": Quote(1, 1)}
    sold = {"A": Sold(100, 100, 100, 125), "B": Sold(110, 100, 100, 100),
            "Same": Sold(100, 100, 100, 100)}
    assert find_deals(quotes, sold.get) == [
        Deal("B", 70, 100, pytest.approx(0.3), pytest.approx(0.1)),
        Deal("A", 80, 100, pytest.approx(0.2), pytest.approx(-0.2))]
