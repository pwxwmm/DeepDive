"""Local episodic memory with optional, opt-in screenshot thumbnails.

Planner-facing APIs still return compact strings and never include images.
Thumbnails are small JPEG files stored beside memory.db, constrained to the
configured retention window and deleted together with their database rows.
"""
from __future__ import annotations

import io
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from PIL import Image

from ..config import CONFIG


def make_thumbnail(jpeg_bytes: bytes, *, max_size: tuple[int, int] = (280, 176), quality: int = 68) -> bytes:
    """Decode an already captured frame and return a stripped, bounded JPEG."""
    if not jpeg_bytes:
        return b""
    try:
        with Image.open(io.BytesIO(jpeg_bytes)) as source:
            image = source.convert("RGB")
            image.thumbnail((max(32, int(max_size[0])), max(32, int(max_size[1]))), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            # Saving through a new image drops EXIF and other source metadata.
            image.save(out, format="JPEG", quality=max(35, min(85, int(quality))), optimize=True)
            return out.getvalue()
    except Exception:
        return b""


class MemoryStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (CONFIG.data_dir / "memory.db")
        self.thumbnail_dir = self.db_path.parent / "memory_thumbnails"
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "ts REAL NOT NULL, user_text TEXT, app TEXT, window TEXT, summary TEXT, actions TEXT, "
                "thumb_path TEXT)"
            )
            columns = {str(row[1]) for row in self._conn.execute("PRAGMA table_info(events)").fetchall()}
            if "thumb_path" not in columns:
                self._conn.execute("ALTER TABLE events ADD COLUMN thumb_path TEXT")
            self._conn.commit()
        except Exception:
            self._conn = None

    def _thumb_file(self, name: Any) -> Path | None:
        raw = str(name or "").strip()
        if not raw:
            return None
        # Only controlled basenames are honored; database content cannot direct
        # the UI or deletion routine to an arbitrary filesystem location.
        return self.thumbnail_dir / Path(raw).name

    @staticmethod
    def _unlink_thumbnails(root: Path, names: list[Any]) -> None:
        for name in names:
            try:
                raw = str(name or "").strip()
                if raw:
                    (root / Path(raw).name).unlink(missing_ok=True)
            except Exception:
                pass

    def _save_thumbnail(self, jpeg_bytes: bytes) -> str:
        thumb = make_thumbnail(jpeg_bytes)
        if not thumb:
            return ""
        self.thumbnail_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.thumbnail_dir, 0o700)
        except Exception:
            pass
        name = f"event-{time.time_ns()}-{threading.get_ident():x}.jpg"
        path = self.thumbnail_dir / name
        tmp = self.thumbnail_dir / (name + ".tmp")
        try:
            tmp.write_bytes(thumb)
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
            tmp.replace(path)
            return name
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            return ""

    def add_event(
        self,
        user_text: str,
        app: str = "",
        window: str = "",
        summary: str = "",
        actions: str = "",
        thumbnail: bytes | None = None,
    ) -> None:
        if self._conn is None:
            return
        # Defense in depth: callers also suppress thumbnails for redacted tasks.
        thumb_name = self._save_thumbnail(thumbnail) if thumbnail and CONFIG.memory_thumbnails else ""
        now = time.time()
        cutoff = now - float(CONFIG.memory_days) * 86400.0
        stale_names: list[Any] = []
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO events (ts, user_text, app, window, summary, actions, thumb_path) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        now,
                        (user_text or "")[:300],
                        (app or "")[:80],
                        (window or "")[:120],
                        (summary or "")[:300],
                        (actions or "")[:600],
                        thumb_name or None,
                    ),
                )
                stale_names.extend(
                    row[0] for row in self._conn.execute(
                        "SELECT thumb_path FROM events WHERE ts < ? AND thumb_path IS NOT NULL", (cutoff,)
                    ).fetchall()
                )
                stale_names.extend(
                    row[0] for row in self._conn.execute(
                        "SELECT thumb_path FROM events WHERE id NOT IN "
                        "(SELECT id FROM events ORDER BY id DESC LIMIT 300) AND thumb_path IS NOT NULL"
                    ).fetchall()
                )
                self._conn.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
                self._conn.execute(
                    "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 300)"
                )
                self._conn.commit()
            except Exception:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
                if thumb_name:
                    stale_names.append(thumb_name)
                self._unlink_thumbnails(self.thumbnail_dir, stale_names)
                return
        self._unlink_thumbnails(self.thumbnail_dir, stale_names)

    def clear(self) -> None:
        if self._conn is None:
            return
        names: list[Any] = []
        with self._lock:
            try:
                names = [row[0] for row in self._conn.execute("SELECT thumb_path FROM events WHERE thumb_path IS NOT NULL").fetchall()]
                self._conn.execute("DELETE FROM events")
                self._conn.commit()
            except Exception:
                return
        self._unlink_thumbnails(self.thumbnail_dir, names)

    def delete_event(self, event_id: int) -> bool:
        if self._conn is None:
            return False
        name: Any = None
        deleted = False
        with self._lock:
            try:
                row = self._conn.execute(
                    "SELECT thumb_path FROM events WHERE id = ?", (int(event_id),)
                ).fetchone()
                if row is None:
                    return False
                name = row[0]
                cur = self._conn.execute("DELETE FROM events WHERE id = ?", (int(event_id),))
                self._conn.commit()
                deleted = cur.rowcount > 0
            except Exception:
                return False
        if deleted and name:
            self._unlink_thumbnails(self.thumbnail_dir, [name])
        return deleted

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

    def _retention_lower(self, since: float | None) -> float:
        retention_cut = time.time() - max(0.1, float(CONFIG.memory_days)) * 86400.0
        return retention_cut if since is None else max(retention_cut, float(since))

    @staticmethod
    def _query_clause(query: str) -> tuple[str, list[object]]:
        kw = (query or "").strip()
        if not kw:
            return "", []
        escaped = kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        return (
            "(user_text LIKE ? ESCAPE '\\' OR window LIKE ? ESCAPE '\\' "
            "OR app LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')",
            [like, like, like, like],
        )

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

    def list_events(
        self,
        limit: int = 20,
        *,
        query: str = "",
        since: float | None = None,
        until: float | None = None,
    ) -> list[dict[str, Any]]:
        """Structured newest-first records for the Hub; planner APIs stay textual."""
        if self._conn is None or not CONFIG.memory_enabled:
            return []
        clauses = ["ts >= ?"]
        params: list[object] = [self._retention_lower(since)]
        if until is not None:
            clauses.append("ts <= ?")
            params.append(float(until))
        query_sql, query_params = self._query_clause(query)
        if query_sql:
            clauses.append(query_sql)
            params.extend(query_params)
        params.append(max(1, min(100, int(limit))))
        sql = (
            "SELECT id, ts, user_text, app, window, summary, actions, thumb_path FROM events WHERE "
            + " AND ".join(clauses)
            + " ORDER BY id DESC LIMIT ?"
        )
        with self._lock:
            try:
                rows = self._conn.execute(sql, params).fetchall()
            except Exception:
                return []
        out: list[dict[str, Any]] = []
        for event_id, ts, user_text, app, window, summary, actions, thumb_name in rows:
            thumb = self._thumb_file(thumb_name)
            out.append(
                {
                    "id": int(event_id),
                    "ts": float(ts),
                    "user_text": str(user_text or ""),
                    "app": str(app or ""),
                    "window": str(window or ""),
                    "summary": str(summary or ""),
                    "actions": str(actions or ""),
                    "thumb_path": str(thumb) if thumb is not None and thumb.is_file() else "",
                }
            )
        return out

    def search(
        self,
        query: str = "",
        *,
        limit: int = 10,
        since: float | None = None,
        until: float | None = None,
    ) -> list[str]:
        """Deep recall: keyword + optional time window, newest -> oldest."""
        if self._conn is None or not CONFIG.memory_enabled:
            return []
        clauses = ["ts >= ?"]
        params: list[object] = [self._retention_lower(since)]
        if until is not None:
            clauses.append("ts <= ?")
            params.append(float(until))
        query_sql, query_params = self._query_clause(query)
        if query_sql:
            clauses.append(query_sql)
            params.extend(query_params)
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
