"""Starts the app: python -m skin_watcher"""

import sqlite3
import sys
from datetime import date
from pathlib import Path

from dotenv import dotenv_values, set_key
from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from skin_watcher.api import ApiError, LisSkins, PriceList, Skinport
from skin_watcher.checker import Checker, CheckResult
from skin_watcher.models import Deal, Offer, Quote, Sale
from skin_watcher.scoring import find_deals
from skin_watcher.steam import Steam
from skin_watcher.storage import Store
from skin_watcher.ui import MainWindow, apply_theme, format_discount, open_listing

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
        return find_deals(self._skin_quotes(), self._skinport.price)

    def sold_price(self, name: str) -> float | None:
        return self._skinport.price(name)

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
    def __init__(self, window, on_quit):
        super().__init__(icon(), window)
        self._window = window
        self._last: Offer | None = None
        self._menu = QMenu()
        self._menu.addAction("Открыть", self.show_window)
        self._menu.addAction("Выход", on_quit)
        self.setContextMenu(self._menu)
        self.setToolTip("Монитор скинов LIS-SKINS")
        self.activated.connect(self._clicked)
        self.messageClicked.connect(self._open_last)

    def announce(self, offers: list[Offer]) -> None:
        self._last = best(offers)
        self.showMessage(*message(offers), icon(), 10_000)

    def announce_stop(self, reason: str) -> None:
        self._last = None
        self.showMessage("Проверки остановлены", reason, icon(), 10_000)

    def show_window(self) -> None:
        self._window.showNormal()
        self._window.raise_()
        self._window.activateWindow()

    def _clicked(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_window()

    def _open_last(self) -> None:
        if self._last:
            open_listing(self._last)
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

    window = MainWindow(store, Services(folder, store))
    tray = Tray(window, app.quit)
    window.notify.connect(tray.announce)
    window.stopped.connect(tray.announce_stop)
    tray.show()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
