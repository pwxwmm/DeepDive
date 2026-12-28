"""P2 regression tests: planner capability cache/error classes, telemetry, outcomes, memory retention."""
from __future__ import annotations

import asyncio
import json
import runpy
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

import deepdive.planner as planner
from deepdive.config import CONFIG
from deepdive.metrics import Telemetry
from deepdive.protocol import PlanRequest, ScreenContext

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _req() -> PlanRequest:
    return PlanRequest(frame_b64="AAAA", user_text="打开计算器", context=ScreenContext(screen_w=1440, screen_h=900))


def _ok_response(payload: dict | None = None) -> httpx.Response:
    content = json.dumps(
        payload
        or {"addressed": True, "done": True, "sensitive": False, "speak": "", "actions": []}
    )
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_planner_capability_cache_avoids_repeated_schema_retries(monkeypatch, tmp_path):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        rf = (body.get("response_format") or {}).get("type")
        if rf == "json_schema":
            return httpx.Response(400, json={"error": {"message": "json_schema unsupported"}})
        return _ok_response()

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(planner, "_async_client", client)
    monkeypatch.setattr(CONFIG, "api_base", "https://mock.example/v1")
    monkeypatch.setattr(CONFIG, "model", "mock-model")
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    planner.reset_capability_cache()
    try:
        req = _req()
        step = asyncio.run(planner.plan_step_async(req))
        assert step.addressed is True
        # full json_schema -> 400, mid json_schema -> 400, minimal json_object -> 200
        assert len(seen) == 3
        assert [s["response_format"]["type"] for s in seen] == ["json_schema", "json_schema", "json_object"]
        # cached for the same endpoint+model: second call is ONE request only
        seen.clear()
        asyncio.run(planner.plan_step_async(req))
        assert len(seen) == 1
        assert seen[0]["response_format"]["type"] == "json_object"
        # persisted to disk; reloading cache still uses the verified variant
        caps_file = tmp_path / "planner_caps.json"
        assert caps_file.is_file()
        planner.reset_capability_cache()
        seen.clear()
        asyncio.run(planner.plan_step_async(req))
        assert len(seen) == 1
    finally:
        asyncio.run(client.aclose())


@pytest.mark.parametrize(
    "kind",
    ["auth", "network", "bad_json", "server_error"],
)
def test_planner_error_classes_do_not_multiply_requests(monkeypatch, tmp_path, kind):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if kind == "auth":
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        if kind == "network":
            raise httpx.ConnectError("offline")
        if kind == "bad_json":
            return httpx.Response(200, json={"choices": [{"message": {"content": "not json at all"}}]})
        return httpx.Response(503, json={"error": {"message": "busy"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(planner, "_async_client", client)
    monkeypatch.setattr(CONFIG, "api_base", "https://mock.example/v1")
    monkeypatch.setattr(CONFIG, "model", "mock-model")
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    planner.reset_capability_cache()
    try:
        with pytest.raises(planner.ModelError):
            asyncio.run(planner.plan_step_async(_req()))
        assert calls["n"] == 1, f"{kind} should not retry across payload variants"
    finally:
        asyncio.run(client.aclose())


def test_telemetry_step_task_fields_and_completed_outcome(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "完成",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "讲解文字" * 10}],
                "_latency_ms": 123.4,
            }

    controller, bridge, ink = _MAKE(monkeypatch, Client())
    controller._run_task("讲解这个界面", {"addressee_hint": "force"})
    events = controller.telemetry.events
    steps = [e for e in events if e.get("event") == "step"]
    tasks = [e for e in events if e.get("event") == "task"]
    assert len(steps) == 1
    st = steps[0]
    assert st["outcome"] == "completed"
    assert st["gateway_ms"] == 123.4
    assert st["plan_token"] == controller._plan_token
    assert st["frame_id"] >= 1 and st["frame_bytes"] > 0
    assert st["screen_w"] == 1440 and st["screen_h"] == 900
    assert st["capture_ms"] >= 0 and st["context_ms"] >= 0 and st["plan_ms"] >= 0
    assert st["action_count"] == 1 and st["actions"] == ["callout"]
    assert "user_text" not in st and "text" not in st  # telemetry carries no instruction content
    assert len(tasks) == 1 and tasks[0]["outcome"] == "completed"
    assert controller.memory.events[0]["summary"].startswith("完成")


def test_max_steps_outcome_does_not_claim_completed(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": False, "sensitive": False, "speak": "继续中",
                "actions": [{"act": "wait", "ms": 1}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    monkeypatch.setattr(app_mod.CONFIG, "max_steps", 2)
    controller._run_task("多步任务", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks and tasks[-1]["outcome"] == "max_steps"
    assert len(steps) == 2
    assert controller.memory.events and controller.memory.events[-1]["summary"].startswith("[max_steps]")
    assert any("任务尚未完成" in str(c.get("title", "")) for c in bridge.callouts)


def test_action_failure_stops_task_and_marks_outcome(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "已完成",
                "actions": [{"act": "click", "x": 200, "y": 200}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller.executor.execute_batch = lambda actions, w=None, h=None: [
        {"act": "click", "ok": False, "error": "foreground app changed"}
    ]
    controller._run_task("点击按钮", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["outcome"] == "action_failed"
    assert steps[-1]["outcome"] == "action_failed"
    assert controller.memory.events[-1]["summary"].startswith("[action_failed]")
    assert any("操作未完成" in str(c.get("title", "")) for c in bridge.callouts)


def test_memory_retention_clear_and_disable(monkeypatch, tmp_path):
    from deepdive.client.memory import MemoryStore

    monkeypatch.setattr(CONFIG, "memory_enabled", True)
    monkeypatch.setattr(CONFIG, "memory_days", 7.0)
    store = MemoryStore(db_path=tmp_path / "memory.db")
    store.add_event("任务一", "App", "Win", "完成")
    old_ts = time.time() - 8 * 86400
    store._conn.execute(
        "INSERT INTO events (ts, user_text, app, window, summary, actions) VALUES (?, ?, ?, ?, ?, ?)",
        (old_ts, "过期任务", "App", "Win", "old", ""),
    )
    store._conn.commit()
    store.add_event("任务二", "App", "Win", "完成")  # triggers retention prune
    recent = store.recent(limit=10, max_age_s=3600)
    assert all("过期任务" not in r for r in recent)
    assert any("任务二" in r for r in recent)
    store.clear()
    assert store.recent(limit=10, max_age_s=3600) == []
    monkeypatch.setattr(CONFIG, "memory_enabled", False)
    store.add_event("任务三", "App", "Win", "完成")
    assert store.recent(limit=10, max_age_s=3600) == []
    store.close()


def test_metrics_report_script(tmp_path):
    p = tmp_path / "metrics.jsonl"
    tel = Telemetry(p, enabled=True)
    tel.record({"event": "step", "capture_ms": 100, "context_ms": 20, "plan_ms": 900, "gateway_ms": 800,
                "execute_ms": 50, "settle_ms": 300, "step_total_ms": 1370, "outcome": "completed",
                "frame_bytes": 100000, "action_count": 1, "actions": ["click"]})
    tel.record({"event": "step", "capture_ms": 120, "context_ms": 25, "plan_ms": 1200, "gateway_ms": 1100,
                "execute_ms": 60, "settle_ms": 300, "step_total_ms": 1705, "outcome": "continue",
                "frame_bytes": 120000, "action_count": 1, "actions": ["open_app"]})
    tel.record({"event": "task", "task_id": 1, "outcome": "completed", "steps_executed": 1})
    r = subprocess.run(
        [sys.executable, str(Path(__file__).parents[1] / "scripts" / "metrics_report.py"), "--path", str(p), "--json"],
        capture_output=True, text=True, timeout=20,
    )
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["steps"] == 2 and data["tasks"] == 1
    assert data["step_outcomes"]["completed"] == 1
    assert data["stages_ms"]["plan_ms"]["n"] == 2
    assert data["stages_ms"]["plan_ms"]["p50"] in (900, 1200)
