"""Bounded, privacy-safe run events, checkpoints and context compaction."""
from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class RunRecord:
    run_id: str
    profile: str
    status: str = "running"
    created_at: float = field(default_factory=time.time)
    finished_at: float = 0.0
    events: list[dict[str, Any]] = field(default_factory=list)
    children: dict[str, dict[str, Any]] = field(default_factory=dict)
    active_jobs: set[str] = field(default_factory=set)
    checkpoints: list[dict[str, Any]] = field(default_factory=list)
    cancelled: bool = False


class SessionLog:
    """In-memory session log that never stores raw prompts, frames or keys."""

    MAX_EVENTS = 600
    MAX_RUNS = 200

    _PERSIST_KEYS = {
        "ts", "type", "profile", "goal_chars", "tool", "effect", "confirmed", "ok",
        "verified", "elapsed_ms", "role", "outcome", "subagent_run_id", "arg_keys",
        "read_only", "destructive", "timeout_s", "active_jobs", "subagents",
    }

    def __init__(self, db_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._runs: dict[str, RunRecord] = {}
        # Optional sink for UI/diagnostics; receives a copy of each new event.
        # Never raise from this callback into runtime execution.
        self.on_event: Any = None
        self._db_path: Path | None = None
        self._conn: sqlite3.Connection | None = None
        self.persistence_error = ""
        if db_path is not None:
            self.enable_persistence(db_path)

    @staticmethod
    def _safe_event(event: dict[str, Any]) -> dict[str, Any]:
        """Allowlist persisted fields; never store reasons, prompts, frames or keys."""
        return {k: copy.deepcopy(v) for k, v in (event or {}).items() if k in SessionLog._PERSIST_KEYS}

    def _persist(self, run: RunRecord) -> None:
        if self._conn is None:
            return
        try:
            payload = json.dumps([self._safe_event(e) for e in run.events], ensure_ascii=False, separators=(",", ":"))
            with self._lock:
                self._conn.execute(
                    "INSERT OR REPLACE INTO agent_sessions "
                    "(run_id, profile, status, created_at, finished_at, events_json) VALUES (?, ?, ?, ?, ?, ?)",
                    (run.run_id, run.profile, run.status, run.created_at, run.finished_at, payload),
                )
                self._conn.commit()
        except Exception:
            pass

    def enable_persistence(self, path: Path | str) -> int:
        """Attach a local SQLite store and recover recent sanitized run history.

        Runs left in ``running`` state from a previous process crash are marked
        finished with outcome ``crashed_incomplete`` so the UI never presents a
        stale ghost task as active.
        """
        p = Path(path)
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(p), check_same_thread=False)
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS agent_sessions ("
                    "run_id TEXT PRIMARY KEY, profile TEXT, status TEXT, "
                    "created_at REAL, finished_at REAL, events_json TEXT, outcome TEXT)"
                )
                conn.commit()
                self._conn = conn
                self._db_path = p
                try:
                    p.chmod(0o600)
                except Exception:
                    pass
            except Exception as exc:
                self.persistence_error = f"{type(exc).__name__}"
                return 0
            loaded = 0
            try:
                rows = conn.execute(
                    "SELECT run_id, profile, status, created_at, finished_at, events_json, outcome "
                    "FROM agent_sessions ORDER BY created_at DESC LIMIT ?",
                    (self.MAX_RUNS,),
                ).fetchall()
                for run_id, profile, status, created_at, finished_at, events_json, outcome in reversed(rows):
                    try:
                        events = json.loads(events_json or "[]")
                        events = [self._safe_event(e) for e in events if isinstance(e, dict)]
                    except Exception:
                        events = []
                    run = RunRecord(
                        run_id=str(run_id),
                        profile=str(profile or "chat"),
                        status=str(status or "finished"),
                        created_at=float(created_at or 0.0),
                        finished_at=float(finished_at or 0.0),
                        events=events,
                    )
                    if run.status == "running":
                        run.status = "finished"
                        run.finished_at = time.time()
                        self._append(run, {"type": "run_finished", "outcome": "crashed_incomplete"})
                    self._runs[run.run_id] = run
                    loaded += 1
                # Keep the database bounded like the in-memory history.
                conn.execute(
                    "DELETE FROM agent_sessions WHERE run_id NOT IN "
                    "(SELECT run_id FROM agent_sessions ORDER BY created_at DESC LIMIT ?)",
                    (self.MAX_RUNS,),
                )
                conn.commit()
            except Exception:
                pass
            return loaded

    def clear_history(self) -> None:
        """Delete all in-memory and persisted session history (privacy wipe)."""
        with self._lock:
            self._runs.clear()
            if self._conn is not None:
                try:
                    self._conn.execute("DELETE FROM agent_sessions")
                    self._conn.commit()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def begin(self, profile: str, goal_chars: int = 0) -> RunRecord:
        run = RunRecord(run_id="run_" + uuid.uuid4().hex[:16], profile=str(profile or "chat"))
        with self._lock:
            if len(self._runs) >= self.MAX_RUNS:
                # Prefer evicting finished/cancelled runs; fall back to the oldest.
                victim = next((rid for rid, r in self._runs.items() if r.status != "running"), None)
                if victim is None:
                    victim = next(iter(self._runs))
                self._runs.pop(victim, None)
                if self._conn is not None:
                    try:
                        self._conn.execute("DELETE FROM agent_sessions WHERE run_id = ?", (str(victim),))
                        self._conn.commit()
                    except Exception:
                        pass
            self._runs[run.run_id] = run
            self._append(run, {"type": "run_started", "profile": run.profile, "goal_chars": int(goal_chars)})
        return run

    def get(self, run_id: str) -> RunRecord | None:
        with self._lock:
            return self._runs.get(str(run_id))

    def _append(self, run: RunRecord, event: dict[str, Any]) -> None:
        payload = dict(event)
        payload.setdefault("ts", round(time.time(), 3))
        run.events.append(payload)
        if len(run.events) > self.MAX_EVENTS:
            # Keep the start and the newest tail; checkpoints are stored separately.
            run.events = run.events[:1] + run.events[-(self.MAX_EVENTS - 1):]
        callback = self.on_event
        if callable(callback):
            try:
                callback(run.run_id, copy.deepcopy(payload))
            except Exception:
                pass
        if self._conn is not None:
            self._persist(run)

    def event(self, run_id: str, event_type: str, **fields: Any) -> None:
        with self._lock:
            run = self._runs.get(str(run_id))
            if run is None:
                return
            self._append(run, {"type": str(event_type), **fields})

    def checkpoint(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._runs.get(str(run_id))
            if run is None:
                return {}
            cp = {
                "run_id": run.run_id,
                "ts": round(time.time(), 3),
                "status": run.status,
                "active_jobs": sorted(run.active_jobs),
                "subagents": [
                    {"run_id": cid, "role": c["role"], "status": c["status"]}
                    for cid, c in run.children.items()
                    if c.get("status") not in ("completed", "failed", "cancelled")
                ],
                "tail_events": [copy.deepcopy(e) for e in run.events[-8:]],
            }
            run.checkpoints.append(cp)
            if len(run.checkpoints) > 12:
                run.checkpoints = run.checkpoints[-12:]
            self._append(run, {"type": "checkpoint", "active_jobs": len(cp["active_jobs"]), "subagents": len(cp["subagents"])})
            return copy.deepcopy(cp)

    def finish(self, run_id: str, outcome: str) -> RunRecord | None:
        with self._lock:
            run = self._runs.get(str(run_id))
            if run is None or run.status != "running":
                return run
            run.status = "cancelled" if run.cancelled else "finished"
            run.finished_at = time.time()
            self._append(run, {"type": "run_finished", "outcome": str(outcome or "unknown")})
            return run

    def events(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            run = self._runs.get(str(run_id))
            return [copy.deepcopy(e) for e in run.events] if run is not None else []

    def recent_runs(self, limit: int = 20) -> list[RunRecord]:
        with self._lock:
            return list(self._runs.values())[-int(max(1, limit)):]


def compact_messages(
    messages: list[dict[str, Any]],
    *,
    keep_tokens: int = 15000,
    pinned_ids: set[str] | list[str] | None = None,
) -> list[dict[str, Any]]:
    """Deterministically drop old context while retaining 2.7-style references.

    Messages marked ``pinned`` or carrying a role in ``system/checkpoint/job/
    subagent`` are never dropped: compaction must not lose active jobs or
    child sessions. No model call is made here, so this function is local,
    deterministic and safe for privacy-sensitive conversation history.
    """
    pinned = set(pinned_ids or [])
    keep_ids = {
        "system", "checkpoint", "active_job", "subagent", "job", "compaction",
    }
    budget_chars = max(400, int(keep_tokens) * 4)

    def is_pinned(m: dict[str, Any]) -> bool:
        return bool(m.get("pinned")) or str(m.get("role") or "") in keep_ids or str(m.get("id") or "") in pinned

    kept_pinned = [copy.deepcopy(m) for m in messages if is_pinned(m)]
    candidates = [copy.deepcopy(m) for m in messages if not is_pinned(m)]
    used = sum(len(str(m.get("content") or "")) for m in kept_pinned)
    selected: list[dict[str, Any]] = []
    dropped = 0
    for message in reversed(candidates):
        size = len(str(message.get("content") or ""))
        if used + size > budget_chars and selected:
            dropped += 1
            continue
        selected.append(message)
        used += size
    if not selected and candidates:
        # A single active user turn must never disappear just because it is large.
        selected.append(candidates[-1])
        dropped = max(0, len(candidates) - 1)
    selected.reverse()
    if dropped:
        marker = {
            "role": "compaction",
            "content": f"Earlier context compacted locally: {dropped} messages omitted; active jobs and subagents retained.",
            "pinned": True,
            "dropped": dropped,
        }
        selected.insert(0, marker)
    # Stable checkpoints come first as pinned context, followed by recent turns.
    return kept_pinned + selected
