"""P51: task retry/copy recovery and persisted sanitized Agent sessions."""
from __future__ import annotations

import os
import runpy
import sqlite3
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.agent.session import SessionLog  # noqa: E402
from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import DeepDiveHub, OverlayBridge  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_failed_task_can_be_retried_and_succeeds_on_second_attempt(monkeypatch):
    class FlakyClient:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary network timeout")
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "这是一段足够长的重试成功讲解卡片内容。"}],
            }

    gw = FlakyClient()
    ctrl, bridge, _ink = _MAKE(monkeypatch, gw)
    ctrl._run_task("解释这个界面", {"addressee_hint": "force"})
    tasks = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "model_error"
    assert ctrl._last_task_outcome == "model_error"
    assert ctrl._last_task_request["text"] == "解释这个界面"
    assert "network timeout" in ctrl._last_task_error

    assert ctrl._retry_last_task() is True
    assert not ctrl.task_q.empty()
    _kind, text, _emb, meta = ctrl.task_q.get_nowait()
    assert text == "解释这个界面" and meta["addressee_hint"] == "force"
    ctrl._run_task(text, meta)
    assert gw.calls == 2
    tasks = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "completed"
    assert any("正在重试" in s for s in bridge.statuses)


def test_retry_refuses_while_busy_or_pending(monkeypatch):
    ctrl, bridge, _ink = _MAKE(monkeypatch, object())
    ctrl._last_task_request = {"text": "x", "meta": {}}
    ctrl.busy = True
    assert ctrl._retry_last_task() is False
    assert ctrl.task_q.empty()
    ctrl.busy = False
    ctrl.pending_sensitive = [{"act": "wait", "ms": 1}]
    ctrl._pending_auth = object()
    assert ctrl._retry_last_task() is False
    assert any("正在运行" in s for s in bridge.statuses)


def test_timeline_retry_and_copy_error_buttons(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ov, "_system_is_light", lambda: True)
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    actions = []
    bridge.hub_action.connect(actions.append)
    bridge.agent_activity.emit([
        {"type": "run_started"},
        {"type": "run_finished", "outcome": "completed_unverified",
         "error": "action executed but no observable screen change"},
    ])
    assert hub.btn_activity_allow.isHidden() is True
    assert hub.btn_activity_retry.isHidden() is False
    assert hub.btn_activity_copy.isHidden() is False
    hub.btn_activity_retry.click()
    assert actions == ["retry_last"]
    hub.btn_activity_copy.click()
    clip = QApplication.clipboard().text()
    assert "completed_unverified" in clip
    assert "no observable screen change" in clip
    bridge.agent_activity.emit([
        {"type": "run_started"},
        {"type": "run_finished", "outcome": "completed"},
    ])
    assert hub.btn_activity_retry.isHidden() is True
    assert hub.btn_activity_copy.isHidden() is True


def test_session_log_sqlite_roundtrip_redacts_reason_and_recovers_crash(tmp_path):
    db = tmp_path / "sessions.db"
    log = SessionLog(db)
    run = log.begin("control", goal_chars=12)
    log.event(run.run_id, "permission", tool="desktop.execute_batch", effect="ask", reason="SECRET_UI_REASON")
    log.event(run.run_id, "tool_started", tool="desktop.execute_batch", arg_keys=["actions"])
    log.finish(run.run_id, "completed")
    log.close()

    raw = db.read_bytes()
    assert b"SECRET_UI_REASON" not in raw
    loaded = SessionLog(db)
    again = loaded.get(run.run_id)
    assert again is not None and again.status == "finished"
    events = loaded.events(run.run_id)
    assert any(e.get("type") == "run_finished" and e.get("outcome") == "completed" for e in events)
    assert "SECRET_UI_REASON" not in str(events)
    assert loaded.enable_persistence(db) >= 1  # idempotent reload

    # Simulate a crash: a run row left as `running` in the DB.
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT OR REPLACE INTO agent_sessions "
        "(run_id, profile, status, created_at, finished_at, events_json, outcome) VALUES (?,?,?,?,?,?,?)",
        ("run_crashed", "control", "running", 99.0, 0.0,
         '[{"type":"run_started","profile":"control","ts":99.0}]', None),
    )
    conn.commit()
    conn.close()
    recovered = SessionLog(db)
    crashed = recovered.get("run_crashed")
    assert crashed is not None and crashed.status == "finished"
    assert any(e.get("type") == "run_finished" and e.get("outcome") == "crashed_incomplete" for e in crashed.events)
    recovered.clear_history()
    assert recovered.recent_runs(10) == []
    assert SessionLog(db).recent_runs(10) == []


def test_controller_enables_persistent_sessions_and_recovers_ui_timeline(monkeypatch, tmp_path):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "这是一段持久化会话后的讲解卡片内容。"}],
            }

    ctrl, _bridge, _ink = _MAKE(monkeypatch, Client())
    db = tmp_path / "agent_sessions.db"
    assert ctrl.enable_session_persistence(db) == 0
    ctrl._run_task("讲解这个界面", {"addressee_hint": "force"})
    assert ctrl._last_task_outcome == "completed"
    assert db.is_file()
    loaded = SessionLog(db)
    rows = loaded.recent_runs(10)
    assert len(rows) == 1 and rows[0].status == "finished"
    assert ctrl.enable_session_persistence(db) >= 1
    assert ctrl._last_agent_activity
    assert any(e.get("type") == "run_finished" for e in ctrl._last_agent_activity)
