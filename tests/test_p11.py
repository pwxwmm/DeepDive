"""P11 regression tests: configurable hotkeys, pen mode does not wake mic, progress display."""
from __future__ import annotations

import runpy
from pathlib import Path

from deepdive.client.hotkeys import parse_hotkey_spec

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


class _FakeListener:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.daemon = False
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


def test_parse_hotkey_spec_variants():
    assert parse_hotkey_spec("alt+d") == (frozenset({"alt"}), 2)
    assert parse_hotkey_spec("ctrl+shift+p") == (frozenset({"ctrl", "shift"}), 35)
    assert parse_hotkey_spec("cmd+alt+t") == (frozenset({"cmd", "alt"}), 17)
    assert parse_hotkey_spec("f6") == (frozenset(), 97)
    assert parse_hotkey_spec("alt+") is None
    assert parse_hotkey_spec("alt+notakey") is None
    assert parse_hotkey_spec(123) is None


def test_custom_hotkeys_trigger_and_invalid_falls_back(monkeypatch):
    from pynput import keyboard

    from deepdive.client.hotkeys import GlobalHotkeys

    listeners = []
    monkeypatch.setattr(keyboard, "Listener", lambda **kw: listeners.append(_FakeListener(**kw)) or listeners[-1])
    events, errors = [], []
    hk = GlobalHotkeys(
        on_pen=lambda: events.append("pen"),
        on_escape=lambda: events.append("esc"),
        on_awake=lambda: events.append("sleep"),
        on_text=lambda: events.append("text"),
        on_error=errors.append,
        pen_spec="ctrl+shift+p",
        sleep_spec="f6",
        text_spec="cmd+alt+t",
    )
    assert hk.start() is True
    press = listeners[-1].kwargs["on_press"]
    release = listeners[-1].kwargs["on_release"]

    # ctrl+shift+p -> pen
    press(keyboard.Key.ctrl)
    press(keyboard.Key.shift)
    press(keyboard.KeyCode.from_vk(35))
    assert events == ["pen"]
    release(keyboard.KeyCode.from_vk(35))
    release(keyboard.Key.shift)
    release(keyboard.Key.ctrl)
    # extra modifier must prevent matching
    press(keyboard.Key.ctrl)
    press(keyboard.Key.alt)
    press(keyboard.Key.shift)
    press(keyboard.KeyCode.from_vk(35))
    assert events == ["pen"]
    release(keyboard.Key.alt)
    release(keyboard.Key.ctrl)
    release(keyboard.Key.shift)

    # special Key enum (f6) works via Key.value.vk
    press(keyboard.Key.f6)
    assert events == ["pen", "sleep"]
    release(keyboard.Key.f6)

    # cmd+alt+t -> text
    press(keyboard.Key.cmd)
    press(keyboard.Key.alt)
    press(keyboard.KeyCode.from_vk(17))
    assert events == ["pen", "sleep", "text"]
    release(keyboard.KeyCode.from_vk(17))
    release(keyboard.Key.alt)
    release(keyboard.Key.cmd)

    # invalid spec reports error and falls back to alt+d
    listeners.clear()
    events.clear()
    errors.clear()
    hk2 = GlobalHotkeys(
        on_pen=lambda: events.append("pen"),
        on_escape=lambda: events.append("esc"),
        on_awake=lambda: events.append("sleep"),
        on_error=errors.append,
        pen_spec="alt+notakey",
    )
    hk2.start()
    assert any("热键配置无效" in e for e in errors)
    press2 = listeners[-1].kwargs["on_press"]
    press2(keyboard.Key.alt)
    press2(keyboard.KeyCode.from_vk(2))
    assert events == ["pen"]


def test_pen_mode_does_not_open_microphone(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller.awake = False
    controller.audio.awake = False
    controller._handle_pen()
    assert controller.pen_mode is True
    assert controller.audio.awake is False
    assert controller.awake is False
    assert any("圈选模式" in s and "休眠" in s for s in bridge.statuses)
    controller._handle_pen()
    assert controller.pen_mode is False
    assert any("已休眠" in s for s in bridge.statuses[-3:])


def test_progress_is_shown_in_status_and_telemetry(monkeypatch):
    class Client:
        def __init__(self):
            self.n = 0

        def plan(self, payload, timeout=80):
            self.n += 1
            if self.n == 1:
                return {
                    "addressed": True, "done": False, "sensitive": False, "speak": "",
                    "progress": "1/2", "actions": [{"act": "wait", "ms": 1}],
                }
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "完成",
                "progress": "2/2",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "完成结果卡片" * 8}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller._run_task("两步任务", {"addressee_hint": "force"})
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert steps[0]["progress"] == "1/2"
    assert steps[1]["progress"] == "2/2"
    assert any("DeepDive 执行中… 1/2" in s for s in bridge.statuses)
