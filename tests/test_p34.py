"""P34 regression tests: conversational replies (done + speak + no actions) show a reply card."""
from __future__ import annotations

import runpy
from pathlib import Path

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_conversational_reply_shows_readable_card(monkeypatch):
    class Client:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            return {
                "addressed": True,
                "done": True,
                "sensitive": False,
                "speak": "你好，我在。需要我做什么？",
                "actions": [],
            }

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    controller._run_task("你好", {"addressee_hint": "force"})
    assert client.calls == 1
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "completed"
    cards = [c for c in bridge.callouts if c.get("title") == "DeepDive 回复"]
    assert len(cards) == 1
    assert "你好，我在" in cards[0]["text"]
    assert cards[0]["duration_ms"] >= 5000
    assert any("你好，我在" in t for t in bridge.toasts)


def test_actions_with_done_do_not_add_extra_reply_card(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True,
                "done": True,
                "sensitive": False,
                "speak": "完成",
                "actions": [{"act": "callout", "x": 300, "y": 300, "title": "讲解", "text": "卡片内容" * 10}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller._run_task("讲解", {"addressee_hint": "force"})
    assert not any(c.get("title") == "DeepDive 回复" for c in bridge.callouts)
