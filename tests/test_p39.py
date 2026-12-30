"""P39 regression tests: Hub live usage stats and controller stats broadcast."""
from __future__ import annotations

import os
import runpy
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import DeepDiveHub, OverlayBridge  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_hub_updates_usage_stats_cards(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ov, "_system_is_light", lambda: False)
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    trend = [{"label": str(i + 1), "tasks": i} for i in range(6)] + [{"label": "今", "tasks": 3}]
    bridge.usage_stats.emit({"tasks": 3, "requests": 7, "upload_bytes": 2 * 1048576, "trend": trend})
    assert hub._stat_values["tasks"].text() == "3"
    assert hub._stat_values["requests"].text() == "7"
    assert hub._stat_values["upload"].text() == "2.0 MB"
    assert hub._mini_stat_values["tasks"].text() == "3"
    assert hub._trend._values[-1] == 3.0
    bridge.usage_stats.emit({"tasks": 0, "requests": 0, "upload_bytes": 0})
    assert hub._stat_values["upload"].text() == "0 MB"


def test_controller_today_usage_stats_and_emit(monkeypatch):
    controller, _bridge, _ink = _MAKE(monkeypatch, None)
    now = time.time()
    controller.telemetry.events = [
        {"event": "task", "ts": now - 30, "requests": 3, "upload_bytes": 1048576, "outcome": "completed"},
        {"event": "task", "ts": now - 60, "requests": 2, "upload_bytes": 512 * 1024, "outcome": "completed"},
        {"event": "task", "ts": now - 3 * 86400, "requests": 99, "upload_bytes": 99 * 1048576, "outcome": "completed"},
        {"event": "step", "ts": now, "plan_ms": 900},
    ]
    stats = controller._today_usage_stats()
    assert stats["tasks"] == 2 and stats["requests"] == 5
    assert abs(stats["upload_bytes"] - 1.5 * 1048576) < 1
    assert len(stats["trend"]) == 7
    assert stats["trend"][-1]["tasks"] == 2 and stats["trend"][-1]["label"] == "今"
    assert stats["trend"][3]["tasks"] == 1
    captured: list[dict] = []
    controller.bridge.notify_usage_stats = lambda d: captured.append(dict(d))
    controller._emit_usage_stats()
    assert captured and captured[-1]["tasks"] == 2 and captured[-1]["requests"] == 5
