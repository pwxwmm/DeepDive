"""P21 regression tests: stream privacy gate, privacy blocks stream start, cancellable gateway requests."""
from __future__ import annotations

import base64
import http.server
import io
import json
import runpy
import threading
import time
from pathlib import Path

from PIL import Image

from deepdive.client.app import GatewayClient
from deepdive.client.stream import ScreenStream

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _jpeg(color=(180, 180, 180)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, format="JPEG")
    return buf.getvalue()


def test_stream_allow_fn_skips_private_frames_and_clears_latest():
    allowed = {"ok": False}
    captured = {"n": 0}

    def capture():
        captured["n"] += 1
        data = _jpeg()
        return base64.b64encode(data).decode("ascii"), 1440, 900, data

    stream = ScreenStream(capture, interval_s=0.02, allow_fn=lambda: allowed["ok"])
    stream.start()
    try:
        time.sleep(0.12)
        assert captured["n"] == 0
        assert stream.latest() is None
        assert stream.stats()["skipped"] >= 1
        allowed["ok"] = True
        end = time.monotonic() + 1.0
        while time.monotonic() < end and captured["n"] < 2:
            time.sleep(0.01)
        assert captured["n"] >= 2
        assert stream.latest(max_age_s=1.0) is not None
        allowed["ok"] = False
        time.sleep(0.1)
        assert stream.latest() is None  # private window clears cache
    finally:
        stream.stop()


def test_private_window_prevents_stream_start(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def plan(self, payload, timeout=80):
            raise AssertionError("must not call model in private window")

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    monkeypatch.setattr(app_mod, "is_private_window", lambda app, title="": True)
    monkeypatch.setattr(app_mod, "frontmost_app", lambda: {"app": "1Password", "pid": 1, "bundle_id": ""})
    monkeypatch.setattr(app_mod, "frontmost_title", lambda pid=None: "Vault")
    called = {"capture": 0}

    def fake_capture(**kw):
        called["capture"] += 1
        return ("FRAME", 1440, 900, b"jpeg")

    monkeypatch.setattr(app_mod, "capture_jpeg", fake_capture)
    controller._run_task("查看密码", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "private_window_blocked"
    assert controller.stream.started == 0
    assert called["capture"] == 0


def test_stream_allowed_checks_private_windows(monkeypatch):
    import deepdive.client.app as app_mod

    controller, _bridge, _ink = _MAKE(monkeypatch, None)
    monkeypatch.setattr(app_mod, "frontmost_app", lambda: {"app": "Safari", "pid": 7})
    monkeypatch.setattr(app_mod, "frontmost_title", lambda pid=None: "DeepDive - GitHub")
    monkeypatch.setattr(app_mod, "is_private_window", lambda app, title="": ("InPrivate" in title))
    assert controller._stream_allowed() is True
    monkeypatch.setattr(app_mod, "frontmost_title", lambda pid=None: "InPrivate - Bing")
    assert controller._stream_allowed() is False


def test_gateway_client_cancel_event_interrupts_slow_http_request():
    started = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                self.rfile.read(length)
            except Exception:
                pass
            started.set()
            time.sleep(2.0)
            try:
                body = json.dumps({"addressed": True, "done": True, "sensitive": False, "speak": "", "actions": []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                pass

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    client = GatewayClient(f"http://127.0.0.1:{port}", "")
    cancel = threading.Event()
    result = {}

    def call():
        try:
            result["resp"] = client.plan({"frame_b64": "x", "user_text": "x"}, timeout=5.0, cancel_event=cancel)
        except Exception as e:
            result["err"] = e

    t0 = time.monotonic()
    ct = threading.Thread(target=call, daemon=True)
    ct.start()
    try:
        assert started.wait(1.0)
        cancel.set()
        ct.join(timeout=1.5)
        elapsed = time.monotonic() - t0
        assert not ct.is_alive(), "cancelled request thread should exit promptly"
        assert "err" in result
        assert elapsed < 1.8
    finally:
        cancel.set()
        client.close()
        srv.shutdown()
        srv.server_close()
