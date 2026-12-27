"""PySide6 transparent overlay for DeepDive: red pen ink, callout cards, status pill."""
from __future__ import annotations

import math
import threading
import time
from typing import Any

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QWidget


class InkState:
    """Thread-safe store of user red-pen strokes in normalized 0..1000 coords."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._strokes: list[list[tuple[float, float]]] = []

    def add_stroke(self, pts: list[tuple[float, float]]) -> None:
        if len(pts) < 2:
            return
        with self._lock:
            self._strokes.append(list(pts))
            if len(self._strokes) > 20:
                self._strokes = self._strokes[-20:]

    def snapshot(self) -> list[list[tuple[float, float]]]:
        with self._lock:
            return [list(s) for s in self._strokes]

    def clear(self) -> None:
        with self._lock:
            self._strokes.clear()

    def __bool__(self) -> bool:
        with self._lock:
            return bool(self._strokes)


class OverlayBridge(QObject):
    """Thread-safe bridge between worker threads and the Qt UI."""

    status_changed = Signal(str)
    callout_requested = Signal(dict)
    annotation_requested = Signal(dict)
    clear_annotations_requested = Signal()
    pen_mode_changed = Signal(bool)
    hide_requested = Signal(object)
    show_requested = Signal(object)
    toggle_awake_requested = Signal()
    toggle_pen_requested = Signal()
    clear_requested = Signal()
    quit_requested = Signal()

    def set_status(self, text: str) -> None:
        self.status_changed.emit(text)

    def show_callout(self, data: dict[str, Any]) -> None:
        self.callout_requested.emit(dict(data))

    def show_annotation(self, data: dict[str, Any]) -> None:
        self.annotation_requested.emit(dict(data))

    def clear_annotations(self) -> None:
        self.clear_annotations_requested.emit()

    def set_pen_mode(self, enabled: bool) -> None:
        self.pen_mode_changed.emit(bool(enabled))

    def hide_overlay(self, timeout: float = 0.3) -> None:
        evt = threading.Event()
        self.hide_requested.emit(evt)
        evt.wait(timeout)

    def show_overlay(self, timeout: float = 0.3) -> None:
        evt = threading.Event()
        self.show_requested.emit(evt)
        evt.wait(timeout)


STATUS_COLORS = {
    "listening": QColor(52, 199, 123),
    "speech": QColor(255, 159, 10),
    "thinking": QColor(255, 159, 10),
    "executing": QColor(94, 132, 255),
    "steering": QColor(255, 159, 10),
    "sleeping": QColor(140, 140, 150),
    "error": QColor(255, 69, 58),
}


class OverlayWindow(QWidget):
    def __init__(self, ink_state: InkState, bridge: OverlayBridge, show_status: bool = True) -> None:
        super().__init__()
        self.ink_state = ink_state
        self.bridge = bridge
        self.show_status = show_status
        self._pen_mode = False
        self._status = "DeepDive 聆听中"
        self._status_key = "listening"
        self._callouts: list[dict[str, Any]] = []
        self._annotations: list[dict[str, Any]] = []
        self._current_stroke: list[tuple[float, float]] = []
        self._dragging = False

        self._ns_win: Any = None
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        screen = QApplication.primaryScreen()
        geo = screen.geometry() if screen is not None else None
        if geo is not None:
            self.setGeometry(geo)
        self.setMouseTracking(True)

        bridge.status_changed.connect(self._on_status)
        bridge.callout_requested.connect(self._on_callout)
        bridge.annotation_requested.connect(self._on_annotation)
        bridge.clear_annotations_requested.connect(self._on_clear)
        bridge.pen_mode_changed.connect(self._on_pen_mode)
        bridge.hide_requested.connect(self._on_hide)
        bridge.show_requested.connect(self._on_show)

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._prune)
        self._timer.start()

    # -- slots -------------------------------------------------------------
    def _on_status(self, text: str) -> None:
        self._status = text or "DeepDive"
        low = text.lower()
        if "sleep" in low or "休眠" in text:
            key = "sleeping"
        elif "聆听" in text or "listen" in low or "正在听" in text:
            key = "listening"
        elif "speech" in low or "听到" in text:
            key = "speech"
        elif "思考" in text or "thinking" in low or "规划" in text:
            key = "thinking"
        elif "执行" in low or "execut" in low:
            key = "executing"
        elif "纠偏" in text or "steer" in low:
            key = "steering"
        elif "错" in text or "error" in low or "失败" in text:
            key = "error"
        else:
            key = "executing"
        self._status_key = key
        self.update()

    def _on_callout(self, data: dict[str, Any]) -> None:
        d = dict(data)
        d["_expires"] = time.monotonic() + max(1000, int(d.get("duration_ms", 12000))) / 1000.0
        self._callouts.append(d)
        self._callouts = self._callouts[-4:]
        self.update()

    def _on_annotation(self, data: dict[str, Any]) -> None:
        d = dict(data)
        d["_expires"] = time.monotonic() + 12000.0
        self._annotations.append(d)
        self._annotations = self._annotations[-10:]
        self.update()

    def _on_clear(self) -> None:
        self._callouts.clear()
        self._annotations.clear()
        self._current_stroke.clear()
        self.ink_state.clear()
        self.update()

    def _on_pen_mode(self, enabled: bool) -> None:
        self._pen_mode = bool(enabled)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._pen_mode)
        self._set_ns_ignores_mouse(not self._pen_mode)
        self.setCursor(Qt.CrossCursor if self._pen_mode else Qt.ArrowCursor)
        if self._pen_mode:
            self.show()
            self.raise_()
        self.update()

    def _set_ns_ignores_mouse(self, ignore: bool) -> None:
        win = getattr(self, "_ns_win", None)
        if win is None:
            return
        try:
            win.setIgnoresMouseEvents_(bool(ignore))
        except Exception:
            pass

    def _on_hide(self, evt: threading.Event) -> None:
        self.hide()
        QApplication.processEvents()
        evt.set()

    def _on_show(self, evt: threading.Event) -> None:
        self.show()
        QApplication.processEvents()
        evt.set()

    def _prune(self) -> None:
        now = time.monotonic()
        before = len(self._callouts) + len(self._annotations)
        self._callouts = [c for c in self._callouts if c.get("_expires", 0) > now]
        self._annotations = [a for a in self._annotations if a.get("_expires", 0) > now]
        if len(self._callouts) + len(self._annotations) != before:
            self.update()

    # -- macOS capture exclusion ------------------------------------------
    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        try:
            if QApplication.platformName() != "cocoa":
                return
            import objc
            from ctypes import c_void_p

            view = objc.objc_object(c_void_p=c_void_p(int(self.winId())))
            ns_win = view.window() if view is not None else None
            if ns_win is not None:
                self._ns_win = ns_win
                # NSWindowSharingNone = 0 (best-effort exclusion from screenshots)
                ns_win.setSharingType_(0)
                ns_win.setIgnoresMouseEvents_(not self._pen_mode)
        except Exception:
            self._ns_win = None

    # -- mouse pen ---------------------------------------------------------
    def _norm(self, pos: QPointF) -> tuple[float, float]:
        w = max(1, self.width())
        h = max(1, self.height())
        return (
            max(0.0, min(1000.0, pos.x() / w * 1000.0)),
            max(0.0, min(1000.0, pos.y() / h * 1000.0)),
        )

    def mousePressEvent(self, event: Any) -> None:
        if not self._pen_mode or event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        self._dragging = True
        self._current_stroke = [self._norm(event.position())]
        self.update()

    def mouseMoveEvent(self, event: Any) -> None:
        if self._pen_mode and self._dragging:
            p = self._norm(event.position())
            if not self._current_stroke or (abs(p[0] - self._current_stroke[-1][0]) + abs(p[1] - self._current_stroke[-1][1])) > 0.6:
                self._current_stroke.append(p)
                self.update()
        return super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        if self._pen_mode and event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._norm(event.position())
            if len(self._current_stroke) >= 2:
                self.ink_state.add_stroke(self._current_stroke)
            self._current_stroke = []
            self.update()
        return super().mouseReleaseEvent(event)

    # -- painting ----------------------------------------------------------
    def _scaled_pts(self, stroke: list[tuple[float, float]]) -> list[QPointF]:
        w, h = self.width(), self.height()
        return [QPointF(x / 1000.0 * w, y / 1000.0 * h) for x, y in stroke]

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        # 1) ink strokes
        pen = QPen(QColor(255, 45, 60), 6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        for stroke in self.ink_state.snapshot():
            pts = self._scaled_pts(stroke)
            if len(pts) >= 2:
                painter.drawPolyline(QPolygonF(pts))
                painter.setBrush(QBrush(QColor(255, 45, 60)))
                painter.drawEllipse(pts[0], 5.0, 5.0)
                painter.setBrush(Qt.NoBrush)
        if self._current_stroke:
            pts = self._scaled_pts(self._current_stroke)
            if len(pts) >= 2:
                painter.drawPolyline(QPolygonF(pts))

        # 2) callouts
        for c in self._callouts:
            self._paint_callout(painter, c)

        # 3) annotations (small labels)
        for a in self._annotations:
            self._paint_annotation(painter, a)

        # 4) status pill / pen hint
        if self._pen_mode:
            self._paint_hint(painter, "圈选模式：按住拖动画红圈 · Esc 清除退出")
        elif self.show_status:
            self._paint_status(painter)
        painter.end()

    def _paint_callout(self, painter: QPainter, c: dict[str, Any]) -> None:
        w, h = self.width(), self.height()
        tx = float(c.get("x", 500)) / 1000.0 * w
        ty = float(c.get("y", 500)) / 1000.0 * h
        title = str(c.get("title") or "DeepDive 讲解")
        text = str(c.get("text") or "")
        circle = bool(c.get("circle", True))

        if circle:
            pen = QPen(QColor(255, 110, 90, 235), 3.2)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(tx, ty), 38.0, 38.0)

        card_w = max(280.0, min(390.0, w * 0.30))
        pad = 14.0
        title_font = QFont("PingFang SC", 14)
        title_font.setBold(True)
        body_font = QFont("PingFang SC", 12)
        title_metrics = QFontMetrics(title_font)
        body_metrics = QFontMetrics(body_font)
        text_rect = body_metrics.boundingRect(
            QRect(0, 0, int(card_w - pad * 2), 1000), int(Qt.TextWordWrap), text
        )
        title_h = 24.0
        body_h = min(240.0, max(24.0, float(text_rect.height())))
        card_h = pad + title_h + 6.0 + body_h + pad

        if tx < w * 0.56:
            cx = tx + 72.0
            arrow_from_x = cx
        else:
            cx = tx - 72.0 - card_w
            arrow_from_x = cx + card_w
        cx = max(10.0, min(w - card_w - 10.0, cx))
        cy = max(10.0, min(h - card_h - 10.0, ty - card_h / 2.0))
        card_rect = QRectF(cx, cy, card_w, card_h)

        # arrow from card edge to target
        arrow_pen = QPen(QColor(84, 160, 255, 230), 2.6)
        painter.setPen(arrow_pen)
        path = QPainterPath()
        start_y = max(cy + 20.0, min(cy + card_h - 20.0, ty))
        path.moveTo(arrow_from_x, start_y)
        ctrlx = (arrow_from_x + tx) / 2.0
        ctrly = min(start_y, ty) - 26.0
        path.quadTo(ctrlx, ctrly, tx, ty)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        # arrow head
        ang = math.atan2(ty - ctrly, tx - ctrlx)
        size = 9.0
        p1 = QPointF(tx - size * math.cos(ang - 0.45), ty - size * math.sin(ang - 0.45))
        p2 = QPointF(tx - size * math.cos(ang + 0.45), ty - size * math.sin(ang + 0.45))
        painter.setBrush(QBrush(QColor(84, 160, 255, 230)))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon(QPolygonF([QPointF(tx, ty), p1, p2]))

        # card
        painter.setPen(QPen(QColor(255, 255, 255, 46), 1.0))
        painter.setBrush(QBrush(QColor(24, 25, 32, 236)))
        painter.drawRoundedRect(card_rect, 14.0, 14.0)

        painter.setPen(QColor(255, 255, 255))
        painter.setFont(title_font)
        painter.drawText(QRectF(cx + pad, cy + pad - 2, card_w - pad * 2, title_h), Qt.AlignLeft | Qt.AlignVCenter, title)

        painter.setPen(QColor(232, 234, 240))
        painter.setFont(body_font)
        body_rect = QRectF(cx + pad, cy + pad + title_h + 4.0, card_w - pad * 2, body_h)
        painter.drawText(body_rect, Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop, text)

    def _paint_annotation(self, painter: QPainter, a: dict[str, Any]) -> None:
        w, h = self.width(), self.height()
        x = float(a.get("x", 500)) / 1000.0 * w
        y = float(a.get("y", 500)) / 1000.0 * h
        label = str(a.get("label") or "")
        if not label:
            return
        font = QFont("PingFang SC", 12)
        painter.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(label) + 16
        th = fm.height() + 8
        rect = QRectF(x + 14, y - th - 8, tw, th)
        painter.setPen(QPen(QColor(255, 90, 70, 220), 1.6))
        painter.setBrush(QBrush(QColor(24, 25, 32, 225)))
        painter.drawRoundedRect(rect, 8.0, 8.0)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(rect, Qt.AlignCenter, label)
        painter.setBrush(QBrush(QColor(255, 90, 70, 230)))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(x, y), 6.0, 6.0)

    def _paint_hint(self, painter: QPainter, text: str) -> None:
        w = self.width()
        font = QFont("PingFang SC", 13)
        font.setBold(True)
        painter.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text) + 32
        rect = QRectF((w - tw) / 2.0, 16.0, tw, 34.0)
        painter.setPen(QPen(QColor(255, 90, 70, 190), 1.2))
        painter.setBrush(QBrush(QColor(24, 25, 32, 228)))
        painter.drawRoundedRect(rect, 17.0, 17.0)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(rect, Qt.AlignCenter, text)

    def _paint_status(self, painter: QPainter) -> None:
        text = self._status
        if not text:
            return
        w, h = self.width(), self.height()
        font = QFont("PingFang SC", 11)
        painter.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text) + 36
        th = 28.0
        rect = QRectF(w - tw - 16.0, h - th - 16.0, tw, th)
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        painter.setBrush(QBrush(QColor(24, 25, 32, 190)))
        painter.drawRoundedRect(rect, 14.0, 14.0)
        color = STATUS_COLORS.get(self._status_key, STATUS_COLORS["listening"])
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawEllipse(QPointF(rect.x() + 14.0, rect.center().y()), 4.0, 4.0)
        painter.setPen(QColor(235, 236, 242))
        painter.drawText(QRectF(rect.x() + 24.0, rect.y(), tw - 28.0, th), Qt.AlignVCenter | Qt.AlignLeft, text)
