"""P8 regression tests: click cursor glide/speed/abort, per-task telemetry aggregates."""
from __future__ import annotations

import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

from deepdive.config import CONFIG

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _fake_click_env(monkeypatch):
    import deepdive.client.executor as exmod

    monkeypatch.setattr(exmod, "CGEventCreateMouseEvent", lambda src, t, pt, b: ("mouse", t, pt, b))
    monkeypatch.setattr(exmod, "CGEventCreate", lambda src: None)
    monkeypatch.setattr(exmod, "CGEventGetLocation", lambda ev: SimpleNamespace(x=0.0, y=0.0))
    monkeypatch.setattr(exmod, "CGWarpMouseCursorPosition", lambda pt: None)
    monkeypatch.setattr(exmod, "CGEventSetIntegerValueField", lambda *a: None)
    monkeypatch.setattr(exmod.time, "sleep", lambda s: None)
    ex = exmod.MacExecutor()
    ex.set_screen(1440, 900)
    events = []
    monkeypatch.setattr(ex, "_post", lambda ev: events.append(ev))
    return ex, events, exmod


def test_click_glides_to_target_then_clicks(monkeypatch):
    monkeypatch.setattr(CONFIG, "click_animate", True)
    monkeypatch.setattr(CONFIG, "cursor_speed", 2.0)
    monkeypatch.setattr(CONFIG, "click_hover_ms", 0)
    ex, events, exmod = _fake_click_env(monkeypatch)
    ex.click(720, 450)
    moved = [e for e in events if e[1] == exmod.kCGEventMouseMoved]
    downs = [e for e in events if e[1] == exmod.kCGEventLeftMouseDown]
    ups = [e for e in events if e[1] == exmod.kCGEventLeftMouseUp]
    assert len(moved) >= 3
    assert len(downs) == 1 and len(ups) == 1
    assert moved[-1][2] == (720, 450)
    assert downs[0][2] == (720, 450)
    # synthetic tracking recorded the glide path
    assert ex.is_synthetic_mouse(720, 450) is True


def test_cursor_speed_changes_glide_step_count(monkeypatch):
    ex, events_slow, exmod = _fake_click_env(monkeypatch)
    monkeypatch.setattr(CONFIG, "click_animate", True)
    monkeypatch.setattr(CONFIG, "click_hover_ms", 0)
    monkeypatch.setattr(CONFIG, "cursor_speed", 0.5)
    ex.click(700, 400)
    slow_moves = sum(1 for e in events_slow if e[1] == exmod.kCGEventMouseMoved)
    ex2, events_fast, _ = _fake_click_env(monkeypatch)
    monkeypatch.setattr(CONFIG, "cursor_speed", 2.0)
    ex2.click(700, 400)
    fast_moves = sum(1 for e in events_fast if e[1] == exmod.kCGEventMouseMoved)
    assert slow_moves > fast_moves >= 3


def test_abort_during_glide_prevents_click(monkeypatch):
    monkeypatch.setattr(CONFIG, "click_animate", True)
    monkeypatch.setattr(CONFIG, "cursor_speed", 0.5)
    monkeypatch.setattr(CONFIG, "click_hover_ms", 0)
    ex, events, exmod = _fake_click_env(monkeypatch)

    def post_then_abort(ev):
        events.append(ev)
        if ev[1] == exmod.kCGEventMouseMoved:
            ex.abort_event.set()

    monkeypatch.setattr(ex, "_post", post_then_abort)
    ex.click(720, 450)
    assert any(e[1] == exmod.kCGEventMouseMoved for e in events)
    assert not any(e[1] in (exmod.kCGEventLeftMouseDown, exmod.kCGEventLeftMouseUp) for e in events)


def test_click_animation_disabled_warp_only(monkeypatch):
    warp_calls = []
    ex, events, exmod = _fake_click_env(monkeypatch)
    monkeypatch.setattr(exmod, "CGWarpMouseCursorPosition", lambda pt: warp_calls.append(pt))
    monkeypatch.setattr(CONFIG, "click_animate", False)
    monkeypatch.setattr(CONFIG, "click_hover_ms", 0)
    ex.click(300, 200)
    assert warp_calls and warp_calls[-1] == (300, 200)
    assert not any(e[1] == exmod.kCGEventMouseMoved for e in events)
    assert any(e[1] == exmod.kCGEventLeftMouseDown for e in events)


def test_task_telemetry_tracks_requests_and_upload_bytes(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "讲解内容" * 8}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller._run_task("讲解一下", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["requests"] == 1
    # _make_controller's fake frame_b64 is "FRAME" (5 bytes)
    assert tasks[-1]["upload_bytes"] == 5
    assert steps[-1]["upload_bytes"] == 5


def test_max_steps_telemetry_counts_each_request(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": False, "sensitive": False, "speak": "",
                "actions": [{"act": "wait", "ms": 1}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    monkeypatch.setattr(app_mod.CONFIG, "max_steps", 2)
    controller._run_task("多步任务", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["requests"] == 2
    assert tasks[-1]["upload_bytes"] == 10
