"""Price chart of one skin: Steam sales and the lowest LIS-SKINS price by day."""

import math
from datetime import date, timedelta

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .models import Sale

DAYS = 90
STEAM, LIS = QColor("#3987e5"), QColor("#d95926")
SURFACE, GRID = QColor("#20232a"), QColor("#343945")
TEXT, MUTED = QColor("#e6e8ec"), QColor("#9aa1ad")


def nice_step(span: float, lines: int = 4) -> float:
    raw = span / lines
    size = 10 ** math.floor(math.log10(raw))
    return next(size * k for k in (1, 2, 2.5, 5, 10) if size * k >= raw)


class PriceChart(QWidget):
    def __init__(self):
        super().__init__()
        self.sales: list[Sale] = []
        self.lows: list[tuple[date, float]] = []
        self.max_price: float | None = None
        self._today = date.today()
        self._hover: date | None = None
        self.setMouseTracking(True)

    def show_prices(self, sales: list[Sale], lows: list[tuple[date, float]],
                    max_price: float | None, today: date) -> None:
        self.sales, self.lows, self.max_price, self._today = sales, lows, max_price, today
        self.update()

    def tooltip(self, day: date) -> list[str]:
        lines = [f"Steam ${s.price:.2f}, продаж: {s.count}" for s in self.sales if s.day == day]
        lines += [f"LIS-SKINS от ${price:.2f}" for d, price in self.lows if d == day]
        return [f"{day:%d.%m.%Y}", *lines] if lines else []

    # Scales

    def _plot(self) -> QRectF:
        return QRectF(58, 28, self.width() - 74, self.height() - 52)

    def _range(self) -> tuple[float, float, bool]:
        """Lowest and highest price on the axis, and whether the user's limit fits there."""
        prices = [s.price for s in self.sales] + [price for _, price in self.lows]
        low, high = min(prices), max(prices)
        shown = self.max_price is not None and low / 1.5 <= self.max_price <= high * 1.5
        if shown:
            low, high = min(low, self.max_price), max(high, self.max_price)
        margin = (high - low) * 0.08 or high * 0.05
        return max(0.0, low - margin), high + margin, shown

    def _x(self, day: date) -> float:
        plot = self._plot()
        return plot.right() - (self._today - day).days / DAYS * plot.width()

    # Painting

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.sales and not self.lows:
            painter.setPen(MUTED)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Цен пока нет")
            return
        plot = self._plot()
        low, high, limit_shown = self._range()

        def y(price: float) -> float:
            return plot.bottom() - (price - low) / (high - low) * plot.height()

        self._draw_legend(painter, limit_shown)
        self._draw_axes(painter, plot, low, high, y)
        if limit_shown:
            painter.setPen(QPen(MUTED, 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(plot.left(), y(self.max_price)),
                             QPointF(plot.right(), y(self.max_price)))
        self._draw_series(painter, STEAM, [QPointF(self._x(s.day), y(s.price)) for s in self.sales],
                          dots=len(self.sales) == 1)
        self._draw_series(painter, LIS, [QPointF(self._x(d), y(p)) for d, p in self.lows],
                          dots=True)
        if self._hover:
            self._draw_hover(painter, plot)

    def _draw_legend(self, painter: QPainter, limit_shown: bool) -> None:
        x = self._plot().left()
        entries = [(STEAM, Qt.PenStyle.SolidLine, "продажи в Steam"),
                   (LIS, Qt.PenStyle.SolidLine, "минимум на LIS-SKINS")]
        if self.max_price is not None:
            limit = f"ваш максимум ${self.max_price:.2f}"
            if not limit_shown:
                limit += " (вне графика)"
            entries.append((MUTED, Qt.PenStyle.DashLine, limit))
        for color, style, text in entries:
            painter.setPen(QPen(color, 2, style))
            painter.drawLine(QPointF(x, 10), QPointF(x + 18, 10))
            painter.setPen(MUTED)
            painter.drawText(QPointF(x + 24, 14), text)
            x += 24 + QFontMetrics(painter.font()).horizontalAdvance(text) + 20

    def _draw_axes(self, painter: QPainter, plot: QRectF, low: float, high: float, y) -> None:
        step = nice_step(high - low)
        decimals = 0 if step >= 1 else 2
        price = math.ceil(low / step) * step
        while price <= high:
            painter.setPen(QPen(GRID, 1))
            painter.drawLine(QPointF(plot.left(), y(price)), QPointF(plot.right(), y(price)))
            painter.setPen(MUTED)
            painter.drawText(QRectF(0, y(price) - 9, plot.left() - 8, 18),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             f"${price:.{decimals}f}")
            price += step
        for ago in range(0, DAYS + 1, 15):
            day = self._today - timedelta(days=ago)
            painter.drawText(QRectF(self._x(day) - 30, plot.bottom() + 5, 60, 18),
                             Qt.AlignmentFlag.AlignCenter,
                             f"{day:%d.%m}")

    @staticmethod
    def _draw_series(painter: QPainter, color: QColor, points: list[QPointF], dots: bool) -> None:
        painter.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(QPolygonF(points))
        if dots:
            painter.setPen(QPen(SURFACE, 2))
            painter.setBrush(color)
            for point in points:
                painter.drawEllipse(point, 5, 5)

    def _draw_hover(self, painter: QPainter, plot: QRectF) -> None:
        lines = self.tooltip(self._hover)
        if not lines:
            return
        x = self._x(self._hover)
        painter.setPen(QPen(MUTED, 1))
        painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        metrics = QFontMetrics(painter.font())
        width = max(metrics.horizontalAdvance(line) for line in lines) + 20
        height = metrics.height() * len(lines) + 12
        left = x + 10 if x + 10 + width <= self.width() else x - 10 - width
        painter.setPen(QPen(GRID, 1))
        painter.setBrush(QColor("#2f3542"))
        painter.drawRoundedRect(QRectF(left, plot.top() + 4, width, height), 6, 6)
        painter.setPen(TEXT)
        for i, line in enumerate(lines):
            painter.drawText(QPointF(left + 10, plot.top() + 10 + metrics.ascent()
                                     + i * metrics.height()), line)

    # Hover

    def mouseMoveEvent(self, event) -> None:
        days = {s.day for s in self.sales} | {day for day, _ in self.lows}
        x = event.position().x()
        self._hover = min(days, key=lambda day: abs(self._x(day) - x), default=None)
        self.update()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()
