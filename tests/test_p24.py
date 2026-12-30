"""P24 regression tests: first-run permission guide and one-time welcome card."""
from __future__ import annotations

import runpy
from pathlib import Path

from deepdive import __version__
from deepdive.config import CONFIG

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_permission_guide_builder():
    from deepdive.client.app import build_permission_guide, build_welcome_card

    assert build_permission_guide(True, True) is None
    assert build_permission_guide(True, None) is None  # unknown screen state does not nag
    guide = build_permission_guide(False, False)
    assert guide is not None
    title, text = guide
    assert "系统授权" in title
    assert "1. 辅助功能 ✗" in text and "2. 屏幕录制 ✗" in text and "3. 麦克风" in text
    assert "重启" in text
    guide2 = build_permission_guide(True, False)
    assert guide2 is not None and "1. 辅助功能 ✓" in guide2[1] and "2. 屏幕录制 ✗" in guide2[1]
    card = build_welcome_card()
    assert "⌥D" in card and "⌥T" in card and "查找记忆" in card
    assert f"v{__version__}" not in card  # version is added by the title only


def test_startup_checks_permission_guide_then_one_time_welcome(monkeypatch, tmp_path):
    import deepdive.client.app as app_mod
    from deepdive.client import permissions

    class Client:
        def health(self, timeout=5.0):
            return {"model": "mock", "api_configured": True}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    marker = tmp_path / ".onboarded"
    assert not marker.exists()

    monkeypatch.setattr(app_mod, "is_trusted", lambda: False)
    monkeypatch.setattr(app_mod, "screen_capture_ok", lambda: False)
    monkeypatch.setattr(permissions, "snapshot", lambda: {"accessibility": "missing", "screen": "missing", "microphone": "unknown"})
    # Startup never nags for permissions: first healthy startup shows 3-step onboarding.
    controller._startup_checks()
    card = bridge.callouts[-1]
    assert f"DeepDive 已就绪 · v{__version__}" in card["title"]
    assert "3 步开始" in card["text"] and "查找记忆" in card["text"]
    assert marker.exists()
    assert not any("系统授权" in str(c.get("title", "")) for c in bridge.callouts)

    # Permissions are requested just-in-time only when entering View/Control.
    asked = []
    controller.on_permission_required = lambda: asked.append(1)
    controller._handle_user_text("对话模式", None, "text")
    assert asked == []
    controller._handle_user_text("看屏模式", None, "text")
    assert len(asked) == 1
    controller._last_permission_prompt = ("", 0.0)
    controller._handle_user_text("操作模式", None, "text")
    assert len(asked) == 2

    # Subsequent healthy startup is silent.
    before = len(bridge.callouts)
    controller._startup_checks()
    assert len(bridge.callouts) == before
