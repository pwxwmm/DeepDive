"""P22 regression tests: pause state sync between controller and control bar."""
from __future__ import annotations

import os
import runpy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.overlay import ControlBarWindow, OverlayBridge  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_control_bar_paused_signal_sync():
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    bar = ControlBarWindow(bridge)
    bridge.notify_paused(True)
    app.processEvents()
    assert bar._paused is True
    bridge.notify_paused(False)
    app.processEvents()
    assert bar._paused is False
    bar.hide()


def test_controller_pause_and_stop_notify_bridge(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    seen = []
    bridge.notify_paused = lambda v: seen.append(bool(v))
    controller.busy = True
    controller._handle_pause_toggle()
    assert controller._paused.is_set() and seen == [True]
    controller._handle_pause_toggle()
    assert not controller._paused.is_set() and seen == [True, False]
    controller._handle_pause_toggle()
    assert seen == [True, False, True]
    controller._request_stop("test")
    assert not controller._paused.is_set() and seen[-1] is False
