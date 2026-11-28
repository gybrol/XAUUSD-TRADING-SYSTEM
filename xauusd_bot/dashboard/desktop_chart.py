"""Price chart widget for the desktop dashboard, painted with QPainter (no extra dependency).

Draws the same overlays as the web chart (see chart_data.py): candles, liquidity levels,
the active FVG zone, sweep markers, and entry / SL / TP / position lines.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .chart_data import LEVEL_COLOURS, LINE_COLOURS, visible_range

UP, DOWN = QColor("#2e7d32"), QColor("#c62828")


class CandleChart(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.candles: list[list[float]] = []
        self.ov: dict[str, Any] = {"levels": [], "fvg": None, "sweeps": [], "lines": []}
        self.digits = 2
        self.setMinimumHeight(360)

    def set_data(self, candles: list[list[float]], ov: dict[str, Any], digits: int) -> None:
        self.candles, self.ov, self.digits = candles, ov, digits
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt naming)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("white"))
        if not self.candles:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No chart data yet")
            return
        left, right, top, bottom = 8.0, 90.0, 10.0, 24.0
        w = max(10.0, self.width() - left - right)
        h = max(10.0, self.height() - top - bottom)
        lo, hi = visible_range(self.candles, self.ov)
        n = len(self.candles)
        step = w / n
        times = [c[0] for c in self.candles]

        def y(price: float) -> float:
            return top + (hi - price) / (hi - lo) * h

        def x_of_time(t: float) -> float | None:
            if t < times[0]:
                return None
            idx = max(i for i, ct in enumerate(times) if ct <= t)
            return left + (idx + 0.5) * step

        small = QFont()
        small.setPointSize(8)
        p.setFont(small)

        # price grid
        p.setPen(QPen(QColor("#e0e0e0"), 1))
        for k in range(6):
            price = lo + (hi - lo) * k / 5
            p.drawLine(QPointF(left, y(price)), QPointF(left + w, y(price)))
            p.setPen(QColor("#616161"))
            p.drawText(QPointF(left + w + 4, y(price) + 4), f"{price:.{self.digits}f}")
            p.setPen(QPen(QColor("#e0e0e0"), 1))

        # FVG zone
        f = self.ov.get("fvg")
        if f:
            x0 = x_of_time(f["from_time"]) or left
            p.fillRect(QRectF(QPointF(x0, y(f["upper"])), QPointF(left + w, y(f["lower"]))),
                       QColor(249, 168, 37, 60))

        # levels
        for lv in self.ov.get("levels", []):
            if not lo <= lv["price"] <= hi:
                continue
            colour = QColor(LEVEL_COLOURS.get(lv["side"], "#757575"))
            p.setPen(QPen(colour, 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(left, y(lv["price"])), QPointF(left + w, y(lv["price"])))
            p.drawText(QPointF(left + w - 110, y(lv["price"]) - 3), lv["name"])

        # candles
        body_w = max(1.0, step * 0.6)
        for i, (_, o, hgh, low, c) in enumerate(self.candles):
            colour = UP if c >= o else DOWN
            cx = left + (i + 0.5) * step
            p.setPen(QPen(colour, 1))
            p.drawLine(QPointF(cx, y(hgh)), QPointF(cx, y(low)))
            top_y, bot_y = y(max(o, c)), y(min(o, c))
            p.fillRect(QRectF(cx - body_w / 2, top_y, body_w, max(1.0, bot_y - top_y)), colour)

        # sweeps
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#6a1b9a"))
        for s in self.ov.get("sweeps", []):
            sx = x_of_time(s["time"])
            if sx is None or not lo <= s["price"] <= hi:
                continue
            sy = y(s["price"])
            d = -1 if s["direction"] == "BEARISH" else 1  # bearish: marker above the high, pointing down
            p.drawPolygon(QPolygonF([QPointF(sx, sy - d * 4), QPointF(sx - 5, sy - d * 12),
                                     QPointF(sx + 5, sy - d * 12)]))

        # trade lines
        for line in self.ov.get("lines", []):
            colour = QColor(LINE_COLOURS.get(line["kind"], "#000000"))
            p.setPen(QPen(colour, 2, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(left, y(line["price"])), QPointF(left + w, y(line["price"])))
            lx = left + w * 0.35 if line["label"].startswith(("#", "SELL ", "BUY ")) else left + 4  # keep apart
            p.drawText(QPointF(lx, y(line["price"]) - 4), f"{line['label']} {line['price']:.{self.digits}f}")

        # time labels
        p.setPen(QColor("#616161"))
        for i in range(0, n, max(1, n // 6)):
            t = datetime.fromtimestamp(self.candles[i][0], tz=timezone.utc).strftime("%d %H:%M")
            p.drawText(QPointF(left + i * step, top + h + 16), t)
        p.end()
