"""P55: macOS accessibility display settings (Reduce Motion / Transparency / Contrast)."""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import apple_style as aps  # noqa: E402
from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import DeepDiveHub, OverlayBridge  # noqa: E402
from deepdive.config import CONFIG  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_reduce_transparency_makes_tokens_and_overlay_surfaces_opaque(monkeypatch):
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    translucent = aps.tokens(True, "graphite")
    assert translucent["window_alpha"] != translucent["window"]
    assert translucent["surface_alpha"] != translucent["surface"]
    assert ov._surface(190).alpha() == 190

    aps.set_accessibility(reduce_transparency=True)
    assert ov.reduce_transparency() is True
    opaque = aps.tokens(True, "graphite")
    assert opaque["window_alpha"] == opaque["window"]
    assert opaque["surface_alpha"] == opaque["surface"]
    assert opaque["control_alpha"] == opaque["surface2"]
    assert ov._surface(190).alpha() == 255
    assert ov._surface(236).alpha() == 255

    monkeypatch.setattr(CONFIG, "appearance", "dark")
    dark = aps.tokens(False, "graphite")
    assert dark["window_alpha"] == "#1c1c1e"
    assert dark["surface_alpha"] == "#2c2c2e"


def test_increase_contrast_strengthens_labels_hairlines_and_borders(monkeypatch):
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    base = aps.tokens(True, "graphite")
    base_border_alpha = ov._border(46).alpha()
    assert base["text"] == "#1d1d1f"

    aps.set_accessibility(increase_contrast=True)
    assert ov.increase_contrast() is True
    strong = aps.tokens(True, "graphite")
    assert strong["text"] == "#000000"
    assert strong["text2"] == "#3a3a3c"
    assert strong["separator"] == "#8e8e93"
    assert strong["border"] != base["border"]
    assert ov._border(46).alpha() > base_border_alpha
    # QSS containing the stronger colours is still gradient-free and legible.
    css = aps.qss("control", True, "graphite")
    assert "#000000" in css and "qlineargradient" not in css

    monkeypatch.setattr(CONFIG, "appearance", "dark")
    strong_dark = aps.tokens(False, "graphite")
    assert strong_dark["text"] == "#ffffff"
    assert ov._border(46).alpha() > int(round(46 * 0.9))


def test_refresh_accessibility_settings_reads_workspace_flags(monkeypatch):
    class _FakeWorkspace:
        def accessibilityDisplayShouldReduceMotion(self):
            return True

        def accessibilityDisplayShouldReduceTransparency(self):
            return False

        def accessibilityDisplayShouldIncreaseContrast(self):
            return True

    class _FakeAppKit:
        class NSWorkspace:
            @staticmethod
            def sharedWorkspace():
                return _FakeWorkspace()

    monkeypatch.setitem(sys.modules, "AppKit", _FakeAppKit)
    flags = ov.refresh_accessibility_settings()
    assert flags == {"reduce_motion": True, "reduce_transparency": False, "increase_contrast": True}
    assert ov.reduce_motion() is True and ov.increase_contrast() is True
    assert ov.reduce_transparency() is False
    assert aps.accessibility() == flags


def test_hub_show_and_hide_skip_animation_with_reduce_motion(monkeypatch):
    app = _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    monkeypatch.setattr(CONFIG, "voice_reply", False)
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    try:
        aps.set_accessibility(reduce_motion=True)
        hub.show_hub(None)
        app.processEvents()
        assert hub.isVisible()
        assert hub.windowOpacity() == 1.0
        assert hub._anim_in == []
        assert hub._anim_out is None
        # Shown instantly at the final placement position (no slide start offset).
        target = hub.pos()
        hub._hide_now()
        hub.move(target.x(), target.y() - 40)
        hub._place_near(None)
        assert hub.pos() == target
        assert hub._last_hidden_at > 0

        hub.show_hub(None)
        app.processEvents()
        assert hub.isVisible()
        hub.hide_animated()
        assert not hub.isVisible()
        assert hub._anim_out is None
        assert hub._last_hidden_at > 0
    finally:
        hub._hide_now()
        hub.close()


def test_icon_buttons_fall_back_to_text_glyph_without_appkit(monkeypatch):
    _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    monkeypatch.setitem(sys.modules, "AppKit", None)
    cc = ov.ControlCenterWindow(OverlayBridge())
    assert cc.btn_top_refresh.text() == "↻"
    assert cc.btn_top_settings.text() == "⚙"
    assert cc.btn_top_refresh.icon().isNull()
    assert cc.btn_top_refresh.accessibleName() == "刷新当前页面"
    assert cc.btn_top_settings.toolTip() == "打开通用设置"
