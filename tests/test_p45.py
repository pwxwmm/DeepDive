"""P45: privacy-first address gating and trustworthy completion semantics."""
from __future__ import annotations

import io
import runpy
from pathlib import Path

import numpy as np
from PIL import Image

from deepdive.client.audio import AdaptiveVoiceprintLock
from deepdive.client.capture import visual_effect_observed
from deepdive import keychain
from deepdive.safety import is_strict_confirm

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _jpeg(level: int, *, changed: bool = False) -> bytes:
    im = Image.new("RGB", (160, 100), (level, level, level))
    if changed:
        # A large, high-contrast effect, well beyond compression/noise tolerance.
        for x in range(20, 140):
            for y in range(20, 80):
                im.putpixel((x, y), (255 - level, 255 - level, 255 - level))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def test_three_modes_have_explicit_privacy_boundaries():
    from deepdive.client.app import resolve_interaction_mode

    assert resolve_interaction_mode("打开计算器", "chat") == "chat"
    assert resolve_interaction_mode("打开计算器", "view") == "annotate"
    assert resolve_interaction_mode("打开计算器", "control") == "control"
    assert resolve_interaction_mode("解释这个界面", "control") == "annotate"
    assert resolve_interaction_mode("今天天气如何", "view", call_active=True) == "chat"
    # A deliberate pen/ring gesture grants one read-only view, not full control.
    assert resolve_interaction_mode("解释这里", "chat", force_view=True) == "annotate"


def test_uncertain_address_is_blocked_before_capture_ax_or_model(monkeypatch):
    class Client:
        requests = 0

        def plan(self, payload, timeout=80):
            self.requests += 1
            raise AssertionError("uncertain speech must never reach remote planner")

        def chat(self, payload, timeout=35):
            self.requests += 1
            raise AssertionError("uncertain overheard speech must not start chat")

    client = Client()
    controller, _bridge, _ink = _MAKE(monkeypatch, client)
    import deepdive.client.app as app_mod

    def forbidden(*args, **kwargs):
        raise AssertionError("privacy gate happened after capture/AX")

    monkeypatch.setattr(app_mod, "capture_jpeg", forbidden)
    monkeypatch.setattr(app_mod, "collect_context", forbidden)
    controller._run_task("然后我们再讨论一下预算", {"addressee_hint": "uncertain"})
    assert client.requests == 0
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["outcome"] == "not_addressed_local"
    assert tasks[-1]["requests"] == 0 and tasks[-1]["upload_bytes"] == 0
    assert steps[-1]["outcome"] == "not_addressed_local"
    assert steps[-1]["frame_bytes"] == 0 and steps[-1]["upload_bytes"] == 0
    assert controller.memory.events == []


def test_missing_voiceprint_model_is_not_a_confirmation_authorization(tmp_path):
    lock = AdaptiveVoiceprintLock(
        model_path=tmp_path / "missing.onnx",
        profile_path=tmp_path / "owner.npy",
        enabled=True,
    )
    passed, zone, _score, _ms, _emb = lock.evaluate(np.zeros(16000, dtype=np.float32))
    assert passed is True  # ordinary listening still works
    assert zone == "unavailable"
    assert is_strict_confirm("确认", zone) is False
    assert is_strict_confirm("确认", "disabled") is False
    assert is_strict_confirm("确认", "owner") is True
    assert is_strict_confirm("确认", "text") is True


def test_keychain_secret_uses_stdin_never_argv(monkeypatch):
    from types import SimpleNamespace

    seen = {}
    monkeypatch.setattr(keychain, "available", lambda: True)

    def fake_run(args, **kwargs):
        seen["args"] = args
        seen.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(keychain.subprocess, "run", fake_run)
    assert keychain.save_secret("sk-private-test-value") is True
    assert all("sk-private-test-value" not in str(arg) for arg in seen["args"])
    assert seen["input"] == "sk-private-test-value\n"
    assert seen["args"][-1] == "-w"


def test_visual_effect_comparison_is_local_and_conservative():
    before = _jpeg(30)
    assert visual_effect_observed(before, before) == (False, 0.0, 0.0)
    observed, mean, ratio = visual_effect_observed(before, _jpeg(30, changed=True))
    assert observed is True and mean > 0 and ratio > 0.1
    assert visual_effect_observed(b"not-a-jpeg", b"also-invalid") == (False, 0.0, 0.0)


def test_click_without_visible_effect_is_explicitly_unverified(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True,
                "done": True,
                "sensitive": False,
                "speak": "已经完成",
                "actions": [{"act": "click", "x": 400, "y": 300}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    # The controller fixture returns an identical local frame before and after.
    controller._run_task("点击按钮", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["outcome"] == "completed_unverified"
    assert steps[-1]["outcome"] == "completed_unverified"
    assert steps[-1]["verified"] is False
    assert not any("已经完成" in text for text in bridge.toasts)
    assert any("结果未验证" in str(c.get("title", "")) for c in bridge.callouts)


def test_click_with_visible_effect_can_complete(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True,
                "done": True,
                "sensitive": False,
                "speak": "已经完成",
                "actions": [{"act": "click", "x": 400, "y": 300}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    import deepdive.client.app as app_mod

    # planning frame → fresh pre-action baseline → post-action observation
    frames = iter((_jpeg(30), _jpeg(30), _jpeg(30, changed=True)))
    monkeypatch.setattr(
        app_mod,
        "capture_jpeg",
        lambda **kwargs: ("FRAME", 1440, 900, next(frames)),
    )
    controller._run_task("点击按钮", {"addressee_hint": "force"})
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["outcome"] == "completed"
    assert steps[-1]["verified"] is True
    assert steps[-1]["verification_method"] == "local_screen_diff_subagent"
    assert any("已经完成" in text for text in bridge.toasts)
