"""P40 regression tests: call-mode bubble UI, fast chat gateway, barge-in."""
from __future__ import annotations

import asyncio
import os
import threading
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import app as app_mod  # noqa: E402
from deepdive.client import audio as audio_mod  # noqa: E402
from deepdive.client.overlay import CallWindow, DeepDiveHub, OverlayBridge, InkState  # noqa: E402
from deepdive.config import CONFIG  # noqa: E402
from deepdive.prompts import build_call_messages  # noqa: E402
from deepdive.protocol import ChatRequest  # noqa: E402


def test_call_messages_and_fast_chat_endpoint(monkeypatch):
    req = ChatRequest(
        user_text="你好",
        history=[
            {"role": "user", "content": "在吗"},
            {"role": "assistant", "content": "在的"},
            {"role": "system", "content": "ignored"},
        ],
    )
    msgs = build_call_messages(req)
    assert msgs[0]["role"] == "system" and "实时语音通话" in msgs[0]["content"]
    assert [m["role"] for m in msgs[1:]] == ["user", "assistant", "user"]
    assert msgs[-1]["content"] == "你好"

    from fastapi.testclient import TestClient
    from deepdive.server import app as server_mod

    async def fake_chat(r):
        assert r.user_text == "你好"
        return "你好，我在听。"

    monkeypatch.setattr(server_mod, "chat_reply_async", fake_chat)
    client = TestClient(server_mod.app)
    r = client.post("/api/chat", json={"user_text": "你好", "history": []})
    assert r.status_code == 200
    data = r.json()
    assert data["reply"] == "你好，我在听。"
    assert "_latency_ms" in data


def test_call_window_bubble_controls_transcript_and_timer(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "appearance", "light")
    bridge = OverlayBridge()
    w = CallWindow(bridge)
    actions: list[str] = []
    texts: list[str] = []
    bridge.hub_action.connect(actions.append)
    bridge.text_submitted.connect(texts.append)

    monkeypatch.setattr(w, "_place", lambda: None)
    bridge.notify_call_state({"active": True, "muted": False, "started_at": time.time() - 65})
    app.processEvents()
    assert w._active is True and w.isVisible() is True
    assert w.timer_label.text() in ("01:05", "01:06")
    assert w.btn_mute.text() == "静音"

    bridge.notify_call_transcript("user", "你好")
    bridge.notify_call_transcript("assistant", "你好呀")
    app.processEvents()
    assert "你：你好" in w.transcript_label.text()
    assert "DeepDive：你好呀" in w.transcript_label.text()

    w.btn_mute.click()
    w.btn_hangup.click()
    w.edit.setText("打字消息")
    w.btn_send.click()
    assert actions == ["call_mute_toggle", "call_hangup"]
    assert texts == ["打字消息"] and w.edit.text() == ""

    bridge.notify_call_state({"active": True, "muted": True, "started_at": time.time()})
    app.processEvents()
    assert w.btn_mute.text() == "取消静音"
    assert "静音" in w.subtitle_label.text()
    bridge.notify_call_state({"active": False, "muted": False, "started_at": 0.0})
    app.processEvents()
    assert w.isVisible() is False


def test_hub_call_button_and_call_state(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "voice_reply", False)
    monkeypatch.setattr(CONFIG, "appearance", "light")
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    actions: list[str] = []
    bridge.hub_action.connect(actions.append)
    assert "语音通话" in hub.btn_call.text()
    hub.btn_call.click()
    assert actions == ["call_toggle"]
    bridge.notify_call_state({"active": True, "muted": False, "started_at": time.time()})
    app.processEvents()
    assert "结束" in hub.btn_call.text()
    bridge.notify_call_state({"active": False, "muted": False, "started_at": 0.0})
    app.processEvents()
    assert "语音通话" in hub.btn_call.text()


def test_call_mode_fast_chat_and_hangup(monkeypatch):
    app = QApplication.instance() or QApplication([])
    # Avoid touching real desktop / memory / telemetry in the controller.
    class FakeAudio:
        def __init__(self, *a, **k):
            self.awake = True
            self.engine = SimpleNamespace(ready=True)
            self.speaking_calls: list[tuple[bool, bool]] = []

        def start(self):
            pass

        def stop(self):
            pass

        def set_awake(self, v):
            self.awake = bool(v)

        def toggle_awake(self):
            self.awake = not self.awake
            return self.awake

        def set_muted(self, m):
            pass

        def set_speaking(self, speaking, allow_barge_in=False):
            self.speaking_calls.append((bool(speaking), bool(allow_barge_in)))

        def confirm_owner(self, emb):
            pass

    class FakeExecutor:
        def __init__(self, *a, **k):
            self.abort_event = threading.Event()
            self.screen = (1440, 900)

        def reset_abort(self):
            self.abort_event.clear()

        def cancel(self):
            self.abort_event.set()

        def release_all(self):
            pass

        def set_screen(self, w, h):
            self.screen = (w, h)

    class FakeMemory:
        def __init__(self):
            self.events = []

        def recent(self, limit=5, max_age_s=3600):
            return []

        def add_event(self, **kw):
            self.events.append(kw)

        def clear(self):
            self.events.clear()

        def close(self):
            pass

    class FakeTelemetry:
        def __init__(self, *a, **k):
            self.events = []

        def record(self, event):
            self.events.append(dict(event))

    class FakeStream:
        def __init__(self, *a, **k):
            self.running = False

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

        def latest(self, max_age_s=None):
            return None

    class FakeClient:
        def __init__(self):
            self.chat_calls: list[dict] = []
            self.plan_calls: list[dict] = []

        def chat(self, payload, timeout=35.0):
            self.chat_calls.append(dict(payload))
            return {"reply": "你好，我在听。"}

        def plan(self, payload, timeout=80.0):
            self.plan_calls.append(dict(payload))
            return {"addressed": True, "done": True, "sensitive": False, "speak": "ok", "actions": []}

        def close(self):
            pass

    monkeypatch.setattr(app_mod, "AudioEngine", FakeAudio)
    monkeypatch.setattr(app_mod, "MacExecutor", FakeExecutor)
    monkeypatch.setattr(app_mod, "MemoryStore", FakeMemory)
    monkeypatch.setattr(app_mod, "Telemetry", FakeTelemetry)
    monkeypatch.setattr(app_mod, "ScreenStream", FakeStream)

    bridge = OverlayBridge()
    states: list[dict] = []
    transcripts: list[dict] = []
    statuses: list[str] = []
    bridge.call_state_changed.connect(lambda d: states.append(dict(d)))
    bridge.call_transcript.connect(lambda d: transcripts.append(dict(d)))
    bridge.status_changed.connect(statuses.append)
    ctrl = app_mod.DeepDiveController(bridge, InkState())
    ctrl.client = FakeClient()
    spoken: list[str] = []
    monkeypatch.setattr(ctrl, "_speak", lambda text: spoken.append(text))

    ctrl._handle_call_start()
    assert ctrl.call_active is True and ctrl.awake is True and ctrl.audio.awake is True
    assert states and states[-1]["active"] is True

    # Text/voice in call mode with casual content uses /api/chat without screenshots.
    ctrl._handle_user_text("你好", None, "text")
    kind, text, emb, meta = ctrl.task_q.get_nowait()
    ctrl._begin_busy()
    ctrl._run_task(text, meta)
    ctrl._finish_busy()
    app.processEvents()
    assert ctrl.client.chat_calls and ctrl.client.chat_calls[0]["user_text"] == "你好"
    assert ctrl.client.plan_calls == []
    assert spoken == ["你好，我在听。"]
    assert ctrl.call_chat_history[-2:] == [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好，我在听。"},
    ]
    assert any(t["role"] == "assistant" and "你好" in t["text"] for t in transcripts)

    ctrl._handle_call_mute_toggle()
    assert ctrl.call_active is True and ctrl.awake is False and ctrl.audio.awake is False
    ctrl._handle_call_mute_toggle()
    assert ctrl.awake is True and ctrl.audio.awake is True

    ctrl._handle_call_hangup()
    assert ctrl.call_active is False and ctrl.awake is False and ctrl.audio.awake is False
    assert states[-1]["active"] is False
    app.processEvents()
    assert statuses and "通话已结束" in statuses[-1]


def test_audio_engine_energy_barge_in(monkeypatch):
    class FakeVad:
        def is_speech_frame(self, frame):
            return False

        def reset(self):
            pass

    class FakeEngine:
        voiceprint = SimpleNamespace(enabled=True, is_calibrated=False)

        def transcribe(self, *a, **k):
            raise AssertionError("energy gate should trigger before ASR")

    monkeypatch.setattr(audio_mod, "LocalSenseVoice", lambda: FakeEngine())
    monkeypatch.setattr(audio_mod, "LocalSileroVAD", lambda: FakeVad())
    barge = threading.Event()
    engine = audio_mod.AudioEngine(
        on_partial=lambda *_a: None,
        on_final=lambda *_a: None,
        on_state=lambda *_a: None,
        start_awake=True,
        on_barge_in=barge.set,
    )
    engine._stop.clear()
    engine._awake.set()
    t = threading.Thread(target=engine._process_loop, daemon=True)
    t.start()
    try:
        engine.set_speaking(True, allow_barge_in=True)
        assert engine.muted is False and engine.speaking is True
        # Quiet TTS echo baseline, then loud owner speech.
        for _ in range(8):
            engine._frame_q.put(np.full(audio_mod.FRAME_SIZE, 0.001, dtype=np.float32))
            time.sleep(0.01)
        for _ in range(6):
            engine._frame_q.put(np.full(audio_mod.FRAME_SIZE, 0.2, dtype=np.float32))
            time.sleep(0.01)
        assert barge.wait(timeout=2.0)
    finally:
        engine.set_speaking(False)
        engine._stop.set()
        t.join(timeout=1.0)
