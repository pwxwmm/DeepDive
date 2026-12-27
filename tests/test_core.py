from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepdive.planner import extract_json_object, normalize_step
from deepdive.prompts import (
    DEEPDIVE_STEP_SCHEMA,
    build_plan_messages,
    is_annotate_only,
    is_explain_request,
    is_lazy_meta_text,
    should_use_planning_mode,
)
from deepdive.protocol import PlanRequest, ScreenContext


def _req(text="讲解一下这个界面", mode="annotate"):
    return PlanRequest(
        frame_b64="AAAA",
        user_text=text,
        context=ScreenContext(
            screen_w=1440,
            screen_h=900,
            foreground_app="MockApp",
            foreground_title="Test",
            open_windows=["MockApp | Test"],
            ax_controls=[{"id": 1, "role": "AXButton", "title": "OK", "x": 500, "y": 500}],
            mode=mode,
        ),
        step=1,
        goal=text,
        user_drew_ink=True,
    )


def test_messages_have_image_and_prompt():
    msgs = build_plan_messages(_req())
    assert msgs[0]["role"] == "system"
    assert "DeepDive" in msgs[0]["content"]
    assert "ANNOTATE-ONLY" in msgs[0]["content"]
    user = msgs[1]["content"]
    assert user[0]["type"] == "image_url"
    assert user[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "USER_REQUEST:讲解一下这个界面" in user[1]["text"]
    assert "USER_DREW_INK:true" in user[1]["text"]


def test_mode_helpers():
    assert is_explain_request("这个按钮是什么意思")
    assert is_annotate_only("讲解一下这个界面")
    assert not is_annotate_only("帮我打开计算器并讲解")
    assert should_use_planning_mode("先打开设置然后找到声音")
    assert not is_lazy_meta_text("这是一个完整的、有真实屏幕内容依据的长讲解，包含它是什么、怎么用以及核心特点，共六十多个字。")
    assert is_lazy_meta_text("已为你讲解")
    assert is_lazy_meta_text("好的")


def test_extract_json_object_handles_fence_and_trailing():
    raw = '```json\n{"addressed": true, "done": false, "sensitive": false, "speak": "", "actions": []}\n```'
    obj = extract_json_object(raw)
    assert obj["addressed"] is True
    # incomplete JSON returns None until closing brace arrives
    assert extract_json_object('{"a": {"b": 1}') is None


def test_normalize_step_clamps_and_injects_callout():
    raw = {
        "addressed": True,
        "done": True,
        "sensitive": False,
        "speak": "讲解完成",
        "plan": ["读屏", "讲解"],
        "completed": ["读屏", "讲解"],
        "explanation": "这是一个测试界面的真实干货讲解，它包含若干按钮和一块列表面板，用来演示 DeepDive 的屏幕理解与悬浮卡片能力。",
        "actions": [
            {"act": "click", "x": 1200, "y": -20},
            {"act": "hotkey", "keys": "cmd+c"},
            {"act": "wait", "ms": 99999},
            {"click": [100, 200]},
            {"act": "not_a_real_action"},
        ],
    }
    step = normalize_step(raw)
    acts = step.actions
    assert acts[0]["x"] == 1000 and acts[0]["y"] == 0
    assert acts[1]["keys"] == ["cmd", "c"]
    assert acts[2]["ms"] == 16000
    assert acts[3] == {"act": "click", "x": 100, "y": 200}
    # invalid action dropped, explanation auto-attached as callout
    assert all(a["act"] != "not_a_real_action" for a in acts)
    assert any(a["act"] == "callout" and a["text"] == step.explanation for a in acts)


def test_schema_has_required_fields():
    assert set(DEEPDIVE_STEP_SCHEMA["required"]) == {"addressed", "done", "sensitive", "speak", "actions"}


def test_audio_text_helpers():
    from deepdive.client.audio import is_junk_text, normalize_tech_homophones, parse_sensevoice_output

    text, lang, emo, aed = parse_sensevoice_output("<|zh|><|NEUTRAL|><|Speech|>打开计算器")
    assert text == "打开计算器" and lang == "zh" and emo == "NEUTRAL" and "Speech" in aed
    assert is_junk_text("")
    assert is_junk_text("谢谢观看")
    assert not is_junk_text("打开计算器")
    assert normalize_tech_homophones("给特哈布") == "GitHub"


def test_executor_hotkeys_and_aliases():
    from deepdive.client.executor import MODIFIER_FLAGS, MacExecutor, parse_hotkey

    code, flags = parse_hotkey(["cmd", "shift", "c"])
    assert code == 8
    assert flags == (MODIFIER_FLAGS["cmd"] | MODIFIER_FLAGS["shift"])
    code2, _ = parse_hotkey("cmd+space")
    assert code2 == 49
    assert MacExecutor._norm("计算器") == "Calculator"
    assert MacExecutor._norm("未知应用") == "未知应用"


def test_ink_state_threadsafe_basics():
    from deepdive.client.overlay import InkState

    s = InkState()
    assert not s
    s.add_stroke([(10, 10), (20, 20)])
    assert bool(s) and len(s.snapshot()) == 1
    s.snapshot()[0].append((30, 30))
    assert len(s.snapshot()[0]) == 2  # snapshot is a copy
    s.clear()
    assert not s


def test_callout_dedupe():
    raw = {
        "addressed": True,
        "done": True,
        "sensitive": False,
        "speak": "",
        "explanation": "这是一段很长的真实讲解文字，用来验证重复的讲解卡片会被自动去重，避免两个卡片叠在一起影响阅读体验，内容足够长。",
        "actions": [
            {"act": "callout", "x": 100, "y": 100, "text": "A" * 60},
            {"act": "callout", "x": 200, "y": 200, "text": "A" * 60},
            {"act": "callout", "x": 300, "y": 300, "text": "另一段不同的讲解文字" * 5},
        ],
    }
    step = normalize_step(raw)
    callouts = [a for a in step.actions if a["act"] == "callout"]
    assert len(callouts) == 2


def test_draw_and_callout_style_normalization():
    raw = {
        "addressed": True,
        "done": True,
        "sensitive": False,
        "speak": "",
        "explanation": "",
        "actions": [
            {"act": "draw", "shape": "ARROW", "x": 100, "y": 200, "x2": 300, "y2": 400, "color": "#ff3b30", "duration_ms": 999999},
            {"act": "draw", "shape": "not-a-shape", "x": 10, "y": 10, "color": "red"},
            {"act": "callout", "x": 500, "y": 500, "text": "x" * 80, "bg_color": "#ff0000", "fg_color": "bad", "duration_ms": 0},
        ],
    }
    step = normalize_step(raw)
    a0, a1, a2 = step.actions
    assert a0["shape"] == "arrow" and a0["color"] == "#ff3b30" and a0["duration_ms"] == 60000
    assert a1["shape"] == "arrow" and "color" not in a1
    assert a2["bg_color"] == "#ff0000" and "fg_color" not in a2 and a2["duration_ms"] == 0


def test_style_request_detection_and_application():
    from deepdive.planner import apply_style_request, detect_color_request

    assert detect_color_request("用红色背景白色文字的卡片讲解") == ("#ff3b30", "#ffffff")
    assert detect_color_request("讲解一下这个界面") == (None, None)
    step = normalize_step(
        {
            "addressed": True, "done": True, "sensitive": False, "speak": "",
            "explanation": "",
            "actions": [{"act": "callout", "x": 500, "y": 400, "text": "这是一段足够长的讲解内容，用来测试样式注入。"}],
        }
    )
    apply_style_request("用红色背景白色文字的卡片讲解", step)
    c = step.actions[0]
    assert c["bg_color"] == "#ff3b30" and c["fg_color"] == "#ffffff"
    # automatic contrast when only background is requested
    step2 = normalize_step(
        {
            "addressed": True, "done": True, "sensitive": False, "speak": "",
            "actions": [{"act": "callout", "x": 100, "y": 100, "text": "讲解内容" * 20}],
        }
    )
    apply_style_request("用黄色背景的卡片", step2)
    assert step2.actions[0]["bg_color"] == "#ffd60a"
    assert step2.actions[0]["fg_color"] == "#111111"


def test_prompt_includes_addressee_context():
    req = _req("帮我打开计算器", mode="control")
    req.addressee_hint = "uncertain"
    req.addressee_ctx = {"voiceprint_zone": "uncertain", "recent_turn": False, "in_call_app": True, "last_ai_age_s": 30.0}
    msgs = build_plan_messages(req)
    text = msgs[1]["content"][1]["text"]
    assert "ADDRESSEE_HINT:uncertain" in text
    assert "CONV:" in text and "in_call_app" in text
    assert "MODE: LIVE CONTROL" in msgs[0]["content"]


def test_memory_store_and_prompt(tmp_path_factory):
    from deepdive.client.memory import MemoryStore

    store = MemoryStore(db_path=Path(tmp_path_factory.mktemp("ddmem")) / "memory.db")
    store.add_event("打开计算器", "Calculator", "计算器", "已打开计算器", "open_app:ok")
    store.add_event("讲解这个界面", "MockApp", "测试窗口", "这是测试界面", "callout:ok")
    recent = store.recent(limit=5, max_age_s=3600)
    assert len(recent) == 2
    assert "打开计算器" in recent[0] and "Calculator" in recent[0]
    assert "讲解这个界面" in recent[1]
    store.close()
    req = _req("继续刚才那个")
    req.memory_recent = recent
    msgs = build_plan_messages(req)
    assert "MEMORY_RECENT:" in msgs[1]["content"][1]["text"]
    assert "打开计算器" in msgs[1]["content"][1]["text"]


def test_addressee_helpers():
    from deepdive.client.app import is_filler_text, looks_like_command

    assert is_filler_text("嗯")
    assert is_filler_text("好的")
    assert not is_filler_text("打开计算器")
    assert looks_like_command("帮我点一下这个按钮")
    assert not looks_like_command("这个项目挺有意思的")


def test_full_duplex_text_helpers():
    from deepdive.client.app import is_confirm_text, is_steer_text, is_stop_text

    assert is_stop_text("停")
    assert is_stop_text("停一下！")
    assert is_stop_text("算了，取消吧")
    assert not is_stop_text("打开计算器")
    assert is_steer_text("不对，点左边那个")
    assert not is_steer_text("然后打开计算器")
    assert is_confirm_text("确认")
    assert is_confirm_text("好的")
    assert not is_confirm_text("好的，帮我打开计算器并输入内容")


def test_gateway_plan_and_auth(monkeypatch):
    from fastapi.testclient import TestClient

    import deepdive.server.app as gateway_app
    from deepdive import protocol

    async def fake_plan(req):
        assert req.user_text == "打开计算器"
        return protocol.StepResult(addressed=True, done=True, speak="好的", actions=[{"act": "open_app", "app": "Calculator"}])

    monkeypatch.setattr(gateway_app, "plan_step_async", fake_plan)
    monkeypatch.setattr(gateway_app.CONFIG, "gateway_token", "")
    client = TestClient(gateway_app.app)
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["service"] == "DeepDive-Gateway"
    body = {
        "frame_b64": "AAAA",
        "user_text": "打开计算器",
        "context": {"screen_w": 1440, "screen_h": 900},
    }
    r = client.post("/api/plan", json=body)
    assert r.status_code == 200
    data = r.json()
    assert data["addressed"] is True
    assert data["actions"] == [{"act": "open_app", "app": "Calculator"}]
    assert "_latency_ms" in data
