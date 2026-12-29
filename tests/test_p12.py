"""P12 regression tests: usage help command and versioned diagnostics."""
from __future__ import annotations

import runpy
from pathlib import Path

from deepdive import __version__
from deepdive.client.app import is_help_command

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_help_command_parsing():
    assert is_help_command("帮助")
    assert is_help_command("help")
    assert is_help_command("使用说明")
    assert not is_help_command("帮我打开帮助文档")
    assert not is_help_command("教我怎么用这个软件")


def test_help_command_shows_usage_card_without_model_call(monkeypatch):
    class Client:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            return {}

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    controller._handle_user_text("帮助", None, "text")
    cards = [c for c in bridge.callouts if "DeepDive 使用帮助" in str(c.get("title", ""))]
    assert len(cards) == 1
    card = cards[0]
    assert f"v{__version__}" in card["title"]
    text = card["text"]
    assert "圈选讲解" in text and "alt+d" in text
    assert "停" in text and "确认" in text and "自检" in text
    assert client.calls == 0
    assert controller.task_q.empty()
    assert any("使用帮助" in s for s in bridge.statuses)


def test_diagnostics_includes_version(monkeypatch):
    class Client:
        def health(self, timeout=5.0):
            return {"model": "mock", "api_configured": True}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller.client = Client()
    controller._handle_diagnose()
    card = [c for c in bridge.callouts if c.get("title") == "DeepDive 自检"][-1]
    assert f"DeepDive v{__version__}" in card["text"]
