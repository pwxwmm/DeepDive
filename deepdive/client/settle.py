"""Adaptive post-action settle helpers (replace fixed sleeps for app switches)."""
from __future__ import annotations

import time
from typing import Any, Callable, Iterable


def target_apps_from_actions(actions: Iterable[dict[str, Any]]) -> list[str]:
    """Lower-case app-name candidates for open_app/focus_window actions (URLs excluded)."""
    out: list[str] = []
    for a in actions or []:
        if not isinstance(a, dict):
            continue
        act = str(a.get("act", ""))
        if act not in ("open_app", "focus_window"):
            continue
        app = str(a.get("app") or "").strip()
        if not app or app.lower().startswith(("http://", "https://")):
            continue
        key = app.lower()
        if key not in out:
            out.append(key)
    return out


def wait_for_app_settle(
    candidates: list[str],
    probe: Callable[[], dict[str, Any]],
    *,
    abort_check: Callable[[], bool] | None = None,
    timeout_s: float = 1.5,
    interval_s: float = 0.08,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Wait until the target app is foreground (or a new matching window appears).

    Returns ``{"ms": float, "reason": str}`` where reason is one of
    ``already_foreground / target_appeared / new_window / timeout / aborted``.
    """
    start = now_fn()
    cands = [c.lower() for c in (candidates or []) if c]
    if not cands:
        return {"ms": 0.0, "reason": "no_target"}

    def matches(text: str) -> bool:
        low = (text or "").lower()
        return any(c in low for c in cands)

    try:
        initial = probe() or {}
    except Exception:
        initial = {}
    initial_fg = str(initial.get("foreground_app") or "")
    if matches(initial_fg):
        return {"ms": 0.0, "reason": "already_foreground"}
    initial_windows = {str(w).lower() for w in (initial.get("windows") or [])}

    while True:
        if abort_check is not None and abort_check():
            return {"ms": round((now_fn() - start) * 1000.0, 1), "reason": "aborted"}
        elapsed = now_fn() - start
        if elapsed >= timeout_s:
            return {"ms": round(elapsed * 1000.0, 1), "reason": "timeout"}
        sleep_fn(max(0.0, min(interval_s, timeout_s - elapsed)))
        if abort_check is not None and abort_check():
            return {"ms": round((now_fn() - start) * 1000.0, 1), "reason": "aborted"}
        try:
            cur = probe() or {}
        except Exception:
            cur = {}
        if matches(str(cur.get("foreground_app") or "")):
            return {"ms": round((now_fn() - start) * 1000.0, 1), "reason": "target_appeared"}
        new_wins = [str(w) for w in (cur.get("windows") or [])]
        for w in new_wins:
            if matches(w) and w.lower() not in initial_windows:
                return {"ms": round((now_fn() - start) * 1000.0, 1), "reason": "new_window"}
