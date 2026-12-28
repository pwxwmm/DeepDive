"""P5 regression tests: privacy boundaries, memory commands/redaction, start.sh env parsing."""
from __future__ import annotations

import json
import runpy
import subprocess
from pathlib import Path

from deepdive.client.ax import control_display_title, is_secure_control
from deepdive.client.privacy import is_private_window

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]
ROOT = Path(__file__).parent.parent


def test_private_window_detection_rules(monkeypatch):
    from deepdive.config import CONFIG

    monkeypatch.setattr(CONFIG, "private_apps", "MyBankApp, 私密记事本")
    assert is_private_window("1Password", "Vault") is True
    assert is_private_window("Safari", "InPrivate - Bing") is True
    assert is_private_window("Google Chrome", "无痕窗口") is True
    assert is_private_window("Firefox", "私人浏览") is True or is_private_window("Firefox", "隐私浏览") is True
    assert is_private_window("MyBankApp", "Accounts") is True
    assert is_private_window("Safari", "DeepDive - GitHub") is False
    assert is_private_window("", "") is False


def test_private_window_blocks_capture_and_plan_request(monkeypatch):
    import deepdive.client.app as app_mod

    class Client:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            return {"addressed": True, "done": True, "sensitive": False, "speak": "", "actions": []}

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    monkeypatch.setattr(app_mod, "is_private_window", lambda app, title="": "1password" in (app or "").lower())
    monkeypatch.setattr(app_mod, "frontmost_app", lambda: {"app": "1Password", "pid": 1, "bundle_id": ""})
    captured = {"n": 0}

    def fake_capture(**kw):
        captured["n"] += 1
        return ("FRAME", 1440, 900, b"jpeg")

    monkeypatch.setattr(app_mod, "capture_jpeg", fake_capture)
    controller._run_task("打开设置", {"addressee_hint": "force"})

    assert captured["n"] == 0
    assert client.calls == 0  # nothing sent to the model
    assert any("隐私窗口" in str(c.get("title", "")) for c in bridge.callouts)
    tasks = [e for e in controller.telemetry.events if e.get("event") == "task"]
    steps = [e for e in controller.telemetry.events if e.get("event") == "step"]
    assert tasks[-1]["outcome"] == "private_window_blocked"
    assert steps[-1]["outcome"] == "private_window_blocked"
    assert all("打开设置" not in h for h in controller.history)


def test_ax_helpers_never_use_input_values_as_titles():
    assert is_secure_control("AXTextField", "AXSecureTextField") is True
    assert is_secure_control("AXSecureTextField", "") is True
    assert is_secure_control("AXTextField", "") is False
    assert control_display_title("Search", "some description") == "Search"
    assert control_display_title("", "Recipient") == "Recipient"
    # Empty title + description never falls back to a typed value (there is no value argument).
    assert control_display_title("", "") == ""


def test_memory_reset_and_show_commands(monkeypatch):
    import deepdive.client.app as app_mod

    class Mem:
        def __init__(self):
            self.items = ["10:00 [Mail] 发送周报 → 完成"]
            self.cleared = 0
            self.added = []

        def recent(self, limit=5, max_age_s=3600):
            return list(self.items[-limit:])

        def add_event(self, **kw):
            self.added.append(kw)

        def clear(self):
            self.cleared += 1
            self.items.clear()

    class Client:
        def __init__(self):
            self.requests = []

        def plan(self, payload, timeout=80):
            self.requests.append(payload)
            return {"addressed": True, "done": True, "sensitive": False, "speak": "",
                    "actions": [{"act": "callout", "x": 300, "y": 300, "text": "新的结果卡片" * 8}]}

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    controller.memory = Mem()
    controller.history = ["旧历史"]
    controller._last_ai_said = "旧回复"

    controller._handle_user_text("查看记忆", None, "text")
    assert controller.task_q.empty()
    assert any(c.get("title") == "近期记忆" for c in bridge.callouts)
    assert any("发送周报" in str(c.get("text", "")) for c in bridge.callouts)

    controller._handle_user_text("清除记忆", None, "text")
    assert controller.memory.cleared == 1
    assert controller.history == []
    assert controller._last_ai_said == ""
    assert controller.task_q.empty()

    # Next request carries no old history or memory context.
    controller._run_task("新任务", {"addressee_hint": "force"})
    req = client.requests[-1]
    assert req["memory_recent"] == []
    assert all("旧历史" not in h for h in req["history"])
    assert "旧历史" not in json.dumps(req, ensure_ascii=False)


def test_sensitive_task_memory_is_redacted_and_overheard_history_has_no_text(monkeypatch):
    class SensitiveClient:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            if self.calls == 1:
                return {
                    "addressed": True, "done": True, "sensitive": True, "speak": "请确认",
                    "actions": [{"act": "click", "x": 100, "y": 100}],
                }
            return {"addressed": False, "done": True, "sensitive": False, "speak": "", "actions": []}

    controller, bridge, _ink = _MAKE(monkeypatch, SensitiveClient())
    secret = "给老板发工资表的机密内容"
    controller._run_task(secret, {"addressee_hint": "force"})
    assert controller._has_pending_confirm()
    controller._run_confirm()
    assert len(controller.memory.events) == 1
    ev = controller.memory.events[0]
    blob = json.dumps(ev, ensure_ascii=False)
    assert secret not in blob
    assert "脱敏" in ev["user_text"] and "脱敏" in ev["summary"] and "脱敏" in ev["actions"]

    # Overheard speech not addressed to the assistant is not retained in history.
    controller._run_task("旁边同事说的私密八卦", {"addressee_hint": "force"})
    assert "私密八卦" not in " ".join(controller.history)
    assert any("不保留原文" in h for h in controller.history)


def test_start_script_env_parsing_and_syntax(tmp_path):
    lib = ROOT / "scripts" / "lib_env.sh"
    start_sh = ROOT / "scripts" / "start.sh"
    env_min = tmp_path / "min.env"
    env_min.write_text("DEEPDIVE_API_BASE=https://x/v1\nDEEPDIVE_API_KEY='sk-test'\nDEEPDIVE_MODEL=m\n", encoding="utf-8")

    def run_env(key: str, env_file: Path) -> subprocess.CompletedProcess:
        cmd = (
            'set -euo pipefail; source "$1"; '
            'printf "%s" "$(envval "$2" "$3")"'
        )
        return subprocess.run(
            ["/bin/bash", "-c", cmd, "test", str(lib), key, str(env_file)],
            capture_output=True, text=True, timeout=15,
        )

    # Only 3 model fields (optional gateway keys absent) must not fail under pipefail.
    r = run_env("DEEPDIVE_GATEWAY_PORT", env_min)
    assert r.returncode == 0 and r.stdout == ""
    r = run_env("DEEPDIVE_API_KEY", env_min)
    assert r.returncode == 0 and r.stdout == "sk-test"
    r = run_env("DEEPDIVE_API_BASE", env_min)
    assert r.returncode == 0 and r.stdout == "https://x/v1"
    # Missing .env file also returns cleanly.
    r = run_env("ANY_KEY", tmp_path / "missing.env")
    assert r.returncode == 0 and r.stdout == ""
    # Full example parses gateway defaults.
    r = run_env("DEEPDIVE_GATEWAY_PORT", ROOT / ".env.example")
    assert r.returncode == 0 and r.stdout == "8151"
    # Syntax check + start.sh keeps the shell alive (no exec) so EXIT trap stops gateway.
    r = subprocess.run(["/bin/bash", "-n", str(start_sh)], capture_output=True, text=True, timeout=15)
    assert r.returncode == 0
    text = start_sh.read_text(encoding="utf-8")
    assert 'exec "$PY" -m deepdive.client.app' not in text
    assert "trap cleanup_gateway EXIT" in text
