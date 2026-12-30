"""P52: privacy center per-app deny list persisted via settings/prefs."""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import ControlCenterWindow, OverlayBridge  # noqa: E402
from deepdive.client.privacy import configured_private_apps, is_private_window  # noqa: E402
from deepdive.config import CONFIG, apply_prefs, load_prefs  # noqa: E402

ROOT = Path(__file__).parents[1]


def test_private_apps_pref_roundtrip_and_privacy_match(tmp_path):
    path = tmp_path / "prefs.json"
    merged = ov.save_prefs({"private_apps": "MyBankApp, 私密记事本"}, path)
    assert merged["private_apps"] == "MyBankApp, 私密记事本"
    assert load_prefs(path)["private_apps"] == "MyBankApp, 私密记事本"

    class Cfg:
        private_apps = ""

    cfg = Cfg()
    apply_prefs({"private_apps": "MyBankApp, 私密记事本"}, cfg, env={}, dotenv_keys=set())
    assert cfg.private_apps == "MyBankApp, 私密记事本"
    # Multi-line paste is normalized to a bounded single-line comma list.
    from deepdive.config import _coerce_pref

    assert "\n" not in _coerce_pref("private_apps", "A\nB")
    assert len(_coerce_pref("private_apps", "x" * 900)) <= 500


def test_configured_private_apps_blocks_custom_app_dynamically(monkeypatch):
    monkeypatch.setattr(CONFIG, "private_apps", "MyBankApp, 私密记事本")
    apps = configured_private_apps()
    assert "mybankapp" in apps and "私密记事本" in apps
    assert is_private_window("MyBankApp") is True
    assert is_private_window("私密记事本") is True
    assert is_private_window("Calculator") is False
    # Removing config restores default policy immediately.
    monkeypatch.setattr(CONFIG, "private_apps", "")
    assert is_private_window("MyBankApp") is False
    assert is_private_window("1Password") is True


def test_control_center_loads_and_saves_extra_private_apps(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(CONFIG, "appearance", "light")
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    monkeypatch.setattr(CONFIG, "private_apps", "OldPrivate")
    bridge = OverlayBridge()
    w = ControlCenterWindow(bridge)
    assert w.private_apps_edit.text() == "OldPrivate"
    seen = []
    bridge.settings_changed.connect(lambda d: seen.append(dict(d)))
    w.private_apps_edit.setText("MyBankApp, 私密记事本")
    w.private_apps_edit.editingFinished.emit()
    app.processEvents()
    assert CONFIG.private_apps == "MyBankApp, 私密记事本"
    assert seen and seen[-1]["private_apps"] == "MyBankApp, 私密记事本"
    saved = load_prefs(tmp_path / "prefs.json")
    assert saved["private_apps"] == "MyBankApp, 私密记事本"
