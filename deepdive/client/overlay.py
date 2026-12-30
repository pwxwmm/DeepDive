"""PySide6 transparent overlay for DeepDive: red pen ink, callout cards, status pill."""
from __future__ import annotations

import math
import queue
import threading
import time
import httpx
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
    QComboBox,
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
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import CONFIG, save_prefs
from . import autostart, brand, permissions
from .themes import THEME_LABELS, THEME_ORDER, palette as named_palette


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


def _ui_font(pixel_size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies([".AppleSystemUIFont", "PingFang SC", "Helvetica Neue"])
    font.setPixelSize(int(pixel_size))
    font.setWeight(weight)
    return font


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


def _palette() -> Any:
    return named_palette(str(getattr(CONFIG, "theme_name", "violet") or "violet"))


def _surface(alpha: int = 236) -> QColor:
    color = QColor(_palette().surface(_is_light()))
    color.setAlpha(max(0, min(255, int(alpha))))
    return color


def _ink(alpha: int = 255) -> QColor:
    color = QColor(_palette().ink(_is_light()))
    color.setAlpha(max(0, min(255, int(alpha))))
    return color


def _border(alpha: int = 46) -> QColor:
    color = QColor(_palette().border(_is_light()))
    color.setAlpha(max(0, min(255, int(alpha) + (20 if _is_light() else 0))))
    return color


def _accent(alpha: int = 255, *, hover: bool = False) -> QColor:
    light = _is_light()
    value = _palette().accent_hover(light) if hover else _palette().accent(light)
    color = QColor(value)
    color.setAlpha(max(0, min(255, int(alpha))))
    return color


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
    model_config_requested = Signal()
    settings_changed = Signal(dict)
    show_status_changed = Signal(bool)
    show_control_bar_changed = Signal(bool)
    theme_changed = Signal(bool)
    hub_action = Signal(str)
    usage_stats = Signal(dict)
    agent_activity = Signal(list)
    local_data_wipe_requested = Signal()
    memory_refresh_requested = Signal()
    memory_delete_requested = Signal(int)
    memory_records = Signal(list)
    interaction_mode_changed = Signal(str)
    call_state_changed = Signal(dict)
    call_transcript = Signal(dict)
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

    def request_model_config(self) -> None:
        self._emit("model_config_requested")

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

    def notify_memory_records(self, records: list[dict[str, Any]]) -> None:
        self._emit("memory_records", list(records or []))

    def notify_agent_activity(self, steps: list[dict[str, Any]]) -> None:
        self._emit("agent_activity", list(steps or []))

    def request_memory_refresh(self) -> None:
        self._emit("memory_refresh_requested")

    def request_memory_delete(self, event_id: int) -> None:
        self._emit("memory_delete_requested", int(event_id))

    def notify_call_state(self, state: dict[str, Any]) -> None:
        self._emit("call_state_changed", dict(state or {}))

    def notify_call_transcript(self, role: str, text: str) -> None:
        self._emit("call_transcript", {"role": str(role or ""), "text": str(text or "")})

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


AGENT_OUTCOME_LABELS = {
    "completed": ("已完成并验证", "ok"),
    "completed_unverified": ("已执行，但结果未验证", "warn"),
    "action_failed": ("动作执行失败", "err"),
    "verification_failed": ("目标验证失败", "err"),
    "permission_denied": ("当前模式或权限不允许", "err"),
    "rejected": ("操作已取消", "muted"),
    "cancelled": ("任务已取消", "muted"),
    "not_addressed_local": ("未明确呼叫，已本地忽略", "muted"),
    "mode_blocked": ("对话模式未执行桌面操作", "warn"),
    "model_error": ("模型请求失败", "err"),
    "clarified": ("需要补充说明", "warn"),
    "no_actions": ("没有可执行动作", "muted"),
    "max_steps": ("达到最大步数", "warn"),
    "timeout": ("任务超时", "err"),
    "error": ("任务执行异常", "err"),
}

_AGENT_TOOL_LABELS = {
    "desktop.execute_batch": "准备执行桌面动作",
    "overlay.render": "准备展示讲解标注",
    "verify.compare": "准备比较前后观察",
}


def agent_event_view(event: dict[str, Any]) -> tuple[str, str] | None:
    """Map a sanitized runtime event to a user-facing timeline line.

    Returns ``(text, tone)`` where tone is ok/warn/err/muted/running. Raw user
    text, pixels, keys and tool arguments never pass through this function.
    """
    typ = str((event or {}).get("type") or "")
    if typ == "run_started":
        return "开始处理任务", "running"
    if typ == "permission":
        effect = str(event.get("effect") or "")
        tool = _AGENT_TOOL_LABELS.get(str(event.get("tool") or ""), "调用工具")
        if effect == "ask":
            return "需要你确认高风险操作", "warn"
        if effect == "deny":
            return "权限检查已拒绝", "err"
        if effect == "allow" and event.get("confirmed"):
            return "已收到你的原生确认，允许执行", "ok"
        return f"权限已允许 · {tool}", "ok"
    if typ == "tool_started":
        return _AGENT_TOOL_LABELS.get(str(event.get("tool") or ""), "正在调用工具"), "running"
    if typ == "tool_finished":
        return ("工具调用完成", "running") if event.get("ok") else ("工具调用失败", "err")
    if typ == "subagent_started":
        return "验证子任务开始", "running"
    if typ == "subagent_finished":
        outcome = str(event.get("outcome") or "")
        if outcome == "verified":
            return "验证子任务：观察到变化", "ok"
        if outcome == "unverified":
            return "验证子任务：未观察到变化", "warn"
        return "验证子任务结束", "running"
    if typ == "verification":
        return ("观察到动作相关变化", "ok") if event.get("verified") else ("未观察到明确变化", "warn")
    if typ == "subagent_timeout":
        return "验证子任务超时", "err"
    if typ == "run_timeout":
        return "子任务等待超时，已取消", "err"
    if typ == "run_cancelled":
        return "已取消正在进行的任务", "muted"
    if typ == "run_finished":
        return AGENT_OUTCOME_LABELS.get(str(event.get("outcome") or ""), ("任务已结束", "muted"))
    return None


def format_agent_activity(events: list[dict[str, Any]], limit: int = 5) -> list[tuple[str, str]]:
    lines: list[tuple[str, str]] = []
    for event in events or []:
        view = agent_event_view(event)
        if view is not None:
            lines.append(view)
    return lines[-max(1, int(limit)):]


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
        rect = QRectF(min(x, ex), min(y, ey), max(2.0, abs(ex - x)), max(2.0, abs(ey - y)))

        def arrow_head(sx: float, sy: float, tx: float, ty: float) -> None:
            if abs(tx - sx) + abs(ty - sy) < 0.5:
                return
            ang = math.atan2(ty - sy, tx - sx)
            size = 12.0
            p1 = QPointF(tx - size * math.cos(ang - 0.45), ty - size * math.sin(ang - 0.45))
            p2 = QPointF(tx - size * math.cos(ang + 0.45), ty - size * math.sin(ang + 0.45))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawPolygon(QPolygonF([QPointF(tx, ty), p1, p2]))

        if shape in ("line", "arrow", "double_arrow"):
            painter.drawLine(QPointF(x, y), QPointF(ex, ey))
            if shape in ("arrow", "double_arrow"):
                arrow_head(x, y, ex, ey)
            if shape == "double_arrow":
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawLine(QPointF(x, y), QPointF(ex, ey))
                arrow_head(ex, ey, x, y)
        elif shape in ("circle", "ellipse"):
            painter.drawEllipse(rect if has_end else QRectF(x - 44.0, y - 44.0, 88.0, 88.0))
        elif shape == "rect":
            painter.drawRoundedRect(rect, 8.0, 8.0)
        elif shape == "triangle":
            painter.drawPolygon(QPolygonF([
                QPointF(rect.center().x(), rect.top()), QPointF(rect.right(), rect.bottom()), QPointF(rect.left(), rect.bottom()),
            ]))
        elif shape == "diamond":
            painter.drawPolygon(QPolygonF([
                QPointF(rect.center().x(), rect.top()), QPointF(rect.right(), rect.center().y()),
                QPointF(rect.center().x(), rect.bottom()), QPointF(rect.left(), rect.center().y()),
            ]))
        elif shape == "star":
            points: list[QPointF] = []
            outer = max(8.0, min(rect.width(), rect.height()) / 2.0)
            inner = outer * 0.45
            center = rect.center()
            for i in range(10):
                radius = outer if i % 2 == 0 else inner
                angle = -math.pi / 2.0 + i * math.pi / 5.0
                points.append(QPointF(center.x() + radius * math.cos(angle), center.y() + radius * math.sin(angle)))
            painter.drawPolygon(QPolygonF(points))
        elif shape == "check":
            path = QPainterPath(QPointF(rect.left(), rect.center().y()))
            path.lineTo(rect.left() + rect.width() * 0.38, rect.bottom())
            path.lineTo(rect.right(), rect.top())
            painter.drawPath(path)
        elif shape == "cross":
            painter.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.bottom()))
            painter.drawLine(QPointF(rect.right(), rect.top()), QPointF(rect.left(), rect.bottom()))
        elif shape == "badge":
            radius = max(16.0, min(30.0, max(rect.width(), rect.height()) / 2.0))
            center = QPointF(x, y) if not has_end else rect.center()
            label = str(d.get("text") or d.get("label") or "1")[:4]
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawEllipse(center, radius, radius)
            painter.setPen(QColor(255, 255, 255))
            painter.setFont(_ui_font(max(10, int(radius * 0.75)), QFont.Weight.Bold))
            painter.drawText(QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2), Qt.AlignCenter, label)
        elif shape == "spotlight":
            shade = QColor(12, 14, 20, 92)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(shade))
            painter.drawRect(QRectF(0, 0, w, max(0.0, rect.top())))
            painter.drawRect(QRectF(0, rect.bottom(), w, max(0.0, h - rect.bottom())))
            painter.drawRect(QRectF(0, rect.top(), max(0.0, rect.left()), rect.height()))
            painter.drawRect(QRectF(rect.right(), rect.top(), max(0.0, w - rect.right()), rect.height()))
            painter.setPen(QPen(color, 3.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, 8.0, 8.0)
        elif shape in ("polyline", "freehand"):
            raw_points = d.get("points") or []
            pts = [QPointF(x, y)]
            for point in raw_points[:31]:
                try:
                    pts.append(QPointF(float(point.get("x")) / 1000.0 * w, float(point.get("y")) / 1000.0 * h))
                except Exception:
                    continue
            if len(pts) >= 2:
                path = QPainterPath(pts[0])
                for point in pts[1:]:
                    path.lineTo(point)
                painter.drawPath(path)
        elif shape == "highlight":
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
                text_rect = QRectF(x, y, tw, th)
                painter.setPen(QPen(color, 1.6))
                painter.setBrush(QBrush(_surface(235)))
                painter.drawRoundedRect(text_rect, 9.0, 9.0)
                painter.setPen(_ink(255))
                painter.drawText(text_rect, Qt.AlignCenter, label)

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


class _ToggleSwitch(QCheckBox):
    """Compact iOS-style switch used inside the control panel."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(36, 20)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def hitButton(self, pos: Any) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            light = _is_light()
            w, h = self.width(), self.height()
            checked = self.isChecked()
            if checked:
                track = QColor(29, 29, 31) if light else QColor(245, 245, 247)
                knob = QColor(255, 255, 255) if light else QColor(29, 29, 31)
                if self.isDown():
                    track = QColor(67, 67, 70) if light else QColor(209, 209, 214)
            else:
                track = QColor(209, 209, 214) if light else QColor(72, 72, 74)
                knob = QColor(255, 255, 255)
                if self.isDown():
                    track = QColor(174, 174, 178) if light else QColor(99, 99, 102)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(track))
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), h / 2.0, h / 2.0)
            cx = w - 10.0 if checked else 10.0
            p.setBrush(QBrush(knob))
            p.drawEllipse(QPointF(cx, h / 2.0), 7.0, 7.0)
        finally:
            p.end()


API_BASE_PRESETS = (
    "https://api.deepseek.com/v1",
    "https://api.openai.com/v1",
    "https://openrouter.ai/api/v1",
    "https://api.siliconflow.cn/v1",
    "https://api.moonshot.cn/v1",
    "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "https://ark.cn-beijing.volces.com/api/v3",
)

MODEL_PRESETS = (
    "deepseek-v4.1-flash",
    "deepseek-chat",
    "deepseek-reasoner",
    "gpt-4.1",
    "gpt-4o",
    "claude-sonnet-4",
    "qwen-max",
    "glm-4.6",
)


class ControlCenterWindow(QWidget):
    """Magpie-style desktop control panel: neutral palette, top tabs, white list cards."""

    models_loaded = Signal(object)

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._loading = False
        self._tab_idx = 0
        self._model_loaded_for_present = False
        self._key_display = ""
        self._fetching_models = False
        self._last_models_fetch_key: tuple[str, str] | None = None
        self._appearance_order = ["auto", "light", "dark"]
        self.setWindowTitle("DeepDive")
        self.setObjectName("cpRoot")
        self.setMinimumSize(900, 640)
        self.resize(1040, 700)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        topbar = QWidget(self)
        topbar.setObjectName("cpTopBar")
        topbar.setFixedHeight(58)
        th = QHBoxLayout(topbar)
        th.setContentsMargins(78, 0, 22, 0)
        th.setSpacing(8)
        self.brand_icon = QLabel()
        self.brand_icon.setObjectName("cpBrandIcon")
        self.brand_icon.setFixedSize(24, 24)
        self.brand_icon.setAlignment(Qt.AlignCenter)
        th.addWidget(self.brand_icon)
        self.brand_title = QLabel("DeepDive")
        self.brand_title.setObjectName("cpBrandTitle")
        th.addWidget(self.brand_title)
        th.addStretch(1)

        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self._nav_buttons: list[QPushButton] = []
        for idx, label in enumerate(("模型", "通用", "状态")):
            b = QPushButton(label)
            b.setObjectName("cpTopTab")
            b.setCheckable(True)
            b.setFixedHeight(30)
            b.setMinimumWidth(72)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.StrongFocus)
            b.clicked.connect(lambda _c=False, i=idx: self._switch_tab(i))
            tabs.addWidget(b)
            self._nav_buttons.append(b)
        self._nav_buttons[0].setChecked(True)
        th.addLayout(tabs)
        th.addStretch(1)

        self.btn_top_refresh = QPushButton("↻")
        self.btn_top_refresh.setObjectName("cpIconBtn")
        self.btn_top_refresh.setFixedSize(30, 30)
        self.btn_top_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_top_refresh.setFocusPolicy(Qt.StrongFocus)
        self.btn_top_refresh.setToolTip("刷新当前页面")
        self.btn_top_refresh.clicked.connect(self._refresh_current)
        th.addWidget(self.btn_top_refresh)
        self.btn_top_settings = QPushButton("⚙")
        self.btn_top_settings.setObjectName("cpIconBtn")
        self.btn_top_settings.setFixedSize(30, 30)
        self.btn_top_settings.setCursor(Qt.PointingHandCursor)
        self.btn_top_settings.setFocusPolicy(Qt.StrongFocus)
        self.btn_top_settings.setToolTip("打开通用设置")
        self.btn_top_settings.clicked.connect(lambda: self._switch_tab(1))
        th.addWidget(self.btn_top_settings)
        root.addWidget(topbar)

        content = QWidget(self)
        content.setObjectName("cpContent")
        cv = QVBoxLayout(content)
        cv.setContentsMargins(24, 4, 24, 24)
        cv.setSpacing(0)
        self.badge_label = QLabel("")
        self.badge_label.hide()
        self.page_title = QLabel("")
        self.page_title.hide()
        self.page_subtitle = QLabel("")
        self.page_subtitle.hide()
        self.stack = QStackedWidget()
        cv.addWidget(self.stack, 1)
        self._build_model_page()
        self._build_general_page()
        self._build_about_page()
        root.addWidget(content, 1)

        self.models_loaded.connect(self._on_models_loaded)
        self._bind_bridge()
        self._load_settings_values()
        self._apply_theme()
        self._model_loaded_for_present = True
        try:
            self._switch_tab(0)
        finally:
            self._model_loaded_for_present = False
        self.hide()

    # -- small helpers -----------------------------------------------------
    def _mono_brand_pixmap(self, size: int) -> QPixmap:
        base = QPixmap()
        try:
            base.loadFromData(brand.template_png(44), "PNG")
        except Exception:
            return _brand_pixmap(size)
        if _is_light():
            return base.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        out = QPixmap(base.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        try:
            p.drawPixmap(0, 0, base)
            p.setCompositionMode(QPainter.CompositionMode_SourceIn)
            p.fillRect(out.rect(), QColor("#f5f5f7"))
        finally:
            p.end()
        return out.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)

    @staticmethod
    def _field_label(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("cpRowTitle")
        return lab

    @staticmethod
    def _cp_sep() -> QFrame:
        line = QFrame()
        line.setObjectName("cpSep")
        line.setFixedHeight(1)
        return line

    def _combo(self, presets: tuple[str, ...]) -> QComboBox:
        cb = QComboBox()
        cb.setObjectName("cpCombo")
        cb.setEditable(True)
        cb.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        cb.setFixedHeight(30)
        cb.addItems(list(presets))
        cb.setFixedWidth(360)
        return cb

    def _row(self, label: str, widget: QWidget, height: int = 44) -> QWidget:
        row = QFrame()
        row.setObjectName("cpRow")
        row.setFixedHeight(height)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(16, 0, 14, 0)
        rl.setSpacing(8)
        lab = QLabel(label)
        lab.setObjectName("cpRowTitle")
        rl.addWidget(lab)
        rl.addStretch(1)
        rl.addWidget(widget, 0, Qt.AlignVCenter)
        return row

    # -- pages -------------------------------------------------------------
    def _build_model_page(self) -> None:
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(12)

        summary = QHBoxLayout()
        summary.setContentsMargins(2, 0, 2, 0)
        self.model_summary = QLabel("已配置的模型服务")
        self.model_summary.setObjectName("cpSummary")
        self.source_badge = QLabel("")
        self.source_badge.setObjectName("cpSource")
        summary.addWidget(self.model_summary)
        summary.addStretch(1)
        summary.addWidget(self.source_badge)
        pl.addLayout(summary)

        self.provider_card = QFrame()
        self.provider_card.setObjectName("cpCard")
        pcl = QVBoxLayout(self.provider_card)
        pcl.setContentsMargins(0, 0, 0, 0)
        pcl.setSpacing(0)
        prow = QFrame()
        prow.setObjectName("cpProviderRow")
        prow.setFixedHeight(66)
        prl = QHBoxLayout(prow)
        prl.setContentsMargins(16, 0, 14, 0)
        prl.setSpacing(12)
        self.provider_icon = QLabel()
        self.provider_icon.setObjectName("cpProviderIcon")
        self.provider_icon.setFixedSize(32, 32)
        self.provider_icon.setAlignment(Qt.AlignCenter)
        self.provider_icon.setPixmap(_brand_pixmap(22))
        prl.addWidget(self.provider_icon)
        pv = QVBoxLayout()
        pv.setSpacing(1)
        self.provider_name = QLabel("模型服务")
        self.provider_name.setObjectName("cpProviderName")
        self.provider_sub = QLabel("—")
        self.provider_sub.setObjectName("cpProviderSub")
        pv.addWidget(self.provider_name)
        pv.addWidget(self.provider_sub)
        prl.addLayout(pv)
        prl.addStretch(1)
        self.provider_status = QLabel("●")
        self.provider_status.setObjectName("cpGreenDot")
        prl.addWidget(self.provider_status, 0, Qt.AlignVCenter)
        self.provider_key = QLabel("未配置")
        self.provider_key.setObjectName("cpProviderKey")
        prl.addWidget(self.provider_key, 0, Qt.AlignVCenter)
        chev = QLabel("›")
        chev.setObjectName("cpProviderChev")
        prl.addWidget(chev, 0, Qt.AlignVCenter)
        pcl.addWidget(prow)
        pl.addWidget(self.provider_card)

        edit_card = QFrame()
        edit_card.setObjectName("cpCard")
        cl = QVBoxLayout(edit_card)
        cl.setContentsMargins(0, 6, 0, 6)
        cl.setSpacing(0)
        form_w = 438
        self.base_combo = self._combo(API_BASE_PRESETS)
        self.base_combo.setFixedWidth(form_w)
        self.base_edit = self.base_combo.lineEdit()
        self.base_edit.setPlaceholderText("https://api.example.com/v1")
        cl.addWidget(self._row("接口地址", self.base_combo, 46))
        cl.addWidget(self._cp_sep())
        self.model_combo = self._combo(MODEL_PRESETS)
        self.model_edit = self.model_combo.lineEdit()
        self.model_edit.setPlaceholderText("例如 deepseek-v4.1-flash")
        model_wrap = QWidget()
        model_wrap.setFixedWidth(form_w)
        mwl = QHBoxLayout(model_wrap)
        mwl.setContentsMargins(0, 0, 0, 0)
        mwl.setSpacing(6)
        mwl.addWidget(self.model_combo)
        self.btn_fetch_models = QPushButton("获取模型")
        self.btn_fetch_models.setObjectName("cpPill")
        self.btn_fetch_models.setFixedHeight(30)
        self.btn_fetch_models.setFixedWidth(72)
        self.btn_fetch_models.setCursor(Qt.PointingHandCursor)
        self.btn_fetch_models.setFocusPolicy(Qt.StrongFocus)
        self.btn_fetch_models.setToolTip("从当前 API Base 获取可用模型列表")
        self.btn_fetch_models.clicked.connect(self._fetch_models)
        mwl.addWidget(self.btn_fetch_models)
        cl.addWidget(self._row("模型名称", model_wrap, 46))
        cl.addWidget(self._cp_sep())
        key_block = QFrame()
        key_block.setObjectName("cpRow")
        kl = QVBoxLayout(key_block)
        kl.setContentsMargins(16, 8, 14, 8)
        kl.setSpacing(4)
        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        key_row.addWidget(self._field_label("API Key"))
        key_row.addStretch(1)
        self.key_edit = QLineEdit()
        self.key_edit.setObjectName("cpEdit")
        self.key_edit.setFixedHeight(30)
        self.key_edit.setFixedWidth(form_w - 52 - 8)
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("sk-...")
        self.btn_eye = QPushButton("显示")
        self.btn_eye.setObjectName("cpPill")
        self.btn_eye.setFixedHeight(30)
        self.btn_eye.setFixedWidth(52)
        self.btn_eye.setCursor(Qt.PointingHandCursor)
        self.btn_eye.setFocusPolicy(Qt.StrongFocus)
        self.btn_eye.clicked.connect(self._toggle_key_visibility)
        key_row.addWidget(self.key_edit)
        key_row.addWidget(self.btn_eye)
        kl.addLayout(key_row)
        self.key_hint = QLabel("")
        self.key_hint.setObjectName("cpHint")
        self.key_hint.setAlignment(Qt.AlignRight)
        self.key_hint.setWordWrap(True)
        kl.addWidget(self.key_hint)
        cl.addWidget(key_block)
        pl.addWidget(edit_card)
        pl.addSpacing(2)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.status_label = QLabel("")
        self.status_label.setObjectName("cpStatus")
        self.status_label.setWordWrap(True)
        foot.addWidget(self.status_label, 1)
        self.btn_reload = QPushButton("重新读取")
        self.btn_reload.setObjectName("cpPill")
        self.btn_reload.setFixedHeight(30)
        self.btn_reload.setCursor(Qt.PointingHandCursor)
        self.btn_reload.setFocusPolicy(Qt.StrongFocus)
        self.btn_reload.clicked.connect(self._load_remote)
        self.btn_save = QPushButton("保存并应用")
        self.btn_save.setObjectName("cpPrimary")
        self.btn_save.setFixedHeight(30)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setFocusPolicy(Qt.StrongFocus)
        self.btn_save.clicked.connect(self._save)
        foot.addWidget(self.btn_reload)
        foot.addWidget(self.btn_save)
        pl.addLayout(foot)
        pl.addStretch(1)
        self.stack.addWidget(page)
        try:
            self.base_edit.textChanged.connect(self._update_provider_preview)
            self.model_edit.textChanged.connect(self._update_provider_preview)
            self.base_edit.editingFinished.connect(self._maybe_auto_fetch_models)
            self.key_edit.editingFinished.connect(self._maybe_auto_fetch_models)
        except Exception:
            pass

    def _build_general_page(self) -> None:
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        card = QFrame()
        card.setObjectName("cpCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(0, 6, 0, 6)
        cl.setSpacing(0)
        self.voice = _ToggleSwitch()
        self.memory = _ToggleSwitch()
        self.autostart = _ToggleSwitch()
        self.appearance_btn = QPushButton("跟随系统 ›")
        self.appearance_btn.setObjectName("cpSelect")
        self.appearance_btn.setFixedHeight(28)
        self.appearance_btn.setCursor(Qt.PointingHandCursor)
        self.appearance_btn.setFocusPolicy(Qt.StrongFocus)
        self.appearance_btn.clicked.connect(self._cycle_appearance)
        self.theme_combo = QComboBox()
        self.theme_combo.setObjectName("cpCombo")
        self.theme_combo.setFixedSize(144, 30)
        for key in THEME_ORDER:
            self.theme_combo.addItem(THEME_LABELS[key], key)
        self.theme_combo.setToolTip("选择 DeepDive 的语义配色；亮/暗外观由“外观”单独控制")
        self.theme_combo.activated.connect(self._on_theme_selected)
        self.interaction_mode_combo = QComboBox()
        self.interaction_mode_combo.setObjectName("cpCombo")
        self.interaction_mode_combo.setFixedSize(144, 30)
        for key, label in (("chat", "对话 · 不看屏"), ("view", "看屏 · 不操作"), ("control", "操作 · 看屏并执行")):
            self.interaction_mode_combo.addItem(label, key)
        self.interaction_mode_combo.setToolTip("限制 DeepDive 的能力边界；对话模式不会截屏或读取 AX")
        self.interaction_mode_combo.activated.connect(self._on_interaction_mode_selected)
        self.memory_thumbnails = _ToggleSwitch()
        self.memory_thumbnails.setToolTip("在本地记忆中保存已发送帧的小尺寸缩略图；敏感任务永不保存")
        self.private_apps_edit = QLineEdit()
        self.private_apps_edit.setObjectName("cpEdit")
        self.private_apps_edit.setFixedSize(188, 28)
        self.private_apps_edit.setPlaceholderText("应用名，逗号分隔")
        self.private_apps_edit.setToolTip("额外永不截屏/不读 AX 的应用名，例如：MyBankApp, 私密记事本；内置密码管理器/无痕窗口始终屏蔽")
        self.private_apps_edit.setAccessibleName("额外隐私应用列表")
        self.cursor_speed = QDoubleSpinBox()
        self.cursor_speed.setRange(0.25, 4.0)
        self.cursor_speed.setSingleStep(0.25)
        self.cursor_speed.setDecimals(2)
        self.cursor_speed.setSuffix(" ×")
        self.click_animate = _ToggleSwitch()
        self.click_hover = QSpinBox()
        self.click_hover.setRange(0, 500)
        self.click_hover.setSingleStep(5)
        self.click_hover.setSuffix(" ms")
        self.stream_enabled = _ToggleSwitch()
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
        self.show_status = _ToggleSwitch()
        self.show_control_bar = _ToggleSwitch()
        for w in (self.cursor_speed, self.click_hover, self.stream_interval, self.image_width, self.jpeg_quality):
            w.setFixedHeight(28)
            w.setFixedWidth(112)
        rows = (
            ("语音朗读回复", self.voice),
            ("外观", self.appearance_btn),
            ("主题配色", self.theme_combo),
            ("交互模式", self.interaction_mode_combo),
            ("情景记忆", self.memory),
            ("记忆截图缩略图", self.memory_thumbnails),
            ("额外隐私应用", self.private_apps_edit),
            ("登录时自动启动", self.autostart),
            ("鼠标速度", self.cursor_speed),
            ("点击前光标滑行", self.click_animate),
            ("点击悬停", self.click_hover),
            ("连续屏幕流缓存", self.stream_enabled),
            ("屏幕流间隔", self.stream_interval),
            ("截图最大宽度", self.image_width),
            ("JPEG 质量", self.jpeg_quality),
            ("底部 Dock 显示状态", self.show_status),
            ("显示底部 Dock", self.show_control_bar),
        )
        for i, (label, widget) in enumerate(rows):
            cl.addWidget(self._row(label, widget, 40))
            if i < len(rows) - 1:
                cl.addWidget(self._cp_sep())
        scroll = QScrollArea()
        scroll.setObjectName("cpScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(card)
        pl.addWidget(scroll, 1)
        self.stack.addWidget(page)

    def _build_about_page(self) -> None:
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        card = QFrame()
        card.setObjectName("cpCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(0, 6, 0, 6)
        cl.setSpacing(0)
        self._about_labels: dict[str, QLabel] = {}
        items = (
            ("version", "版本"),
            ("gateway", "本地网关"),
            ("model", "当前模型"),
            ("base", "API Base"),
            ("perm", "系统权限"),
        )
        for i, (key, label) in enumerate(items):
            row = QFrame()
            row.setObjectName("cpRow")
            row.setFixedHeight(44)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(16, 0, 14, 0)
            k = QLabel(label)
            k.setObjectName("cpRowTitle")
            v = QLabel("—")
            v.setObjectName("cpRowValue")
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            v.setWordWrap(True)
            rl.addWidget(k)
            rl.addStretch(1)
            rl.addWidget(v)
            self._about_labels[key] = v
            cl.addWidget(row)
            if i < len(items) - 1:
                cl.addWidget(self._cp_sep())
        pl.addWidget(card)
        pl.addSpacing(10)
        privacy_card = QFrame()
        privacy_card.setObjectName("cpCard")
        pvl = QVBoxLayout(privacy_card)
        pvl.setContentsMargins(16, 12, 14, 12)
        pvl.setSpacing(6)
        pv_title = QLabel("本地隐私数据")
        pv_title.setObjectName("cpRowTitle")
        pvl.addWidget(pv_title)
        self.privacy_wipe_hint = QLabel("清除本地记忆、缩略图、遥测与声纹。不会删除 Keychain 中的模型凭据或模型配置。")
        self.privacy_wipe_hint.setObjectName("cpHint")
        self.privacy_wipe_hint.setWordWrap(True)
        pvl.addWidget(self.privacy_wipe_hint)
        self.btn_wipe_local = QPushButton("清除全部本地数据…")
        self.btn_wipe_local.setObjectName("cpDanger")
        self.btn_wipe_local.setFixedHeight(30)
        self.btn_wipe_local.setCursor(Qt.PointingHandCursor)
        self.btn_wipe_local.setFocusPolicy(Qt.StrongFocus)
        self.btn_wipe_local.setAccessibleName("清除全部本地隐私数据")
        self._wipe_armed = False
        self.btn_wipe_local.clicked.connect(self._on_wipe_local_clicked)
        pvl.addWidget(self.btn_wipe_local, 0, Qt.AlignLeft)
        pl.addWidget(privacy_card)
        pl.addStretch(1)
        self.stack.addWidget(page)

    def _on_wipe_local_clicked(self) -> None:
        if not getattr(self, "_wipe_armed", False):
            self._wipe_armed = True
            self.btn_wipe_local.setText("再次点击确认清除")
            self.privacy_wipe_hint.setText("再次点击将立即删除本地记忆、缩略图、遥测与声纹。模型凭据和配置不受影响。")
            QTimer.singleShot(4500, self._disarm_wipe_local)
            return
        self._disarm_wipe_local()
        self.bridge.local_data_wipe_requested.emit()

    def _disarm_wipe_local(self) -> None:
        self._wipe_armed = False
        if hasattr(self, "btn_wipe_local"):
            self.btn_wipe_local.setText("清除全部本地数据…")
        if hasattr(self, "privacy_wipe_hint"):
            self.privacy_wipe_hint.setText("清除本地记忆、缩略图、遥测与声纹。不会删除 Keychain 中的模型凭据或模型配置。")

    # -- wiring ------------------------------------------------------------
    def _bind_bridge(self) -> None:
        b = self.bridge
        if hasattr(b, "model_config_requested"):
            b.model_config_requested.connect(self.show_config)
        if hasattr(b, "settings_requested"):
            b.settings_requested.connect(self.show_settings)
        if hasattr(b, "theme_changed"):
            b.theme_changed.connect(self._on_theme)
        if hasattr(b, "voice_reply_changed"):
            b.voice_reply_changed.connect(self._sync_voice_reply)
        for w in (self.voice, self.memory, self.memory_thumbnails, self.autostart, self.click_animate, self.stream_enabled, self.show_status, self.show_control_bar):
            w.toggled.connect(self._on_settings_changed)
        for w in (self.cursor_speed, self.click_hover, self.stream_interval, self.image_width, self.jpeg_quality):
            w.valueChanged.connect(self._on_settings_changed)
        self.private_apps_edit.editingFinished.connect(self._on_settings_changed)
        self.autostart.toggled.connect(self._on_autostart_toggled)

    def _switch_tab(self, idx: int) -> None:
        idx = max(0, min(int(idx), self.stack.count() - 1))
        self._tab_idx = idx
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self._nav_buttons):
            b.setChecked(i == idx)
        if idx == 0 and not getattr(self, "_model_loaded_for_present", False):
            self._load_remote()
        elif idx == 1:
            self._load_settings_values()
        elif idx == 2:
            self._refresh_about()

    def _refresh_current(self) -> None:
        if self._tab_idx == 0:
            self._load_remote()
        elif self._tab_idx == 1:
            self._load_settings_values()
        else:
            self._refresh_about()

    def _toggle_key_visibility(self) -> None:
        if self.key_edit.echoMode() == QLineEdit.EchoMode.Password:
            self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self.btn_eye.setText("隐藏")
        else:
            self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.btn_eye.setText("显示")

    def _maybe_auto_fetch_models(self) -> None:
        if self._loading or self._fetching_models:
            return
        base = self.base_edit.text().strip().rstrip("/")
        if not (base.startswith("http://") or base.startswith("https://")):
            return
        key = self.key_edit.text().strip()
        has_key = bool(key) or bool(getattr(self, "_key_display", ""))
        if not has_key:
            return
        token = (base, key[-4:] if key else "saved")
        if self._last_models_fetch_key == token:
            return
        self._fetch_models()

    def _fetch_models(self) -> None:
        if self._fetching_models:
            return
        base = self.base_edit.text().strip().rstrip("/")
        if not base:
            self._status("请先填写 API Base URL", "err")
            self.base_combo.setFocus()
            return
        if not (base.startswith("http://") or base.startswith("https://")):
            self._status("API Base URL 需以 http:// 或 https:// 开头", "err")
            self.base_combo.setFocus()
            return
        key = self.key_edit.text().strip()
        if not key and not getattr(self, "_key_display", ""):
            self._status("请先填写 API Key", "err")
            self.key_edit.setFocus()
            return
        payload: dict[str, Any] = {"api_base": base}
        if key:
            payload["api_key"] = key
        self._fetching_models = True
        self.btn_fetch_models.setEnabled(False)
        self.btn_fetch_models.setText("获取中…")
        self._status("正在从模型服务获取模型列表…", "")

        def _worker() -> None:
            result: dict[str, Any]
            try:
                r = httpx.post(self._url("/api/models"), json=payload, headers=self._headers(), timeout=18.0)
                if r.status_code != 200:
                    try:
                        detail = str(r.json().get("detail") or "")
                    except Exception:
                        detail = r.text[:160]
                    result = {"ok": False, "error": detail or f"获取失败（HTTP {r.status_code}）"}
                else:
                    data = r.json() or {}
                    result = {
                        "ok": True,
                        "models": [str(x) for x in (data.get("models") or []) if str(x).strip()],
                        "base": base,
                        "key_tail": key[-4:] if key else "saved",
                    }
            except Exception as e:
                result = {"ok": False, "error": f"获取失败：无法连接本地网关（{type(e).__name__}）"}
            try:
                self.models_loaded.emit(result)
            except Exception:
                pass

        import threading

        threading.Thread(target=_worker, name="dd-models", daemon=True).start()

    def _on_models_loaded(self, data: Any) -> None:
        d = dict(data or {})
        self._fetching_models = False
        try:
            self.btn_fetch_models.setEnabled(True)
            self.btn_fetch_models.setText("获取模型")
        except Exception:
            pass
        if not d.get("ok"):
            self._status(str(d.get("error") or "获取模型失败"), "err")
            return
        models = [str(x).strip() for x in (d.get("models") or []) if str(x).strip()]
        self._last_models_fetch_key = (str(d.get("base") or ""), str(d.get("key_tail") or ""))
        if not models:
            self._status("模型服务返回了空列表，请检查接口地址或权限", "err")
            return
        current = self.model_edit.text().strip()
        self.model_combo.blockSignals(True)
        try:
            self.model_combo.clear()
            self.model_combo.addItems(models)
            if current and current in models:
                self.model_combo.setCurrentText(current)
            elif current:
                self.model_combo.setCurrentText(current)
            else:
                self.model_combo.setCurrentText(models[0])
        finally:
            self.model_combo.blockSignals(False)
        self._update_provider_preview()
        self._status(f"已获取 {len(models)} 个模型", "ok")

    # -- native chrome / theme --------------------------------------------
    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        try:
            if QApplication.platformName() == "cocoa":
                import objc
                from ctypes import c_void_p

                view = objc.objc_object(c_void_p=c_void_p(int(self.winId())))
                win = view.window() if view is not None else None
                if win is not None:
                    try:
                        win.setStyleMask_(int(win.styleMask()) | 32768)  # FullSizeContentView
                    except Exception:
                        pass
                    try:
                        win.setTitlebarAppearsTransparent_(True)
                        win.setTitleVisibility_(1)  # hidden
                        win.setMovableByWindowBackground_(True)
                    except Exception:
                        pass
        except Exception:
            pass

    def _on_theme(self, *_args: Any) -> None:
        self._apply_theme()
        self._refresh_appearance_text()
        for w in self.findChildren(QWidget):
            try:
                w.update()
            except Exception:
                pass

    def _apply_theme(self) -> None:
        try:
            self.brand_icon.setPixmap(self._mono_brand_pixmap(22))
        except Exception:
            pass
        if _is_light():
            self.setStyleSheet(
                "QWidget { font-family: \".AppleSystemUIFont\", \"PingFang SC\"; font-size: 12px; color: #1d1d1f; }"
                "QWidget#cpRoot, QWidget#cpContent, QWidget#cpTopBar { background: #f5f5f7; }"
                "QLabel#cpBrandIcon { background: transparent; }"
                "QLabel#cpBrandTitle { font-size: 14px; font-weight: 600; color: #1d1d1f; background: transparent; }"
                "QPushButton#cpTopTab { background: transparent; border: none; border-radius: 9px; padding: 4px 15px; font-size: 12px; font-weight: 500; color: #86868b; }"
                "QPushButton#cpTopTab:hover { color: #1d1d1f; background: rgba(0,0,0,10); }"
"QPushButton#cpTopTab:pressed { background: rgba(0,0,0,22); color: #1d1d1f; }"
                "QPushButton#cpTopTab:checked { background: #ffffff; color: #1d1d1f; border: 1px solid #e3e3e8; font-weight: 600; }"
                "QPushButton#cpIconBtn { background: transparent; border: none; border-radius: 8px; color: #86868b; font-size: 14px; }"
                "QPushButton#cpIconBtn:hover { background: rgba(0,0,0,14); color: #1d1d1f; }"
"QPushButton#cpIconBtn:pressed { background: rgba(0,0,0,26); color: #1d1d1f; }"
                "QLabel#cpSummary { font-size: 11px; color: #86868b; background: transparent; }"
                "QLabel#cpSource { font-size: 10px; color: #86868b; background: transparent; }"
                "QFrame#cpCard { background: #ffffff; border: 1px solid #e5e5ea; border-radius: 12px; }"
                "QFrame#cpProviderRow, QFrame#cpRow { background: transparent; border: none; }"
                "QFrame#cpSep { background: #ececf1; border: none; }"
                "QLabel#cpProviderIcon { background: #f5f5f7; border: 1px solid #ececf1; border-radius: 9px; }"
                "QLabel#cpProviderName { font-size: 13px; font-weight: 600; color: #1d1d1f; background: transparent; }"
                "QLabel#cpProviderSub { font-size: 11px; color: #86868b; background: transparent; }"
                "QLabel#cpProviderKey { font-size: 11px; color: #86868b; background: transparent; }"
                "QLabel#cpProviderChev { font-size: 14px; color: #a1a1a6; background: transparent; }"
                "QLabel#cpGreenDot { font-size: 10px; color: #34c759; background: transparent; }"
                "QLabel#cpRowTitle { font-size: 12px; color: #1d1d1f; background: transparent; }"
                "QLabel#cpRowValue { font-size: 12px; color: #86868b; background: transparent; }"
                "QLabel#cpHint { font-size: 10px; color: #86868b; background: transparent; }"
                "QLabel#cpStatus { font-size: 11px; background: transparent; }"
                "QComboBox#cpCombo { background: #ffffff; border: 1px solid #e2e2e7; border-radius: 9px; padding: 3px 28px 3px 10px; font-size: 12px; color: #1d1d1f; }"
                "QComboBox#cpCombo:hover { border-color: #c9c9ce; }"
                "QComboBox#cpCombo:focus { border-color: #8e8e93; }"
                "QComboBox#cpCombo::drop-down { border: none; width: 26px; }"
                "QComboBox#cpCombo::down-arrow { image: url(__ARROW__); width: 12px; height: 12px; }"
                "QComboBox#cpCombo QLineEdit { background: transparent; border: none; padding: 0; color: #1d1d1f; }"
                "QComboBox QAbstractItemView { background: #ffffff; color: #1d1d1f; border: 1px solid #dcdce1; selection-background-color: #f0f0f2; selection-color: #1d1d1f; outline: none; }"
                "QLineEdit#cpEdit { background: #ffffff; border: 1px solid #e2e2e7; border-radius: 9px; padding: 0 10px; font-size: 12px; color: #1d1d1f; selection-background-color: #d1d1d6; }"
                "QLineEdit#cpEdit:focus { border-color: #8e8e93; }"
                "QPushButton#cpPill { background: #ffffff; border: 1px solid #e2e2e7; border-radius: 8px; padding: 4px 12px; font-size: 11px; color: #1d1d1f; }"
                "QPushButton#cpPill:hover { background: #f5f5f7; }"
"QPushButton#cpPill:pressed { background: #e8e8ed; }"
                "QPushButton#cpPrimary { background: #1d1d1f; border: none; border-radius: 8px; padding: 4px 16px; font-size: 11px; font-weight: 600; color: #ffffff; }"
                "QPushButton#cpPrimary:hover { background: #3a3a3c; }"
"QPushButton#cpPrimary:pressed { background: #48484a; }"
                "QPushButton#cpSelect { background: #ffffff; border: 1px solid #e2e2e7; border-radius: 9px; padding: 2px 10px; font-size: 11px; color: #1d1d1f; }"
                "QPushButton#cpSelect:hover { background: #f5f5f7; border-color: #c9c9ce; }"
"QPushButton#cpSelect:pressed { background: #e8e8ed; border-color: #b8b8bd; }"
                "QSpinBox, QDoubleSpinBox { background: #ffffff; border: 1px solid #e2e2e7; border-radius: 8px; padding: 2px 6px; font-size: 11px; color: #1d1d1f; }"
            )
        else:
            self.setStyleSheet(
                "QWidget { font-family: \".AppleSystemUIFont\", \"PingFang SC\"; font-size: 12px; color: #f5f5f7; }"
                "QWidget#cpRoot, QWidget#cpContent, QWidget#cpTopBar { background: #1c1c1e; }"
                "QLabel#cpBrandIcon { background: transparent; }"
                "QLabel#cpBrandTitle { font-size: 14px; font-weight: 600; color: #f5f5f7; background: transparent; }"
                "QPushButton#cpTopTab { background: transparent; border: none; border-radius: 9px; padding: 4px 15px; font-size: 12px; font-weight: 500; color: #98989d; }"
                "QPushButton#cpTopTab:hover { color: #f5f5f7; background: rgba(255,255,255,14); }"
"QPushButton#cpTopTab:pressed { background: rgba(255,255,255,28); color: #ffffff; }"
                "QPushButton#cpTopTab:checked { background: #3a3a3c; color: #ffffff; border: 1px solid #48484a; font-weight: 600; }"
                "QPushButton#cpIconBtn { background: transparent; border: none; border-radius: 8px; color: #98989d; font-size: 14px; }"
                "QPushButton#cpIconBtn:hover { background: rgba(255,255,255,18); color: #ffffff; }"
"QPushButton#cpIconBtn:pressed { background: rgba(255,255,255,32); color: #ffffff; }"
                "QLabel#cpSummary { font-size: 11px; color: #98989d; background: transparent; }"
                "QLabel#cpSource { font-size: 10px; color: #98989d; background: transparent; }"
                "QFrame#cpCard { background: #2c2c2e; border: 1px solid #3a3a3c; border-radius: 12px; }"
                "QFrame#cpProviderRow, QFrame#cpRow { background: transparent; border: none; }"
                "QFrame#cpSep { background: #38383a; border: none; }"
                "QLabel#cpProviderIcon { background: #3a3a3c; border: 1px solid #48484a; border-radius: 9px; }"
                "QLabel#cpProviderName { font-size: 13px; font-weight: 600; color: #f5f5f7; background: transparent; }"
                "QLabel#cpProviderSub { font-size: 11px; color: #98989d; background: transparent; }"
                "QLabel#cpProviderKey { font-size: 11px; color: #98989d; background: transparent; }"
                "QLabel#cpProviderChev { font-size: 14px; color: #6e6e73; background: transparent; }"
                "QLabel#cpGreenDot { font-size: 10px; color: #30d158; background: transparent; }"
                "QLabel#cpRowTitle { font-size: 12px; color: #f5f5f7; background: transparent; }"
                "QLabel#cpRowValue { font-size: 12px; color: #98989d; background: transparent; }"
                "QLabel#cpHint { font-size: 10px; color: #98989d; background: transparent; }"
                "QLabel#cpStatus { font-size: 11px; background: transparent; }"
                "QComboBox#cpCombo { background: #3a3a3c; border: 1px solid #48484a; border-radius: 9px; padding: 3px 28px 3px 10px; font-size: 12px; color: #f5f5f7; }"
                "QComboBox#cpCombo:hover { border-color: #636366; }"
                "QComboBox#cpCombo:focus { border-color: #98989d; }"
                "QComboBox#cpCombo::drop-down { border: none; width: 26px; }"
                "QComboBox#cpCombo::down-arrow { image: url(__ARROW__); width: 12px; height: 12px; }"
                "QComboBox#cpCombo QLineEdit { background: transparent; border: none; padding: 0; color: #f5f5f7; }"
                "QComboBox QAbstractItemView { background: #3a3a3c; color: #f5f5f7; border: 1px solid #48484a; selection-background-color: #48484a; selection-color: #ffffff; outline: none; }"
                "QLineEdit#cpEdit { background: #3a3a3c; border: 1px solid #48484a; border-radius: 9px; padding: 0 10px; font-size: 12px; color: #f5f5f7; selection-background-color: #636366; }"
                "QLineEdit#cpEdit:focus { border-color: #98989d; }"
                "QPushButton#cpPill { background: #3a3a3c; border: 1px solid #48484a; border-radius: 8px; padding: 4px 12px; font-size: 11px; color: #f5f5f7; }"
                "QPushButton#cpPill:hover { background: #48484a; }"
"QPushButton#cpPill:pressed { background: #555557; }"
                "QPushButton#cpPrimary { background: #f5f5f7; border: none; border-radius: 8px; padding: 4px 16px; font-size: 11px; font-weight: 600; color: #1d1d1f; }"
                "QPushButton#cpPrimary:hover { background: #ffffff; }"
"QPushButton#cpPrimary:pressed { background: #d1d1d6; }"
                "QPushButton#cpSelect { background: #3a3a3c; border: 1px solid #48484a; border-radius: 9px; padding: 2px 10px; font-size: 11px; color: #f5f5f7; }"
                "QPushButton#cpSelect:hover { background: #48484a; border-color: #636366; }"
"QPushButton#cpSelect:pressed { background: #555557; border-color: #6e6e73; }"
                "QSpinBox, QDoubleSpinBox { background: #3a3a3c; border: 1px solid #48484a; border-radius: 8px; padding: 2px 6px; font-size: 11px; color: #f5f5f7; }"
            )
        # arrow url differs by theme
        arrow = (brand.ASSETS_DIR / ("chevron-down-light.png" if _is_light() else "chevron-down-dark.png")).as_posix()
        self.setStyleSheet(self.styleSheet().replace("__ARROW__", arrow))
        accent = _accent()
        contrast = "#1d1d1f" if accent.lightness() > 165 else "#ffffff"
        self.setStyleSheet(
            self.styleSheet()
            + " QScrollArea#cpScroll { background: transparent; border: none; }"
            + f" QPushButton#cpPrimary {{ background: {accent.name()}; color: {contrast}; }}"
            + f" QPushButton#cpPrimary:hover, QPushButton#cpPrimary:pressed {{ background: {_accent(hover=True).name()}; color: {contrast}; }}"
            + " QPushButton#cpDanger { background: rgba(255,69,58,18); border: 1px solid rgba(255,69,58,58); border-radius: 8px; padding: 4px 12px; font-size: 11px; color: #ff453a; }"
            + " QPushButton#cpDanger:hover { background: rgba(255,69,58,34); }"
            + " QPushButton#cpDanger:pressed { background: rgba(255,69,58,52); }"
            + f" QComboBox#cpCombo:focus, QLineEdit#cpEdit:focus, QPushButton#cpDanger:focus {{ border-color: {accent.name()}; }}"
            + f" QPushButton#cpPill:focus, QPushButton#cpSelect:focus, QPushButton#cpTopTab:focus, QPushButton#cpIconBtn:focus {{ border: 2px solid {accent.name()}; }}"
        )

    # -- model config ------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if CONFIG.gateway_token:
            h["X-DeepDive-Token"] = CONFIG.gateway_token
        return h

    def _url(self, path: str) -> str:
        return CONFIG.gateway_url.rstrip("/") + path

    def _status(self, text: str, kind: str = "") -> None:
        self.status_label.setText(text)
        color = "#34c759" if kind == "ok" else ("#ff453a" if kind == "err" else "#86868b")
        self.status_label.setStyleSheet(f"color: {color}; font-size: 11px;")

    @staticmethod
    def _provider_title(api_base: str) -> str:
        host = str(api_base or "").replace("https://", "").replace("http://", "").split("/")[0].lower()
        names = {
            "api.deepseek.com": "DeepSeek",
            "api.openai.com": "OpenAI",
            "openrouter.ai": "OpenRouter",
            "api.siliconflow.cn": "SiliconFlow",
            "api.moonshot.cn": "Moonshot Kimi",
            "dashscope.aliyuncs.com": "阿里云百炼",
            "ark.cn-beijing.volces.com": "火山方舟",
        }
        if host in names:
            return names[host]
        return host or "模型服务"

    def _update_provider_preview(self, *_args: Any) -> None:
        base = ""
        model = ""
        key_hint = ""
        try:
            base = self.base_edit.text().strip()
            model = self.model_edit.text().strip()
            key_hint = self._key_display
        except Exception:
            pass
        host = base.replace("https://", "").replace("http://", "").split("/")[0] if base else "未配置"
        self.provider_name.setText(self._provider_title(base))
        self.provider_sub.setText(f"{host} · {model}" if model else host)
        self.provider_key.setText(key_hint or "未配置")
        self.provider_status.setText("●" if key_hint else "○")
        try:
            self.provider_status.setStyleSheet(
                f"color: {'#34c759' if key_hint else '#a1a1a6'}; font-size: 10px; background: transparent;"
            )
        except Exception:
            pass

    def _load_remote(self) -> None:
        try:
            r = httpx.get(self._url("/api/model"), headers=self._headers(), timeout=2.0)
            if r.status_code != 200:
                self._status("读取当前配置失败", "err")
                return
            data = r.json() or {}
        except Exception:
            self._status("无法连接本地网关，请确认 DeepDive 正在运行", "err")
            return
        self.base_edit.setText(str(data.get("api_base") or ""))
        self.model_edit.setText(str(data.get("model") or ""))
        self.key_edit.clear()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.btn_eye.setText("显示")
        self._key_display = ""
        if data.get("api_key_configured"):
            hint = str(data.get("api_key_hint") or "已配置")
            self.key_edit.setPlaceholderText("已配置，留空保持不变")
            self.key_hint.setText(f"当前 API Key：{hint}（留空保持不变）")
            self._key_display = hint
        else:
            self.key_edit.setPlaceholderText("sk-...")
            self.key_hint.setText("尚未配置 API Key")
            self._key_display = ""
        source = str(data.get("source") or "none")
        self.source_badge.setText({"model.json": "来自 model.json", "env": "来自 .env", "none": "未配置"}.get(source, source))
        self._status("已连接本地网关", "")
        self._update_provider_preview()

    def _save(self) -> None:
        api_base = self.base_edit.text().strip().rstrip("/")
        model = self.model_edit.text().strip()
        api_key = self.key_edit.text().strip()
        if not api_base:
            self._status("API Base URL 不能为空", "err")
            self.base_combo.setFocus()
            return
        if not (api_base.startswith("http://") or api_base.startswith("https://")):
            self._status("API Base URL 需以 http:// 或 https:// 开头", "err")
            self.base_combo.setFocus()
            return
        if not model:
            self._status("模型名称不能为空", "err")
            self.model_combo.setFocus()
            return
        payload: dict[str, Any] = {"api_base": api_base, "model": model}
        if api_key:
            payload["api_key"] = api_key
        try:
            r = httpx.post(self._url("/api/model"), json=payload, headers=self._headers(), timeout=8.0)
            if r.status_code != 200:
                try:
                    detail = str(r.json().get("detail") or "")
                except Exception:
                    detail = r.text[:160]
                self._status(detail or f"保存失败（HTTP {r.status_code}）", "err")
                return
            data = r.json() or {}
        except Exception:
            self._status("保存失败：无法连接本地网关", "err")
            return
        try:
            CONFIG.api_base = str(data.get("api_base") or api_base)
            CONFIG.model = str(data.get("model") or model)
        except Exception:
            pass
        self.base_edit.setText(str(data.get("api_base") or api_base))
        self.model_edit.setText(str(data.get("model") or model))
        self.key_edit.clear()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.btn_eye.setText("显示")
        if data.get("api_key_configured"):
            hint = str(data.get("api_key_hint") or "已配置")
            self.key_edit.setPlaceholderText("已配置，留空保持不变")
            self.key_hint.setText(f"当前 API Key：{hint}（留空保持不变）")
            self._key_display = hint
        source = str(data.get("source") or "")
        if source:
            self.source_badge.setText({"model.json": "来自 model.json", "env": "来自 .env", "none": "未配置"}.get(source, source))
        self._status("已保存并生效", "ok")
        self._update_provider_preview()
        try:
            self.bridge.show_toast("模型配置已保存并生效", 2600)
        except Exception:
            pass

    # -- general settings --------------------------------------------------
    def _load_settings_values(self) -> None:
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
            self.memory_thumbnails.setChecked(bool(getattr(CONFIG, "memory_thumbnails", False)))
            self.private_apps_edit.setText(str(getattr(CONFIG, "private_apps", "") or ""))
            theme_index = self.theme_combo.findData(str(getattr(CONFIG, "theme_name", "graphite")))
            self.theme_combo.setCurrentIndex(max(0, theme_index))
            mode_index = self.interaction_mode_combo.findData(str(getattr(CONFIG, "interaction_mode", "chat")))
            self.interaction_mode_combo.setCurrentIndex(max(0, mode_index))
            self.show_status.setChecked(bool(CONFIG.show_status))
            self.show_control_bar.setChecked(bool(CONFIG.show_control_bar))
            try:
                self.autostart.setChecked(bool(autostart.is_enabled()))
            except Exception:
                self.autostart.setChecked(False)
            self._refresh_appearance_text()
        finally:
            self._loading = False

    def _collect_settings(self) -> dict[str, Any]:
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
            "memory_thumbnails": bool(self.memory_thumbnails.isChecked()),
            "private_apps": str(self.private_apps_edit.text().strip())[:500],
            "show_status": bool(self.show_status.isChecked()),
            "show_control_bar": bool(self.show_control_bar.isChecked()),
        }

    def _on_settings_changed(self, *_args: Any) -> None:
        if self._loading:
            return
        changes = self._collect_settings()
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

    def _sync_voice_reply(self, enabled: bool) -> None:
        self._loading = True
        try:
            self.voice.setChecked(bool(enabled))
        finally:
            self._loading = False

    def _on_theme_selected(self, index: int) -> None:
        key = str(self.theme_combo.itemData(int(index)) or "graphite")
        if key not in THEME_ORDER:
            return
        CONFIG.theme_name = key
        save_prefs({"theme_name": key}, CONFIG.data_dir / "prefs.json")
        self.bridge.theme_changed.emit(_is_light())

    def _on_interaction_mode_selected(self, index: int) -> None:
        mode = str(self.interaction_mode_combo.itemData(int(index)) or "chat")
        if mode not in ("chat", "view", "control"):
            return
        CONFIG.interaction_mode = mode
        save_prefs({"interaction_mode": mode}, CONFIG.data_dir / "prefs.json")
        changes = {"interaction_mode": mode}
        self.bridge.notify_settings_changed(changes)
        labels = {
            "chat": "对话模式：不看屏、不读取 AX、不操作",
            "view": "看屏模式：可以讲解，但不会执行桌面动作",
            "control": "操作模式：明确指令可看屏并执行",
        }
        self.bridge.show_toast(labels[mode] + "（从下一个任务生效）", 3200)

    def _refresh_appearance_text(self) -> None:
        mode = str(getattr(CONFIG, "appearance", "auto") or "auto").lower()
        label = {"auto": "跟随系统", "light": "浅色", "dark": "深色"}.get(mode, "跟随系统")
        if hasattr(self, "appearance_btn"):
            self.appearance_btn.setText(f"{label} ›")

    def _cycle_appearance(self) -> None:
        cur = str(getattr(CONFIG, "appearance", "auto") or "auto").lower()
        order = self._appearance_order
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
        self._refresh_appearance_text()

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        try:
            autostart.set_enabled(bool(checked))
        except Exception:
            pass
        applied = False
        try:
            applied = bool(autostart.is_enabled()) == bool(checked)
        except Exception:
            applied = False
        if not applied:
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

    # -- about -------------------------------------------------------------
    def _refresh_about(self) -> None:
        from .. import __version__

        labels = getattr(self, "_about_labels", {})
        if not labels:
            return
        labels["version"].setText(f"v{__version__}")
        try:
            h = httpx.get(self._url("/api/health"), headers=self._headers(), timeout=1.5)
            if h.status_code == 200:
                data = h.json() or {}
                labels["gateway"].setText("● 已连接")
                labels["model"].setText(str(data.get("model") or "—"))
                labels["base"].setText(str(data.get("api_base") or "—"))
                try:
                    labels["gateway"].setStyleSheet("color: #34c759; font-size: 12px; background: transparent;")
                except Exception:
                    pass
            else:
                labels["gateway"].setText("未连接")
        except Exception:
            labels["gateway"].setText("未连接")
            labels["model"].setText(str(getattr(CONFIG, "model", "—")))
            labels["base"].setText(str(getattr(CONFIG, "api_base", "—")))
        try:
            snap = permissions.snapshot()
            marks = []
            for key, name in (("accessibility", "辅助功能"), ("screen", "屏幕录制"), ("microphone", "麦克风")):
                st = snap.get(key, "unknown")
                marks.append(name + ("✓" if st == "granted" else "✗"))
            labels["perm"].setText(" · ".join(marks))
        except Exception:
            labels["perm"].setText("未知")
        self._load_settings_values()

    # -- public show methods ----------------------------------------------
    def _present(self, tab: int) -> None:
        self._apply_theme()
        try:
            screens = QApplication.screens()
            if screens:
                idx = int(getattr(CONFIG, "display_index", 0) or 0)
                geo = screens[min(max(0, idx), len(screens) - 1)].availableGeometry()
                x = geo.left() + (geo.width() - self.width()) // 2
                y = geo.top() + max(20, (geo.height() - self.height()) // 2 - 16)
                self.move(int(x), int(y))
        except Exception:
            pass
        self._switch_tab(tab)
        self.show()
        self.raise_()
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        self.activateWindow()

    def show_config(self) -> None:
        self._status("", "")
        self.key_edit.clear()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.btn_eye.setText("显示")
        self._loading = True
        try:
            self.base_edit.setText(str(getattr(CONFIG, "api_base", "") or ""))
            self.model_edit.setText(str(getattr(CONFIG, "model", "") or ""))
        finally:
            self._loading = False
        self._load_remote()
        self._model_loaded_for_present = True
        try:
            self._present(0)
        finally:
            self._model_loaded_for_present = False
        self.base_combo.setFocus()

    def show_settings(self) -> None:
        self._load_settings_values()
        self._present(1)

    def show_about(self) -> None:
        self._refresh_about()
        self._present(2)


# Backward-compatible name used by older callers/tests.
ModelConfigWindow = ControlCenterWindow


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
        model_btn = QPushButton("配置模型…")
        model_btn.clicked.connect(self._open_model_config)
        outer.addWidget(model_btn, 0, Qt.AlignLeft)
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

    def _open_model_config(self) -> None:
        self.hide()
        try:
            self.bridge.request_model_config()
        except Exception:
            pass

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
        try:
            autostart.set_enabled(bool(checked))
        except Exception:
            pass
        applied = False
        try:
            applied = bool(autostart.is_enabled()) == bool(checked)
        except Exception:
            applied = False
        if not applied:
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


class _TrendWidget(QWidget):
    """Compact task/upload bars, latency line, or outcome-distribution chart."""

    def __init__(self) -> None:
        super().__init__()
        self._values = [0] * 7
        self._labels = ["", "", "", "", "", "", "今"]
        self._kind = "tasks"
        self.setFixedSize(136, 44)
        self.setAccessibleName("近七日任务趋势")

    def set_data(self, trend: Any, value_key: str = "tasks", kind: str = "bars") -> None:
        vals: list[float] = []
        labels: list[str] = []
        if isinstance(trend, list):
            for item in trend[-7:]:
                if isinstance(item, dict):
                    try:
                        value = float(item.get(value_key) or 0)
                        if value_key == "upload_bytes":
                            value /= 1048576.0
                        vals.append(max(0.0, value))
                    except Exception:
                        vals.append(0.0)
                    labels.append(str(item.get("label") or ""))
        while len(vals) < 7:
            vals.insert(0, 0.0)
            labels.insert(0, "")
        self._values = vals[-7:]
        self._labels = labels[-7:]
        self._kind = str(kind or "bars")
        suffix = {"tasks": "个任务", "upload_bytes": "MB", "plan_ms": "毫秒"}.get(value_key, "")
        self.setToolTip(f"最近 7 天{value_key}：{self._values[-1]:.1f} {suffix}".strip())
        self.update()

    def set_outcomes(self, outcomes: Any) -> None:
        data = dict(outcomes or {})
        self._labels = ["完", "未", "败", "停", "其"]
        keys = ["completed", "unverified", "failed", "cancelled", "other"]
        self._values = [max(0.0, float(data.get(key) or 0)) for key in keys]
        self._kind = "outcomes"
        self.setToolTip("今日结果：完成 / 未验证 / 失败 / 取消 / 其他")
        self.setAccessibleName("今日任务结果分布")
        self.update()

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            light = _is_light()
            w, h = self.width(), self.height()
            maxv = max(self._values) if self._values else 0.0
            plot_top = 2.0
            plot_bottom = h - 12.0
            n = max(1, len(self._values))
            slot = w / float(n)
            accent = _accent()
            soft = _accent(100)
            label_col = QColor(110, 110, 115) if light else QColor(152, 152, 157)
            if self._kind == "latency":
                points: list[QPointF] = []
                for i, value in enumerate(self._values):
                    x = i * slot + slot / 2.0
                    ratio = (value / maxv) if maxv > 0 else 0.0
                    y = plot_bottom - ratio * (plot_bottom - plot_top)
                    points.append(QPointF(x, y))
                path = QPainterPath(points[0])
                for point in points[1:]:
                    path.lineTo(point)
                p.setPen(QPen(accent, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(accent))
                for i, point in enumerate(points):
                    radius = 2.6 if i == len(points) - 1 else 1.8
                    p.drawEllipse(point, radius, radius)
            else:
                bw = max(4.0, min(12.0, slot - 4.0))
                track = QColor(30, 20, 52, 14) if light else QColor(255, 255, 255, 18)
                for i in range(n):
                    x = i * slot + (slot - bw) / 2.0
                    p.setPen(Qt.NoPen)
                    p.setBrush(QBrush(track))
                    p.drawRoundedRect(QRectF(x, plot_top, bw, plot_bottom - plot_top), bw / 2.0, bw / 2.0)
                    value = self._values[i]
                    if value > 0 and maxv > 0:
                        bh = max(3.0, (value / maxv) * (plot_bottom - plot_top))
                        color = accent if i == n - 1 or self._kind == "outcomes" else soft
                        if self._kind == "outcomes" and i == 1:
                            color = QColor(255, 159, 10)
                        elif self._kind == "outcomes" and i == 2:
                            color = QColor(255, 69, 58)
                        p.setBrush(QBrush(color))
                        p.drawRoundedRect(QRectF(x, plot_bottom - bh, bw, bh), bw / 2.0, bw / 2.0)
            for i, lab in enumerate(self._labels):
                if lab:
                    p.setFont(_ui_font(8, QFont.Weight.Medium))
                    p.setPen(accent if i == n - 1 and self._kind != "outcomes" else label_col)
                    p.drawText(QRectF(i * slot, plot_bottom + 1.0, slot, 10.0), Qt.AlignHCenter | Qt.AlignVCenter, lab)
        finally:
            p.end()


class _WaveWidget(QWidget):
    """Animated voice activity waveform inside the Hub overview card."""

    def __init__(self) -> None:
        super().__init__()
        self._state = "listening"
        self._timer = QTimer(self)
        self._timer.setInterval(75)
        self._timer.timeout.connect(self.update)
        self.setMinimumHeight(24)
        self.setMaximumHeight(28)

    def set_state(self, state: str) -> None:
        st = str(state or "listening")
        if st != self._state:
            self._state = st
            self.update()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event: Any) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            light = _is_light()
            w, h = self.width(), self.height()
            st = self._state
            color = STATUS_COLORS.get(st, STATUS_COLORS["listening"])
            if st == "sleeping":
                color = QColor(140, 140, 150)
            if light and st not in ("error", "speech"):
                color = _accent() if st in ("listening", "thinking", "executing", "steering") else color
            t = time.monotonic()
            n = 28
            gap = max(2.2, w / (n * 2.5))
            bw = max(2.4, (w - gap * (n - 1)) / n)
            mid = h / 2.0
            for i in range(n):
                pos = i / max(1, n - 1)
                envelope = 0.42 + 0.58 * (math.sin(pos * math.pi) ** 0.6)
                if st == "sleeping":
                    amp = 1.5 + 1.0 * envelope
                elif st == "speech":
                    amp = (h * 0.46) * envelope * (0.32 + 0.68 * abs(math.sin(t * 9.0 + i * 0.62) * math.cos(t * 4.3 + i * 0.21)))
                elif st in ("thinking", "executing", "steering"):
                    amp = (h * 0.40) * envelope * (0.32 + 0.68 * abs(math.sin(t * 4.0 + i * 0.5)))
                else:
                    amp = (h * 0.40) * envelope * (0.28 + 0.72 * abs(math.sin(t * 3.0 + i * 0.55 + math.sin(t * 1.1) * 0.8)))
                bh = max(2.5, amp)
                x = i * (bw + gap)
                y = mid - bh / 2.0
                c = QColor(color)
                c.setAlpha(int(90 + 150 * (0.35 + 0.65 * envelope)) if not light else int(80 + 170 * (0.35 + 0.65 * envelope)))
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(c))
                p.drawRoundedRect(QRectF(x, y, bw, bh), bw / 2.0, bw / 2.0)
        finally:
            p.end()


class _ActionTile(QPushButton):
    """Two-line quick action tile: crisp title + muted keyboard shortcut."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setMinimumHeight(44)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            light = _is_light()
            w, h = self.width(), self.height()
            checked = self.isChecked()
            hover = self.underMouse()
            pressed = self.isDown()
            if pressed:
                if checked:
                    bg = QColor(221, 212, 255) if light else QColor(124, 92, 255, 88)
                    border = QColor(150, 126, 250) if light else QColor(188, 172, 255, 200)
                else:
                    bg = QColor(235, 229, 255) if light else QColor(255, 255, 255, 46)
                    border = QColor(166, 148, 255) if light else QColor(255, 255, 255, 84)
            elif checked:
                bg = QColor(238, 232, 255) if light else QColor(124, 92, 255, 62)
                border = QColor(168, 146, 255) if light else QColor(176, 158, 255, 165)
            elif hover:
                bg = QColor(247, 244, 255) if light else QColor(255, 255, 255, 34)
                border = QColor(198, 184, 255) if light else QColor(255, 255, 255, 60)
            else:
                bg = QColor(255, 255, 255, 232) if light else QColor(255, 255, 255, 22)
                border = QColor(224, 228, 240) if light else QColor(255, 255, 255, 32)
            p.setPen(QPen(border, 1.0))
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 10.0, 10.0)

            lines = str(self.text() or "").split("\n", 1)
            title = lines[0].strip()
            shortcut = lines[1].strip() if len(lines) > 1 else ""
            if checked:
                title_col = QColor(92, 63, 214) if light else QColor(232, 224, 255)
                hint_col = QColor(124, 92, 255) if light else QColor(198, 184, 255)
            else:
                title_col = QColor(28, 30, 38) if light else QColor(243, 244, 248)
                hint_col = QColor(138, 144, 164) if light else QColor(154, 160, 180)

            dy = 1.0 if pressed else 0.0
            if shortcut:
                p.setFont(_ui_font(11, QFont.Weight.DemiBold))
                p.setPen(title_col)
                p.drawText(QRectF(0.0, 5.0 + dy, w, 18.0), Qt.AlignHCenter | Qt.AlignVCenter, title)
                p.setFont(_ui_font(9, QFont.Weight.Medium))
                p.setPen(hint_col)
                p.drawText(QRectF(0.0, 21.0 + dy, w, 15.0), Qt.AlignHCenter | Qt.AlignVCenter, shortcut)
            else:
                p.setFont(_ui_font(11, QFont.Weight.DemiBold))
                p.setPen(title_col)
                p.drawText(QRectF(0.0, 0.0, w, h), Qt.AlignHCenter | Qt.AlignVCenter, title)
            if self.hasFocus():
                p.setPen(QPen(_accent(), 2.0))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(1.5, 1.5, w - 3.0, h - 3.0), 10.0, 10.0)
        finally:
            p.end()


class _ValueRow(QPushButton):
    """Grouped settings row with title, muted value and chevron."""

    def __init__(self, text: str, *, grouped: bool = True) -> None:
        super().__init__(text)
        self._grouped = bool(grouped)
        self.setFixedHeight(34)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            light = _is_light()
            w, h = self.width(), self.height()
            hover = self.underMouse()
            pressed = self.isDown()
            if pressed:
                bg = QColor(30, 20, 52, 22) if light else QColor(255, 255, 255, 34)
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(bg))
                p.drawRoundedRect(QRectF(2.0, 1.5, w - 4.0, h - 3.0), 8.0, 8.0)
            elif hover:
                bg = QColor(30, 20, 52, 9) if light else QColor(255, 255, 255, 16)
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(bg))
                p.drawRoundedRect(QRectF(2.0, 1.5, w - 4.0, h - 3.0), 8.0, 8.0)
            raw = str(self.text() or "")
            if "　" in raw:
                title, rest = raw.split("　", 1)
            else:
                title, rest = raw, ""
            rest = rest.strip()
            if rest.endswith("›"):
                rest = rest[:-1].strip()
            title_col = QColor(28, 30, 38) if light else QColor(230, 232, 239)
            value_col = QColor(122, 129, 150) if light else QColor(154, 160, 180)
            p.setFont(_ui_font(11, QFont.Weight.Medium))
            p.setPen(title_col)
            p.drawText(QRectF(12.0, 0.0, w - 120.0, h), Qt.AlignVCenter | Qt.AlignLeft, title)
            chev_x = w - 22.0
            if rest:
                p.setFont(_ui_font(10, QFont.Weight.Normal))
                p.setPen(value_col)
                p.drawText(QRectF(60.0, 0.0, w - 94.0, h), Qt.AlignVCenter | Qt.AlignRight, rest)
            p.setFont(_ui_font(12, QFont.Weight.Medium))
            p.setPen(value_col)
            p.drawText(QRectF(chev_x, 0.0, 14.0, h), Qt.AlignVCenter | Qt.AlignHCenter, "›")
            if self.hasFocus():
                p.setPen(QPen(_accent(), 2.0))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(2.0, 1.5, w - 4.0, h - 3.0), 8.0, 8.0)
        finally:
            p.end()


class _ListRow(QPushButton):
    """Compact list-style button row with hover highlight and chevron."""

    def __init__(self, text: str, *, danger: bool = False, chevron: bool = True) -> None:
        super().__init__(text)
        self._danger = bool(danger)
        self._chevron = bool(chevron)
        self.setFixedHeight(32)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            light = _is_light()
            w, h = self.width(), self.height()
            hover = self.underMouse()
            pressed = self.isDown()
            if pressed or hover:
                if self._danger:
                    bg = QColor(210, 69, 59, 42 if pressed else 20) if light else QColor(229, 103, 95, 52 if pressed else 30)
                else:
                    bg = QColor(30, 20, 52, 22 if pressed else 9) if light else QColor(255, 255, 255, 34 if pressed else 16)
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(bg))
                p.drawRoundedRect(QRectF(2.0, 1.5, w - 4.0, h - 3.0), 8.0, 8.0)
            if self._danger:
                fg = QColor(210, 69, 59) if light else QColor(240, 107, 99)
            else:
                fg = QColor(43, 47, 60) if light else QColor(226, 228, 236)
            p.setFont(_ui_font(11, QFont.Weight.Medium if self._danger else QFont.Weight.Normal))
            p.setPen(fg)
            p.drawText(QRectF(12.0, 0.0, w - 36.0, h), Qt.AlignVCenter | Qt.AlignLeft, str(self.text() or ""))
            if self._chevron:
                muted = QColor(138, 144, 164) if light else QColor(138, 144, 160)
                p.setFont(_ui_font(12, QFont.Weight.Medium))
                p.setPen(muted)
                p.drawText(QRectF(w - 24.0, 0.0, 14.0, h), Qt.AlignVCenter | Qt.AlignHCenter, "›")
            if self.hasFocus():
                p.setPen(QPen(_accent(), 2.0))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(2.0, 1.5, w - 4.0, h - 3.0), 8.0, 8.0)
        finally:
            p.end()


class _SwitchRow(QPushButton):
    """Checkable settings row with a custom painted iOS-style switch."""

    def __init__(self, label: str, *, grouped: bool = False) -> None:
        super().__init__("")
        self._label = label
        self._hover = False
        self._grouped = bool(grouped)
        self.setCheckable(True)
        self.setFixedHeight(34)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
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
            pressed = self.isDown()
            if self._grouped:
                p.setPen(Qt.NoPen)
                if pressed:
                    bg = QColor(30, 20, 52, 22) if light else QColor(255, 255, 255, 34)
                    p.setBrush(QBrush(bg))
                    p.drawRoundedRect(QRectF(2.0, 1.5, w - 4.0, h - 3.0), 8.0, 8.0)
                elif self._hover:
                    bg = QColor(30, 20, 52, 9) if light else QColor(255, 255, 255, 16)
                    p.setBrush(QBrush(bg))
                    p.drawRoundedRect(QRectF(2.0, 1.5, w - 4.0, h - 3.0), 8.0, 8.0)
            else:
                bg = QColor(242, 244, 249) if light else QColor(255, 255, 255, 10)
                if pressed:
                    bg = QColor(218, 222, 235) if light else QColor(255, 255, 255, 28)
                elif self._hover:
                    bg = QColor(235, 240, 250) if light else QColor(255, 255, 255, 18)
                border = QColor(222, 228, 240) if light else QColor(255, 255, 255, 18)
                p.setPen(QPen(border, 1.0))
                p.setBrush(QBrush(bg))
                p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 10.0, 10.0)
            fg = QColor(28, 30, 38) if light else QColor(223, 226, 234)
            p.setFont(_ui_font(11, QFont.Weight.Medium))
            p.setPen(fg)
            p.drawText(QRectF(12.0, 0.0, w - 62.0, h), Qt.AlignVCenter | Qt.AlignLeft, self._label)
            # switch track
            tw, th = 32.0, 18.0
            tx = w - tw - 12.0
            ty = (h - th) / 2.0
            checked = self.isChecked()
            track = QColor(58, 124, 255) if checked else (QColor(198, 204, 218) if light else QColor(64, 68, 82))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(track))
            p.drawRoundedRect(QRectF(tx, ty, tw, th), th / 2.0, th / 2.0)
            knob_x = tx + tw - 9.0 if checked else tx + 9.0
            p.setBrush(QBrush(QColor(255, 255, 255)))
            p.drawEllipse(QPointF(knob_x, h / 2.0), 7.0, 7.0)
        finally:
            p.end()


class CallWindow(QWidget):
    """Compact call-style voice conversation bubble with DeepDive."""

    WIDTH = 340

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._active = False
        self._muted = False
        self._started_at = 0.0
        self._entries: list[str] = []
        self._drag_pos: QPoint | None = None
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("DeepDive 语音通话")
        self.setFixedWidth(self.WIDTH)
        self._build_ui()
        self._bind_bridge()
        self._apply_theme()
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card = QFrame(self)
        card.setObjectName("callCard")
        root.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(9)
        logo = QLabel()
        logo.setObjectName("callLogo")
        logo.setFixedSize(30, 30)
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(_brand_pixmap(30))
        head.addWidget(logo)
        tv = QVBoxLayout()
        tv.setSpacing(1)
        title = QLabel("DeepDive")
        title.setObjectName("callTitle")
        self.subtitle_label = QLabel("语音通话中")
        self.subtitle_label.setObjectName("callSub")
        tv.addWidget(title)
        tv.addWidget(self.subtitle_label)
        head.addLayout(tv)
        head.addStretch(1)
        self.timer_label = QLabel("00:00")
        self.timer_label.setObjectName("callTimer")
        head.addWidget(self.timer_label, 0, Qt.AlignVCenter)
        self.btn_mute = QPushButton("静音")
        self.btn_mute.setObjectName("callMic")
        self.btn_mute.setFixedHeight(26)
        self.btn_mute.setMinimumWidth(56)
        self.btn_mute.setCursor(Qt.PointingHandCursor)
        self.btn_mute.setFocusPolicy(Qt.StrongFocus)
        head.addWidget(self.btn_mute, 0, Qt.AlignVCenter)
        self.btn_hangup = QPushButton("挂断")
        self.btn_hangup.setObjectName("callEnd")
        self.btn_hangup.setFixedHeight(26)
        self.btn_hangup.setMinimumWidth(52)
        self.btn_hangup.setCursor(Qt.PointingHandCursor)
        self.btn_hangup.setFocusPolicy(Qt.StrongFocus)
        head.addWidget(self.btn_hangup, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        bubble = QFrame()
        bubble.setObjectName("callBubble")
        bl = QVBoxLayout(bubble)
        bl.setContentsMargins(10, 8, 10, 8)
        self.transcript_label = QLabel("正在接通…")
        self.transcript_label.setObjectName("callTranscript")
        self.transcript_label.setWordWrap(True)
        self.transcript_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.transcript_label.setMinimumHeight(48)
        self.transcript_label.setTextFormat(Qt.PlainText)
        bl.addWidget(self.transcript_label)
        lay.addWidget(bubble)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.edit = QLineEdit()
        self.edit.setObjectName("callEdit")
        self.edit.setPlaceholderText("输入消息… 也可以直接说话")
        self.edit.setFixedHeight(30)
        self.edit.setClearButtonEnabled(False)
        row.addWidget(self.edit, 1)
        self.btn_send = QPushButton("发送")
        self.btn_send.setObjectName("callSend")
        self.btn_send.setFixedHeight(30)
        self.btn_send.setCursor(Qt.PointingHandCursor)
        self.btn_send.setFocusPolicy(Qt.StrongFocus)
        row.addWidget(self.btn_send)
        lay.addLayout(row)

    def _bind_bridge(self) -> None:
        b = self.bridge
        b.call_state_changed.connect(self._on_state)
        b.call_transcript.connect(self._on_transcript)
        b.status_changed.connect(self._on_status)
        b.theme_changed.connect(self._on_theme)
        self.btn_mute.clicked.connect(lambda: self.bridge.send_hub_action("call_mute_toggle"))
        self.btn_hangup.clicked.connect(lambda: self.bridge.send_hub_action("call_hangup"))
        self.btn_send.clicked.connect(self._send_text)
        self.edit.returnPressed.connect(self._send_text)

    def _send_text(self) -> None:
        text = self.edit.text().strip()
        if not text:
            return
        self.edit.clear()
        self.bridge.emit_text(text)

    def _on_state(self, data: Any) -> None:
        d = dict(data or {})
        active = bool(d.get("active"))
        muted = bool(d.get("muted"))
        was = self._active
        self._active = active
        self._muted = muted
        if active:
            try:
                self._started_at = float(d.get("started_at") or self._started_at or time.time())
            except Exception:
                self._started_at = self._started_at or time.time()
            if not was:
                self._entries.clear()
                self.transcript_label.setText("正在接通…")
                self.edit.clear()
                self._place()
                self.show()
                self.raise_()
                try:
                    from AppKit import NSApplication

                    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                except Exception:
                    pass
            self.btn_mute.setText("取消静音" if muted else "静音")
            if muted:
                self.subtitle_label.setText("通话已静音")
            self._tick()
        else:
            if was:
                self._timer.stop() if hasattr(self, "_timer") else None
                self.hide()

    def _on_transcript(self, data: Any) -> None:
        d = dict(data or {})
        role = str(d.get("role") or "")
        text = str(d.get("text") or "").strip()
        if not text:
            return
        if len(text) > 180:
            text = text[:177] + "…"
        if role == "user":
            line = f"你：{text}"
        elif role == "assistant":
            line = f"DeepDive：{text}"
        else:
            line = text
        self._entries.append(line)
        self._entries = self._entries[-4:]
        self.transcript_label.setText("\n".join(self._entries))

    def _on_status(self, text: str) -> None:
        if not self._active:
            return
        short = str(text or "").split("(")[0].split("（")[0].strip()
        short = short.replace("DeepDive", "").strip()
        if short.startswith("·"):
            short = short[1:].strip()
        if short:
            self.subtitle_label.setText(short[:24])

    def _on_theme(self, *_args: Any) -> None:
        self._apply_theme()

    def _apply_theme(self) -> None:
        if _is_light():
            self.setStyleSheet(
                "QWidget { font-family: \".AppleSystemUIFont\", \"PingFang SC\"; }"
                "QFrame#callCard { background: qlineargradient(x1:0,y1:0,x2:0.6,y2:1, stop:0 rgba(255,255,255,252), stop:0.55 rgba(250,248,255,246), stop:1 rgba(255,252,255,250)); border: 1px solid rgba(255,255,255,240); border-radius: 18px; }"
                "QLabel#callLogo { background: transparent; }"
                "QLabel#callTitle { font-size: 13px; font-weight: 600; color: #1c1e26; background: transparent; }"
                "QLabel#callSub { font-size: 10px; color: #7a8196; background: transparent; }"
                "QLabel#callTimer { font-size: 10px; color: #7a8196; background: transparent; }"
                "QFrame#callBubble { background: rgba(255,255,255,190); border: 1px solid rgba(255,255,255,230); border-radius: 14px; }"
                "QLabel#callTranscript { font-size: 11px; color: #2b2f3c; background: transparent; }"
                "QLineEdit#callEdit { background: rgba(255,255,255,215); border: 1px solid rgba(30,20,52,18); border-radius: 10px; padding: 0 8px; font-size: 11px; color: #1c1e26; }"
                "QPushButton#callMic { background: rgba(255,255,255,215); border: 1px solid rgba(30,20,52,20); border-radius: 9px; font-size: 10px; font-weight: 500; color: #3a3f4f; padding: 3px 7px; }"
                "QPushButton#callMic:hover { background: #f1edff; border-color: #b6a0ff; }"
                "QPushButton#callMic:pressed { background: #e1d6ff; border-color: #9f86ff; }"
                "QPushButton#callSend { background: #7c5cff; border: none; border-radius: 9px; font-size: 10px; font-weight: 600; color: #ffffff; padding: 3px 9px; }"
                "QPushButton#callSend:hover { background: #6a4ae6; }"
                "QPushButton#callSend:pressed { background: #5b3ed0; }"
                "QPushButton#callEnd { background: #e5484d; border: none; border-radius: 9px; font-size: 10px; font-weight: 600; color: #ffffff; padding: 3px 9px; }"
                "QPushButton#callEnd:hover { background: #cf3d42; }"
                "QPushButton#callEnd:pressed { background: #b62e33; }"
            )
        else:
            self.setStyleSheet(
                "QWidget { font-family: \".AppleSystemUIFont\", \"PingFang SC\"; }"
                "QFrame#callCard { background: qlineargradient(x1:0,y1:0,x2:0.6,y2:1, stop:0 rgba(52,49,70,248), stop:0.55 rgba(30,28,42,242), stop:1 rgba(40,36,56,246)); border: 1px solid rgba(255,255,255,36); border-radius: 18px; }"
                "QLabel#callLogo { background: transparent; }"
                "QLabel#callTitle { font-size: 13px; font-weight: 600; color: #f2f3f7; background: transparent; }"
                "QLabel#callSub { font-size: 10px; color: #9aa0b4; background: transparent; }"
                "QLabel#callTimer { font-size: 10px; color: #9aa0b4; background: transparent; }"
                "QFrame#callBubble { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,26); border-radius: 14px; }"
                "QLabel#callTranscript { font-size: 11px; color: #e6e8ef; background: transparent; }"
                "QLineEdit#callEdit { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,28); border-radius: 10px; padding: 0 8px; font-size: 11px; color: #eef0f5; }"
                "QPushButton#callMic { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,28); border-radius: 9px; font-size: 10px; font-weight: 500; color: #d9dce5; padding: 3px 7px; }"
                "QPushButton#callMic:hover { background: rgba(255,255,255,32); }"
                "QPushButton#callMic:pressed { background: rgba(255,255,255,48); }"
                "QPushButton#callSend { background: #7c5cff; border: none; border-radius: 9px; font-size: 10px; font-weight: 600; color: #ffffff; padding: 3px 9px; }"
                "QPushButton#callSend:hover { background: #8d70ff; }"
                "QPushButton#callSend:pressed { background: #6b4ee0; }"
                "QPushButton#callEnd { background: #e5484d; border: none; border-radius: 9px; font-size: 10px; font-weight: 600; color: #ffffff; padding: 3px 9px; }"
                "QPushButton#callEnd:hover { background: #f05b5f; }"
                "QPushButton#callEnd:pressed { background: #cc3f44; }"
            )

    def _tick(self) -> None:
        if not self._active:
            return
        secs = max(0, int(time.time() - self._started_at)) if self._started_at else 0
        self.timer_label.setText(f"{secs // 60:02d}:{secs % 60:02d}")

    def _place(self) -> None:
        screens = QApplication.screens()
        if not screens:
            return
        try:
            idx = int(getattr(CONFIG, "display_index", 0) or 0)
        except Exception:
            idx = 0
        screen = screens[min(max(0, idx), len(screens) - 1)]
        full = screen.geometry()
        avail = screen.availableGeometry()
        top_inset = max(0, avail.top() - full.top())
        self.adjustSize()
        w, h = self.width(), self.height()
        x = avail.left() + (avail.width() - w) // 2
        x = max(avail.left() + 8, min(avail.right() - w - 8, x))
        y = full.top() + max(top_inset, 24) + 8
        if y + h > avail.bottom() - 4:
            y = max(full.top() + top_inset + 3, avail.bottom() - h - 4)
        self.move(int(x), int(y))

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        _enable_native_shadow(self)
        if not self._timer.isActive():
            self._timer.start()

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)


class DeepDiveHub(QWidget):
    """Magpie-style compact menu-bar hub: tabs + action tiles + switches."""

    WIDTH = 356

    def __init__(self, bridge: OverlayBridge) -> None:
        super().__init__()
        self.bridge = bridge
        self._busy = False
        self._paused = False
        self._pen = False
        self._awake = bool(getattr(CONFIG, "start_awake", False))
        self._status_text = "DeepDive 聆听中" if self._awake else "DeepDive 已休眠 (⌥S 唤醒)"
        self._call_active = False
        self._latest_stats: dict[str, Any] = {}
        self._mini_stat_values: dict[str, QLabel] = {}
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
        btn = _ActionTile(text)
        btn.setObjectName("tile")
        btn.setCheckable(checkable)
        return btn

    @staticmethod
    def _section(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("section")
        return lab

    @staticmethod
    def _sep() -> QFrame:
        line = QFrame()
        line.setObjectName("rowSep")
        line.setFixedHeight(1)
        return line

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card = QFrame(self)
        card.setObjectName("card")
        root.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 11, 12, 9)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        logo = QLabel()
        logo.setObjectName("logo")
        logo.setFixedSize(30, 30)
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(_brand_pixmap(30))
        head.addWidget(logo)
        tv = QVBoxLayout()
        tv.setSpacing(0)
        title = QLabel("DeepDive")
        title.setObjectName("title")
        subtitle = QLabel("看屏 · 对话 · 动手")
        subtitle.setObjectName("subtitle")
        tv.addWidget(title)
        tv.addWidget(subtitle)
        head.addLayout(tv)
        head.addStretch(1)
        self.btn_control = QPushButton("设置")
        self.btn_control.setObjectName("hubPanelBtn")
        self.btn_control.setFixedHeight(24)
        self.btn_control.setCursor(Qt.PointingHandCursor)
        self.btn_control.setFocusPolicy(Qt.StrongFocus)
        self.btn_control.setToolTip("打开 DeepDive 设置 (⌘,)")
        head.addWidget(self.btn_control, 0, Qt.AlignVCenter)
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
        tl.setContentsMargins(2, 2, 2, 2)
        tl.setSpacing(2)
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        self.btn_tab_actions = QPushButton("操作")
        self.btn_tab_memory = QPushButton("记忆")
        self.btn_tab_settings = QPushButton("设置")
        for i, b in enumerate((self.btn_tab_actions, self.btn_tab_memory, self.btn_tab_settings)):
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setFixedHeight(28)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.StrongFocus)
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
        pa.setSpacing(8)
        quick = QHBoxLayout()
        quick.setSpacing(8)
        self.btn_awake = self._tile("聆听中\n⌥S")
        self.btn_pen = self._tile("圈选讲解\n⌥D", checkable=True)
        self.btn_text = self._tile("文字指令\n⌥T")
        for b in (self.btn_awake, self.btn_pen, self.btn_text):
            quick.addWidget(b, 1)
        pa.addLayout(quick)

        self.mode_combo = QComboBox()
        self.mode_combo.setObjectName("hubMode")
        self.mode_combo.setFixedHeight(30)
        for key, label in (("chat", "对话 · 不看屏"), ("view", "看屏 · 不操作"), ("control", "操作 · 看屏并执行")):
            self.mode_combo.addItem(label, key)
        self.mode_combo.setToolTip("明确设置当前能力边界；从下一个任务生效")
        pa.addWidget(self.mode_combo)

        self.btn_call = QPushButton("语音通话 · 和 DeepDive 对话")
        self.btn_call.setObjectName("callBtn")
        self.btn_call.setFixedHeight(34)
        self.btn_call.setCursor(Qt.PointingHandCursor)
        self.btn_call.setFocusPolicy(Qt.StrongFocus)
        pa.addWidget(self.btn_call)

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
            b.setFocusPolicy(Qt.StrongFocus)
            b.setFixedHeight(32)
            gl.addWidget(b, 1)
        pa.addWidget(group)

        insight = QFrame()
        insight.setObjectName("insightCard")
        il = QVBoxLayout(insight)
        il.setContentsMargins(10, 8, 10, 7)
        il.setSpacing(5)
        ihead = QHBoxLayout()
        ihead.setSpacing(4)
        ititle = QLabel("今日概览")
        ititle.setObjectName("insightTitle")
        self.chart_combo = QComboBox()
        self.chart_combo.setObjectName("chartCombo")
        self.chart_combo.setFixedSize(78, 24)
        for key, label in (("tasks", "任务"), ("outcomes", "结果"), ("plan_ms", "延迟"), ("upload_bytes", "流量")):
            self.chart_combo.addItem(label, key)
        self.chart_combo.setToolTip("切换任务趋势、结果分布、规划 p50 延迟与上传流量图")
        self.chart_combo.setAccessibleName("概览图表类型")
        ihead.addWidget(ititle)
        ihead.addStretch(1)
        ihead.addWidget(self.chart_combo)
        il.addLayout(ihead)
        imid = QHBoxLayout()
        imid.setSpacing(8)
        istats = QHBoxLayout()
        istats.setSpacing(12)
        for key, label in (("tasks", "任务"), ("requests", "请求"), ("upload", "上传")):
            col = QVBoxLayout()
            col.setSpacing(0)
            vv = QLabel("0")
            vv.setObjectName("miniStatValue")
            ll = QLabel(label)
            ll.setObjectName("miniStatLabel")
            col.addWidget(vv)
            col.addWidget(ll)
            self._mini_stat_values[key] = vv
            istats.addLayout(col)
        istats.addStretch(1)
        imid.addLayout(istats, 1)
        self._trend = _TrendWidget()
        imid.addWidget(self._trend, 0, Qt.AlignVCenter)
        il.addLayout(imid)
        self._wave = _WaveWidget()
        il.addWidget(self._wave)
        qbar = QHBoxLayout()
        qbar.setContentsMargins(0, 2, 0, 0)
        qbar.setSpacing(6)
        self.btn_quick_sleep = QPushButton("休眠")
        self.btn_quick_pause = QPushButton("暂停")
        self.btn_quick_stop = QPushButton("停止")
        self.btn_quick_end = QPushButton("结束")
        for b in (self.btn_quick_sleep, self.btn_quick_pause, self.btn_quick_stop, self.btn_quick_end):
            b.setObjectName("quickBtn")
            b.setFixedHeight(24)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.StrongFocus)
            qbar.addWidget(b, 1)
        self.btn_quick_stop.setObjectName("quickDanger")
        self.btn_quick_end.setObjectName("quickDanger")
        self.btn_quick_sleep.setToolTip("休眠 / 唤醒 (⌥S)")
        self.btn_quick_pause.setToolTip("暂停 / 继续当前任务")
        self.btn_quick_stop.setToolTip("停止当前任务并清除 (Esc)")
        self.btn_quick_end.setToolTip("结束会话并休眠")
        il.addLayout(qbar)
        pa.addWidget(insight)

        activity_card = QFrame()
        activity_card.setObjectName("listCard")
        al = QVBoxLayout(activity_card)
        al.setContentsMargins(10, 7, 10, 7)
        al.setSpacing(4)
        ahead = QHBoxLayout()
        atitle = QLabel("任务时间线")
        atitle.setObjectName("insightTitle")
        self.activity_mode_hint = QLabel("")
        self.activity_mode_hint.setObjectName("insightHint")
        ahead.addWidget(atitle)
        ahead.addStretch(1)
        ahead.addWidget(self.activity_mode_hint)
        al.addLayout(ahead)
        self.activity_label = QLabel("尚无任务活动")
        self.activity_label.setObjectName("agentActivity")
        self.activity_label.setWordWrap(True)
        self.activity_label.setTextFormat(Qt.RichText)
        self.activity_label.setAccessibleName("最近任务时间线")
        al.addWidget(self.activity_label)
        self.btn_activity_allow = QPushButton("允许本次操作")
        self.btn_activity_allow.setObjectName("quickBtn")
        self.btn_activity_allow.setFixedHeight(26)
        self.btn_activity_allow.setCursor(Qt.PointingHandCursor)
        self.btn_activity_allow.setFocusPolicy(Qt.StrongFocus)
        self.btn_activity_allow.setAccessibleName("仅允许本次被拦截的桌面请求")
        self.btn_activity_allow.setToolTip("仅授权当前被拦截的请求一次，不改变默认隐私模式")
        self.btn_activity_allow.hide()
        self.btn_activity_retry = QPushButton("重试最近任务")
        self.btn_activity_retry.setObjectName("quickBtn")
        self.btn_activity_retry.setFixedHeight(26)
        self.btn_activity_retry.setCursor(Qt.PointingHandCursor)
        self.btn_activity_retry.setFocusPolicy(Qt.StrongFocus)
        self.btn_activity_retry.setAccessibleName("重试最近一次未完成的任务")
        self.btn_activity_retry.hide()
        self.btn_activity_copy = QPushButton("复制错误")
        self.btn_activity_copy.setObjectName("quickBtn")
        self.btn_activity_copy.setFixedHeight(26)
        self.btn_activity_copy.setCursor(Qt.PointingHandCursor)
        self.btn_activity_copy.setFocusPolicy(Qt.StrongFocus)
        self.btn_activity_copy.setAccessibleName("复制最近一次任务的脱敏错误信息")
        self.btn_activity_copy.hide()
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 2, 0, 0)
        action_row.setSpacing(6)
        action_row.addWidget(self.btn_activity_allow)
        action_row.addWidget(self.btn_activity_retry)
        action_row.addWidget(self.btn_activity_copy)
        action_row.addStretch(1)
        al.addLayout(action_row)
        self._last_activity_error_text = ""
        pa.addWidget(activity_card)
        pa.addStretch(1)
        self.stack.addWidget(page_actions)

        # -- page 1: memory -------------------------------------------------
        page_mem = QWidget()
        pm = QVBoxLayout(page_mem)
        pm.setContentsMargins(0, 0, 0, 0)
        pm.setSpacing(1)
        stats_row = QHBoxLayout()
        stats_row.setSpacing(6)
        self._stat_values: dict[str, QLabel] = {}
        for key, label in (("tasks", "今日任务"), ("requests", "模型请求"), ("upload", "上传")):
            card = QFrame()
            card.setObjectName("statCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(9, 7, 9, 7)
            cl.setSpacing(1)
            ll = QLabel(label)
            ll.setObjectName("statLabel")
            vv = QLabel("0")
            vv.setObjectName("statValue")
            cl.addWidget(ll)
            cl.addWidget(vv)
            self._stat_values[key] = vv
            stats_row.addWidget(card, 1)
        pm.addLayout(stats_row)
        self.mem_note = QLabel("")
        self.mem_note.setObjectName("note")
        self.mem_note.setWordWrap(True)
        pm.addWidget(self.mem_note)
        self.memory_scroll = QScrollArea()
        self.memory_scroll.setObjectName("memoryScroll")
        self.memory_scroll.setWidgetResizable(True)
        self.memory_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.memory_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.memory_scroll.setFixedHeight(154)
        self.memory_list_widget = QWidget()
        self._memory_rows_layout = QVBoxLayout(self.memory_list_widget)
        self._memory_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._memory_rows_layout.setSpacing(5)
        self._memory_rows_layout.addStretch(1)
        self.memory_scroll.setWidget(self.memory_list_widget)
        pm.addWidget(self.memory_scroll)
        self.btn_mem_show = _ListRow("查看近期记忆")
        self.btn_mem_search = _ListRow("查找记忆…")
        self.btn_usage = _ListRow("今日用量")
        self.btn_mem_clear = _ListRow("清除记忆与上下文", chevron=False)
        mem_card = QFrame()
        mem_card.setObjectName("listCard")
        ml = QVBoxLayout(mem_card)
        ml.setContentsMargins(4, 4, 4, 4)
        ml.setSpacing(0)
        mem_buttons = (self.btn_mem_show, self.btn_mem_search, self.btn_usage, self.btn_mem_clear)
        for i, b in enumerate(mem_buttons):
            b.setObjectName("row")
            ml.addWidget(b)
            if i < len(mem_buttons) - 1:
                ml.addWidget(self._sep())
        pm.addWidget(mem_card)
        pm.addStretch(1)
        self.stack.addWidget(page_mem)

        # -- page 2: settings ----------------------------------------------
        page_set = QWidget()
        ps = QVBoxLayout(page_set)
        ps.setContentsMargins(0, 0, 0, 0)
        ps.setSpacing(6)

        prefs_card = QFrame()
        prefs_card.setObjectName("settingsGroup")
        pl = QVBoxLayout(prefs_card)
        pl.setContentsMargins(4, 4, 4, 4)
        pl.setSpacing(0)
        self.btn_voice = _SwitchRow("语音朗读回复", grouped=True)
        self.btn_appearance = _ValueRow("外观　跟随系统  ›", grouped=True)
        self.btn_appearance.setObjectName("settingRow")
        self.btn_theme = _ValueRow("主题配色　石墨  ›", grouped=True)
        self.btn_theme.setObjectName("settingRow")
        pl.addWidget(self.btn_voice)
        pl.addWidget(self._sep())
        pl.addWidget(self.btn_appearance)
        pl.addWidget(self._sep())
        pl.addWidget(self.btn_theme)
        ps.addWidget(prefs_card)

        ps.addWidget(self._section("工具"))
        tools_card = QFrame()
        tools_card.setObjectName("listCard")
        tl = QVBoxLayout(tools_card)
        tl.setContentsMargins(4, 4, 4, 4)
        tl.setSpacing(0)
        self.btn_model = _ListRow("模型配置")
        self.btn_permissions = _ListRow("权限与设备")
        self.btn_settings = _ListRow("完整设置…")
        self.btn_diag = _ListRow("自检 / 状态")
        self.btn_help = _ListRow("使用帮助")
        tool_buttons = (self.btn_model, self.btn_permissions, self.btn_settings, self.btn_diag, self.btn_help)
        for i, b in enumerate(tool_buttons):
            b.setObjectName("row")
            tl.addWidget(b)
            if i < len(tool_buttons) - 1:
                tl.addWidget(self._sep())
        ps.addWidget(tools_card)

        self.btn_quit = _ListRow("退出 DeepDive", danger=True, chevron=False)
        self.btn_quit.setObjectName("rowQuit")
        quit_card = QFrame()
        quit_card.setObjectName("dangerCard")
        ql = QVBoxLayout(quit_card)
        ql.setContentsMargins(4, 4, 4, 4)
        ql.setSpacing(0)
        ql.addWidget(self.btn_quit)
        ps.addSpacing(2)
        ps.addWidget(quit_card)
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
        if idx == 1 and hasattr(self.bridge, "request_memory_refresh"):
            self.bridge.request_memory_refresh()

    def _bind_bridge(self) -> None:
        b = self.bridge
        b.status_changed.connect(self._on_status)
        b.busy_changed.connect(self._on_busy)
        b.paused_changed.connect(self._on_paused)
        b.pen_mode_changed.connect(self._on_pen)
        b.voice_reply_changed.connect(self._on_voice)
        b.theme_changed.connect(self._on_theme)
        if hasattr(b, "call_state_changed"):
            b.call_state_changed.connect(self._on_call_state)
        if hasattr(b, "usage_stats"):
            b.usage_stats.connect(self._on_usage_stats)
        if hasattr(b, "agent_activity"):
            b.agent_activity.connect(self._on_agent_activity)
        if hasattr(b, "settings_changed"):
            b.settings_changed.connect(self._on_settings_changed)
        if hasattr(b, "memory_records"):
            b.memory_records.connect(self._on_memory_records)
        self.btn_awake.clicked.connect(self._act_awake)
        self.btn_call.clicked.connect(self._act_call)
        self.btn_pen.clicked.connect(self._act_pen)
        self.btn_text.clicked.connect(self._act_text)
        self.btn_voice.clicked.connect(self._act_voice)
        self.btn_appearance.clicked.connect(self._act_appearance)
        self.btn_theme.clicked.connect(self._act_theme)
        self.mode_combo.activated.connect(self._act_interaction_mode)
        self.chart_combo.activated.connect(self._refresh_chart)
        self.btn_pause.clicked.connect(self._act_pause)
        self.btn_stop.clicked.connect(self._act_stop)
        self.btn_end.clicked.connect(self._act_end)
        self.btn_mem_show.clicked.connect(lambda: self._send_and_hide("memory_show"))
        self.btn_mem_search.clicked.connect(lambda: self._send_and_hide("memory_search"))
        self.btn_usage.clicked.connect(lambda: self._send_and_hide("usage"))
        self.btn_mem_clear.clicked.connect(lambda: self._send_and_hide("memory_reset"))
        self.btn_control.clicked.connect(self._act_model_config)
        self.btn_activity_allow.clicked.connect(lambda: self.bridge.send_hub_action("allow_once"))
        self.btn_activity_retry.clicked.connect(lambda: self.bridge.send_hub_action("retry_last"))
        self.btn_activity_copy.clicked.connect(self._copy_last_activity_error)
        self.btn_quick_sleep.clicked.connect(self._act_awake)
        self.btn_quick_pause.clicked.connect(self._act_pause)
        self.btn_quick_stop.clicked.connect(self._act_stop)
        self.btn_quick_end.clicked.connect(self._act_end)
        self.btn_model.clicked.connect(self._act_model_config)
        self.btn_settings.clicked.connect(self._act_settings)
        self.btn_permissions.clicked.connect(lambda: self._send_and_hide("permissions"))
        self.btn_diag.clicked.connect(lambda: self._send_and_hide("diagnose"))
        self.btn_help.clicked.connect(lambda: self._send_and_hide("help"))
        self.btn_quit.clicked.connect(self._act_quit)

    # -- actions -----------------------------------------------------------
    def _act_awake(self) -> None:
        self.bridge.send_hub_action("awake")

    def _act_call(self) -> None:
        self._hide_now()
        self.bridge.send_hub_action("call_toggle")

    def _on_call_state(self, data: Any) -> None:
        self._call_active = bool(dict(data or {}).get("active"))
        self._refresh_call_button()

    def _refresh_call_button(self) -> None:
        btn = getattr(self, "btn_call", None)
        if btn is not None:
            btn.setText("结束语音通话" if self._call_active else "语音通话 · 和 DeepDive 对话")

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

    def _act_theme(self) -> None:
        cur = str(getattr(CONFIG, "theme_name", "graphite") or "graphite")
        nxt = THEME_ORDER[(THEME_ORDER.index(cur) + 1) % len(THEME_ORDER)] if cur in THEME_ORDER else THEME_ORDER[0]
        CONFIG.theme_name = nxt
        save_prefs({"theme_name": nxt}, CONFIG.data_dir / "prefs.json")
        self.bridge.theme_changed.emit(_is_light())
        self._apply_theme()
        self._refresh_toggles()

    def _act_interaction_mode(self, index: int) -> None:
        mode = str(self.mode_combo.itemData(int(index)) or "chat")
        if mode not in ("chat", "view", "control"):
            return
        CONFIG.interaction_mode = mode
        save_prefs({"interaction_mode": mode}, CONFIG.data_dir / "prefs.json")
        self.bridge.notify_settings_changed({"interaction_mode": mode})
        self._refresh_toggles()

    def _on_settings_changed(self, changes: dict[str, Any]) -> None:
        self._refresh_toggles()
        if "memory_enabled" in (changes or {}) or "memory_thumbnails" in (changes or {}):
            if self.stack.currentIndex() == 1:
                self.bridge.request_memory_refresh()

    def _act_pause(self) -> None:
        self.bridge.send_hub_action("pause_toggle")

    def _act_stop(self) -> None:
        self._hide_now()
        self.bridge.send_hub_action("escape")

    def _act_end(self) -> None:
        self._hide_now()
        self.bridge.send_hub_action("end_session")

    def _act_model_config(self) -> None:
        self._hide_now()
        self.bridge.request_model_config()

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
        if "休眠" in text or "sleep" in low or "静音" in text:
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
        self._awake = not ("休眠" in main or "sleep" in main.lower() or "静音" in main)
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
        wave = getattr(self, "_wave", None)
        if wave is not None:
            wave.set_state(key)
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

    def _on_memory_records(self, records: list[Any]) -> None:
        layout = getattr(self, "_memory_rows_layout", None)
        if layout is None:
            return
        while layout.count() > 1:
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        rows = list(records or [])
        if not rows:
            empty = QLabel("暂无记忆 · 完成的任务会显示在这里")
            empty.setObjectName("note")
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(66)
            layout.insertWidget(0, empty)
            return
        for record in rows[:30]:
            data = dict(record or {})
            event_id = int(data.get("id") or 0)
            row = QFrame()
            row.setObjectName("memoryRow")
            row.setMinimumHeight(60)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(5, 5, 5, 5)
            rl.setSpacing(7)
            thumb_path = str(data.get("thumb_path") or "")
            if thumb_path:
                pix = QPixmap(thumb_path)
                if not pix.isNull():
                    thumb = QLabel()
                    thumb.setFixedSize(82, 50)
                    thumb.setAlignment(Qt.AlignCenter)
                    thumb.setPixmap(pix.scaled(82, 50, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    thumb.setAccessibleName("该任务的本地屏幕缩略图")
                    rl.addWidget(thumb, 0, Qt.AlignVCenter)
            tv = QVBoxLayout()
            tv.setSpacing(2)
            stamp = time.strftime("%m-%d %H:%M", time.localtime(float(data.get("ts") or 0)))
            app_name = str(data.get("app") or data.get("window") or "本机")
            top = QLabel(f"{stamp} · {app_name}"[:52])
            top.setObjectName("memoryMeta")
            text = str(data.get("user_text") or "（无正文）").replace("\n", " ")
            title = QLabel(text if len(text) <= 30 else text[:30] + "…")
            title.setObjectName("memoryTitle")
            title.setToolTip(text[:400])
            summary = str(data.get("summary") or "").replace("\n", " ")
            if summary:
                title.setToolTip((text + "\n" + summary)[:500])
            tv.addWidget(top)
            tv.addWidget(title)
            rl.addLayout(tv, 1)
            delete = QPushButton("删除")
            delete.setObjectName("memoryDelete")
            delete.setFixedSize(40, 24)
            delete.setToolTip("只删除这条记忆及其本地缩略图，不影响其他上下文")
            delete.setAccessibleName(f"删除记忆 {text[:30]}")
            delete.clicked.connect(lambda _checked=False, eid=event_id: self.bridge.request_memory_delete(eid))
            rl.addWidget(delete, 0, Qt.AlignVCenter)
            layout.insertWidget(layout.count() - 1, row)

    def _refresh_chart(self, *_args: Any) -> None:
        kind = str(self.chart_combo.currentData() or "tasks")
        stats = dict(getattr(self, "_latest_stats", {}) or {})
        if kind == "outcomes":
            self._trend.set_outcomes(stats.get("outcomes") or {})
            return
        if kind == "plan_ms":
            self._trend.set_data(stats.get("trend") or [], "plan_ms", "latency")
            self._trend.setAccessibleName("近七日规划 p50 延迟趋势")
            return
        key = "upload_bytes" if kind == "upload_bytes" else "tasks"
        self._trend.set_data(stats.get("trend") or [], key, "bars")
        self._trend.setAccessibleName("近七日上传流量趋势" if key == "upload_bytes" else "近七日任务趋势")

    _RETRYABLE_OUTCOMES = {
        "completed_unverified", "action_failed", "verification_failed", "model_error",
        "capture_error", "stale_observation", "max_steps", "timeout", "error", "cancelled",
    }
    _COPY_ERROR_OUTCOMES = {
        "completed_unverified", "action_failed", "verification_failed", "model_error",
        "capture_error", "permission_denied", "rejected_invalid", "stale_observation",
        "max_steps", "timeout", "error", "crashed_incomplete",
    }

    def _copy_last_activity_error(self) -> None:
        text = str(getattr(self, "_last_activity_error_text", "") or "")
        if not text:
            self.bridge.show_toast("当前没有可复制的错误", 1800)
            return
        try:
            QApplication.clipboard().setText(text)
            self.btn_activity_copy.setText("已复制")
            QTimer.singleShot(1600, lambda: self.btn_activity_copy.setText("复制错误"))
        except Exception:
            pass

    def _on_agent_activity(self, events: list[Any]) -> None:
        rows = [e for e in (events or []) if isinstance(e, dict)]
        lines = format_agent_activity(rows, limit=5)
        finished = next((e for e in reversed(rows) if e.get("type") == "run_finished"), None)
        outcome = str((finished or {}).get("outcome") or "")
        self._last_activity_error_text = ""
        if finished is not None and outcome in self._COPY_ERROR_OUTCOMES:
            label, _tone = AGENT_OUTCOME_LABELS.get(outcome, (outcome, "muted"))
            detail = str(finished.get("error") or "").strip()
            self._last_activity_error_text = f"DeepDive task outcome: {outcome}\n" + (detail or label)
        if hasattr(self, "btn_activity_allow"):
            if finished is not None and outcome == "mode_blocked":
                required = str(finished.get("required_mode") or "control")
                self.btn_activity_allow.setText("允许本次看屏" if required == "view" else "允许本次操作")
                self.btn_activity_allow.show()
            else:
                self.btn_activity_allow.hide()
            self.btn_activity_retry.setVisible(finished is not None and outcome in self._RETRYABLE_OUTCOMES)
            self.btn_activity_copy.setVisible(bool(self._last_activity_error_text))
        if not lines:
            self.activity_label.setText("尚无任务活动")
            return
        colors = {
            "ok": "#30d158",
            "warn": "#ff9f0a",
            "err": "#ff453a",
            "muted": "#8e8e93",
            "running": _accent().name(),
        }
        html = "<br>".join(
            f'<span style="color:{colors.get(tone, colors["muted"])}">●</span> {text}'
            for text, tone in lines
        )
        self.activity_label.setText(html)

    def _on_usage_stats(self, stats: dict[str, Any]) -> None:
        self._latest_stats = dict(stats or {})
        try:
            tasks = int((stats or {}).get("tasks") or 0)
            reqs = int((stats or {}).get("requests") or 0)
            up_mb = float((stats or {}).get("upload_bytes") or 0.0) / 1048576.0
            up_text = f"{up_mb:.1f} MB" if up_mb >= 0.05 else "0 MB"
            self._stat_values["tasks"].setText(str(tasks))
            self._stat_values["requests"].setText(str(reqs))
            self._stat_values["upload"].setText(up_text)
            mini = getattr(self, "_mini_stat_values", {})
            if "tasks" in mini:
                mini["tasks"].setText(str(tasks))
                mini["requests"].setText(str(reqs))
                mini["upload"].setText(up_text)
            self._refresh_chart()
        except Exception:
            pass

    def _on_theme(self, *_args: Any) -> None:
        self._apply_theme()
        self._refresh_toggles()
        for w in (getattr(self, "_trend", None), getattr(self, "_wave", None)):
            if w is not None:
                w.update()
        for w in self.findChildren(QWidget):
            try:
                w.update()
            except Exception:
                pass

    def _refresh_awake(self) -> None:
        muted = "静音" in str(getattr(self, "_status_text", ""))
        if muted:
            self.btn_awake.setText("已静音\n⌥S")
        else:
            self.btn_awake.setText(("聆听中\n⌥S" if self._awake else "已休眠\n⌥S"))
        quick = getattr(self, "btn_quick_sleep", None)
        if quick is not None:
            quick.setText("取消静音" if muted else ("休眠" if self._awake else "唤醒"))

    def _refresh_toggles(self) -> None:
        voice = bool(getattr(CONFIG, "voice_reply", False))
        self.btn_voice.setChecked(voice)
        mode = str(getattr(CONFIG, "appearance", "auto") or "auto").lower()
        label = {"auto": "跟随系统", "light": "浅色", "dark": "深色"}.get(mode, "跟随系统")
        self.btn_appearance.setText(f"外观　{label}  ›")
        theme = str(getattr(CONFIG, "theme_name", "violet") or "violet")
        self.btn_theme.setText(f"主题配色　{THEME_LABELS.get(theme, '暮光紫')}  ›")
        mode_name = str(getattr(CONFIG, "interaction_mode", "chat") or "chat")
        if hasattr(self, "activity_mode_hint"):
            mode_hint = {"chat": "对话 · 不看屏", "view": "看屏 · 不操作", "control": "操作 · 可执行"}
            self.activity_mode_hint.setText(mode_hint.get(mode_name, "对话 · 不看屏"))
        if hasattr(self, "mem_note"):
            if not bool(getattr(CONFIG, "memory_enabled", True)):
                note = "情景记忆已停用 · 不会新增本地任务记录"
            elif bool(getattr(CONFIG, "memory_thumbnails", False)):
                note = "本地记忆含可选截图缩略图；敏感任务自动脱敏，删除记忆会同时删除图片。"
            else:
                note = "本地情景记忆（SQLite），默认保留最近 7 天，不含截图与音频。"
            self.mem_note.setText(note)
        mode_index = self.mode_combo.findData(mode_name)
        if mode_index >= 0 and self.mode_combo.currentIndex() != mode_index:
            self.mode_combo.blockSignals(True)
            try:
                self.mode_combo.setCurrentIndex(mode_index)
            finally:
                self.mode_combo.blockSignals(False)

    def _refresh_state(self) -> None:
        self._refresh_awake()
        self._refresh_toggles()
        self._refresh_call_button()
        self.btn_pause.setText("继续" if self._paused else "暂停")
        quick_pause = getattr(self, "btn_quick_pause", None)
        if quick_pause is not None:
            quick_pause.setText("继续" if self._paused else "暂停")
        self.btn_pause.setEnabled(self._busy)
        self.btn_stop.setEnabled(self._busy)
        self.btn_pen.setChecked(self._pen)
        self.btn_pen.setText("退出圈选\n⌥D" if self._pen else "圈选讲解\n⌥D")
        self._paint_status()

    # -- theme -------------------------------------------------------------
    def _apply_theme(self) -> None:
        if _is_light():
            self.setStyleSheet(
                "QWidget { font-family: \".AppleSystemUIFont\", \"PingFang SC\"; }"
                "QFrame#card { background: qlineargradient(x1:0,y1:0,x2:0.6,y2:1, stop:0 rgba(255,255,255,252), stop:0.55 rgba(250,248,255,246), stop:1 rgba(255,252,255,250)); border: 1px solid rgba(255,255,255,250); border-radius: 18px; }"
                "QFrame#statCard { background: rgba(255,255,255,200); border: 1px solid rgba(255,255,255,235); border-radius: 12px; }"
                "QLabel#statLabel { font-size: 9px; color: #7a8196; background: transparent; }"
                "QLabel#statValue { font-size: 15px; font-weight: 700; color: #1c1e26; background: transparent; }"
                "QLabel#logo { background: transparent; }"
                "QLabel#title { font-size: 14px; font-weight: 600; color: #1c1e26; background: transparent; }"
                "QLabel#subtitle { font-size: 10px; color: #7a8196; background: transparent; }"
                "QLabel#status { font-size: 10px; font-weight: 500; color: #2f3442; background: rgba(30,20,52,10); border-radius: 10px; padding: 3px 8px; }"
                "QPushButton#hubPanelBtn { background: rgba(255,255,255,200); border: 1px solid rgba(30,20,52,18); border-radius: 8px; padding: 2px 8px; font-size: 10px; font-weight: 500; color: #5b6175; }"
                "QPushButton#hubPanelBtn:hover { background: #f1edff; border-color: #b6a0ff; color: #5c3fd6; }"
                "QPushButton#quickBtn { background: rgba(255,255,255,200); border: 1px solid rgba(30,20,52,16); border-radius: 8px; font-size: 10px; font-weight: 500; color: #3a3f4f; }"
                "QPushButton#quickBtn:hover { background: #f1edff; border-color: #b6a0ff; color: #5c3fd6; }"
                "QPushButton#quickBtn:pressed { background: #ddd3ff; border-color: #9f86ff; color: #4d33c4; }"
                "QPushButton#quickDanger { background: rgba(255,245,245,210); border: 1px solid rgba(210,69,59,24); border-radius: 8px; font-size: 10px; font-weight: 500; color: #d2453b; }"
                "QPushButton#quickDanger:hover { background: rgba(210,69,59,24); border-color: rgba(210,69,59,70); color: #b93a31; }"
                "QPushButton#quickDanger:pressed { background: rgba(210,69,59,48); border-color: rgba(210,69,59,95); color: #8f2a23; }"
                "QLabel#section { font-size: 9px; font-weight: 500; color: #868da2; padding-left: 2px; background: transparent; }"
                "QLabel#note { font-size: 9px; color: #7f869c; background: transparent; padding: 2px 2px 6px 2px; }"
                "QLabel#hint { font-size: 9px; color: #7f869c; background: transparent; }"
                "QFrame#tabBar { background: rgba(30,20,52,8); border-radius: 10px; }"
                "QPushButton { outline: none; border: none; color: #1c1e26; font-family: \".AppleSystemUIFont\", \"PingFang SC\"; }"
                "QPushButton#tab { background: transparent; border-radius: 8px; font-size: 11px; font-weight: 500; color: #7e859a; }"
                "QPushButton#tab:hover { color: #3a3f4f; }"
"QPushButton#tab:pressed { color: #1c1e26; background: rgba(30,20,52,10); }"
                "QPushButton#tab:checked { background: #ffffff; color: #1c1e26; border: 1px solid rgba(30,20,52,16); font-weight: 600; }"
                "QPushButton#settingRow { background: rgba(250,248,255,205); border: 1px solid rgba(255,255,255,235); border-radius: 10px; padding: 3px 12px; font-size: 11px; font-weight: 500; color: #1c1e26; text-align: left; }"
                "QPushButton#settingRow:hover { background: rgba(255,255,255,225); border-color: rgba(124,92,255,120); }"
                "QFrame#insightCard, QFrame#settingsGroup, QFrame#listCard { background: rgba(250,248,255,170); border: 1px solid rgba(30,20,52,14); border-radius: 11px; }"
                "QFrame#dangerCard { background: rgba(210,69,59,10); border: 1px solid rgba(210,69,59,32); border-radius: 11px; }"
                "QFrame#rowSep { background: rgba(30,20,52,10); border: none; }"
                "QLabel#insightTitle { font-size: 10px; font-weight: 600; color: #3a3f4f; background: transparent; }"
                "QLabel#insightHint { font-size: 9px; color: #8a90a4; background: transparent; }"
                "QLabel#miniStatLabel { font-size: 8px; color: #8a90a4; background: transparent; }"
                "QLabel#miniStatValue { font-size: 13px; font-weight: 700; color: #1c1e26; background: transparent; }"
                "QPushButton#callBtn { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #7c5cff, stop:1 #9d7bff); border: none; border-radius: 9px; font-size: 11px; font-weight: 500; color: #ffffff; }"
                "QPushButton#callBtn:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #6a4ae6, stop:1 #8b66ff); }"
                "QPushButton#callBtn:pressed { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #5c3fd6, stop:1 #7a55f0); }"
                "QPushButton#callBtn:pressed { background: #5c3fd6; }"
                "QPushButton#tile { background: rgba(255,255,255,215); border: 1px solid #e0e5ef; border-radius: 12px; padding: 6px; font-size: 12px; font-weight: 500; color: #242735; }"
                "QPushButton#tile:hover { background: #f1edff; border-color: #b6a0ff; }"
                "QPushButton#tile:checked { background: #eee8ff; border-color: #a892ff; color: #6a4ae6; }"
                "QFrame#group { background: rgba(30,20,52,8); border: 1px solid rgba(30,20,52,14); border-radius: 12px; }"
                "QPushButton#groupbtn { background: transparent; border-radius: 8px; padding: 3px 8px; font-size: 11px; font-weight: 500; color: #363b4a; }"
                "QPushButton#groupbtn:hover { background: rgba(30,20,52,12); color: #11131a; }"
                "QPushButton#groupbtn:pressed { background: rgba(30,20,52,26); color: #11131a; }"
                "QPushButton#groupbtn:disabled { color: #b3b8c7; }"
                "QPushButton#row { background: transparent; text-align: left; padding: 3px 10px; border-radius: 8px; font-size: 11px; font-weight: 400; color: #2b2f3c; }"
                "QPushButton#row:hover { background: rgba(30,20,52,12); color: #11131a; }"
                "QPushButton#row:pressed { background: rgba(30,20,52,24); color: #11131a; }"
                "QPushButton#rowQuit { background: transparent; text-align: left; padding: 3px 10px; border-radius: 8px; font-size: 11px; font-weight: 400; color: #d2453b; }"
                "QPushButton#rowQuit:hover { background: rgba(210,69,59,24); }"
                "QPushButton#rowQuit:pressed { background: rgba(210,69,59,42); }"
            )
        else:
            self.setStyleSheet(
                "QWidget { font-family: \".AppleSystemUIFont\", \"PingFang SC\"; }"
                "QFrame#card { background: qlineargradient(x1:0,y1:0,x2:0.6,y2:1, stop:0 rgba(52,49,70,248), stop:0.55 rgba(30,28,42,242), stop:1 rgba(40,36,56,246)); border: 1px solid rgba(255,255,255,46); border-radius: 18px; }"
                "QFrame#statCard { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,26); border-radius: 12px; }"
                "QLabel#statLabel { font-size: 9px; color: #a7adc0; background: transparent; }"
                "QLabel#statValue { font-size: 15px; font-weight: 700; color: #f2f3f7; background: transparent; }"
                "QLabel#logo { background: transparent; }"
                "QLabel#title { font-size: 14px; font-weight: 600; color: #f2f3f7; background: transparent; }"
                "QLabel#subtitle { font-size: 10px; color: #8b91a2; background: transparent; }"
                "QLabel#status { font-size: 10px; font-weight: 500; color: #e4e6ee; background: rgba(255,255,255,14); border-radius: 10px; padding: 3px 8px; }"
                "QPushButton#hubPanelBtn { background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,24); border-radius: 8px; padding: 2px 8px; font-size: 10px; font-weight: 500; color: #c9cdd8; }"
                "QPushButton#hubPanelBtn:hover { background: rgba(124,92,255,48); border-color: rgba(166,144,255,120); color: #ffffff; }"
                "QPushButton#quickBtn { background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,24); border-radius: 8px; font-size: 10px; font-weight: 500; color: #cfd3dd; }"
                "QPushButton#quickBtn:hover { background: rgba(124,92,255,48); border-color: rgba(166,144,255,120); color: #ffffff; }"
                "QPushButton#quickBtn:pressed { background: rgba(124,92,255,72); border-color: rgba(188,172,255,170); color: #ffffff; }"
                "QPushButton#quickDanger { background: rgba(229,103,95,18); border: 1px solid rgba(229,103,95,48); border-radius: 8px; font-size: 10px; font-weight: 500; color: #f06b63; }"
                "QPushButton#quickDanger:hover { background: rgba(229,103,95,40); border-color: rgba(229,103,95,90); color: #ff8a82; }"
                "QPushButton#quickDanger:pressed { background: rgba(229,103,95,64); border-color: rgba(229,103,95,120); color: #ffb0aa; }"
                "QLabel#section { font-size: 9px; font-weight: 500; color: #858b9c; padding-left: 2px; background: transparent; }"
                "QLabel#note { font-size: 9px; color: #7f8698; background: transparent; padding: 2px 2px 6px 2px; }"
                "QLabel#hint { font-size: 9px; color: #8a90a4; background: transparent; }"
                "QFrame#tabBar { background: rgba(255,255,255,8); border-radius: 10px; }"
                "QPushButton { outline: none; border: none; color: #dfe2ea; font-family: \".AppleSystemUIFont\", \"PingFang SC\"; }"
                "QPushButton#tab { background: transparent; border-radius: 8px; font-size: 11px; font-weight: 500; color: #8b91a2; }"
                "QPushButton#tab:hover { color: #c9cdd8; }"
"QPushButton#tab:pressed { color: #ffffff; background: rgba(255,255,255,18); }"
                "QPushButton#tab:checked { background: #3a3d47; color: #f7f8fb; border: 1px solid rgba(255,255,255,22); font-weight: 600; }"
                "QPushButton#settingRow { background: rgba(255,255,255,24); border: 1px solid rgba(255,255,255,36); border-radius: 10px; padding: 3px 12px; font-size: 11px; font-weight: 500; color: #e4e6ee; text-align: left; }"
                "QPushButton#settingRow:hover { background: rgba(255,255,255,30); border-color: rgba(200,184,255,90); color: #ffffff; }"
                "QFrame#insightCard, QFrame#settingsGroup, QFrame#listCard { background: rgba(255,255,255,12); border: 1px solid rgba(255,255,255,22); border-radius: 11px; }"
                "QFrame#dangerCard { background: rgba(229,103,95,14); border: 1px solid rgba(229,103,95,40); border-radius: 11px; }"
                "QFrame#rowSep { background: rgba(255,255,255,14); border: none; }"
                "QLabel#insightTitle { font-size: 10px; font-weight: 600; color: #dfe2ea; background: transparent; }"
                "QLabel#insightHint { font-size: 9px; color: #8a90a4; background: transparent; }"
                "QLabel#miniStatLabel { font-size: 8px; color: #8a90a4; background: transparent; }"
                "QLabel#miniStatValue { font-size: 13px; font-weight: 700; color: #f2f3f7; background: transparent; }"
                "QPushButton#callBtn { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #7c5cff, stop:1 #9d7bff); border: none; border-radius: 9px; font-size: 11px; font-weight: 500; color: #ffffff; }"
                "QPushButton#callBtn:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #6a4ae6, stop:1 #8b66ff); }"
                "QPushButton#callBtn:pressed { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #5c3fd6, stop:1 #7a55f0); }"
                "QPushButton#callBtn:pressed { background: #5c3fd6; }"
                "QPushButton#tile { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,28); border-radius: 12px; padding: 6px; font-size: 12px; font-weight: 500; color: #e8eaf1; }"
                "QPushButton#tile:hover { background: rgba(255,255,255,32); border-color: rgba(255,255,255,46); color: #ffffff; }"
                "QPushButton#tile:checked { background: rgba(124,92,255,40); border-color: rgba(166,144,255,140); color: #dbe8ff; }"
                "QFrame#group { background: #22232a; border: 1px solid rgba(255,255,255,12); border-radius: 12px; }"
                "QPushButton#groupbtn { background: transparent; border-radius: 8px; padding: 3px 8px; font-size: 11px; font-weight: 500; color: #c9cdd8; }"
                "QPushButton#groupbtn:hover { background: rgba(255,255,255,14); color: #ffffff; }"
                "QPushButton#groupbtn:pressed { background: rgba(255,255,255,28); color: #ffffff; }"
                "QPushButton#groupbtn:disabled { color: #555b69; }"
                "QPushButton#row { background: transparent; text-align: left; padding: 3px 10px; border-radius: 8px; font-size: 11px; font-weight: 400; color: #d9dce5; }"
                "QPushButton#row:hover { background: rgba(255,255,255,12); color: #ffffff; }"
                "QPushButton#row:pressed { background: rgba(255,255,255,26); color: #ffffff; }"
                "QPushButton#rowQuit { background: transparent; text-align: left; padding: 3px 10px; border-radius: 8px; font-size: 11px; font-weight: 400; color: #e5675f; }"
                "QPushButton#rowQuit:hover { background: rgba(255,90,80,26); }"
                "QPushButton#rowQuit:pressed { background: rgba(255,90,80,44); }"
            )
        accent = _accent()
        accent_hover = _accent(hover=True)
        contrast = "#1d1d1f" if accent.lightness() > 165 else "#ffffff"
        self.setStyleSheet(
            self.styleSheet()
            + f" QPushButton#callBtn {{ background: {accent.name()}; color: {contrast}; }}"
            + f" QPushButton#callBtn:hover, QPushButton#callBtn:pressed {{ background: {accent_hover.name()}; color: {contrast}; }}"
            + f" QPushButton#tile:checked {{ border-color: {accent.name()}; color: {accent.name()}; }}"
            + f" QComboBox#hubMode {{ background: rgba(127,127,127,18); border: 1px solid rgba(127,127,127,38); border-radius: 8px; padding: 3px 9px; font-size: 10px; color: {_ink().name()}; }}"
            + f" QComboBox#hubMode:focus {{ border-color: {accent.name()}; }}"
            + f" QComboBox#chartCombo {{ background: rgba(127,127,127,16); border: none; border-radius: 6px; padding: 2px 6px; font-size: 9px; color: {_ink().name()}; }}"
            + " QScrollArea#memoryScroll { background: transparent; border: none; }"
            + " QFrame#memoryRow { background: rgba(127,127,127,13); border: 1px solid rgba(127,127,127,20); border-radius: 8px; }"
            + f" QLabel#memoryMeta {{ background: transparent; border: none; color: {_palette().muted(_is_light())}; font-size: 8px; }}"
            + f" QLabel#memoryTitle {{ background: transparent; border: none; color: {_ink().name()}; font-size: 10px; font-weight: 500; }}"
            + f" QLabel#agentActivity {{ background: transparent; border: none; color: {_ink().name()}; font-size: 10px; line-height: 1.4; }}"
            + f" QPushButton#memoryDelete {{ background: rgba(127,127,127,12); border: none; border-radius: 6px; color: {_palette().muted(_is_light())}; font-size: 9px; }}"
            + " QPushButton#memoryDelete:hover { background: rgba(255,69,58,24); color: #ff453a; }"
            + " QPushButton#memoryDelete:pressed { background: rgba(255,69,58,42); color: #ff453a; }"
            + f" QPushButton#tab:focus, QPushButton#tile:focus, QPushButton#settingRow:focus, QPushButton#quickBtn:focus, QPushButton#hubPanelBtn:focus, QPushButton#groupbtn:focus, QPushButton#rowQuit:focus {{ border: 2px solid {accent.name()}; }}"
        )
        self._paint_status()
        for w in (getattr(self, "btn_voice", None), getattr(self, "btn_appearance", None), getattr(self, "btn_theme", None)):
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
        self._temp_show = False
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
        self.btn_listen.setFocusPolicy(Qt.StrongFocus)
        self.btn_listen.setToolTip("唤醒 / 休眠 (⌥S)")
        self.btn_listen.clicked.connect(lambda: self.bridge.send_hub_action("awake"))
        lay.addWidget(self.btn_listen)

        self.btn_stop = QPushButton("停")
        self.btn_stop.setObjectName("dockStop")
        self.btn_stop.setFixedSize(36, 32)
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setFocusPolicy(Qt.StrongFocus)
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
                    if getattr(self, "_temp_show", False):
                        self._temp_show = False
                        self.hide()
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
        if getattr(self, "_temp_show", False):
            self._temp_show = False
            self.hide()

    def show_input(self) -> None:
        if not self._visible_pref:
            self._temp_show = True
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
        self._awake = not ("休眠" in main or "sleep" in main.lower() or "静音" in main)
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
                "QPushButton#dockBtn:pressed { background: rgba(30,20,52,32); border-color: rgba(30,20,52,48); color: #0b0c10; }"
                "QPushButton#dockStop { background: #e5484d; color: #ffffff; border: none; border-radius: 9px; font-size: 13px; font-weight: 600; }"
                "QPushButton#dockStop:hover { background: #d93a40; }"
                "QPushButton#dockStop:pressed { background: #b92e34; }"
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
                "QPushButton#dockBtn:pressed { background: rgba(255,255,255,34); border-color: rgba(255,255,255,52); color: #ffffff; }"
                "QPushButton#dockStop { background: #e5484d; color: #ffffff; border: none; border-radius: 9px; font-size: 13px; font-weight: 600; }"
                "QPushButton#dockStop:hover { background: #f25b60; }"
                "QPushButton#dockStop:pressed { background: #c83a40; }"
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

        note = QLabel("授权状态会自动刷新；通过 dist/DeepDive.app 启动时请授权列表中的 DeepDive（终端直接启动则显示为终端 / Python）。菜单栏图标若未显示，请在「系统设置 → 菜单栏」中允许。")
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
