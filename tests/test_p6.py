"""P6 regression tests: session commands (sleep/wake), diagnostics, tray-related events."""
from __future__ import annotations

import runpy
import threading
import time
from pathlib import Path

from deepdive.client.app import (
    is_diagnose_command,
    is_sleep_command,
    is_wake_command,
)

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_session_command_parsing():
    assert is_sleep_command("休眠")
    assert is_sleep_command("关闭麦克风")
    assert is_sleep_command("静音")
    assert not is_sleep_command("打开设置")
    assert is_wake_command("唤醒")
    assert is_wake_command("打开麦克风")
    assert not is_wake_command("打开麦克风设置")  # longer task is not a session command
    assert is_diagnose_command("诊断")
    assert is_diagnose_command("自检")
    assert not is_diagnose_command("自我介绍一下")


def test_sleep_and_wake_commands(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    assert controller.awake is True and controller.audio.awake is True
    controller._handle_user_text("休眠", None, "text")
    assert controller.awake is False and controller.audio.awake is False
    assert any("休眠" in s for s in bridge.statuses[-3:])
    assert controller.task_q.empty()

    controller._handle_user_text("唤醒", None, "text")
    assert controller.awake is True and controller.audio.awake is True
    assert controller.task_q.empty()

    # Sleep while a task confirmation is pending cancels it cleanly.
    class SensitiveClient:
        def plan(self, payload, timeout=80):
            return {"addressed": True, "done": True, "sensitive": True, "speak": "确认",
                    "actions": [{"act": "click", "x": 100, "y": 100}]}

    controller2, bridge2, _ink2 = _MAKE(monkeypatch, SensitiveClient())
    controller2._run_task("删除文件", {"addressee_hint": "force"})
    assert controller2._has_pending_confirm()
    controller2._handle_user_text("关闭麦克风", None, "text")
    assert not controller2._has_pending_confirm()
    assert controller2.awake is False


def test_diagnose_command_shows_local_status_without_model_call(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def __init__(self):
            self.health_calls = []
            self.plan_calls = 0

        def health(self, timeout=5.0):
            self.health_calls.append(timeout)
            return {"model": "deepseek-mock", "api_configured": True}

        def plan(self, payload, timeout=80):
            self.plan_calls += 1
            return {}

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    controller.client = client
    monkeypatch.setattr(app_mod, "is_trusted", lambda: True)

    controller._handle_user_text("自检", None, "text")
    cards = [c for c in bridge.callouts if c.get("title") == "DeepDive 自检"]
    assert len(cards) == 1
    text = cards[0]["text"]
    assert "模型网关: OK" in text and "deepseek-mock" in text
    assert "辅助功能 ✓" in text
    assert "端侧语音" in text and "会话: 唤醒" in text
    assert client.health_calls == [2.0]
    assert client.plan_calls == 0
    assert controller.task_q.empty()

    # Gateway failure is reported as a diagnostic line, not a crash.
    class DownClient:
        def health(self, timeout=5.0):
            raise RuntimeError("offline")

    controller.client = DownClient()
    controller._handle_user_text("诊断", None, "text")
    cards = [c for c in bridge.callouts if c.get("title") == "DeepDive 自检"]
    assert len(cards) == 2 and "模型网关: 不可用" in cards[-1]["text"]


def test_event_loop_handles_tray_memory_and_diagnose_events(monkeypatch):
    import deepdive.client.app as app_mod

    class Mem:
        def __init__(self):
            self.items = ["12:00 [MockApp] 任务 → 完成"]
            self.cleared = 0

        def recent(self, limit=5, max_age_s=3600):
            return list(self.items[-limit:])

        def add_event(self, **kw):
            pass

        def clear(self):
            self.cleared += 1
            self.items.clear()

    class Client:
        def health(self, timeout=5.0):
            return {"model": "mock", "api_configured": True}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller.client = Client()
    controller.memory = Mem()
    monkeypatch.setattr(app_mod, "is_trusted", lambda: False)
    t = threading.Thread(target=controller._event_loop, daemon=True)
    t.start()
    try:
        controller.event_q.put(("memory_show", None))
        assert _wait(bridge, "近期记忆")
        controller.event_q.put(("memory_reset", None))
        assert _wait_until(lambda: controller.memory.cleared == 1, 1.0)
        controller.event_q.put(("diagnose", None))
        assert _wait(bridge, "DeepDive 自检")
    finally:
        controller._worker_stop.set()
        t.join(timeout=1.0)


def _wait(bridge, title: str, timeout: float = 1.0) -> bool:
    return _wait_until(lambda: any(c.get("title") == title for c in bridge.callouts), timeout)


def _wait_until(pred, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()
