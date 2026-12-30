"""P41 regression tests: in-app model configuration + Hub subtitle polish."""
from __future__ import annotations

import json
import os
import stat
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import DeepDiveHub, ModelConfigWindow, OverlayBridge  # noqa: E402
from deepdive.config import CONFIG, Config, apply_model_config, load_model_config  # noqa: E402


def test_gateway_model_config_api_persists_and_redacts(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from deepdive.server import app as server_mod

    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    monkeypatch.setattr(CONFIG, "api_base", "https://old.example/v1")
    monkeypatch.setattr(CONFIG, "api_key", "sk-old-secret-9999")
    monkeypatch.setattr(CONFIG, "model", "old-model")
    secrets: dict[str, str] = {}
    monkeypatch.setattr(server_mod.keychain, "available", lambda: True)
    monkeypatch.setattr(server_mod.keychain, "load_secret", lambda: secrets.get("api_key", ""))
    monkeypatch.setattr(
        server_mod.keychain,
        "save_secret",
        lambda value: secrets.__setitem__("api_key", value) or True,
    )
    client = TestClient(server_mod.app)

    r = client.get("/api/model")
    assert r.status_code == 200
    data = r.json()
    assert data["api_base"] == "https://old.example/v1"
    assert data["model"] == "old-model"
    assert data["api_key_configured"] is True
    assert data["api_key_hint"].endswith("9999")
    assert "sk-old-secret" not in r.text

    r = client.post(
        "/api/model",
        json={
            "api_base": "https://new.example/v1/",
            "model": "deepseek-v4.1-flash",
            "api_key": "sk-new-secret-123456",
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["api_base"] == "https://new.example/v1"
    assert data["model"] == "deepseek-v4.1-flash"
    assert data["api_key_hint"].endswith("3456")
    assert "sk-new-secret" not in r.text
    assert CONFIG.api_base == "https://new.example/v1"
    assert CONFIG.model == "deepseek-v4.1-flash"
    assert CONFIG.api_key == "sk-new-secret-123456"

    cfg_file = tmp_path / "model.json"
    assert cfg_file.is_file()
    assert stat.S_IMODE(cfg_file.stat().st_mode) == 0o600
    stored = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert stored["api_key"] == ""
    assert stored["credential_storage"] == "keychain"
    assert secrets["api_key"] == "sk-new-secret-123456"
    assert "sk-new-secret" not in cfg_file.read_text(encoding="utf-8")
    assert load_model_config(cfg_file)["model"] == "deepseek-v4.1-flash"

    # Leaving api_key empty keeps the existing key while updating endpoint/model.
    r = client.post("/api/model", json={"api_base": "https://third.example/v1", "model": "m3"})
    assert r.status_code == 200 and CONFIG.api_key == "sk-new-secret-123456"

    assert client.post("/api/model", json={"api_base": "ftp://bad", "model": "m"}).status_code == 400
    assert client.post("/api/model", json={"api_base": "https://x", "model": ""}).status_code == 400

    fresh = Config()
    fresh.api_base = ""
    fresh.api_key = ""
    fresh.model = ""
    applied = apply_model_config(fresh, cfg_file)
    assert set(applied) == {"api_base", "api_key", "model"}
    assert fresh.api_base == "https://third.example/v1" and fresh.model == "m3"


def test_model_config_window_load_save_and_hub_entry(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "appearance", "light")
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    requested: list[int] = []
    bridge.model_config_requested.connect(lambda: requested.append(1))
    hub.btn_model.click()
    assert requested == [1]
    assert any(lbl.text() == "看屏 · 对话 · 动手" for lbl in hub.findChildren(type(hub.status_label)))

    class Resp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = json.dumps(data)

        def json(self):
            return self._data

    calls = {"get": 0, "post": []}
    remote = {
        "api_base": "https://api.example.com/v1",
        "model": "deepseek-v4.1-flash",
        "api_key_configured": True,
        "api_key_hint": "••••8888",
    }

    def fake_get(url, headers=None, timeout=None):
        calls["get"] += 1
        assert url.endswith("/api/model")
        return Resp(200, remote)

    def fake_post(url, json=None, headers=None, timeout=None):
        calls["post"].append(dict(json or {}))
        payload = dict(remote)
        payload["api_base"] = str(json.get("api_base"))
        payload["model"] = str(json.get("model"))
        if json.get("api_key"):
            payload["api_key_hint"] = "••••" + str(json["api_key"])[-4:]
        return Resp(200, payload)

    monkeypatch.setattr(ov.httpx, "get", fake_get)
    monkeypatch.setattr(ov.httpx, "post", fake_post)
    w = ModelConfigWindow(bridge)
    monkeypatch.setattr(w, "show", lambda: None)
    monkeypatch.setattr(w, "raise_", lambda: None)
    monkeypatch.setattr(w, "activateWindow", lambda: None)
    monkeypatch.setattr(w, "move", lambda *a: None)
    w.show_config()
    assert calls["get"] == 1
    assert w.base_combo.isEditable() and w.base_combo.count() >= 3
    assert w.model_combo.isEditable() and w.model_combo.count() >= 3
    assert w.base_edit.text() == "https://api.example.com/v1"
    assert w.model_edit.text() == "deepseek-v4.1-flash"
    assert "8888" in w.key_hint.text()
    assert "留空" in w.key_edit.placeholderText()

    w.base_edit.setText("https://api.example.com/v1/")
    w.model_edit.setText("new-model")
    w.key_edit.setText("sk-test-abcdef")
    w._save()
    assert calls["post"] == [
        {
            "api_base": "https://api.example.com/v1",
            "model": "new-model",
            "api_key": "sk-test-abcdef",
        }
    ]
    assert "已保存" in w.status_label.text()
    assert w.key_edit.text() == "" and "cdef" in w.key_hint.text()
