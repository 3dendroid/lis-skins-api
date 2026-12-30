"""Starts the app: python -m skin_watcher"""

import sqlite3
import sys
from datetime import date
from pathlib import Path

from dotenv import dotenv_values, set_key
from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from skin_watcher import autostart
from skin_watcher.api import ApiError, LisSkins, PriceList, Skinport, market_url
from skin_watcher.checker import Checker, CheckResult
from skin_watcher.inventory import Inventory, browser_url
from skin_watcher.models import Deal, Drop, Listing, Offer, Owned, Quote, Sale
from skin_watcher.scoring import find_deals
from skin_watcher.steam import Steam
from skin_watcher.storage import Store
from skin_watcher.telegram import Telegram
from skin_watcher.ui import MainWindow, apply_theme, format_discount, open_skin, run_in_background
from skin_watcher.updates import newer_version

TOKEN_KEY = "LIS_SKINS_API_TOKEN"
WEARS = ("(Factory New)", "(Minimal Wear)", "(Field-Tested)", "(Well-Worn)", "(Battle-Scarred)")


def app_dir() -> Path:
    """Folder of the .exe, or the repository root when run from source."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def lock(folder: Path) -> QLockFile | None:
    """None if the app already runs from this folder."""
    file = QLockFile(str(folder / "skin_watcher.lock"))
    file.setStaleLockTime(0)
    return file if file.tryLock(0) else None


class Services:
    """What the window needs from the network and the token file."""

    def __init__(self, folder: Path, store: Store | None):
        self._env = folder / ".env"
        self._store = store
        self._skinport = Skinport()
        self._prices = PriceList()
        self._steam = Steam(store)
        self._inventory = Inventory(store)
        self.telegram = Telegram(self._env)
        values = dotenv_values(self._env) if self._env.exists() else {}
        self.token = values.get(TOKEN_KEY) or ""

    def has_token(self) -> bool:
        return bool(self.token)

    def names(self) -> list[str]:
        """Skins on sale at LIS-SKINS, and those that only Skinport knows."""
        names, error = set(), None
        for load in (self._prices.quotes, self._skinport.names):
            try:
                names.update(load())
            except ApiError as problem:
                error = problem
        if not names and error:
            raise error
        return sorted(names)

    def quote(self, name: str) -> Quote | None:
        return self._prices.quotes().get(name)

    def check(self) -> CheckResult:
        self._record_market()
        checker = Checker(self._store, LisSkins(self.token), self._skinport, self._steam)
        return checker.run(date.today())

    def _record_market(self) -> None:
        try:
            quotes = self._skin_quotes()
        except ApiError:
            return  # only the chart loses a point, and the next check tries again
        self._store.record_market(date.today(), {n: q.price for n, q in quotes.items()})

    def _skin_quotes(self) -> dict[str, Quote]:
        """Weapons, knives and gloves, without stickers and cases."""
        return {name: quote for name, quote in self._prices.quotes().items()
                if name.startswith("★") or name.endswith(WEARS)}

    def deals(self) -> list[Deal]:
        return find_deals(self._skin_quotes(), self._skinport.sold)

    def sold_price(self, name: str) -> float | None:
        return self._skinport.price(name)

    def inventory_url(self, link: str) -> str:
        return browser_url(link)

    def paste_inventory(self, link: str, text: str) -> None:
        self._inventory.paste(link, text)

    def inventory(self, link: str, force: bool) -> tuple[list[Owned], str]:
        items, note = self._inventory.items(link, force)
        quotes = self._prices.quotes()
        owned = []
        for item in items:
            quote, sold = quotes.get(item.name), self._skinport.sold(item.name)
            owned.append(Owned(item, quote and quote.price, sold and sold.now, sold and sold.month))
        return owned, note

    def listings(self, name: str) -> list[Listing]:
        return LisSkins(self.token).search(name, None)

    def newer_version(self) -> int | None:
        return newer_version()

    def steam_sales(self, name: str) -> list[Sale]:
        return self._steam.sales(name)

    def check_token(self, token: str) -> None:
        LisSkins(token).check_token()

    def save_token(self, token: str) -> None:
        set_key(self._env, TOKEN_KEY, token)
        self.token = token


def best(offers: list[Offer]) -> Offer:
    return max(offers, key=lambda o: o.discount)


def message(offers: list[Offer]) -> tuple[str, str]:
    top = best(offers)
    body = f"${top.listing.price:.2f}, {format_discount(top)} к рынку"
    if top.reference.preliminary:
        body += " (предварительно)"
    if len(offers) > 1:
        body += f"\nВсего новых лотов: {len(offers)}"
    return top.listing.name, body


def deals_message(deals: list[Deal]) -> tuple[str, str]:
    top = deals[0]
    body = f"${top.price:.2f}, на {top.discount * 100:.0f}% дешевле обычных продаж"
    if len(deals) > 1:
        body += f"\nВсего новых находок: {len(deals)}"
    return top.name, body


def drops_message(drops: list[Drop]) -> tuple[str, str]:
    top = drops[0]
    body = f"${top.price:.2f}, за неделю подешевел на {top.share * 100:.0f}%"
    if len(drops) > 1:
        body += f"\nВсего подешевело скинов: {len(drops)}"
    return top.name, body


def rises_message(risen: list[Owned]) -> tuple[str, str]:
    top = risen[0]
    body = f"Можно продавать: ${top.sold:.2f}, на {top.rise * 100:.0f}% дороже обычной цены месяца"
    if len(risen) > 1:
        body += f"\nВсего подорожало предметов: {len(risen)}"
    return top.item.name, body


def icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#2f7d5b"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
    font = QFont()
    font.setPixelSize(44)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "$")
    painter.end()
    return QIcon(pixmap)


class Tray(QSystemTrayIcon):
    def __init__(self, window, on_quit, send=lambda text: None):
        super().__init__(icon(), window)
        self._window, self._send = window, send
        self._last: str | None = None  # skin of the last message
        self._menu = QMenu()
        self._menu.addAction("Открыть", self.show_window)
        self._menu.addAction("Выход", on_quit)
        self.setContextMenu(self._menu)
        self.setToolTip("Монитор скинов LIS-SKINS")
        self.activated.connect(self._clicked)
        self.messageClicked.connect(self._open_last)

    def announce(self, offers: list[Offer]) -> None:
        self._announce(*message(offers))

    def announce_deals(self, deals: list[Deal]) -> None:
        self._announce(*deals_message(deals))

    def announce_drops(self, drops: list[Drop]) -> None:
        self._announce(*drops_message(drops))

    def announce_rises(self, risen: list[Owned]) -> None:
        self._announce(*rises_message(risen))

    def _announce(self, name: str, body: str) -> None:
        self._last = name
        self.showMessage(name, body, icon(), 10_000)
        self._send(f"{name}\n{body}\n{market_url(name)}")

    def announce_stop(self, reason: str) -> None:
        self._last = None
        self.showMessage("Проверки остановлены", reason, icon(), 10_000)
        self._send(f"Проверки остановлены. {reason}")

    def show_window(self) -> None:
        self._window.showNormal()
        self._window.raise_()
        self._window.activateWindow()

    def _clicked(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_window()

    def _open_last(self) -> None:
        if self._last:
            open_skin(self._last)
        else:
            self.show_window()


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(icon())
    apply_theme(app)

    folder = app_dir()
    try:
        store = Store(folder / "skin_watcher.db")
    except sqlite3.OperationalError:
        QMessageBox.critical(None, "Монитор скинов", "Не удаётся записать файлы рядом с программой."
                             "\nПереместите её в обычную папку, например в Документы.")
        return 1
    instance = lock(folder)
    if instance is None:
        QMessageBox.information(None, "Монитор скинов",
                                "Программа уже запущена, её значок в трее.")
        return 0

    services = Services(folder, store)
    window = MainWindow(store, services)

    def send(text: str) -> None:
        run_in_background(lambda: services.telegram.send(text), lambda _: None,
                          lambda error: window.statusBar().showMessage(str(error)))

    tray = Tray(window, app.quit, send)
    window.notify.connect(tray.announce)
    window.deals_found.connect(tray.announce_deals)
    window.dropped.connect(tray.announce_drops)
    window.risen.connect(tray.announce_rises)
    window.stopped.connect(tray.announce_stop)
    tray.show()
    if autostart.available() and autostart.is_on():
        autostart.turn(True)  # the file may have been moved
    if autostart.HIDDEN not in sys.argv:
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
