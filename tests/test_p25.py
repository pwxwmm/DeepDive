"""P25 regression tests: in-app today's usage summary command."""
from __future__ import annotations

import runpy
import time
from pathlib import Path

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_build_usage_card_totals_and_empty():
    from deepdive.client.app import build_usage_card

    now = time.time()
    assert "今天还没有任务记录" in build_usage_card([], now - 3600)
    assert "今天还没有任务记录" in build_usage_card([{"event": "step", "ts": now - 90000, "plan_ms": 500}], now - 3600)

    events = [
        {"event": "step", "ts": now - 30, "plan_ms": 800, "frame_bytes": 100000},
        {"event": "step", "ts": now - 20, "plan_ms": 1200, "frame_bytes": 120000},
        {"event": "task", "ts": now - 10, "requests": 3, "upload_bytes": 2 * 1048576, "outcome": "completed"},
        {"event": "task", "ts": now - 90000, "requests": 99, "upload_bytes": 99 * 1048576, "outcome": "cancelled"},
    ]
    card = build_usage_card(events, now - 3600)
    assert "今日任务 1" in card and "步骤 2" in card and "模型请求 3" in card
    assert "上传约 2.00 MB" in card
    assert "规划 p50" in card
    assert "结果：completed 1" in card and "cancelled" not in card

    # Fallback estimates when task-level requests/upload_bytes are absent.
    steps_only = [
        {"event": "step", "ts": now - 5, "plan_ms": 650, "frame_bytes": 1048576},
        {"event": "step", "ts": now - 4, "plan_ms": 750, "frame_bytes": 1048576},
    ]
    card2 = build_usage_card(steps_only, now - 3600)
    assert "模型请求 2" in card2 and "上传约 2.68 MB" in card2


def test_usage_command_detection_and_handler(monkeypatch):
    from deepdive.client.app import is_usage_command

    assert is_usage_command("用量")
    assert is_usage_command("查看用量")
    assert is_usage_command("今天用了多少？")
    assert not is_usage_command("帮我打开用量统计页面")

    class Client:
        def plan(self, payload, timeout=80):
            raise AssertionError("usage command must not call planner")

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller.telemetry.events.append(
        {"event": "task", "ts": time.time(), "requests": 2, "upload_bytes": 1048576, "outcome": "completed"}
    )
    controller.telemetry.events.append({"event": "step", "ts": time.time(), "plan_ms": 900, "frame_bytes": 500000})
    controller._handle_user_text("用量", None, "text")
    assert controller.task_q.empty()
    card = [c for c in bridge.callouts if c.get("title") == "今日用量"][-1]
    assert "今日任务 1" in card["text"] and "模型请求 2" in card["text"]
    assert any("今日用量" in s for s in bridge.statuses)

    controller._handle_help()
    assert "用量" in bridge.callouts[-1]["text"]
