"""Main window: watch list on the left, good offers on the right."""

import threading
from datetime import date, datetime, timedelta

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QPalette, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QCheckBox, QCompleter, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .api import AuthError, market_url
from .checker import CheckResult, WatchResult, next_interval
from .images import image_url
from .models import Offer, Sale, Watch
from .price_chart import DAYS, PriceChart

OFFERS_PER_SKIN = 5
DEFAULT_INTERVAL = "5"

STYLE = """
QWidget { font-size: 13px; }
QLabel#title { font-size: 17px; font-weight: 600; }
QLabel#name { font-size: 14px; font-weight: 600; }
QLabel#price { font-size: 18px; font-weight: 700; }
QLabel#discount { font-size: 18px; font-weight: 700; color: #5dd39e; }
QLabel#muted { color: #9aa1ad; }
QLabel#warning { color: #f0b35a; }
QFrame#card { background: #20232a; border-radius: 8px; }
QFrame#banner { background: #3a2f1c; border-radius: 8px; }
QListWidget { background: #20232a; border: none; border-radius: 8px; padding: 4px; }
QListWidget::item { padding: 8px; border-radius: 6px; }
QListWidget::item:selected { background: #2f3542; color: #ffffff; }
QPushButton { background: #2f3542; border: none; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { background: #3b4354; }
QPushButton:disabled { color: #6b7280; }
QPushButton#primary { background: #2f7d5b; }
QPushButton#primary:hover { background: #38946c; }
QScrollArea { border: none; }
"""


def apply_theme(app) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in {
        QPalette.ColorRole.Window: "#16181d", QPalette.ColorRole.WindowText: "#e6e8ec",
        QPalette.ColorRole.Base: "#20232a", QPalette.ColorRole.AlternateBase: "#262a33",
        QPalette.ColorRole.Text: "#e6e8ec", QPalette.ColorRole.PlaceholderText: "#9aa1ad",
        QPalette.ColorRole.Button: "#2f3542", QPalette.ColorRole.ButtonText: "#e6e8ec",
        QPalette.ColorRole.ToolTipBase: "#20232a", QPalette.ColorRole.ToolTipText: "#e6e8ec",
        QPalette.ColorRole.Highlight: "#2f7d5b", QPalette.ColorRole.HighlightedText: "#ffffff",
    }.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


class _Job(QObject):
    """Lives in the main thread, so its slots run there."""
    done = Signal(object)
    failed = Signal(object)
    running = set()

    def __init__(self, on_done, on_fail):
        super().__init__()
        self._on_done, self._on_fail = on_done, on_fail
        self.done.connect(self._finish)
        self.failed.connect(self._fail)
        self.running.add(self)

    @Slot(object)
    def _finish(self, value):
        self.running.discard(self)
        self._on_done(value)

    @Slot(object)
    def _fail(self, error):
        self.running.discard(self)
        self._on_fail(error)


def run_in_background(job, on_done, on_fail) -> None:
    """Runs `job` in a thread and reports back in the main thread.

    The thread is a daemon, so quitting does not wait for slow requests.
    """
    bridge = _Job(on_done, on_fail)

    def work():
        try:
            value = job()
        except Exception as error:
            bridge.failed.emit(error)
        else:
            bridge.done.emit(value)

    threading.Thread(target=work, daemon=True).start()


def label(text: str, kind: str = "") -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(kind)
    return widget


def format_float(value: float | None) -> str:
    return "float неизвестен" if value is None else "float " + f"{value:.4f}".rstrip("0")


def format_lock(unlock_at: str | None) -> str:
    if not unlock_at:
        return "без блокировки"
    return f"блокировка до {unlock_at[8:10]}.{unlock_at[5:7]}"


def format_discount(offer: Offer) -> str:
    return f"−{offer.discount * 100:.0f}%"


def describe(watch: Watch) -> str:
    parts = [f"до ${watch.max_price:.2f}"]
    if watch.max_float is not None:
        parts.append(f"float до {watch.max_float:g}")
    parts.append(f"скидка от {watch.min_discount * 100:.0f}%")
    return ", ".join(parts)


class ImageLoader(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self._network = QNetworkAccessManager(self)
        self._cache: dict[str, QPixmap] = {}

    def load(self, name: str, target: QLabel) -> None:
        url = image_url(name)
        if url is None:
            return
        if url in self._cache:
            target.setPixmap(self._cache[url])
            return
        reply = self._network.get(QNetworkRequest(QUrl(url)))
        reply.finished.connect(lambda: self._show(reply, url, target))

    def _show(self, reply: QNetworkReply, url: str, target: QLabel) -> None:
        pixmap = QPixmap()
        if reply.error() == QNetworkReply.NetworkError.NoError and pixmap.loadFromData(
                reply.readAll()):
            pixmap = pixmap.scaled(112, 84, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            self._cache[url] = pixmap
            if shiboken6.isValid(target):  # the card may be gone by now
                target.setPixmap(pixmap)
        reply.deleteLater()


class WatchDialog(QDialog):
    def __init__(self, names: list[str], watch: Watch | None = None, parent=None):
        super().__init__(parent)
        self._names, self._watch = set(names), watch
        self.setWindowTitle("Изменить скин" if watch else "Добавить скин")
        self.setMinimumWidth(460)

        self.name = QLineEdit()
        self.name.setPlaceholderText("Начните вводить, например Redline")
        completer = QCompleter(names, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.name.setCompleter(completer)

        self.max_price = QDoubleSpinBox(minimum=0.01, maximum=100000, prefix="$", value=10)
        self.use_float = QCheckBox("Ограничить float")
        self.max_float = QDoubleSpinBox(decimals=3, maximum=1, singleStep=0.01, value=0.15)
        self.max_float.setEnabled(False)
        self.use_float.toggled.connect(self.max_float.setEnabled)
        self.discount = QSpinBox(minimum=1, maximum=90, suffix="%", value=10)

        buttons = QDialogButtonBox()
        self.ok = buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        form = QFormLayout(self)
        form.addRow("Скин", self.name)
        form.addRow("Цена не выше", self.max_price)
        form.addRow(self.use_float, self.max_float)
        form.addRow("Скидка не меньше", self.discount)
        form.addRow(buttons)

        self.name.textChanged.connect(self._validate)
        if watch:
            self.name.setText(watch.name)
            self.name.setReadOnly(True)
            self.max_price.setValue(watch.max_price)
            self.use_float.setChecked(watch.max_float is not None)
            if watch.max_float is not None:
                self.max_float.setValue(watch.max_float)
            self.discount.setValue(round(watch.min_discount * 100))
        self._validate()

    def _validate(self) -> None:
        self.ok.setEnabled(self._watch is not None or self.name.text() in self._names)

    def watch(self) -> Watch:
        return Watch(self._watch.id if self._watch else None, self.name.text(),
                     self.max_price.value(),
                     self.max_float.value() if self.use_float.isChecked() else None,
                     self.discount.value() / 100)


class SettingsDialog(QDialog):
    def __init__(self, interval: int, has_token: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Настройки")
        self.setMinimumWidth(460)
        self.token = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Сохранён, введите новый для замены" if has_token
                                      else "Токен из профиля LIS-SKINS")
        self.interval = QSpinBox(minimum=1, maximum=120, suffix=" мин", value=interval)
        buttons = QDialogButtonBox()
        buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow("Токен LIS-SKINS", self.token)
        form.addRow("Проверять каждые", self.interval)
        form.addRow(buttons)


class MainWindow(QMainWindow):
    notify = Signal(list)  # new offers of one check
    stopped = Signal(str)  # checks stopped until the user acts

    def __init__(self, store, services, run=run_in_background):
        super().__init__()
        self._store, self._services, self._run = store, services, run
        self._names: list[str] = []
        self._loading_names = False
        self._busy = False
        self._check_again = False
        self._scheduled = False
        self._token_changed = False
        self._results: dict[int, WatchResult] = {}
        self._outdated: set[int] = set()
        self._chart_name: str | None = None
        self._sales: list[Sale] = []
        self._images = ImageLoader(self)
        self._base = self._interval = self._base_interval()
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._scheduled_check)

        self.setWindowTitle("Монитор скинов LIS-SKINS")
        self.resize(1060, 740)
        self._build()
        self._show_watches()
        self._show_results()
        self._load_names()
        self.start_check()

    # Layout

    def _build(self) -> None:
        self._list = QListWidget()
        self._list.setWordWrap(False)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemDoubleClicked.connect(self._edit_selected)
        self._list.itemSelectionChanged.connect(self._selection_changed)
        add = QPushButton("Добавить", objectName="primary")
        add.clicked.connect(self._add)
        self._edit = QPushButton("Изменить")
        self._edit.clicked.connect(self._edit_selected)
        self._delete = QPushButton("Удалить")
        self._delete.clicked.connect(self._delete_selected)
        buttons = QHBoxLayout()
        for button in (add, self._edit, self._delete):
            buttons.addWidget(button)

        left = QVBoxLayout()
        left.addWidget(label("Мои скины", "title"))
        left.addWidget(self._list)
        left.addLayout(buttons)

        self._title = label("", "title")
        self._check_button = QPushButton("Проверить сейчас")
        self._check_button.clicked.connect(self.start_check)
        settings = QPushButton("Настройки")
        settings.clicked.connect(self._open_settings)
        header = QHBoxLayout()
        header.addWidget(self._title)
        header.addStretch()
        header.addWidget(self._check_button)
        header.addWidget(settings)

        self._banner = QFrame(objectName="banner")
        banner = QHBoxLayout(self._banner)
        self._banner_text = label("")
        banner.addWidget(self._banner_text)
        banner.addStretch()
        enter = QPushButton("Указать токен")
        enter.clicked.connect(self._open_settings)
        banner.addWidget(enter)
        self._banner.hide()

        self._scroll = QScrollArea(widgetResizable=True)
        right = QVBoxLayout()
        right.addLayout(header)
        right.addWidget(self._banner)
        right.addWidget(self._scroll, 1)
        right.addWidget(self._build_chart())

        root = QWidget()
        layout = QHBoxLayout(root)
        layout.addLayout(left, 1)
        layout.addLayout(right, 2)
        self.setCentralWidget(root)

    def _build_chart(self) -> QFrame:
        self._chart_card = QFrame(objectName="card")
        layout = QVBoxLayout(self._chart_card)
        self._chart_title = label("", "name")
        self._chart_note = label("", "warning")
        self.chart = PriceChart()
        self.chart.setFixedHeight(210)
        for widget in (self._chart_title, self._chart_note, self.chart):
            layout.addWidget(widget)
        return self._chart_card

    def closeEvent(self, event) -> None:
        """The app keeps watching from the tray."""
        event.ignore()
        self.hide()

    def status_text(self) -> str:
        return self.statusBar().currentMessage()

    # Watch list

    def _show_watches(self) -> None:
        selected = self._selected()
        self._list.blockSignals(True)
        self._list.clear()
        for watch in self._store.watches():
            item = QListWidgetItem(f"{watch.name}\n{describe(watch)}")
            item.setData(Qt.ItemDataRole.UserRole, watch)
            self._list.addItem(item)
            if selected and watch.id == selected.id:
                self._list.setCurrentItem(item)
        if self._list.count() and self._selected() is None:
            self._list.setCurrentRow(0)
        self._list.blockSignals(False)
        self._selection_changed()

    def select(self, watch: Watch) -> None:
        for row in range(self._list.count()):
            if self._list.item(row).data(Qt.ItemDataRole.UserRole).id == watch.id:
                self._list.setCurrentRow(row)

    def _selection_changed(self) -> None:
        self._update_buttons()
        watch = self._selected()
        name = watch.name if watch else None
        if name != self._chart_name:
            self._chart_name, self._sales = name, []
            self._chart_note.setText("")
            if watch:
                self._load_sales(name)
        self._draw_chart()

    def _load_sales(self, name: str) -> None:
        def loaded(sales):
            if name == self._chart_name:
                self._sales = sales
                self._chart_note.setText("")
                self._draw_chart()

        def failed(error):
            if name == self._chart_name:
                self._chart_note.setText(str(error))
                self._draw_chart()

        if not self._sales:
            self._chart_note.setText("Загружаю продажи Steam…")
        self._run(lambda: self._services.steam_sales(name), loaded, failed)

    def _draw_chart(self) -> None:
        watch = self._selected()
        self._chart_card.setVisible(watch is not None)
        if watch is None:
            return
        limit = "" if watch.max_float is None else (
            f" (LIS-SKINS с float до {watch.max_float:g}, Steam с любым)")
        self._chart_title.setText(watch.name + limit)
        self._chart_note.setVisible(bool(self._chart_note.text()))
        today = date.today()
        lows = self._store.lows(watch.id, today - timedelta(days=DAYS))
        self.chart.show_prices(self._sales, lows, watch.max_price, today)

    def _selected(self) -> Watch | None:
        items = self._list.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else None

    def _update_buttons(self) -> None:
        for button in (self._edit, self._delete):
            button.setEnabled(self._selected() is not None)

    def _load_names(self) -> None:
        if not self._loading_names:
            self._loading_names = True
            self._run(self._services.names, self._names_loaded, self._names_failed)

    def _names_loaded(self, names: list[str]) -> None:
        self._loading_names = False
        self._names = names

    def _names_failed(self, error: Exception) -> None:
        self._loading_names = False
        self.statusBar().showMessage(f"Список скинов не загрузился. {error}")

    def _add(self) -> None:
        if not self._names:
            self._load_names()
            self.statusBar().showMessage(
                "Список скинов загружается, попробуйте через несколько секунд")
            return
        dialog = WatchDialog(self._names, parent=self)
        if dialog.exec():
            self.save_watch(dialog.watch())

    def _edit_selected(self) -> None:
        watch = self._selected()
        if watch:
            dialog = WatchDialog(self._names, watch, self)
            if dialog.exec():
                self.save_watch(dialog.watch())

    def _delete_selected(self) -> None:
        watch = self._selected()
        if watch and QMessageBox.question(
                self, "Удалить скин",
                f"Удалить {watch.name} и историю его цен?") == QMessageBox.StandardButton.Yes:
            self.delete_watch(watch)

    def save_watch(self, watch: Watch) -> None:
        self._store.save_watch(watch)
        self._watches_changed()
        self._request_check()

    def delete_watch(self, watch: Watch) -> None:
        self._store.delete_watch(watch.id)
        self._watches_changed()

    def _watches_changed(self) -> None:
        self._show_watches()
        self._drop_old_results()
        self._show_results()

    def _drop_old_results(self) -> None:
        """Results of deleted skins and of skins whose conditions changed."""
        current = {w.id: w for w in self._store.watches()}
        self._results = {i: r for i, r in self._results.items() if current.get(i) == r.watch}

    # Checks

    def _base_interval(self) -> int:
        return int(self._store.get("interval", DEFAULT_INTERVAL)) * 60

    def _request_check(self) -> None:
        """Something changed: check now, or once more if a check is already running."""
        if self._busy:
            self._check_again = True
        else:
            self.start_check()

    def _scheduled_check(self) -> None:
        self._scheduled = True
        self.start_check()

    def start_check(self) -> None:
        if self._busy:
            return
        if not self._services.has_token():
            self._stop("Чтобы следить за ценами, нужен токен LIS-SKINS")
            return
        self.timer.stop()
        self._busy = True
        self._token_changed = False
        self._check_button.setEnabled(False)
        self.statusBar().showMessage("Проверяю цены…")
        self._run(self._services.check, self._check_done, self._check_failed)

    def _check_done(self, check: CheckResult) -> None:
        rejected = check.auth_failed and not self._token_changed
        # Checks asked for by hand do not make the wait longer.
        if self._scheduled or self._interval == self._base or not check.rate_limited:
            self._interval = next_interval(self._base, self._interval, check)
        self._plan_next(stop=rejected)
        try:
            self._apply(check)
        except Exception as error:  # the next check is already planned
            self._report(f"Ошибка: {type(error).__name__}")
            return
        errors = [r.error for r in check.results if r.error]
        if rejected:
            reason = "LIS-SKINS не принял токен"
            self._stop(reason)
            self.stopped.emit(reason)
            return
        self._banner.hide()
        if check.rate_limited:
            self._report("LIS-SKINS просит делать запросы реже")
        else:
            self._report(errors[0] if errors else check.warning)
        if self._check_again and not check.rate_limited:
            self._check_again = False
            self.start_check()

    def _check_failed(self, error: Exception) -> None:
        self._plan_next(stop=False)
        self._outdated = set(self._results)
        self._show_results()
        self._report(f"Ошибка проверки: {type(error).__name__}")

    def _plan_next(self, stop: bool) -> None:
        """Comes before anything that can fail, so that checks never stop silently."""
        self._busy = self._scheduled = False
        self._check_button.setEnabled(True)
        if not stop:
            self.timer.start(self._interval * 1000)

    def _apply(self, check: CheckResult) -> None:
        answered = {r.watch.id for r in check.results if r.error is None}
        for result in check.results:
            if result.error is None or result.watch.id not in self._results:
                self._results[result.watch.id] = result
        self._outdated = set(self._results) - answered
        self._drop_old_results()
        self._show_results()
        if self._chart_name:
            self._load_sales(self._chart_name)  # cached, so usually instant
        self._draw_chart()

        watches = self._store.watches()
        offers = [o for r in check.results if r.watch in watches
                  for o in r.offers if o.discount is not None]
        # Claimed here, not in the checker: only offers that are really announced count.
        claims = self._store.claim_notifications([(o.listing.id, o.listing.price) for o in offers])
        fresh = [o for o, new in zip(offers, claims) if new]
        if fresh:
            self.notify.emit(fresh)

    def _report(self, problem: str | None) -> None:
        now = datetime.now()
        following = now + timedelta(seconds=self._interval)
        text = f"Проверено в {now:%H:%M}, следующая проверка в {following:%H:%M}"
        self.statusBar().showMessage(f"{problem}. {text}" if problem else text)

    # Settings

    def _stop(self, reason: str) -> None:
        self.timer.stop()
        self._banner_text.setText(reason)
        self._banner.show()
        self.statusBar().showMessage("Проверки остановлены: нужен токен")

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._base_interval() // 60, self._services.has_token(), self)
        if not dialog.exec():
            return
        if dialog.interval.value() * 60 != self._base:
            self._store.set("interval", str(dialog.interval.value()))
            self._base = self._interval = self._base_interval()
            if self.timer.isActive():
                self.timer.start(self._interval * 1000)
        token = dialog.token.text().strip()
        if token:
            self.apply_token(token)

    def apply_token(self, token: str) -> None:
        self.statusBar().showMessage("Проверяю токен…")

        def accepted(_):
            self._services.save_token(token)
            self._banner.hide()
            self._token_changed = True
            self._request_check()

        def rejected(error):
            if isinstance(error, AuthError):
                self.statusBar().showMessage("Токен не подошёл, проверьте его в профиле LIS-SKINS")
            else:
                self.statusBar().showMessage(f"Токен не сохранён, проверить его не удалось. {error}")

        self._run(lambda: self._services.check_token(token), accepted, rejected)

    # Offers

    def _show_results(self) -> None:
        results = list(self._results.values())
        found = [r for r in results if r.offers]
        found.sort(key=lambda r: -(r.offers[0].discount or 0))
        waiting = [r for r in results if not r.offers]
        good = sum(o.discount is not None for r in found for o in r.offers)
        self._title.setText(f"Выгодные сейчас ({good})")

        content = QWidget()
        layout = QVBoxLayout(content)
        if not self._store.watches():
            layout.addWidget(label("Добавьте скин, и программа начнёт следить за его ценой",
                                   "muted"))
        elif results and not found:
            layout.addWidget(label("Выгодных лотов нет", "name"))
        for result in found:
            for offer in result.offers[:OFFERS_PER_SKIN]:
                layout.addWidget(self._card(offer, result.watch.id in self._outdated))
            extra = len(result.offers) - OFFERS_PER_SKIN
            if extra > 0:
                layout.addWidget(label(f"{result.watch.name}: ещё {extra}", "muted"))
        for result in waiting:
            layout.addWidget(label(f"{result.watch.name}: {self._waiting_text(result)}", "muted"))
        layout.addStretch()
        self._scroll.setWidget(content)

    def _waiting_text(self, result: WatchResult) -> str:
        if result.error:
            return result.error
        text = f"сейчас от ${result.lowest.price:.2f}" if result.lowest else "подходящих лотов нет"
        if result.reference:
            text += f", рынок ${result.reference.price:.2f}"
        return f"{text} (устарело)" if result.watch.id in self._outdated else text

    def _card(self, offer: Offer, outdated: bool) -> QFrame:
        card = QFrame(objectName="card")
        row = QHBoxLayout(card)
        picture = label("нет картинки", "muted")
        picture.setFixedSize(112, 84)
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._images.load(offer.listing.name, picture)
        row.addWidget(picture)

        prices = QHBoxLayout()
        prices.setSpacing(12)
        prices.addWidget(label(f"${offer.listing.price:.2f}", "price"))
        if offer.reference:
            prices.addWidget(label(format_discount(offer), "discount"))
            prices.addWidget(label(f"рынок ${offer.reference.price:.2f}", "muted"))
            if offer.reference.preliminary:
                prices.addWidget(label("предварительно", "warning"))
        else:
            prices.addWidget(label("рыночная цена неизвестна", "warning"))
        if outdated:
            prices.addWidget(label("устарело", "warning"))
        prices.addStretch()

        details = QVBoxLayout()
        details.addWidget(label(offer.listing.name, "name"))
        details.addLayout(prices)
        details.addWidget(label(f"{format_float(offer.listing.float_value)}, "
                                f"{format_lock(offer.listing.unlock_at)}", "muted"))
        row.addLayout(details, 1)

        button = QPushButton("Открыть", objectName="primary")
        button.clicked.connect(lambda: open_listing(offer))
        row.addWidget(button)
        return card


def open_listing(offer: Offer) -> None:
    QDesktopServices.openUrl(QUrl(market_url(offer.listing.name)))
