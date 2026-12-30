"""P43 regression tests: product polish fixes from the verified offline review."""
from __future__ import annotations

import copy
import os
import runpy
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import app as app_mod  # noqa: E402
from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import (  # noqa: E402
    CommandDockWindow,
    ControlCenterWindow,
    DeepDiveHub,
    OverlayBridge,
)
from deepdive.config import CONFIG  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


class _Gateway:
    def __init__(self):
        self.chats = []
        self.plans = []
        self.result = dict(addressed=True, done=True, actions=[], speak="模拟回复")

    def health(self, **kwargs):
        return dict(api_configured=True, api_key_configured=True)

    def chat(self, payload, **kwargs):
        self.chats.append(copy.deepcopy(payload))
        return {"reply": "模拟回答"}

    def plan(self, payload, **kwargs):
        self.plans.append(copy.deepcopy(payload))
        return dict(self.result)


def _submit(ctrl, text):
    ctrl._handle_user_text(text, None, "text")
    if ctrl.task_q.empty():
        return
    _, text, _, meta = ctrl.task_q.get_nowait()
    ctrl._begin_busy()
    try:
        ctrl._run_task(text, meta)
    finally:
        ctrl._finish_busy()


def test_call_routing_rejects_conversational_false_positives():
    assert app_mod.call_needs_vision("你好呀") is False
    assert app_mod.call_needs_vision("什么是搜索引擎？") is False
    assert app_mod.call_needs_vision("不要打开任何应用，只讲原理") is False
    assert app_mod.call_needs_vision("如何保存体力？") is False
    assert app_mod.call_needs_vision("打开计算器") is True
    assert app_mod.call_needs_vision("帮我把计算器打开") is True
    assert app_mod.call_needs_vision("帮我看下这个报错") is True


def test_call_mode_single_telemetry_and_memory_clear(monkeypatch):
    ctrl, _bridge, _ink = _MAKE(monkeypatch, _Gateway())
    gw = _Gateway()
    ctrl.client = gw
    monkeypatch.setattr(ctrl, "_speak", lambda _t: None)
    ctrl._handle_call_start()
    try:
        _submit(ctrl, "记下我的临时代号橙子七号")
        task_events = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
        assert len(task_events) == 1
        assert task_events[0]["requests"] == 1
        for e in ctrl.telemetry.events:
            e.setdefault("ts", time.time())
        stats = ctrl._today_usage_stats()
        assert stats["tasks"] == 1 and stats["requests"] == 1
        assert len(gw.chats) == 1 and len(ctrl.call_chat_history) == 2
        assert any(m.get("role") == "user" and "橙子七号" in m.get("content", "")
                   for m in gw.chats[0]["history"] + [{"role": "user", "content": "记下我的临时代号橙子七号"}])

        ctrl._handle_user_text("清除记忆", None, "text")
        assert ctrl.history == [] and ctrl.call_chat_history == []
        _submit(ctrl, "我的代号是什么")
        assert len(gw.chats) == 2
        assert "橙子七号" not in str(gw.chats[-1]["history"])
    finally:
        ctrl._handle_call_hangup()


def test_call_hangup_drains_queue_and_discards_late_reply(monkeypatch):
    gw = _Gateway()
    ctrl, _bridge, _ink = _MAKE(monkeypatch, gw)
    ctrl.client = gw
    spoken: list[str] = []
    monkeypatch.setattr(ctrl, "_speak", spoken.append)

    ctrl._handle_call_start()
    ctrl._handle_user_text("你好呀", None, "text")
    ctrl._handle_call_hangup()
    assert ctrl.task_q.empty() and ctrl.call_active is False and ctrl.awake is False
    # A worker starting after hangup must find no queued call task.
    worker = threading.Thread(target=ctrl._worker_loop, daemon=True)
    worker.start()
    time.sleep(0.12)
    ctrl._worker_stop.set()
    worker.join(1.0)
    assert gw.chats == [] and gw.plans == []

    # Reply arriving after hangup must not be spoken or stored in call history.
    gw2 = _Gateway()
    ctrl2, _b2, _i2 = _MAKE(monkeypatch, gw2)
    ctrl2.client = gw2
    spoken2: list[str] = []
    monkeypatch.setattr(ctrl2, "_speak", spoken2.append)

    def finish_after_hangup(payload, **kwargs):
        ctrl2._handle_call_hangup()
        return {"reply": "迟到回复"}

    monkeypatch.setattr(gw2, "chat", finish_after_hangup)
    ctrl2._handle_call_start()
    _submit(ctrl2, "你好呀")
    assert spoken2 == []
    assert ctrl2.call_chat_history == []
    task_events = [e for e in ctrl2.telemetry.events if e.get("event") == "task"]
    assert len(task_events) == 1 and task_events[0]["outcome"] == "cancelled"


def test_sensitive_action_does_not_speak_success_before_confirm(monkeypatch):
    gw = _Gateway()
    gw.result = dict(
        addressed=True,
        done=True,
        sensitive=True,
        speak="已经提交",
        actions=[{"act": "click", "x": 450, "y": 350}],
    )
    ctrl, bridge, _ink = _MAKE(monkeypatch, gw)
    ctrl.client = gw
    spoken: list[str] = []
    monkeypatch.setattr(ctrl, "_speak", spoken.append)
    _submit(ctrl, "提交这张模拟表格")
    assert ctrl._has_pending_confirm() is True
    assert spoken == []
    assert ctrl.executor.calls == []
    assert not any("已经提交" in t for t in bridge.toasts)


def test_control_center_reloads_model_on_tab_switch_and_autostart_disable(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "appearance", "light")
    monkeypatch.setattr(CONFIG, "api_base", "https://old.example/v1")
    monkeypatch.setattr(CONFIG, "model", "old-model")
    reads: list[str] = []
    remote = dict(
        api_base="https://new.example/v1",
        model="new-model",
        api_key_configured=True,
        api_key_hint="••••1234",
        source="model.json",
    )

    class Resp:
        status_code = 200

        def json(self):
            return dict(remote)

    def fake_get(url, **kwargs):
        reads.append(url.split("/")[-1])
        return Resp()

    monkeypatch.setattr(ov.httpx, "get", fake_get)
    bridge = OverlayBridge()
    w = ControlCenterWindow(bridge)
    monkeypatch.setattr(w, "_present", lambda idx: w._switch_tab(idx))
    w.show_settings()
    assert reads == []
    w._nav_buttons[0].click()
    assert reads == ["model"]
    assert w.base_edit.text() == "https://new.example/v1" and w.model_edit.text() == "new-model"
    w.show_config()
    assert reads == ["model", "model"]

    # Disabling autostart: set_enabled returns the resulting enabled state (False).
    state = {"enabled": True}
    toasts: list[str] = []
    bridge.toast_requested.connect(lambda d: toasts.append(str(d.get("text", ""))))

    def fake_is_enabled(path=None):
        return state["enabled"]

    def fake_set_enabled(enabled, **kw):
        state["enabled"] = bool(enabled)
        return bool(enabled)

    monkeypatch.setattr(ov.autostart, "is_enabled", fake_is_enabled)
    monkeypatch.setattr(ov.autostart, "set_enabled", fake_set_enabled)
    w._load_settings_values()
    assert w.autostart.isChecked() is True
    w.autostart.click()
    app.processEvents()
    assert state["enabled"] is False
    assert w.autostart.isChecked() is False
    assert any("已关闭登录自启" in t for t in toasts)
    assert not any("设置登录自启失败" in t for t in toasts)


def test_dock_hidden_still_accepts_text_and_mute_status_consistent(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "show_control_bar", True)
    bridge = OverlayBridge()
    dock = CommandDockWindow(bridge)
    submitted: list[str] = []
    bridge.text_submitted.connect(submitted.append)
    dock.show()
    bridge.show_control_bar_changed.emit(False)
    app.processEvents()
    assert dock.isVisible() is False
    bridge.request_text_input()
    app.processEvents()
    assert dock.isVisible() is True
    dock.edit.setText("临时指令")
    enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    assert dock.eventFilter(dock.edit, enter) is True
    app.processEvents()
    assert submitted == ["临时指令"]
    assert dock.isVisible() is False

    hub = DeepDiveHub(bridge)
    bridge.status_changed.emit("通话已静音 · 点击取消静音")
    app.processEvents()
    assert "已静音" in hub.btn_awake.text()
    assert hub._awake is False
    assert "静音" in hub.status_label.text()
    assert dock.btn_listen.text() == "唤醒"


def test_startup_missing_model_does_not_mark_onboarded(monkeypatch, tmp_path):
    class Client:
        def health(self, timeout=5.0):
            return {"model": "mock", "api_configured": False}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    monkeypatch.setattr(app_mod, "is_trusted", lambda: True)
    monkeypatch.setattr(app_mod, "screen_capture_ok", lambda: True)
    calls: list[int] = []
    controller.on_model_config_required = lambda: calls.append(1)
    controller._startup_checks()
    titles = [c.get("title") for c in bridge.callouts]
    assert titles == ["DeepDive 需要配置模型"]
    assert calls == [1]
    assert not (tmp_path / ".onboarded").exists()


def test_hub_header_has_visible_control_panel_button(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "appearance", "light")
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    requested: list[int] = []
    bridge.model_config_requested.connect(lambda: requested.append(1))
    assert hub.btn_control.text() == "控制面板"
    assert hub.btn_control.isVisibleTo(hub)
    hub.btn_control.click()
    assert requested == [1]
    hub.btn_settings.click()
    assert len(requested) == 1


def test_buttons_have_pressed_feedback_styles(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "appearance", "light")
    bridge = OverlayBridge()
    dock = CommandDockWindow(bridge)
    hub = DeepDiveHub(bridge)
    cc = ControlCenterWindow(bridge)
    assert "QPushButton#dockBtn:pressed" in dock.styleSheet()
    assert "QPushButton#dockStop:pressed" in dock.styleSheet()
    assert "QPushButton#callBtn:pressed" in hub.styleSheet()
    assert "QPushButton#cpPrimary:pressed" in cc.styleSheet()
    assert "QPushButton#cpPill:pressed" in cc.styleSheet()


def test_hub_overview_quick_actions(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "appearance", "light")
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    actions: list[str] = []
    bridge.hub_action.connect(actions.append)
    bridge.status_changed.emit("DeepDive 已休眠 (⌥S 唤醒)")
    app.processEvents()
    assert hub.btn_quick_sleep.text() == "唤醒"
    hub.btn_quick_sleep.click()
    hub.btn_quick_pause.click()
    hub.btn_quick_stop.click()
    hub.btn_quick_end.click()
    assert actions == ["awake", "pause_toggle", "escape", "end_session"]
    bridge.status_changed.emit("DeepDive 聆听中")
    bridge.paused_changed.emit(True)
    app.processEvents()
    assert hub.btn_quick_sleep.text() == "休眠"
    assert hub.btn_quick_pause.text() == "继续"
    assert "QPushButton#quickBtn:pressed" in hub.styleSheet()
    assert "QPushButton#quickDanger:pressed" in hub.styleSheet()
