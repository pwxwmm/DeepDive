"""P30 regression tests: adaptive system appearance (auto/light/dark) and theme propagation."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import OverlayBridge, SettingsWindow, TextInputWindow  # noqa: E402
from deepdive.config import CONFIG, Config, apply_prefs, save_prefs  # noqa: E402


def test_theme_palette_follows_system_and_overrides(monkeypatch):
    monkeypatch.setattr(ov, "_system_is_light", lambda: False)
    monkeypatch.setattr(CONFIG, "appearance", "auto")
    assert ov.theme_is_light() is False
    # Overlay surfaces follow macOS semantic tokens (neutral dark surface),
    # not the selected accent theme's tinted legacy palette.
    dark_bg = ov._surface(236)
    assert (dark_bg.red(), dark_bg.green(), dark_bg.blue()) == (44, 44, 46)
    assert dark_bg.alpha() == 236

    monkeypatch.setattr(ov, "_system_is_light", lambda: True)
    assert ov.theme_is_light() is True
    light_bg = ov._surface(236)
    assert light_bg.red() > 220 and light_bg.green() > 220 and light_bg.blue() > 220
    assert (light_bg.red(), light_bg.green(), light_bg.blue()) == (255, 255, 255)

    monkeypatch.setattr(CONFIG, "appearance", "dark")
    assert ov.theme_is_light() is False
    monkeypatch.setattr(CONFIG, "appearance", "light")
    assert ov.theme_is_light() is True


def test_appearance_pref_roundtrip():
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "prefs.json"
        assert save_prefs({"appearance": "dark"}, p)["appearance"] == "dark"
        assert save_prefs({"appearance": "neon"}, p)["appearance"] == "dark"  # invalid ignored
        cfg = Config()
        assert "appearance" in apply_prefs({"appearance": "light"}, cfg=cfg, env={})
        assert cfg.appearance == "light"
        assert apply_prefs({"appearance": "bogus"}, cfg=cfg, env={}) == []


def test_theme_changed_restyles_settings_and_text_input(monkeypatch):
    monkeypatch.setattr(CONFIG, "appearance", "auto")
    monkeypatch.setattr(ov, "_system_is_light", lambda: True)
    for key, value in {
        "voice_reply": False,
        "cursor_speed": 1.0,
        "click_animate": True,
        "click_hover_ms": 20,
        "screen_stream_enabled": True,
        "stream_interval_ms": 550,
        "image_max_width": 1920,
        "jpeg_quality": 72,
        "memory_enabled": True,
        "show_status": True,
        "show_control_bar": True,
    }.items():
        monkeypatch.setattr(CONFIG, key, value)
    monkeypatch.setattr(ov.autostart, "is_enabled", lambda path=None: False)
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    window = SettingsWindow(bridge)
    ti = TextInputWindow(bridge)
    assert "#f5f5f7" in window.styleSheet()
    assert "rgba(245,245,247" in ti._edit.styleSheet() or "rgba(245, 245, 247" in ti._edit.styleSheet()

    monkeypatch.setattr(ov, "_system_is_light", lambda: False)
    bridge.theme_changed.emit(False)
    assert "#1c1c1e" in window.styleSheet()
    assert "rgba(28,28,30" in ti._edit.styleSheet() or "rgba(28, 28, 30" in ti._edit.styleSheet()

    monkeypatch.setattr(ov, "_system_is_light", lambda: True)
    bridge.theme_changed.emit(True)
    assert "#f5f5f7" in window.styleSheet()
    assert "rgba(245,245,247" in ti._edit.styleSheet() or "rgba(245, 245, 247" in ti._edit.styleSheet()
    window.hide()
    ti.hide()
