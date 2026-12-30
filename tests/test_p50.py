"""P50: one-shot mode permission, privacy wipe, accessibility focus, model checksums."""
from __future__ import annotations

import os
import runpy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from deepdive.client import app as app_mod  # noqa: E402
from deepdive.client import overlay as ov  # noqa: E402
from deepdive.client.overlay import ControlCenterWindow, DeepDiveHub, OverlayBridge  # noqa: E402
from deepdive.config import CONFIG  # noqa: E402

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]
ROOT = Path(__file__).parents[1]


class _PlanClient:
    def __init__(self):
        self.plans = []

    def plan(self, payload, timeout=80):
        self.plans.append(dict(payload))
        return {
            "addressed": True, "done": True, "sensitive": False, "speak": "",
            "actions": [{"act": "callout", "x": 300, "y": 300, "text": "这是一段足够长的安全示例讲解卡片内容。"}],
        }


def _pop_and_run(ctrl):
    _kind, text, _emb, meta = ctrl.task_q.get_nowait()
    ctrl._run_task(text, meta)
    return meta


def test_chat_mode_desktop_request_can_be_authorized_once_without_changing_mode(monkeypatch, tmp_path):
    gw = _PlanClient()
    ctrl, _bridge, _ink = _MAKE(monkeypatch, gw)
    monkeypatch.setattr(CONFIG, "interaction_mode", "chat")
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    assert app_mod.requires_control_mode("打开计算器") is True
    ctrl._run_task("打开计算器", {"addressee_hint": "force"})
    assert gw.plans == [] and ctrl._pending_mode_request is not None
    assert ctrl._pending_mode_request["required"] == "control"
    assert CONFIG.interaction_mode == "chat"
    ctrl._handle_user_text("允许本次操作", None, "text")
    meta = _pop_and_run(ctrl)
    assert meta["one_shot_mode"] == "control"
    assert len(gw.plans) == 1 and gw.plans[0]["context"]["mode"] == "control"
    assert CONFIG.interaction_mode == "chat"  # never persists the grant
    tasks = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "completed"


def test_view_request_requires_matching_one_shot_grant(monkeypatch, tmp_path):
    gw = _PlanClient()
    ctrl, bridge, _ink = _MAKE(monkeypatch, gw)
    monkeypatch.setattr(CONFIG, "interaction_mode", "chat")
    monkeypatch.setattr(CONFIG, "data_dir", tmp_path)
    assert app_mod.requires_control_mode("帮我看下这个报错") is False
    ctrl._run_task("帮我看下这个报错", {"addressee_hint": "force"})
    assert gw.plans == [] and ctrl._pending_mode_request["required"] == "view"
    ctrl._handle_user_text("允许本次操作", None, "text")
    assert ctrl.task_q.empty() and ctrl._pending_mode_request is not None
    assert any("更高权限" in s for s in bridge.statuses)
    ctrl._handle_user_text("允许本次看屏", None, "text")
    meta = _pop_and_run(ctrl)
    assert meta["one_shot_mode"] == "view"
    assert gw.plans and gw.plans[0]["context"]["mode"] == "annotate"
    assert CONFIG.interaction_mode == "chat"


def test_hub_timeline_shows_one_click_allow_for_blocked_mode_task(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ov, "_system_is_light", lambda: True)
    bridge = OverlayBridge()
    hub = DeepDiveHub(bridge)
    actions = []
    bridge.hub_action.connect(actions.append)
    assert hub.btn_activity_allow.isHidden() is True
    bridge.agent_activity.emit([
        {"type": "run_started"},
        {"type": "run_finished", "outcome": "mode_blocked", "required_mode": "control"},
    ])
    assert hub.btn_activity_allow.isHidden() is False
    assert hub.btn_activity_allow.text() == "允许本次操作"
    hub.btn_activity_allow.click()
    assert actions == ["allow_once"]
    bridge.agent_activity.emit([
        {"type": "run_started"},
        {"type": "run_finished", "outcome": "completed"},
    ])
    assert hub.btn_activity_allow.isHidden() is True


def test_privacy_wipe_clears_memory_voiceprint_telemetry_and_history(monkeypatch):
    ctrl, bridge, _ink = _MAKE(monkeypatch, object())
    calls = {"memory": 0, "vp": 0, "telemetry": 0}

    class Mem:
        def clear(self):
            calls["memory"] += 1

    class Tel:
        def clear(self):
            calls["telemetry"] += 1

    ctrl.memory = Mem()
    ctrl.telemetry = Tel()
    ctrl.audio.clear_owner_profile = lambda: (calls.__setitem__("vp", calls["vp"] + 1) or True)
    ctrl.history = ["旧历史"]
    ctrl.call_chat_history = [{"role": "user", "content": "旧对话"}]
    ctrl._pending_mode_request = {"text": "x", "required": "control"}
    ctrl._wipe_local_data()
    assert calls == {"memory": 1, "vp": 1, "telemetry": 1}
    assert ctrl.history == [] and ctrl.call_chat_history == []
    assert ctrl._pending_mode_request is None
    assert any("已清除全部本地隐私数据" in s for s in bridge.statuses)


def test_telemetry_clear_removes_metrics_and_backup(tmp_path):
    from deepdive.metrics import Telemetry

    path = tmp_path / "metrics.jsonl"
    path.write_text("{}\n", encoding="utf-8")
    path.with_name("metrics.jsonl.1").write_text("{}\n", encoding="utf-8")
    tel = Telemetry(path=path, enabled=True)
    tel.clear()
    assert not path.exists() and not path.with_name("metrics.jsonl.1").exists()


def test_wipe_button_requires_second_click_and_emits_signal(monkeypatch):
    app = QApplication.instance() or QApplication([])
    bridge = OverlayBridge()
    w = ControlCenterWindow(bridge)
    called = []
    bridge.local_data_wipe_requested.connect(lambda: called.append(1))
    assert w._wipe_armed is False
    w.btn_wipe_local.click()
    assert w._wipe_armed is True and "再次点击" in w.btn_wipe_local.text()
    assert called == []
    w.btn_wipe_local.click()
    assert w._wipe_armed is False and called == [1]


def test_accessibility_focus_and_model_checksums_are_pinned():
    overlay_text = (ROOT / "deepdive" / "client" / "overlay.py").read_text(encoding="utf-8")
    assert "setFocusPolicy(Qt.NoFocus)" not in overlay_text
    assert "hasFocus()" in overlay_text
    dl = (ROOT / "scripts" / "download_models.py").read_text(encoding="utf-8")
    assert "EXPECTED_SHA256" in dl and "SHA-256 verification failed" in dl
    import re

    hashes = re.findall(r'"([0-9a-f]{64})"', dl)
    assert len(hashes) >= 4
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for text in (ci, rel):
        assert not re.search(r"uses:\s+actions/[^@\s]+@v\d", text)
        assert re.search(r"uses:\s+actions/checkout@[0-9a-f]{40}", text)
