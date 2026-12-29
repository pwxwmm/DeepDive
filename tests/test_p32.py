"""P32 regression tests: worker-thread bridge calls are marshalled to the GUI thread."""
from __future__ import annotations

import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.overlay import OverlayBridge  # noqa: E402


def test_bridge_marshals_worker_signals_to_gui_thread():
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    statuses: list[str] = []
    callouts: list[dict] = []
    threads: list[threading.Thread] = []
    bridge.status_changed.connect(lambda s: statuses.append(s))
    bridge.callout_requested.connect(lambda d: (callouts.append(dict(d)), threads.append(threading.current_thread())))

    def worker():
        bridge.set_status("来自后台")
        bridge.show_callout({"x": 1, "y": 2, "title": "后台卡片", "text": "内容"})

    t = threading.Thread(target=worker, name="test-worker")
    t.start()
    t.join(timeout=2.0)
    assert not t.is_alive()
    # Nothing is emitted directly on the worker thread; delivery happens on GUI thread.
    assert statuses == []
    app.processEvents()
    assert statuses == ["来自后台"]
    assert len(callouts) == 1 and callouts[0]["title"] == "后台卡片"
    assert threads and threads[0] is threading.main_thread()
