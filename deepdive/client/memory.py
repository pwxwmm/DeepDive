"""Lightweight episodic memory (SQLite) for DeepDive.

Stores a compact text record of recent tasks (no screenshots, no audio) so the
planner can resolve references like "刚才那个窗口" / "继续刚才的任务".
"""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from ..config import CONFIG


class MemoryStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (CONFIG.data_dir / "memory.db")
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "ts REAL NOT NULL, user_text TEXT, app TEXT, window TEXT, summary TEXT, actions TEXT)"
            )
            self._conn.commit()
        except Exception:
            self._conn = None

    def add_event(
        self,
        user_text: str,
        app: str = "",
        window: str = "",
        summary: str = "",
        actions: str = "",
    ) -> None:
        if self._conn is None:
            return
        now = time.time()
        cutoff = now - float(CONFIG.memory_days) * 86400.0
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO events (ts, user_text, app, window, summary, actions) VALUES (?, ?, ?, ?, ?, ?)",
                    (now, (user_text or "")[:300], (app or "")[:80], (window or "")[:120], (summary or "")[:300], (actions or "")[:600]),
                )
                # Retention: keep at most 300 rows and drop entries older than memory_days.
                self._conn.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
                self._conn.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 300)")
                self._conn.commit()
            except Exception:
                pass

    def clear(self) -> None:
        if self._conn is None:
            return
        with self._lock:
            try:
                self._conn.execute("DELETE FROM events")
                self._conn.commit()
            except Exception:
                pass

    @staticmethod
    def _format_rows(rows: list[tuple], *, with_date: bool = False) -> list[str]:
        out: list[str] = []
        for ts, user_text, app, window, summary in rows:
            fmt = "%m-%d %H:%M" if with_date else "%H:%M"
            stamp = time.strftime(fmt, time.localtime(float(ts or 0)))
            app_part = app or window or "?"
            outcome = (summary or "").strip().replace("\n", " ")[:90]
            entry = f"{stamp} [{app_part}] {user_text}"
            if outcome:
                entry += f" → {outcome}"
            out.append(entry[:220])
        return out

    def recent(self, limit: int = 5, max_age_s: float = 3600.0) -> list[str]:
        """Return compact recent-task strings, oldest -> newest."""
        if self._conn is None or not CONFIG.memory_enabled:
            return []
        cutoff = time.time() - max(0.0, max_age_s)
        with self._lock:
            try:
                cur = self._conn.execute(
                    "SELECT ts, user_text, app, window, summary FROM events WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                    (cutoff, int(max(1, limit))),
                )
                rows = cur.fetchall()
            except Exception:
                return []
        return self._format_rows(list(reversed(rows)))

    def search(
        self,
        query: str = "",
        *,
        limit: int = 10,
        since: float | None = None,
        until: float | None = None,
    ) -> list[str]:
        """Deep recall: keyword + optional time window, newest -> oldest.

        Always bounded by the configured retention window (memory_days). LIKE
        wildcards in the user keyword are escaped so '%' / '_' match literally.
        """
        if self._conn is None or not CONFIG.memory_enabled:
            return []
        now = time.time()
        retention_cut = now - max(0.1, float(CONFIG.memory_days)) * 86400.0
        lower = retention_cut if since is None else max(retention_cut, float(since))
        clauses = ["ts >= ?"]
        params: list[object] = [lower]
        if until is not None:
            clauses.append("ts <= ?")
            params.append(float(until))
        kw = (query or "").strip()
        if kw:
            escaped = kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            clauses.append(
                "(user_text LIKE ? ESCAPE '\\' OR window LIKE ? ESCAPE '\\' "
                "OR app LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')"
            )
            params.extend([like, like, like, like])
        sql = (
            "SELECT ts, user_text, app, window, summary FROM events WHERE "
            + " AND ".join(clauses)
            + " ORDER BY id DESC LIMIT ?"
        )
        params.append(int(max(1, limit)))
        with self._lock:
            try:
                cur = self._conn.execute(sql, params)
                rows = cur.fetchall()
            except Exception:
                return []
        return self._format_rows(rows, with_date=True)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
