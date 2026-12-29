"""P31 regression tests: no-progress (empty actions + not done) guard stops clarification loops."""
from __future__ import annotations

import runpy
from pathlib import Path

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_clarification_reply_stops_after_one_request(monkeypatch):
    class Client:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            return {
                "addressed": True,
                "done": False,
                "sensitive": False,
                "speak": "您说的“小码”是指什么？请再说一遍。",
                "actions": [],
            }

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    controller._run_task("苹果把小码", {"addressee_hint": "force"})
    assert client.calls == 1  # never loops to max_steps
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["outcome"] == "clarified"
    assert steps[-1]["outcome"] == "clarified"
    assert controller.executor.calls == []
    card = [c for c in bridge.callouts if c.get("title") == "需要补充说明"][-1]
    assert "小码" in card["text"]
    assert controller.memory.events[-1]["summary"].startswith("[clarified]")


def test_empty_speak_and_not_done_stops_with_no_actions_outcome(monkeypatch):
    class Client:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            return {
                "addressed": True,
                "done": False,
                "sensitive": False,
                "speak": "",
                "actions": [],
            }

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    controller._run_task("无动作", {"addressee_hint": "force"})
    assert client.calls == 1
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "no_actions"
    assert any("模型没有给出可执行动作" in str(c.get("text", "")) for c in bridge.callouts)
    assert controller.memory.events[-1]["summary"].startswith("[no_actions]")


def test_prompt_requires_done_true_for_clarification():
    from deepdive.prompts import DEEPDIVE_SYSTEM_ANNOTATE, DEEPDIVE_SYSTEM_CONTROL

    for prompt in (DEEPDIVE_SYSTEM_CONTROL, DEEPDIVE_SYSTEM_ANNOTATE):
        assert "NO-OP CLARIFICATION" in prompt
        assert "NEVER return done=false with empty actions" in prompt


def test_empty_actions_done_true_still_completes(monkeypatch):
    class Client:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            return {
                "addressed": True,
                "done": True,
                "sensitive": False,
                "speak": "已完成",
                "actions": [],
            }

    client = Client()
    controller, _bridge, _ink = _MAKE(monkeypatch, client)
    controller._run_task("说明一下", {"addressee_hint": "force"})
    assert client.calls == 1
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "completed"
