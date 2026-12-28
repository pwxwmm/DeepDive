"""P10 regression tests: overlay paint safety and graceful resource shutdown."""
from __future__ import annotations

import os
import runpy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.overlay import InkState, OverlayBridge, OverlayWindow  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_overlay_paint_exception_is_contained_and_painter_is_ended():
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    ink = InkState()
    ov = OverlayWindow(ink, bridge, show_status=False)
    ov.resize(640, 400)
    ov.show()
    ink.add_stroke([(10, 10), (200, 200)])
    bridge.show_callout({"x": 300, "y": 200, "title": "测试", "text": "测试文字" * 10, "circle": True})
    app.processEvents()
    pm = ov.grab()
    assert pm.width() == 640

    def boom(*a, **k):
        raise RuntimeError("paint boom")

    ov._paint_callout = boom
    # Must not raise / must leave the QPainter properly ended (Qt would otherwise warn/crash).
    pm2 = ov.grab()
    assert pm2.width() == 640
    ov.hide()


def test_controller_stop_closes_resources_once(monkeypatch):
    class Client:
        def __init__(self):
            self.closed = 0

        def close(self):
            self.closed += 1

    class Mem:
        def __init__(self):
            self.closed = 0

        def close(self):
            self.closed += 1

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    c = Client()
    m = Mem()
    controller.client = c
    controller.memory = m
    controller.stop()
    controller.stop()
    assert controller._worker_stop.is_set()
    assert c.closed == 1
    assert m.closed == 1
