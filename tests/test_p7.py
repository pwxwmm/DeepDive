"""P7 regression tests: voiceprint reset, runtime voice-reply toggle, slim requirements."""
from __future__ import annotations

import runpy
from pathlib import Path

import numpy as np

from deepdive.client.app import is_voiceprint_reset_command, voice_reply_command
from deepdive.config import CONFIG

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]
ROOT = Path(__file__).parent.parent


def test_adaptive_voiceprint_clear_profile_isolated(tmp_path):
    from deepdive.client.audio import AdaptiveVoiceprintLock

    profile = tmp_path / "owner_voiceprint.npy"
    lock = AdaptiveVoiceprintLock(
        model_path=tmp_path / "missing.onnx",
        profile_path=profile,
        enabled=True,
    )
    emb = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    assert lock.confirm_owner(emb) is False
    assert lock.confirm_owner(emb) is True
    assert lock.is_calibrated is True
    assert profile.is_file()
    assert lock.clear_profile() is True
    assert lock.is_calibrated is False
    assert not profile.exists()
    # After reset, enrollment starts from scratch again.
    assert lock.confirm_owner(emb) is False
    assert lock.confirm_owner(emb) is True


def test_voiceprint_reset_command_calls_audio_and_clears_ui(monkeypatch):
    class Client:
        def plan(self, payload, timeout=80):
            return {}

    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    calls = []
    controller.audio.clear_owner_profile = lambda: (calls.append(1) or True)
    assert is_voiceprint_reset_command("重置声纹")
    assert is_voiceprint_reset_command("清除声纹")
    assert not is_voiceprint_reset_command("重置声纹设置")
    controller._handle_user_text("重置声纹", None, "text")
    assert calls == [1]
    assert controller.task_q.empty()
    assert any("已重置声纹" in s for s in bridge.statuses)
    assert any("已重置声纹" in t for t in bridge.toasts)
    assert bridge.cleared >= 1


def test_voice_reply_runtime_toggle_command_and_diagnostics(monkeypatch):
    class Client:
        def health(self, timeout=5.0):
            return {"model": "mock", "api_configured": True}

    monkeypatch.setattr(CONFIG, "voice_reply", False)
    controller, bridge, _ink = _MAKE(monkeypatch, Client())
    controller.client = Client()

    assert voice_reply_command("开启语音回复") is True
    assert voice_reply_command("关闭朗读") is False
    assert voice_reply_command("语音回复") is None

    killed = {"n": 0}
    controller._kill_tts = lambda: killed.__setitem__("n", killed["n"] + 1)

    controller._handle_user_text("开启语音回复", None, "text")
    assert CONFIG.voice_reply is True
    assert any("已开启" in s for s in bridge.statuses)
    assert controller.task_q.empty()

    controller._handle_user_text("自检", None, "text")
    diag = [c for c in bridge.callouts if c.get("title") == "DeepDive 自检"][-1]
    assert "语音回复 开" in diag["text"]

    controller._handle_user_text("关闭语音回复", None, "text")
    assert CONFIG.voice_reply is False
    assert killed["n"] >= 1
    assert any("已关闭" in s for s in bridge.statuses)


def test_requirements_use_lightweight_pyside6_essentials():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "PySide6-Essentials" in text
    assert "\nPySide6>=" not in "\n" + text
