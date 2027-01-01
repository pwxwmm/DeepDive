"""P53: Apple SwiftUI-style semantic tokens and surface styling."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import apple_style as aps  # noqa: E402
from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import ControlCenterWindow, DeepDiveHub, OverlayBridge  # noqa: E402
from deepdive.config import CONFIG  # noqa: E402


def test_semantic_tokens_light_dark_and_system_blue_graphite():
    light = aps.tokens(True, "graphite")
    dark = aps.tokens(False, "graphite")
    assert light["window"] == "#f5f5f7" and dark["window"] == "#1c1c1e"
    assert light["surface"] == "#ffffff" and dark["surface"] == "#2c2c2e"
    assert light["accent"] == "#007aff" and dark["accent"] == "#0a84ff"
    assert light["on_accent"] == "#ffffff"
    assert light["text"] != dark["text"] and light["separator"] != dark["separator"]
    assert aps.rgba("#ff3b30", 0.5) == "rgba(255,59,48,128)"


def test_swiftui_overrides_remove_gradients_and_enforce_minimum_legibility():
    for bundle in ("control", "hub", "call", "dock", "permission"):
        for light in (True, False):
            css = aps.qss(bundle, light, "graphite")
            assert css and "qlineargradient" not in css
            assert "font-size: 9px" not in css and "font-size: 8px" not in css
    hub = aps.qss("hub", True, "graphite")
    assert "QFrame#card" in hub and "rgba(245,245,247" in hub
    assert "QPushButton#callBtn" in hub and "#007aff" in hub
    control = aps.qss("control", True, "graphite")
    assert "QFrame#cpCard" in control and "font-size: 13px" in control
    assert "QPushButton#cpTopTab:checked" in control


def test_windows_append_apple_style_on_light_and_dark(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    bridge = OverlayBridge()
    cc = ControlCenterWindow(bridge)
    hub = DeepDiveHub(bridge)
    light_css = cc.styleSheet()
    assert "#007aff" in light_css, "ControlCenter must apply the semantic accent"
    assert "QFrame#cpCard" in light_css and "QWidget#cpRoot" in light_css
    assert "qlineargradient" not in light_css
    assert "rgba(245,245,247" in hub.styleSheet()
    assert "QPushButton#callBtn" in hub.styleSheet()
    monkeypatch.setattr(CONFIG, "appearance", "dark")
    bridge.theme_changed.emit(False)
    dark_css = cc.styleSheet()
    assert "#0a84ff" in dark_css and "#1c1c1e" in dark_css
    assert "QFrame#cpCard" in dark_css
    assert "rgba(28,28,30" in hub.styleSheet()
    assert "QPushButton#callBtn" in hub.styleSheet()


def test_modern_number_field_has_no_qt_arrows_and_steps_cleanly():
    app = QApplication.instance() or QApplication([])
    field = ov._NumberField()
    field.setRange(0, 10)
    field.setSingleStep(5)
    field.setSuffix(" ms")
    seen = []
    field.valueChanged.connect(lambda v: seen.append(v))
    field.setValue(5)
    field._plus.click()
    assert field.value() == 10 and seen[-1] == 10
    assert field._plus.isEnabled() is False and field._minus.isEnabled() is True
    field._minus.click()
    assert field.value() == 5
    assert field._spin.buttonSymbols() == ov.QAbstractSpinBox.ButtonSymbols.NoButtons
    css = aps.qss("control", True, "graphite")
    assert "QFrame#numField" in css and "QPushButton#numStepBtn" in css
    assert "::up-button" in css and "width: 0px" in css


def test_control_center_uses_compact_swiftui_settings_geometry():
    app = QApplication.instance() or QApplication([])
    cc = ControlCenterWindow(OverlayBridge())
    assert cc.minimumWidth() <= 780 and cc.width() <= 840
    assert cc._page_titles == ("模型", "通用", "状态")
    assert cc.windowTitle() == "模型 - DeepDive"
    cc._switch_tab(1)
    assert cc.windowTitle() == "通用 - DeepDive"
    cc.show()
    app.processEvents()
    try:
        assert cc.isVisible()
        assert all(not b.hasFocus() for b in cc._nav_buttons)
    finally:
        cc.hide()


def test_control_center_keeps_user_resized_height_across_tabs():
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    # Fresh window: switching tabs uses the per-page default heights.
    fresh = ControlCenterWindow(bridge)
    fresh._switch_tab(1)
    assert fresh.height() == 676
    fresh._switch_tab(2)
    assert fresh.height() == 580
    fresh.hide()
    # Manually resized window: the user's height survives tab switching.
    resized = ControlCenterWindow(bridge)
    resized.resize(820, 900)
    resized._switch_tab(1)
    assert resized.height() == 900
    resized._switch_tab(2)
    assert resized.height() == 900
    resized.hide()
    app.processEvents()
