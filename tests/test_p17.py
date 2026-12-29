"""P17 regression tests: continuous screen stream, control bar, pause/resume, end session."""
from __future__ import annotations

import base64
import io
import os
import runpy
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.overlay import ControlBarWindow, OverlayBridge  # noqa: E402
from deepdive.client.stream import ScreenStream  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _wait_until(pred, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def _jpeg(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), color).save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def test_screen_stream_keeps_latest_and_bounded_changed_frames():
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255)]
    idx = {"i": 0}

    def capture():
        c = colors[idx["i"] % len(colors)]
        idx["i"] += 1
        data = _jpeg(c)
        return base64.b64encode(data).decode("ascii"), 1440, 900, data

    stream = ScreenStream(capture, interval_s=0.03, max_changed=2)
    stream.start()
    try:
        assert _wait_until(lambda: stream.stats()["frames"] >= 5, 2.0)
        latest = stream.latest(max_age_s=1.0)
        assert latest is not None and latest["screen_w"] == 1440 and latest["screen_h"] == 900
        assert latest["bytes"] > 100
        assert stream.latest(max_age_s=-0.001) is None
        changed = stream.changed_frames()
        assert len(changed) == 2  # bounded
        assert stream.stats()["changed"] >= 2
    finally:
        stream.stop()
    assert stream.running is False


def test_plan_uses_fresh_stream_frame_when_no_ink_and_direct_capture_with_ink(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def __init__(self):
            self.requests = []

        def plan(self, payload, timeout=80):
            self.requests.append(payload)
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "讲解结果卡片" * 8}],
            }

    client = Client()
    controller, bridge, ink = _MAKE(monkeypatch, client)
    streamed_frame = {
        "b64": "STREAMB64",
        "screen_w": 1440,
        "screen_h": 900,
        "data": b"stream-data",
        "ts": time.monotonic(),
    }

    class StubStream:
        def start(self):
            pass

        def stop(self):
            pass

        def latest(self, max_age_s=None):
            return streamed_frame

    controller.stream = StubStream()
    captured = {"n": 0, "b64": "DIRECTB64"}

    def fake_capture(**kw):
        captured["n"] += 1
        return captured["b64"], 1440, 900, b"direct-data"

    monkeypatch.setattr(app_mod, "capture_jpeg", fake_capture)

    controller._run_task("无墨迹任务", {"addressee_hint": "force"})
    assert client.requests[-1]["frame_b64"] == "STREAMB64"
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert steps[-1]["frame_source"] == "stream"
    assert captured["n"] == 0

    ink.add_stroke([(10, 10), (90, 90)])
    controller._run_task("有墨迹任务", {"addressee_hint": "force"})
    assert client.requests[-1]["frame_b64"] == "DIRECTB64"
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert steps[-1]["frame_source"] == "direct"
    assert captured["n"] == 1


def test_control_bar_button_hit_testing_and_signals():
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    bar = ControlBarWindow(bridge)
    bar.resize(320, 40)
    awake, text, pause, stop, end = [], [], [], [], []
    bridge.toggle_awake_requested.connect(lambda: awake.append(1))
    bridge.text_input_requested.connect(lambda: text.append(1))
    bridge.pause_toggle_requested.connect(lambda: pause.append(1))
    bridge.stop_requested.connect(lambda: stop.append(1))
    bridge.end_session_requested.connect(lambda: end.append(1))

    margin = 8.0
    bw = (320 - margin * 2) / 5
    names = [bar._button_hit(margin + bw * (i + 0.5), 20) for i in range(5)]
    assert names == ["awake", "text", "pause", "stop", "end"]
    assert bar._button_hit(2, 20) == ""

    def press(name_index: int):
        x = margin + bw * (name_index + 0.5)
        ev = SimpleNamespace(button=lambda: Qt.LeftButton, position=lambda: QPointF(x, 20))
        bar.mousePressEvent(ev)

    press(0)
    press(1)
    press(2)
    assert bar._paused is True
    press(3)
    press(4)
    assert bar._paused is False
    assert len(awake) == len(text) == len(pause) == len(stop) == len(end) == 1
    bar.hide()


def test_pause_mid_multistep_blocks_next_plan_until_resumed(monkeypatch):
    class Client:
        def __init__(self):
            self.requests = []

        def plan(self, payload, timeout=80):
            self.requests.append(payload)
            if len(self.requests) == 1:
                return {
                    "addressed": True, "done": False, "sensitive": False, "speak": "",
                    "actions": [{"act": "wait", "ms": 1}],
                }
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "完成",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "完成卡片" * 10}],
            }

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    orig_exec = controller.executor.execute_batch
    calls = {"n": 0}

    def wrapped(actions, w=None, h=None):
        res = orig_exec(actions, w, h)
        calls["n"] += 1
        if calls["n"] == 1:
            controller._handle_pause_toggle()  # pause right after the first batch
        return res

    controller.executor.execute_batch = wrapped
    worker = threading.Thread(target=controller._worker_loop, daemon=True)
    worker.start()
    controller._handle_user_text("多步任务", None, "text")
    try:
        assert _wait_until(lambda: controller._paused.is_set(), 2.0)
        time.sleep(0.55)  # allow settle to finish and the loop to reach the pause gate
        assert len(client.requests) == 1
        assert controller.busy is True
        assert any("已暂停" in s for s in bridge.statuses)
        controller._handle_pause_toggle()  # resume
        assert _wait_until(lambda: not controller.busy and len(client.requests) == 2, 2.0)
        assert controller.memory.events and controller.memory.events[-1]["summary"].startswith("完成")
    finally:
        controller._worker_stop.set()
        worker.join(timeout=1.0)


def test_end_session_stops_pending_and_sleeps(monkeypatch):
    class SensitiveClient:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": True, "speak": "确认",
                "actions": [{"act": "click", "x": 100, "y": 100}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, SensitiveClient())
    controller._run_task("删除文件", {"addressee_hint": "force"})
    assert controller._has_pending_confirm()
    controller._handle_end_session()
    assert controller._has_pending_confirm() is False
    assert controller.awake is False
    assert controller.audio.awake is False
    assert any("已休眠" in s for s in bridge.statuses[-3:])
