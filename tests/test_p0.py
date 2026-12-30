"""Offline regression tests for the P0 safety items (A-E) in SKYDIVE_GAP_ANALYSIS.md.

No real desktop input, clipboard, microphone, network, or OS events are used.
"""
from __future__ import annotations

import runpy
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from deepdive.planner import normalize_step, validate_actions
from deepdive.prompts import DEEPDIVE_STEP_SCHEMA, is_annotate_only
from deepdive.safety import (
    PendingAuth,
    assess_risk,
    is_reject_text,
    is_strict_confirm,
    targets_unchanged,
    target_snapshot,
)

# Reuse the existing offline controller factory.
_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _make_controller(mp, client, ink_hook=None):
    return _MAKE(mp, client, ink_hook=ink_hook)


# ---------------------------------------------------------------------------
# A. Global hotkeys
# ---------------------------------------------------------------------------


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


def test_hotkeys_real_pynput_enum_esc_alt_hold_and_release(monkeypatch):
    from pynput import keyboard

    from deepdive.client.hotkeys import GlobalHotkeys

    listeners = []

    def fake_listener(**kw):
        obj = _FakeListener(**kw)
        listeners.append(obj)
        return obj

    monkeypatch.setattr(keyboard, "Listener", fake_listener)
    events = []
    errors = []
    hk = GlobalHotkeys(
        on_pen=lambda: events.append("pen"),
        on_escape=lambda: events.append("esc"),
        on_awake=lambda: events.append("awake"),
        on_text=lambda: events.append("text"),
        on_error=lambda e: errors.append(e),
    )
    assert hk.start() is True
    on_press = listeners[0].kwargs["on_press"]
    on_release = listeners[0].kwargs["on_release"]

    # Esc must work with the real pynput 1.8.2 enum (no Key.option attribute).
    on_press(keyboard.Key.esc)
    assert events == ["esc"]
    assert errors == []

    for alt in (keyboard.Key.alt, keyboard.Key.alt_r):
        events.clear()
        # hold: repeated presses while Option is down must not fire twice
        on_press(alt)
        on_press(keyboard.KeyCode.from_vk(2))
        on_press(keyboard.KeyCode.from_vk(2))
        assert events == ["pen"]
        on_press(keyboard.KeyCode.from_vk(17))
        assert events == ["pen", "text"]
        on_press(keyboard.KeyCode.from_vk(1))
        assert events == ["pen", "text", "awake"]
        on_release(keyboard.KeyCode.from_vk(2))
        on_release(keyboard.KeyCode.from_vk(1))
        on_release(keyboard.KeyCode.from_vk(17))
        on_release(alt)
        # release then press again works
        on_press(alt)
        on_press(keyboard.KeyCode.from_vk(2))
        on_release(keyboard.KeyCode.from_vk(2))
        on_release(alt)
        assert events.count("pen") == 2
    hk.stop()
    assert listeners[0].stopped is True


def test_hotkeys_callback_exception_reports_error(monkeypatch):
    from pynput import keyboard

    from deepdive.client.hotkeys import GlobalHotkeys

    listeners = []
    monkeypatch.setattr(keyboard, "Listener", lambda **kw: listeners.append(_FakeListener(**kw)) or listeners[-1])
    errors = []

    def boom():
        raise RuntimeError("boom")

    hk = GlobalHotkeys(on_pen=boom, on_escape=lambda: None, on_awake=lambda: None, on_error=errors.append)
    hk.start()
    on_press = listeners[0].kwargs["on_press"]
    on_press(keyboard.Key.alt)
    on_press(keyboard.KeyCode.from_vk(2))  # must not raise
    assert errors and "boom" in errors[0]


def test_mouse_monitor_reports_moves_clicks_keys(monkeypatch):
    from pynput import keyboard, mouse

    import deepdive.client.hotkeys as hk_mod

    m_listeners, k_listeners = [], []

    def mk_mouse(**kw):
        obj = _FakeListener(**kw)
        m_listeners.append(obj)
        return obj

    def mk_key(**kw):
        obj = _FakeListener(**kw)
        k_listeners.append(obj)
        return obj

    monkeypatch.setattr(mouse, "Listener", mk_mouse)
    monkeypatch.setattr(keyboard, "Listener", mk_key)
    moves, clicks, keys = [], [], []
    mon = hk_mod.MouseTakeoverMonitor(
        on_move=lambda x, y: moves.append((x, y)),
        on_key=lambda vk, ch: keys.append((vk, ch)),
        on_click=lambda x, y: clicks.append((x, y)),
    )
    assert mon.start() is True
    mk = m_listeners[0].kwargs
    mk["on_move"](10.0, 20.0)
    mk["on_click"](10.0, 20.0, None, True)
    mk["on_click"](10.0, 20.0, None, False)
    assert moves == [(10.0, 20.0)] and clicks == [(10.0, 20.0)]
    kk = k_listeners[0].kwargs
    kk["on_press"](keyboard.Key.alt)
    kk["on_press"](keyboard.KeyCode.from_vk(9))  # ignored while Option is held
    assert keys == []
    kk["on_release"](keyboard.Key.alt)
    kk["on_press"](keyboard.KeyCode.from_vk(9))
    assert keys == [(9, "")]
    mon.stop()


# ---------------------------------------------------------------------------
# B. Stop / sleep / steering revisions
# ---------------------------------------------------------------------------


def _wait_until(pred, timeout=1.5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def test_stop_during_blocked_plan_has_no_late_side_effects(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    class BlockingClient:
        def __init__(self, mode):
            self.mode = mode
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            started.set()
            release.wait(2.0)
            if self.mode == "error":
                raise RuntimeError("late upstream error")
            return {
                "addressed": True,
                "done": True,
                "sensitive": True,
                "speak": "请确认",
                "actions": [{"act": "click", "x": 4, "y": 5}],
            }

    for mode in ("success", "error"):
        started.clear()
        release.clear()
        client = BlockingClient(mode)
        controller, bridge, _ink = _make_controller(monkeypatch, client)
        worker = threading.Thread(target=controller._worker_loop, daemon=True)
        worker.start()
        controller._handle_user_text("模拟任务", None, "text")
        assert started.wait(1.0)
        controller._handle_escape()  # user stops while plan is in flight
        assert _wait_until(lambda: not controller.busy, 1.0)
        assert controller.pending_sensitive is None
        assert controller._pending_auth is None
        # The blocked plan() returns later: it must have no side effects.
        release.set()
        time.sleep(0.08)
        assert controller.pending_sensitive is None
        assert controller.executor.calls == []
        assert controller.memory.events == []
        assert not any("需要确认" in str(c.get("title", "")) for c in bridge.callouts)
        assert not any("模型请求失败" in str(c.get("title", "")) for c in bridge.callouts)
        assert controller._confirm_flag.is_set() is False
        controller._worker_stop.set()
        worker.join(timeout=1.0)


def test_late_voice_final_after_sleep_discarded_but_typed_input_allowed(monkeypatch):
    from deepdive.client.audio import Transcript

    client = SimpleNamespace(plan=lambda payload, timeout=80: {})
    controller, bridge, _ink = _make_controller(monkeypatch, client)
    controller.awake = True
    controller.audio.awake = True
    controller._handle_awake()  # toggles to sleep
    assert controller.awake is False
    assert controller.audio.awake is False
    late = Transcript(text="打开计算器", voiceprint_pass=True, voiceprint_zone="owner")
    controller._handle_final(late)
    assert controller.task_q.empty()
    # Typed input remains allowed while asleep.
    controller._handle_user_text("打字指令", None, "text")
    assert controller.task_q.qsize() == 1
    kind, text, _emb, _meta = controller.task_q.get_nowait()
    assert kind == "task" and text == "打字指令"


def test_steering_replans_immediately_and_discards_old_revision(monkeypatch):
    started_first = threading.Event()
    release_first = threading.Event()
    second_started = threading.Event()
    lock = threading.Lock()

    class SteeringClient:
        def __init__(self):
            self.requests = []

        def plan(self, payload, timeout=80):
            with lock:
                self.requests.append(payload)
                n = len(self.requests)
            if n == 1:
                started_first.set()
                release_first.wait(2.0)
                # Old revision says done and wants to click an obsolete target.
                return {
                    "addressed": True,
                    "done": True,
                    "sensitive": False,
                    "speak": "已完成",
                    "explanation": "旧版本的错误结果",
                    "actions": [{"act": "click", "x": 10, "y": 10}, {"act": "callout", "x": 10, "y": 10, "text": "旧卡片" * 10}],
                }
            second_started.set()
            return {
                "addressed": True,
                "done": True,
                "sensitive": False,
                "speak": "已按左边操作",
                "explanation": "新的正确结果",
                "actions": [{"act": "callout", "x": 200, "y": 200, "text": "新卡片" * 12}],
            }

    client = SteeringClient()
    controller, bridge, _ink = _make_controller(monkeypatch, client)
    worker = threading.Thread(target=controller._worker_loop, daemon=True)
    worker.start()
    controller._handle_user_text("打开设置", None, "text")
    assert started_first.wait(1.0)
    # Steering must start a new request WITHOUT waiting for the blocked first request.
    controller._handle_user_text("不对，点左边那个", None, "text")
    assert second_started.wait(1.0), "new revision should not wait for old blocked request"
    second_payload = client.requests[1]
    assert "不对，点左边那个" in second_payload["live_steering"]
    # Release the old request; it must be ignored.
    release_first.set()
    assert _wait_until(lambda: not controller.busy, 1.5)
    executed = [a.get("act") for batch in controller.executor.calls for a in batch]
    assert "click" not in executed
    assert executed.count("callout") == 1
    assert controller.executor.calls[-1][0]["text"].startswith("新卡片")
    assert all("旧卡片" not in str(c) for c in bridge.callouts)
    assert len(controller.memory.events) == 1
    assert controller.memory.events[0]["summary"] == "新的正确结果"
    controller._worker_stop.set()
    worker.join(timeout=1.0)


def test_stop_clears_pending_confirmation(monkeypatch):
    class SensitiveClient:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": True, "speak": "请确认",
                "actions": [{"act": "click", "x": 100, "y": 100}],
            }

    controller, bridge, _ink = _make_controller(monkeypatch, SensitiveClient())
    controller._run_task("删除文件", {"addressee_hint": "force"})
    assert controller._has_pending_confirm()
    controller._handle_user_text("停", None, "owner")
    assert not controller._has_pending_confirm()
    assert controller._pending_auth is None
    # A later confirmation cannot execute the old action.
    controller._handle_user_text("确认", None, "owner")
    controller._run_confirm()
    assert controller.executor.calls == []


# ---------------------------------------------------------------------------
# C. Executor atomicity and user takeover
# ---------------------------------------------------------------------------


def _recording_executor(monkeypatch):
    import deepdive.client.executor as exmod
    from deepdive.client.executor import MacExecutor

    ex = MacExecutor()
    events = []
    monkeypatch.setattr(ex, "_front_pid", lambda: 1)
    monkeypatch.setattr(ex, "_focus_accepts_text", lambda: True)
    monkeypatch.setattr(ex, "_key_event", lambda keycode, down, flags=0: events.append(("key", keycode, down, flags)))
    monkeypatch.setattr(ex, "_mouse_event", lambda ev_type, x, y, button: events.append(("mouse", ev_type, x, y, button)))
    return ex, events, exmod


def test_batch_stops_after_prerequisite_failure(monkeypatch):
    ex, events, _ = _recording_executor(monkeypatch)
    monkeypatch.setattr(ex, "open_app", lambda app: False)
    results = ex.execute_batch(
        [
            {"act": "open_app", "app": "NoSuchApp"},
            {"act": "type", "text": "hello", "press_enter": True},
        ]
    )
    assert [r["act"] for r in results] == ["open_app"]
    assert results[0]["ok"] is False
    assert events == []


def test_type_pbcopy_failure_prevents_paste_and_enter(monkeypatch):
    ex, events, exmod = _recording_executor(monkeypatch)

    class Proc:
        returncode = 1
        stderr = b"boom"

    monkeypatch.setattr(exmod.subprocess, "run", lambda *a, **k: Proc())
    results = ex.execute_batch([{"act": "type", "text": "hello", "press_enter": True}])
    assert len(results) == 1 and results[0]["ok"] is False
    assert "pbcopy failed" in results[0]["error"]
    # No cmd+a / cmd+v / Enter events were emitted.
    assert events == []


def test_type_aborts_between_segments_and_checks_frontmost_and_focus(monkeypatch):
    ex, events, exmod = _recording_executor(monkeypatch)

    class Proc:
        returncode = 0

    def fake_run(*a, **k):
        ex.abort_event.set()  # user stops right after clipboard copy
        return Proc()

    monkeypatch.setattr(exmod.subprocess, "run", fake_run)
    ex.type_text("hello", press_enter=True)
    assert events == []  # no paste / enter after abort was set

    # Foreground app changing mid-typing aborts before any keys are sent.
    ex.abort_event.clear()
    events.clear()
    pids = iter([1, 2, 2, 2])
    monkeypatch.setattr(ex, "_front_pid", lambda: next(pids))
    monkeypatch.setattr(exmod.subprocess, "run", lambda *a, **k: Proc())
    with pytest.raises(RuntimeError):
        ex.type_text("hello", clear=True, press_enter=True)
    assert events == []

    # Focus not on a text control aborts too.
    events.clear()
    monkeypatch.setattr(ex, "_front_pid", lambda: 1)
    monkeypatch.setattr(ex, "_focus_accepts_text", lambda: False)
    with pytest.raises(RuntimeError):
        ex.type_text("hello", press_enter=True)
    assert events == []


def test_type_stops_between_clear_and_paste(monkeypatch):
    ex, events, exmod = _recording_executor(monkeypatch)

    class Proc:
        returncode = 0

    def fake_key(keycode, down, flags=0):
        events.append(("key", keycode, down, flags))
        if down:
            ex.abort_event.set()  # simulate stop arriving during Cmd+A

    monkeypatch.setattr(ex, "_key_event", fake_key)
    monkeypatch.setattr(exmod.subprocess, "run", lambda *a, **k: Proc())
    ex.type_text("hello", clear=True, press_enter=True)
    # Only the cmd+a press/release pair was emitted; no backspace, paste, or Enter.
    downs = [e for e in events if e[2] is True]
    ups = [e for e in events if e[2] is False]
    assert len(downs) == 1 and len(ups) == 1
    assert downs[0][1] == 0  # macOS keycode 0 = 'a' (Cmd+A)


def test_px_validation_and_1000_maps_to_last_pixel():
    from deepdive.client.executor import MacExecutor

    ex = MacExecutor()
    ex.set_screen(1440, 900)
    assert ex._px({"x": 0, "y": 0}) == (0, 0)
    assert ex._px({"x": 1000, "y": 1000}) == (1439, 899)
    assert ex._px({"x": 500, "y": 500}) == (720, 450)
    with pytest.raises(ValueError):
        ex._px({"x": 10})
    with pytest.raises(ValueError):
        ex._px({"x": 1200, "y": 10})


def test_drag_releases_at_last_valid_position_on_abort(monkeypatch):
    import deepdive.client.executor as exmod

    monkeypatch.setattr(exmod, "CGEventCreateMouseEvent", lambda src, t, pt, b: ("mouse", t, pt, b))
    monkeypatch.setattr(exmod, "CGWarpMouseCursorPosition", lambda pt: None)
    monkeypatch.setattr(exmod, "CGEventSetIntegerValueField", lambda *a: None)
    monkeypatch.setattr(exmod.time, "sleep", lambda s: None)
    ex = exmod.MacExecutor()
    posted = []

    def fake_post(ev):
        posted.append(ev)
        # abort after 3 drag events
        if ev[1] == exmod.kCGEventLeftMouseDragged and sum(1 for p in posted if p[1] == exmod.kCGEventLeftMouseDragged) >= 3:
            ex.abort_event.set()

    monkeypatch.setattr(ex, "_post", fake_post)
    ex.drag(100, 100, 500, 500, duration_ms=400)
    drags = [p for p in posted if p[1] == exmod.kCGEventLeftMouseDragged]
    ups = [p for p in posted if p[1] == exmod.kCGEventLeftMouseUp]
    assert len(drags) == 3
    assert len(ups) == 1
    assert ups[0][2] == drags[-1][2] and ups[0][2] != (500, 500)


def test_release_all_only_releases_held_keys_and_buttons(monkeypatch):
    ex, events, exmod = _recording_executor(monkeypatch)
    monkeypatch.setattr(exmod, "CGEventCreate", lambda _src: None)
    monkeypatch.setattr(exmod, "CGEventGetLocation", lambda _ev: SimpleNamespace(x=10.0, y=20.0))
    ex._held_keys.add(9)  # 'v'
    ex._held_buttons.add("left")
    ex.release_all()
    assert events == [("key", 9, False, 0), ("mouse", exmod.kCGEventLeftMouseUp, 10, 20, exmod.kCGMouseButtonLeft)]
    events.clear()
    ex.release_all()  # nothing held -> no events
    assert events == []


def test_takeover_distinguishes_synthetic_from_real_input(monkeypatch):
    ex, _events, _ = _recording_executor(monkeypatch)
    ex._mark_synthetic_mouse(100, 100)
    assert ex.is_synthetic_mouse(101, 100) is True
    assert ex.is_synthetic_mouse(220, 220) is False  # real movement is not ignored by a blanket timer
    ex._mark_synthetic_key(9)
    assert ex.is_synthetic_key(9) is True
    assert ex.is_synthetic_key(36) is False

    client = SimpleNamespace(plan=lambda payload, timeout=80: {})
    controller, bridge, _ink = _make_controller(monkeypatch, client)
    calls = {"mouse": True, "key": True}
    controller.executor.is_synthetic_mouse = lambda x, y, **kw: calls["mouse"]
    controller.executor.is_synthetic_key = lambda vk, ch=None, **kw: calls["key"]
    controller.busy = True
    controller._last_mouse_pos = (100, 100)
    controller._handle_mouse_move((220, 220))  # synthetic -> ignored
    assert not controller._stop_requested.is_set()
    calls["mouse"] = False
    controller._handle_mouse_move((300, 300))  # real user movement -> takeover
    assert controller._stop_requested.is_set()
    controller._stop_requested.clear()
    controller._handle_user_key((9, "v"))  # synthetic -> ignored
    assert not controller._stop_requested.is_set()
    calls["key"] = False
    controller._handle_user_key((9, "v"))  # real typing in another app -> takeover
    assert controller._stop_requested.is_set()
    # Typing inside our own text input bar is allowed without stopping the task.
    controller._stop_requested.clear()
    controller._text_input_open = True
    controller._handle_user_key((9, "v"))
    assert not controller._stop_requested.is_set()


# ---------------------------------------------------------------------------
# D. Explain permission & action boundary
# ---------------------------------------------------------------------------


def test_is_annotate_only_negations_and_teaching():
    assert is_annotate_only("只讲解，不要点击")
    assert is_annotate_only("讲解这个界面")
    assert is_annotate_only("讲解一下，不要点击任何按钮")
    assert is_annotate_only("教我怎么用这个界面")
    assert not is_annotate_only("讲解并点击设置按钮")
    assert not is_annotate_only("帮我打开计算器并讲解")
    assert not is_annotate_only("打开计算器")


def test_strict_bool_and_action_validation():
    raw = {
        "addressed": "false",
        "done": "false",
        "sensitive": "false",
        "speak": "",
        "actions": [
            {"act": "type", "text": "hello", "press_enter": "false", "clear": "false", "click_first": "false"},
        ],
    }
    step = normalize_step(raw)
    assert step.addressed is False and step.done is False and step.sensitive is False
    a = step.actions[0]
    assert a["press_enter"] is False and a["clear"] is False and a["click_first"] is False
    assert step.validation_errors == []

    raw2 = {
        "addressed": "true", "done": 1, "sensitive": "true", "speak": "",
        "actions": [{"act": "click"}],
    }
    step2 = normalize_step(raw2)
    assert step2.addressed is True and step2.done is True and step2.sensitive is True
    assert any("missing/invalid x,y" in e for e in step2.validation_errors)

    assert validate_actions([{"act": "click", "x": 1200, "y": 10}])
    assert validate_actions([{"act": "type", "text": "x", "press_enter": "false"}])
    assert validate_actions([{"act": "key_down", "key": "a"}])
    assert validate_actions([{"act": "key_down", "key": "a"}, {"act": "mouse_down"}])
    assert validate_actions([{"act": "hotkey", "keys": ["cmd"]}])
    assert validate_actions([{"act": "hotkey", "keys": ["cmd", "notakey"]}])
    assert validate_actions([{"act": "wait", "ms": 9000}, {"act": "wait", "ms": 9000}])
    assert validate_actions([{"act": "drag", "x": 0, "y": 0}])
    assert validate_actions([{"act": "callout", "x": 1, "y": 1, "text": ""}])
    assert validate_actions([{"act": "unknown"}])
    assert validate_actions([{"act": "click", "x": True, "y": 1}])
    assert validate_actions([{"act": "click", "x": 10, "y": 10}]) == []
    assert validate_actions([{"act": "key_down", "key": "a"}, {"act": "key_up", "key": "a"}]) == []


def test_annotate_mode_strips_control_actions_before_executor(monkeypatch):
    class MixedClient:
        def __init__(self):
            self.requests = []

        def plan(self, payload, timeout=80):
            self.requests.append(payload)
            return {
                "addressed": True,
                "done": True,
                "sensitive": False,
                "speak": "这是讲解",
                "actions": [
                    {"act": "click", "x": 200, "y": 200},
                    {"act": "callout", "x": 300, "y": 300, "text": "这是一段足够长的讲解文字" * 3},
                ],
            }

    client = MixedClient()
    controller, bridge, _ink = _make_controller(monkeypatch, client)
    controller._run_task("只讲解，不要点击这个界面", {"addressee_hint": "force"})
    assert client.requests[0]["context"]["mode"] == "annotate"
    executed = [a.get("act") for batch in controller.executor.calls for a in batch]
    assert "click" not in executed
    assert executed == ["callout"]
    assert any("讲解模式已阻止操作 click" in h for h in controller.history)


def test_invalid_batch_is_rejected_without_execution(monkeypatch):
    class BadClient:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True,
                "done": True,
                "sensitive": False,
                "speak": "",
                "actions": [{"act": "click", "x": 10}, {"act": "click", "x": 200, "y": 200}],
            }

    controller, bridge, _ink = _make_controller(monkeypatch, BadClient())
    controller._run_task("打开设置", {"addressee_hint": "force"})
    assert controller.executor.calls == []
    assert any("安全校验拒绝" in str(c.get("title", "")) for c in bridge.callouts)
    assert any("安全校验拒绝" in h for h in controller.history)


# ---------------------------------------------------------------------------
# E. Sensitive confirmation
# ---------------------------------------------------------------------------


def test_strict_confirm_phrases_and_zones():
    assert is_strict_confirm("确认", "owner") is True
    assert is_strict_confirm("确认执行。", "text") is True
    assert is_strict_confirm("确认", "disabled") is False
    for bad in ("确认取消", "可以吗", "好的不要发", "继续讲解", "好的", "可以", "继续", "确定", "确认不发送", "不确认", "取消"):
        assert is_strict_confirm(bad, "owner") is False, bad
    for zone in ("uncertain", "learning", "short", "stranger", "uncalibrated", "unavailable"):
        assert is_strict_confirm("确认", zone) is False
    assert is_reject_text("取消")
    assert is_reject_text("好的不要发")
    assert is_reject_text("确认取消")
    assert not is_reject_text("确认")


def test_local_risk_detection_covers_click_enter_hotkey_and_terminal():
    ctx = {"foreground_app": "Mail", "ax_controls": [{"id": 1, "role": "AXButton", "title": "发送", "x": 500, "y": 400}]}
    assert assess_risk([{"act": "click", "x": 500, "y": 400}], ctx, "点一下这个按钮")
    assert assess_risk([{"act": "type", "text": "hi", "press_enter": True}], {"foreground_app": "Notes"}, "提交")
    assert assess_risk([{"act": "type", "text": "rm -rf /tmp/x", "press_enter": True}], {"foreground_app": "iTerm"}, "运行命令")
    assert assess_risk([{"act": "hotkey", "keys": ["cmd", "enter"]}], {"foreground_app": "Mail"}, "发送")
    assert assess_risk([{"act": "hotkey", "keys": ["cmd", "backspace"]}], {"foreground_app": "Finder"}, "删除")
    # user request mentions deletion even if the click target itself isn't labelled
    assert assess_risk([{"act": "click", "x": 300, "y": 300}], {"foreground_app": "Finder"}, "帮我删除这个文件")
    # negated wording and display-only actions are not risky
    assert assess_risk([{"act": "click", "x": 300, "y": 300}], {"foreground_app": "Finder"}, "不要发送任何东西") == []
    assert assess_risk([{"act": "callout", "x": 1, "y": 1, "text": "x" * 80}], ctx, "发送") == []


def test_pending_auth_binding_expiry_targets_and_single_use(monkeypatch):
    actions = [{"act": "click", "x": 500, "y": 400}]
    ctx = {
        "foreground_app": "Mail",
        "foreground_title": "写邮件",
        "ax_controls": [{"id": 1, "role": "AXButton", "title": "发送", "x": 500, "y": 400}],
    }
    snap = target_snapshot(actions, ctx["ax_controls"])
    assert targets_unchanged(snap, actions, ctx["ax_controls"]) is True
    changed = ctx["ax_controls"][0] | {"title": "删除"}
    assert targets_unchanged(snap, actions, [changed]) is False
    assert targets_unchanged(snap, actions, []) is False  # target vanished

    auth = PendingAuth(actions, ctx, ["test"], plan_token=7, task_gen=3, ttl_s=30)
    assert auth.check_validity(7, 3) is None
    assert auth.check_validity(8, 3) is not None
    assert auth.check_validity(7, 4) is not None
    assert auth.check_window_and_targets(ctx) is None
    assert auth.check_window_and_targets(ctx | {"foreground_app": "Finder"}) is not None
    assert auth.check_window_and_targets(ctx | {"foreground_title": "别的窗口"}) is not None
    assert auth.check_window_and_targets(ctx | {"ax_controls": [changed]}) is not None

    expiring = PendingAuth(actions, ctx, ["test"], plan_token=7, task_gen=3, ttl_s=0.05)
    time.sleep(0.08)
    assert "过期" in str(expiring.check_validity(7, 3))
    expiring.used = True
    assert "使用过" in str(expiring.check_validity(7, 3))


def test_confirmation_rejects_ambiguous_voice_and_executes_trusted_once(monkeypatch):
    class SensitiveClient:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            return {
                "addressed": True, "done": True, "sensitive": True, "speak": "请确认发送",
                "actions": [{"act": "click", "x": 100, "y": 100}],
            }

    controller, bridge, _ink = _make_controller(monkeypatch, SensitiveClient())
    controller._run_task("发送这条消息", {"addressee_hint": "force"})
    assert controller._has_pending_confirm()
    for bad, zone in (
        ("确认取消", "uncertain"),
        ("可以吗", "owner"),
        ("好的不要发", "owner"),
        ("继续讲解", "owner"),
        ("确认", "uncertain"),
        ("好的", "owner"),
    ):
        controller._handle_user_text(bad, None, zone)
        assert not controller._confirm_flag.is_set(), bad
        assert controller.executor.calls == [], bad
        if not controller._has_pending_confirm():
            # rejected by negated phrase; recreate pending state for remaining cases
            controller._run_task("发送这条消息", {"addressee_hint": "force"})

    # Recreate clean pending state
    if not controller._has_pending_confirm():
        controller._run_task("发送这条消息", {"addressee_hint": "force"})
    assert controller._has_pending_confirm()
    controller._handle_user_text("确认", None, "owner")  # trusted exact phrase
    assert controller._confirm_flag.is_set()
    controller._run_confirm()
    assert len(controller.executor.calls) == 1
    assert controller._pending_auth is None
    # One-time use: duplicate confirm/button cannot execute again.
    controller._handle_confirm_button()
    assert not controller._confirm_flag.is_set()
    controller._run_confirm()
    assert len(controller.executor.calls) == 1
    assert len(controller.memory.events) == 1


def test_confirm_button_only_works_while_pending(monkeypatch):
    class SensitiveClient:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": True, "speak": "请确认",
                "actions": [{"act": "click", "x": 100, "y": 100}],
            }

    controller, bridge, _ink = _make_controller(monkeypatch, SensitiveClient())
    controller._handle_confirm_button()  # nothing pending -> ignored
    assert not controller._confirm_flag.is_set()
    controller._run_task("删除文件", {"addressee_hint": "force"})
    assert controller._has_pending_confirm()
    controller._handle_confirm_button()
    assert controller._confirm_flag.is_set()
    controller._confirm_flag.clear()
    controller._reject_pending_confirm("已取消操作")
    controller._handle_confirm_button()
    assert not controller._confirm_flag.is_set()
    controller._run_confirm()
    assert controller.executor.calls == []


def test_pending_queue_frozen_and_confirm_bar_events(monkeypatch):
    class SensitiveClient:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            return {
                "addressed": True, "done": True, "sensitive": True, "speak": "请确认",
                "actions": [{"act": "click", "x": 100, "y": 100}],
            }

    controller, bridge, _ink = _make_controller(monkeypatch, SensitiveClient())
    controller._run_task("删除文件", {"addressee_hint": "force"})
    assert controller._has_pending_confirm()
    # An already-queued ordinary task must not run while approval is pending.
    controller.task_q.put(("task", "打开计算器", None, {"addressee_hint": "force"}))
    worker = threading.Thread(target=controller._worker_loop, daemon=True)
    worker.start()
    time.sleep(0.15)
    assert controller.task_q.qsize() == 1
    assert controller.executor.calls == []
    assert controller.pending_sensitive is not None
    # Dedicated cancel button/event clears authorization.
    controller._reject_pending_confirm("已取消操作")
    assert not controller._has_pending_confirm()
    controller._worker_stop.set()
    worker.join(timeout=1.0)


def test_confirmation_expiry_window_and_target_change_cancel_old_action(monkeypatch):
    import deepdive.client.app as app_mod

    class SensitiveClient:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": True, "speak": "请确认",
                "actions": [{"act": "click", "x": 500, "y": 400}],
            }

    ctx_base = {
        "screen_w": 1440,
        "screen_h": 900,
        "foreground_app": "Mail",
        "foreground_title": "写邮件",
        "open_windows": ["Mail | 写邮件"],
        "ax_controls": [{"id": 1, "role": "AXButton", "title": "发送", "x": 500, "y": 400}],
        "ax_fingerprint": "fp-recipient-a",
        "mode": "control",
        "platform": "macos",
    }

    # 1) expired authorization
    controller, bridge, _ink = _make_controller(monkeypatch, SensitiveClient())
    monkeypatch.setattr(app_mod, "collect_context", lambda mode="control": dict(ctx_base))
    controller.confirm_ttl = 0.05
    controller._run_task("发送邮件", {"addressee_hint": "force"})
    time.sleep(0.09)
    controller._run_confirm()
    assert controller.executor.calls == []
    assert not controller._has_pending_confirm()

    # 2) window changed before confirm
    controller, bridge, _ink = _make_controller(monkeypatch, SensitiveClient())
    monkeypatch.setattr(app_mod, "collect_context", lambda mode="control": dict(ctx_base))
    controller._run_task("发送邮件", {"addressee_hint": "force"})
    monkeypatch.setattr(app_mod, "collect_context", lambda mode="control": ctx_base | {"foreground_app": "Finder"})
    controller._run_confirm()
    assert controller.executor.calls == []
    assert not controller._has_pending_confirm()

    # 3) target control changed at the same coordinates
    controller, bridge, _ink = _make_controller(monkeypatch, SensitiveClient())
    monkeypatch.setattr(app_mod, "collect_context", lambda mode="control": dict(ctx_base))
    controller._run_task("发送邮件", {"addressee_hint": "force"})
    bad_ctx = ctx_base | {"ax_controls": [{"id": 1, "role": "AXButton", "title": "删除", "x": 500, "y": 400}]}
    monkeypatch.setattr(app_mod, "collect_context", lambda mode="control": bad_ctx)
    controller._run_confirm()
    assert controller.executor.calls == []
    assert not controller._has_pending_confirm()

    # 4) recipient / input content changed (same window, same button, new AX fingerprint)
    controller, bridge, _ink = _make_controller(monkeypatch, SensitiveClient())
    monkeypatch.setattr(app_mod, "collect_context", lambda mode="control": dict(ctx_base))
    controller._run_task("发送邮件", {"addressee_hint": "force"})
    changed_recipient_ctx = ctx_base | {"ax_fingerprint": "fp-recipient-b"}
    monkeypatch.setattr(app_mod, "collect_context", lambda mode="control": changed_recipient_ctx)
    controller._run_confirm()
    assert controller.executor.calls == []
    assert not controller._has_pending_confirm()
