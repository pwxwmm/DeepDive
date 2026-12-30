"""P38 regression tests: Phase 0 unified Dock, permission onboarding, new brand assets."""
from __future__ import annotations

import io
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image  # noqa: E402
from PySide6.QtCore import QEvent, QRect, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import brand, overlay as ov, permissions  # noqa: E402
from deepdive.client.overlay import (  # noqa: E402
    CommandDockWindow,
    DeepDiveHub,
    OverlayBridge,
    PermissionGuideWindow,
)
from deepdive.config import CONFIG  # noqa: E402


def test_brand_assets_render_png_sizes():
    logo = brand.logo_png(128)
    tpl = brand.template_png(44)
    assert logo[:4] == b"\x89PNG" and tpl[:4] == b"\x89PNG"
    im = Image.open(io.BytesIO(logo))
    assert im.size == (128, 128) and im.mode == "RGBA"
    t = Image.open(io.BytesIO(tpl))
    assert t.size == (44, 44) and t.mode == "RGBA"
    assert t.getbbox() is not None  # visible template glyph


def test_command_dock_submit_prefill_status_and_placement(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "start_awake", True)
    monkeypatch.setattr(CONFIG, "show_control_bar", True)
    monkeypatch.setattr(CONFIG, "show_status", True)
    monkeypatch.setattr(CONFIG, "light_theme", False)
    bridge = OverlayBridge()
    dock = CommandDockWindow(bridge)
    submitted: list[str] = []
    visibility: list[bool] = []
    actions: list[str] = []
    bridge.text_submitted.connect(submitted.append)
    bridge.text_input_visibility.connect(visibility.append)
    bridge.hub_action.connect(actions.append)

    monkeypatch.setattr(ov, "_target_screen_available_geometry", lambda: QRect(0, 25, 1440, 800))
    dock._place()
    assert dock.width() == CommandDockWindow.WIDTH
    assert dock.x() == (1440 - CommandDockWindow.WIDTH) // 2
    assert dock.y() == 25 + 800 - CommandDockWindow.HEIGHT - 14

    dock.show_input_with_prefill("查找记忆 ")
    assert dock.edit.text() == "查找记忆 "
    assert dock.isVisible() is True
    assert visibility and visibility[-1] is True

    dock.edit.setText("打开计算器")
    enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    assert dock.eventFilter(dock.edit, enter) is True
    assert submitted == ["打开计算器"]
    assert dock.edit.text() == ""

    dock.edit.setText("abc")
    esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    assert dock.eventFilter(dock.edit, esc) is True
    assert dock.edit.text() == "" and visibility[-1] is False

    bridge.busy_changed.emit(True)
    assert dock.btn_stop.isVisibleTo(dock)
    dock.btn_stop.click()
    assert actions[-1] == "escape"
    bridge.busy_changed.emit(False)
    assert not dock.btn_stop.isVisibleTo(dock)

    bridge.status_changed.emit("DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)")
    assert "聆听" in dock.status_label.text()
    assert dock.btn_listen.text() == "休眠"
    bridge.status_changed.emit("DeepDive 休眠 (⌥S 唤醒)")
    assert dock.btn_listen.text() == "唤醒"
    bridge.show_status_changed.emit(False)
    assert dock.status_label.isVisibleTo(dock) is False
    bridge.show_control_bar_changed.emit(False)
    assert dock.isVisible() is False
    bridge.show_control_bar_changed.emit(True)
    dock.hide()


def test_permission_module_snapshot_and_open_pane(monkeypatch):
    monkeypatch.setattr(permissions, "accessibility_granted", lambda: True)
    monkeypatch.setattr(permissions, "screen_recording_granted", lambda: False)
    monkeypatch.setattr(permissions, "microphone_status", lambda: "authorized")
    snap = permissions.snapshot()
    assert snap == {"accessibility": "granted", "screen": "missing", "microphone": "granted"}

    opened: list[list[str]] = []
    monkeypatch.setattr(permissions.subprocess, "Popen", lambda args, **kw: opened.append(list(args)))
    assert permissions.open_pane("accessibility") is True
    assert "Privacy_Accessibility" in opened[-1][-1]
    assert permissions.open_pane("screen") is True and "Privacy_ScreenCapture" in opened[-1][-1]
    assert permissions.open_pane("microphone") is True and "Privacy_Microphone" in opened[-1][-1]
    assert permissions.open_pane("unknown") is False


def test_permission_guide_window_states_and_buttons(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "light_theme", False)
    state = {"accessibility": "missing", "screen": "missing", "microphone": "unknown"}
    monkeypatch.setattr(permissions, "snapshot", lambda: dict(state))
    opened: list[str] = []
    monkeypatch.setattr(permissions, "open_pane", lambda kind: opened.append(kind) or True)
    bridge = OverlayBridge()
    w = PermissionGuideWindow(bridge)
    assert "未授权" in w._row_status["accessibility"].text()
    assert w._row_btn["accessibility"].isEnabled() is True
    assert w.btn_done.text() == "稍后再说"
    w._row_btn["accessibility"].click()
    w._row_btn["screen"].click()
    assert opened == ["accessibility", "screen"]

    state.update({"accessibility": "granted", "screen": "granted", "microphone": "granted"})
    w.refresh()
    assert "已授权" in w._row_status["accessibility"].text()
    assert w._row_btn["accessibility"].isEnabled() is False
    assert w.btn_done.text() == "开始使用"
    w.show_guide()
    assert w.isVisible() is True
    w.hide()


def test_hub_permissions_button_emits_action(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "voice_reply", False)
    monkeypatch.setattr(CONFIG, "light_theme", False)
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    actions: list[str] = []
    bridge.hub_action.connect(actions.append)
    hub.btn_permissions.click()
    assert actions == ["permissions"]
