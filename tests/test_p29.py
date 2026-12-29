"""P29 regression tests: settings-panel voice command and text input history."""
from __future__ import annotations

import os
import runpy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client.overlay import OverlayBridge, TextInputWindow  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_settings_command_parsing_and_handler(monkeypatch):
    from deepdive.client.app import is_settings_command

    assert is_settings_command("设置面板")
    assert is_settings_command("打开设置面板")
    assert is_settings_command("显示设置")
    assert not is_settings_command("设置")
    assert not is_settings_command("打开系统设置")
    assert not is_settings_command("帮我打开设置面板")

    class Client:
        def plan(self, payload, timeout=80):
            raise AssertionError("settings command must not call planner")

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    opened = []
    controller.bridge.request_settings = lambda: opened.append(1)
    controller._handle_user_text("设置面板", None, "text")
    assert opened == [1]
    assert controller.task_q.empty()
    assert any("设置面板" in s for s in bridge.statuses)
    controller._handle_help()
    assert "设置面板" in bridge.callouts[-1]["text"]


def test_text_input_history_recall_and_draft_restore():
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    ti = TextInputWindow(bridge)
    submitted: list[str] = []
    bridge.text_submitted.connect(lambda t: submitted.append(t))

    def key(k):
        return QKeyEvent(QEvent.Type.KeyPress, k, Qt.KeyboardModifier.NoModifier)

    for text in ("第一条", "第二条", "第二条"):  # consecutive duplicate not stored twice
        ti._edit.setText(text)
        assert ti.eventFilter(ti._edit, key(Qt.Key.Key_Return)) is True
    assert submitted == ["第一条", "第二条", "第二条"]
    assert ti._history == ["第一条", "第二条"]

    bridge.request_text_input()
    assert ti.isVisible()
    ti._edit.setText("草稿")
    ti._history_pos = None
    assert ti.eventFilter(ti._edit, key(Qt.Key.Key_Up)) is True
    assert ti._edit.text() == "第二条"
    ti.eventFilter(ti._edit, key(Qt.Key.Key_Up))
    assert ti._edit.text() == "第一条"
    ti.eventFilter(ti._edit, key(Qt.Key.Key_Up))  # stay at oldest
    assert ti._edit.text() == "第一条"
    ti.eventFilter(ti._edit, key(Qt.Key.Key_Down))
    assert ti._edit.text() == "第二条"
    ti.eventFilter(ti._edit, key(Qt.Key.Key_Down))
    assert ti._edit.text() == "草稿"
    ti.eventFilter(ti._edit, key(Qt.Key.Key_Down))
    assert ti._edit.text() == "草稿"
    # Reopening clears the history cursor but keeps history entries for next time.
    bridge.request_text_input("查找记忆 ")
    assert ti._edit.text() == "查找记忆 "
    assert ti._history == ["第一条", "第二条"]
    ti.hide()
