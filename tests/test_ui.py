import sqlite3
import threading
from dataclasses import replace
from datetime import date, timedelta

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from skin_watcher import images, ui
from skin_watcher.api import ApiError, AuthError
from skin_watcher.checker import CheckResult, WatchResult
from skin_watcher.models import Deal, Drop, Item, Listing, Offer, Owned, Quote, Reference, Sale, Watch
from skin_watcher.price_chart import PriceChart
from skin_watcher.storage import Store
from skin_watcher.ui import BrowserDialog, MainWindow, SettingsDialog, WatchDialog, run_in_background

NAME = "AK-47 | Redline (Field-Tested)"
OTHER = "AK-47 | Fire Serpent (Minimal Wear)"


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


class FakeTelegram:
    def __init__(self):
        self.has_token = self.ready = False
        self.calls = []

    def connect(self, token):
        self.calls.append(token)
        self.has_token = self.ready = True

    def disconnect(self):
        self.calls.append("off")


class FakeServices:
    def __init__(self):
        self.token, self.result, self.token_error = "t", CheckResult(), None
        self.steam_error = self.quote_error = None
        self.quotes = {OTHER: Quote(980.2, 130)}
        self.sold, self.found, self.owned = {}, [], []
        self.lots, self.update, self.owned_note = [], None, ""
        self.telegram = FakeTelegram()

    def listings(self, name):
        if isinstance(self.lots, Exception):
            raise self.lots
        return self.lots

    def newer_version(self):
        return self.update

    def inventory(self, link, force):
        if isinstance(self.owned, Exception):
            raise self.owned
        return self.owned, self.owned_note

    def inventory_url(self, link):
        return f"https://steam/{link}"

    def paste_inventory(self, link, text):
        if text != "good":
            raise ApiError("не инвентарь")
        self.owned = [Owned(Item("Case", 1, ""), 1, 1)]

    def sold_price(self, name):
        return self.sold.get(name)

    def deals(self):
        if isinstance(self.found, Exception):
            raise self.found
        return self.found

    def quote(self, name):
        if self.quote_error:
            raise self.quote_error
        return self.quotes.get(name)

    def steam_sales(self, name):
        if self.steam_error:
            raise self.steam_error
        return [Sale(date.today(), 40, 5)]

    def has_token(self):
        return bool(self.token)

    def names(self):
        return [NAME, OTHER]

    def check(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def check_token(self, token):
        if self.token_error:
            raise self.token_error

    def save_token(self, token):
        self.token = token


class Runner:
    """Stands in for background threads: jobs run when the test says so."""
    def __init__(self):
        self.jobs = []

    def __call__(self, job, on_done, on_fail):
        self.jobs.append((job, on_done, on_fail))

    def checks(self):
        return [job for job in self.jobs if job[0].__name__ == "check"]

    def finish(self):
        jobs, self.jobs = self.jobs, []
        for job, on_done, on_fail in jobs:
            try:
                value = job()
            except Exception as error:
                on_fail(error)
            else:
                on_done(value)


@pytest.fixture
def setup(app, tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "image_url", lambda name: None)
    store = Store(tmp_path / "test.db")
    watch = store.save_watch(Watch(None, NAME, 26, 0.2))
    services, runner = FakeServices(), Runner()
    window = MainWindow(store, services, run=runner)
    runner.finish()
    runner.finish()  # the chart is refreshed after the check
    yield window, store, services, runner, watch
    window.deleteLater()


def offer(watch, price=24.10, market=29.50, preliminary=False, unlock=None, id=1):
    return Offer(watch, Listing(id, NAME, price, 0.16, unlock),
                 Reference(market, preliminary), 1 - price / market)


def text(window):
    labels = [x.text() for x in window.findChildren(QLabel) if x.isVisibleTo(window)]
    tabs = [window.tabs.tabText(i) for i in range(window.tabs.count())]
    return "\n".join(labels + tabs)


def check(window, services, runner, result):
    services.result = result
    window.start_check()
    runner.finish()
    QApplication.sendPostedEvents(None, 52)  # DeferredDelete: drop the replaced cards


def test_offer_card(setup):
    window, _, services, runner, watch = setup
    check(window, services, runner, CheckResult([WatchResult(watch, [offer(watch)])]))
    for part in (NAME, "$24.10", "рынок $29.50", "−18%", "float 0.16", "без блокировки"):
        assert part in text(window)
    assert "предварительно" not in text(window)


def test_preliminary_and_locked_offer(setup):
    window, _, services, runner, watch = setup
    item = offer(watch, preliminary=True, unlock="2026-12-29T07:00:00.000000Z")
    check(window, services, runner, CheckResult([WatchResult(watch, [item])]))
    assert "предварительно" in text(window)
    assert "блокировка до 29.12" in text(window)


def test_offer_without_market_price(setup):
    window, _, services, runner, watch = setup
    item = Offer(watch, Listing(1, NAME, 24, 0.16, None), None, None)
    check(window, services, runner, CheckResult([WatchResult(watch, [item])]))
    assert "рыночная цена неизвестна" in text(window)


def test_no_offers_shows_lowest_prices(setup):
    window, _, services, runner, watch = setup
    lowest = Listing(1, NAME, 41.17, 0.18, None)
    check(window, services, runner, CheckResult(
        [WatchResult(watch, [], lowest, reference=Reference(43.94, True))]))
    assert "Выгодных лотов нет" in text(window)
    assert "сейчас от $41.17, рынок $43.94" in text(window)


def test_many_offers_are_shortened(setup):
    window, _, services, runner, watch = setup
    items = [offer(watch, id=i) for i in range(12)]
    check(window, services, runner, CheckResult([WatchResult(watch, items)]))
    assert text(window).count("$24.10") == 5
    assert "ещё 7" in text(window)


def test_open_button(setup, monkeypatch):
    window, _, services, runner, watch = setup
    opened = []
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    check(window, services, runner, CheckResult([WatchResult(watch, [offer(watch)])]))
    next(b for b in window.findChildren(QPushButton) if b.text() == "Открыть").click()
    assert opened == ["https://lis-skins.com/market/csgo/ak-47-redline-field-tested/"]


@pytest.mark.parametrize("failure", [
    lambda w: CheckResult([WatchResult(w, error="LIS-SKINS: нет связи")]),
    lambda w: RuntimeError("boom"),
])
def test_failed_check_keeps_old_offers_as_outdated(setup, failure):
    window, _, services, runner, watch = setup
    check(window, services, runner, CheckResult([WatchResult(watch, [offer(watch)])]))
    assert "устарело" not in text(window)
    check(window, services, runner, failure(watch))
    assert "$24.10" in text(window)
    assert "устарело" in text(window)
    assert "нет связи" in window.status_text() or "Ошибка" in window.status_text()
    assert window.timer.isActive()


def test_rejected_token_stops_checks_until_a_good_one(setup):
    window, _, services, runner, _ = setup
    check(window, services, runner, CheckResult(auth_failed=True))
    assert not window.timer.isActive()
    assert "токен" in text(window)

    services.token_error = AuthError("x")
    window.apply_token("bad")
    runner.finish()
    assert services.token == "t"
    assert not window.timer.isActive()

    services.token_error, services.result = None, CheckResult()
    window.apply_token("good")
    runner.finish()
    runner.finish()
    assert services.token == "good"
    assert window.timer.isActive()


def test_token_is_not_called_wrong_when_the_network_is_down(setup):
    window, _, services, runner, _ = setup
    services.token_error = ApiError("LIS-SKINS: нет связи")
    window.apply_token("good")
    runner.finish()
    assert "нет связи" in window.status_text()


def test_skin_deleted_during_a_check(setup):
    window, store, services, runner, watch = setup
    heard = []
    window.notify.connect(heard.append)
    item = offer(watch)
    services.result = CheckResult([WatchResult(watch, [item])])
    window.start_check()
    window.delete_watch(watch)
    runner.finish()
    assert heard == []
    assert "$24.10" not in text(window)


def test_check_does_not_start_twice(setup):
    window, _, _, runner, _ = setup
    window.start_check()
    window.start_check()
    assert len(runner.checks()) == 1


def test_list_changed_during_a_check_is_checked_again(setup):
    window, _, _, runner, _ = setup
    window.start_check()
    window.save_watch(Watch(None, NAME, 10))
    runner.finish()
    assert len(runner.checks()) == 1


def test_new_offers_are_announced_together(setup):
    window, _, services, runner, watch = setup
    heard = []
    window.notify.connect(heard.append)
    items = [offer(watch), offer(watch, id=2)]
    check(window, services, runner, CheckResult([WatchResult(watch, items)]))
    assert heard == [items]
    check(window, services, runner, CheckResult([WatchResult(watch, items)]))
    assert heard == [items]


def test_offer_without_market_price_is_not_announced(setup):
    window, _, services, runner, watch = setup
    heard = []
    window.notify.connect(heard.append)
    item = Offer(watch, Listing(1, NAME, 24, 0.16, None), None, None)
    check(window, services, runner, CheckResult([WatchResult(watch, [item])]))
    assert heard == []


def test_offer_is_announced_after_the_skin_was_edited_during_a_check(setup):
    window, store, services, runner, watch = setup
    heard = []
    window.notify.connect(heard.append)
    services.result = CheckResult([WatchResult(watch, [offer(watch)])])
    window.start_check()
    edited = replace(watch, max_price=30)
    window.save_watch(edited)
    runner.finish()
    assert heard == []
    services.result = CheckResult([WatchResult(edited, [offer(edited)])])
    runner.finish()
    assert heard == [[offer(edited)]]


def test_stopped_checks_are_announced(setup):
    window, _, services, runner, _ = setup
    heard = []
    window.stopped.connect(heard.append)
    check(window, services, runner, CheckResult(auth_failed=True))
    assert heard == ["LIS-SKINS не принял токен"]


def test_failure_while_showing_results_does_not_stop_checks(setup, monkeypatch):
    window, store, services, runner, watch = setup

    def locked():
        raise sqlite3.OperationalError("database is locked")

    services.result = CheckResult([WatchResult(watch, [offer(watch)])])
    window.start_check()
    with monkeypatch.context() as patch:
        patch.setattr(store, "watches", locked)
        runner.finish()
    assert window.timer.isActive()
    assert "OperationalError" in window.status_text()
    window.start_check()
    assert len(runner.checks()) == 1


def test_old_check_does_not_reject_a_new_token(setup):
    window, _, services, runner, _ = setup
    services.result = CheckResult(auth_failed=True)
    window.start_check()
    window.apply_token("good")
    old_check, token_check = runner.jobs
    runner.jobs = [token_check]
    runner.finish()
    runner.jobs = [old_check]
    runner.finish()
    assert "не принял" not in text(window)
    services.result = CheckResult()
    assert len(runner.checks()) == 1
    runner.finish()
    assert window.timer.isActive()


def test_manual_checks_do_not_lengthen_the_wait(setup):
    window, _, services, runner, _ = setup
    for _ in range(4):
        check(window, services, runner, CheckResult(rate_limited=True))
    assert window.timer.interval() == 600_000
    window.timer.timeout.emit()
    runner.finish()
    assert window.timer.interval() == 1_200_000


def test_rate_limit_slows_checks_down(setup):
    window, _, services, runner, _ = setup
    check(window, services, runner, CheckResult(rate_limited=True))
    assert window.timer.interval() == 600_000
    check(window, services, runner, CheckResult())
    assert window.timer.interval() == 300_000


def test_chart_shows_the_selected_skin(setup):
    window, store, services, runner, watch = setup
    assert window.chart.sales == [Sale(date.today(), 40, 5)]
    store.record_min(watch, date.today(), 41.17)
    check(window, services, runner, CheckResult())
    assert window.chart.lows == [(date.today(), 41.17)]
    assert window.chart.max_price == 26

    other = store.save_watch(Watch(None, "Other", 5))
    window.save_watch(other)
    window.select(other)
    assert window.chart.sales == []
    runner.finish()
    assert window.chart.sales == [Sale(date.today(), 40, 5)]
    assert window.chart.max_price == 5


def test_chart_ignores_an_answer_for_another_skin(setup):
    window, store, _, runner, watch = setup
    other = store.save_watch(Watch(None, "Other", 5))
    window.save_watch(other)
    runner.finish()
    window.select(other)
    late, runner.jobs = runner.jobs, []
    window.select(watch)
    runner.finish()
    runner.jobs = [(lambda: [Sale(date.today(), 1, 1)], *late[-1][1:])]
    runner.finish()
    assert window.chart.sales == [Sale(date.today(), 40, 5)]


def test_chart_explains_missing_steam_prices(setup):
    window, store, services, runner, _ = setup
    services.steam_error = ApiError("Steam: нет связи")
    other = store.save_watch(Watch(None, "Other", 5))
    window.save_watch(other)
    window.select(other)
    runner.finish()
    assert "Steam: нет связи" in text(window)


def test_skin_card_is_hidden_without_skins(setup):
    window, _, _, _, watch = setup
    assert window.chart.isVisibleTo(window)
    window.delete_watch(watch)
    assert not window.chart.isVisibleTo(window)


def test_chart_tooltip(app):
    today = date.today()
    chart = PriceChart()
    chart.show_prices([Sale(today, 40, 3)], [(today, 41.17)], 50, today)
    assert chart.tooltip(today) == [f"{today:%d.%m.%Y}", "Steam $40.00, продаж: 3",
                                    "LIS-SKINS от $41.17"]
    assert chart.tooltip(today - timedelta(days=5)) == []


@pytest.mark.parametrize("sales, lows", [
    ([], []), ([Sale(date.today(), 40, 3)], []), ([], [(date.today(), 41)]),
    ([Sale(date.today() - timedelta(days=i), 40, 1) for i in range(90, -1, -1)], [])])
def test_chart_draws_any_amount_of_data(app, sales, lows):
    chart = PriceChart()
    chart.show_prices(sales, lows, 1000, date.today())
    chart.resize(600, 240)
    assert not chart.grab().isNull()


def test_search_shows_price_and_chart_without_any_conditions(setup):
    window, store, services, runner, _ = setup
    store.record_market(date.today() - timedelta(days=1), {OTHER: 990})
    window.search.setText("serpent")
    window.search.textEdited.emit("serpent")
    assert window.suggestions() == [OTHER]
    window.search.returnPressed.emit()
    runner.finish()
    assert OTHER in text(window)
    assert "LIS-SKINS от $980.20, лотов: 130" in text(window)
    assert "Steam, последние продажи $40.00" in text(window)
    assert window.chart.sales == [Sale(date.today(), 40, 5)]
    assert window.chart.lows == [(date.today() - timedelta(days=1), 990), (date.today(), 980.2)]
    assert window.chart.max_price is None
    assert window.follow.isVisibleTo(window)
    assert len(store.watches()) == 1


def test_search_result_stays_after_a_check(setup):
    window, _, services, runner, _ = setup
    window.show_skin(OTHER)
    runner.finish()
    check(window, services, runner, CheckResult())
    assert "LIS-SKINS от $980.20" in text(window)


def test_search_result_that_is_not_on_sale(setup):
    window, _, services, runner, _ = setup
    services.quotes = {}
    window.show_skin(OTHER)
    runner.finish()
    assert "сейчас нет в продаже на LIS-SKINS" in text(window)


def test_search_result_when_the_price_does_not_load(setup):
    window, _, services, runner, _ = setup
    services.quote_error = ApiError("LIS-SKINS: нет связи")
    window.show_skin(OTHER)
    runner.finish()
    assert "LIS-SKINS: нет связи" in text(window)
    assert window.chart.sales == [Sale(date.today(), 40, 5)]


def test_late_price_of_another_skin_is_ignored(setup):
    window, _, services, runner, watch = setup
    window.show_skin(OTHER)
    late, runner.jobs = runner.jobs, []
    window.select(watch)
    runner.finish()
    runner.jobs = late
    runner.finish()
    assert "$980.20" not in text(window)


def test_unknown_search_text_changes_nothing(setup):
    window, _, _, runner, watch = setup
    window.search.setText("zzz")
    window.search.textEdited.emit("zzz")
    window.search.returnPressed.emit()
    assert "ничего не нашлось" in window.status_text()
    assert NAME in text(window)


def test_following_a_found_skin_adds_it_to_the_list(setup, monkeypatch):
    window, store, _, runner, _ = setup
    monkeypatch.setattr(WatchDialog, "exec", lambda self: True)
    window.show_skin(OTHER)
    runner.finish()
    window.follow.click()
    added = store.watches()[-1]
    assert (added.name, added.max_price, added.max_float) == (OTHER, 980.2, None)
    assert not window.follow.isVisibleTo(window)
    assert window.chart.max_price == 980.2


def test_dialog_warns_about_a_price_far_below_the_market(app):
    dialog = WatchDialog(Watch(None, NAME, 980.2), Quote(980.2, 130), None)
    assert not dialog.warning.isVisibleTo(dialog)
    assert dialog.discount.value() == 10
    dialog.max_price.setValue(10)
    assert dialog.warning.isVisibleTo(dialog)
    assert "$980.20" in dialog.warning.text()
    dialog.use_float.setChecked(True)
    dialog.max_float.setValue(0.2)
    assert dialog.watch() == Watch(None, NAME, 10, 0.2, 0.10)


def test_dialog_keeps_values_of_an_edited_watch(app):
    watch = Watch(5, NAME, 26, 0.2, 0.15)
    assert WatchDialog(watch, None, None).watch() == watch


def test_image_url():
    assert images.image_url(NAME).startswith("https://community.akamai.steamstatic.com/")
    assert images.image_url("Unknown") is None


def test_background_job_reports_in_the_main_thread(app):
    loop, seen = QEventLoop(), []

    def done(value):
        seen.append((value, threading.current_thread()))
        loop.quit()

    run_in_background(threading.current_thread, done, done)
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    worker, receiver = seen[0]
    assert worker is not threading.main_thread()
    assert receiver is threading.main_thread()


def test_chart_without_a_limit(app):
    chart = PriceChart()
    chart.show_prices([Sale(date.today(), 40, 3)], [], None, date.today())
    chart.resize(600, 240)
    assert not chart.grab().isNull()


def test_periods_of_the_chart(setup):
    window, _, services, runner, _ = setup
    today = date.today()
    ages = (3000, 150, 0)
    services.steam_sales = lambda name: [Sale(today - timedelta(days=a), 40, 1) for a in ages]
    window.show_skin(OTHER)
    runner.finish()
    shown = {"3 месяца": 1, "Полгода": 2, "Всё время": 3}
    assert len(window.chart.sales) == 1
    for text, count in reversed(shown.items()):
        next(b for b in window.findChildren(QPushButton) if b.text() == text).click()
        assert len(window.chart.sales) == count
    window.chart.set_period(None)
    window.show_skin(NAME)
    assert window.chart.days is None


def test_long_period_is_drawn_by_week(app):
    monday, today = date(2026, 12, 14), date(2026, 12, 23)
    chart = PriceChart()
    chart.set_period(None)
    chart.show_prices([Sale(date(2020, 1, 6), 9, 1), Sale(monday, 10, 1),
                       Sale(date(2026, 12, 20), 30, 5)],
                      [(monday, 8), (date(2026, 12, 15), 7)], None, today)
    assert chart.sales == [Sale(date(2020, 1, 6), 9, 1), Sale(monday, 30, 6)]
    assert chart.lows == [(monday, 7)]
    assert chart.tooltip(monday)[0] == "неделя с 14.12.2026"
    chart.resize(600, 240)
    assert not chart.grab().isNull()


def test_old_last_sale_is_shown_with_its_date(setup):
    window, _, services, runner, _ = setup
    services.steam_sales = lambda name: [Sale(date(2020, 1, 6), 9, 1)]
    window.show_skin(OTHER)
    runner.finish()
    assert "Steam, последняя продажа 06.01.2020 за $9.00" in text(window)


def deal_names(window):
    return [window.deals.item(i).text().split("\n")[0] for i in range(window.deals.count())]


def test_deals_within_the_budget(setup):
    window, store, services, runner, _ = setup
    services.found = [Deal("Cheap", 5, 10, 0.5), Deal(OTHER, 34.25, 42.48, 0.19),
                      Deal("Dear", 500, 550, 0.09)]
    check(window, services, runner, CheckResult())
    runner.finish()  # deals are loaded after the check
    assert "Находки (1)" in text(window)
    assert deal_names(window) == [OTHER]
    assert "$34.25 вместо обычных $42.48: дешевле на $8.23 (19%)" in window.deals.item(0).text()
    window.price_from.setValue(1)
    window.price_to.setValue(1000)
    assert deal_names(window) == ["Dear", OTHER, "Cheap"]
    window.deals_order.setCurrentIndex(1)
    assert deal_names(window) == ["Cheap", OTHER, "Dear"]
    assert (store.get("deals_from", ""), store.get("deals_to", "")) == ("1", "1000")


def test_click_on_a_deal_shows_the_skin(setup):
    window, _, services, runner, _ = setup
    services.found = [Deal(OTHER, 34.25, 42.48, 0.19)]
    check(window, services, runner, CheckResult())
    runner.finish()  # deals are loaded after the check
    window.deals.itemClicked.emit(window.deals.item(0))
    runner.finish()
    assert "LIS-SKINS от $980.20" in text(window)
    assert window.follow.isVisibleTo(window)


def test_no_deals_and_failed_deals_are_explained(setup):
    window, _, services, runner, _ = setup
    window.tabs.setCurrentIndex(1)
    runner.finish()
    assert "ничего выгодного" in text(window)
    services.found = ApiError("Skinport: нет связи")
    check(window, services, runner, CheckResult())
    runner.finish()  # deals are loaded after the check
    assert "Skinport: нет связи" in text(window)


def test_card_compares_the_price_with_the_market(setup):
    window, _, services, runner, _ = setup
    services.sold = {OTHER: 30}
    services.quotes = {OTHER: Quote(36, 2)}
    window.show_skin(OTHER)
    runner.finish()
    assert "на 20% дороже рынка ($30.00)" in text(window)


def test_dialog_tells_the_price_that_triggers_a_notification(app):
    dialog = WatchDialog(Watch(None, NAME, 24.42), Quote(24.42, 5), 22.60)
    assert "на 8% дороже рынка ($22.60)" in dialog.now.text()
    assert "до $20.34" in dialog.trigger.text()
    dialog.max_price.setValue(15)
    assert "до $15.00" in dialog.trigger.text()
    dialog.use_float.setChecked(True)
    assert not dialog.trigger.isVisibleTo(dialog)


def refresh_deals(window, runner, services, *deals):
    services.found = list(deals)
    window.tabs.setCurrentIndex(1 - window.tabs.currentIndex())
    runner.finish()


def test_only_new_affordable_deals_are_announced(setup):
    window, store, services, runner, _ = setup
    store.set("deals_known", "")
    told = []
    window.deals_found.connect(told.append)
    known, new = Deal("Known", 50, 100, 0.5), Deal("New", 50, 100, 0.5)
    refresh_deals(window, runner, services, known)
    assert told == []  # the first list is not news
    refresh_deals(window, runner, services, known, new, Deal("Dear", 500, 900, 0.4),
                  Deal("Small", 50, 54, 0.07))
    assert told == [[new]]
    window.price_to.setValue(1000)
    refresh_deals(window, runner, services, known, new, Deal("Dear", 500, 900, 0.4))
    assert len(told) == 1
    store.set("deal_alerts", "0")
    refresh_deals(window, runner, services, Deal("Newer", 50, 100, 0.5))
    assert len(told) == 1


def test_price_drop_is_announced_once(setup):
    window, store, services, runner, watch = setup
    told = []
    window.dropped.connect(told.append)
    lowest = Listing(1, NAME, 94, 0.1, None)

    def result(price):
        return CheckResult([WatchResult(watch, lowest=lowest, drop=Drop(NAME, price, 100))])
    check(window, services, runner, result(96))
    assert told == []
    assert "за неделю −4%" in text(window)
    check(window, services, runner, result(94))
    check(window, services, runner, result(94))
    assert told == [[Drop(NAME, 94, 100)]]
    store.set("drop_percent", "0")
    check(window, services, runner, result(50))
    assert len(told) == 1


def test_lonely_odd_sales_are_left_out_of_the_chart(app):
    today = date.today()
    sales = [Sale(today - timedelta(days=i), 1200, 5) for i in range(20, -1, -1)]
    sales[10] = replace(sales[10], price=0.03, count=1)
    sales[12] = replace(sales[12], price=600, count=30)
    sales[20] = replace(sales[20], price=170, count=1)  # the latest day as well
    chart = PriceChart()
    chart.show_prices(sales, [], None, today)
    assert chart.sales == sales[:10] + sales[11:20]


def test_settings_dialog(app):
    dialog = SettingsDialog(5, True, False, 0, 15, 0, False)
    assert dialog.drop.text() == "не сообщать"
    assert (dialog.rise.text(), dialog.fee.text()) == ("15%", "не учитывать")
    assert not dialog.deals.isChecked()
    assert not dialog.bot.isEnabled()
    dialog.telegram.setChecked(True)
    assert dialog.bot.isEnabled()


def test_inventory_shows_items_and_their_value(setup):
    window, store, services, runner, _ = setup
    window.tabs.setCurrentIndex(2)
    services.owned = [Owned(Item("Case", 3, ""), 1.2, 1), Owned(Item(OTHER, 1, ""), 980, None),
                      Owned(Item("Pin", 1, ""), None, None)]
    window.profile.setText(" gabe ")
    window.profile.returnPressed.emit()
    store.record_worth(date.today() - timedelta(days=7), 1000)
    runner.finish()
    rows = [window.owned.item(i).text() for i in range(window.owned.count())]
    assert rows == [f"{OTHER}\n$980.00: LIS-SKINS от $980.00",
                    "Case ×3\n$3.00: Skinport $1.00, LIS-SKINS от $1.20", "Pin\nцена неизвестна"]
    assert "≈ $983.00" in text(window)
    assert "Предметов: 5, без цены: 1, за неделю −$17.00" in text(window)
    assert store.get("steam_profile", "") == "gabe"
    assert store.worth()[-1] == (date.today(), 983)
    window.owned.itemClicked.emit(window.owned.item(0))
    runner.finish()
    assert "LIS-SKINS от $980.20" in text(window)


def test_another_profile_starts_a_new_history(setup):
    window, store, services, runner, _ = setup
    store.set("steam_profile", "old")
    store.record_worth(date.today() - timedelta(days=1), 500)
    window._load_inventory()
    late, runner.jobs = runner.jobs, []
    window.profile.setText("new")
    window.profile.returnPressed.emit()
    services.owned = [Owned(Item("Case", 1, ""), 1, 1)]
    runner.finish()
    services.owned = [Owned(Item("Case", 9, ""), 1, 1)]
    runner.jobs = late
    runner.finish()
    assert store.worth() == [(date.today(), 1)]


def test_closed_inventory_is_explained(setup):
    window, _, services, runner, _ = setup
    window.tabs.setCurrentIndex(2)
    services.owned = ApiError("Инвентарь закрыт")
    window.profile.setText("gabe")
    window.profile.returnPressed.emit()
    runner.finish()
    assert "Инвентарь закрыт" in text(window)


def view_button(window, name):
    return next(b for b in window.findChildren(QPushButton) if b.text() == name)


def test_lots_of_the_skin(setup):
    window, _, services, runner, _ = setup
    services.lots = [Listing(1, NAME, 9.5, 0.31, None), Listing(2, NAME, 10, 0.16, "2026-12-29T07:00:00Z"),
                     Listing(3, NAME, 100, None, None)]
    view_button(window, "Лоты").click()
    runner.finish()

    def column(i):
        return [window.lots.item(row, i).text() for row in range(window.lots.rowCount())]

    assert column(0) == ["$9.50", "$10.00", "$100.00"]
    assert column(2) == ["без блокировки", "блокировка до 29.12", "без блокировки"]
    window.lots.sortItems(1)
    assert column(1) == ["0.16", "0.31", "неизвестен"]
    assert "Самые дешёвые лоты: 3" in text(window)


def test_lots_follow_the_selected_skin(setup):
    window, _, services, runner, _ = setup
    services.lots = [Listing(1, NAME, 9.5, 0.31, None)]
    view_button(window, "Лоты").click()
    late, runner.jobs = runner.jobs, []
    window.show_skin(OTHER)
    services.lots = []
    runner.finish()
    services.lots = [Listing(1, NAME, 9.5, 0.31, None)]
    runner.jobs = late
    runner.finish()
    assert window.lots.rowCount() == 0
    assert "Лотов сейчас нет" in text(window)


def test_lots_need_a_token_and_explain_errors(setup):
    window, _, services, runner, _ = setup
    services.lots = ApiError("LIS-SKINS: нет связи")
    view_button(window, "Лоты").click()
    runner.finish()
    assert "LIS-SKINS: нет связи" in text(window)
    services.token = ""
    window.show_skin(OTHER)
    runner.finish()
    assert "нужен токен" in text(window)


def test_hidden_deals_and_types(setup):
    window, _, services, runner, _ = setup
    found = []
    window.deals_found.connect(found.extend)
    window.price_from.setValue(0)
    window.price_to.setValue(1000)
    knife = "★ Karambit | Night (Field-Tested)"
    services.found = [Deal(OTHER, 80, 100, 0.2), Deal(knife, 90, 100, 0.1)]
    window._load_deals()
    runner.finish()
    names = lambda: [window.deals.item(i).text().split("\n")[0] for i in range(window.deals.count())]
    window.deals_kind.setCurrentText("Ножи")
    assert names() == [knife]
    window.deals_kind.setCurrentIndex(0)
    window.deals.setCurrentRow(names().index(OTHER))
    window._hide_deal.click()
    assert names() == [knife]
    found.clear()
    services.found = [Deal(OTHER, 40, 100, 0.6)]
    window._load_deals()
    runner.finish()
    assert found == []  # no messages about hidden skins either
    window._unhide.click()
    assert names() == [OTHER]


def test_profit_from_the_purchase_price(setup):
    window, store, services, runner, _ = setup
    window.tabs.setCurrentIndex(2)
    services.owned = [Owned(Item("Case", 2, ""), None, 5), Owned(Item("Pin", 1, ""), None, 1)]
    window.profile.setText("gabe")
    window.profile.returnPressed.emit()
    runner.finish()
    window.save_cost("Case", 4)
    assert window.owned.item(0).text() == (
        "Case ×2\n$10.00: Skinport $5.00, куплено по $4.00, +$2.00 (+25%)")
    assert "С учётом цен покупки: +$2.00" in text(window)
    window.save_cost("Case", 0)
    assert store.costs() == {}
    assert "куплено" not in window.owned.item(0).text()


def test_new_version_is_offered(setup):
    window, _, services, runner, _ = setup
    assert "Вышла новая версия" not in text(window)
    window._update_day = None  # the next day
    services.update = 20
    window._look_for_update()
    window._look_for_update()
    assert len(runner.jobs) == 1
    runner.finish()
    assert "Вышла новая версия" in text(window)


def test_telegram_settings(setup):
    window, _, services, runner, _ = setup
    window.apply_telegram(True, "")
    assert runner.jobs == [] and "введите токен" in window.statusBar().currentMessage()
    window.apply_telegram(True, "1:a")
    runner.finish()
    window.apply_telegram(True, "")  # already connected
    assert services.telegram.calls == ["1:a"] and runner.jobs == []
    window.apply_telegram(False, "")
    assert services.telegram.calls == ["1:a", "off"]


def test_old_items_are_shown_with_the_reason(setup):
    window, store, services, runner, _ = setup
    window.tabs.setCurrentIndex(2)
    store.set("steam_profile", "gabe")
    services.owned, services.owned_note = [Owned(Item("Case", 1, ""), 1, 1)], "Steam ограничил"
    window._load_inventory()
    runner.finish()
    assert window.owned.count() == 1
    assert "Steam ограничил" in text(window)


def test_dialog_tells_how_low_the_price_has_been(app):
    lows = [(date(2026, 12, 24), 24.4), (date(2026, 12, 26), 23.9), (date(2026, 12, 30), 26.3)]
    dialog = WatchDialog(Watch(None, NAME, 25, None, 0.01), Quote(26.3, 5), 25.5, lows)
    assert any(x.text() == "Самая низкая цена с 24.12.2026: $23.90 (26.12)"
               for x in dialog.findChildren(QLabel))
    assert not dialog.warning.isVisibleTo(dialog)
    dialog.max_price.setValue(20)
    assert "скин не стоил" in dialog.warning.text() and dialog.warning.isVisibleTo(dialog)
    dialog.max_price.setValue(25)
    dialog.discount.setValue(10)  # 22.95 is also below everything seen
    assert dialog.warning.isVisibleTo(dialog)
    dialog.max_price.setValue(5)
    assert "лотов не найдётся" in dialog.warning.text()


def test_falling_deals_are_marked(setup):
    window, _, services, runner, _ = setup
    services.found = [Deal(OTHER, 80, 100, 0.2, -0.18), Deal(NAME, 85, 100, 0.15, -0.05)]
    window._load_deals()
    runner.finish()
    rows = {window.deals.item(i).text() for i in range(2)}
    assert sum("Дешевеет: за 3 месяца −18%" in x for x in rows) == 1
    assert sum("Дешевеет" in x for x in rows) == 1


def load_inventory(window, services, runner, owned):
    services.owned = owned
    window._load_inventory()
    runner.finish()


def test_message_when_an_item_got_expensive(setup):
    window, store, services, runner, _ = setup
    found = []
    window.risen.connect(lambda items: found.append([o.item.name for o in items]))
    store.set("steam_profile", "gabe")
    def case(sold):
        return Owned(Item("Case", 2, ""), None, sold, 10)
    cheap = Owned(Item("Cheap", 1, ""), None, 0.5, 0.1)
    load_inventory(window, services, runner, [case(11), cheap])
    assert found == []
    for price in (12, 12.1, 13):  # a small further rise is not news
        load_inventory(window, services, runner, [case(price), cheap])
    assert found == [["Case"], ["Case"]]
    store.set("rise_percent", "0")
    load_inventory(window, services, runner, [case(30)])
    assert len(found) == 2


def test_fee_is_subtracted(setup):
    window, store, services, runner, _ = setup
    window.tabs.setCurrentIndex(2)
    store.set("steam_profile", "gabe")
    store.set("sale_fee", "10")
    store.set_cost("Case", 4)
    load_inventory(window, services, runner, [Owned(Item("Case", 2, ""), None, 5)])
    assert "≈ $10.00" in text(window)
    assert "На руки после комиссии 10%: $9.00" in text(window)
    assert "С учётом цен покупки: +$1.00" in text(window)
    assert "+$1.00 (+12%)" in window.owned.item(0).text()


def test_worth_by_day(setup):
    window, store, services, runner, _ = setup
    window.tabs.setCurrentIndex(2)
    store.set("steam_profile", "gabe")
    store.record_worth(date.today() - timedelta(days=1), 90)
    load_inventory(window, services, runner, [Owned(Item("Case", 1, ""), None, 100)])
    view_button(window, "Стоимость по дням").click()
    assert window._owned_views.currentWidget() is window.worth_chart
    assert window.worth_chart.lows == [(date.today() - timedelta(days=1), 90), (date.today(), 100)]
    assert window.worth_chart.tooltip(date.today())[1] == "стоимость инвентаря $100.00"
    window.profile.setText("other")
    window.profile.returnPressed.emit()
    assert window.worth_chart.lows == []


def test_chart_of_an_empty_inventory(app):
    chart = PriceChart("стоимость")
    chart.resize(400, 200)
    chart.show_prices([], [(date.today(), 0)], None, date.today())
    low, high, _ = chart._range()
    assert high > low
    chart.grab()


def test_inventory_through_the_browser(setup, monkeypatch):
    window, store, _, runner, _ = setup
    opened = []
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    store.set("steam_profile", "gabe")
    dialog = BrowserDialog(window.open_inventory_page, window.paste_inventory, window)
    dialog.open.click()
    runner.finish()
    assert opened == ["https://steam/gabe"]
    QApplication.clipboard().setText("bad")
    dialog.insert.click()
    assert dialog.problem.text() == "не инвентарь" and not dialog.result()
    QApplication.clipboard().setText("good")
    dialog.insert.click()
    runner.finish()
    assert dialog.result() and window.owned.count() == 1
