"""P44 regression tests: provider model discovery (/api/models) and UI fetch."""
from __future__ import annotations

import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import ControlCenterWindow, OverlayBridge  # noqa: E402
from deepdive.config import CONFIG  # noqa: E402


def test_gateway_models_endpoint_discovers_and_redacts(monkeypatch):
    from fastapi.testclient import TestClient
    from deepdive.server import app as server_mod

    calls: list[dict] = []

    class Resp:
        def __init__(self, code=200, data=None):
            self.status_code = code
            self._data = data if data is not None else {"data": [{"id": "model-b"}, {"id": "model-a"}, {"id": "model-b"}]}

        def json(self):
            return self._data

    class FakeAsyncClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            calls.append({"url": url, "headers": dict(headers or {})})
            if "bad" in url:
                return Resp(401, {"error": "bad key"})
            return Resp()

    monkeypatch.setattr(server_mod.httpx, "AsyncClient", FakeAsyncClient)
    client = TestClient(server_mod.app)
    r = client.post(
        "/api/models",
        json={"api_base": "https://api.example.com/v1/", "api_key": "sk-secret-1234"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["models"] == ["model-b", "model-a"]
    assert data["count"] == 2
    assert calls[-1]["url"] == "https://api.example.com/v1/models"
    assert calls[-1]["headers"]["Authorization"] == "Bearer sk-secret-1234"
    assert "sk-secret" not in r.text

    # chat/completions suffix is normalized before appending /models
    r2 = client.post(
        "/api/models",
        json={"api_base": "https://api.example.com/v1/chat/completions", "api_key": "k"},
    )
    assert r2.status_code == 200 and calls[-1]["url"] == "https://api.example.com/v1/models"
    r3 = client.post("/api/models", json={"api_base": "https://bad.example/v1", "api_key": "k"})
    assert r3.status_code == 400
    r4 = client.post("/api/models", json={"api_base": "ftp://bad", "api_key": "k"})
    assert r4.status_code == 400


def test_control_center_fetch_models_populates_dropdown(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "appearance", "light")
    monkeypatch.setattr(CONFIG, "api_base", "https://api.example.com/v1")
    monkeypatch.setattr(CONFIG, "model", "model-b")
    remote = dict(
        api_base="https://api.example.com/v1",
        model="model-b",
        api_key_configured=True,
        api_key_hint="••••1234",
        source="model.json",
    )
    posts: list[dict] = []

    class Resp:
        def __init__(self, data, code=200):
            self.status_code = code
            self._data = data
            self.text = json.dumps(data)

        def json(self):
            return self._data

    def fake_get(url, **kwargs):
        return Resp(dict(remote))

    def fake_post(url, json=None, headers=None, timeout=None):
        posts.append({"url": url, "json": dict(json or {})})
        if url.endswith("/api/models"):
            return Resp({"models": ["model-a", "model-b", "model-c"], "count": 3})
        return Resp(dict(remote))

    monkeypatch.setattr(ov.httpx, "get", fake_get)
    monkeypatch.setattr(ov.httpx, "post", fake_post)
    bridge = OverlayBridge()
    w = ControlCenterWindow(bridge)
    monkeypatch.setattr(w, "_present", lambda idx: w._switch_tab(idx))
    w.show_config()
    assert w.model_combo.count() >= 3  # presets before fetch
    w.key_edit.setText("sk-test-abcd")
    w._fetch_models()
    for _ in range(150):
        app.processEvents()
        if w.btn_fetch_models.isEnabled() and "已获取" in w.status_label.text():
            break
        time.sleep(0.01)
    assert any(p["url"].endswith("/api/models") for p in posts)
    fetch_post = [p for p in posts if p["url"].endswith("/api/models")][-1]
    assert fetch_post["json"] == {
        "api_base": "https://api.example.com/v1",
        "api_key": "sk-test-abcd",
    }
    items = [w.model_combo.itemText(i) for i in range(w.model_combo.count())]
    assert items == ["model-a", "model-b", "model-c"]
    assert w.model_combo.currentText() == "model-b"
    assert "已获取 3 个模型" in w.status_label.text()
    assert "QPushButton#cpPill:pressed" in w.styleSheet()
