"""P37 regression tests: DeepDive Hub popover state sync, actions, theme and placement."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import DeepDiveHub, OverlayBridge  # noqa: E402
from deepdive.config import CONFIG, load_prefs  # noqa: E402


class _FakeScreen:
    def geometry(self):
        return QRect(0, 0, 1440, 900)

    def availableGeometry(self):
        return QRect(0, 25, 1440, 800)


def test_hub_actions_emit_expected_signals(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "voice_reply", False)
    monkeypatch.setattr(CONFIG, "light_theme", False)
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    actions: list[str] = []
    settings: list[int] = []
    quits: list[int] = []
    bridge.hub_action.connect(actions.append)
    bridge.settings_requested.connect(lambda: settings.append(1))
    bridge.quit_requested.connect(lambda: quits.append(1))

    hub.btn_text.click()
    hub.btn_pen.click()
    bridge.busy_changed.emit(True)
    hub.btn_pause.click()
    hub.btn_stop.click()
    hub.btn_mem_show.click()
    hub.btn_mem_search.click()
    hub.btn_diag.click()
    hub.btn_help.click()
    hub.btn_settings.click()
    hub.btn_quit.click()
    assert actions == [
        "text_input",
        "pen",
        "pause_toggle",
        "escape",
        "memory_show",
        "memory_search",
        "diagnose",
        "help",
    ]
    assert settings == [1] and quits == [1]

    hub.btn_voice.click()
    assert actions[-1] == "voice_reply_toggle"


def test_hub_state_sync_and_pause_text(monkeypatch):
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    bridge.status_changed.emit("DeepDive 休眠 (⌥S 唤醒)")
    assert hub._awake is False and "已休眠" in hub.btn_awake.text()
    assert "休眠" in hub.status_label.text()
    bridge.status_changed.emit("DeepDive 聆听中")
    assert hub._awake is True and "聆听中" in hub.btn_awake.text()

    bridge.busy_changed.emit(True)
    assert hub.btn_pause.isEnabled() and hub.btn_stop.isEnabled()
    bridge.paused_changed.emit(True)
    assert hub.btn_pause.text() == "继续"
    bridge.paused_changed.emit(False)
    assert hub.btn_pause.text() == "暂停"
    bridge.pen_mode_changed.emit(True)
    assert hub.btn_pen.isChecked() and "退出圈选" in hub.btn_pen.text()
    bridge.busy_changed.emit(False)
    assert not hub.btn_pause.isEnabled() and not hub.btn_stop.isEnabled()


def test_hub_theme_toggle_persists_and_emits(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    monkeypatch.setattr(CONFIG, "appearance", "auto")
    monkeypatch.setattr(CONFIG, "voice_reply", False)
    monkeypatch.setattr(ov, "_system_is_light", lambda: False)
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    themes: list[bool] = []
    bridge.theme_changed.connect(lambda b: themes.append(bool(b)))
    assert "跟随系统" in hub.btn_appearance.text()
    hub.btn_appearance.click()  # auto -> light
    assert CONFIG.appearance == "light"
    assert themes == [True]
    assert load_prefs(tmp_path / "prefs.json")["appearance"] == "light"
    assert "浅色" in hub.btn_appearance.text()
    # Light mode uses the neutral macOS window surface token (no legacy violet gradient).
    assert "rgba(245,245,247" in hub.styleSheet()
    assert "qlineargradient" not in hub.styleSheet()
    hub.btn_appearance.click()  # light -> dark
    assert CONFIG.appearance == "dark"
    assert themes == [True, False]
    assert "深色" in hub.btn_appearance.text()


def test_hub_placement_under_menu_bar_and_clamped_to_screen(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "display_index", 0)
    monkeypatch.setattr(ov.QApplication, "screens", lambda: [_FakeScreen()])
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    hub._place_near(QRect(1650, 0, 30, 24))
    assert hub.y() == 31  # below 25px menu bar
    assert hub.x() == 1439 - hub.width() - 8  # clamped to right edge
    hub._place_near(None)
    assert hub.y() == 31 and hub.x() >= 8
