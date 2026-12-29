"""Bounded continuous screen observation stream (latest + changed frames only).

Captures frames in a background thread while a task is active. The planner still
receives one frame per request (the API is image-based), but it can use a very
fresh cached frame instead of waiting for a fresh capture every step.
"""
from __future__ import annotations

import io
import threading
import time
from collections import deque
from typing import Any, Callable

from PIL import Image


def _signature(data: bytes) -> bytes:
    try:
        img = Image.open(io.BytesIO(data)).convert("L").resize((24, 24))
        return img.tobytes()
    except Exception:
        return data[:64]


def _sig_changed(prev: bytes | None, cur: bytes, threshold: int = 42) -> bool:
    if prev is None or len(prev) != len(cur):
        return True
    diff = 0
    for a, b in zip(prev, cur):
        diff += abs(a - b)
        if diff > threshold:
            return True
    return False


class ScreenStream:
    def __init__(
        self,
        capture_fn: Callable[[], tuple[str, int, int, bytes]],
        *,
        interval_s: float = 0.55,
        max_changed: int = 4,
        allow_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._capture_fn = capture_fn
        self._allow_fn = allow_fn
        self._interval = max(0.1, float(interval_s))
        self._skipped = 0
        self._lock = threading.Lock()
        self._latest: dict[str, Any] | None = None
        self._changes: deque[dict[str, Any]] = deque(maxlen=max(1, int(max_changed)))
        self._last_sig: bytes | None = None
        self._frames = 0
        self._changed_frames = 0
        self._errors = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="dd-stream", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.8)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def set_interval(self, seconds: float) -> None:
        """Update sampling interval live (clamped like the constructor)."""
        try:
            self._interval = max(0.1, float(seconds))
        except Exception:
            pass

    def reset(self) -> None:
        with self._lock:
            self._latest = None
            self._changes.clear()
            self._last_sig = None
            self._frames = 0
            self._changed_frames = 0
            self._errors = 0
            self._skipped = 0

    # -- queries -----------------------------------------------------------
    def _allowed(self) -> bool:
        if self._allow_fn is None:
            return True
        try:
            return bool(self._allow_fn())
        except Exception:
            return False

    def _clear_frames_locked(self) -> None:
        self._latest = None
        self._changes.clear()
        self._last_sig = None

    def latest(self, max_age_s: float | None = None) -> dict[str, Any] | None:
        # Privacy gate is enforced at read time too: a frame captured before the
        # foreground switched to a private window must never be returned, even
        # if the background loop has not woken up yet.
        if not self._allowed():
            with self._lock:
                self._clear_frames_locked()
            return None
        with self._lock:
            fr = self._latest
        if fr is None:
            return None
        if max_age_s is not None and (time.monotonic() - fr["ts"]) > max_age_s:
            return None
        return fr

    def changed_frames(self) -> list[dict[str, Any]]:
        if not self._allowed():
            with self._lock:
                self._clear_frames_locked()
            return []
        with self._lock:
            return list(self._changes)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "frames": self._frames,
                "changed": self._changed_frames,
                "errors": self._errors,
                "skipped": self._skipped,
            }

    # -- background loop ---------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            t0 = time.monotonic()
            if not self._allowed():
                with self._lock:
                    self._skipped += 1
                    self._clear_frames_locked()  # never reuse/capture private windows
                self._stop.wait(self._interval)
                continue
            try:
                b64, sw, sh, data = self._capture_fn()
                now = time.monotonic()
                sig = _signature(data)
                with self._lock:
                    changed = _sig_changed(self._last_sig, sig)
                    self._last_sig = sig
                    self._frames += 1
                    frame = {
                        "b64": b64,
                        "screen_w": int(sw),
                        "screen_h": int(sh),
                        "data": data,
                        "bytes": len(data),
                        "ts": now,
                        "id": self._frames,
                        "changed": bool(changed),
                    }
                    self._latest = frame
                    if changed:
                        self._changed_frames += 1
                        self._changes.append(frame)
            except Exception:
                with self._lock:
                    self._errors += 1
            elapsed = time.monotonic() - t0
            wait = self._interval - elapsed
            if wait > 0:
                self._stop.wait(wait)
