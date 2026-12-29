"""P33 regression tests: worker hide/show overlay completes quickly and on the GUI thread."""
from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.overlay import InkState, OverlayBridge, OverlayWindow  # noqa: E402


def _call_in_worker(app, fn):
    result: dict[str, float] = {}
    started = threading.Event()

    def target():
        started.set()
        t0 = time.monotonic()
        fn()
        result["elapsed"] = time.monotonic() - t0

    th = threading.Thread(target=target, name="overlay-call")
    th.start()
    end = time.monotonic() + 1.0
    while th.is_alive() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()
    th.join(timeout=1.0)
    assert not th.is_alive()
    return result.get("elapsed", 99.0)


def test_overlay_hide_show_from_worker_is_fast():
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    overlay = OverlayWindow(InkState(), bridge, show_status=False)
    overlay.show()
    app.processEvents()
    try:
        hide_s = _call_in_worker(app, lambda: bridge.hide_overlay(0.5))
        assert hide_s < 0.2, hide_s  # no 300ms timeout fallback
        assert overlay.isVisible() is False

        show_s = _call_in_worker(app, lambda: bridge.show_overlay(0.5))
        assert show_s < 0.2, show_s
        assert overlay.isVisible() is True
    finally:
        overlay.hide()
