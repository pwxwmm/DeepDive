"""P46: DeepDive-native agent runtime inspired by OpenCode V2.7 semantics."""
from __future__ import annotations

import time

import pytest

from deepdive.agent import (
    AgentRuntime,
    PermissionDenied,
    PermissionEngine,
    PermissionRule,
    ToolPermissionRequired,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    compact_messages,
    profile_for_mode,
)
from deepdive.agent.verifier import verify_frame_change


def _runtime() -> AgentRuntime:
    registry = ToolRegistry()

    def echo(args):
        return ToolResult(ok=True, data={"echo": args.get("value")})

    registry.register(
        ToolSpec(
            name="desktop.execute_batch",
            description="test desktop control",
            handler=echo,
            destructive=True,
        )
    )
    registry.register(
        ToolSpec(
            name="overlay.render",
            description="test overlay",
            handler=echo,
            read_only=True,
        )
    )
    return AgentRuntime(registry)


def test_permission_engine_last_match_wins_and_default_asks():
    engine = PermissionEngine(
        [
            PermissionRule("tool", "*", "deny"),
            PermissionRule("tool", "desktop.*", "allow"),
            PermissionRule("tool", "desktop.execute_batch", "ask"),
        ]
    )
    assert engine.evaluate("tool", "desktop.open_app").effect == "allow"
    assert engine.evaluate("tool", "desktop.execute_batch").effect == "ask"
    assert engine.evaluate("tool", "shell.run").effect == "deny"
    assert PermissionEngine().evaluate("anything", "x").effect == "ask"
    with pytest.raises(ValueError):
        engine.add("tool", "x", "maybe")


def test_profiles_enforce_chat_view_control_tool_boundaries():
    assert profile_for_mode("chat").allows_tool("overlay.render") is False
    assert profile_for_mode("chat").allows_tool("desktop.execute_batch") is False
    assert profile_for_mode("annotate").name == "view"
    assert profile_for_mode("view").allows_tool("overlay.render") is True
    assert profile_for_mode("view").allows_tool("desktop.execute_batch") is False
    assert profile_for_mode("control").allows_tool("desktop.execute_batch") is True
    assert profile_for_mode("verify").allows_tool("desktop.execute_batch") is False
    assert profile_for_mode("unknown").name == "chat"


def test_runtime_requires_local_confirmation_and_keeps_sanitized_events():
    runtime = _runtime()
    run_id = runtime.begin_run("control", "secret instruction text should not be logged")
    decision = runtime.authorize(run_id, "desktop.execute_batch", reasons=["点击发送"])
    assert decision.effect == "ask" and "点击发送" in decision.reason
    with pytest.raises(ToolPermissionRequired):
        runtime.call(run_id, "desktop.execute_batch", {"value": "RAW_SECRET_123"}, reasons=["点击发送"])
    # Explicit native confirmation lets an allowed profile run the tool.
    result = runtime.call(run_id, "desktop.execute_batch", {"value": "RAW_SECRET_123"}, confirmed=True)
    assert result.ok and result.data == {"echo": "RAW_SECRET_123"}
    runtime.finish_run(run_id, "completed")

    events = runtime.sessions.events(run_id)
    assert [e["type"] for e in events][:1] == ["run_started"]
    assert "run_finished" in [e["type"] for e in events]
    serialized = str(events)
    assert "RAW_SECRET_123" not in serialized
    assert "secret instruction text" not in serialized
    assert any(e.get("type") == "tool_started" and e.get("arg_keys") == ["value"] for e in events)
    assert runtime.sessions.get(run_id).status == "finished"


def test_runtime_denies_tool_outside_profile_and_unknown_tool():
    runtime = _runtime()
    chat = runtime.begin_run("chat")
    with pytest.raises(PermissionDenied):
        runtime.call(chat, "desktop.execute_batch", {})
    view = runtime.begin_run("view")
    assert runtime.call(view, "overlay.render", {}).ok is True
    with pytest.raises(PermissionDenied):
        runtime.call(view, "desktop.execute_batch", {})
    with pytest.raises(PermissionDenied):
        runtime.call(view, "not.registered", {})
    # Even a profile-allowed name cannot run unless it is actually registered.
    control = runtime.begin_run("control")
    with pytest.raises(PermissionDenied):
        runtime.call(control, "not.registered", {})
    assert "unknown tool" in runtime.registry.execute("not.registered", {}).error


def test_subagent_is_awaited_before_parent_can_finish():
    runtime = _runtime()
    parent = runtime.begin_run("control")
    markers = []
    start = time.monotonic()
    runtime.delegate(parent, "verify", lambda child: (time.sleep(0.06), markers.append(child), {"ok": True})[2], wait=False)
    assert markers == []
    # 2.7 lifecycle: finish_run waits for background child work first.
    runtime.finish_run(parent, "completed")
    elapsed = time.monotonic() - start
    assert elapsed >= 0.05
    assert len(markers) == 1 and markers[0] != parent
    children = runtime.sessions.get(parent).children
    assert len(children) == 1
    child_id, info = next(iter(children.items()))
    assert info["status"] == "completed"
    assert runtime.sessions.get(child_id).status == "finished"
    event_types = [e["type"] for e in runtime.sessions.events(parent)]
    assert "subagent_started" in event_types and "subagent_finished" in event_types
    cp = runtime.checkpoint(parent)
    assert cp["run_id"] == parent and cp["active_jobs"] == []
    types = [e["type"] for e in runtime.sessions.events(parent)]
    assert types.index("subagent_finished") < types.index("run_finished")


def test_local_verifier_returns_explicit_unverified_for_missing_frames():
    assert verify_frame_change(b"", b"").verified is False
    assert verify_frame_change(b"", b"").reason == "missing_fresh_baseline"
    assert verify_frame_change(b"not", b"jpeg").reason in (
        "no_observable_change_in_action_region",
        "verifier_unavailable",
    )


def test_checkpoint_compaction_preserves_active_jobs_and_subagents():
    messages = [
        {"role": "user", "content": "旧消息" * 200},
        {"role": "assistant", "content": "旧回答" * 200},
        {"role": "active_job", "content": "job_1 running lint", "job_id": "job_1"},
        {"role": "subagent", "content": "reviewer child ses_x", "run_id": "ses_x"},
        {"role": "system", "content": "安全规则", "pinned": True},
        {"role": "user", "content": "最新问题"},
    ]
    compacted = compact_messages(messages, keep_tokens=20)
    roles = [m["role"] for m in compacted]
    assert "active_job" in roles and "subagent" in roles and "system" in roles
    assert "最新问题" in [m.get("content") for m in compacted]
    assert any(m["role"] == "compaction" for m in compacted)
    assert "旧消息" * 200 not in str(compacted)
