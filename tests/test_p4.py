"""P4 regression tests: stable-partial low-risk early first step (open_app only)."""
from __future__ import annotations

import runpy
import time
from pathlib import Path

from deepdive.client.app import extract_quick_open_intent
from deepdive.client.audio import Transcript
from deepdive.prompts import build_plan_messages
from deepdive.protocol import PlanRequest, ScreenContext

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _tr(text: str, zone: str = "owner", ok: bool = True) -> Transcript:
    return Transcript(text=text, voiceprint_pass=ok, voiceprint_zone=zone)


def test_extract_quick_open_intent_cases():
    assert extract_quick_open_intent("打开计算器") == "Calculator"
    assert extract_quick_open_intent("打开计算器。") == "Calculator"
    assert extract_quick_open_intent("打开计算器，然后帮我算一下") == "Calculator"
    assert extract_quick_open_intent("打开计算器然后输入128乘37") == "Calculator"
    assert extract_quick_open_intent("帮我打开备忘录") == "Notes"
    assert extract_quick_open_intent("请打开 Chrome 顺便搜索") == "Google Chrome"
    assert extract_quick_open_intent("打开 https://example.com") is None
    assert extract_quick_open_intent("不对，换成备忘录") is None
    assert extract_quick_open_intent("打开未知应用") is None
    assert extract_quick_open_intent("讲解这个界面") is None


def _setup_early_env(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def __init__(self):
            self.requests = []

        def plan(self, payload, timeout=80):
            self.requests.append(payload)
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "完成",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "确认后的结果卡片内容，用来检查 payload 中的提前打开提示。"}],
            }

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    opened, focused = [], []
    controller.executor.open_app = lambda app: (opened.append(app) or True)
    controller.executor.focus_window = lambda app: (focused.append(app) or True)
    monkeypatch.setattr(app_mod, "frontmost_app", lambda: {"app": "Finder", "pid": 1, "bundle_id": ""})
    return controller, bridge, client, opened, focused


def test_stable_owner_partial_opens_app_early_and_passes_hint(monkeypatch):
    controller, bridge, client, opened, focused = _setup_early_env(monkeypatch)

    controller._handle_partial(("打开计算器", "owner"))
    assert opened == []  # first partial is not enough
    controller._handle_partial(("打开计算器", "owner"))
    assert opened == ["Calculator"]
    assert controller._early_action is not None
    fired = [e for e in controller.telemetry.events if e.get("event") == "early_action" and e.get("phase") == "fired"]
    assert fired and fired[-1]["target"] == "Calculator" and fired[-1]["trigger"] == "stable_partial"

    # Third identical partial must not fire twice.
    controller._handle_partial(("打开计算器", "owner"))
    assert opened == ["Calculator"]

    # Final utterance matches the early intent: accepted and hint passed to planner.
    controller._handle_final(_tr("打开计算器，然后帮我算 128 乘 37"))
    assert focused == []  # not undone
    assert controller._early_action is None
    rec = [e for e in controller.telemetry.events if e.get("event") == "early_action" and e.get("phase") == "reconcile"]
    assert rec and rec[-1]["outcome"] == "accepted" and rec[-1]["lead_ms"] >= 0
    kind, text, _emb, meta = controller.task_q.get_nowait()
    assert text == "打开计算器，然后帮我算 128 乘 37"
    assert meta.get("early_opened") == ["Calculator"]

    # The hint is forwarded to the gateway payload.
    controller._run_task(text, meta)
    assert client.requests[0]["early_opened"] == ["Calculator"]


def test_stable_partial_intent_survives_trailing_words_and_requires_trusted_zone(monkeypatch):
    controller, bridge, client, opened, focused = _setup_early_env(monkeypatch)

    # Partial text changes (continuation words appear) but the leading clause is stable.
    controller._handle_partial(("打开计算器", "owner"))
    controller._handle_partial(("打开计算器，然后", "owner"))
    assert opened == ["Calculator"]

    # Untrusted voiceprint zone never triggers an early action.
    controller2, _b2, _c2, opened2, _f2 = _setup_early_env(monkeypatch)
    controller2._handle_partial(("打开备忘录", "uncertain"))
    controller2._handle_partial(("打开备忘录", "uncertain"))
    controller2._handle_partial(("打开备忘录", "learning"))
    controller2._handle_partial(("打开备忘录", "learning"))
    assert opened2 == []
    assert controller2._early_action is None


def test_correction_different_intent_and_stop_undo_early_action(monkeypatch):
    controller, bridge, client, opened, focused = _setup_early_env(monkeypatch)

    # Correction wording in final utterance -> restore previous app, no hint passed.
    controller._handle_partial(("打开计算器", "owner"))
    controller._handle_partial(("打开计算器", "owner"))
    assert opened == ["Calculator"]
    controller._handle_final(_tr("不对，换成备忘录"))
    assert focused == ["Finder"]
    assert controller._early_action is None
    rec = [e for e in controller.telemetry.events if e.get("event") == "early_action" and e.get("phase") == "reconcile"]
    assert rec[-1]["outcome"] == "undone" and rec[-1]["reason"] == "correction"
    _, text, _emb, meta = controller.task_q.get_nowait()
    assert text == "不对，换成备忘录" and "early_opened" not in meta

    # Different open intent in final utterance -> undo old early action.
    time.sleep(0.01)
    controller._last_early_ts = 0.0
    controller._handle_partial(("打开计算器", "owner"))
    controller._handle_partial(("打开计算器", "owner"))
    controller._handle_final(_tr("打开备忘录"))
    assert focused[-1] == "Finder"
    rec = [e for e in controller.telemetry.events if e.get("event") == "early_action" and e.get("phase") == "reconcile"]
    assert rec[-1]["outcome"] == "undone" and rec[-1]["reason"] == "different_intent"

    # Stop word as typed/text after early action also reverts.
    controller._last_early_ts = 0.0
    controller._handle_partial(("打开计算器", "owner"))
    controller._handle_partial(("打开计算器", "owner"))
    controller._handle_user_text("停", None, "text")
    assert focused[-1] == "Finder"
    assert controller._early_action is None


def test_continuation_final_without_repeating_app_name_accepts_early_action(monkeypatch):
    controller, bridge, client, opened, focused = _setup_early_env(monkeypatch)
    controller._handle_partial(("打开计算器", "owner"))
    controller._handle_partial(("打开计算器", "owner"))
    controller._handle_final(_tr("然后输入 128 乘 37"))
    assert focused == []
    rec = [e for e in controller.telemetry.events if e.get("event") == "early_action" and e.get("phase") == "reconcile"]
    assert rec[-1]["outcome"] == "accepted"
    _, text, _emb, meta = controller.task_q.get_nowait()
    assert meta.get("early_opened") == ["Calculator"]


def test_prompt_includes_early_opened_hint():
    req = PlanRequest(
        frame_b64="AAAA",
        user_text="打开计算器，然后算 128 乘 37",
        context=ScreenContext(screen_w=1440, screen_h=900),
        early_opened=["Calculator"],
    )
    msgs = build_plan_messages(req)
    text = msgs[1]["content"][1]["text"]
    assert "EARLY_ALREADY_OPENED:Calculator" in text
    assert "EARLY_ALREADY_OPENED" in msgs[0]["content"]
