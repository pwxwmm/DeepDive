"""P30 regression tests: light appearance theme helpers, settings toggle and live repaint wiring."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import OverlayBridge, SettingsWindow, TextInputWindow  # noqa: E402
from deepdive.config import CONFIG, load_prefs  # noqa: E402


def test_theme_palette_helpers_switch_with_config(monkeypatch):
    monkeypatch.setattr(CONFIG, "light_theme", False)
    assert ov._is_light() is False
    dark_bg = ov._surface(236)
    dark_fg = ov._ink(255)
    assert (dark_bg.red(), dark_bg.green(), dark_bg.blue()) == (24, 25, 32)
    assert (dark_fg.red(), dark_fg.green(), dark_fg.blue()) == (255, 255, 255)

    monkeypatch.setattr(CONFIG, "light_theme", True)
    assert ov._is_light() is True
    light_bg = ov._surface(236)
    light_fg = ov._ink(255)
    assert light_bg.red() > 200 and light_bg.green() > 200 and light_bg.blue() > 200
    assert light_fg.red() < 60 and light_fg.green() < 60 and light_fg.blue() < 60
    # Explicit callout colors still override the default palette (parse_color path unaffected).
    monkeypatch.setattr(CONFIG, "light_theme", False)


def test_settings_window_light_theme_toggle_persists_and_notifies(monkeypatch, tmp_path):
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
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
        "light_theme": False,
    }.items():
        monkeypatch.setattr(CONFIG, key, value)
    monkeypatch.setattr(ov.autostart, "is_enabled", lambda path=None: False)
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    window = SettingsWindow(bridge)
    ti = TextInputWindow(bridge)
    themes: list[bool] = []
    bridge.theme_changed.connect(lambda b: themes.append(bool(b)))
    assert window.light_theme.isChecked() is False
    assert "#171922" in window.styleSheet()
    assert "rgba(20, 22, 30" in ti._edit.styleSheet()

    window.light_theme.setChecked(True)
    assert CONFIG.light_theme is True
    assert themes == [True]
    assert "#f7f8fb" in window.styleSheet()
    assert "rgba(248, 249, 252" in ti._edit.styleSheet()
    saved = load_prefs(tmp_path / "prefs.json")
    assert saved["light_theme"] is True

    window.light_theme.setChecked(False)
    assert CONFIG.light_theme is False
    assert themes == [True, False]
    assert "#171922" in window.styleSheet()
    assert "rgba(20, 22, 30" in ti._edit.styleSheet()
    window.hide()
    ti.hide()
