"""P23 regression tests: memory deep recall (keyword + time window)."""
from __future__ import annotations

import json
import runpy
import time
from pathlib import Path

from deepdive.config import CONFIG

_MAKE = runpy.run_path(str(Path(__file__).parent / "test_core.py"))["_make_controller"]


def _seed(store, ts, user_text, app="App", window="Win", summary="完成"):
    store._conn.execute(
        "INSERT INTO events (ts, user_text, app, window, summary, actions) VALUES (?, ?, ?, ?, ?, ?)",
        (ts, user_text, app, window, summary, "[]"),
    )
    store._conn.commit()


def test_memory_search_keyword_time_window_and_escaping(monkeypatch, tmp_path):
    from deepdive.client.memory import MemoryStore

    monkeypatch.setattr(CONFIG, "memory_enabled", True)
    monkeypatch.setattr(CONFIG, "memory_days", 30.0)
    store = MemoryStore(db_path=tmp_path / "memory.db")
    now = time.time()
    _seed(store, now - 60, "打开计算器算 128 乘 37", app="Calculator", summary="结果 4736")
    _seed(store, now - 2 * 86400, "发送周报邮件", app="Mail", window="收件人", summary="已发送")
    _seed(store, now - 6 * 86400, "整理 100% 完成的项目", app="Notes", summary="备忘")
    _seed(store, now - 31 * 86400, "很老的笔记", app="Notes", summary="旧")

    hits = store.search("计算器", limit=10)
    assert len(hits) == 1 and "4736" in hits[0] and "Calculator" in hits[0]
    # Date prefix present for deep recall.
    assert hits[0][:2].isdigit() and "-" in hits[0][:6]

    # Matches window/app/summary fields too.
    assert any("周报" in h for h in store.search("收件人"))
    assert any("周报" in h for h in store.search("Mail"))
    assert any("计算器" in h for h in store.search("4736"))

    # Time window filtering (explicit boundaries around seeded timestamps).
    t_old = now - 2 * 86400
    windowed = store.search("", limit=10, since=t_old - 100, until=t_old + 100)
    assert len(windowed) == 1 and "周报" in windowed[0]
    recent_hour = store.search("", limit=10, since=now - 3600)
    assert len(recent_hour) == 1 and "计算器" in recent_hour[0]
    assert store.search("", limit=10, since=t_old + 100, until=t_old + 1000) == []
    recent7 = store.search("", limit=10, since=now - 7 * 86400)
    assert len(recent7) == 3 and all("很老的笔记" not in h for h in recent7)

    # LIKE wildcards are literal, not match-all.
    assert all("100%" in h for h in store.search("%"))
    assert store.search("_") == []
    # Retention caps deep recall even with an older explicit since.
    assert all("很老的笔记" not in h for h in store.search("", limit=50, since=0))

    monkeypatch.setattr(CONFIG, "memory_enabled", False)
    assert store.search("计算器") == []
    store.close()


def test_parse_memory_search_command():
    from deepdive.client.app import parse_memory_search_command

    assert parse_memory_search_command("你好") is None
    assert parse_memory_search_command("查看记忆") is None

    q = parse_memory_search_command("查找记忆 计算器")
    assert q == {"query": "计算器", "since": None, "until": None}

    q = parse_memory_search_command("帮我搜索记忆：关于昨天 计算器")
    assert q is not None and q["query"] == "计算器" and q["since"] is not None and q["until"] is not None

    q = parse_memory_search_command("搜索历史 最近3天 邮件")
    assert q is not None and q["query"] == "邮件"
    assert time.time() - 3 * 86400 - 5 < q["since"] <= time.time() - 3 * 86400 + 5

    q = parse_memory_search_command("记忆里找 今天的会议")
    assert q is not None and q["query"] == "会议"
    assert q["since"] is not None and q["until"] is None

    q = parse_memory_search_command("查找记忆")
    assert q == {"query": "", "since": None, "until": None}


def test_controller_memory_search_command_shows_card_without_planning(monkeypatch, tmp_path):
    from deepdive.client.memory import MemoryStore

    monkeypatch.setattr(CONFIG, "memory_enabled", True)
    monkeypatch.setattr(CONFIG, "memory_days", 7.0)

    class Client:
        def __init__(self):
            self.calls = 0

        def plan(self, payload, timeout=80):
            self.calls += 1
            raise AssertionError("memory command must not call planner")

    client = Client()
    controller, bridge, _ink = _MAKE(monkeypatch, client)
    store = MemoryStore(db_path=tmp_path / "memory.db")
    store.add_event("打开计算器", "Calculator", "计算器", "结果 4736")
    store.add_event("写周报", "Notes", "周报", "已完成")
    controller.memory = store

    controller._handle_user_text("查找记忆 计算器", None, "text")
    assert client.calls == 0
    assert controller.task_q.empty()
    callout = bridge.callouts[-1]
    assert callout["title"].startswith("记忆搜索")
    assert "4736" in callout["text"] and "周报" not in callout["text"]
    assert any("找到 1 条记忆" in s for s in bridge.statuses)

    controller._handle_user_text("查找记忆 不存在的东西", None, "text")
    assert "没有找到" in bridge.callouts[-1]["text"]

    # Help card advertises the new command.
    controller._handle_help()
    assert "查找记忆" in bridge.callouts[-1]["text"]

    monkeypatch.setattr(CONFIG, "memory_enabled", False)
    controller._handle_user_text("搜索记忆 计算器", None, "text")
    assert "没有找到" in bridge.callouts[-1]["text"]
    store.close()
