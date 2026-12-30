"""PySide6 transparent overlay for DeepDive: red pen ink, callout cards, status pill."""
from __future__ import annotations

import math
import queue
import threading
import time
from typing import Any

from PySide6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QButtonGroup,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import CONFIG, save_prefs
from . import autostart, brand, permissions


def _enable_native_shadow(widget: QWidget) -> None:
    """Ask AppKit for a native window shadow (no clipped Qt shadow frames)."""
    try:
        if QApplication.platformName() != "cocoa":
            return
        import objc
        from ctypes import c_void_p

        view = objc.objc_object(c_void_p=c_void_p(int(widget.winId())))
        win = view.window() if view is not None else None
        if win is not None:
            win.setHasShadow_(True)
            win.invalidateShadow()
    except Exception:
        pass


def _brand_pixmap(size: int) -> QPixmap:
    pm = QPixmap()
    try:
        pm.loadFromData(brand.logo_png(max(64, int(size) * 2)), "PNG")
        return pm.scaled(int(size), int(size), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    except Exception:
        out = QPixmap(int(size), int(size))
        out.fill(QColor(58, 124, 255))
        return out


def _system_is_light() -> bool:
    """Current macOS appearance (True = light), independent of our overrides."""
    try:
        from PySide6.QtGui import QGuiApplication

        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return False
        if scheme == Qt.ColorScheme.Light:
            return True
    except Exception:
        pass
    try:
        from AppKit import NSApp

        app = NSApp()
        if app is not None:
            name = str(app.effectiveAppearance().name())
            if "Dark" in name:
                return False
            if "Light" in name:
                return True
    except Exception:
        pass
    return True


def theme_is_light() -> bool:
    """User override (CONFIG.appearance) or live system appearance (auto)."""
    mode = str(getattr(CONFIG, "appearance", "auto") or "auto").strip().lower()
    if mode == "light":
        return True
    if mode == "dark":
        return False
    return _system_is_light()


def _is_light() -> bool:
    return theme_is_light()


def _surface(alpha: int = 236) -> QColor:
    return QColor(250, 248, 255, int(alpha)) if _is_light() else QColor(30, 28, 42, int(alpha))


def _ink(alpha: int = 255) -> QColor:
    return QColor(28, 26, 38, int(alpha)) if _is_light() else QColor(245, 243, 255, int(alpha))


def _border(alpha: int = 46) -> QColor:
    if _is_light():
        return QColor(40, 30, 70, min(255, int(alpha) + 20))
    return QColor(255, 245, 255, int(alpha))


def _target_screen_geometry() -> Any:
    """Qt full geometry of the configured display (multi-monitor aware, clamped)."""
    screens = QApplication.screens()
    if not screens:
        return None
    try:
        idx = int(getattr(CONFIG, "display_index", 0) or 0)
    except Exception:
        idx = 0
    idx = max(0, min(idx, len(screens) - 1))
    return screens[idx].geometry()


def _target_screen_available_geometry() -> Any:
    """Visible area of the configured display (excludes menu bar + Dock)."""
    screens = QApplication.screens()
    if not screens:
        return None
    try:
        idx = int(getattr(CONFIG, "display_index", 0) or 0)
    except Exception:
        idx = 0
    idx = max(0, min(idx, len(screens) - 1))
    try:
        return screens[idx].availableGeometry()
    except Exception:
        return screens[idx].geometry()


def _screen_insets() -> tuple[float, float, float, float]:
    """(left, top, right, bottom) insets of available area vs full screen."""
    try:
        screens = QApplication.screens()
        if not screens:
            return (0.0, 0.0, 0.0, 0.0)
        idx = int(getattr(CONFIG, "display_index", 0) or 0)
        idx = max(0, min(idx, len(screens) - 1))
        full = screens[idx].geometry()
        avail = screens[idx].availableGeometry()
        return (
            float(avail.left() - full.left()),
            float(avail.top() - full.top()),
            float(full.right() - avail.right()),
            float(full.bottom() - avail.bottom()),
        )
    except Exception:
        return (0.0, 0.0, 0.0, 0.0)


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
    drawing_requested = Signal(dict)
    toast_requested = Signal(dict)
    clear_annotations_requested = Signal()
    clear_ink_requested = Signal()
    clear_confirm_requested = Signal()
    pen_mode_changed = Signal(bool)
    busy_changed = Signal(bool)
    hide_requested = Signal(object)
    show_requested = Signal(object)
    stop_requested = Signal()
    pause_toggle_requested = Signal()
    end_session_requested = Signal()
    confirm_requested = Signal()
    cancel_requested = Signal()
    confirm_ui_changed = Signal(bool)
    text_submitted = Signal(str)
    text_input_requested = Signal()
    text_input_prefill = Signal(str)
    text_input_visibility = Signal(bool)
    voice_reply_changed = Signal(bool)
    paused_changed = Signal(bool)
    toggle_awake_requested = Signal()
    toggle_pen_requested = Signal()
    clear_requested = Signal()
    settings_requested = Signal()
    settings_changed = Signal(dict)
    show_status_changed = Signal(bool)
    show_control_bar_changed = Signal(bool)
    theme_changed = Signal(bool)
    hub_action = Signal(str)
    usage_stats = Signal(dict)
    quit_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        # All signal emissions must happen on the GUI thread: emitting PySide
        # signals from worker threads can race PySide's connection map against
        # garbage collection (SIGSEGV/SIGBUS). Non-GUI callers enqueue here and
        # a lightweight timer drains the queue on the main thread.
        self._main_thread = threading.current_thread()
        self._pending: queue.SimpleQueue[tuple[str, tuple[Any, ...]]] = queue.SimpleQueue()

    def _emit(self, name: str, *args: Any) -> None:
        if threading.current_thread() is self._main_thread:
            getattr(self, name).emit(*args)
        else:
            self._pending.put((name, args))
            try:
                # Thread-safe wake-up for the GUI thread (low latency, no polling).
                QCoreApplication.postEvent(self, QEvent(QEvent.Type.User))
            except Exception:
                pass

    def event(self, ev: Any) -> bool:
        try:
            if ev.type() == QEvent.Type.User:
                self._flush_pending()
                return True
        except Exception:
            pass
        return super().event(ev)

    def _flush_pending(self) -> None:
        while True:
            try:
                name, args = self._pending.get_nowait()
            except queue.Empty:
                break
            try:
                getattr(self, name).emit(*args)
            except Exception:
                pass

    def set_status(self, text: str) -> None:
        self._emit("status_changed", text)

    def show_callout(self, data: dict[str, Any]) -> None:
        self._emit("callout_requested", dict(data))

    def show_annotation(self, data: dict[str, Any]) -> None:
        self._emit("annotation_requested", dict(data))

    def show_drawing(self, data: dict[str, Any]) -> None:
        self._emit("drawing_requested", dict(data))

    def show_toast(self, text: str, duration_ms: int = 3500) -> None:
        self._emit("toast_requested", {"text": text, "duration_ms": duration_ms})

    def set_busy(self, busy: bool) -> None:
        self._emit("busy_changed", bool(busy))

    def request_stop(self) -> None:
        self._emit("stop_requested")

    def request_pause_toggle(self) -> None:
        self._emit("pause_toggle_requested")

    def request_end_session(self) -> None:
        self._emit("end_session_requested")

    def request_confirm(self) -> None:
        self._emit("confirm_requested")

    def request_cancel(self) -> None:
        self._emit("cancel_requested")

    def set_confirm_pending(self, pending: bool) -> None:
        self._emit("confirm_ui_changed", bool(pending))

    def emit_text(self, text: str) -> None:
        self._emit("text_submitted", text)

    def request_text_input(self, prefill: str = "") -> None:
        if prefill:
            self._emit("text_input_prefill", str(prefill))
        else:
            self._emit("text_input_requested")

    def request_settings(self) -> None:
        self._emit("settings_requested")

    def notify_settings_changed(self, changes: dict[str, Any]) -> None:
        self._emit("settings_changed", dict(changes))

    def notify_voice_reply(self, enabled: bool) -> None:
        self._emit("voice_reply_changed", bool(enabled))

    def notify_paused(self, paused: bool) -> None:
        self._emit("paused_changed", bool(paused))

    def send_hub_action(self, action: str) -> None:
        self._emit("hub_action", str(action))

    def notify_usage_stats(self, stats: dict[str, Any]) -> None:
        self._emit("usage_stats", dict(stats or {}))

    def clear_annotations(self) -> None:
        self._emit("clear_annotations_requested")

    def clear_ink(self) -> None:
        self._emit("clear_ink_requested")

    def clear_confirm(self) -> None:
        self._emit("clear_confirm_requested")

    def set_pen_mode(self, enabled: bool) -> None:
        self._emit("pen_mode_changed", bool(enabled))

    def hide_overlay(self, timeout: float = 0.3) -> None:
        evt = threading.Event()
        self._emit("hide_requested", evt)
        evt.wait(timeout)

    def show_overlay(self, timeout: float = 0.3) -> None:
        evt = threading.Event()
        self._emit("show_requested", evt)
        evt.wait(timeout)


STATUS_COLORS = {
    "listening": QColor(48, 209, 88),
    "speech": QColor(255, 159, 10),
    "thinking": QColor(255, 159, 10),
    "executing": QColor(140, 109, 255),
    "steering": QColor(255, 159, 10),
    "sleeping": QColor(140, 140, 150),
    "error": QColor(255, 69, 58),
}


class OverlayWindow(QWidget):
    def __init__(
        self,
        ink_state: InkState,
        bridge: OverlayBridge,
        show_status: bool = True,
        *,
        connect_status_toggle: bool = True,
    ) -> None:
        super().__init__()
        self.ink_state = ink_state
        self.bridge = bridge
        self.show_status = show_status
        self._pen_mode = False
        self._status = "DeepDive 聆听中"
        self._status_key = "listening"
        self._callouts: list[dict[str, Any]] = []
        self._annotations: list[dict[str, Any]] = []
        self._drawings: list[dict[str, Any]] = []
        self._toasts: list[dict[str, Any]] = []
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

        geo = _target_screen_geometry()
        if geo is not None:
            self.setGeometry(geo)
        self.setMouseTracking(True)

        bridge.status_changed.connect(self._on_status)
        bridge.callout_requested.connect(self._on_callout)
        bridge.annotation_requested.connect(self._on_annotation)
        bridge.drawing_requested.connect(self._on_drawing)
        bridge.toast_requested.connect(self._on_toast)
        bridge.clear_annotations_requested.connect(self._on_clear)
        bridge.clear_ink_requested.connect(self._on_clear_ink)
        bridge.clear_confirm_requested.connect(self._on_clear_confirm)
        bridge.pen_mode_changed.connect(self._on_pen_mode)
        bridge.hide_requested.connect(self._on_hide)
        bridge.show_requested.connect(self._on_show)
        if connect_status_toggle and hasattr(bridge, "show_status_changed"):
            bridge.show_status_changed.connect(self.set_status_enabled)
        if hasattr(bridge, "theme_changed"):
            bridge.theme_changed.connect(self._on_theme_changed)

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._prune)
        self._timer.start()

    def _on_theme_changed(self, *_args: Any) -> None:
        self.update()

    def set_status_enabled(self, enabled: bool) -> None:
        self.show_status = bool(enabled)
        self.update()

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

    @staticmethod
    def _expiry(data: dict[str, Any], default_ms: int) -> float:
        dur = data.get("duration_ms", default_ms)
        try:
            dur_ms = int(dur if dur is not None else default_ms)
        except Exception:
            dur_ms = default_ms
        if dur_ms <= 0:
            return float("inf")
        return time.monotonic() + max(800, dur_ms) / 1000.0

    def _on_callout(self, data: dict[str, Any]) -> None:
        d = dict(data)
        d["_expires"] = self._expiry(d, 12000)
        self._callouts.append(d)
        self._callouts = self._callouts[-4:]
        self.update()

    def _on_annotation(self, data: dict[str, Any]) -> None:
        d = dict(data)
        d["_expires"] = self._expiry(d, 12000)
        self._annotations.append(d)
        self._annotations = self._annotations[-10:]
        self.update()

    def _on_drawing(self, data: dict[str, Any]) -> None:
        d = dict(data)
        d["_expires"] = self._expiry(d, 12000)
        self._drawings.append(d)
        self._drawings = self._drawings[-16:]
        self.update()

    def _on_toast(self, data: dict[str, Any]) -> None:
        d = dict(data)
        d["_expires"] = self._expiry(d, 3500)
        self._toasts.append(d)
        self._toasts = self._toasts[-2:]
        self.update()

    def _on_clear(self) -> None:
        self._callouts.clear()
        self._annotations.clear()
        self._drawings.clear()
        self._toasts.clear()
        self._current_stroke.clear()
        self.ink_state.clear()
        self.update()

    def _on_clear_ink(self) -> None:
        # Clear only this turn's red-pen input; leave results to expire on their own.
        self._current_stroke.clear()
        self.ink_state.clear()
        self.update()

    def _on_clear_confirm(self) -> None:
        self._callouts = [c for c in self._callouts if c.get("__kind") != "confirm"]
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

    @staticmethod
    def _wake_later(evt: threading.Event, delay_s: float) -> None:
        # Plain Python timer: avoid ephemeral PySide QTimer.singleShot callbacks
        # (a temporary bound method can be GC'd on another thread -> PySide crash).
        t = threading.Timer(delay_s, evt.set)
        t.daemon = True
        t.start()

    def _on_hide(self, evt: threading.Event) -> None:
        self.hide()
        QApplication.processEvents()
        # Small delay lets sibling windows (stop button) hide before the capture.
        self._wake_later(evt, 0.02)

    def _on_show(self, evt: threading.Event) -> None:
        self.show()
        QApplication.processEvents()
        self._wake_later(evt, 0.015)

    def _prune(self) -> None:
        now = time.monotonic()
        before = len(self._callouts) + len(self._annotations) + len(self._drawings) + len(self._toasts)
        self._callouts = [c for c in self._callouts if c.get("_expires", 0) > now]
        self._annotations = [a for a in self._annotations if a.get("_expires", 0) > now]
        self._drawings = [d for d in self._drawings if d.get("_expires", 0) > now]
        self._toasts = [t for t in self._toasts if t.get("_expires", 0) > now]
        if len(self._callouts) + len(self._annotations) + len(self._drawings) + len(self._toasts) != before:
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
        try:
            self._paint_all(painter)
        except Exception:
            # Never let a rendering error leave an active painter / crash Qt.
            pass
        finally:
            painter.end()

    def _paint_all(self, painter: QPainter) -> None:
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

        # 2) drawings (arrows / shapes / text visuals)
        for d in self._drawings:
            self._paint_drawing(painter, d)

        # 3) callouts
        for c in self._callouts:
            self._paint_callout(painter, c)

        # 4) annotations (small labels)
        for a in self._annotations:
            self._paint_annotation(painter, a)

        # 5) transient toasts (short on-screen text responses)
        for t in self._toasts:
            self._paint_toast(painter, t)

        # 6) status pill / pen hint
        if self._pen_mode:
            self._paint_hint(painter, "圈选模式：按住拖动画红圈 · Esc 清除退出")
        elif self.show_status:
            self._paint_status(painter)

    @staticmethod
    def _parse_color(value: Any, default: QColor, alpha: int = 236) -> QColor:
        if isinstance(value, str):
            s = value.strip()
            if len(s) == 7 and s.startswith("#"):
                col = QColor(s)
                if col.isValid():
                    col.setAlpha(alpha)
                    return col
        return default

    def _paint_callout(self, painter: QPainter, c: dict[str, Any]) -> None:
        w, h = self.width(), self.height()
        tx = float(c.get("x", 500)) / 1000.0 * w
        ty = float(c.get("y", 500)) / 1000.0 * h
        title = str(c.get("title") or "DeepDive 讲解")
        text = str(c.get("text") or "")
        circle = bool(c.get("circle", True))
        bg_color = self._parse_color(c.get("bg_color"), _surface(236), 236)
        fg_color = self._parse_color(c.get("fg_color"), _ink(255), 255)
        fg_soft = QColor(fg_color.red(), fg_color.green(), fg_color.blue(), 235)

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
        arrow_pen = QPen(QColor(150, 124, 255, 235), 2.6)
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
        painter.setBrush(QBrush(QColor(150, 124, 255, 235)))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon(QPolygonF([QPointF(tx, ty), p1, p2]))

        # card
        painter.setPen(QPen(_border(46), 1.0))
        painter.setBrush(QBrush(bg_color))
        painter.drawRoundedRect(card_rect, 14.0, 14.0)

        painter.setPen(fg_color)
        painter.setFont(title_font)
        painter.drawText(QRectF(cx + pad, cy + pad - 2, card_w - pad * 2, title_h), Qt.AlignLeft | Qt.AlignVCenter, title)

        painter.setPen(fg_soft)
        painter.setFont(body_font)
        body_rect = QRectF(cx + pad, cy + pad + title_h + 4.0, card_w - pad * 2, body_h)
        painter.drawText(body_rect, Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop, text)

    def _paint_drawing(self, painter: QPainter, d: dict[str, Any]) -> None:
        w, h = self.width(), self.height()
        x = float(d.get("x", 500)) / 1000.0 * w
        y = float(d.get("y", 500)) / 1000.0 * h
        has_end = ("x2" in d) and ("y2" in d)
        if has_end:
            ex = float(d.get("x2", 500)) / 1000.0 * w
            ey = float(d.get("y2", 500)) / 1000.0 * h
        else:
            ex, ey = x + 70.0, y + 40.0
        shape = str(d.get("shape") or "arrow").lower()
        color = self._parse_color(d.get("color"), QColor(255, 59, 48, 235), 235)
        pen = QPen(color, 4.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)

        if shape in ("line", "arrow"):
            painter.drawLine(QPointF(x, y), QPointF(ex, ey))
            if shape == "arrow":
                ang = math.atan2(ey - y, ex - x)
                size = 12.0
                p1 = QPointF(ex - size * math.cos(ang - 0.45), ey - size * math.sin(ang - 0.45))
                p2 = QPointF(ex - size * math.cos(ang + 0.45), ey - size * math.sin(ang + 0.45))
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(color))
                painter.drawPolygon(QPolygonF([QPointF(ex, ey), p1, p2]))
        elif shape == "circle":
            if has_end:
                rect = QRectF(min(x, ex), min(y, ey), abs(ex - x), abs(ey - y))
            else:
                rect = QRectF(x - 44.0, y - 44.0, 88.0, 88.0)
            painter.drawEllipse(rect)
        elif shape == "rect":
            rect = QRectF(min(x, ex), min(y, ey), max(24.0, abs(ex - x)), max(24.0, abs(ey - y)))
            painter.drawRoundedRect(rect, 8.0, 8.0)
        elif shape == "highlight":
            rect = QRectF(min(x, ex), min(y, ey), max(24.0, abs(ex - x)), max(18.0, abs(ey - y)))
            hi = QColor(color.red(), color.green(), color.blue(), 70)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(hi))
            painter.drawRoundedRect(rect, 6.0, 6.0)
        elif shape == "text":
            label = str(d.get("text") or d.get("label") or "")
            if label:
                font = QFont("PingFang SC", 13)
                font.setBold(True)
                painter.setFont(font)
                fm = QFontMetrics(font)
                tw = fm.horizontalAdvance(label) + 20
                th = fm.height() + 12
                rect = QRectF(x, y, tw, th)
                painter.setPen(QPen(color, 1.6))
                painter.setBrush(QBrush(_surface(235)))
                painter.drawRoundedRect(rect, 9.0, 9.0)
                painter.setPen(_ink(255))
                painter.drawText(rect, Qt.AlignCenter, label)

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
        painter.setBrush(QBrush(_surface(225)))
        painter.drawRoundedRect(rect, 8.0, 8.0)
        painter.setPen(_ink(255))
        painter.drawText(rect, Qt.AlignCenter, label)
        painter.setBrush(QBrush(QColor(255, 90, 70, 230)))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(x, y), 6.0, 6.0)

    def _paint_toast(self, painter: QPainter, t: dict[str, Any]) -> None:
        text = str(t.get("text") or "").strip()
        if not text:
            return
        w, h = self.width(), self.height()
        font = QFont("PingFang SC", 13)
        painter.setFont(font)
        fm = QFontMetrics(font)
        max_w = min(760.0, w * 0.72)
        long_text = len(text) > 26
        tw = max_w if long_text else min(max_w, max(150.0, float(fm.horizontalAdvance(text)) + 40.0))
        bounds = fm.boundingRect(QRect(0, 0, int(tw - 36), 300), int(Qt.TextWordWrap), text)
        th = max(36.0, float(bounds.height()) + 20.0)
        _left, _top, _right, bottom_inset = _screen_insets()
        x = (w - tw) / 2.0
        y = h - th - 64.0 - bottom_inset
        rect = QRectF(x, y, tw, th)
        painter.setPen(QPen(_border(46), 1.0))
        painter.setBrush(QBrush(_surface(232)))
        painter.drawRoundedRect(rect, 16.0, 16.0)
        painter.setPen(_ink(240))
        painter.drawText(QRectF(x + 18.0, y + 9.0, tw - 36.0, th - 18.0), Qt.TextWordWrap | Qt.AlignCenter, text)

    def _paint_hint(self, painter: QPainter, text: str) -> None:
        w = self.width()
        font = QFont("PingFang SC", 13)
        font.setBold(True)
        painter.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text) + 32
        rect = QRectF((w - tw) / 2.0, 16.0, tw, 34.0)
        painter.setPen(QPen(QColor(255, 90, 70, 190), 1.2))
        painter.setBrush(QBrush(_surface(228)))
        painter.drawRoundedRect(rect, 17.0, 17.0)
        painter.setPen(_ink(255))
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
        _left, _top, right_inset, bottom_inset = _screen_insets()
        rect = QRectF(w - tw - 16.0 - right_inset, h - th - 16.0 - bottom_inset, tw, th)
        painter.setPen(QPen(_border(36), 1.0))
        painter.setBrush(QBrush(_surface(190)))
        painter.drawRoundedRect(rect, 14.0, 14.0)
        color = STATUS_COLORS.get(self._status_key, STATUS_COLORS["listening"])
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawEllipse(QPointF(rect.x() + 14.0, rect.center().y()), 4.0, 4.0)
        painter.setPen(_ink(235))
        painter.drawText(QRectF(rect.x() + 24.0, rect.y(), tw - 28.0, th), Qt.AlignVCenter | Qt.AlignLeft, text)


class StopButtonWindow(QWidget):
    """Small clickable on-screen Stop pill shown while DeepDive is working."""

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._busy = False
        self._ns_win: Any = None
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(118, 36)
        self.setCursor(Qt.PointingHandCursor)
        self.hide()
        bridge.busy_changed.connect(self.set_busy)
        bridge.hide_requested.connect(self._on_hide)
        bridge.show_requested.connect(self._on_show)
        if hasattr(bridge, "theme_changed"):
            bridge.theme_changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, *_args: Any) -> None:
        self.update()

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if self._busy:
            geo = _target_screen_geometry()
            if geo is not None:
                self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 12)
            self.show()
            self.raise_()
        else:
            self.hide()
        self.update()

    def _on_hide(self, evt: threading.Event) -> None:
        self.hide()

    def _on_show(self, evt: threading.Event) -> None:
        if self._busy:
            self.show()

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
                ns_win.setSharingType_(0)
                ns_win.setIgnoresMouseEvents_(False)
        except Exception:
            self._ns_win = None

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.LeftButton:
            self.bridge.stop_requested.emit()

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(_border(54), 1.0))
        painter.setBrush(QBrush(_surface(236)))
        painter.drawRoundedRect(rect, 18.0, 18.0)
        # red stop square
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(255, 69, 58)))
        painter.drawRoundedRect(QRectF(16.0, 12.0, 12.0, 12.0), 3.0, 3.0)
        font = QFont("PingFang SC", 12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(_ink(255))
        painter.drawText(QRectF(36.0, 0.0, 76.0, self.height()), Qt.AlignVCenter | Qt.AlignLeft, "停止  Esc")
        painter.end()


class ConfirmBarWindow(QWidget):
    """Dedicated clickable Confirm / Cancel bar shown while awaiting authorization."""

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._pending = False
        self._ns_win: Any = None
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(270, 42)
        self.setCursor(Qt.PointingHandCursor)
        self.hide()
        bridge.confirm_ui_changed.connect(self.set_pending)
        bridge.hide_requested.connect(self._on_hide)
        bridge.show_requested.connect(self._on_show)
        if hasattr(bridge, "theme_changed"):
            bridge.theme_changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, *_args: Any) -> None:
        self.update()

    def set_pending(self, pending: bool) -> None:
        self._pending = bool(pending)
        if self._pending:
            geo = _target_screen_geometry()
            if geo is not None:
                self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 56)
            self.show()
            self.raise_()
        else:
            self.hide()
        self.update()

    def _on_hide(self, evt: threading.Event) -> None:
        self.hide()

    def _on_show(self, evt: threading.Event) -> None:
        if self._pending:
            self.show()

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
                ns_win.setSharingType_(0)
                ns_win.setIgnoresMouseEvents_(False)
        except Exception:
            self._ns_win = None

    def mousePressEvent(self, event: Any) -> None:
        if event.button() != Qt.LeftButton or not self._pending:
            return
        x = event.position().x()
        if x < self.width() / 2:
            self.bridge.confirm_requested.emit()
        else:
            self.bridge.cancel_requested.emit()

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont("PingFang SC", 13)
        font.setBold(True)
        painter.setFont(font)
        half = self.width() / 2.0
        confirm_rect = QRectF(2, 2, half - 4, self.height() - 4)
        cancel_rect = QRectF(half + 2, 2, half - 4, self.height() - 4)
        painter.setPen(QPen(QColor(255, 255, 255, 60), 1.0))
        painter.setBrush(QBrush(QColor(28, 150, 88, 240)))
        painter.drawRoundedRect(confirm_rect, 16.0, 16.0)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(confirm_rect, Qt.AlignCenter, "确认执行")
        painter.setPen(QPen(QColor(255, 90, 80, 150), 1.2))
        painter.setBrush(QBrush(_surface(235)))
        painter.drawRoundedRect(cancel_rect, 16.0, 16.0)
        painter.setPen(QColor(180, 40, 30) if _is_light() else QColor(255, 220, 216))
        painter.drawText(cancel_rect, Qt.AlignCenter, "取消")
        painter.end()


class ControlBarWindow(QWidget):
    """Movable compact session control bar: listen/sleep, text, pause, stop, end."""

    BUTTONS = (
        ("awake", "听/休"),
        ("text", "文字"),
        ("pause", "暂停"),
        ("stop", "停止"),
        ("end", "结束"),
    )

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._ns_win: Any = None
        self._dragging = False
        self._drag_offset = None
        self._paused = False
        self._pressed_btn = ""
        self._visible_pref = bool(getattr(CONFIG, "show_control_bar", True))
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(320, 40)
        self.setCursor(Qt.OpenHandCursor)
        bridge.hide_requested.connect(self._on_hide)
        bridge.show_requested.connect(self._on_show)
        bridge.paused_changed.connect(self.set_paused)
        if hasattr(bridge, "show_control_bar_changed"):
            bridge.show_control_bar_changed.connect(self.set_bar_visible)
        if hasattr(bridge, "theme_changed"):
            bridge.theme_changed.connect(self._on_theme_changed)
        self._place()

    def _on_theme_changed(self, *_args: Any) -> None:
        self.update()

    def set_paused(self, paused: bool) -> None:
        if self._paused != bool(paused):
            self._paused = bool(paused)
            self.update()

    def set_bar_visible(self, visible: bool) -> None:
        self._visible_pref = bool(visible)
        if self._visible_pref:
            self.show()
        else:
            self.hide()

    def _place(self) -> None:
        geo = _target_screen_available_geometry()
        if geo is not None:
            # Bottom-left inside the visible area (above the macOS Dock).
            self.move(geo.x() + 18, geo.y() + geo.height() - self.height() - 12)

    def _button_hit(self, x: float, y: float) -> str:
        if not (0 <= y <= self.height()):
            return ""
        margin = 8.0
        n = len(self.BUTTONS)
        bw = (self.width() - margin * 2) / n
        if x < margin or x > self.width() - margin:
            return ""
        idx = int((x - margin) / bw)
        if 0 <= idx < n:
            return self.BUTTONS[idx][0]
        return ""

    def _activate(self, name: str) -> None:
        if name == "awake":
            self.bridge.toggle_awake_requested.emit()
        elif name == "text":
            self.bridge.text_input_requested.emit()
        elif name == "pause":
            self._paused = not self._paused
            self.bridge.pause_toggle_requested.emit()
            self.update()
        elif name == "stop":
            self.bridge.stop_requested.emit()
        elif name == "end":
            self._paused = False
            self.bridge.end_session_requested.emit()
            self.update()

    def _on_hide(self, evt: threading.Event) -> None:
        self.hide()

    def _on_show(self, evt: threading.Event) -> None:
        if self._visible_pref:
            self.show()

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
                ns_win.setSharingType_(0)
                ns_win.setIgnoresMouseEvents_(False)
        except Exception:
            self._ns_win = None

    def mousePressEvent(self, event: Any) -> None:
        if getattr(event, "button", lambda: None)() != Qt.LeftButton:
            return
        pos = event.position() if hasattr(event, "position") else None
        x = float(pos.x()) if pos is not None else 0.0
        y = float(pos.y()) if pos is not None else 0.0
        name = self._button_hit(x, y)
        if name:
            self._pressed_btn = name
            self._activate(name)
            return
        self._dragging = True
        self.setCursor(Qt.ClosedHandCursor)
        try:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        except Exception:
            self._drag_offset = None

    def mouseMoveEvent(self, event: Any) -> None:
        if self._dragging and self._drag_offset is not None and hasattr(event, "globalPosition"):
            try:
                self.move(event.globalPosition().toPoint() - self._drag_offset)
            except Exception:
                pass

    def mouseReleaseEvent(self, event: Any) -> None:
        self._dragging = False
        self._drag_offset = None
        self._pressed_btn = ""
        self.setCursor(Qt.OpenHandCursor)

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
            painter.setPen(QPen(_border(46), 1.0))
            painter.setBrush(QBrush(_surface(205)))
            painter.drawRoundedRect(rect, 20.0, 20.0)
            margin = 8.0
            n = len(self.BUTTONS)
            bw = (self.width() - margin * 2) / n
            font = QFont("PingFang SC", 11)
            painter.setFont(font)
            for i, (key, label) in enumerate(self.BUTTONS):
                cell = QRectF(margin + i * bw, 4.0, bw, self.height() - 8.0)
                if key == "stop":
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(QColor(255, 69, 58, 215)))
                    painter.drawRoundedRect(cell.adjusted(3, 3, -3, -3), 14.0, 14.0)
                elif key == "pause" and self._paused:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(QColor(255, 159, 10, 220)))
                    painter.drawRoundedRect(cell.adjusted(3, 3, -3, -3), 14.0, 14.0)
                elif key == "end":
                    painter.setPen(QPen(_border(36), 1.0))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRoundedRect(cell.adjusted(3, 3, -3, -3), 12.0, 12.0)
                if i > 0:
                    painter.setPen(QPen(_border(28), 1.0))
                    xline = margin + i * bw
                    painter.drawLine(QPointF(xline, 10.0), QPointF(xline, self.height() - 10.0))
                text_color = QColor(255, 255, 255) if key == "stop" else _ink(235)
                painter.setPen(text_color)
                painter.drawText(cell, Qt.AlignCenter, label)
        finally:
            painter.end()


class SettingsWindow(QWidget):
    """Graphical runtime settings panel (tray -> 设置…). Applies live + persists."""

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._loading = False
        self.setWindowTitle("DeepDive 设置")
        self.setWindowFlags(
            Qt.Dialog | Qt.WindowStaysOnTopHint | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
        )
        self.setMinimumWidth(440)
        self._apply_theme()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)
        title = QLabel("DeepDive 设置")
        title.setObjectName("title")
        outer.addWidget(title)
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)

        self.voice = QCheckBox("语音朗读回复（say）")
        self.cursor_speed = QDoubleSpinBox()
        self.cursor_speed.setRange(0.25, 4.0)
        self.cursor_speed.setSingleStep(0.25)
        self.cursor_speed.setDecimals(2)
        self.cursor_speed.setSuffix(" ×")
        self.click_animate = QCheckBox("点击前光标滑行")
        self.click_hover = QSpinBox()
        self.click_hover.setRange(0, 500)
        self.click_hover.setSingleStep(5)
        self.click_hover.setSuffix(" ms")
        self.stream_enabled = QCheckBox("任务期间连续屏幕流缓存")
        self.stream_interval = QSpinBox()
        self.stream_interval.setRange(200, 5000)
        self.stream_interval.setSingleStep(50)
        self.stream_interval.setSuffix(" ms")
        self.image_width = QSpinBox()
        self.image_width.setRange(800, 2560)
        self.image_width.setSingleStep(80)
        self.image_width.setSuffix(" px")
        self.jpeg_quality = QSpinBox()
        self.jpeg_quality.setRange(20, 95)
        self.memory = QCheckBox("启用情景记忆（SQLite）")
        self.show_status = QCheckBox("在底部 Dock 显示状态")
        self.show_control_bar = QCheckBox("显示底部 Dock")
        self.autostart = QCheckBox("登录时自动启动 DeepDive")
        self.autostart.setToolTip("登录后后台启动本地网关与客户端（写入 ~/Library/LaunchAgents）")

        form.addRow("语音回复", self.voice)
        form.addRow("鼠标速度", self.cursor_speed)
        form.addRow("点击动画", self.click_animate)
        form.addRow("点击悬停", self.click_hover)
        form.addRow("连续屏幕流", self.stream_enabled)
        form.addRow("屏幕流间隔", self.stream_interval)
        form.addRow("截图最大宽度", self.image_width)
        form.addRow("JPEG 质量", self.jpeg_quality)
        form.addRow("情景记忆", self.memory)
        form.addRow("Dock 状态", self.show_status)
        form.addRow("底部 Dock", self.show_control_bar)
        form.addRow("登录自启", self.autostart)
        outer.addLayout(form)

        hint = QLabel("修改立即生效并保存到 ~/.deepdive/prefs.json（进程环境变量优先于面板，面板优先于 .env）。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        outer.addWidget(hint)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.hide)
        outer.addWidget(close_btn, 0, Qt.AlignRight)

        self._load_values()
        self.voice.toggled.connect(self._on_change)
        self.cursor_speed.valueChanged.connect(self._on_change)
        self.click_animate.toggled.connect(self._on_change)
        self.click_hover.valueChanged.connect(self._on_change)
        self.stream_enabled.toggled.connect(self._on_change)
        self.stream_interval.valueChanged.connect(self._on_change)
        self.image_width.valueChanged.connect(self._on_change)
        self.jpeg_quality.valueChanged.connect(self._on_change)
        self.memory.toggled.connect(self._on_change)
        self.show_status.toggled.connect(self._on_change)
        self.show_control_bar.toggled.connect(self._on_change)
        self.autostart.toggled.connect(self._on_autostart_toggled)
        bridge.settings_requested.connect(self.show_settings)
        bridge.voice_reply_changed.connect(self._sync_voice_reply)
        if hasattr(bridge, "theme_changed"):
            bridge.theme_changed.connect(self._on_theme_changed)
        self.hide()

    def _load_values(self) -> None:
        self._loading = True
        try:
            self.voice.setChecked(bool(CONFIG.voice_reply))
            self.cursor_speed.setValue(float(CONFIG.cursor_speed))
            self.click_animate.setChecked(bool(CONFIG.click_animate))
            self.click_hover.setValue(int(CONFIG.click_hover_ms))
            self.stream_enabled.setChecked(bool(CONFIG.screen_stream_enabled))
            self.stream_interval.setValue(int(CONFIG.stream_interval_ms))
            self.image_width.setValue(int(CONFIG.image_max_width))
            self.jpeg_quality.setValue(int(CONFIG.jpeg_quality))
            self.memory.setChecked(bool(CONFIG.memory_enabled))
            self.show_status.setChecked(bool(CONFIG.show_status))
            self.show_control_bar.setChecked(bool(CONFIG.show_control_bar))
            try:
                self.autostart.setChecked(bool(autostart.is_enabled()))
            except Exception:
                self.autostart.setChecked(False)
        finally:
            self._loading = False

    def _collect(self) -> dict[str, Any]:
        return {
            "voice_reply": bool(self.voice.isChecked()),
            "cursor_speed": float(self.cursor_speed.value()),
            "click_animate": bool(self.click_animate.isChecked()),
            "click_hover_ms": int(self.click_hover.value()),
            "screen_stream_enabled": bool(self.stream_enabled.isChecked()),
            "stream_interval_ms": int(self.stream_interval.value()),
            "image_max_width": int(self.image_width.value()),
            "jpeg_quality": int(self.jpeg_quality.value()),
            "memory_enabled": bool(self.memory.isChecked()),
            "show_status": bool(self.show_status.isChecked()),
            "show_control_bar": bool(self.show_control_bar.isChecked()),
        }

    def _on_change(self, *_args: Any) -> None:
        if self._loading:
            return
        changes = self._collect()
        for key, value in changes.items():
            try:
                setattr(CONFIG, key, value)
            except Exception:
                pass
        try:
            save_prefs(changes, CONFIG.data_dir / "prefs.json")
        except Exception:
            pass
        try:
            self.bridge.notify_settings_changed(changes)
        except Exception:
            pass
        try:
            self.bridge.show_status_changed.emit(bool(changes["show_status"]))
            self.bridge.show_control_bar_changed.emit(bool(changes["show_control_bar"]))
        except Exception:
            pass
    def _on_theme_changed(self, *_args: Any) -> None:
        self._apply_theme()

    def _apply_theme(self) -> None:
        if _is_light():
            self.setStyleSheet(
                "QWidget { background: #f7f4fc; color: #1a1c24; font-size: 13px; }"
                "QLabel#title { font-size: 17px; font-weight: 600; }"
                "QLabel#hint { color: #5f667d; font-size: 11px; }"
                "QCheckBox { spacing: 8px; }"
                "QSpinBox, QDoubleSpinBox { background: #ffffff; color: #1a1c24; "
                "border: 1px solid #c6ccda; border-radius: 6px; padding: 4px 8px; min-width: 110px; }"
                "QPushButton { background: #7c5cff; color: #ffffff; border: none; "
                "border-radius: 8px; padding: 6px 18px; }"
                "QPushButton:hover { background: #6a4ae6; }"
            )
        else:
            self.setStyleSheet(
                "QWidget { background: #1c1828; color: #eef0f6; font-size: 13px; }"
                "QLabel#title { font-size: 17px; font-weight: 600; }"
                "QLabel#hint { color: #9aa0b4; font-size: 11px; }"
                "QCheckBox { spacing: 8px; }"
                "QSpinBox, QDoubleSpinBox { background: #2c283c; color: #ffffff; "
                "border: 1px solid #4a4266; border-radius: 6px; padding: 4px 8px; min-width: 110px; }"
                "QPushButton { background: #7c5cff; color: #ffffff; border: none; "
                "border-radius: 8px; padding: 6px 18px; }"
                "QPushButton:hover { background: #8f73ff; }"
            )

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        ok = False
        try:
            ok = bool(autostart.set_enabled(bool(checked)))
        except Exception:
            ok = False
        applied = False
        try:
            applied = bool(autostart.is_enabled()) == bool(checked)
        except Exception:
            applied = False
        if not ok or not applied:
            self._loading = True
            try:
                self.autostart.setChecked(not checked)
            finally:
                self._loading = False
            try:
                self.bridge.show_toast("设置登录自启失败", 3000)
            except Exception:
                pass
            return
        try:
            self.bridge.show_toast("已开启登录自启" if checked else "已关闭登录自启", 2500)
        except Exception:
            pass

    def _sync_voice_reply(self, enabled: bool) -> None:
        self._loading = True
        try:
            self.voice.setChecked(bool(enabled))
        finally:
            self._loading = False

    def show_settings(self) -> None:
        self._load_values()
        geo = _target_screen_geometry()
        if geo is not None:
            self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 100)
        self.show()
        self.raise_()
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        self.activateWindow()

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)


class _SwitchRow(QPushButton):
    """Checkable settings row with a custom painted iOS-style switch."""

    def __init__(self, label: str) -> None:
        super().__init__("")
        self._label = label
        self._hover = False
        self.setCheckable(True)
        self.setFixedHeight(42)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_Hover, True)

    def enterEvent(self, event: Any) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            light = _is_light()
            w, h = self.width(), self.height()
            bg = QColor(242, 244, 249) if light else QColor(255, 255, 255, 10)
            if self._hover:
                bg = QColor(235, 240, 250) if light else QColor(255, 255, 255, 18)
            border = QColor(222, 228, 240) if light else QColor(255, 255, 255, 18)
            p.setPen(QPen(border, 1.0))
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 11.0, 11.0)
            fg = QColor(28, 30, 38) if light else QColor(223, 226, 234)
            font = QFont("PingFang SC", 12)
            font.setWeight(QFont.Weight.Medium)
            p.setFont(font)
            p.setPen(fg)
            p.drawText(QRectF(14.0, 0.0, w - 70.0, h), Qt.AlignVCenter | Qt.AlignLeft, self._label)
            # switch track
            tw, th = 36.0, 20.0
            tx = w - tw - 14.0
            ty = (h - th) / 2.0
            checked = self.isChecked()
            track = QColor(58, 124, 255) if checked else (QColor(198, 204, 218) if light else QColor(64, 68, 82))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(track))
            p.drawRoundedRect(QRectF(tx, ty, tw, th), th / 2.0, th / 2.0)
            knob_x = tx + tw - 10.0 if checked else tx + 10.0
            p.setBrush(QBrush(QColor(255, 255, 255)))
            p.drawEllipse(QPointF(knob_x, h / 2.0), 8.0, 8.0)
        finally:
            p.end()


class DeepDiveHub(QWidget):
    """Magpie-style compact menu-bar hub: tabs + action tiles + switches."""

    WIDTH = 380

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._busy = False
        self._paused = False
        self._pen = False
        self._awake = bool(getattr(CONFIG, "start_awake", True))
        self._status_text = "DeepDive 聆听中"
        self._anim_in: list[Any] = []
        self._anim_out: Any = None
        self._last_hidden_at = 0.0
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("DeepDive Hub")
        self.setFixedWidth(self.WIDTH)
        self._build_ui()
        self._bind_bridge()
        self._apply_theme()
        self._refresh_state()
        self.hide()

    # -- UI construction ---------------------------------------------------
    def _tile(self, text: str, *, checkable: bool = False) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("tile")
        btn.setMinimumHeight(46)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setCheckable(checkable)
        return btn

    @staticmethod
    def _section(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("section")
        return lab

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card = QFrame(self)
        card.setObjectName("card")
        root.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        logo = QLabel()
        logo.setObjectName("logo")
        logo.setFixedSize(36, 36)
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(_brand_pixmap(36))
        head.addWidget(logo)
        tv = QVBoxLayout()
        tv.setSpacing(1)
        title = QLabel("DeepDive")
        title.setObjectName("title")
        subtitle = QLabel(f"桌面副驾驶 · v{__version__}")
        subtitle.setObjectName("subtitle")
        tv.addWidget(title)
        tv.addWidget(subtitle)
        head.addLayout(tv)
        head.addStretch(1)
        self.status_label = QLabel("● 聆听")
        self.status_label.setObjectName("status")
        self.status_label.setTextFormat(Qt.RichText)
        self.status_label.setAlignment(Qt.AlignCenter)
        head.addWidget(self.status_label, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        # segmented tabs (Magpie style)
        tabbar = QFrame()
        tabbar.setObjectName("tabBar")
        tl = QHBoxLayout(tabbar)
        tl.setContentsMargins(3, 3, 3, 3)
        tl.setSpacing(2)
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        self.btn_tab_actions = QPushButton("操作")
        self.btn_tab_memory = QPushButton("记忆")
        self.btn_tab_settings = QPushButton("设置")
        for i, b in enumerate((self.btn_tab_actions, self.btn_tab_memory, self.btn_tab_settings)):
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _c=False, idx=i: self._switch_tab(idx))
            self._tab_group.addButton(b, i)
            tl.addWidget(b, 1)
        self.btn_tab_actions.setChecked(True)
        lay.addWidget(tabbar)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack)

        # -- page 0: actions ------------------------------------------------
        page_actions = QWidget()
        pa = QVBoxLayout(page_actions)
        pa.setContentsMargins(0, 0, 0, 0)
        pa.setSpacing(10)
        quick = QHBoxLayout()
        quick.setSpacing(8)
        self.btn_awake = self._tile("聆听中\n⌥S")
        self.btn_pen = self._tile("圈选讲解\n⌥D", checkable=True)
        self.btn_text = self._tile("文字指令\n⌥T")
        for b in (self.btn_awake, self.btn_pen, self.btn_text):
            quick.addWidget(b, 1)
        pa.addLayout(quick)

        pa.addWidget(self._section("会话控制"))
        group = QFrame()
        group.setObjectName("group")
        gl = QHBoxLayout(group)
        gl.setContentsMargins(4, 4, 4, 4)
        gl.setSpacing(2)
        self.btn_pause = QPushButton("暂停")
        self.btn_stop = QPushButton("停止")
        self.btn_end = QPushButton("结束会话")
        for b in (self.btn_pause, self.btn_stop, self.btn_end):
            b.setObjectName("groupbtn")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedHeight(36)
            gl.addWidget(b, 1)
        pa.addWidget(group)
        pa.addStretch(1)
        self.stack.addWidget(page_actions)

        # -- page 1: memory -------------------------------------------------
        page_mem = QWidget()
        pm = QVBoxLayout(page_mem)
        pm.setContentsMargins(0, 0, 0, 0)
        pm.setSpacing(2)
        stats_row = QHBoxLayout()
        stats_row.setSpacing(8)
        self._stat_values: dict[str, QLabel] = {}
        for key, label in (("tasks", "今日任务"), ("requests", "模型请求"), ("upload", "上传")):
            card = QFrame()
            card.setObjectName("statCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(11, 9, 11, 9)
            cl.setSpacing(2)
            ll = QLabel(label)
            ll.setObjectName("statLabel")
            vv = QLabel("0")
            vv.setObjectName("statValue")
            cl.addWidget(ll)
            cl.addWidget(vv)
            self._stat_values[key] = vv
            stats_row.addWidget(card, 1)
        pm.addLayout(stats_row)
        mem_note = QLabel("本地情景记忆（SQLite），默认保留最近 7 天，不含截图与音频。")
        mem_note.setObjectName("note")
        mem_note.setWordWrap(True)
        pm.addWidget(mem_note)
        self.btn_mem_show = QPushButton("查看近期记忆")
        self.btn_mem_search = QPushButton("查找记忆…")
        self.btn_usage = QPushButton("今日用量")
        self.btn_mem_clear = QPushButton("清除记忆与上下文")
        for b in (self.btn_mem_show, self.btn_mem_search, self.btn_usage, self.btn_mem_clear):
            b.setObjectName("row")
            b.setFixedHeight(38)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            pm.addWidget(b)
        pm.addStretch(1)
        self.stack.addWidget(page_mem)

        # -- page 2: settings ----------------------------------------------
        page_set = QWidget()
        ps = QVBoxLayout(page_set)
        ps.setContentsMargins(0, 0, 0, 0)
        ps.setSpacing(7)
        self.btn_voice = _SwitchRow("语音朗读回复")
        self.btn_appearance = QPushButton("外观　跟随系统")
        self.btn_appearance.setObjectName("settingRow")
        self.btn_appearance.setFixedHeight(42)
        self.btn_appearance.setCursor(Qt.PointingHandCursor)
        self.btn_appearance.setFocusPolicy(Qt.NoFocus)
        ps.addWidget(self.btn_voice)
        ps.addWidget(self.btn_appearance)
        ps.addWidget(self._section("工具"))
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(2)
        grid.setVerticalSpacing(1)
        self.btn_permissions = QPushButton("权限与设备")
        self.btn_settings = QPushButton("设置…")
        self.btn_diag = QPushButton("自检 / 状态")
        self.btn_help = QPushButton("使用帮助")
        self.btn_quit = QPushButton("退出 DeepDive")
        buttons = (
            self.btn_permissions,
            self.btn_settings,
            self.btn_diag,
            self.btn_help,
            self.btn_quit,
        )
        for i, b in enumerate(buttons):
            b.setObjectName("row")
            b.setFixedHeight(36)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            grid.addWidget(b, i // 2, i % 2)
        self.btn_quit.setObjectName("rowQuit")
        ps.addLayout(grid)
        ps.addStretch(1)
        self.stack.addWidget(page_set)
        self.stack.setCurrentIndex(0)

        hint = QLabel("⌥D 圈选 · ⌥T 文字 · ⌥S 休眠 · Esc 停止/清除")
        hint.setObjectName("hint")
        hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(hint)

    def _switch_tab(self, idx: int) -> None:
        idx = max(0, min(int(idx), self.stack.count() - 1))
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate((self.btn_tab_actions, self.btn_tab_memory, self.btn_tab_settings)):
            b.setChecked(i == idx)

    def _bind_bridge(self) -> None:
        b = self.bridge
        b.status_changed.connect(self._on_status)
        b.busy_changed.connect(self._on_busy)
        b.paused_changed.connect(self._on_paused)
        b.pen_mode_changed.connect(self._on_pen)
        b.voice_reply_changed.connect(self._on_voice)
        b.theme_changed.connect(self._on_theme)
        if hasattr(b, "usage_stats"):
            b.usage_stats.connect(self._on_usage_stats)
        self.btn_awake.clicked.connect(self._act_awake)
        self.btn_pen.clicked.connect(self._act_pen)
        self.btn_text.clicked.connect(self._act_text)
        self.btn_voice.clicked.connect(self._act_voice)
        self.btn_appearance.clicked.connect(self._act_appearance)
        self.btn_pause.clicked.connect(self._act_pause)
        self.btn_stop.clicked.connect(self._act_stop)
        self.btn_end.clicked.connect(self._act_end)
        self.btn_mem_show.clicked.connect(lambda: self._send_and_hide("memory_show"))
        self.btn_mem_search.clicked.connect(lambda: self._send_and_hide("memory_search"))
        self.btn_usage.clicked.connect(lambda: self._send_and_hide("usage"))
        self.btn_mem_clear.clicked.connect(lambda: self._send_and_hide("memory_reset"))
        self.btn_settings.clicked.connect(self._act_settings)
        self.btn_permissions.clicked.connect(lambda: self._send_and_hide("permissions"))
        self.btn_diag.clicked.connect(lambda: self._send_and_hide("diagnose"))
        self.btn_help.clicked.connect(lambda: self._send_and_hide("help"))
        self.btn_quit.clicked.connect(self._act_quit)

    # -- actions -----------------------------------------------------------
    def _act_awake(self) -> None:
        self.bridge.send_hub_action("awake")

    def _act_pen(self) -> None:
        self._hide_now()
        self.bridge.send_hub_action("pen")

    def _act_text(self) -> None:
        self._hide_now()
        self.bridge.send_hub_action("text_input")

    def _act_voice(self) -> None:
        self.bridge.send_hub_action("voice_reply_toggle")

    def _act_appearance(self) -> None:
        cur = str(getattr(CONFIG, "appearance", "auto") or "auto").lower()
        order = ["auto", "light", "dark"]
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "auto"
        try:
            CONFIG.appearance = nxt
        except Exception:
            pass
        try:
            save_prefs({"appearance": nxt}, CONFIG.data_dir / "prefs.json")
        except Exception:
            pass
        if hasattr(CONFIG, "light_theme"):
            try:
                CONFIG.light_theme = nxt == "light" if nxt != "auto" else _system_is_light()
            except Exception:
                pass
        try:
            self.bridge.theme_changed.emit(_is_light())
        except Exception:
            pass
        self._apply_theme()
        self._refresh_toggles()

    def _act_pause(self) -> None:
        self.bridge.send_hub_action("pause_toggle")

    def _act_stop(self) -> None:
        self._hide_now()
        self.bridge.send_hub_action("escape")

    def _act_end(self) -> None:
        self._hide_now()
        self.bridge.send_hub_action("end_session")

    def _act_settings(self) -> None:
        self._hide_now()
        self.bridge.request_settings()

    def _act_quit(self) -> None:
        self._hide_now()
        try:
            self.bridge.quit_requested.emit()
        except Exception:
            pass

    def _send_and_hide(self, action: str) -> None:
        self._hide_now()
        self.bridge.send_hub_action(action)

    # -- state sync --------------------------------------------------------
    @staticmethod
    def _status_key(text: str) -> str:
        low = text.lower()
        if "休眠" in text or "sleep" in low:
            return "sleeping"
        if "待确认" in text or "确认" in text:
            return "speech"
        if "暂停" in text:
            return "steering"
        if "错误" in text or "失败" in text or "异常" in text:
            return "error"
        if "思考" in text or "规划" in text:
            return "thinking"
        if "执行" in text or "execut" in low:
            return "executing"
        if "听" in text or "listen" in low:
            return "listening"
        return "listening"

    def _on_status(self, text: str) -> None:
        self._status_text = text or "DeepDive"
        main = self._status_text.split("(")[0].split("（")[0]
        self._awake = not ("休眠" in main or "sleep" in main.lower())
        self._paint_status()

    def _paint_status(self) -> None:
        key = self._status_key(self._status_text)
        col = STATUS_COLORS.get(key, STATUS_COLORS["listening"]).name()
        short = self._status_text.strip()
        short = short.split("(")[0].split("（")[0].split("·")[0].strip()
        if short.startswith("DeepDive"):
            short = short[len("DeepDive"):].strip()
        short = short.replace("聆听中", "聆听")[:10] or "就绪"
        self.status_label.setText(f'<span style="color:{col}">●</span> {short}')
        self._refresh_awake()

    def _on_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._refresh_state()

    def _on_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self._refresh_state()

    def _on_pen(self, enabled: bool) -> None:
        self._pen = bool(enabled)
        self._refresh_state()

    def _on_voice(self, enabled: bool) -> None:
        self._refresh_toggles()

    def _on_usage_stats(self, stats: dict[str, Any]) -> None:
        try:
            tasks = int((stats or {}).get("tasks") or 0)
            reqs = int((stats or {}).get("requests") or 0)
            up_mb = float((stats or {}).get("upload_bytes") or 0.0) / 1048576.0
            self._stat_values["tasks"].setText(str(tasks))
            self._stat_values["requests"].setText(str(reqs))
            self._stat_values["upload"].setText(f"{up_mb:.1f} MB" if up_mb >= 0.05 else "0 MB")
        except Exception:
            pass

    def _on_theme(self, *_args: Any) -> None:
        self._apply_theme()
        self._refresh_toggles()

    def _refresh_awake(self) -> None:
        self.btn_awake.setText(("聆听中\n⌥S" if self._awake else "已休眠\n⌥S"))

    def _refresh_toggles(self) -> None:
        voice = bool(getattr(CONFIG, "voice_reply", False))
        self.btn_voice.setChecked(voice)
        mode = str(getattr(CONFIG, "appearance", "auto") or "auto").lower()
        label = {"auto": "跟随系统", "light": "浅色", "dark": "深色"}.get(mode, "跟随系统")
        self.btn_appearance.setText(f"外观　{label}  ›")

    def _refresh_state(self) -> None:
        self._refresh_awake()
        self._refresh_toggles()
        self.btn_pause.setText("继续" if self._paused else "暂停")
        self.btn_pause.setEnabled(self._busy)
        self.btn_stop.setEnabled(self._busy)
        self.btn_pen.setChecked(self._pen)
        self.btn_pen.setText("退出圈选\n⌥D" if self._pen else "圈选讲解\n⌥D")
        self._paint_status()

    # -- theme -------------------------------------------------------------
    def _apply_theme(self) -> None:
        if _is_light():
            self.setStyleSheet(
                "QWidget { font-family: \"PingFang SC\"; }"
                "QFrame#card { background: qlineargradient(x1:0,y1:0,x2:0.6,y2:1, stop:0 rgba(255,255,255,238), stop:0.55 rgba(250,248,255,206), stop:1 rgba(255,252,255,222)); border: 1px solid rgba(255,255,255,238); border-radius: 18px; }"
                "QFrame#statCard { background: rgba(255,255,255,200); border: 1px solid rgba(255,255,255,235); border-radius: 12px; }"
                "QLabel#statLabel { font-size: 10px; color: #7a8196; background: transparent; }"
                "QLabel#statValue { font-size: 18px; font-weight: 700; color: #1c1e26; background: transparent; }"
                "QLabel#logo { background: transparent; }"
                "QLabel#title { font-size: 19px; font-weight: 600; color: #1c1e26; background: transparent; }"
                "QLabel#subtitle { font-size: 11px; color: #7a8196; background: transparent; }"
                "QLabel#status { font-size: 12px; font-weight: 500; color: #2f3442; background: rgba(30,20,52,10); border-radius: 12px; padding: 5px 11px; }"
                "QLabel#section { font-size: 11px; font-weight: 500; color: #868da2; padding-left: 2px; background: transparent; }"
                "QLabel#note { font-size: 11px; color: #7f869c; background: transparent; padding: 2px 2px 6px 2px; }"
                "QLabel#hint { font-size: 10px; color: #9399ab; background: transparent; }"
                "QFrame#tabBar { background: rgba(30,20,52,8); border-radius: 12px; }"
                "QPushButton { outline: none; border: none; color: #1c1e26; font-family: \"PingFang SC\"; }"
                "QPushButton#tab { background: transparent; border-radius: 9px; font-size: 13px; font-weight: 500; color: #7e859a; }"
                "QPushButton#tab:hover { color: #3a3f4f; }"
                "QPushButton#tab:checked { background: #ffffff; color: #1c1e26; border: 1px solid rgba(30,20,52,16); }"
                "QPushButton#settingRow { background: rgba(250,248,255,170); border: 1px solid rgba(255,255,255,220); border-radius: 12px; padding: 4px 14px; font-size: 13px; font-weight: 500; color: #1c1e26; text-align: left; }"
                "QPushButton#settingRow:hover { background: rgba(255,255,255,225); border-color: rgba(124,92,255,120); }"
                "QPushButton#tile { background: rgba(255,255,255,215); border: 1px solid #e0e5ef; border-radius: 12px; padding: 6px; font-size: 13px; font-weight: 500; color: #242735; }"
                "QPushButton#tile:hover { background: #f1edff; border-color: #b6a0ff; }"
                "QPushButton#tile:checked { background: #eee8ff; border-color: #a892ff; color: #6a4ae6; }"
                "QFrame#group { background: rgba(30,20,52,8); border: 1px solid rgba(30,20,52,14); border-radius: 12px; }"
                "QPushButton#groupbtn { background: transparent; border-radius: 9px; padding: 4px 10px; font-size: 13px; font-weight: 500; color: #363b4a; }"
                "QPushButton#groupbtn:hover { background: rgba(30,20,52,12); color: #11131a; }"
                "QPushButton#groupbtn:disabled { color: #b3b8c7; }"
                "QPushButton#row { background: transparent; text-align: left; padding: 4px 12px; border-radius: 10px; font-size: 14px; color: #2b2f3c; }"
                "QPushButton#row:hover { background: rgba(30,20,52,12); color: #11131a; }"
                "QPushButton#rowQuit { background: transparent; text-align: left; padding: 4px 12px; border-radius: 10px; font-size: 14px; color: #d2453b; }"
                "QPushButton#rowQuit:hover { background: rgba(210,69,59,24); }"
            )
        else:
            self.setStyleSheet(
                "QWidget { font-family: \"PingFang SC\"; }"
                "QFrame#card { background: qlineargradient(x1:0,y1:0,x2:0.6,y2:1, stop:0 rgba(58,54,78,226), stop:0.55 rgba(30,28,42,214), stop:1 rgba(40,36,56,220)); border: 1px solid rgba(255,255,255,36); border-radius: 18px; }"
                "QFrame#statCard { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,26); border-radius: 12px; }"
                "QLabel#statLabel { font-size: 10px; color: #a7adc0; background: transparent; }"
                "QLabel#statValue { font-size: 18px; font-weight: 700; color: #f2f3f7; background: transparent; }"
                "QLabel#logo { background: transparent; }"
                "QLabel#title { font-size: 19px; font-weight: 600; color: #f2f3f7; background: transparent; }"
                "QLabel#subtitle { font-size: 11px; color: #8b91a2; background: transparent; }"
                "QLabel#status { font-size: 12px; font-weight: 500; color: #e4e6ee; background: rgba(255,255,255,14); border-radius: 12px; padding: 5px 11px; }"
                "QLabel#section { font-size: 11px; font-weight: 500; color: #858b9c; padding-left: 2px; background: transparent; }"
                "QLabel#note { font-size: 11px; color: #7f8698; background: transparent; padding: 2px 2px 6px 2px; }"
                "QLabel#hint { font-size: 10px; color: #6f7484; background: transparent; }"
                "QFrame#tabBar { background: rgba(255,255,255,8); border-radius: 12px; }"
                "QPushButton { outline: none; border: none; color: #dfe2ea; font-family: \"PingFang SC\"; }"
                "QPushButton#tab { background: transparent; border-radius: 9px; font-size: 13px; font-weight: 500; color: #8b91a2; }"
                "QPushButton#tab:hover { color: #c9cdd8; }"
                "QPushButton#tab:checked { background: #2f3138; color: #f3f4f8; border: 1px solid rgba(255,255,255,16); }"
                "QPushButton#settingRow { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,28); border-radius: 12px; padding: 4px 14px; font-size: 13px; font-weight: 500; color: #e4e6ee; text-align: left; }"
                "QPushButton#settingRow:hover { background: rgba(255,255,255,30); border-color: rgba(200,184,255,90); color: #ffffff; }"
                "QPushButton#tile { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,28); border-radius: 12px; padding: 6px; font-size: 13px; font-weight: 500; color: #e8eaf1; }"
                "QPushButton#tile:hover { background: rgba(255,255,255,32); border-color: rgba(255,255,255,46); color: #ffffff; }"
                "QPushButton#tile:checked { background: rgba(124,92,255,40); border-color: rgba(166,144,255,140); color: #dbe8ff; }"
                "QFrame#group { background: #22232a; border: 1px solid rgba(255,255,255,12); border-radius: 12px; }"
                "QPushButton#groupbtn { background: transparent; border-radius: 9px; padding: 4px 10px; font-size: 13px; font-weight: 500; color: #c9cdd8; }"
                "QPushButton#groupbtn:hover { background: rgba(255,255,255,14); color: #ffffff; }"
                "QPushButton#groupbtn:disabled { color: #555b69; }"
                "QPushButton#row { background: transparent; text-align: left; padding: 4px 12px; border-radius: 10px; font-size: 14px; color: #d9dce5; }"
                "QPushButton#row:hover { background: rgba(255,255,255,12); color: #ffffff; }"
                "QPushButton#rowQuit { background: transparent; text-align: left; padding: 4px 12px; border-radius: 10px; font-size: 14px; color: #e5675f; }"
                "QPushButton#rowQuit:hover { background: rgba(255,90,80,26); }"
            )
        self._paint_status()
        for w in (getattr(self, "btn_voice", None), getattr(self, "btn_appearance", None)):
            if w is not None:
                try:
                    w.update()
                except Exception:
                    pass

    # -- show / hide animation --------------------------------------------
    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        _enable_native_shadow(self)

    def _place_near(self, anchor: QRect | None) -> None:
        screens = QApplication.screens()
        screen = None
        if anchor is not None and not anchor.isNull():
            for s in screens:
                if s.geometry().intersects(anchor):
                    screen = s
                    break
        if screen is None:
            try:
                idx = int(getattr(CONFIG, "display_index", 0) or 0)
            except Exception:
                idx = 0
            screen = screens[min(max(0, idx), len(screens) - 1)] if screens else None
        if screen is None:
            return
        full = screen.geometry()
        avail = screen.availableGeometry()
        top_inset = max(0, avail.top() - full.top())
        self.adjustSize()
        w, h = self.width(), self.height()
        y = full.top() + max(top_inset, 24) + 6
        if anchor is not None and not anchor.isNull():
            x = anchor.center().x() - w // 2
        else:
            x = avail.right() - w - 18
        x = max(avail.left() + 8, min(avail.right() - w - 8, x))
        if y + h > avail.bottom() - 4:
            y = max(full.top() + top_inset + 3, avail.bottom() - h - 4)
        self.move(int(x), int(y))

    def _stop_anims(self) -> None:
        for a in self._anim_in:
            try:
                a.stop()
            except Exception:
                pass
        self._anim_in = []
        if self._anim_out is not None:
            try:
                self._anim_out.stop()
            except Exception:
                pass
            self._anim_out = None

    def _hide_now(self) -> None:
        self._stop_anims()
        self._last_hidden_at = time.monotonic()
        self.setWindowOpacity(1.0)
        self.hide()

    def toggle_from_tray(self, anchor: QRect | None = None) -> None:
        if self.isVisible():
            self.hide_animated()
            return
        if time.monotonic() - self._last_hidden_at < 0.25:
            return
        self.show_hub(anchor)

    def show_hub(self, anchor: QRect | None = None) -> None:
        self._stop_anims()
        self._apply_theme()
        self._refresh_state()
        self._place_near(anchor)
        target = self.pos()
        start = QPoint(target.x(), target.y() - 10)
        self.move(start)
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        self.activateWindow()
        try:
            fade = QPropertyAnimation(self, b"windowOpacity", self)
            fade.setDuration(160)
            fade.setStartValue(0.0)
            fade.setEndValue(1.0)
            fade.setEasingCurve(QEasingCurve.Type.OutCubic)
            slide = QPropertyAnimation(self, b"pos", self)
            slide.setDuration(180)
            slide.setStartValue(start)
            slide.setEndValue(target)
            slide.setEasingCurve(QEasingCurve.Type.OutCubic)
            fade.start()
            slide.start()
            self._anim_in = [fade, slide]
        except Exception:
            self.setWindowOpacity(1.0)

    def hide_animated(self) -> None:
        if not self.isVisible():
            return
        self._stop_anims()
        try:
            fade = QPropertyAnimation(self, b"windowOpacity", self)
            fade.setDuration(110)
            fade.setStartValue(float(self.windowOpacity()))
            fade.setEndValue(0.0)
            fade.setEasingCurve(QEasingCurve.Type.InCubic)
            fade.finished.connect(self._after_hide)
            self._anim_out = fade
            fade.start()
        except Exception:
            self._after_hide()

    def _after_hide(self) -> None:
        self._anim_out = None
        self._last_hidden_at = time.monotonic()
        self.hide()
        self.setWindowOpacity(1.0)

    def event(self, ev: Any) -> bool:
        try:
            if ev.type() == QEvent.Type.WindowDeactivate and self.isVisible():
                self.hide_animated()
            elif ev.type() == QEvent.Type.KeyPress and ev.key() == Qt.Key_Escape:
                self.hide_animated()
                return True
        except Exception:
            pass
        return super().event(ev)

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide_animated()
            return
        super().keyPressEvent(event)


class CommandDockWindow(QWidget):
    """Unified bottom command dock: status + voice/text input + stop, above the Dock."""

    WIDTH = 560
    HEIGHT = 50

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._busy = False
        self._paused = False
        self._awake = bool(getattr(CONFIG, "start_awake", True))
        self._visible_pref = bool(getattr(CONFIG, "show_control_bar", True))
        self._show_status = bool(getattr(CONFIG, "show_status", True))
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("DeepDive Dock")
        self.setFixedSize(self.WIDTH, self.HEIGHT)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card = QFrame(self)
        card.setObjectName("dockCard")
        root.addWidget(card)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(10, 7, 8, 7)
        lay.setSpacing(8)

        self.logo = QLabel()
        self.logo.setObjectName("dockLogo")
        self.logo.setFixedSize(28, 28)
        self.logo.setPixmap(_brand_pixmap(28))
        lay.addWidget(self.logo)

        self.status_label = QLabel("● 聆听")
        self.status_label.setObjectName("dockStatus")
        self.status_label.setTextFormat(Qt.RichText)
        self.status_label.setFixedWidth(58)
        lay.addWidget(self.status_label)

        self.edit = QLineEdit()
        self.edit.setObjectName("dockEdit")
        self.edit.setPlaceholderText("说或输入指令…  ⌥T 唤起")
        self.edit.setFixedHeight(34)
        self.edit.setClearButtonEnabled(False)
        self.edit.installEventFilter(self)
        lay.addWidget(self.edit, 1)

        self.btn_listen = QPushButton("休眠")
        self.btn_listen.setObjectName("dockBtn")
        self.btn_listen.setFixedHeight(32)
        self.btn_listen.setCursor(Qt.PointingHandCursor)
        self.btn_listen.setFocusPolicy(Qt.NoFocus)
        self.btn_listen.setToolTip("唤醒 / 休眠 (⌥S)")
        self.btn_listen.clicked.connect(lambda: self.bridge.send_hub_action("awake"))
        lay.addWidget(self.btn_listen)

        self.btn_stop = QPushButton("停")
        self.btn_stop.setObjectName("dockStop")
        self.btn_stop.setFixedSize(36, 32)
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setFocusPolicy(Qt.NoFocus)
        self.btn_stop.setToolTip("停止当前任务 (Esc)")
        self.btn_stop.clicked.connect(lambda: self.bridge.send_hub_action("escape"))
        self.btn_stop.hide()
        lay.addWidget(self.btn_stop)

        self._bind()
        self._apply_theme()
        self._refresh()
        self._place()

    def _bind(self) -> None:
        b = self.bridge
        b.status_changed.connect(self._on_status)
        b.busy_changed.connect(self._on_busy)
        b.paused_changed.connect(self._on_paused)
        b.theme_changed.connect(self._on_theme)
        if hasattr(b, "show_status_changed"):
            b.show_status_changed.connect(self.set_status_enabled)
        if hasattr(b, "show_control_bar_changed"):
            b.show_control_bar_changed.connect(self.set_bar_visible)
        b.text_input_requested.connect(self.show_input)
        if hasattr(b, "text_input_prefill"):
            b.text_input_prefill.connect(self.show_input_with_prefill)

    def eventFilter(self, obj: Any, event: Any) -> bool:
        if obj is self.edit:
            if event.type() == QEvent.Type.KeyPress:
                if event.key() == Qt.Key_Escape:
                    self.edit.clear()
                    self.edit.clearFocus()
                    self.clearFocus()
                    self.bridge.text_input_visibility.emit(False)
                    return True
                if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                    self._submit()
                    return True
            elif event.type() == QEvent.Type.FocusIn:
                self.bridge.text_input_visibility.emit(True)
            elif event.type() == QEvent.Type.FocusOut:
                self.bridge.text_input_visibility.emit(False)
        return super().eventFilter(obj, event)

    def _submit(self) -> None:
        text = self.edit.text().strip()
        if not text:
            return
        self.edit.clear()
        self.edit.clearFocus()
        try:
            self.bridge.text_input_visibility.emit(False)
        except Exception:
            pass
        self.bridge.emit_text(text)

    def show_input(self) -> None:
        if not self._visible_pref:
            return
        self.show()
        self._place()
        self.raise_()
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        self.activateWindow()
        self.edit.setFocus(Qt.OtherFocusReason)
        self.edit.selectAll()
        try:
            self.bridge.text_input_visibility.emit(True)
        except Exception:
            pass

    def show_input_with_prefill(self, prefill: str) -> None:
        self.show_input()
        text = str(prefill or "")
        self.edit.setText(text)
        self.edit.setCursorPosition(len(text))

    def submit_text(self, text: str) -> None:
        self.edit.setText(str(text or ""))
        self._submit()

    def _on_status(self, text: str) -> None:
        self._status_text = text or ""
        main = self._status_text.split("(")[0].split("（")[0]
        self._awake = not ("休眠" in main or "sleep" in main.lower())
        self._paint_status()
        self.btn_listen.setText("休眠" if self._awake else "唤醒")

    def _paint_status(self) -> None:
        text = getattr(self, "_status_text", "") or "DeepDive 聆听中"
        key = DeepDiveHub._status_key(text)
        col = STATUS_COLORS.get(key, STATUS_COLORS["listening"]).name()
        short = text.strip().split("(")[0].split("（")[0].split("·")[0].strip()
        if short.startswith("DeepDive"):
            short = short[len("DeepDive"):].strip()
        short = short.replace("聆听中", "聆听")[:7] or "就绪"
        self.status_label.setText(f'<span style="color:{col}">●</span> {short}')

    def _on_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._refresh()

    def _on_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self._refresh()

    def _on_theme(self, *_args: Any) -> None:
        self._apply_theme()

    def _refresh(self) -> None:
        self.btn_stop.setVisible(self._busy)
        self.btn_listen.setText("休眠" if self._awake else "唤醒")
        self.status_label.setVisible(self._show_status)
        self._paint_status()

    def set_status_enabled(self, enabled: bool) -> None:
        self._show_status = bool(enabled)
        self.status_label.setVisible(self._show_status)

    def set_bar_visible(self, visible: bool) -> None:
        self._visible_pref = bool(visible)
        if self._visible_pref:
            self.show()
            self._place()
        else:
            self.hide()

    def _place(self) -> None:
        geo = _target_screen_available_geometry()
        if geo is None:
            return
        x = geo.x() + (geo.width() - self.width()) // 2
        y = geo.y() + geo.height() - self.height() - 14
        self.move(int(x), int(y))

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        _enable_native_shadow(self)
        self._place()

    def _apply_theme(self) -> None:
        if _is_light():
            self.setStyleSheet(
                "QFrame#dockCard { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba(255,255,255,238), stop:0.6 rgba(250,248,255,206), stop:1 rgba(255,252,255,220)); border: 1px solid rgba(255,255,255,240); border-radius: 16px; }"
                "QLabel#dockLogo { background: transparent; }"
                "QLabel#dockStatus { font-size: 11px; font-weight: 500; color: #333746; background: transparent; }"
                "QLineEdit#dockEdit { background: transparent; border: none; color: #1c1e26; font-size: 14px; padding: 0 4px; }"
                "QPushButton#dockBtn { background: rgba(30,20,52,10); color: #363b4a; border: 1px solid rgba(30,20,52,20); border-radius: 9px; padding: 4px 10px; font-size: 12px; font-weight: 500; }"
                "QPushButton#dockBtn:hover { background: rgba(30,20,52,18); color: #11131a; }"
                "QPushButton#dockStop { background: #e5484d; color: #ffffff; border: none; border-radius: 9px; font-size: 13px; font-weight: 600; }"
                "QPushButton#dockStop:hover { background: #d93a40; }"
            )
            ph = QColor(120, 128, 148)
        else:
            self.setStyleSheet(
                "QFrame#dockCard { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba(58,54,78,226), stop:0.6 rgba(30,28,42,214), stop:1 rgba(40,36,56,220)); border: 1px solid rgba(255,255,255,36); border-radius: 16px; }"
                "QLabel#dockLogo { background: transparent; }"
                "QLabel#dockStatus { font-size: 11px; font-weight: 500; color: #d3d6df; background: transparent; }"
                "QLineEdit#dockEdit { background: transparent; border: none; color: #eef0f5; font-size: 14px; padding: 0 4px; }"
                "QPushButton#dockBtn { background: rgba(255,255,255,8); color: #cfd3dd; border: 1px solid rgba(255,255,255,18); border-radius: 9px; padding: 4px 10px; font-size: 12px; font-weight: 500; }"
                "QPushButton#dockBtn:hover { background: rgba(255,255,255,16); color: #ffffff; }"
                "QPushButton#dockStop { background: #e5484d; color: #ffffff; border: none; border-radius: 9px; font-size: 13px; font-weight: 600; }"
                "QPushButton#dockStop:hover { background: #f25b60; }"
            )
            ph = QColor(122, 128, 148)
        try:
            pal = self.edit.palette()
            pal.setColor(pal.ColorRole.PlaceholderText, ph)
            self.edit.setPalette(pal)
        except Exception:
            pass


class PermissionGuideWindow(QWidget):
    """Polished onboarding window: 3-step permissions with live status + deep links."""

    ROWS = (
        ("accessibility", "辅助功能", "读取屏幕控件、全局快捷键与键鼠控制", "accessibility"),
        ("screen", "屏幕录制", "看见你正在使用的界面并理解内容", "screen"),
        ("microphone", "麦克风", "语音指令（未授权时仍可使用文字指令）", "microphone"),
    )

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._row_status: dict[str, QLabel] = {}
        self._row_btn: dict[str, QPushButton] = {}
        self._snap: dict[str, str] = {}
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("DeepDive 权限引导")
        self.setFixedWidth(470)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card = QFrame(self)
        card.setObjectName("permCard")
        root.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 18, 18, 14)
        lay.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        logo = QLabel()
        logo.setObjectName("permLogo")
        logo.setFixedSize(40, 40)
        logo.setPixmap(_brand_pixmap(40))
        head.addWidget(logo)
        tv = QVBoxLayout()
        tv.setSpacing(1)
        t = QLabel("欢迎使用 DeepDive")
        t.setObjectName("permTitle")
        s = QLabel("完成以下授权，解锁完整的桌面协作体验")
        s.setObjectName("permSub")
        tv.addWidget(t)
        tv.addWidget(s)
        head.addLayout(tv)
        head.addStretch(1)
        lay.addLayout(head)

        for key, title, desc, pane in self.ROWS:
            row = QFrame()
            row.setObjectName("permRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(12, 10, 10, 10)
            rl.setSpacing(10)
            rv = QVBoxLayout()
            rv.setSpacing(2)
            tl = QLabel(title)
            tl.setObjectName("permRowTitle")
            dl = QLabel(desc)
            dl.setObjectName("permRowDesc")
            dl.setWordWrap(True)
            rv.addWidget(tl)
            rv.addWidget(dl)
            rl.addLayout(rv, 1)
            st = QLabel("… 检测中")
            st.setObjectName("permStatus")
            st.setAlignment(Qt.AlignCenter)
            st.setMinimumWidth(66)
            rl.addWidget(st)
            btn = QPushButton("去授权")
            btn.setObjectName("permBtn")
            btn.setFixedHeight(30)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda *_a, p=pane: permissions.open_pane(p))
            rl.addWidget(btn)
            self._row_status[key] = st
            self._row_btn[key] = btn
            lay.addWidget(row)

        note = QLabel("授权状态会自动刷新；若列表中没有 DeepDive / Python，点列表下方「+」添加当前终端或 Python 后开启。菜单栏图标若未显示，请在「系统设置 → 菜单栏」中允许。")
        note.setObjectName("permNote")
        note.setWordWrap(True)
        lay.addWidget(note)

        foot = QHBoxLayout()
        foot.addStretch(1)
        self.btn_refresh = QPushButton("重新检测")
        self.btn_refresh.setObjectName("permGhost")
        self.btn_refresh.setFixedHeight(32)
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.refresh)
        foot.addWidget(self.btn_refresh)
        self.btn_done = QPushButton("稍后再说")
        self.btn_done.setObjectName("permPrimary")
        self.btn_done.setFixedHeight(32)
        self.btn_done.setCursor(Qt.PointingHandCursor)
        self.btn_done.clicked.connect(self.hide)
        foot.addWidget(self.btn_done)
        lay.addLayout(foot)

        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self.refresh)
        if hasattr(bridge, "theme_changed"):
            bridge.theme_changed.connect(self._on_theme_changed)
        self._apply_theme()
        self.refresh()
        self.hide()

    def _on_theme_changed(self, *_args: Any) -> None:
        self._apply_theme()

    def _apply_theme(self) -> None:
        if _is_light():
            self.setStyleSheet(
                "QFrame#permCard { background: qlineargradient(x1:0,y1:0,x2:0.6,y2:1, stop:0 rgba(255,255,255,240), stop:0.55 rgba(250,248,255,208), stop:1 rgba(255,252,255,224)); border: 1px solid rgba(255,255,255,240); border-radius: 18px; }"
                "QLabel#permLogo { background: transparent; }"
                "QLabel#permTitle { font-size: 17px; font-weight: 600; color: #1c1e26; background: transparent; }"
                "QLabel#permSub { font-size: 11px; color: #6f768c; background: transparent; }"
                "QFrame#permRow { background: rgba(30,20,52,7); border: 1px solid rgba(30,20,52,16); border-radius: 12px; }"
                "QLabel#permRowTitle { font-size: 13px; font-weight: 600; color: #1f2230; background: transparent; }"
                "QLabel#permRowDesc { font-size: 11px; color: #707790; background: transparent; }"
                "QLabel#permStatus { font-size: 11px; font-weight: 600; background: transparent; }"
                "QLabel#permNote { font-size: 10px; color: #858ca0; background: transparent; }"
                "QPushButton#permBtn { background: rgba(124,92,255,26); color: #6a4ae6; border: 1px solid rgba(124,92,255,90); border-radius: 9px; padding: 4px 10px; font-size: 12px; font-weight: 500; }"
                "QPushButton#permBtn:hover { background: rgba(124,92,255,40); }"
                "QPushButton#permBtn:disabled { background: transparent; border-color: rgba(30,20,52,14); color: #9aa1b5; }"
                "QPushButton#permGhost { background: transparent; color: #4a5167; border: 1px solid rgba(30,20,52,24); border-radius: 9px; padding: 4px 12px; font-size: 12px; }"
                "QPushButton#permGhost:hover { background: rgba(30,20,52,12); }"
                "QPushButton#permPrimary { background: #7c5cff; color: #ffffff; border: none; border-radius: 9px; padding: 4px 14px; font-size: 12px; font-weight: 600; }"
                "QPushButton#permPrimary:hover { background: #6a4ae6; }"
            )
        else:
            self.setStyleSheet(
                "QFrame#permCard { background: qlineargradient(x1:0,y1:0,x2:0.6,y2:1, stop:0 rgba(58,54,78,228), stop:0.55 rgba(30,28,42,216), stop:1 rgba(40,36,56,222)); border: 1px solid rgba(255,255,255,38); border-radius: 18px; }"
                "QLabel#permLogo { background: transparent; }"
                "QLabel#permTitle { font-size: 17px; font-weight: 600; color: #f1f2f6; background: transparent; }"
                "QLabel#permSub { font-size: 11px; color: #8b91a2; background: transparent; }"
                "QFrame#permRow { background: rgba(255,255,255,6); border: 1px solid rgba(255,255,255,12); border-radius: 12px; }"
                "QLabel#permRowTitle { font-size: 13px; font-weight: 600; color: #e6e8ef; background: transparent; }"
                "QLabel#permRowDesc { font-size: 11px; color: #868c9c; background: transparent; }"
                "QLabel#permStatus { font-size: 11px; font-weight: 600; background: transparent; }"
                "QLabel#permNote { font-size: 10px; color: #6c7080; background: transparent; }"
                "QPushButton#permBtn { background: rgba(124,92,255,36); color: #cfe0ff; border: 1px solid rgba(166,144,255,120); border-radius: 9px; padding: 4px 10px; font-size: 12px; font-weight: 500; }"
                "QPushButton#permBtn:hover { background: rgba(124,92,255,54); color: #ffffff; }"
                "QPushButton#permBtn:disabled { background: transparent; border-color: rgba(255,255,255,14); color: #6b7182; }"
                "QPushButton#permGhost { background: transparent; color: #b6bbc8; border: 1px solid rgba(255,255,255,20); border-radius: 9px; padding: 4px 12px; font-size: 12px; }"
                "QPushButton#permGhost:hover { background: rgba(255,255,255,10); color: #ffffff; }"
                "QPushButton#permPrimary { background: #7c5cff; color: #ffffff; border: none; border-radius: 9px; padding: 4px 14px; font-size: 12px; font-weight: 600; }"
                "QPushButton#permPrimary:hover { background: #6a4ae6; }"
            )

    def refresh(self) -> None:
        snap = permissions.snapshot()
        self._snap = snap
        for key, _title, _desc, _pane in self.ROWS:
            state = snap.get(key, "unknown")
            st = self._row_status[key]
            btn = self._row_btn[key]
            if state == "granted":
                st.setText("✓ 已授权")
                st.setStyleSheet("color: #34c77b;")
                btn.setText("已授权")
                btn.setEnabled(False)
            elif state == "missing":
                st.setText("✗ 未授权")
                st.setStyleSheet("color: #ff6b5e;")
                btn.setText("去授权")
                btn.setEnabled(True)
            else:
                st.setText("… 待确认")
                st.setStyleSheet("color: #ffa00a;")
                btn.setText("去授权")
                btn.setEnabled(True)
        all_ok = all(snap.get(k) == "granted" for k, *_ in self.ROWS)
        self.btn_done.setText("开始使用" if all_ok else "稍后再说")

    def show_guide(self) -> None:
        self._apply_theme()
        self.refresh()
        geo = _target_screen_available_geometry()
        if geo is not None:
            self.adjustSize()
            self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + max(60, (geo.height() - self.height()) // 3))
        self.show()
        self.raise_()
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        self.activateWindow()
        self._timer.start()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        _enable_native_shadow(self)

    def hideEvent(self, event: Any) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)


class TextInputWindow(QWidget):
    """Skydive-style mixed input: type instructions and press Enter."""

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._ns_win: Any = None
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(660, 58)
        self._edit = QLineEdit(self)
        self._edit.setPlaceholderText("输入指令给 DeepDive · Enter 发送 · Esc 取消 · ↑↓ 历史")
        self._history: list[str] = []
        self._history_pos: int | None = None
        self._history_draft = ""
        self._apply_theme_style()
        self._edit.setGeometry(4, 4, 652, 50)
        self._edit.installEventFilter(self)
        bridge.text_input_requested.connect(self.show_input)
        if hasattr(bridge, "text_input_prefill"):
            bridge.text_input_prefill.connect(self.show_input_with_prefill)
        if hasattr(bridge, "theme_changed"):
            bridge.theme_changed.connect(self._on_theme_changed)
        self.hide()

    def _on_theme_changed(self, *_args: Any) -> None:
        self._apply_theme_style()

    def _apply_theme_style(self) -> None:
        if _is_light():
            self._edit.setStyleSheet(
                "QLineEdit { background: rgba(250, 248, 255, 224); color: #1a1c24; "
                "border: 1px solid rgba(30, 36, 50, 80); border-radius: 16px; "
                "padding: 8px 16px; font-size: 15px; }"
            )
        else:
            self._edit.setStyleSheet(
                "QLineEdit { background: rgba(28, 24, 40, 224); color: #ffffff; "
                "border: 1px solid rgba(255, 255, 255, 80); border-radius: 16px; "
                "padding: 8px 16px; font-size: 15px; }"
            )

    def show_input_with_prefill(self, prefill: str) -> None:
        self.show_input()
        text = str(prefill or "")
        self._edit.setText(text)
        self._edit.setCursorPosition(len(text))

    def eventFilter(self, obj: Any, event: Any) -> bool:
        if obj is self._edit and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                self.hide()
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                text = self._edit.text().strip()
                self.hide()
                if text:
                    self._remember_submission(text)
                    self._edit.clear()
                    self.bridge.text_submitted.emit(text)
                return True
            if event.key() == Qt.Key_Up:
                self._history_prev()
                return True
            if event.key() == Qt.Key_Down:
                self._history_next()
                return True
        return super().eventFilter(obj, event)

    def _remember_submission(self, text: str) -> None:
        if not self._history or self._history[-1] != text:
            self._history.append(text)
            self._history = self._history[-50:]
        self._history_pos = None
        self._history_draft = ""

    def _history_prev(self) -> None:
        if not self._history:
            return
        if self._history_pos is None:
            self._history_draft = self._edit.text()
            self._history_pos = len(self._history) - 1
        elif self._history_pos > 0:
            self._history_pos -= 1
        text = self._history[self._history_pos]
        self._edit.setText(text)
        self._edit.setCursorPosition(len(text))

    def _history_next(self) -> None:
        if self._history_pos is None:
            return
        if self._history_pos < len(self._history) - 1:
            self._history_pos += 1
            text = self._history[self._history_pos]
        else:
            self._history_pos = None
            text = self._history_draft
        self._edit.setText(text)
        self._edit.setCursorPosition(len(text))

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)
        try:
            self.bridge.text_input_visibility.emit(False)
        except Exception:
            pass

    def show_input(self) -> None:
        self._history_pos = None
        self._history_draft = ""
        geo = _target_screen_geometry()
        if geo is not None:
            self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 72)
        self.show()
        self.raise_()
        try:
            self.bridge.text_input_visibility.emit(True)
        except Exception:
            pass
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        self.activateWindow()
        self._edit.setFocus(Qt.OtherFocusReason)
        self._edit.selectAll()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        _enable_native_shadow(self)
        try:
            if QApplication.platformName() != "cocoa":
                return
            import objc
            from ctypes import c_void_p

            view = objc.objc_object(c_void_p=c_void_p(int(self.winId())))
            ns_win = view.window() if view is not None else None
            if ns_win is not None:
                self._ns_win = ns_win
                ns_win.setSharingType_(0)
        except Exception:
            pass
