"""P36 regression tests: floating UI avoids the macOS Dock via availableGeometry insets."""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import overlay as ov  # noqa: E402
from deepdive.config import CONFIG  # noqa: E402


class _FakeScreen:
    def __init__(self):
        self._full = QRect(0, 0, 1440, 900)
        self._avail = QRect(0, 25, 1440, 800)  # menu bar 25, Dock 75 at bottom

    def geometry(self):
        return self._full

    def availableGeometry(self):
        return self._avail


def test_screen_insets_detect_dock_and_menu_bar(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "display_index", 0)
    monkeypatch.setattr(ov.QApplication, "screens", lambda: [_FakeScreen()])
    assert ov._screen_insets() == (0.0, 25.0, 0.0, 75.0)
    avail = ov._target_screen_available_geometry()
    assert avail is not None and avail.height() == 800


def test_control_bar_placed_above_dock(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "display_index", 0)
    monkeypatch.setattr(CONFIG, "show_control_bar", True)
    monkeypatch.setattr(ov.QApplication, "screens", lambda: [_FakeScreen()])
    bridge = ov.OverlayBridge()
    bar = ov.ControlBarWindow(bridge)
    # available: y=25..824; bar height 40, 12 margin -> y = 25 + 800 - 40 - 12 = 773
    assert bar.y() == 773
    assert bar.x() == 18
    bar.hide()


def test_status_and_toast_stay_inside_available_area(monkeypatch):
    """Smoke: paint with a fake Dock inset should not raise and stays above Dock."""
    app = QApplication.instance() or QApplication([])
    bridge = ov.OverlayBridge()
    overlay = ov.OverlayWindow(ov.InkState(), bridge, show_status=True)
    overlay.resize(1440, 900)
    # Draw a toast; with bottom inset 75 the toast rect must end above y=824.
    calls = []

    class FakePainter:
        def __getattr__(self, name):
            def _noop(*a, **k):
                return None

            return _noop

    # Verify the computed geometry directly through _screen_insets use by capturing drawRoundedRect coords.
    monkeypatch.setattr(ov, "_screen_insets", lambda: (0.0, 25.0, 0.0, 75.0))

    class CapturePainter(FakePainter):
        def drawRoundedRect(self, rect, *a, **k):
            calls.append((rect.x(), rect.y(), rect.width(), rect.height()))

        def drawText(self, *a, **k):
            pass

    p = CapturePainter()
    overlay._paint_toast(p, {"text": "你好", "duration_ms": 3000})
    assert calls, "toast should draw a rounded rect"
    x, y, w, h = calls[-1]
    assert y + h <= 900 - 75 + 1
    calls.clear()
    overlay._status = "DeepDive 聆听中"
    overlay._paint_status(p)
    assert calls
    x, y, w, h = calls[-1]
    assert y + h <= 900 - 75 + 1
