"""P27 regression tests: live status/control-bar toggles and text-input prefill."""
from __future__ import annotations

import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.overlay import (  # noqa: E402
    ControlBarWindow,
    InkState,
    OverlayBridge,
    OverlayWindow,
    SettingsWindow,
    TextInputWindow,
)
from deepdive.config import CONFIG, load_prefs  # noqa: E402


def test_status_pill_and_control_bar_toggle_live(monkeypatch):
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    ink = InkState()
    overlay = OverlayWindow(ink, bridge, show_status=True)
    bridge.show_status_changed.emit(False)
    assert overlay.show_status is False
    bridge.show_status_changed.emit(True)
    assert overlay.show_status is True
    overlay.hide()

    monkeypatch.setattr(CONFIG, "show_control_bar", True)
    bar = ControlBarWindow(bridge)
    bar.show()
    assert bar.isVisible()
    bridge.show_control_bar_changed.emit(False)
    assert not bar.isVisible()
    # Screenshot hide/show cycle must not resurrect a preference-disabled bar.
    ev = threading.Event()
    bridge.show_requested.emit(ev)
    assert not bar.isVisible()
    bridge.show_control_bar_changed.emit(True)
    assert bar.isVisible()
    bridge.hide_requested.emit(ev)
    assert not bar.isVisible()
    bridge.show_requested.emit(ev)
    assert bar.isVisible()
    bar.hide()


def test_settings_window_display_toggles_publish_signals(monkeypatch, tmp_path):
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
    }.items():
        monkeypatch.setattr(CONFIG, key, value)
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    window = SettingsWindow(bridge)
    status_events: list[bool] = []
    bar_events: list[bool] = []
    bridge.show_status_changed.connect(lambda b: status_events.append(bool(b)))
    bridge.show_control_bar_changed.connect(lambda b: bar_events.append(bool(b)))

    window.show_status.setChecked(False)
    window.show_control_bar.setChecked(False)
    assert CONFIG.show_status is False and CONFIG.show_control_bar is False
    assert status_events[-1] is False and bar_events[-1] is False
    saved = load_prefs(tmp_path / "prefs.json")
    assert saved["show_status"] is False and saved["show_control_bar"] is False

    window.show_status.setChecked(True)
    assert CONFIG.show_status is True and status_events[-1] is True
    window.hide()


def test_text_input_prefill_from_bridge():
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    ti = TextInputWindow(bridge)
    plain: list[int] = []
    bridge.text_input_requested.connect(lambda: plain.append(1))

    bridge.request_text_input("查找记忆 ")
    assert plain == []  # prefill path does not use the empty-prompt signal
    assert ti.isVisible()
    assert ti._edit.text() == "查找记忆 "
    assert ti._edit.cursorPosition() == len("查找记忆 ")
    ti.hide()

    bridge.request_text_input()
    assert plain == [1]
    ti.hide()
