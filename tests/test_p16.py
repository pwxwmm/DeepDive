"""P16 regression tests: memory/voiceprint reset epochs invalidate in-flight tasks."""
from __future__ import annotations

import runpy
from pathlib import Path

import numpy as np

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def test_reset_during_inflight_plan_cannot_relearn_voiceprint_or_reinsert_memory(monkeypatch):
    calls = {"learned": [], "voice_reset": 0}

    class Client:
        def __init__(self):
            self.controller = None

        def plan(self, payload, timeout=80):
            # User resets context and voiceprint while the model is still planning.
            self.controller._handle_user_text("清除记忆", None, "text")
            self.controller._handle_user_text("重置声纹", None, "text")
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "完成",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "新任务结果卡片" * 8}],
            }

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    client.controller = controller
    controller.audio.confirm_owner = lambda emb: calls["learned"].append(emb)
    controller.audio.clear_owner_profile = lambda: (calls.__setitem__("voice_reset", calls["voice_reset"] + 1) or True)
    controller.history = ["旧任务历史"]

    emb = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    controller._run_task(
        "在途任务",
        {"addressee_hint": "force", "voiceprint_zone": "owner", "in_call_app": False, "_emb": emb},
    )

    assert calls["voice_reset"] == 1
    assert calls["learned"] == []  # reset epoch blocks delayed voiceprint learning
    assert controller.memory.events == []  # reset epoch blocks delayed memory write
    assert controller.history == []  # in-flight task cannot repopulate cleared history


def test_normal_task_still_learns_and_records_after_epochs(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {
                "addressed": True, "done": True, "sensitive": False, "speak": "完成",
                "actions": [{"act": "callout", "x": 300, "y": 300, "text": "正常结果卡片" * 8}],
            }

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    learned = []
    controller.audio.confirm_owner = lambda emb: learned.append(emb)
    emb = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    controller._run_task(
        "正常任务",
        {"addressee_hint": "force", "voiceprint_zone": "owner", "in_call_app": False, "_emb": emb},
    )
    assert len(learned) == 1
    assert len(controller.memory.events) == 1
    assert any("步骤1" in h for h in controller.history)
