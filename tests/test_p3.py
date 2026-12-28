"""P3 regression tests: stale-observation replan, adaptive settle, post-action verification."""
from __future__ import annotations

import runpy
from pathlib import Path
from types import SimpleNamespace

from deepdive.client.settle import target_apps_from_actions, wait_for_app_settle

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _ctx(app: str, title: str, ax=None, fp: str = "") -> dict:
    return {
        "screen_w": 1440,
        "screen_h": 900,
        "foreground_app": app,
        "foreground_title": title,
        "open_windows": [f"{app} | {title}"],
        "ax_controls": ax or [],
        "ax_fingerprint": fp,
        "mode": "control",
        "platform": "macos",
    }


def _callout_resp():
    return {
        "addressed": True, "done": True, "sensitive": False, "speak": "已重新定位",
        "actions": [{"act": "callout", "x": 300, "y": 300, "text": "重新观察后的正确讲解卡片内容，用于验证旧坐标没有被执行。"}],
    }


def test_stale_observation_replans_instead_of_clicking_old_coords(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def __init__(self):
            self.n = 0

        def plan(self, payload, timeout=80):
            self.n += 1
            if self.n == 1:
                return {
                    "addressed": True, "done": True, "sensitive": False, "speak": "点击",
                    "actions": [{"act": "click", "x": 100, "y": 100}],
                }
            return _callout_resp()

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    calls = {"n": 0}

    def ctx_seq(mode="control"):
        calls["n"] += 1
        if calls["n"] == 1:
            return _ctx("MockApp", "Original Window")
        return _ctx("MockApp", "Other Window After Switch")

    monkeypatch.setattr(app_mod, "collect_context", ctx_seq)
    controller._run_task("点击按钮", {"addressee_hint": "force"})

    executed = [a.get("act") for batch in controller.executor.calls for a in batch]
    assert executed == ["callout"]  # stale click was never executed
    assert any("观察已过期" in h for h in controller.history)
    outcomes = [e.get("outcome") for e in controller.telemetry.events if e.get("event") == "step"]
    assert outcomes[0] == "stale_observation"
    assert outcomes[-1] == "completed"
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "completed"


def test_repeated_stale_observations_pause_automation(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "点击",
                "actions": [{"act": "click", "x": 100, "y": 100}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    seq = [0]

    def alternating_ctx(mode="control"):
        seq[0] += 1
        # observation A, fresh B, observation A, fresh B, ...
        if seq[0] % 2 == 1:
            return _ctx("MockApp", "A")
        return _ctx("MockApp", "B")

    monkeypatch.setattr(app_mod, "collect_context", alternating_ctx)
    controller._run_task("点击按钮", {"addressee_hint": "force"})

    assert controller.executor.calls == []
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    assert tasks[-1]["outcome"] == "stale_observation"
    assert any("界面持续变化" in str(c.get("title", "")) for c in bridge.callouts)
    step_outcomes = [e.get("outcome") for e in controller.telemetry.events if e.get("event") == "step"]
    assert step_outcomes.count("stale_observation") == 3


def test_stale_target_control_change_replans(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def __init__(self):
            self.n = 0

        def plan(self, payload, timeout=80):
            self.n += 1
            if self.n == 1:
                return {
                    "addressed": True, "done": True, "sensitive": False, "speak": "",
                    "actions": [{"act": "click", "x": 500, "y": 400}],
                }
            return _callout_resp()

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    calls = {"n": 0}

    def ctx_seq(mode="control"):
        calls["n"] += 1
        if calls["n"] == 1:
            return _ctx("Mail", "Compose", ax=[{"id": 1, "role": "AXButton", "title": "发送", "x": 500, "y": 400}])
        return _ctx("Mail", "Compose", ax=[{"id": 1, "role": "AXButton", "title": "取消", "x": 500, "y": 400}])

    monkeypatch.setattr(app_mod, "collect_context", ctx_seq)
    controller._run_task("点一下", {"addressee_hint": "force"})
    executed = [a.get("act") for batch in controller.executor.calls for a in batch]
    assert executed == ["callout"]
    assert any("target controls changed" in h for h in controller.history)


# ---------------------------------------------------------------------------
# Adaptive settle pure tests
# ---------------------------------------------------------------------------


def _fake_clock_sleep():
    state = {"t": 0.0}

    def now():
        return state["t"]

    def sleep(dt):
        state["t"] += dt

    return state, now, sleep


def test_settle_waits_until_target_app_appears():
    state, now, sleep = _fake_clock_sleep()
    probes = [
        {"foreground_app": "Finder", "windows": ["Finder | Desktop"]},  # initial
        {"foreground_app": "Finder", "windows": ["Finder | Desktop"]},
        {"foreground_app": "Calculator", "windows": ["Calculator | Calculator"]},
    ]
    idx = {"i": 0}

    def probe():
        i = idx["i"]
        idx["i"] += 1
        return probes[min(i, len(probes) - 1)]

    res = wait_for_app_settle(["calculator"], probe, timeout_s=1.5, interval_s=0.1, sleep_fn=sleep, now_fn=now)
    assert res["reason"] == "target_appeared"
    assert res["ms"] == 200.0
    assert state["t"] == 0.2


def test_settle_new_window_already_foreground_timeout_and_abort():
    # new window appears
    state, now, sleep = _fake_clock_sleep()
    probes = iter([
        {"foreground_app": "Finder", "windows": ["Finder | Desktop"]},
        {"foreground_app": "Finder", "windows": ["Finder | Desktop", "Calculator | Calculator"]},
    ])
    res = wait_for_app_settle(["calculator"], lambda: next(probes), timeout_s=1.5, interval_s=0.1, sleep_fn=sleep, now_fn=now)
    assert res["reason"] == "new_window"

    # already foreground
    state, now, sleep = _fake_clock_sleep()
    res = wait_for_app_settle(
        ["计算器", "calculator"],
        lambda: {"foreground_app": "计算器", "windows": []},
        sleep_fn=sleep,
        now_fn=now,
    )
    assert res["reason"] == "already_foreground" and res["ms"] == 0.0

    # timeout
    state, now, sleep = _fake_clock_sleep()
    res = wait_for_app_settle(
        ["neverapp"],
        lambda: {"foreground_app": "Finder", "windows": []},
        timeout_s=0.5,
        interval_s=0.1,
        sleep_fn=sleep,
        now_fn=now,
    )
    assert res["reason"] == "timeout"
    assert 0.5 <= res["ms"] <= 500.0

    # abort
    state, now, sleep = _fake_clock_sleep()
    res = wait_for_app_settle(
        ["neverapp"],
        lambda: {"foreground_app": "Finder", "windows": []},
        abort_check=lambda: state["t"] >= 0.15,
        timeout_s=5.0,
        interval_s=0.1,
        sleep_fn=sleep,
        now_fn=now,
    )
    assert res["reason"] == "aborted" and state["t"] < 0.3


def test_target_apps_from_actions_filters_urls_and_duplicates():
    actions = [
        {"act": "open_app", "app": "Calculator"},
        {"act": "open_app", "app": "https://example.com"},
        {"act": "focus_window", "app": "calculator"},
        {"act": "click", "x": 1, "y": 2},
    ]
    assert target_apps_from_actions(actions) == ["calculator"]


# ---------------------------------------------------------------------------
# Post-action local verification for app launches / window switches
# ---------------------------------------------------------------------------


def test_app_action_verification_failure_marks_task_failed(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "已打开",
                "actions": [{"act": "open_app", "app": "Calculator"}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    monkeypatch.setattr(
        app_mod,
        "wait_for_app_settle",
        lambda cands, probe, **kw: {"ms": 1500.0, "reason": "timeout"},
    )
    controller._run_task("打开计算器", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["outcome"] == "verification_failed"
    assert steps[-1]["outcome"] == "verification_failed"
    assert steps[-1]["settle_reason"] == "timeout"
    assert steps[-1]["verified"] is False
    assert any("操作未完成" in str(c.get("title", "")) for c in bridge.callouts)
    assert controller.memory.events[-1]["summary"].startswith("[verification_failed]")


def test_app_action_verification_success(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "已打开",
                "actions": [{"act": "open_app", "app": "Calculator"}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    seen_cands = {}

    def fake_settle(cands, probe, **kw):
        seen_cands["cands"] = list(cands)
        return {"ms": 123.0, "reason": "target_appeared"}

    monkeypatch.setattr(app_mod, "wait_for_app_settle", fake_settle)
    controller._run_task("打开计算器", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["outcome"] == "completed"
    assert steps[-1]["outcome"] == "completed"
    assert steps[-1]["settle_reason"] == "target_appeared"
    assert steps[-1]["verified"] is True
    assert steps[-1]["settle_ms"] == 123.0
    assert "calculator" in seen_cands["cands"] and "计算器" in seen_cands["cands"]
    assert not any("操作未完成" in str(c.get("title", "")) for c in bridge.callouts)
