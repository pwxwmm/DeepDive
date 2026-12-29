"""P14 regression tests: telemetry log rotation and diagnostics telemetry summary."""
from __future__ import annotations

import runpy
from pathlib import Path
from types import SimpleNamespace

from deepdive.metrics import Telemetry

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_telemetry_rotates_when_file_exceeds_max_bytes(tmp_path):
    path = tmp_path / "metrics.jsonl"
    tel = Telemetry(path, enabled=True, max_bytes=200)
    for i in range(6):
        tel.record({"event": "step", "i": i, "pad": "x" * 120})
    backup = tmp_path / "metrics.jsonl.1"
    assert path.is_file() and backup.is_file()
    current = tel.recent(100)
    assert current and current[-1]["i"] == 5
    assert len(current) < 6  # older records were rotated out of the active file
    assert path.stat().st_size <= 400


def test_diagnostics_includes_recent_plan_latency(monkeypatch):
    class Client:
        def health(self, timeout=5.0):
            return {"model": "mock", "api_configured": True}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller.client = Client()
    controller.telemetry = SimpleNamespace(
        record=lambda e: None,
        recent=lambda n=500: [
            {"event": "step", "plan_ms": 900},
            {"event": "step", "plan_ms": 1100},
            {"event": "step", "plan_ms": 1000},
        ],
    )
    controller._handle_diagnose()
    card = [c for c in bridge.callouts if c.get("title") == "DeepDive 自检"][-1]
    assert "遥测: 最近 3 步 · 规划 p50 1000ms" in card["text"]

    controller.telemetry = SimpleNamespace(record=lambda e: None, recent=lambda n=500: [])
    controller._handle_diagnose()
    card = [c for c in bridge.callouts if c.get("title") == "DeepDive 自检"][-1]
    assert "遥测: 暂无步骤记录" in card["text"]
