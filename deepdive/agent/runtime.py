"""Native AgentRuntime: profiles + ordered permissions + tools + awaited subagents."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .policy import PermissionDecision
from .profiles import AgentProfile, PROFILES, profile_for_mode
from .session import SessionLog
from .tools import ToolRegistry, ToolResult, ToolSpec
from .verifier import VerificationVerdict, verify_frame_change


class PermissionDenied(RuntimeError):
    def __init__(self, decision: PermissionDecision) -> None:
        super().__init__(decision.reason)
        self.decision = decision


class ToolPermissionRequired(PermissionDenied):
    """The runtime needs a trusted native confirmation before this call."""


class AgentRuntime:
    def __init__(
        self,
        registry: ToolRegistry | None = None,
        *,
        profiles: dict[str, AgentProfile] | None = None,
        session_log: SessionLog | None = None,
    ) -> None:
        self.registry = registry if registry is not None else ToolRegistry()
        self.profiles = profiles if profiles is not None else PROFILES
        self.sessions = session_log if session_log is not None else SessionLog()
        self._lock = threading.RLock()
        self._threads: dict[str, list[threading.Thread]] = {}
        # Controllers may attach a sanitized UI/event sink here.
        self.on_event: Any = None
        self.sessions.on_event = self._on_session_event

    def _on_session_event(self, run_id: str, event: dict[str, Any]) -> None:
        callback = self.on_event
        if callable(callback):
            try:
                callback(run_id, event)
            except Exception:
                pass

    def profile(self, name_or_mode: str) -> AgentProfile:
        key = str(name_or_mode or "chat").strip().lower()
        if key in self.profiles:
            return self.profiles[key]
        return profile_for_mode(key)

    def available_tools(self, profile: str) -> list[dict[str, Any]]:
        prof = self.profile(profile)
        return [s for s in self.registry.schemas() if prof.allows_tool(s["name"])]

    def begin_run(self, profile: str, goal_text: str = "") -> str:
        prof = self.profile(profile)
        run = self.sessions.begin(prof.name, goal_chars=len(goal_text or ""))
        with self._lock:
            self._threads.setdefault(run.run_id, [])
        return run.run_id

    def authorize(
        self,
        run_id: str,
        tool_name: str,
        *,
        reasons: list[str] | None = None,
        confirmed: bool = False,
    ) -> PermissionDecision:
        run = self.sessions.get(run_id)
        if run is None:
            return PermissionDecision("deny", "unknown run")
        if run.cancelled:
            decision = PermissionDecision("deny", "run cancelled")
            self.sessions.event(run_id, "permission", tool=str(tool_name), effect="deny", reason=decision.reason)
            return decision
        if run.status != "running":
            decision = PermissionDecision("deny", f"run is not active ({run.status})")
            self.sessions.event(run_id, "permission", tool=str(tool_name), effect="deny", reason=decision.reason)
            return decision
        prof = self.profile(run.profile)
        decision = prof.permissions.evaluate("tool", str(tool_name))
        if decision.effect != "allow":
            self.sessions.event(run_id, "permission", tool=str(tool_name), effect=decision.effect, reason=decision.reason)
            return decision
        if reasons and not confirmed:
            merged = PermissionDecision("ask", "；".join(str(r) for r in reasons)[:240], decision.rule)
            self.sessions.event(run_id, "permission", tool=str(tool_name), effect="ask", reason=merged.reason)
            return merged
        self.sessions.event(
            run_id,
            "permission",
            tool=str(tool_name),
            effect="allow",
            confirmed=bool(confirmed),
            reason=("native confirmation accepted" if confirmed else "profile policy allowed"),
        )
        return decision

    def call(
        self,
        run_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        reasons: list[str] | None = None,
        confirmed: bool = False,
        timeout_s: float | None = None,
    ) -> ToolResult:
        args = dict(arguments or {})
        decision = self.authorize(run_id, tool_name, reasons=reasons, confirmed=confirmed)
        if decision.effect == "deny":
            raise PermissionDenied(decision)
        if decision.effect == "ask":
            raise ToolPermissionRequired(decision)
        spec = self.registry.get(tool_name)
        if spec is None:
            return ToolResult(ok=False, error=f"unknown tool: {tool_name}")
        # Event logs record structure/outcome only, never raw user text or pixels.
        self.sessions.event(
            run_id,
            "tool_started",
            tool=tool_name,
            arg_keys=sorted(args.keys()),
            read_only=spec.read_only,
            destructive=spec.destructive,
        )
        t0 = time.monotonic()
        result = self.registry.execute(tool_name, args)
        self.sessions.event(
            run_id,
            "tool_finished",
            tool=tool_name,
            ok=bool(result.ok),
            verified=result.verified,
            elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1),
        )
        return result

    def checkpoint(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            run = self.sessions.get(run_id)
            if run is not None:
                active = [t for t in self._threads.get(str(run_id), []) if t.is_alive()]
                for i, thread in enumerate(active):
                    run.active_jobs.add(thread.name or f"job-{i}")
        return self.sessions.checkpoint(run_id)

    def wait_all(self, run_id: str, timeout_s: float | None = None) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout_s)) if timeout_s is not None else None
        while True:
            with self._lock:
                threads = [t for t in self._threads.get(str(run_id), []) if t.is_alive() and t is not threading.current_thread()]
            if not threads:
                with self._lock:
                    run = self.sessions.get(run_id)
                    if run is not None:
                        run.active_jobs.clear()
                    self._threads.pop(str(run_id), None)
                return True
            for thread in threads:
                remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
                thread.join(remaining)
                if deadline is not None and time.monotonic() >= deadline:
                    if any(t.is_alive() and t is not threading.current_thread() for t in threads):
                        return False
            if deadline is not None and time.monotonic() >= deadline:
                return False

    def cancel_run(self, run_id: str) -> None:
        run = self.sessions.get(run_id)
        if run is None or run.cancelled:
            return
        with self._lock:
            run.cancelled = True
        self.sessions.event(run_id, "run_cancelled")

    def finish_run(self, run_id: str, outcome: str, *, timeout_s: float = 30.0) -> None:
        # OpenCode 2.7 lifecycle: a parent cannot report completion while child
        # work/jobs are still active. Wait for them before finalizing, but never
        # hang the desktop app forever if a child ignores cancellation.
        completed = self.wait_all(run_id, timeout_s=timeout_s)
        if not completed:
            self.sessions.event(run_id, "run_timeout", timeout_s=float(timeout_s))
            self.cancel_run(run_id)
            outcome = "timeout"
            with self._lock:
                self._threads.pop(str(run_id), None)
        self.sessions.finish(run_id, outcome)

    def delegate(
        self,
        run_id: str,
        role: str,
        fn: Callable[..., ToolResult | dict[str, Any] | Any],
        *args: Any,
        wait: bool = True,
        **kwargs: Any,
    ) -> ToolResult | None:
        parent = self.sessions.get(run_id)
        prof = self.profile(role)
        # Subagents use a restricted profile, never the parent's control tools.
        if parent is None or parent.cancelled or parent.status != "running":
            return ToolResult(ok=False, error="parent run is not active")
        # Only declared read-only subagent profiles may be delegated; never
        # let an internal caller spawn another chat/view/control primary.
        if role not in ("verify",):
            return ToolResult(ok=False, error=f"unknown subagent role: {role}")
        if parent.profile == "verify":
            return ToolResult(ok=False, error="subagents cannot delegate further")
        child_id = self.begin_run(prof.name)
        parent.children[child_id] = {"role": prof.name, "status": "running", "started_at": time.time()}
        self.sessions.event(run_id, "subagent_started", subagent_run_id=child_id, role=prof.name)
        result_box: dict[str, Any] = {}

        def _worker() -> None:
            t0 = time.monotonic()
            try:
                value = fn(child_id, *args, **kwargs)
                if isinstance(value, ToolResult):
                    result_box["result"] = value
                elif isinstance(value, dict):
                    result_box["result"] = ToolResult(ok=True, data=value)
                else:
                    result_box["result"] = ToolResult(ok=True, data=value)
                final = result_box["result"]
                child_outcome = str((final.metadata or {}).get("child_outcome") or ("completed" if final.ok else "failed"))
                self.finish_run(child_id, child_outcome)
            except Exception as exc:
                result_box["result"] = ToolResult(ok=False, error=f"{type(exc).__name__}: {str(exc)[:120]}")
                self.finish_run(child_id, "failed")
            finally:
                elapsed = round((time.monotonic() - t0) * 1000.0, 1)
                final = result_box.get("result", ToolResult(False))
                child_outcome = str((final.metadata or {}).get("child_outcome") or ("completed" if final.ok else "failed"))
                with self._lock:
                    parent.children[child_id]["status"] = child_outcome
                    parent.children[child_id]["elapsed_ms"] = elapsed
                self.sessions.event(
                    run_id,
                    "subagent_finished",
                    subagent_run_id=child_id,
                    role=prof.name,
                    ok=bool(final.ok),
                    outcome=child_outcome,
                )

        thread = threading.Thread(target=_worker, name=f"subagent-{child_id}", daemon=True)
        with self._lock:
            self._threads.setdefault(str(run_id), []).append(thread)
            # Start while holding the lock so a concurrent wait_all cannot see
            # a registered-but-not-yet-started thread as "not alive" and pop it.
            thread.start()
        if wait:
            completed = self.wait_all(run_id, timeout_s=30.0)
            if not completed:
                self.cancel_run(child_id)
                self.sessions.event(run_id, "subagent_timeout", subagent_run_id=child_id, role=prof.name)
                return ToolResult(ok=False, error="subagent wait timed out")
            return result_box.get("result", ToolResult(ok=False, error="subagent returned no result"))
        return None

    def delegate_verifier(
        self,
        run_id: str,
        *,
        before_jpeg: bytes,
        after_jpeg: bytes,
        actions: list[dict[str, Any]] | None = None,
    ) -> VerificationVerdict:
        def _verify(
            child_id: str,
            before: bytes,
            after: bytes,
            verify_actions: list[dict[str, Any]] | None,
        ) -> ToolResult:
            verdict = verify_frame_change(before, after, actions=verify_actions)
            self.sessions.event(child_id, "verification", **verdict.to_dict())
            self.sessions.event(
                run_id,
                "verification",
                subagent_run_id=child_id,
                **verdict.to_dict(),
            )
            outcome = "verified" if verdict.verified else "unverified"
            return ToolResult(
                ok=verdict.verified,
                verified=verdict.verified,
                data=verdict.to_dict(),
                summary=verdict.reason,
                metadata={"child_outcome": outcome},
            )

        result = self.delegate(
            run_id,
            "verify",
            _verify,
            before_jpeg,
            after_jpeg,
            actions,
            wait=True,
        )
        if result is None or not isinstance(result.data, dict):
            return VerificationVerdict(False, "verifier_failed")
        data = result.data
        return VerificationVerdict(
            bool(data.get("verified", False)),
            str(data.get("reason") or "unknown"),
            float(data.get("mean_delta") or 0.0),
            float(data.get("changed_ratio") or 0.0),
        )


def create_desktop_runtime(executor: Any) -> AgentRuntime:
    """Build the product runtime whose execution tool wraps MacExecutor."""
    registry = ToolRegistry()

    def _execute_batch(payload: dict[str, Any], *, display_only: bool = False) -> ToolResult:
        actions = [a for a in (payload.get("actions") or []) if isinstance(a, dict)]
        if not actions:
            return ToolResult(ok=False, error="empty action batch")
        # Defense in depth: tool handlers enforce their own capability boundary
        # instead of trusting the controller to have stripped/filtered actions.
        try:
            from ..planner import validate_actions

            errors = validate_actions(actions, mode="annotate" if display_only else None)
        except Exception as exc:
            return ToolResult(ok=False, error=f"action validation unavailable: {type(exc).__name__}")
        if errors:
            return ToolResult(ok=False, error="; ".join(errors)[:180])
        w = payload.get("w")
        h = payload.get("h")
        try:
            results = executor.execute_batch(actions, int(w or 0), int(h or 0))
        except Exception as exc:
            return ToolResult(ok=False, error=f"{type(exc).__name__}: {str(exc)[:140]}")
        ok = bool(results) and all(bool(r.get("ok")) for r in results if isinstance(r, dict))
        return ToolResult(ok=ok, data=results, summary="desktop batch executed")

    def _verify_compare(payload: dict[str, Any]) -> ToolResult:
        import base64

        def _decode(value: Any) -> bytes:
            if isinstance(value, (bytes, bytearray)):
                return bytes(value)
            if isinstance(value, str) and value:
                try:
                    return base64.b64decode(value, validate=False)
                except Exception:
                    return b""
            return b""

        verdict = verify_frame_change(_decode(payload.get("before_jpeg")), _decode(payload.get("after_jpeg")))
        return ToolResult(ok=True, verified=verdict.verified, data=verdict.to_dict())

    registry.register(
        ToolSpec(
            name="desktop.execute_batch",
            description="执行一批已校验的 macOS 桌面控制动作（点击/输入/快捷键/滚动/打开应用等）。高风险调用必须先经本地权限确认。",
            parameters={
                "type": "object",
                "properties": {
                    "actions": {"type": "array", "items": {"type": "object"}},
                    "w": {"type": "integer"},
                    "h": {"type": "integer"},
                },
                "required": ["actions"],
            },
            read_only=False,
            destructive=True,
            timeout_s=16.0,
            handler=_execute_batch,
        )
    )
    registry.register(
        ToolSpec(
            name="overlay.render",
            description="在当前屏幕叠加圈选、箭头、卡片等只读讲解内容；不修改目标应用或系统状态。",
            parameters={
                "type": "object",
                "properties": {
                    "actions": {"type": "array", "items": {"type": "object"}},
                    "w": {"type": "integer"},
                    "h": {"type": "integer"},
                },
                "required": ["actions"],
            },
            read_only=True,
            destructive=False,
            timeout_s=4.0,
            handler=lambda p: _execute_batch(p, display_only=True),
        )
    )
    registry.register(
        ToolSpec(
            name="verify.compare",
            description="独立比较执行前后的本地截图，判断是否存在可观察变化；信息不足时返回未验证。",
            parameters={
                "type": "object",
                "properties": {"before_jpeg": {"type": "string"}, "after_jpeg": {"type": "string"}},
                "required": ["before_jpeg", "after_jpeg"],
            },
            read_only=True,
            destructive=False,
            handler=_verify_compare,
        )
    )
    return AgentRuntime(registry)
