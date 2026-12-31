"""P54: overlay self-drawn layer follows Apple SwiftUI semantic tokens.

Covers the on-screen paint layer (status pill, callout card, annotation, toast,
red-pen ink, ConfirmBar, StopButton, ControlBar): semantic status colours,
neutral translucent materials, theme accent instead of legacy purple, and
offscreen rendering smoke checks.
"""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import apple_style as aps  # noqa: E402
from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import (  # noqa: E402
    ConfirmBarWindow,
    ControlBarWindow,
    InkState,
    OverlayBridge,
    OverlayWindow,
    StopButtonWindow,
)
from deepdive.config import CONFIG  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _paint_widget(widget, w: int, h: int) -> QImage:
    widget.resize(w, h)
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(0)
    widget.render(img)
    return img


def test_status_colors_follow_apple_system_semantics(monkeypatch):
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    assert ov.status_color("listening").name() == "#34c759"
    assert ov.status_color("speech").name() == "#ff9500"
    assert ov.status_color("thinking").name() == "#ff9500"
    assert ov.status_color("steering").name() == "#ff9500"
    assert ov.status_color("executing").name() == "#007aff"
    assert ov.status_color("sleeping").name() == "#8e8e93"
    assert ov.status_color("error").name() == "#ff3b30"
    monkeypatch.setattr(CONFIG, "appearance", "dark")
    assert ov.status_color("listening").name() == "#30d158"
    assert ov.status_color("speech").name() == "#ff9f0a"
    assert ov.status_color("executing").name() == "#0a84ff"
    assert ov.status_color("sleeping").name() == "#8e8e93"
    assert ov.status_color("error").name() == "#ff3b30"


def test_overlay_surfaces_use_neutral_macos_tokens_not_theme_tint(monkeypatch):
    monkeypatch.setattr(CONFIG, "theme_name", "violet")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    surface = ov._surface(236)
    assert (surface.red(), surface.green(), surface.blue(), surface.alpha()) == (255, 255, 255, 236)
    assert ov._ink(255).name() == "#1d1d1f"
    assert ov._ink_soft(255).name() == "#6e6e73"
    assert ov._semantic("red").name() == "#ff3b30"
    assert ov._border(46).name() == "#3c3c43" and ov._border(46).alpha() == 46
    # Accent still follows the selected theme (violet here, system blue in graphite).
    assert ov._accent().name() == "#7c5cff"
    monkeypatch.setattr(CONFIG, "appearance", "dark")
    dark = ov._surface(236)
    assert (dark.red(), dark.green(), dark.blue(), dark.alpha()) == (44, 44, 46, 236)
    assert ov._ink(255).name() == "#f5f5f7"
    assert ov._border(46).name() == "#ffffff"
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    assert ov._accent().name() == "#0a84ff"


def test_on_color_picks_readable_foreground():
    assert aps.on_color("#ff3b30") == "#ffffff"
    assert aps.on_color("#34c759") == "#1d1d1f"
    assert ov._on_color("#007aff").name() == "#ffffff"
    assert ov._on_color("#ff9f0a").name() == "#1d1d1f"


def test_window_stylesheets_have_no_legacy_gradients_or_violet(monkeypatch):
    _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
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
    bridge = OverlayBridge()
    factories = (
        ov.CallWindow,
        ov.DeepDiveHub,
        ov.CommandDockWindow,
        ov.PermissionGuideWindow,
        ov.ControlCenterWindow,
        ov.TextInputWindow,
        ov.SettingsWindow,
    )
    for factory in factories:
        widget = factory(bridge)
        try:
            css = widget.styleSheet()
            if factory is ov.TextInputWindow:
                css = widget._edit.styleSheet()
            assert css, factory.__name__
            assert "qlineargradient" not in css, factory.__name__
            for legacy in ("#7c5cff", "#9d7bff", "#6a4ae6", "124,92,255", "250,248,255", "30,20,52", "#f7f4fc", "#1c1828"):
                assert legacy not in css, (factory.__name__, legacy)
        finally:
            widget.hide()


def test_overlay_source_has_no_gradients(monkeypatch):
    src = Path(ov.__file__).read_text(encoding="utf-8")
    assert "qlineargradient" not in src
    assert "qradialgradient" not in src


def test_semantic_helper_resolves_every_token_including_rgba(monkeypatch):
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    for light in (True, False):
        monkeypatch.setattr(CONFIG, "appearance", "light" if light else "dark")
        tokens = aps.tokens(light, "graphite")
        for key, value in tokens.items():
            if not str(value).startswith(("#", "rgba(")):
                continue
            color = ov._semantic(key)
            assert color.isValid(), (key, value)
            assert color.alpha() > 0, (key, value)
            assert color.name() != "#ff00ff", f"token failed to parse: {key}={value}"
        scrim = ov._semantic("scrim")
        assert 60 <= scrim.alpha() <= 140, "scrim keeps its embedded translucency"
        assert ov._semantic("red", 128).alpha() == 128
        assert ov._semantic("scrim", 0).alpha() == 0


def test_overlay_paint_layer_has_no_legacy_hardcoded_colors():
    src = Path(ov.__file__).read_text(encoding="utf-8")
    for legacy in (
        "150, 124, 255",  # old purple callout arrow
        "255, 45, 60",  # old ink red
        "255, 69, 58",  # old stop red
        "255, 90, 70",  # old annotation red
        "255, 110, 90",  # old callout ring
        "28, 150, 88",  # old hardcoded confirm green
        "255, 159, 10, 220",  # old control bar pause orange
        "140, 109, 255",  # old executing purple status
        "58, 124, 255",  # old brand blue
        # legacy violet-tinted self-drawn widget colours
        "124, 92, 255",
        "92, 63, 214",
        "30, 20, 52",
        "150, 126, 250",
        "166, 148, 255",
        "168, 146, 255",
        "198, 184, 255",
        "221, 212, 255",
        "235, 229, 255",
        "238, 232, 255",
        "247, 244, 255",
        "224, 228, 240",
        "210, 69, 59",
        "242, 244, 249",
        "218, 222, 235",
        "235, 240, 250",
        "222, 228, 240",
        "28, 30, 38",
        "122, 129, 150",
        "138, 144, 164",
    ):
        assert legacy not in src, f"legacy literal still present: {legacy}"


def test_control_center_icon_buttons_use_symbols_with_accessible_names(monkeypatch):
    _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    cc = ov.ControlCenterWindow(OverlayBridge())
    for btn, label, symbol in (
        (cc.btn_top_refresh, "刷新当前页面", "arrow.clockwise"),
        (cc.btn_top_settings, "打开通用设置", "gearshape"),
    ):
        assert btn.toolTip() == label
        assert btn.accessibleName() == label
        assert btn.property("sfSymbol") == symbol
    # SF Symbols are available on macOS 11+; off-macOS the glyph fallback stays.
    pixmap = ov._sf_symbol_pixmap("arrow.clockwise", 15)
    if pixmap is not None:
        assert not pixmap.isNull() and pixmap.width() > 0
        assert not cc.btn_top_refresh.icon().isNull()
        assert cc.btn_top_refresh.text() == ""
    else:
        assert cc.btn_top_refresh.text() == "↻"
        assert cc.btn_top_settings.text() == "⚙"


def test_self_drawn_widgets_follow_semantic_tokens(monkeypatch):
    _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")

    tile = ov._ActionTile("对话\n⌥S")
    tile.resize(140, 48)
    tile.setChecked(True)
    img = _paint_widget(tile, 140, 48)
    # Checked tile: accent-tinted fill (light: accent 12% over white) and accent title text.
    corner = img.pixelColor(70, 24)
    assert corner.blue() > corner.red(), "checked tile should carry accent tint"
    assert img.pixelColor(4, 4).alpha() > 0

    row = ov._ListRow("退出", danger=True, chevron=False)
    img = _paint_widget(row, 180, 32)
    # Danger row text uses system red (#ff3b30).
    reds = sum(
        1
        for x in range(12, 120)
        for y in range(4, 28)
        if img.pixelColor(x, y).red() > 200 and img.pixelColor(x, y).green() < 110
    )
    assert reds > 10, "danger row should render in system red"

    switch = ov._SwitchRow("显示状态")
    switch.resize(220, 34)
    switch.setChecked(True)
    img = _paint_widget(switch, 220, 34)
    # Track spans x = 176..208 (knob is on the right when checked, left when off).
    track = img.pixelColor(179, 17)
    assert track.blue() > 200 and track.red() < 80, "checked switch track uses accent"
    switch.setChecked(False)
    img = _paint_widget(switch, 220, 34)
    track = img.pixelColor(202, 17)
    assert track.red() > 200 and track.green() > 200 and track.blue() > 200



def test_overlay_window_paints_semantic_callout_toast_and_status(monkeypatch):
    _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    monkeypatch.setattr(ov, "_screen_insets", lambda: (0.0, 0.0, 0.0, 0.0))
    bridge = OverlayBridge()
    win = OverlayWindow(InkState(), bridge, show_status=True)
    try:
        win.resize(1200, 800)
        win._status = "DeepDive 聆听中"
        win._status_key = "listening"
        win._callouts = [{"x": 300, "y": 300, "title": "讲解", "text": "说明文字"}]
        win._toasts = [{"text": "已复制到剪贴板"}]
        win._annotations = [{"x": 200, "y": 200, "label": "按钮"}]
        win._drawings = [{"shape": "arrow", "x": 600, "y": 500, "x2": 700, "y2": 560}]

        img = QImage(1200, 800, QImage.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        try:
            win._paint_all(painter)
        finally:
            painter.end()

        # Callout card interior is the neutral light surface (#ffffff), not a tinted card.
        # Target (300,300)/1000 maps to (360,240); the card sits right of it.
        card_pixel = img.pixelColor(700, 212)
        assert (card_pixel.red(), card_pixel.green(), card_pixel.blue()) == (255, 255, 255)
        assert card_pixel.alpha() >= 230

        # Theme accent (system blue) is used for the callout arrow/ring.
        accent_pixels = 0
        for yy in range(150, 360):
            for xx in range(300, 830):
                c = img.pixelColor(xx, yy)
                if c.alpha() >= 120 and c.blue() > 200 and c.red() < 60 and c.green() < 170:
                    accent_pixels += 1
        assert accent_pixels > 20, "callout pointer should use theme accent"

        # The listening status dot in the bottom-right pill uses system green.
        green_pixels = 0
        for yy in range(700, 800):
            for xx in range(900, 1200):
                c = img.pixelColor(xx, yy)
                if c.alpha() >= 120 and c.green() > 170 and c.red() < 90 and c.blue() < 130:
                    green_pixels += 1
        assert green_pixels > 4, "listening status dot should use system green"

    finally:
        win._timer.stop()
        win.hide()


def test_spotlight_scrim_stays_translucent(monkeypatch):
    _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    monkeypatch.setattr(ov, "_screen_insets", lambda: (0.0, 0.0, 0.0, 0.0))
    win = OverlayWindow(InkState(), OverlayBridge(), show_status=False)
    try:
        win.resize(1200, 800)
        img = QImage(1200, 800, QImage.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        try:
            win._paint_drawing(painter, {"shape": "spotlight", "x": 700, "y": 640, "x2": 820, "y2": 760})
        finally:
            painter.end()
        # Spotlight scrim must stay translucent (~40% dark), never opaque black.
        scrim = img.pixelColor(60, 60)
        assert 60 <= scrim.alpha() <= 140, f"spotlight scrim alpha regressed: {scrim.alpha()}"
        assert scrim.red() < 40 and scrim.green() < 40 and scrim.blue() < 40
        clear = img.pixelColor(910, 560)  # inside (0.70..0.82, 0.64..0.76) * (1200, 800)
        assert clear.alpha() < 40, "spotlight area should stay unshaded"
    finally:
        win._timer.stop()
        win.hide()


def test_long_text_is_elided_and_stays_within_bounds(monkeypatch):
    _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    monkeypatch.setattr(CONFIG, "appearance", "light")
    monkeypatch.setattr(ov, "_screen_insets", lambda: (0.0, 0.0, 0.0, 0.0))

    class _Cap:
        def __init__(self) -> None:
            self.rects: list[tuple[float, float, float, float]] = []
            self.texts: list[str] = []

        def __getattr__(self, name: str):
            def _noop(*_a, **_k):
                return None

            return _noop

        def drawRoundedRect(self, rect, *_a, **_k) -> None:
            self.rects.append((rect.x(), rect.y(), rect.width(), rect.height()))

        def drawText(self, rect, flags, text, *_a, **_k) -> None:
            if isinstance(text, str) and text:
                self.texts.append(text)

    win = OverlayWindow(InkState(), OverlayBridge(), show_status=True)
    try:
        win.resize(1000, 700)
        # Status pill: elides long status text instead of running off the left edge.
        win._status = "指令内容" * 120
        win._status_key = "executing"
        cap = _Cap()
        win._paint_status(cap)
        x, _y, w, _h = cap.rects[-1]
        assert x >= 0 and x + w <= win.width() + 0.5, f"status pill out of bounds: {x}+{w}"
        assert cap.texts and cap.texts[-1].endswith("…")

        # Callout: long body is trimmed with an ellipsis and the card stays on screen.
        long_text = "讲解文本内容" * 150
        cap = _Cap()
        win._paint_callout(cap, {"x": 300, "y": 300, "title": "讲解", "text": long_text})
        cx, cy, cw, ch = cap.rects[0]
        assert cx >= 10 - 0.5 and cy >= 10 - 0.5
        assert cx + cw <= win.width() - 10 + 0.5 and cy + ch <= win.height() - 10 + 0.5
        assert ch <= 14 + 24 + 6 + 240 + 14 + 0.5
        body = cap.texts[-1]
        assert body != long_text and body.endswith("…") and len(body) < len(long_text)

        # Toast: extremely long text stays fully inside the window.
        cap = _Cap()
        win._paint_toast(cap, {"text": "很长的内容" * 800})
        tx, ty, tw, th = cap.rects[-1]
        assert tx >= 0 and tx + tw <= win.width() + 0.5
        assert ty >= 0 and ty + th <= win.height() + 0.5
    finally:
        win._timer.stop()
        win.hide()


def _check_confirm_colors(light: bool) -> None:
    bridge = OverlayBridge()
    confirm = ConfirmBarWindow(bridge)
    confirm._pending = True
    img = _paint_widget(confirm, 270, 42)
    left = img.pixelColor(67, 21)
    assert left.blue() > 230 and left.red() < 60 and 100 < left.green() < 170, "confirm uses accent fill"
    right = img.pixelColor(202, 21)
    if light:
        assert right.red() > 230 and right.green() > 230 and right.blue() > 230, "light cancel uses neutral surface"
    else:
        assert 30 <= right.red() <= 70 and 30 <= right.green() <= 70 and 30 <= right.blue() <= 80, (
            "dark cancel uses dark neutral surface"
        )
    assert right.alpha() >= 220
    confirm.hide()


def test_confirm_stop_and_control_bar_render_semantic_controls(monkeypatch):
    _app()
    monkeypatch.setattr(CONFIG, "theme_name", "graphite")
    for light in (True, False):
        monkeypatch.setattr(CONFIG, "appearance", "light" if light else "dark")
        _check_confirm_colors(light)
    monkeypatch.setattr(CONFIG, "appearance", "light")

    bridge = OverlayBridge()

    stop = StopButtonWindow(bridge)
    img = _paint_widget(stop, 118, 36)
    square = img.pixelColor(22, 18)
    assert square.red() > 240 and square.green() < 90 and square.blue() < 80, "stop square is system red"
    stop.hide()

    bar = ControlBarWindow(bridge)
    img = _paint_widget(bar, 320, 40)
    stop_cell = img.pixelColor(220, 20)
    assert stop_cell.red() > 240 and stop_cell.green() < 110 and stop_cell.blue() < 100
    assert stop_cell.alpha() >= 200
    bar.hide()
