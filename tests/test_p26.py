"""P26 regression tests: persistent prefs and graphical settings panel."""
from __future__ import annotations

import os
import runpy
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.overlay import OverlayBridge, SettingsWindow  # noqa: E402
from deepdive.config import CONFIG, Config, apply_prefs, load_prefs, save_prefs  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_prefs_roundtrip_validation_and_env_precedence(tmp_path):
    p = tmp_path / "prefs.json"
    merged = save_prefs(
        {
            "cursor_speed": 9,
            "jpeg_quality": 5,
            "voice_reply": "false",
            "unknown": 1,
            "image_max_width": "abc",
            "stream_interval_ms": 799,
        },
        p,
    )
    assert merged["cursor_speed"] == 4.0
    assert merged["jpeg_quality"] == 20
    assert merged["voice_reply"] is False
    assert merged["stream_interval_ms"] == 799
    assert "unknown" not in merged and "image_max_width" not in merged
    assert load_prefs(p) == merged

    cfg = Config()
    applied = apply_prefs(merged, cfg=cfg, env={})
    assert "cursor_speed" in applied and cfg.cursor_speed == 4.0
    assert cfg.jpeg_quality == 20 and cfg.voice_reply is False and cfg.stream_interval_ms == 799

    # Explicit env/.env values win; an unset env field lets the pref apply.
    cfg2 = Config()
    cfg2.cursor_speed = 1.5
    applied2 = apply_prefs(
        merged, cfg=cfg2, env={"DEEPDIVE_CURSOR_SPEED": "2.0", "DEEPDIVE_VOICE_REPLY": ""}
    )
    assert "cursor_speed" not in applied2 and cfg2.cursor_speed == 1.5
    assert "voice_reply" in applied2 and cfg2.voice_reply is False

    # Values that merely came from .env are overridden by saved panel prefs.
    cfg2b = Config()
    applied2b = apply_prefs(
        merged,
        cfg=cfg2b,
        env={"DEEPDIVE_CURSOR_SPEED": "1.0"},
        dotenv_keys={"DEEPDIVE_CURSOR_SPEED"},
    )
    assert "cursor_speed" in applied2b and cfg2b.cursor_speed == 4.0

    # Corrupt/invalid files never crash and invalid values are ignored.
    p.write_text("{not json", encoding="utf-8")
    assert load_prefs(p) == {}
    cfg3 = Config()
    assert apply_prefs({"jpeg_quality": "bad", "cursor_speed": float("nan")}, cfg=cfg3, env={}) == []
    assert cfg3.jpeg_quality == 72


def test_settings_window_applies_persists_and_syncs(monkeypatch, tmp_path):
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    monkeypatch.setattr(CONFIG, "cursor_speed", 1.0)
    monkeypatch.setattr(CONFIG, "voice_reply", False)
    monkeypatch.setattr(CONFIG, "click_hover_ms", 20)
    monkeypatch.setattr(CONFIG, "jpeg_quality", 72)
    monkeypatch.setattr(CONFIG, "screen_stream_enabled", True)
    monkeypatch.setattr(CONFIG, "stream_interval_ms", 550)
    monkeypatch.setattr(CONFIG, "image_max_width", 1920)
    monkeypatch.setattr(CONFIG, "memory_enabled", True)
    monkeypatch.setattr(CONFIG, "click_animate", True)

    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    shown = []
    bridge.settings_requested.connect(lambda: shown.append(1))
    window = SettingsWindow(bridge)
    assert window.cursor_speed.value() == 1.0
    assert window.jpeg_quality.value() == 72

    changes = []
    bridge.settings_changed.connect(lambda d: changes.append(dict(d)))
    window.cursor_speed.setValue(2.5)
    assert CONFIG.cursor_speed == 2.5
    assert changes and changes[-1]["cursor_speed"] == 2.5
    saved = load_prefs(tmp_path / "prefs.json")
    assert saved["cursor_speed"] == 2.5

    window.voice.setChecked(True)
    assert CONFIG.voice_reply is True
    assert any(c.get("voice_reply") is True for c in changes)
    assert load_prefs(tmp_path / "prefs.json")["voice_reply"] is True

    window.jpeg_quality.setValue(55)
    window.click_hover.setValue(35)
    window.click_animate.setChecked(False)
    window.image_width.setValue(1280)
    window.stream_interval.setValue(800)
    window.memory.setChecked(False)
    saved = load_prefs(tmp_path / "prefs.json")
    assert saved["jpeg_quality"] == 55 and saved["click_hover_ms"] == 35
    assert saved["click_animate"] is False and saved["image_max_width"] == 1280
    assert saved["stream_interval_ms"] == 800 and saved["memory_enabled"] is False

    # External toggle (tray/voice command) syncs the checkbox without re-saving.
    before = dict(load_prefs(tmp_path / "prefs.json"))
    bridge.notify_voice_reply(False)
    assert window.voice.isChecked() is False
    assert load_prefs(tmp_path / "prefs.json") == before

    # Tray entry asks the window to show; it reloads current CONFIG values.
    window.hide()
    bridge.request_settings()
    assert shown == [1]
    assert window.isVisible() is True
    window.hide()


def test_controller_apply_runtime_settings_updates_stream_and_voice(monkeypatch):
    controller, bridge, _ink = _MAKE(monkeypatch, SimpleNamespace(plan=lambda *a, **k: {}))
    monkeypatch.setattr(CONFIG, "voice_reply", False)

    class StubStream:
        def __init__(self):
            self.interval = 0.55
            self.stopped = 0

        def set_interval(self, seconds):
            self.interval = seconds

        def stop(self):
            self.stopped += 1

    stub = StubStream()
    controller.stream = stub

    controller._apply_runtime_settings({"stream_interval_ms": 900, "screen_stream_enabled": False})
    assert abs(stub.interval - 0.9) < 1e-9
    assert stub.stopped == 1

    controller._apply_runtime_settings({"voice_reply": True})
    assert CONFIG.voice_reply is True
    assert "语音朗读回复已开启" in bridge.statuses[-1]
