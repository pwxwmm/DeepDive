"""P1 regression tests: feedback lifecycle + audio correctness (offline, offscreen Qt)."""
from __future__ import annotations

import os
import runpy
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.audio import SAMPLE_RATE, StreamingResampler  # noqa: E402
from deepdive.client.overlay import (  # noqa: E402
    ConfirmBarWindow,
    InkState,
    OverlayBridge,
    OverlayWindow,
)

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _wait_until(pred, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


# ---------------------------------------------------------------------------
# 3.1 Feedback lifecycle (worker loop + real Qt signals, offscreen)
# ---------------------------------------------------------------------------


class _FakeAudio:
    def __init__(self, *a, **k):
        self.awake = True
        self.engine = SimpleNamespace(ready=True)
        self.muted_calls = []

    def start(self):
        pass

    def stop(self):
        pass

    def set_awake(self, v):
        self.awake = bool(v)

    def toggle_awake(self):
        self.awake = not self.awake
        return self.awake

    def confirm_owner(self, emb):
        pass

    def set_muted(self, m):
        self.muted_calls.append(bool(m))


class _FakeExecutor:
    def __init__(self, on_callout=None, on_annotate=None, on_draw=None):
        self.on_callout, self.on_annotate, self.on_draw = on_callout, on_annotate, on_draw
        self.abort_event = threading.Event()
        self.calls = []
        self.screen = (1440, 900)

    def reset_abort(self):
        self.abort_event.clear()

    def cancel(self):
        self.abort_event.set()

    def set_screen(self, w, h):
        self.screen = (w, h)

    def execute_batch(self, actions, w=None, h=None):
        self.calls.append(list(actions))
        for a in actions:
            if a.get("act") == "callout" and self.on_callout:
                self.on_callout(a)
            elif a.get("act") == "draw" and self.on_draw:
                self.on_draw(a)
        return [{"act": a.get("act"), "ok": True, "error": ""} for a in actions]

    def release_all(self):
        pass

    def is_synthetic_mouse(self, *a, **k):
        return False

    def is_synthetic_key(self, *a, **k):
        return False


class _FakeMemory:
    def __init__(self):
        self.events = []

    def recent(self, limit=5, max_age_s=3600):
        return []

    def add_event(self, **kw):
        self.events.append(kw)


def _make_qt_env(monkeypatch, qapp, client):
    import deepdive.client.app as app_mod

    class _FakeTelemetry:
        def __init__(self, *a, **k):
            self.events = []

        def record(self, event):
            self.events.append(dict(event))

    class _FakeScreenStream:
        def __init__(self, *a, **k):
            self.running = False

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

        def latest(self, max_age_s=None):
            return None

        def stats(self):
            return {"frames": 0, "changed": 0, "errors": 0}

    monkeypatch.setattr(app_mod, "AudioEngine", _FakeAudio)
    monkeypatch.setattr(app_mod, "MacExecutor", _FakeExecutor)
    monkeypatch.setattr(app_mod, "MemoryStore", _FakeMemory)
    monkeypatch.setattr(app_mod, "Telemetry", _FakeTelemetry)
    monkeypatch.setattr(app_mod, "ScreenStream", _FakeScreenStream)
    monkeypatch.setattr(app_mod.CONFIG, "interaction_mode", "control")
    monkeypatch.setattr(app_mod, "capture_jpeg", lambda **kw: ("FRAME", 1440, 900, b"jpeg"))
    monkeypatch.setattr(
        app_mod,
        "collect_context",
        lambda mode="control": {
            "screen_w": 1440, "screen_h": 900, "foreground_app": "MockApp", "foreground_title": "Test",
            "open_windows": ["MockApp | Test"], "ax_controls": [], "mode": mode, "platform": "macos",
        },
    )
    monkeypatch.setattr(app_mod, "detect_call_app", lambda: False)
    monkeypatch.setattr(app_mod, "is_private_window", lambda *a, **k: False)
    monkeypatch.setattr(app_mod, "frontmost_app", lambda: {"app": "MockApp", "pid": 1, "bundle_id": ""})
    monkeypatch.setattr(app_mod, "frontmost_title", lambda pid=None: "")
    monkeypatch.setattr(app_mod, "get_screen_size", lambda: (1440, 900))
    monkeypatch.setattr(app_mod, "get_screen_origin", lambda: (0, 0))

    bridge = OverlayBridge()
    ink = InkState()
    overlay = OverlayWindow(ink, bridge, show_status=False)
    overlay.resize(1440, 900)
    overlay.show()
    confirm_bar = ConfirmBarWindow(bridge)
    controller = app_mod.DeepDiveController(bridge, ink)
    controller.client = client
    bridge.stop_requested.connect(lambda: controller.event_q.put(("escape", None)))
    bridge.confirm_requested.connect(lambda: controller.event_q.put(("confirm_button", None)))
    bridge.cancel_requested.connect(lambda: controller.event_q.put(("reject", None)))
    bridge.text_submitted.connect(lambda t: controller.event_q.put(("text", t)))
    threads = [
        threading.Thread(target=controller._event_loop, daemon=True),
        threading.Thread(target=controller._worker_loop, daemon=True),
    ]
    for t in threads:
        t.start()

    def cleanup():
        controller._worker_stop.set()
        for t in threads:
            t.join(timeout=1.0)
        overlay.hide()
        confirm_bar.hide()

    return SimpleNamespace(
        controller=controller,
        bridge=bridge,
        overlay=overlay,
        confirm_bar=confirm_bar,
        ink=ink,
        cleanup=cleanup,
    )


def test_feedback_survives_task_finish_expires_and_clears_by_command(monkeypatch, qapp):
    callout_action = {
        "act": "callout",
        "x": 300,
        "y": 300,
        "title": "讲解卡片",
        "text": "这是一段用来验证反馈生命周期的讲解文字，结束后应该继续显示直到自身到期。",
        "duration_ms": 14000,
    }

    class Client:
        def __init__(self):
            self.responses = [
                {"addressed": True, "done": True, "sensitive": False, "speak": "完成",
                 "actions": [dict(callout_action)]},
                {"addressed": True, "done": True, "sensitive": False, "speak": "第二张",
                 "actions": [{"act": "callout", "x": 400, "y": 400, "title": "第二张卡片",
                              "text": "第二张卡片的讲解内容，用来确认下一个任务不会误删上一张卡片。", "duration_ms": 14000}]},
            ]

        def plan(self, payload, timeout=80):
            return dict(self.responses.pop(0))

    env = _make_qt_env(monkeypatch, qapp, Client())
    controller, overlay, ink = env.controller, env.overlay, env.ink
    try:
        ink.add_stroke([(100, 100), (200, 200)])
        controller._handle_user_text("讲解这个界面", None, "text")
        assert _wait_until(lambda: not controller.busy and controller.memory.events, 2.0)
        qapp.processEvents()
        callouts = [c for c in overlay._callouts if c.get("title") == "讲解卡片"]
        assert len(callouts) == 1
        first = callouts[0]
        # Busy ended: ink cleared, feedback card remains visible.
        assert not ink
        time.sleep(0.25)
        qapp.processEvents()
        assert first in overlay._callouts

        # Next task does not wipe the previous card.
        controller._handle_user_text("再讲解一下", None, "text")
        assert _wait_until(lambda: not controller.busy and len(controller.memory.events) >= 2, 2.0)
        qapp.processEvents()
        assert first in overlay._callouts
        assert any(c.get("title") == "第二张卡片" for c in overlay._callouts)

        # Per-object expiry removes only the expired object.
        first["_expires"] = time.monotonic() - 1.0
        overlay._prune()
        qapp.processEvents()
        assert first not in overlay._callouts
        assert any(c.get("title") == "第二张卡片" for c in overlay._callouts)

        # Text/voice clear command removes all overlays.
        controller._handle_user_text("清除", None, "text")
        qapp.processEvents()
        assert overlay._callouts == []
        assert overlay._drawings == []
        assert overlay._toasts == []
        assert not ink
    finally:
        env.cleanup()


def test_error_card_persists_and_confirm_cancel_clears_confirm_card(monkeypatch, qapp):
    class Client:
        def __init__(self):
            self.step = 0

        def plan(self, payload, timeout=80):
            self.step += 1
            if self.step == 1:
                raise RuntimeError("boom")
            return {
                "addressed": True, "done": True, "sensitive": True, "speak": "请确认",
                "actions": [{"act": "click", "x": 100, "y": 100}],
            }

    client = Client()
    env = _make_qt_env(monkeypatch, qapp, client)
    controller, overlay, confirm_bar = env.controller, env.overlay, env.confirm_bar
    try:
        controller._handle_user_text("第一个任务", None, "text")
        assert _wait_until(lambda: client.step >= 1 and not controller.busy, 2.0)
        qapp.processEvents()
        error_cards = [c for c in overlay._callouts if "失败" in str(c.get("title", ""))]
        assert len(error_cards) == 1

        controller._handle_user_text("删除文件", None, "text")
        assert _wait_until(lambda: controller._has_pending_confirm() and not controller.busy, 2.0)
        qapp.processEvents()
        assert any(c.get("__kind") == "confirm" for c in overlay._callouts)
        assert confirm_bar._pending is True and confirm_bar.isVisible()
        # Existing error card must still be there before cancel.
        assert error_cards[0] in overlay._callouts

        # Cancel via real Qt signal -> event loop -> reject; only confirm card removed.
        env.bridge.request_cancel()
        assert _wait_until(lambda: not controller._has_pending_confirm(), 1.0)
        qapp.processEvents()
        assert not any(c.get("__kind") == "confirm" for c in overlay._callouts)
        assert confirm_bar._pending is False
        assert error_cards[0] in overlay._callouts  # other feedback not wiped
        assert controller.executor.calls == []
    finally:
        env.cleanup()


# ---------------------------------------------------------------------------
# 3.3 Audio correctness: streaming resampler
# ---------------------------------------------------------------------------


def _centroid_near(signal: np.ndarray, center: float, half: int = 4) -> float:
    lo = max(0, int(center) - half)
    hi = min(len(signal), int(center) + half + 1)
    seg = np.asarray(signal[lo:hi], dtype=np.float64)
    idx = np.arange(lo, hi, dtype=np.float64)
    return float((seg * idx).sum() / seg.sum())


@pytest.mark.parametrize("src_rate", [16000, 44100, 48000])
def test_streaming_resampler_counts_pulses_and_cross_block_phase(src_rate):
    rs = StreamingResampler(src_rate, SAMPLE_RATE)
    block = int(round(src_rate * 0.032))
    total_in = block * 100
    chunks = [np.zeros(block, dtype=np.float32) for _ in range(100)]
    # Pulses at ~1.0s and ~2.5s, one placed on a block boundary edge.
    p1 = block * 50 - 1
    p2 = block * 70 + 1
    chunks[p1 // block][p1 % block] = 1.0
    chunks[p2 // block][p2 % block] = 1.0
    out = np.concatenate([rs.process(c) for c in chunks])
    expected = int(round(total_in * SAMPLE_RATE / float(src_rate)))
    assert abs(out.size - expected) <= 1
    peaks = np.where(out > 0.2)[0]
    assert len(peaks) >= 2
    for p in (p1, p2):
        center = p * SAMPLE_RATE / float(src_rate)
        est = _centroid_near(out, center, 4)
        assert abs(est - center) <= 1.01
    # 16 kHz passthrough must be exact.
    if src_rate == SAMPLE_RATE:
        assert out.size == total_in


def test_streaming_resampler_long_silence_and_cumulative_error():
    for src_rate in (44100, 48000):
        rs = StreamingResampler(src_rate, SAMPLE_RATE)
        block = 1024
        total = 0
        out_chunks = []
        for _ in range(200):
            out_chunks.append(rs.process(np.zeros(block, dtype=np.float32)))
            total += block
        out = np.concatenate(out_chunks)
        expected = total * SAMPLE_RATE / float(src_rate)
        assert abs(out.size - expected) <= 1.0
        assert np.all(out == 0)


# ---------------------------------------------------------------------------
# 3.3 Voiceprint learning protection + TTS mute
# ---------------------------------------------------------------------------


def test_voiceprint_learning_only_after_verified_addressed_interaction(monkeypatch):
    def callout_resp(explanation: str):
        return {
            "addressed": True, "done": True, "sensitive": False, "speak": "",
            "actions": [{"act": "callout", "x": 300, "y": 300, "text": explanation}],
        }

    class QueueClient:
        def __init__(self, responses):
            self.responses = list(responses)

        def plan(self, payload, timeout=80):
            return dict(self.responses.pop(0))

    client = QueueClient(
        [
            callout_resp("讲解内容一" * 12),
            callout_resp("讲解内容二" * 12),
            callout_resp("讲解内容三" * 12),
            {"addressed": False, "done": True, "sensitive": False, "speak": "", "actions": []},
        ]
    )
    controller, _bridge, _ink = _MAKE(monkeypatch, client)
    learned = []
    controller.audio.confirm_owner = lambda emb: learned.append(emb)
    emb = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)

    # Enqueue alone must not learn; learning happens only after planner says addressed=true.
    controller._handle_user_text("打开计算器", emb, "learning")
    assert learned == []
    kind, text, _emb, meta = controller.task_q.get_nowait()
    assert kind == "task" and meta.get("_emb") is emb
    controller._run_task(text, meta)
    assert len(learned) == 1 and learned[0] is emb

    # uncertain zone is never learned
    controller._handle_user_text("打开设置", emb, "uncertain")
    _, text, _emb, meta = controller.task_q.get_nowait()
    controller._run_task(text, meta)
    assert len(learned) == 1

    # meeting/call context is never learned even for owner zone
    controller._run_task(
        "打开备忘录",
        {"addressee_hint": "force", "voiceprint_zone": "owner", "in_call_app": True, "_emb": emb},
    )
    assert len(learned) == 1

    # not addressed -> not learned
    controller._run_task(
        "再打开一个",
        {"addressee_hint": "force", "voiceprint_zone": "owner", "in_call_app": False, "_emb": emb},
    )
    assert len(learned) == 1


def test_tts_mutes_microphone_input_while_speaking(monkeypatch):
    import deepdive.client.app as app_mod

    controller, _bridge, _ink = _MAKE(monkeypatch, SimpleNamespace(plan=lambda payload, timeout=80: {}))
    muted_calls = []
    controller.audio.set_muted = lambda m: muted_calls.append(bool(m))

    class FakeProc:
        def __init__(self):
            self.done = threading.Event()
            self.terminated = False

        def wait(self):
            self.done.wait(2.0)
            return 0

        def poll(self):
            return 0 if self.done.is_set() else None

        def terminate(self):
            self.terminated = True
            self.done.set()

    procs = []

    def fake_popen(cmd, **kw):
        p = FakeProc()
        procs.append(p)
        return p

    monkeypatch.setattr(app_mod.subprocess, "Popen", fake_popen)
    controller._speak("你好")
    assert muted_calls[-1] is True
    assert controller._tts_proc is procs[0]
    procs[0].done.set()
    assert _wait_until(lambda: controller._tts_proc is None, 1.0)
    assert muted_calls[-1] is False

    controller._speak("再见")
    assert muted_calls[-1] is True
    controller._kill_tts()
    assert muted_calls[-1] is False
    assert procs[1].terminated is True
