"""Main window: watch list on the left, good offers on the right."""

import threading
from datetime import date, datetime, timedelta

import shiboken6
from PySide6.QtCore import QObject, QSize, QStringListModel, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QPalette, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QCompleter, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSpinBox, QStackedWidget, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget)

from . import autostart
from .api import ApiError, AuthError, market_url
from .checker import CheckResult, WatchResult, next_interval
from .images import icon_url, image_url
from .kinds import KINDS, kind_of
from .models import Deal, Listing, Offer, Owned, Quote, Sale, Watch
from .price_chart import PERIODS, PriceChart
from .scoring import reference_price, steam_price
from .search import find
from .updates import DOWNLOAD

OFFERS_PER_SKIN = 5
MAX_DEALS = 50
ALERT_DEAL = 0.10
DEFAULT_DROP = "5"
DEFAULT_RISE = "15"
MIN_RISEN_VALUE = 1  # dollars; cheaper items are not worth a message
FALLING = -0.10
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
QTableWidget { background: #20232a; border: none; gridline-color: #2f3542; }
QHeaderView::section { background: #2f3542; border: none; padding: 5px; }
QListWidget::item { padding: 8px; border-radius: 6px; }
QListWidget::item:selected { background: #2f3542; color: #ffffff; }
QPushButton { background: #2f3542; border: none; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { background: #3b4354; }
QPushButton:disabled { color: #6b7280; }
QPushButton#period { padding: 3px 10px; }
QPushButton#period:checked { background: #2f7d5b; }
QPushButton#primary { background: #2f7d5b; }
QPushButton#primary:hover { background: #38946c; }
QScrollArea { border: none; }
QTabWidget::pane { border: none; }
QTabBar::tab { border: none; font-size: 15px; font-weight: 600; color: #9aa1ad; padding: 8px 14px; }
QTabBar::tab:selected { color: #ffffff; border-bottom: 2px solid #2f7d5b; }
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


def format_change(change: float) -> str:
    return f"{'−' if change < 0 else '+'}${abs(change):.2f}"


def format_owned(owned: Owned, cost: float | None = None, fee: float = 0) -> str:
    if owned.value is None:
        return "цена неизвестна"
    prices = [f"Skinport ${owned.sold:.2f}"] if owned.sold else []
    if owned.lis:
        prices.append(f"LIS-SKINS от ${owned.lis:.2f}")
    if cost:
        paid = cost * owned.item.count
        profit = owned.value * (1 - fee) - paid
        prices.append(f"куплено по ${cost:.2f}, {format_change(profit)} ({profit / paid * 100:+.0f}%)")
    if owned.rise >= 0.05:
        prices.append(f"на {owned.rise * 100:.0f}% дороже обычной цены месяца")
    return f"${owned.value:.2f}: {', '.join(prices)}"


def compare(price: float, market: float) -> str:
    """How far a price is from what the skin usually costs."""
    percent = round((price / market - 1) * 100)
    if not percent:
        return f"по цене рынка (${market:.2f})"
    return f"на {abs(percent)}% {'дороже' if percent > 0 else 'дешевле'} рынка (${market:.2f})"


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
        def show(pixmap):
            if shiboken6.isValid(target):  # the card may be gone by now
                target.setPixmap(pixmap)

        url = image_url(name)
        if url:
            self.fetch(url, show)

    def fetch(self, url: str, show) -> None:
        if url in self._cache:
            show(self._cache[url])
            return
        reply = self._network.get(QNetworkRequest(QUrl(url)))
        reply.finished.connect(lambda: self._loaded(reply, url, show))

    def _loaded(self, reply: QNetworkReply, url: str, show) -> None:
        pixmap = QPixmap()
        if reply.error() == QNetworkReply.NetworkError.NoError and pixmap.loadFromData(
                reply.readAll()):
            pixmap = pixmap.scaled(112, 84, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            self._cache[url] = pixmap
            show(pixmap)
        reply.deleteLater()


class SortedItem(QTableWidgetItem):
    """A table cell sorted by its value, not by its text."""

    def __init__(self, text: str, value):
        super().__init__(text)
        self._value = value

    def __lt__(self, other) -> bool:
        return self._value < other._value


class WatchDialog(QDialog):
    """Conditions for a notification."""

    def __init__(self, watch: Watch, quote: Quote | None, market: float | None,
                 lows: list[tuple[date, float]] = (), parent=None):
        """`lows` are the lowest LIS-SKINS prices of the recorded days, for any float."""
        super().__init__(parent)
        self._lowest = min((price for _, price in lows), default=None)
        self._watch, self._quote, self._market = watch, quote, market
        self.setWindowTitle("Когда сообщить о скине")
        self.setMinimumWidth(480)

        self.max_price = QDoubleSpinBox(minimum=0.01, maximum=100000, prefix="$",
                                        value=watch.max_price)
        self.use_float = QCheckBox("Ограничить float")
        self.max_float = QDoubleSpinBox(decimals=3, maximum=1, singleStep=0.01, value=0.15)
        self.max_float.setEnabled(False)
        self.use_float.toggled.connect(self.max_float.setEnabled)
        if watch.max_float is not None:
            self.use_float.setChecked(True)
            self.max_float.setValue(watch.max_float)
        self.discount = QSpinBox(minimum=1, maximum=90, suffix="%",
                                 value=round(watch.min_discount * 100))
        self.warning = label("", "warning")
        self.trigger = label("")
        self.max_price.valueChanged.connect(self._explain)
        self.discount.valueChanged.connect(self._explain)
        self.use_float.toggled.connect(self._explain)

        buttons = QDialogButtonBox()
        buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        form = QFormLayout(self)
        form.addRow(label(watch.name, "name"))
        if quote:
            now = f"Сейчас на LIS-SKINS от ${quote.price:.2f}"
            self.now = label(f"{now}, {compare(quote.price, market)}" if market else now, "muted")
            form.addRow(self.now)
        if lows:
            day, price = min(lows, key=lambda x: (x[1], -x[0].toordinal()))
            form.addRow(label(f"Самая низкая цена с {lows[0][0]:%d.%m.%Y}: ${price:.2f} "
                              f"({day:%d.%m})", "muted"))
        form.addRow("Цена не выше", self.max_price)
        form.addRow("", label("Больше этой суммы вы не готовы заплатить", "muted"))
        form.addRow("Скидка не меньше", self.discount)
        form.addRow("", label("На сколько лот должен быть дешевле рынка", "muted"))
        form.addRow(self.use_float, self.max_float)
        form.addRow("", label("Чем меньше float, тем меньше износ", "muted"))
        form.addRow(self.trigger)
        form.addRow(self.warning)
        form.addRow(buttons)
        self._explain()

    def _explain(self) -> None:
        # Listings within a float limit have a market price of their own.
        known = self._market is not None and not self.use_float.isChecked()
        self.trigger.setVisible(known)
        price = self.max_price.value()
        if known:
            price = min(price, self._market * (1 - self.discount.value() / 100))
            self.trigger.setText(f"Уведомление придёт при цене до ${price:.2f}")
        far = self._quote is not None and self.max_price.value() < self._quote.price / 2
        rare = self._lowest is not None and price < self._lowest
        self.warning.setVisible(far or rare)
        if far:
            self.warning.setText(
                f"Скин стоит от ${self._quote.price:.2f}, за такую цену лотов не найдётся")
        elif rare:
            self.warning.setText("Так дёшево за время наблюдений скин не стоил")
        self.adjustSize()

    def watch(self) -> Watch:
        return Watch(self._watch.id, self._watch.name, self.max_price.value(),
                     self.max_float.value() if self.use_float.isChecked() else None,
                     self.discount.value() / 100)


class SettingsDialog(QDialog):
    def __init__(self, interval: int, has_token: bool, deals: bool, drop: int,
                 rise: int, fee: int, telegram: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Настройки")
        self.setMinimumWidth(600)
        self.token = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Сохранён, введите новый для замены" if has_token
                                      else "Токен из профиля LIS-SKINS")
        self.interval = QSpinBox(minimum=1, maximum=120, suffix=" мин", value=interval)
        self.deals = QCheckBox("Сообщать о новых находках от 10%")
        self.deals.setChecked(deals)
        self.drop = QSpinBox(maximum=90, suffix="%", specialValueText="не сообщать", value=drop)
        self.rise = QSpinBox(maximum=90, suffix="%", specialValueText="не сообщать", value=rise)
        self.fee = QSpinBox(maximum=50, suffix="%", specialValueText="не учитывать", value=fee)
        self.autostart = QCheckBox("Запускать вместе с Windows")
        self.telegram = QCheckBox("Присылать уведомления в Telegram")
        self.telegram.setChecked(telegram)
        self.bot = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.bot.setPlaceholderText("Сохранён, введите новый для замены" if telegram
                                    else "Токен вашего бота из @BotFather")
        self.bot.setEnabled(telegram)
        self.telegram.toggled.connect(self.bot.setEnabled)
        buttons = QDialogButtonBox()
        buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow("Токен LIS-SKINS", self.token)
        form.addRow("Проверять каждые", self.interval)
        form.addRow("Сообщать о падении цены за неделю на", self.drop)
        form.addRow("Сообщать о росте цены предметов инвентаря на", self.rise)
        form.addRow("Комиссия при продаже", self.fee)
        form.addRow(self.deals)
        if autostart.available():
            self.autostart.setChecked(autostart.is_on())
            form.addRow(self.autostart)
        form.addRow(self.telegram)
        form.addRow("Токен бота", self.bot)
        form.addRow(buttons)


class BrowserDialog(QDialog):
    """Steam answers a browser even when it refuses the app."""

    def __init__(self, open_page, paste, parent=None):
        super().__init__(parent)
        self._paste = paste
        self.setWindowTitle("Инвентарь через браузер")
        self.setMinimumWidth(480)
        self.open = QPushButton("Открыть страницу Steam")
        self.open.clicked.connect(open_page)
        self.insert = QPushButton("Вставить", objectName="primary")
        self.insert.clicked.connect(self._insert)
        self.problem = label("", "warning")
        self.problem.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(label("1. Откройте страницу. Там будет много непонятного текста, "
                               "так и должно быть."))
        layout.addWidget(self.open, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(label("2. На этой странице нажмите Ctrl+A, затем Ctrl+C."))
        layout.addWidget(label("3. Вернитесь сюда и нажмите «Вставить»."))
        layout.addWidget(self.insert, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.problem)

    def _insert(self) -> None:
        try:
            self._paste(QApplication.clipboard().text())
        except ApiError as error:
            self.problem.setText(str(error))
        else:
            self.accept()


class MainWindow(QMainWindow):
    notify = Signal(list)  # new offers of one check
    deals_found = Signal(list)
    dropped = Signal(list)
    risen = Signal(list)  # inventory items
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
        # The skin in the lower card: found by search or selected in the list.
        self._skin: str | None = None
        self._found = False
        self._quote: Quote | None = None
        self._sales: list[Sale] = []
        self._sold: float | None = None  # on Skinport
        self._deals: list[Deal] = []
        self._owned: list[Owned] = []
        self._owned_problem = ""  # why the items are not fresh
        self._update_day: date | None = None
        self._images = ImageLoader(self)
        self._base = self._interval = self._base_interval()
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._scheduled_check)

        self.setWindowTitle("Монитор скинов LIS-SKINS")
        self.resize(1100, 820)
        self._build()
        self._show_watches()
        self._show_results()
        self._load_names()
        self._load_deals()
        self._load_inventory()
        self._look_for_update()
        self.start_check()

    # Layout

    def _build(self) -> None:
        self._list = QListWidget()
        self._list.setWordWrap(False)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemDoubleClicked.connect(self._edit_selected)
        self._list.itemSelectionChanged.connect(self._selection_changed)
        self._edit = QPushButton("Изменить")
        self._edit.clicked.connect(self._edit_selected)
        self._delete = QPushButton("Удалить")
        self._delete.clicked.connect(self._delete_selected)
        buttons = QHBoxLayout()
        for button in (self._edit, self._delete):
            buttons.addWidget(button)

        left = QVBoxLayout()
        left.addWidget(label("Мои скины", "title"))
        left.addWidget(self._list)
        left.addLayout(buttons)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Найти скин, например fire serpent minimal")
        self.search.setClearButtonEnabled(True)
        self._found_names = QStringListModel(self)
        completer = QCompleter(self._found_names, self)
        completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        completer.setMaxVisibleItems(12)
        self.search.setCompleter(completer)
        self.search.textEdited.connect(self._suggest)
        self.search.returnPressed.connect(self._search_entered)
        completer.activated[str].connect(self.show_skin)

        self._check_button = QPushButton("Проверить сейчас")
        self._check_button.clicked.connect(self.start_check)
        settings = QPushButton("Настройки")
        settings.clicked.connect(self._open_settings)
        corner = QWidget()
        header = QHBoxLayout(corner)
        header.setContentsMargins(0, 0, 0, 6)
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

        self._update = QFrame(objectName="banner")
        update = QHBoxLayout(self._update)
        update.addWidget(label("Вышла новая версия программы"))
        update.addStretch()
        download = QPushButton("Скачать", objectName="primary")
        download.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(DOWNLOAD)))
        later = QPushButton("Скрыть")
        later.clicked.connect(self._update.hide)
        update.addWidget(download)
        update.addWidget(later)
        self._update.hide()

        self._scroll = QScrollArea(widgetResizable=True)
        right = QVBoxLayout()
        self.tabs = QTabWidget()
        self.tabs.addTab(self._scroll, "")
        self.tabs.addTab(self._build_deals(), "Находки")
        self.tabs.setCornerWidget(corner)
        self.tabs.addTab(self._build_inventory(), "Инвентарь")
        self.tabs.currentChanged.connect(self._load_deals)
        right.addWidget(self._update)
        right.addWidget(self._banner)
        right.addWidget(self.tabs, 1)
        right.addWidget(self._build_skin_card())

        columns = QHBoxLayout()
        columns.addLayout(left, 1)
        columns.addLayout(right, 2)
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.addWidget(self.search)
        layout.addLayout(columns)
        self.setCentralWidget(root)

    def _build_deals(self) -> QWidget:
        self.price_from = QSpinBox(maximum=100000, prefix="$",
                                   value=int(self._store.get("deals_from", "10")))
        self.price_to = QSpinBox(maximum=100000, prefix="$",
                                 value=int(self._store.get("deals_to", "100")))
        budget = QHBoxLayout()
        for widget in (label("Цена от"), self.price_from, label("до"), self.price_to):
            budget.addWidget(widget)
        self.deals_kind = QComboBox()
        for kind in ("Все типы", *KINDS):
            self.deals_kind.addItem(kind)
        self.deals_kind.setCurrentText(self._store.get("deals_kind", "Все типы"))
        self.deals_kind.currentIndexChanged.connect(self._deals_view_changed)
        budget.addWidget(self.deals_kind)
        budget.addStretch()
        self.deals_order = QComboBox()
        self.deals_order.addItem("Сначала больше экономия", "money")
        self.deals_order.addItem("Сначала больше скидка", "percent")
        self.deals_order.setCurrentIndex(
            self.deals_order.findData(self._store.get("deals_order", "money")))
        self.deals_order.currentIndexChanged.connect(self._deals_view_changed)
        budget.addWidget(self.deals_order)
        self._deals_note = label("Ищу выгодные скины…", "muted")
        self.deals = QListWidget()
        self.deals.itemClicked.connect(
            lambda item: self.show_skin(item.data(Qt.ItemDataRole.UserRole)))
        for box in (self.price_from, self.price_to):
            box.valueChanged.connect(self._deals_view_changed)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addLayout(budget)
        layout.addWidget(self._deals_note)
        layout.addWidget(self.deals, 1)
        self._hide_deal = QPushButton("Не показывать этот скин")
        self._hide_deal.clicked.connect(self._hide_selected_deal)
        self._unhide = QPushButton()
        self._unhide.clicked.connect(self._unhide_deals)
        self.deals.itemSelectionChanged.connect(
            lambda: self._hide_deal.setEnabled(bool(self.deals.selectedItems())))
        self._hide_deal.setEnabled(False)
        self._unhide.hide()
        buttons = QHBoxLayout()
        buttons.addWidget(self._hide_deal)
        buttons.addWidget(self._unhide)
        buttons.addStretch()
        layout.addLayout(buttons)
        return page

    def _build_inventory(self) -> QWidget:
        self.profile = QLineEdit(self._store.get("steam_profile", ""))
        self.profile.setPlaceholderText("Ссылка на ваш профиль Steam")
        self.profile.returnPressed.connect(self._profile_entered)
        show = QPushButton("Показать")
        show.clicked.connect(self._profile_entered)
        row = QHBoxLayout()
        browser = QPushButton("Через браузер")
        browser.clicked.connect(self._open_browser_dialog)
        row.addWidget(self.profile, 1)
        row.addWidget(show)
        row.addWidget(browser)
        self._worth = label("", "price")
        self._worth_note = label("Инвентарь должен быть открыт для всех в настройках "
                                 "приватности Steam", "muted")
        self._worth_note.setWordWrap(True)
        self.owned = QListWidget()
        self.owned.setIconSize(QSize(56, 42))
        self.owned.itemClicked.connect(
            lambda item: self.show_skin(item.data(Qt.ItemDataRole.UserRole)))
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addLayout(row)
        layout.addWidget(self._worth)
        layout.addWidget(self._worth_note)
        self.worth_chart = PriceChart("стоимость инвентаря")
        self._owned_views = QStackedWidget()
        self._owned_views.addWidget(self.owned)
        self._owned_views.addWidget(self.worth_chart)
        layout.addWidget(self._owned_views, 1)
        self._cost = QPushButton("Указать цену покупки")
        self._cost.clicked.connect(self._ask_cost)
        self._cost.setEnabled(False)
        self.owned.itemSelectionChanged.connect(
            lambda: self._cost.setEnabled(bool(self.owned.selectedItems())))
        buttons = QHBoxLayout()
        for button in self._switch({"Предметы": 0, "Стоимость по дням": 1}, 0, self._show_owned_view):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(self._cost)
        layout.addLayout(buttons)
        self._worth.hide()
        return page

    def _build_skin_card(self) -> QFrame:
        self._skin_card = QFrame(objectName="card")
        self._skin_picture = label("", "muted")
        self._skin_picture.setFixedSize(112, 84)
        self._skin_picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._skin_title = label("", "name")
        self._skin_price = label("", "name")
        self._skin_market = label("")
        self._skin_steam = label("", "muted")
        self._skin_note = label("", "warning")
        details = QVBoxLayout()
        for widget in (self._skin_title, self._skin_price, self._skin_market, self._skin_steam,
                       self._skin_note):
            details.addWidget(widget)

        self.follow = QPushButton("Следить", objectName="primary")
        self.follow.clicked.connect(self._follow)
        site = QPushButton("Открыть на LIS-SKINS")
        site.clicked.connect(lambda: open_skin(self._skin))

        row = QHBoxLayout()
        row.addWidget(self._skin_picture)
        row.addLayout(details, 1)
        row.addWidget(site)
        row.addWidget(self.follow)
        self.chart = PriceChart()
        self.lots = QTableWidget(0, 3)
        self.lots.setHorizontalHeaderLabels(["Цена", "Float", "Обмен"])
        self.lots.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.lots.verticalHeader().hide()
        self.lots.horizontalHeader().setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self.lots.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.lots.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._lots_note = label("", "muted")
        lots_page = QWidget()
        lots_layout = QVBoxLayout(lots_page)
        lots_layout.setContentsMargins(0, 0, 0, 0)
        lots_layout.addWidget(self._lots_note)
        lots_layout.addWidget(self.lots, 1)
        self._views = QStackedWidget()
        self._views.setFixedHeight(210)
        self._views.addWidget(self.chart)
        self._views.addWidget(lots_page)

        self._period_buttons = QWidget()
        periods = QHBoxLayout(self._period_buttons)
        periods.setContentsMargins(0, 0, 0, 0)
        for button in self._switch(PERIODS, self.chart.days, self.chart.set_period):
            periods.addWidget(button)
        views = QHBoxLayout()
        for button in self._switch({"График": 0, "Лоты": 1}, 0, self._show_view):
            views.addWidget(button)
        views.addStretch()
        views.addWidget(self._period_buttons)
        layout = QVBoxLayout(self._skin_card)
        layout.addLayout(row)
        layout.addLayout(views)
        layout.addWidget(self._views)
        return self._skin_card

    def _switch(self, options: dict, chosen, choose) -> list[QPushButton]:
        """Buttons of which exactly one is pressed."""
        group, buttons = QButtonGroup(self), []
        for text, value in options.items():
            button = QPushButton(text, objectName="period")
            button.setCheckable(True)
            button.setChecked(value == chosen)
            button.clicked.connect(lambda _, value=value: choose(value))
            group.addButton(button)
            buttons.append(button)
        return buttons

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
        if self._list.count() and self._selected() is None and not self._found:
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
        if watch:
            self._found = False
            self._show(watch.name)
        elif not self._found:
            self._show(None)

    def _selected(self) -> Watch | None:
        items = self._list.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else None

    def _update_buttons(self) -> None:
        for button in (self._edit, self._delete):
            button.setEnabled(self._selected() is not None)

    # Search

    def _load_names(self) -> None:
        if not self._loading_names:
            self._loading_names = True
            self._run(self._services.names, self._names_loaded, self._names_failed)

    def _names_loaded(self, names: list[str]) -> None:
        self._loading_names = False
        self._names = names
        self._suggest(self.search.text())

    def _names_failed(self, error: Exception) -> None:
        self._loading_names = False
        self.statusBar().showMessage(f"Список скинов не загрузился. {error}")

    def _suggest(self, text: str) -> None:
        if not self._names:
            self._load_names()
        self._found_names.setStringList(find(text, self._names))

    def suggestions(self) -> list[str]:
        return self._found_names.stringList()

    def _search_entered(self) -> None:
        names = find(self.search.text(), self._names)
        if names:
            self.show_skin(names[0])
        elif not self._names:
            self.statusBar().showMessage("Список скинов ещё загружается")
        elif self.search.text().strip():
            self.statusBar().showMessage("По этому запросу ничего не нашлось")

    def show_skin(self, name: str) -> None:
        """Price and chart of any skin, whether it is watched or not."""
        self._found = True
        self._list.blockSignals(True)
        self._list.clearSelection()
        self._list.setCurrentRow(-1)
        self._list.blockSignals(False)
        self._update_buttons()
        self._show(name)

    def _follow(self) -> None:
        price = self._quote.price if self._quote else 10
        dialog = WatchDialog(Watch(None, self._skin, price), self._quote, self._market(),
                             self._lows(self._skin), self)
        if dialog.exec():
            self._found = False
            self.save_watch(dialog.watch())

    def _lows(self, name: str) -> list[tuple[date, float]]:
        return self._store.market_lows(name, date.min)

    def _look_for_update(self) -> None:
        """Once a day."""
        if self._update_day != date.today():
            self._update_day = date.today()
            self._run(self._services.newer_version,
                      lambda number: self._update.setVisible(number is not None),
                      lambda error: None)

    # Deals among all skins

    def _load_deals(self) -> None:
        def loaded(deals):
            self._deals = deals
            self._show_deals()
            self._announce_deals()

        self._run(self._services.deals, loaded,
                  lambda error: self._deals_note.setText(f"Список не обновился. {error}"))

    def _deals_view_changed(self) -> None:
        self._store.set("deals_from", str(self.price_from.value()))
        self._store.set("deals_to", str(self.price_to.value()))
        self._store.set("deals_order", self.deals_order.currentData())
        self._store.set("deals_kind", self.deals_kind.currentText())
        self._show_deals()

    def _hide_selected_deal(self) -> None:
        for item in self.deals.selectedItems():
            self._store.hide(item.data(Qt.ItemDataRole.UserRole))
        self._show_deals()

    def _unhide_deals(self) -> None:
        self._store.unhide_all()
        self._show_deals()

    def _announce_deals(self) -> None:
        good = [d for d in self._deals if d.discount >= ALERT_DEAL]
        # Filtered out deals are remembered too, a wider filter is not news.
        claims = self._store.claim_alerts(date.today(), [(f"deal:{d.name}", d.price) for d in good])
        wanted = self._wanted()
        fresh = [d for d, new in zip(good, claims) if new and d in wanted]
        first_time = not self._store.get("deals_known", "")
        self._store.set("deals_known", "1")
        if fresh and not first_time and self._deal_alerts():
            self.deals_found.emit(fresh)

    def _wanted(self) -> list[Deal]:
        low, high = self.price_from.value(), self.price_to.value()
        any_kind, hidden = self.deals_kind.currentIndex() == 0, self._store.hidden()
        return [d for d in self._deals if low <= d.price <= high and d.name not in hidden
                and (any_kind or kind_of(d.name) == self.deals_kind.currentText())]

    def _show_deals(self) -> None:
        found = self._wanted()
        if self.deals_order.currentData() == "money":
            found.sort(key=lambda d: d.price - d.market)
        self.tabs.setTabText(1, f"Находки ({len(found)})")
        self._deals_note.setText(
            "Самый дешёвый лот LIS-SKINS против обычной цены продажи на Skinport" if found
            else "Сейчас ничего выгодного с такими условиями нет")
        hidden = len(self._store.hidden())
        self._unhide.setText(f"Вернуть скрытые ({hidden})")
        self._unhide.setVisible(hidden > 0)
        scrolled = self.deals.verticalScrollBar().value()
        self.deals.clear()
        for deal in found[:MAX_DEALS]:
            item = QListWidgetItem(f"{deal.name}\n${deal.price:.2f} вместо обычных ${deal.market:.2f}: дешевле "
                                   f"на ${deal.market - deal.price:.2f} ({deal.discount * 100:.0f}%)"
                                   + (f"\nДешевеет: за 3 месяца {deal.trend * 100:.0f}%"
                                      .replace("-", "−") if deal.trend <= FALLING else ""))
            item.setData(Qt.ItemDataRole.UserRole, deal.name)
            self.deals.addItem(item)
        self.deals.verticalScrollBar().setValue(scrolled)

    # Inventory

    def _profile_entered(self) -> None:
        link = self._use_profile()
        if link:
            self._worth_note.setText("Загружаю инвентарь…")
        self._load_inventory(force=True)

    def _open_browser_dialog(self) -> None:
        link = self._use_profile()
        if not link:
            self._worth_note.setText("Сначала вставьте ссылку на свой профиль Steam")
            return
        dialog = BrowserDialog(self.open_inventory_page, self.paste_inventory, self)
        dialog.exec()

    def open_inventory_page(self) -> None:
        link = self._store.get("steam_profile", "")
        self._run(lambda: self._services.inventory_url(link),
                  lambda url: QDesktopServices.openUrl(QUrl(url)),
                  lambda error: self._worth_note.setText(str(error)))

    def paste_inventory(self, text: str) -> None:
        self._services.paste_inventory(self._store.get("steam_profile", ""), text)
        self._load_inventory()

    def _use_profile(self) -> str:
        link = self.profile.text().strip()
        if link != self._store.get("steam_profile", ""):
            self._store.set("steam_profile", link)
            self._store.forget_worth()
            self._owned = []
            self.worth_chart.show_prices([], [], None, date.today())
            self._worth.hide()
            self.owned.clear()
        return link

    def _load_inventory(self, force: bool = False) -> None:
        link = self._store.get("steam_profile", "")
        if not link:
            return

        def of_this_profile(action):
            return lambda value: (link == self._store.get("steam_profile", "")) and action(value)

        def loaded(answer):
            self._owned, self._owned_problem = answer
            self._store.record_worth(date.today(), sum(o.value or 0 for o in self._owned))
            self._show_inventory()
            self._announce_rises()

        self._run(lambda: self._services.inventory(link, force),
                  of_this_profile(loaded), of_this_profile(lambda error: self._worth_note.setText(str(error))))

    def _show_owned_view(self, index: int) -> None:
        self._owned_views.setCurrentIndex(index)
        self._cost.setVisible(index == 0)

    def _announce_rises(self) -> None:
        percent = int(self._store.get("rise_percent", DEFAULT_RISE))
        if not percent:
            return
        risen = [o for o in self._owned
                 if o.rise >= percent / 100 - 1e-9 and o.value >= MIN_RISEN_VALUE]
        # Alerts repeat when a price falls further; the inverse price makes it "rises further".
        claims = self._store.claim_alerts(
            date.today(), [(f"rise:{o.item.name}", 1 / o.sold) for o in risen])
        fresh = [o for o, new in zip(risen, claims) if new]
        if fresh:
            self.risen.emit(sorted(fresh, key=lambda o: -o.rise * o.value))

    def _ask_cost(self) -> None:
        name = self.owned.selectedItems()[0].data(Qt.ItemDataRole.UserRole)
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Цена покупки")
        dialog.setLabelText(f"{name}\nСколько вы заплатили за одну штуку, $ (0, чтобы убрать)")
        dialog.setInputMode(QInputDialog.InputMode.DoubleInput)
        dialog.setDoubleRange(0, 100000)
        dialog.setDoubleDecimals(2)
        dialog.setDoubleValue(self._store.costs().get(name, 0))
        dialog.setOkButtonText("Сохранить")
        dialog.setCancelButtonText("Отмена")
        if dialog.exec():
            self.save_cost(name, dialog.doubleValue())

    def save_cost(self, name: str, price: float) -> None:
        self._store.set_cost(name, price)
        self._show_inventory()

    def _show_inventory(self) -> None:
        owned, costs = self._owned, self._store.costs()
        total = sum(o.value or 0 for o in owned)
        today = date.today()
        fee = int(self._store.get("sale_fee", "0")) / 100
        self._worth.setText(f"≈ ${total:.2f}")
        self._worth.show()
        notes = [f"Предметов: {sum(o.item.count for o in owned)}"]
        if unknown := sum(o.value is None for o in owned):
            notes.append(f"без цены: {unknown}")
        history = self._store.worth()
        for text, days in (("за день", 1), ("за неделю", 7), ("за месяц", 30)):
            before = [value for day, value in history if day == today - timedelta(days=days)]
            if before:
                notes.append(f"{text} {format_change(total - before[0])}")
        note = ", ".join(notes) + (
            f". На руки после комиссии {fee * 100:.0f}%: ${total * (1 - fee):.2f}" if fee
            else ". Комиссия при продаже не учтена")
        bought = [o for o in owned if o.value is not None and o.item.name in costs]
        if bought:
            profit = sum(o.value * (1 - fee) - costs[o.item.name] * o.item.count for o in bought)
            note += f". С учётом цен покупки: {format_change(profit)}"
        if self._owned_problem:
            note += f"\n{self._owned_problem}"
        self._worth_note.setText(note)

        self.worth_chart.show_prices([], history, None, today)

        scrolled = self.owned.verticalScrollBar().value()
        self.owned.clear()
        for one in sorted(owned, key=lambda o: -(o.value or 0)):
            count = f" ×{one.item.count}" if one.item.count > 1 else ""
            row = QListWidgetItem(f"{one.item.name}{count}\n{format_owned(one, costs.get(one.item.name), fee)}")
            row.setData(Qt.ItemDataRole.UserRole, one.item.name)
            self.owned.addItem(row)
            if one.item.icon:
                self._images.fetch(icon_url(one.item.icon), self._picture_of(one.item.name))
        self.owned.verticalScrollBar().setValue(scrolled)

    def _picture_of(self, name: str):
        # The list may be filled again before the picture comes, so the row is looked up then.
        def show(pixmap):
            for i in range(self.owned.count()):
                if self.owned.item(i).data(Qt.ItemDataRole.UserRole) == name:
                    self.owned.item(i).setIcon(pixmap)
        return show

    # Skin card

    def _show(self, name: str | None) -> None:
        if name != self._skin:
            self._skin, self._quote, self._sales, self._sold = name, None, [], None
            self._skin_note.setText("")
            self._skin_price.setText("Загружаю цену…")
            self._skin_picture.clear()
            self.lots.setRowCount(0)
            self._lots_note.setText("Загружаю лоты…")
            if name:
                self._images.load(name, self._skin_picture)
                self._load_skin()
        self._draw_skin()

    def _load_skin(self) -> None:
        name = self._skin
        if self._views.currentIndex() == 1:
            self._load_lots()

        def for_this_skin(action):
            def react(value):
                if name == self._skin:
                    action(value)
                    self._draw_skin()
            return react

        def priced(quote):
            self._quote = quote
            if not quote:
                self._skin_price.setText("сейчас нет в продаже на LIS-SKINS")

        def sold_on_skinport(price):
            self._sold = price

        def sold(sales):
            self._sales = sales
            self._skin_note.setText("")

        self._run(lambda: self._services.quote(name), for_this_skin(priced),
                  for_this_skin(lambda error: self._skin_price.setText(str(error))))
        self._run(lambda: self._services.sold_price(name), for_this_skin(sold_on_skinport),
                  lambda error: None)  # the market price then comes from the other sources
        self._run(lambda: self._services.steam_sales(name), for_this_skin(sold),
                  for_this_skin(lambda error: self._skin_note.setText(str(error))))

    def _show_view(self, index: int) -> None:
        self._views.setCurrentIndex(index)
        self._period_buttons.setVisible(index == 0)
        if index == 1:
            self._load_lots()

    def _load_lots(self) -> None:
        name = self._skin
        if not self._services.has_token():
            self._lots_note.setText("Чтобы видеть лоты, нужен токен LIS-SKINS")
            return

        def loaded(listings):
            if name == self._skin:
                self._show_lots(listings)

        def failed(error):
            if name == self._skin:
                self._lots_note.setText(str(error))

        self._run(lambda: self._services.listings(name), loaded, failed)

    def _show_lots(self, listings: list[Listing]) -> None:
        self._lots_note.setText(f"Самые дешёвые лоты: {len(listings)}. Нажмите на заголовок, "
                                "чтобы отсортировать" if listings else "Лотов сейчас нет")
        self.lots.setSortingEnabled(False)
        self.lots.setRowCount(len(listings))
        for row, x in enumerate(listings):
            self.lots.setItem(row, 0, SortedItem(f"${x.price:.2f}", x.price))
            self.lots.setItem(row, 1, SortedItem(
                format_float(x.float_value).removeprefix("float "),
                x.float_value if x.float_value is not None else 2.0))
            self.lots.setItem(row, 2, SortedItem(format_lock(x.unlock_at), x.unlock_at or ""))
        self.lots.setSortingEnabled(True)

    def _market(self) -> float | None:
        """Usual price of the shown skin with any float."""
        if self._skin is None:
            return None
        skin, today = Watch(None, self._skin, 0), date.today()
        reference = reference_price(skin, self._sold, self._store.daily_minima(skin, today), [],
                                    steam_price(self._sales, today))
        return reference.price if reference else None

    def _draw_skin(self) -> None:
        self._skin_card.setVisible(self._skin is not None)
        if self._skin is None:
            return
        watch, today = self._selected(), date.today()
        lows = dict(self._store.lows(watch, date.min) if watch
                    else self._store.market_lows(self._skin, date.min))
        if self._quote and not (watch and watch.max_float is not None):
            lows[today] = min(self._quote.price, lows.get(today, self._quote.price))

        market = self._market()
        if self._quote:
            price = f"LIS-SKINS от ${self._quote.price:.2f}, лотов: {self._quote.count}"
            self._skin_price.setText(price)
        self._skin_market.setText(f"Сейчас {compare(self._quote.price, market)}"
                                  if self._quote and market else "")
        limited = watch and watch.max_float is not None
        self._skin_title.setText(self._skin + (
            f" (LIS-SKINS на графике с float до {watch.max_float:g})" if limited else ""))
        recent, steam = steam_price(self._sales, today), ""
        if recent:
            steam = f"Steam, последние продажи ${recent:.2f}"
        elif self._sales:
            last = self._sales[-1]
            steam = f"Steam, последняя продажа {last.day:%d.%m.%Y} за ${last.price:.2f}"
        self._skin_steam.setText(steam)
        for widget in (self._skin_market, self._skin_steam, self._skin_note):
            widget.setVisible(bool(widget.text()))
        self.follow.setVisible(watch is None)
        self.chart.show_prices(self._sales, sorted(lows.items()),
                               watch.max_price if watch else None, today)

    # Changing the watch list

    def _edit_selected(self) -> None:
        watch = self._selected()
        if watch:
            dialog = WatchDialog(watch, self._quote, self._market(),
                                 self._lows(watch.name), self)
            if dialog.exec():
                self.save_watch(dialog.watch())

    def _delete_selected(self) -> None:
        watch = self._selected()
        if watch and QMessageBox.question(
                self, "Удалить скин",
                f"Удалить {watch.name} и историю его цен?") == QMessageBox.StandardButton.Yes:
            self.delete_watch(watch)

    def save_watch(self, watch: Watch) -> None:
        saved = self._store.save_watch(watch)
        self._watches_changed()
        if watch.id is None:
            self.select(saved)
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
        if self._skin:
            self._load_skin()  # mostly cached
        self._draw_skin()
        self._load_deals()
        self._load_inventory()
        self._look_for_update()

        watches = self._store.watches()
        offers = [o for r in check.results if r.watch in watches
                  for o in r.offers if o.discount is not None]
        # Claimed here, not in the checker: only offers that are really announced count.
        claims = self._store.claim_notifications([(o.listing.id, o.listing.price) for o in offers])
        fresh = [o for o, new in zip(offers, claims) if new]
        if fresh:
            self.notify.emit(fresh)
        self._announce_drops([r for r in check.results if r.watch in watches and r.drop])

    def _announce_drops(self, results: list[WatchResult]) -> None:
        percent = self._drop_percent()
        if not percent:
            return
        cheaper = [r for r in results if r.drop.share >= percent / 100 - 1e-9]
        claims = self._store.claim_alerts(
            date.today(), [(f"drop:{r.watch.id}", r.drop.price) for r in cheaper])
        fresh = [r.drop for r, new in zip(cheaper, claims) if new]
        if fresh:
            self.dropped.emit(sorted(fresh, key=lambda d: -d.share))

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

    def _deal_alerts(self) -> bool:
        return self._store.get("deal_alerts", "1") == "1"

    def _drop_percent(self) -> int:
        """0 turns these messages off."""
        return int(self._store.get("drop_percent", DEFAULT_DROP))

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._base_interval() // 60, self._services.has_token(),
                                self._deal_alerts(), self._drop_percent(),
                                int(self._store.get("rise_percent", DEFAULT_RISE)),
                                int(self._store.get("sale_fee", "0")),
                                self._services.telegram.has_token, self)
        if not dialog.exec():
            return
        self._store.set("deal_alerts", str(int(dialog.deals.isChecked())))
        self._store.set("drop_percent", str(dialog.drop.value()))
        self._store.set("rise_percent", str(dialog.rise.value()))
        self._store.set("sale_fee", str(dialog.fee.value()))
        if self._owned:
            self._show_inventory()
        if autostart.available():
            autostart.turn(dialog.autostart.isChecked())
        if dialog.interval.value() * 60 != self._base:
            self._store.set("interval", str(dialog.interval.value()))
            self._base = self._interval = self._base_interval()
            if self.timer.isActive():
                self.timer.start(self._interval * 1000)
        token = dialog.token.text().strip()
        if token:
            self.apply_token(token)
        self.apply_telegram(dialog.telegram.isChecked(), dialog.bot.text().strip())

    def apply_telegram(self, on: bool, token: str) -> None:
        telegram = self._services.telegram
        if not on:
            telegram.disconnect()
        elif token or not telegram.ready:
            if not token and not telegram.has_token:
                self.statusBar().showMessage("Telegram: введите токен бота")
                return
            self._run(lambda: telegram.connect(token),
                      lambda _: self.statusBar().showMessage("Telegram подключён"),
                      lambda error: self.statusBar().showMessage(str(error)))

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
        self.tabs.setTabText(0, f"Выгодные сейчас ({good})")

        content = QWidget()
        layout = QVBoxLayout(content)
        if not self._store.watches():
            layout.addWidget(label("Найдите скин в поиске и нажмите «Следить», "
                                   "чтобы получать уведомления", "muted"))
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
        change = round(-result.drop.share * 100) if result.drop else 0
        if change:
            text += f", за неделю {'+' if change > 0 else '−'}{abs(change)}%"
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
    open_skin(offer.listing.name)


def open_skin(name: str) -> None:
    QDesktopServices.openUrl(QUrl(market_url(name)))
