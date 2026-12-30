"""P47 regression tests: fixes from the independent Agent Runtime review."""
from __future__ import annotations

import copy
import io
import runpy
from pathlib import Path

from PIL import Image, ImageDraw

from deepdive.agent.verifier import verify_frame_change

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _jpeg(level: int = 40, *, marker: bool = False) -> bytes:
    im = Image.new("RGB", (160, 100), (level, level, level))
    if marker:
        ImageDraw.Draw(im).rectangle((20, 20, 140, 80), fill=(255 - level, 255 - level, 255 - level))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


class _SensitiveClient:
    def __init__(self, actions=None):
        self.actions = actions if actions is not None else [{"act": "click", "x": 400, "y": 300}]

    def plan(self, payload, timeout=80):
        return {
            "addressed": True,
            "done": True,
            "sensitive": True,
            "speak": "已经提交",
            "actions": copy.deepcopy(self.actions),
        }


def _pending_controller(monkeypatch):
    import deepdive.client.app as app_mod

    ctrl, bridge, _ink = _MAKE(monkeypatch, _SensitiveClient())
    monkeypatch.setattr(ctrl, "_speak", lambda _t: None)
    ctrl._run_task("提交这张表单", {"addressee_hint": "force"})
    assert ctrl._has_pending_confirm()
    state = ctrl._pending_confirm_state
    run_id = state["agent_run_id"]
    assert ctrl.agent_runtime.sessions.get(run_id).status == "running"
    return ctrl, bridge, run_id


def test_pending_confirm_stop_end_hangup_escape_terminate_runtime(monkeypatch):
    actions = [
        ("stop", lambda c, q: c._request_stop("test")),
        ("end", lambda c, q: c._handle_end_session()),
        ("escape", lambda c, q: c._handle_escape()),
        ("hangup", lambda c, q: (setattr(c, "call_active", True), c._handle_call_hangup())),
    ]
    for label, trigger in actions:
        ctrl, _bridge, run_id = _pending_controller(monkeypatch)
        trigger(ctrl, None)
        run = ctrl.agent_runtime.sessions.get(run_id)
        assert run.status != "running", label
        assert not ctrl._has_pending_confirm(), label
        # Finished/cancelled runs can never be authorized again, even with confirmed=True.
        decision = ctrl.agent_runtime.authorize(run_id, "desktop.execute_batch", confirmed=True)
        assert decision.effect == "deny", label
        assert not any(r.run_id == run_id and r.status == "running"
                       for r in ctrl.agent_runtime.sessions.recent_runs()), label
        permissions = [e for e in ctrl.agent_runtime.sessions.events(run_id) if e["type"] == "permission"]
        assert permissions and permissions[-1]["effect"] == "deny"


def test_confirm_validation_failure_terminates_runtime(monkeypatch):
    ctrl, _bridge, run_id = _pending_controller(monkeypatch)
    # Make the bound action invalid before confirmation consumes it.
    ctrl._pending_auth.actions[0] = {"act": "click", "x": 9999, "y": 300}
    ctrl._execute_confirmed()
    run = ctrl.agent_runtime.sessions.get(run_id)
    assert run.status != "running"
    assert ctrl.executor.calls == []
    assert ctrl.agent_runtime.authorize(run_id, "desktop.execute_batch", confirmed=True).effect == "deny"


def test_confirmed_verification_uses_fresh_before_not_stale_planning_frame(monkeypatch):
    import deepdive.client.app as app_mod

    ctrl, _bridge, _ink = _MAKE(monkeypatch, _SensitiveClient())
    monkeypatch.setattr(ctrl, "_speak", lambda _t: None)
    # Planning sees A; after confirmation the real pre/action/post screen is B throughout.
    a, b = _jpeg(30), _jpeg(210)
    frames = iter((a, b, b))
    monkeypatch.setattr(app_mod, "capture_jpeg", lambda **kw: ("FRAME", 1440, 900, next(frames)))
    ctrl._run_task("提交这张表单", {"addressee_hint": "force"})
    assert ctrl._has_pending_confirm()
    ctrl._execute_confirmed()
    tasks = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "completed_unverified"
    assert ctrl.executor.calls and len(ctrl.executor.calls) == 1


def test_normal_verification_ignores_frames_before_fresh_baseline(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "已经完成",
                "actions": [{"act": "click", "x": 400, "y": 300}],
            }

    ctrl, _bridge, _ink = _MAKE(monkeypatch, Client())
    a, b = _jpeg(30), _jpeg(210)
    calls = {"n": 0}

    def frames(**kw):
        calls["n"] += 1
        # planning frame A, fresh pre-action baseline B, post-action frame B
        return "FRAME", 1440, 900, (a if calls["n"] == 1 else b)

    monkeypatch.setattr(app_mod, "capture_jpeg", frames)
    ctrl._run_task("点击按钮", {"addressee_hint": "force"})
    tasks = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
    steps = [e for e in ctrl.telemetry.events if e.get("event") == "step"]
    assert calls["n"] == 3
    assert tasks[-1]["outcome"] == "completed_unverified"
    assert steps[-1]["verified"] is False
    assert steps[-1]["pre_action_baseline"] is True
    assert steps[-1]["verification_reason"] == "no_observable_change_in_action_region"


def test_region_verifier_ignores_unrelated_corner_animation():
    before_im = Image.new("RGB", (160, 100), (40, 40, 40))
    after_im = before_im.copy()
    ImageDraw.Draw(after_im).rectangle((135, 2, 158, 18), fill=(250, 250, 250))
    buf1, buf2 = io.BytesIO(), io.BytesIO()
    before_im.save(buf1, format="JPEG", quality=85)
    after_im.save(buf2, format="JPEG", quality=85)
    actions = [{"act": "click", "x": 500, "y": 500}]
    verdict = verify_frame_change(buf1.getvalue(), buf2.getvalue(), actions=actions)
    assert verdict.verified is False
    assert verdict.reason == "no_observable_change_in_action_region"


def test_early_open_blocked_in_chat_view_meeting_and_disabled_zone(monkeypatch):
    import deepdive.client.app as app_mod
    from deepdive.config import CONFIG

    for mode, zone in (("chat", "owner"), ("view", "owner"), ("control", "disabled")):
        ctrl, _bridge, _ink = _MAKE(monkeypatch, object())
        opened = []
        ctrl.executor.open_app = lambda app: (opened.append(app) or True)
        monkeypatch.setattr(CONFIG, "interaction_mode", mode)
        ctrl._handle_partial(("打开计算器", zone))
        ctrl._handle_partial(("打开计算器", zone))
        assert opened == [], (mode, zone)
        assert ctrl._early_action is None

    ctrl, _bridge, _ink = _MAKE(monkeypatch, object())
    opened = []
    ctrl.executor.open_app = lambda app: (opened.append(app) or True)
    monkeypatch.setattr(CONFIG, "interaction_mode", "control")
    monkeypatch.setattr(app_mod, "detect_call_app", lambda: True)
    ctrl._handle_partial(("打开计算器", "owner"))
    ctrl._handle_partial(("打开计算器", "owner"))
    assert opened == []
    ctrl._fire_early_open("Calculator", "打开计算器", "owner")
    assert opened == []
    # Active call also blocks early open even outside a meeting app.
    ctrl2, _b2, _i2 = _MAKE(monkeypatch, object())
    opened2 = []
    ctrl2.executor.open_app = lambda app: (opened2.append(app) or True)
    monkeypatch.setattr(app_mod, "detect_call_app", lambda: False)
    ctrl2.call_active = True
    ctrl2._handle_partial(("打开计算器", "owner"))
    ctrl2._handle_partial(("打开计算器", "owner"))
    assert opened2 == []


def test_default_chat_mode_nevers_capture_ax_or_execute(monkeypatch):
    import deepdive.client.app as app_mod
    from deepdive.config import CONFIG

    class ChatClient:
        def __init__(self):
            self.plans = []
            self.chats = []

        def plan(self, payload, timeout=80):
            self.plans.append(payload)
            raise AssertionError("chat mode must not call planner")

        def chat(self, payload, timeout=35):
            self.chats.append(payload)
            return {"reply": "你好，我是 DeepDive"}

    gw = ChatClient()
    ctrl, _bridge, _ink = _MAKE(monkeypatch, gw)
    monkeypatch.setattr(CONFIG, "interaction_mode", "chat")
    monkeypatch.setattr(app_mod, "capture_jpeg", lambda **kw: (_ for _ in ()).throw(AssertionError("capture")))
    monkeypatch.setattr(app_mod, "collect_context", lambda **kw: (_ for _ in ()).throw(AssertionError("AX")))
    ctrl.executor.execute_batch = lambda *a, **k: (_ for _ in ()).throw(AssertionError("executor"))
    # Conversational turn uses /api/chat with zero screen/AX access.
    ctrl._run_task("你好", {"addressee_hint": "force"})
    assert gw.plans == [] and len(gw.chats) == 1
    tasks = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "completed" and tasks[-1]["upload_bytes"] > 0
    # A desktop command in chat mode is blocked locally with actionable guidance.
    ctrl._run_task("打开计算器", {"addressee_hint": "force"})
    assert gw.plans == [] and len(gw.chats) == 1
    tasks = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "mode_blocked" and tasks[-1]["requests"] == 0
    assert any("当前为对话模式" in str(c.get("title", "")) for c in _bridge.callouts)


def test_sensitive_without_actions_drops_thumbnail_and_redacts_memory(monkeypatch, tmp_path):
    from deepdive.client.memory import MemoryStore
    from deepdive.config import CONFIG

    ctrl, _bridge, _ink = _MAKE(monkeypatch, _SensitiveClient(actions=[]))
    monkeypatch.setattr(CONFIG, "memory_thumbnails", True)
    store = MemoryStore(db_path=tmp_path / "memory.db")
    ctrl.memory = store
    ctrl._run_task("我的密码是秘密", {"addressee_hint": "force"})
    rows = store.list_events(limit=10)
    assert rows and rows[-1]["user_text"].startswith("[敏感任务已脱敏]")
    assert rows[-1]["thumb_path"] == ""
    assert not (tmp_path / "memory_thumbnails").exists()
    store.close()


def test_overlay_render_tool_rejects_control_actions_directly(monkeypatch):
    ctrl, _bridge, _ink = _MAKE(monkeypatch, object())
    run_id = ctrl.agent_runtime.begin_run("view")
    result = ctrl.agent_runtime.call(run_id, "overlay.render", {"actions": [{"act": "click", "x": 400, "y": 300}]})
    assert result.ok is False and "blocked" in result.error
    assert ctrl.executor.calls == []


def test_keychain_secret_survives_missing_model_json(monkeypatch, tmp_path):
    import deepdive.config as cfg_mod

    monkeypatch.setattr(cfg_mod.CONFIG, "data_dir", tmp_path)
    monkeypatch.setattr(cfg_mod._keychain, "available", lambda: True)
    monkeypatch.setattr(cfg_mod._keychain, "load_secret", lambda: "sk-keychain-only")
    data = cfg_mod.load_model_config()
    assert data["api_key"] == "sk-keychain-only"
    assert data["credential_storage"] == "keychain"
    # Corrupted or non-object model.json must also fall back to Keychain.
    (tmp_path / "model.json").write_text("{broken", encoding="utf-8")
    assert cfg_mod.load_model_config()["api_key"] == "sk-keychain-only"
    (tmp_path / "model.json").write_text("[]", encoding="utf-8")
    assert cfg_mod.load_model_config()["credential_storage"] == "keychain"

    from fastapi.testclient import TestClient
    from deepdive.server import app as server_mod

    monkeypatch.setattr(server_mod.keychain, "available", lambda: True)
    monkeypatch.setattr(server_mod.keychain, "load_secret", lambda: "sk-keychain-only")
    monkeypatch.setattr(server_mod, "model_config_path", lambda cfg=None: tmp_path / "model.json")
    r = TestClient(server_mod.app).get("/api/model")
    assert r.status_code == 200 and r.json()["credential_storage"] == "keychain"
    (tmp_path / "model.json").unlink()
    r2 = TestClient(server_mod.app).get("/api/model")
    assert r2.status_code == 200 and r2.json()["credential_storage"] == "keychain"


def test_type_without_coords_wait_release_and_confirmed_open_roi(monkeypatch):
    import deepdive.client.app as app_mod
    from deepdive.agent.verifier import action_effect_regions, requires_visual_verification
    from deepdive.client.capture import visual_effect_observed

    before_im = Image.new("RGB", (160, 100), (40, 40, 40))
    menu_anim = before_im.copy()
    # Top-right menu-bar clock change (normalized y≈10..70, outside content ROI).
    ImageDraw.Draw(menu_anim).rectangle((135, 1, 158, 7), fill=(250, 250, 250))
    b1, b2 = io.BytesIO(), io.BytesIO()
    before_im.save(b1, format="JPEG", quality=85)
    menu_anim.save(b2, format="JPEG", quality=85)
    before_jpeg, after_jpeg = b1.getvalue(), b2.getvalue()
    assert action_effect_regions([{"act": "type", "text": "hello"}])
    assert visual_effect_observed(after_jpeg, after_jpeg, regions=[]) == (False, 0.0, 0.0)
    assert verify_frame_change(before_jpeg, after_jpeg, actions=[{"act": "type", "text": "hello"}]).verified is False
    assert verify_frame_change(
        before_jpeg, after_jpeg, actions=[{"act": "open_app", "app": "Calculator"}]
    ).verified is False
    assert requires_visual_verification([{"act": "wait", "ms": 100}]) is False
    assert requires_visual_verification([{"act": "release_all"}]) is False

    class WaitClient:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "",
                "actions": [{"act": "wait", "ms": 10}],
            }

    ctrl, _bridge, _ink = _MAKE(monkeypatch, WaitClient())
    calls = {"n": 0}

    def capture(**kw):
        calls["n"] += 1
        return "FRAME", 1440, 900, before_jpeg

    monkeypatch.setattr(app_mod, "capture_jpeg", capture)
    ctrl._run_task("等待一下", {"addressee_hint": "force"})
    tasks = [e for e in ctrl.telemetry.events if e.get("event") == "task"]
    # Planning capture only: no pre/post visual verification for wait.
    assert tasks[-1]["outcome"] == "completed"
    assert calls["n"] == 1

    class ConfirmOpenClient:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": True, "speak": "请确认",
                "actions": [{"act": "open_app", "app": "Calculator"}],
            }

    ctrl2, _b2, _i2 = _MAKE(monkeypatch, ConfirmOpenClient())
    ctrl2.agent_runtime = app_mod.create_desktop_runtime(ctrl2.executor)
    frames = iter((before_jpeg, before_jpeg, after_jpeg))
    monkeypatch.setattr(app_mod, "capture_jpeg", lambda **kw: ("FRAME", 1440, 900, next(frames)))
    ctrl2._run_task("打开计算器", {"addressee_hint": "force"})
    ctrl2._execute_confirmed()
    tasks2 = [e for e in ctrl2.telemetry.events if e.get("event") == "task"]
    assert tasks2[-1]["outcome"] == "completed_unverified"


def test_run_task_reentry_and_worker_exception_finalize_runs(monkeypatch):
    import threading
    import time
    from types import SimpleNamespace

    ctrl, _bridge, run_old = _pending_controller(monkeypatch)
    ctrl._run_task("继续别的任务", {"addressee_hint": "force"})
    assert ctrl.agent_runtime.sessions.get(run_old).status != "running"
    # The second run is pending too; clean it up through the native reject path.
    ctrl._request_stop("cleanup")
    assert not any(r.status == "running" for r in ctrl.agent_runtime.sessions.recent_runs())

    ctrl2, _bridge2, _ink2 = _MAKE(monkeypatch, object())
    created = {}

    def boom(text, meta):
        rid = ctrl2.agent_runtime.begin_run("control", text)
        created["rid"] = rid
        ctrl2._active_run_id = rid
        raise RuntimeError("boom")

    monkeypatch.setattr(ctrl2, "_run_task", boom)
    t = threading.Thread(target=ctrl2._worker_loop, daemon=True)
    t.start()
    try:
        ctrl2.task_q.put(("task", "x", None, {"addressee_hint": "force"}))
        deadline = time.time() + 2.0
        while time.time() < deadline and "rid" not in created:
            time.sleep(0.01)
        deadline = time.time() + 2.0
        while time.time() < deadline and ctrl2.busy:
            time.sleep(0.01)
        assert created and ctrl2.agent_runtime.sessions.get(created["rid"]).status != "running"
        assert ctrl2._active_run_id == ""
    finally:
        ctrl2._worker_stop.set()
        ctrl2.task_queue = None
        t.join(timeout=1.0)


def test_delegate_rejects_primary_control_role(monkeypatch):
    ctrl, _bridge, _ink = _MAKE(monkeypatch, object())
    run_id = ctrl.agent_runtime.begin_run("control")
    result = ctrl.agent_runtime.delegate(run_id, "control", lambda child: {"ok": True})
    assert result.ok is False and "subagent role" in result.error
    ctrl.agent_runtime.finish_run(run_id, "completed")
