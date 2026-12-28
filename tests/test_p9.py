"""P9 regression tests: screen-permission preflight, voiceprint calibration toast, click hover."""
from __future__ import annotations

import runpy
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from deepdive.config import CONFIG

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_capture_preflight_blocks_without_screen_permission(monkeypatch):
    from deepdive.client import capture as cap

    calls = {"run": 0}
    monkeypatch.setattr(cap, "screen_capture_allowed", lambda: False)
    monkeypatch.setattr(cap.subprocess, "run", lambda *a, **k: calls.__setitem__("run", calls["run"] + 1))
    try:
        cap.screenshot_image()
        raised = False
    except RuntimeError as e:
        raised = True
        assert "屏幕录制" in str(e)
    assert raised is True
    assert calls["run"] == 0  # never invoked screencapture


def test_voiceprint_calibration_transition_shows_toast_and_telemetry(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "讲解内容" * 8}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())

    class FakeVP:
        def __init__(self):
            self.is_calibrated = False

    vp = FakeVP()
    controller.audio.engine.voiceprint = vp
    controller.audio.confirm_owner = lambda emb: setattr(vp, "is_calibrated", True)
    emb = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    controller._run_task(
        "打开计算器",
        {"addressee_hint": "force", "voiceprint_zone": "learning", "in_call_app": False, "_emb": emb},
    )
    assert any("主人声纹已自动校准" in t for t in bridge.toasts)
    assert any(e.get("event") == "voiceprint" and e.get("outcome") == "calibrated" for e in controller.telemetry.events)

    # Already calibrated -> no duplicate calibration toast on next interaction.
    before = sum(1 for t in bridge.toasts if "主人声纹已自动校准" in t)
    controller._run_task(
        "打开计算器",
        {"addressee_hint": "force", "voiceprint_zone": "owner", "in_call_app": False, "_emb": emb},
    )
    after = sum(1 for t in bridge.toasts if "主人声纹已自动校准" in t)
    assert after == before


def test_glide_to_same_position_still_applies_hover(monkeypatch):
    import deepdive.client.executor as exmod

    monkeypatch.setattr(exmod, "CGEventCreateMouseEvent", lambda src, t, pt, b: ("mouse", t, pt, b))
    monkeypatch.setattr(exmod, "CGEventCreate", lambda src: None)
    monkeypatch.setattr(exmod, "CGEventGetLocation", lambda ev: SimpleNamespace(x=10.0, y=10.0))
    monkeypatch.setattr(exmod, "CGWarpMouseCursorPosition", lambda pt: None)
    monkeypatch.setattr(CONFIG, "click_animate", True)
    monkeypatch.setattr(CONFIG, "click_hover_ms", 25)
    ex = exmod.MacExecutor()
    sleeps = []
    posts = []
    monkeypatch.setattr(ex, "_sleep", lambda s: sleeps.append(s) or True)
    monkeypatch.setattr(ex, "_post", lambda ev: posts.append(ev))
    ex.glide_to(10, 10)
    assert sleeps == [0.025]
    assert not any(ev[1] == exmod.kCGEventMouseMoved for ev in posts)  # no glide events needed
