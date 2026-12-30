import sys
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from skin_watcher import __main__ as main
from skin_watcher.api import ApiError
from skin_watcher.models import Deal, Drop, Item, Owned, Listing, Offer, Quote, Reference, Sold, Watch

NAME = "AK-47 | Redline (Field-Tested)"


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def offer(price, id=1, preliminary=False):
    return Offer(Watch(1, NAME, 50), Listing(id, NAME, price, 0.16, None),
                 Reference(30, preliminary), 1 - price / 30)


def test_app_dir(monkeypatch):
    assert main.app_dir() == Path(main.__file__).resolve().parent.parent
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(Path("/apps/SkinWatcher.exe")))
    assert main.app_dir() == Path("/apps").resolve()


def test_message_for_one_offer():
    assert main.message([offer(24)]) == (NAME, "$24.00, −20% к рынку")
    assert main.message([offer(24, preliminary=True)])[1] == "$24.00, −20% к рынку (предварительно)"


def test_message_for_several_offers_names_the_best():
    title, body = main.message([offer(27), offer(21, id=2), offer(24, id=3)])
    assert title == NAME
    assert body == "$21.00, −30% к рынку\nВсего новых лотов: 3"


def test_tray(app, monkeypatch):
    window = QWidget()
    quits, shown, opened, sent = [], [], [], []
    tray = main.Tray(window, on_quit=lambda: quits.append(1), send=sent.append)
    monkeypatch.setattr(tray, "showMessage", lambda *args: shown.append(args[:2]))
    monkeypatch.setattr(main, "open_skin", opened.append)

    best = offer(21, id=2)
    tray.announce([offer(24), best])
    assert shown == [main.message([offer(24), best])]
    assert sent == [f"{NAME}\n{shown[0][1]}\n{main.market_url(NAME)}"]
    tray.messageClicked.emit()
    assert opened == [NAME]

    tray.announce_stop("LIS-SKINS не принял токен")
    assert shown[-1] == ("Проверки остановлены", "LIS-SKINS не принял токен")
    tray.messageClicked.emit()
    assert opened == [NAME]
    assert window.isVisible()
    window.hide()

    tray.show_window()
    assert window.isVisible()
    next(a for a in tray.contextMenu().actions() if a.text() == "Выход").trigger()
    assert quits == [1]
    window.hide()


def test_closing_the_window_keeps_the_app_running(app, tmp_path, monkeypatch):
    from skin_watcher import ui
    from skin_watcher.storage import Store
    window = ui.MainWindow(Store(tmp_path / "t.db"), main.Services(tmp_path, None),
                           run=lambda *args: None)
    window.show()
    assert window.close() is False
    assert not window.isVisible()


def test_second_instance_is_refused(tmp_path):
    first = main.lock(tmp_path)
    assert first is not None
    assert main.lock(tmp_path) is None
    first.unlock()
    assert main.lock(tmp_path) is not None


def test_token_is_kept_in_env_file(tmp_path):
    services = main.Services(tmp_path, None)
    assert not services.has_token()
    services.save_token("abc'1")
    assert services.has_token()
    assert main.Services(tmp_path, None).token == "abc'1"
    assert "LIS_SKINS_API_TOKEN" in (tmp_path / ".env").read_text()


class FakePrices:
    def __init__(self, reply):
        self.reply = reply

    def quotes(self):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def services(tmp_path):
    from skin_watcher.storage import Store
    services = main.Services(tmp_path, Store(tmp_path / "t.db"))
    services.token = "t"
    services._skinport.names = lambda: ["Only on Skinport"]
    return services


def test_names_come_from_both_sites(services):
    services._prices = FakePrices({NAME: Quote(25, 3)})
    assert services.names() == [NAME, "Only on Skinport"]
    services._prices = FakePrices(ApiError("x"))
    assert services.names() == ["Only on Skinport"]


def test_every_check_records_prices_of_all_skins_but_not_stickers(services):
    services._prices = FakePrices(
        {NAME: Quote(25, 3), "★ Karambit": Quote(900, 1), "Sticker | X": Quote(1, 1)})
    services.check()
    store, first = services._store, date.today()
    assert store.market_lows(NAME, first) == [(first, 25)]
    assert store.market_lows("★ Karambit", first) == [(first, 900)]
    assert store.market_lows("Sticker | X", first) == []


def test_check_works_without_the_price_list(services):
    services._prices = FakePrices(ApiError("x"))
    assert services.check().results == []


def test_deals_skip_stickers_and_need_skinport(services):
    services._prices = FakePrices({NAME: Quote(20, 3), "Sticker | X": Quote(1, 1)})
    services._skinport.sold = lambda name: Sold(25, 25, 25, 25)
    assert [d.name for d in services.deals()] == [NAME]

    def broken(name):
        raise ApiError("Skinport: нет связи")
    services._skinport.sold = broken
    with pytest.raises(ApiError):
        services.deals()


def test_deal_and_drop_messages():
    deal = Deal(NAME, 34.25, 42.48, 0.194)
    assert main.deals_message([deal]) == (NAME, "$34.25, на 19% дешевле обычных продаж")
    assert main.deals_message([deal, deal])[1].endswith("\nВсего новых находок: 2")
    drop = Drop(NAME, 900, 1000)
    assert main.drops_message([drop]) == (NAME, "$900.00, за неделю подешевел на 10%")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_autostart(monkeypatch):
    from skin_watcher import autostart
    monkeypatch.setattr(autostart, "NAME", "SkinWatcherTest")
    assert not autostart.is_on()
    autostart.turn(True)
    assert autostart.is_on()
    autostart.turn(False)
    autostart.turn(False)
    assert not autostart.is_on()


def test_inventory_gets_both_prices(services):
    case, pin = Item("Case", 2, ""), Item("Pin", 1, "")
    services._inventory.items = lambda link, force: ([case, pin], "old")
    services._prices = FakePrices({"Case": Quote(1.2, 5)})
    services._skinport.sold = {"Case": Sold(1, 0.7, 0.8, 0.7)}.get
    assert services.inventory("x", False) == ([Owned(case, 1.2, 1, 0.8), Owned(pin, None, None)], "old")


def test_message_about_items_worth_selling():
    case, pin = Owned(Item("Case", 2, ""), 1.2, 1.5, 1), Owned(Item("Pin", 1, ""), 5, 6, 5)
    assert main.rises_message([case]) == (
        "Case", "Можно продавать: $1.50, на 50% дороже обычной цены месяца")
    assert main.rises_message([case, pin])[1].endswith("Всего подорожало предметов: 2")
