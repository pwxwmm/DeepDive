"""Local latency/outcome telemetry for DeepDive.

Records timing, sizes and outcomes only — never user instructions, screenshots,
audio or model output text. Disable with DEEPDIVE_METRICS=0.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .config import CONFIG


class Telemetry:
    def __init__(self, path: Path | None = None, enabled: bool | None = None, max_bytes: int | None = None) -> None:
        self.path = path or (CONFIG.data_dir / "metrics.jsonl")
        self.enabled = bool(CONFIG.metrics_enabled) if enabled is None else bool(enabled)
        self.max_bytes = int(max_bytes) if max_bytes is not None else int(float(CONFIG.metrics_max_mb) * 1024 * 1024)
        self._lock = threading.Lock()

    def record(self, event: dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            payload = dict(event)
            payload.setdefault("ts", time.time())
            line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if self.max_bytes > 0 and self.path.exists() and self.path.stat().st_size >= self.max_bytes:
                        self.path.replace(self.path.with_name(self.path.name + ".1"))
                except Exception:
                    pass
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception:
            pass

    def clear(self) -> None:
        """Delete local telemetry and its rotated backup (privacy wipe)."""
        try:
            with self._lock:
                self.path.unlink(missing_ok=True)
                self.path.with_name(self.path.name + ".1").unlink(missing_ok=True)
        except Exception:
            pass

    def recent(self, limit: int = 500) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()[-limit:]
        except Exception:
            return []
        out: list[dict[str, Any]] = []
        for line in lines:
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    out.append(obj)
            except Exception:
                continue
        return out
