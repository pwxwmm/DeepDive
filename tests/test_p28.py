"""P28 regression tests: login auto-start LaunchAgent and settings-panel toggle."""
from __future__ import annotations

import os
import plistlib
import runpy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import autostart  # noqa: E402
from deepdive.client.overlay import OverlayBridge, SettingsWindow  # noqa: E402
from deepdive.config import ROOT  # noqa: E402


def test_autostart_plist_enable_disable_and_launcher(tmp_path):
    path = tmp_path / "LaunchAgents" / f"{autostart.LABEL}.plist"
    assert autostart.is_enabled(path) is False

    calls: list[list[str]] = []

    def runner(args):
        calls.append(list(args))

    app_dir = tmp_path / "DeepDive.app"
    app_dir.mkdir()
    assert autostart.set_enabled(True, path=path, app_path=app_dir, runner=runner) is True
    assert path.is_file()
    info = plistlib.loads(path.read_bytes())
    assert info["Label"] == autostart.LABEL
    assert info["RunAtLoad"] is True
    assert info["ProgramArguments"] == ["/usr/bin/open", "-a", str(app_dir)]
    assert calls[0] == ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)]

    assert autostart.set_enabled(False, path=path, runner=runner) is False
    assert not path.exists()
    assert calls[1] == ["launchctl", "bootout", f"gui/{os.getuid()}", str(path)]

    # Without a built .app bundle, fall back to the checkout's start.sh.
    missing_app = tmp_path / "no-such.app"
    assert autostart.launcher_command(missing_app) == ["/bin/bash", str(ROOT / "scripts" / "start.sh")]
    info2 = autostart.build_plist(missing_app)
    assert info2["ProgramArguments"][0] == "/bin/bash"

    # Unwritable parent path fails gracefully (returns False, never raises).
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    bad_path = blocker / "nested" / "agent.plist"
    assert autostart.set_enabled(True, path=bad_path, runner=runner) is False


def test_settings_window_autostart_toggle_and_revert_on_failure(monkeypatch, tmp_path):
    state = {"enabled": False, "fail": False}
    calls: list[bool] = []

    def fake_is_enabled(path=None):
        return state["enabled"]

    def fake_set_enabled(enabled, **kw):
        if state["fail"]:
            return False
        state["enabled"] = bool(enabled)
        calls.append(bool(enabled))
        return True

    monkeypatch.setattr(autostart, "is_enabled", fake_is_enabled)
    monkeypatch.setattr(autostart, "set_enabled", fake_set_enabled)
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    toasts: list[str] = []
    bridge.toast_requested.connect(lambda d: toasts.append(str(d.get("text", ""))))
    window = SettingsWindow(bridge)
    assert window.autostart.isChecked() is False

    window.autostart.setChecked(True)
    assert state["enabled"] is True and calls == [True]
    assert any("已开启登录自启" in t for t in toasts)

    window.autostart.setChecked(False)
    assert state["enabled"] is False and calls == [True, False]
    assert any("已关闭登录自启" in t for t in toasts)

    # Failure: checkbox reverts and a failure toast is shown.
    state["fail"] = True
    window.autostart.setChecked(True)
    assert window.autostart.isChecked() is False
    assert state["enabled"] is False
    assert any("设置登录自启失败" in t for t in toasts)
    window.hide()
