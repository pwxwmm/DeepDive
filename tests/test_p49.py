"""P49: product timeline visibility and explicit mode-switch guidance."""
from __future__ import annotations

import copy
import os
import runpy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import app as app_mod  # noqa: E402
from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import DeepDiveHub, OverlayBridge, format_agent_activity  # noqa: E402
from deepdive.config import CONFIG  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


class _SensitiveClient:
    def plan(self, payload, timeout=80):
        return {
            "addressed": True,
            "done": True,
            "sensitive": True,
            "speak": "请确认",
            "actions": [{"act": "click", "x": 400, "y": 300}],
        }


def test_agent_event_timeline_maps_to_user_facing_lines_without_sensitive_data():
    events = [
        {"type": "run_started", "profile": "control", "goal_chars": 99},
        {"type": "permission", "tool": "desktop.execute_batch", "effect": "ask", "reason": "secret reason"},
        {"type": "permission", "tool": "desktop.execute_batch", "effect": "allow", "confirmed": True},
        {"type": "tool_started", "tool": "desktop.execute_batch", "arg_keys": ["actions", "ctx"]},
        {"type": "tool_finished", "tool": "desktop.execute_batch", "ok": True},
        {"type": "subagent_started", "role": "verify"},
        {"type": "verification", "verified": True},
        {"type": "run_finished", "outcome": "completed"},
    ]
    lines = format_agent_activity(events, limit=10)
    texts = [t for t, _ in lines]
    assert texts[0] == "开始处理任务"
    assert "需要你确认高风险操作" in texts
    assert "已收到你的原生确认，允许执行" in texts
    assert texts[5] == "验证子任务开始"
    assert texts[6] == "观察到动作相关变化"
    assert texts[-1] == "已完成并验证"
    assert "secret" not in str(lines)
    assert format_agent_activity([{"type": "run_finished", "outcome": "completed_unverified"}])[0][0] == "已执行，但结果未验证"
    assert format_agent_activity([{"type": "run_finished", "outcome": "mode_blocked"}])[0][1] == "warn"


def test_hub_renders_sanitized_agent_activity_timeline(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ov, "_system_is_light", lambda: True)
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    assert hub.activity_label.text() == "尚无任务活动"
    bridge.agent_activity.emit([
        {"type": "run_started"},
        {"type": "tool_started", "tool": "desktop.execute_batch"},
        {"type": "run_finished", "outcome": "completed_unverified"},
    ])
    html = hub.activity_label.text()
    assert "开始处理任务" in html
    assert "准备执行桌面动作" in html
    assert "已执行，但结果未验证" in html
    assert hub.activity_mode_hint.text() in ("对话 · 不看屏", "看屏 · 不操作", "操作 · 可执行")


def test_parse_mode_commands_and_switch_updates_settings(monkeypatch, tmp_path):
    assert app_mod.parse_mode_command("切换到操作模式") == "control"
    assert app_mod.parse_mode_command("请切换到看屏模式") == "view"
    assert app_mod.parse_mode_command("对话模式") == "chat"
    assert app_mod.parse_mode_command("打开设置面板") is None

    ctrl, bridge, _ink = _MAKE(monkeypatch, object())
    monkeypatch.setattr(CONFIG, "interaction_mode", "chat")
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    ctrl._handle_user_text("切换到操作模式", None, "text")
    assert CONFIG.interaction_mode == "control"
    assert "已切换到操作模式" in bridge.statuses[-1] if bridge.statuses else True
    assert any("操作模式" in t for t in bridge.toasts)
    ctrl._handle_user_text("看屏模式", None, "text")
    assert CONFIG.interaction_mode == "view"


def test_switching_away_from_control_cancels_pending_confirm(monkeypatch, tmp_path):
    ctrl, _bridge, _ink = _MAKE(monkeypatch, _SensitiveClient())
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    ctrl._run_task("提交表单", {"addressee_hint": "force"})
    assert ctrl._has_pending_confirm()
    run_id = ctrl._pending_confirm_state["agent_run_id"]
    ctrl._handle_user_text("对话模式", None, "text")
    assert CONFIG.interaction_mode == "chat"
    assert not ctrl._has_pending_confirm()
    assert ctrl.agent_runtime.sessions.get(run_id).status == "cancelled"
    assert ctrl.agent_runtime.authorize(run_id, "desktop.execute_batch", confirmed=True).effect == "deny"


def test_controller_emits_only_sanitized_agent_activity(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "一段足够长的讲解卡片内容用于测试时间线。"}],
            }

    ctrl, bridge, _ink = _MAKE(monkeypatch, Client())
    ctrl._run_task("秘密指令正文不应进时间线", {"addressee_hint": "force"})
    events = list(ctrl._last_agent_activity)
    assert events
    serialized = str(events)
    assert "秘密指令正文" not in serialized
    assert "一段足够长" not in serialized
    types = [e["type"] for e in events]
    assert "run_started" in types and "run_finished" in types
    assert any(e["type"] == "permission" and e.get("effect") == "allow" for e in events)
