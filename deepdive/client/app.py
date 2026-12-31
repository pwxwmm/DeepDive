"""DeepDive macOS client — full-duplex voice + vision desktop co-pilot."""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from PySide6.QtCore import QBuffer, QIODevice, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .. import __version__
from ..agent import create_desktop_runtime
from ..agent.verifier import requires_visual_verification
from ..config import CONFIG, save_prefs
from ..planner import coerce_bool, validate_actions
from ..prompts import is_annotate_only
from ..safety import (
    DISPLAY_ACTIONS,
    PendingAuth,
    assess_risk,
    is_reject_text,
    is_strict_confirm,
    summarize_pending,
    target_snapshot,
    targets_unchanged,
)
from .audio import AudioEngine, Transcript
if sys.platform == "win32":  # experimental Windows backend (vision-only, no UIA yet)
    from .windows_backend import (
        APP_ALIASES,
        WindowsExecutor as MacExecutor,
        capture_jpeg,
        collect_context,
        frontmost_app,
        frontmost_title,
        get_screen_origin,
        get_screen_size,
        is_trusted,
        list_open_windows,
    )
else:
    from .ax import collect_context, frontmost_app, frontmost_title, is_trusted, list_open_windows
    from .capture import capture_jpeg, get_screen_origin, get_screen_size, visual_effect_observed
    from .executor import APP_ALIASES, MacExecutor
from .hotkeys import GlobalHotkeys, MouseTakeoverMonitor, prepare_darwin_keyboard_context
from .memory import MemoryStore
from ..metrics import Telemetry
from .overlay import (
    CallWindow,
    CommandDockWindow,
    ConfirmBarWindow,
    DeepDiveHub,
    InkState,
    OverlayBridge,
    OverlayWindow,
    PermissionGuideWindow,
    ControlCenterWindow,
    StopButtonWindow,
    refresh_accessibility_settings,
    theme_is_light,
)
from . import brand, permissions
from .privacy import is_private_window
from .settle import target_apps_from_actions, wait_for_app_settle
from .stream import ScreenStream

log = logging.getLogger("deepdive.client")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

STOP_PHRASES = ("停", "停下", "停止", "停一下", "别动", "不要动", "取消", "算了", "stop", "cancel")
STEER_CUES = (
    "不对", "错了", "不是", "改成", "换一个", "换一下", "别点", "不要点", "点错了",
    "重新", "应该", "回到", "别打开", "不用了",
)
CONFIRM_WORDS = ("确认", "确认执行")  # kept for compatibility; strict logic lives in safety.is_strict_confirm
FILLER_WORDS = {
    "嗯", "啊", "哦", "噢", "好", "好的", "可以", "行", "对", "是的", "谢谢", "ok", "okay", "嗯嗯",
}
COMMAND_HINTS = (
    "打开", "关闭", "点击", "点一下", "点开", "双击", "输入", "搜索", "帮我", "请", "把", "切到",
    "切换", "滚动", "拖动", "复制", "粘贴", "保存", "最小化", "最大化", "播放", "暂停", "继续",
    "讲解", "解释", "总结", "介绍", "这是什么", "什么意思", "圈", "标注", "停", "不对", "改成",
    "不是", "换一个", "点错了", "重新", "确认", "开始", "打开一下", "写", "删", "发", "新建",
)
CALL_APP_HINTS = ("zoom", "meeting", "会议", "teams", "facetime", "discord", "lark", "飞书", "通话", "语音通话")


def _squash(text: str) -> str:
    return re.sub(r"[\s，。,.!！?？~、：:；;\"'“”‘’]", "", (text or "").lower())


def looks_like_command(text: str) -> bool:
    s = (text or "").lower()
    return any(k in s for k in COMMAND_HINTS)


CALL_VISUAL_HINTS = (
    "这个界面", "这个窗口", "当前屏幕", "屏幕上", "屏幕内容", "当前界面", "这个报错",
)


def requires_control_mode(text: str) -> bool:
    """Whether an explicit desktop command needs the control capability.

    Pure visual/explain requests may be satisfied by one-shot view permission;
    click/type/open-like actions require one-shot control permission.
    """
    raw = str(text or "").strip()
    cleaned = re.sub(r"(不要|别|不用|不需要|禁止|先别|别去|不要再)[^，。,.!?！？;；\n]*", "", raw).strip()
    if not cleaned:
        return False
    action = (
        "打开|启动|关闭|切换|切到|点击|点一下|点开|双击|输入|填写|滚动|拖动|复制|粘贴|保存|"
        "最小化|最大化|播放|暂停|截图|截屏|圈选|标注|圈出|删掉|移动"
    )
    if re.match(rf"^(?:请|帮我|麻烦|你)?\s*(?:帮我|给我)?\s*(?:{action})", cleaned):
        return True
    if re.search(rf"(?:帮我|给我|请|麻烦)\s*(?:{action})", cleaned):
        return True
    return bool(re.match(r"^(?:请|帮我|麻烦)?\s*把.+?(?:打开|关闭|点击|输入|切换|拖动|滚动|移动|删掉|保存)", cleaned))


def call_needs_vision(text: str) -> bool:
    """Call mode defaults to fast chat; only explicit desktop actions use vision."""
    raw = str(text or "").strip()
    if not raw:
        return False
    # Ignore negated clauses such as "不要打开任何应用，只讲原理".
    cleaned = re.sub(r"(不要|别|不用|不需要|禁止|先别|别去|不要再)[^，。,.!?！？;；\n]*", "", raw).strip()
    if not cleaned or len(cleaned) < 2:
        return False
    action = (
        "打开|启动|关闭|切换|切到|点击|点一下|点开|双击|输入|填写|滚动|拖动|复制|粘贴|保存|"
        "最小化|最大化|播放|暂停|截图|截屏|圈选|标注|圈出"
    )
    if re.match(rf"^(?:请|帮我|麻烦|你)?\s*(?:帮我|给我)?\s*(?:{action})", cleaned):
        return True
    if re.search(rf"(?:帮我|给我|请|麻烦)\s*(?:{action}|看屏|看下屏幕)", cleaned):
        return True
    if re.match(r"^(?:请|帮我|麻烦)?\s*把.+?(?:打开|关闭|点击|输入|切换|拖动|滚动|移动|删掉|保存)", cleaned):
        return True
    return any(k in cleaned for k in CALL_VISUAL_HINTS)

def is_filler_text(text: str) -> bool:
    s = _squash(text)
    return len(s) <= 4 and (s in FILLER_WORDS or len(s) <= 1)


def should_gate_before_capture(meta: dict[str, Any] | None) -> bool:
    """Reject ambiguous overheard speech locally, before any screenshot or AX read.

    Address attribution must not be delegated to a remote multimodal model when
    the local audio pipeline already knows that the utterance is uncertain.
    Explicit text input and recent, clearly addressed turns use ``force``.
    """
    return str((meta or {}).get("addressee_hint") or "") == "uncertain"


def resolve_interaction_mode(
    text: str,
    configured: str,
    *,
    call_active: bool = False,
    force_view: bool = False,
    force_control: bool = False,
) -> str:
    """Resolve a task into chat / read-only vision / full control.

    Chat is an explicit no-screen boundary. View permits screenshots and AX but
    strips every control action. Control preserves the original planner route.
    A pen/ring gesture can grant one read-only view task without changing the
    persisted default.
    """
    if force_control:
        return "annotate" if is_annotate_only(text) else "control"
    if force_view:
        return "annotate"
    mode = str(configured or "chat").strip().lower()
    if mode == "chat":
        return "chat"
    if call_active and not call_needs_vision(text):
        return "chat"
    if mode == "view":
        return "annotate"
    return "annotate" if is_annotate_only(text) else "control"


EARLY_ACTION_ZONES = ("owner",)
EARLY_CONTINUATION_PREFIXES = (
    "然后", "接着", "再", "顺便", "并", "输入", "计算", "按", "帮我", "把", "开始", "下一步", "算",
)
EARLY_CORRECTION_CUES = ("不对", "不是", "错了", "换成", "改成", "别打开", "不要打开", "取消", "算了", "重新")


def extract_quick_open_intent(text: str) -> str | None:
    """Return a canonical app name for a clear, low-risk leading '打开 X' clause."""
    t = (text or "").strip()
    if not t:
        return None
    m = re.match(r"^(?:请|帮我|麻烦)?\s*(打开|启动|开一下|切到|切换到)\s*(.+)$", t)
    if not m:
        return None
    rest = m.group(2)
    clause = re.split(r"[，,。.!！?？；;]|然后|接着|并且|顺便|不对|不是|换成|改成", rest, maxsplit=1)[0].strip()
    clause = re.sub(r"(吧|呢|一下|好吗|谢谢|呀|啊)$", "", clause).strip()
    if not clause or clause.lower().startswith(("http://", "https://", "mailto:")):
        return None
    key = re.sub(r"\s+", " ", clause).lower()
    for k, v in APP_ALIASES.items():
        if key == k.lower():
            return v
    vals = {str(v).lower(): v for v in APP_ALIASES.values()}
    if key in vals:
        return vals[key]
    return None


def _early_target_aliases(target: str) -> list[str]:
    out = {target.lower()}
    for k, v in APP_ALIASES.items():
        if str(v).lower() == target.lower():
            out.add(str(k).lower())
            out.add(str(v).lower())
    return [x for x in out if x]


CLEAR_WORDS = ("清除", "清空", "清掉", "清屏", "擦掉")


def is_clear_command(text: str) -> bool:
    """Short direct commands to clear on-screen annotations/cards (voice or text)."""
    s = _squash(text)
    if not s or len(s) > 8:
        return False
    if s in CLEAR_WORDS:
        return True
    if any(w in s for w in CLEAR_WORDS) and any(k in s for k in ("卡片", "标注", "屏幕", "红笔", "画", "这些", "全部", "东西")):
        return True
    return s in ("清除标注", "清除卡片", "清空标注", "清空卡片", "清除红笔", "关闭卡片", "关掉卡片")


MEMORY_RESET_WORDS = ("清除记忆", "清空记忆", "忘记之前", "清除上下文", "重置上下文", "清空上下文", "忘记这些", "清除历史")
MEMORY_SHOW_WORDS = ("查看记忆", "看看记忆", "最近做了什么", "最近任务", "显示记忆")
MEMORY_SEARCH_RE = re.compile(
    r"^(?:请|帮我|麻烦)?\s*"
    r"(查找记忆|搜索记忆|查记忆|搜记忆|查找历史|搜索历史|翻一下记忆|翻记忆|记忆搜索|记忆里找)"
    r"\s*[：:，,]?\s*(.*)$"
)
_CN_COUNTS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def is_memory_reset_command(text: str) -> bool:
    return _squash(text) in MEMORY_RESET_WORDS


def is_memory_show_command(text: str) -> bool:
    return _squash(text) in MEMORY_SHOW_WORDS


def parse_memory_search_command(text: str) -> dict[str, Any] | None:
    """Parse '查找记忆 [关键词] [今天/昨天/最近N天/本周...]' -> query + time window."""
    t = (text or "").strip()
    if not t:
        return None
    m = MEMORY_SEARCH_RE.match(t)
    if not m:
        return None
    rest = re.sub(r"^(?:关于|有关|里面的|里面关于|里面|里)\s*", "", m.group(2).strip())
    now = time.time()
    lt = time.localtime(now)
    today0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    since: float | None = None
    until: float | None = None

    def take(pattern: str) -> re.Match[str] | None:
        nonlocal rest
        mm = re.search(pattern, rest)
        if mm:
            rest = (rest[: mm.start()] + " " + rest[mm.end() :]).strip()
        return mm

    if take(r"今天|今日"):
        since = today0
    elif take(r"昨天|昨日"):
        since, until = today0 - 86400.0, today0
    elif take(r"前天"):
        since, until = today0 - 2 * 86400.0, today0 - 86400.0
    elif take(r"本周|这周|这个星期|这星期"):
        since = today0 - int(lt.tm_wday) * 86400.0
    else:
        mm = take(r"最近\s*(\d+|[一二两三四五六七八九十]+)\s*天")
        if mm:
            raw = mm.group(1)
            days = int(raw) if raw.isdigit() else _CN_COUNTS.get(raw, 3)
            since = now - max(1, days) * 86400.0
        elif take(r"最近\s*(?:一周|一星期|7天|七天)"):
            since = now - 7 * 86400.0
        elif take(r"最近|近期"):
            since = now - 7 * 86400.0
    rest = re.sub(r"^(?:关于|有关|的|里面|里|一下)\s*", "", rest)
    rest = re.sub(r"\s*(?:的记忆|记忆|的事|记录|相关内容|相关)$", "", rest)
    query = rest.strip(" ：:，,。.!！?？")
    return {"query": query, "since": since, "until": until}


SLEEP_COMMANDS = ("休眠", "睡眠", "关闭麦克风", "静音", "暂停聆听")
WAKE_COMMANDS = ("唤醒", "打开麦克风", "开始聆听", "取消静音", "开始监听")
DIAGNOSE_COMMANDS = ("诊断", "自检", "系统状态", "健康检查", "状态如何")
HELP_COMMANDS = ("帮助", "help", "使用说明", "指令帮助", "有什么功能")
SETTINGS_COMMANDS = ("设置面板", "打开设置面板", "显示设置面板", "打开设置窗口", "显示设置")
VOICEPRINT_RESET_WORDS = ("重置声纹", "清除声纹", "重新校准声纹", "删除声纹")
VOICE_REPLY_ON_WORDS = ("开启语音回复", "打开语音回复", "开启朗读", "打开朗读")
VOICE_REPLY_OFF_WORDS = ("关闭语音回复", "关闭朗读", "停止朗读")
USAGE_COMMANDS = ("用量", "查看用量", "使用统计", "用量统计", "今天用了多少", "查看统计", "今日用量")


def is_sleep_command(text: str) -> bool:
    return _squash(text) in SLEEP_COMMANDS


def is_wake_command(text: str) -> bool:
    return _squash(text) in WAKE_COMMANDS


def is_diagnose_command(text: str) -> bool:
    return _squash(text) in DIAGNOSE_COMMANDS


def is_help_command(text: str) -> bool:
    return _squash(text) in HELP_COMMANDS


def is_settings_command(text: str) -> bool:
    return _squash(text) in SETTINGS_COMMANDS


def is_voiceprint_reset_command(text: str) -> bool:
    return _squash(text) in VOICEPRINT_RESET_WORDS


def voice_reply_command(text: str) -> bool | None:
    s = _squash(text)
    if s in VOICE_REPLY_ON_WORDS:
        return True
    if s in VOICE_REPLY_OFF_WORDS:
        return False
    return None


MODE_COMMAND_PHRASES = {
    "对话模式": "chat",
    "聊天模式": "chat",
    "纯对话模式": "chat",
    "看屏模式": "view",
    "只读看屏模式": "view",
    "操作模式": "control",
    "控制模式": "control",
}
_MODE_SWITCH_PREFIXES = (
    "", "请", "帮我", "请帮我", "切换", "切换到", "切换为", "切到", "换到", "进入", "开启", "打开", "启用",
    "请切换", "请切换到", "请切换为", "帮我切换", "帮我切换到", "帮我切换为", "请帮我切换到",
)


ONESHOT_VIEW_WORDS = ("允许本次看屏", "本次允许看屏", "允许这次看屏", "确认本次看屏", "同意本次看屏")
ONESHOT_CONTROL_WORDS = ("允许本次操作", "本次允许操作", "允许这次操作", "确认本次操作", "同意本次操作")


def parse_oneshot_permission_command(text: str) -> str | None:
    """Recognize one-task permission grants for a previously blocked request."""
    s = _squash(text)
    if s in ONESHOT_CONTROL_WORDS:
        return "control"
    if s in ONESHOT_VIEW_WORDS:
        return "view"
    return None


def parse_mode_command(text: str) -> str | None:
    """Recognize explicit voice/text commands that change capability mode."""
    s = _squash(text)
    if not s:
        return None
    for phrase, mode in MODE_COMMAND_PHRASES.items():
        for prefix in _MODE_SWITCH_PREFIXES:
            if s == prefix + phrase:
                return mode
    return None


def is_usage_command(text: str) -> bool:
    return _squash(text) in USAGE_COMMANDS


def build_usage_card(events: list[Any], since_ts: float) -> str:
    """Summarize local telemetry since since_ts (no instruction text/screenshots)."""
    today: list[dict[str, Any]] = []
    for e in events or []:
        if not isinstance(e, dict):
            continue
        try:
            if float(e.get("ts") or 0.0) >= since_ts:
                today.append(e)
        except Exception:
            continue
    tasks = [e for e in today if e.get("event") == "task"]
    steps = [e for e in today if e.get("event") == "step"]
    if not tasks and not steps:
        return "今天还没有任务记录\n仅统计本地遥测（不含指令正文/截图/音频）"
    reqs = 0
    for e in tasks:
        try:
            reqs += int(e.get("requests") or 0)
        except Exception:
            pass
    if reqs <= 0:
        reqs = len(steps)
    up_bytes = 0.0
    for e in tasks:
        try:
            up_bytes += float(e.get("upload_bytes") or 0.0)
        except Exception:
            pass
    if up_bytes <= 0:
        for e in steps:
            try:
                up_bytes += float(e.get("frame_bytes") or 0.0) * 1.34
            except Exception:
                pass
    plans = sorted(float(e.get("plan_ms") or 0.0) for e in steps)
    parts = [f"今日任务 {len(tasks)} · 步骤 {len(steps)} · 模型请求 {reqs}", f"上传约 {up_bytes / 1048576.0:.2f} MB"]
    if plans:
        parts[-1] += f" · 规划 p50 {plans[len(plans) // 2]:.0f}ms"
    lines = [" · ".join(parts)]
    outcomes = Counter(str(e.get("outcome") or "?") for e in tasks)
    if outcomes:
        lines.append("结果：" + " · ".join(f"{k} {v}" for k, v in outcomes.most_common(4)))
    lines.append("仅统计本地遥测（不含指令正文/截图/音频）")
    return "\n".join(lines)


def screen_capture_ok() -> bool | None:
    """Return Screen Recording permission state, or None when the API is unavailable."""
    try:
        from Quartz import CGPreflightScreenCaptureAccess

        return bool(CGPreflightScreenCaptureAccess())
    except Exception:
        return None


def build_permission_guide(ax_ok: bool, screen_ok: bool | None) -> tuple[str, str] | None:
    """Step-by-step first-run permission guide; None when nothing is missing."""
    missing: list[str] = []
    if not ax_ok:
        missing.append("辅助功能")
    if screen_ok is False:
        missing.append("屏幕录制")
    if not missing:
        return None
    lines = [
        f"1. 辅助功能 {'✓' if ax_ok else '✗'} — 开启「辅助功能」中的终端 / Python（控件树、快捷键、键鼠控制）",
        f"2. 屏幕录制 {'✓' if screen_ok is not False else '✗'} — 开启「屏幕录制」（看屏截图必需）",
        "3. 麦克风 — 首次说话时系统会弹窗授权；未授权可用 ⌥T 文字输入",
        "路径：系统设置 → 隐私与安全性。授权后请重启 DeepDive。",
        "随时可在托盘「自检 / 状态」查看权限状态。",
    ]
    return "DeepDive 需要系统授权", "\n".join(lines)


def build_welcome_card() -> str:
    return (
        "3 步开始：\n"
        "1) 在「设置 → 模型」选择服务、测试连接并保存（Key 存 Keychain）。\n"
        "2) 默认是「对话」模式，不看屏也不需要权限；需要时在 Hub 切到「看屏 / 操作」，届时再按需授权。\n"
        "3) 试一个安全示例：按 ⌥D 画圈 → 说话或 ⌥T 输入「讲解这个按钮」。\n"
        "命令：查找记忆 <关键词/昨天> · 清除记忆 · 自检 · 帮助；说「停」可打断。"
    )


def detect_call_app() -> bool:
    """Best-effort: is the user likely in a meeting / call app right now?"""
    try:
        names = [frontmost_app().get("app", "")] + list_open_windows(0)
        joined = " ".join(n or "" for n in names[:10]).lower()
        return any(k in joined for k in CALL_APP_HINTS)
    except Exception:
        return False


def is_stop_text(text: str) -> bool:
    s = _squash(text)
    if not s:
        return False
    if len(s) <= 2:
        return any(s == w or s.startswith(w) for w in STOP_PHRASES)
    return any(w in s for w in ("停下", "停止", "停一下", "别动", "不要动", "取消", "算了", "stop", "cancel"))


def is_steer_text(text: str) -> bool:
    s = _squash(text)
    return any(c in s for c in STEER_CUES)


def is_confirm_text(text: str, zone: str = "text") -> bool:
    """Only explicit exact confirmation phrases from a trusted source."""
    return is_strict_confirm(text, zone)


class GatewayClient:
    def __init__(self, base_url: str, token: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._client = httpx.Client()

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.token:
            h["X-DeepDive-Token"] = self.token
        return h

    def health(self, timeout: float = 5.0) -> dict[str, Any]:
        r = self._client.get(f"{self.base_url}/api/health", headers=self._headers(), timeout=timeout)
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _parse_plan_response(r: httpx.Response) -> dict[str, Any]:
        if r.status_code != 200:
            detail = ""
            try:
                detail = str(r.json().get("detail", ""))
            except Exception:
                detail = r.text[:200]
            raise RuntimeError(f"gateway HTTP {r.status_code}: {detail[:300]}")
        return r.json()

    def plan(
        self,
        payload: dict[str, Any],
        timeout: float = 75.0,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/api/plan"
        headers = self._headers()
        if cancel_event is None:
            r = self._client.post(url, json=payload, headers=headers, timeout=timeout)
            return self._parse_plan_response(r)
        # Cancellable path: asyncio task cancellation actually aborts the in-flight HTTP read.
        import asyncio

        async def _run() -> dict[str, Any]:
            async with httpx.AsyncClient() as client:
                task = asyncio.create_task(
                    client.post(url, json=payload, headers=headers, timeout=timeout)
                )
                try:
                    while not task.done():
                        if cancel_event.is_set():
                            task.cancel()
                            try:
                                await task
                            except BaseException:
                                pass
                            raise RuntimeError("request cancelled")
                        await asyncio.sleep(0.05)
                    r = await task
                    return self._parse_plan_response(r)
                except asyncio.CancelledError as e:
                    raise RuntimeError("request cancelled") from e

        return asyncio.run(_run())

    def chat(
        self,
        payload: dict[str, Any],
        timeout: float = 35.0,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/api/chat"
        headers = self._headers()
        if cancel_event is None:
            r = self._client.post(url, json=payload, headers=headers, timeout=timeout)
            return self._parse_plan_response(r)
        import asyncio

        async def _run() -> dict[str, Any]:
            async with httpx.AsyncClient() as client:
                task = asyncio.create_task(
                    client.post(url, json=payload, headers=headers, timeout=timeout)
                )
                try:
                    while not task.done():
                        if cancel_event.is_set():
                            task.cancel()
                            try:
                                await task
                            except BaseException:
                                pass
                            raise RuntimeError("request cancelled")
                        await asyncio.sleep(0.05)
                    r = await task
                    return self._parse_plan_response(r)
                except asyncio.CancelledError as e:
                    raise RuntimeError("request cancelled") from e

        return asyncio.run(_run())

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass


class DeepDiveController:
    def __init__(self, bridge: OverlayBridge, ink_state: InkState) -> None:
        self.bridge = bridge
        self.ink_state = ink_state
        self.client = GatewayClient(CONFIG.gateway_url, CONFIG.gateway_token)
        self.executor = MacExecutor(
            on_callout=self._on_callout,
            on_annotate=self._on_annotate,
            on_draw=self._on_draw,
        )
        # Product-native agent runtime: model output can only call registered
        # tools after the active profile and local permission policy allow it.
        self.agent_runtime = create_desktop_runtime(self.executor)
        self.agent_runtime.on_event = self._on_agent_event
        self._last_agent_activity: list[dict[str, Any]] = []

        self.event_q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.task_q: queue.Queue[tuple[str, str, Any]] = queue.Queue()
        self._steering_lock = threading.Lock()
        self._steering: list[str] = []
        self._stop_requested = threading.Event()
        self._worker_stop = threading.Event()
        self.busy = False
        self.pen_mode = False
        self.awake = CONFIG.start_awake
        self._paused = threading.Event()
        self._task_gen = 0
        self._plan_token = 0
        self._active_run_id = ""
        self._pending_mode_request: dict[str, Any] | None = None
        self._last_mode_required = ""
        self._last_task_request: dict[str, Any] | None = None
        self._last_task_outcome = ""
        self._last_task_error = ""
        self._last_permission_prompt: tuple[str, float] = ("", 0.0)
        self._confirm_flag = threading.Event()
        self._reject_flag = threading.Event()
        self._pending_auth: PendingAuth | None = None
        self.confirm_ttl = float(CONFIG.confirm_ttl)
        self._text_input_open = False
        self._partial_prev_intent: str | None = None
        self._partial_intent_count = 0
        self._early_action: dict[str, Any] | None = None
        self._last_early_ts = 0.0
        self.pending_sensitive: list[dict[str, Any]] | None = None
        self._pending_confirm_state: dict[str, Any] | None = None
        self.memory = MemoryStore()
        self.telemetry = Telemetry()
        self._frame_seq = 0
        self.stream = ScreenStream(
            lambda: capture_jpeg(strokes=self.ink_state.snapshot()),
            interval_s=CONFIG.stream_interval_ms / 1000.0,
            allow_fn=self._stream_allowed,
        )
        self.history: list[str] = []
        self.call_active = False
        self.call_started_at = 0.0
        self.call_chat_history: list[dict[str, str]] = []
        self._tts_proc: subprocess.Popen | None = None
        self._last_stop_ts = 0.0
        self._last_escape_ts = 0.0
        self._last_ai_ts = 0.0
        self._last_ai_said = ""
        self._last_mouse_pos: tuple[float, float] | None = None
        self._threads: list[threading.Thread] = []
        self._resources_closed = False
        self.on_permission_required: Any = None
        self.on_model_config_required: Any = None
        self._memory_epoch = 0
        self._voiceprint_epoch = 0

        self.audio = AudioEngine(
            on_partial=lambda t: self.event_q.put(("partial", t)),
            on_final=lambda tr: self.event_q.put(("final", tr)),
            on_state=lambda s: self.event_q.put(("audio_state", s)),
            start_awake=CONFIG.start_awake,
            on_barge_in=lambda: self.event_q.put(("barge_in", None)),
        )
        self.hotkeys = GlobalHotkeys(
            on_pen=lambda: self.event_q.put(("pen", None)),
            on_escape=lambda: self.event_q.put(("escape", None)),
            on_awake=lambda: self.event_q.put(("awake", None)),
            on_text=lambda: self.event_q.put(("text_input", None)),
            on_error=lambda e: self.event_q.put(("notice", f"热键监听异常：{e}")),
            pen_spec=CONFIG.hotkey_pen,
            sleep_spec=CONFIG.hotkey_sleep,
            text_spec=CONFIG.hotkey_text,
        )
        self.mouse_monitor = MouseTakeoverMonitor(
            on_move=lambda x, y: self.event_q.put(("mouse_move", (x, y))),
            on_key=lambda vk, ch: self.event_q.put(("user_key", (vk, ch))),
            on_click=lambda x, y: self.event_q.put(("mouse_click", (x, y))),
            on_error=lambda e: self.event_q.put(("notice", f"输入监听异常：{e}")),
        )

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self.audio.start()
        for target, name in ((self._event_loop, "dd-events"), (self._worker_loop, "dd-worker")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        # Start pynput listeners only after NSApplication finishes launching.
        # pynput's Carbon keyboard-layout query (TISGetInputSourceProperty) is
        # not thread-safe against AppKit's first-launch menu-bar setup; running
        # it concurrently can abort with SIGABRT when launched from Finder.
        QTimer.singleShot(300, self._start_input_listeners)
        self.bridge.stop_requested.connect(lambda: self.event_q.put(("escape", None)))
        self.bridge.confirm_requested.connect(lambda: self.event_q.put(("confirm_button", None)))
        self.bridge.cancel_requested.connect(lambda: self.event_q.put(("reject", None)))
        self.bridge.text_submitted.connect(lambda t: self.event_q.put(("text", t)))
        if hasattr(self.bridge, "text_input_visibility"):
            self.bridge.text_input_visibility.connect(
                lambda visible: self.event_q.put(("text_ui_visibility", bool(visible)))
            )
        if hasattr(self.bridge, "toggle_awake_requested"):
            self.bridge.toggle_awake_requested.connect(lambda: self.event_q.put(("awake", None)))
        if hasattr(self.bridge, "pause_toggle_requested"):
            self.bridge.pause_toggle_requested.connect(lambda: self.event_q.put(("pause_toggle", None)))
        if hasattr(self.bridge, "end_session_requested"):
            self.bridge.end_session_requested.connect(lambda: self.event_q.put(("end_session", None)))
        if hasattr(self.bridge, "settings_changed"):
            self.bridge.settings_changed.connect(lambda d: self.event_q.put(("settings", dict(d))))
        if hasattr(self.bridge, "hub_action"):
            self.bridge.hub_action.connect(self._on_hub_action)
        if hasattr(self.bridge, "memory_refresh_requested"):
            self.bridge.memory_refresh_requested.connect(lambda: self.event_q.put(("memory_ui_refresh", None)))
        if hasattr(self.bridge, "memory_delete_requested"):
            self.bridge.memory_delete_requested.connect(lambda event_id: self.event_q.put(("memory_delete", int(event_id))))
        if hasattr(self.bridge, "local_data_wipe_requested"):
            self.bridge.local_data_wipe_requested.connect(lambda: self.event_q.put(("wipe_local_data", None)))
        if hasattr(self.bridge, "toggle_pen_requested"):
            self.bridge.toggle_pen_requested.connect(lambda: self.event_q.put(("pen", None)))
        threading.Thread(target=self._startup_checks, name="dd-startup", daemon=True).start()

    def _on_hub_action(self, name: str) -> None:
        name = str(name or "")
        if name == "memory_search":
            self.bridge.request_text_input("查找记忆 ")
            return
        if name == "usage":
            self.event_q.put(("text", "用量"))
            return
        if name == "voice_reply_toggle":
            new = not bool(CONFIG.voice_reply)
            try:
                save_prefs({"voice_reply": new}, CONFIG.data_dir / "prefs.json")
            except Exception:
                pass
            self.event_q.put(("voice_reply", new))
            return
        if name in (
            "awake",
            "pen",
            "text_input",
            "escape",
            "memory_show",
            "memory_reset",
            "pause_toggle",
            "end_session",
            "diagnose",
            "help",
            "call_start",
            "call_hangup",
            "call_toggle",
            "call_mute_toggle",
            "allow_once",
            "retry_last",
        ):
            self.event_q.put((name, None))

    def _start_input_listeners(self) -> None:
        if self._worker_stop.is_set():
            return
        try:
            prepare_darwin_keyboard_context()
        except Exception:
            pass
        for name, fn in (("hotkeys", self.hotkeys.start), ("mouse", self.mouse_monitor.start)):
            try:
                fn()
            except Exception:
                log.exception("failed to start %s listener", name)

    def stop(self) -> None:
        self._worker_stop.set()
        self._stop_requested.set()
        self.executor.cancel()
        self.audio.stop()
        self.hotkeys.stop()
        self.mouse_monitor.stop()
        self._kill_tts()
        for t in list(self._threads):
            if t.is_alive() and t is not threading.current_thread():
                try:
                    t.join(timeout=0.3)
                except Exception:
                    pass
        if not self._resources_closed:
            self._resources_closed = True
            for obj in (self.client, self.memory, getattr(self.agent_runtime, "sessions", None)):
                if obj is None:
                    continue
                close = getattr(obj, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        pass

    def _startup_checks(self) -> None:
        # gateway health
        api_ready = False
        gateway_ready = False
        try:
            h = self.client.health()
            gateway_ready = True
            api_ready = bool(h.get("api_configured"))
            if not api_ready:
                self.bridge.show_callout(
                    {
                        "x": 520,
                        "y": 360,
                        "title": "DeepDive 需要配置模型",
                        "text": "第 1 步：在「设置 → 模型」选择服务、填写 API Base / API Key 并测试连接，保存后立即生效（Key 存 macOS Keychain）。",
                        "circle": False,
                        "duration_ms": 16000,
                    }
                )
                cb_model = self.on_model_config_required
                if callable(cb_model):
                    try:
                        cb_model()
                    except Exception:
                        log.exception("model config callback failed")
        except Exception as e:
            self.bridge.show_callout(
                {
                    "x": 520,
                    "y": 360,
                    "title": "DeepDive 网关未连接",
                    "text": f"无法访问 {CONFIG.gateway_url} ({type(e).__name__})。请先运行 scripts/start.sh 或 uvicorn deepdive.server.app:app。",
                    "circle": False,
                    "duration_ms": 16000,
                }
            )
        # model / permission hints. Permissions are requested on demand when
        # the user first enters View/Control (Chat needs none); do not nag on
        # startup or auto-open the system permission guide here.
        if not self.audio.engine.ready:
            self.bridge.set_status("缺少端侧语音模型：运行 scripts/download_models.py")
        ax_ok = False
        try:
            ax_ok = bool(is_trusted())
        except Exception:
            ax_ok = False
        if not ax_ok:
            log.warning("Accessibility permission not granted (will request when entering Control mode)")
        screen_ok = screen_capture_ok()
        if screen_ok is False:
            log.info("Screen Recording permission not granted (will request when entering View/Control mode)")
        if api_ready and gateway_ready and self._mark_first_run_welcome():
            self.bridge.show_callout(
                {
                    "x": 480,
                    "y": 300,
                    "title": f"DeepDive 已就绪 · v{__version__}",
                    "text": build_welcome_card()[:480],
                    "circle": False,
                    "duration_ms": 18000,
                }
            )

    def _mark_first_run_welcome(self) -> bool:
        """Return True exactly once per data dir (first successful startup)."""
        marker = CONFIG.data_dir / ".onboarded"
        try:
            if marker.exists():
                return False
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(f"v{__version__}\n", encoding="utf-8")
            return True
        except Exception:
            return False

    # -- executor callbacks ------------------------------------------------
    def _on_callout(self, data: dict[str, Any]) -> None:
        self.bridge.show_callout(data)

    def _on_annotate(self, data: dict[str, Any]) -> None:
        self.bridge.show_annotation(data)

    def _on_draw(self, data: dict[str, Any]) -> None:
        self.bridge.show_drawing(data)

    _ACTIVITY_FIELDS: dict[str, tuple[str, ...]] = {
        "run_started": ("profile",),
        "permission": ("tool", "effect", "confirmed"),
        "tool_started": ("tool",),
        "tool_finished": ("tool", "ok", "verified"),
        "subagent_started": ("role",),
        "subagent_finished": ("role", "outcome", "ok"),
        "subagent_timeout": ("role",),
        "verification": ("verified", "subagent_run_id"),
        "run_timeout": (),
        "run_cancelled": (),
        "run_finished": ("outcome",),
    }

    def _on_agent_event(self, run_id: str, event: dict[str, Any]) -> None:
        try:
            current = self.agent_runtime.sessions.events(run_id)
        except Exception:
            current = [event]
        safe: list[dict[str, Any]] = []
        for raw in current[-16:]:
            if not isinstance(raw, dict):
                continue
            typ = str(raw.get("type") or "")
            if typ not in self._ACTIVITY_FIELDS:
                continue
            item: dict[str, Any] = {"type": typ, "ts": raw.get("ts")}
            for key in self._ACTIVITY_FIELDS[typ]:
                if key in raw:
                    item[key] = raw[key]
            if typ == "run_finished":
                if raw.get("outcome") == "mode_blocked":
                    item["required_mode"] = self._last_mode_required or "control"
                if self._last_task_error:
                    item["error"] = self._last_task_error[:160]
            safe.append(item)
        self._last_agent_activity = safe
        notify = getattr(self.bridge, "notify_agent_activity", None)
        if callable(notify):
            try:
                notify(safe)
            except Exception:
                pass

    @staticmethod
    def _agent_batch_tool(actions: list[dict[str, Any]]) -> str:
        has_control = any(a.get("act") not in DISPLAY_ACTIONS for a in actions)
        return "desktop.execute_batch" if has_control else "overlay.render"

    def _terminate_agent_run(self, run_id: str, outcome: str, *, cancel: bool = True) -> None:
        if not run_id:
            return
        try:
            if cancel:
                self.agent_runtime.cancel_run(run_id)
            self.agent_runtime.finish_run(run_id, outcome, timeout_s=2.0)
        except Exception:
            pass
        if self._active_run_id == run_id:
            self._active_run_id = ""

    def _agent_execute_batch(
        self,
        state: dict[str, Any],
        actions: list[dict[str, Any]],
        sw: int,
        sh: int,
        *,
        confirmed: bool = False,
    ) -> list[dict[str, Any]]:
        run_id = str(state.get("agent_run_id") or "")
        tool_name = self._agent_batch_tool(actions)
        try:
            result = self.agent_runtime.call(
                run_id,
                tool_name,
                {"actions": actions, "w": sw, "h": sh},
                confirmed=confirmed,
            )
            if isinstance(result.data, list) and result.data:
                return list(result.data)
            error = result.error or "execution failed"
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:100]}"
        return [
            {"act": str(a.get("act") or "?"), "ok": False, "error": error[:140]}
            for a in actions
        ]

    def _telemetry_safe(self, event: dict[str, Any]) -> None:
        try:
            self.telemetry.record(event)
        except Exception:
            pass

    def _today_usage_stats(self) -> dict[str, Any]:
        try:
            fn = getattr(self.telemetry, "recent", None)
            events = list(fn(2000)) if callable(fn) else list(getattr(self.telemetry, "events", []) or [])
        except Exception:
            events = []
        now = time.time()
        lt = time.localtime(now)
        today0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        tasks = []
        for e in events:
            if not isinstance(e, dict) or e.get("event") != "task":
                continue
            try:
                if float(e.get("ts") or 0.0) >= today0:
                    tasks.append(e)
            except Exception:
                continue
        reqs = 0
        up_bytes = 0.0
        for e in tasks:
            try:
                reqs += int(e.get("requests") or 0)
                up_bytes += float(e.get("upload_bytes") or 0.0)
            except Exception:
                pass
        day_keys: list[tuple[int, int, int]] = []
        day_labels: list[str] = []
        for offset in range(6, -1, -1):
            dt = time.localtime(today0 - offset * 86400)
            day_keys.append((dt.tm_year, dt.tm_mon, dt.tm_mday))
            day_labels.append("今" if offset == 0 else str(dt.tm_mday))
        day_counts = {k: 0 for k in day_keys}
        day_uploads = {k: 0.0 for k in day_keys}
        day_latencies: dict[tuple[int, int, int], list[float]] = {k: [] for k in day_keys}
        outcomes = {"completed": 0, "unverified": 0, "failed": 0, "cancelled": 0, "other": 0}
        today_latencies: list[float] = []

        def outcome_bucket(value: Any) -> str:
            outcome = str(value or "")
            if outcome == "completed":
                return "completed"
            if outcome == "completed_unverified":
                return "unverified"
            if outcome in ("cancelled", "rejected"):
                return "cancelled"
            if outcome in (
                "action_failed", "verification_failed", "model_error", "capture_error",
                "rejected_invalid", "stale_observation", "max_steps",
            ):
                return "failed"
            return "other"

        for e in events:
            if not isinstance(e, dict):
                continue
            try:
                ts = float(e.get("ts") or 0.0)
                dt = time.localtime(ts)
                key = (dt.tm_year, dt.tm_mon, dt.tm_mday)
                if e.get("event") == "task":
                    if key in day_counts:
                        day_counts[key] += 1
                        day_uploads[key] += float(e.get("upload_bytes") or 0.0)
                    if ts >= today0:
                        outcomes[outcome_bucket(e.get("outcome"))] += 1
                elif e.get("event") == "step" and key in day_latencies:
                    raw_ms = e.get("gateway_ms") if e.get("gateway_ms") is not None else e.get("plan_ms")
                    if raw_ms is None:
                        continue
                    ms = float(raw_ms)
                    if ms >= 0:
                        day_latencies[key].append(ms)
                        if ts >= today0:
                            today_latencies.append(ms)
            except Exception:
                continue

        def pct(values: list[float], q: float) -> float:
            if not values:
                return 0.0
            vals = sorted(values)
            pos = (len(vals) - 1) * q
            lo = int(pos)
            hi = min(len(vals) - 1, lo + 1)
            return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)

        trend = [
            {
                "label": day_labels[i],
                "tasks": day_counts[day_keys[i]],
                "upload_bytes": day_uploads[day_keys[i]],
                "plan_ms": round(pct(day_latencies[day_keys[i]], 0.50), 1),
            }
            for i in range(7)
        ]
        return {
            "tasks": len(tasks),
            "requests": reqs,
            "upload_bytes": up_bytes,
            "trend": trend,
            "outcomes": outcomes,
            "plan_p50_ms": round(pct(today_latencies, 0.50), 1),
            "plan_p95_ms": round(pct(today_latencies, 0.95), 1),
        }

    def _emit_usage_stats(self) -> None:
        fn = getattr(self.bridge, "notify_usage_stats", None)
        if fn is None:
            return
        try:
            fn(self._today_usage_stats())
        except Exception:
            pass

    def _stream_allowed(self) -> bool:
        """Continuous stream must also skip private/password windows."""
        try:
            info = frontmost_app()
            app = str(info.get("app") or "")
            pid = int(info.get("pid", 0)) if info.get("pid") else 0
            title = frontmost_title(pid if pid > 0 else None) if app else ""
            return not is_private_window(app, title)
        except Exception:
            return False

    # -- event loop (audio / hotkey events) --------------------------------
    def _event_loop(self) -> None:
        while not self._worker_stop.is_set():
            try:
                kind, payload = self.event_q.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                if kind == "partial":
                    self._handle_partial(payload)
                elif kind == "final":
                    self._handle_final(payload)
                elif kind == "text":
                    self._handle_user_text(str(payload), None, "text")
                elif kind == "text_input":
                    self.bridge.request_text_input()
                elif kind == "text_ui_visibility":
                    self._text_input_open = bool(payload)
                elif kind == "mouse_move":
                    self._handle_mouse_move(payload)
                elif kind == "mouse_click":
                    self._handle_mouse_click(payload)
                elif kind == "user_key":
                    self._handle_user_key(payload)
                elif kind == "audio_state":
                    self._handle_audio_state(str(payload))
                elif kind == "pen":
                    self._handle_pen()
                elif kind == "escape":
                    self._handle_escape()
                elif kind == "awake":
                    self._handle_awake()
                elif kind == "confirm_button":
                    self._handle_confirm_button()
                elif kind == "reject":
                    self._reject_pending_confirm("已取消操作")
                elif kind == "notice":
                    self._handle_notice(str(payload))
                elif kind == "diagnose":
                    self._handle_diagnose()
                elif kind == "help":
                    self._handle_help()
                elif kind == "pause_toggle":
                    self._handle_pause_toggle()
                elif kind == "end_session":
                    self._handle_end_session()
                elif kind == "memory_show":
                    self._handle_user_text("查看记忆", None, "text")
                elif kind == "memory_reset":
                    self._handle_user_text("清除记忆", None, "text")
                elif kind == "memory_ui_refresh":
                    self._emit_memory_records()
                elif kind == "memory_delete":
                    self._delete_memory_event(int(payload))
                elif kind == "allow_once":
                    self._approve_pending_mode_request()
                elif kind == "retry_last":
                    self._retry_last_task()
                elif kind == "wipe_local_data":
                    self._wipe_local_data()
                elif kind == "voice_reply":
                    self._set_voice_reply(bool(payload))
                elif kind == "settings":
                    self._apply_runtime_settings(payload if isinstance(payload, dict) else {})
                elif kind == "call_start":
                    self._handle_call_start()
                elif kind == "call_hangup":
                    self._handle_call_hangup()
                elif kind == "call_toggle":
                    if self.call_active:
                        self._handle_call_hangup()
                    else:
                        self._handle_call_start()
                elif kind == "call_mute_toggle":
                    self._handle_call_mute_toggle()
                elif kind == "barge_in":
                    self._handle_barge_in()
            except Exception:
                log.exception("event handler error (%s)", kind)

    def _handle_help(self) -> None:
        pen = CONFIG.hotkey_pen
        sleep = CONFIG.hotkey_sleep
        text_key = CONFIG.hotkey_text
        card = (
            "模式：说「对话模式 / 看屏模式 / 操作模式」或点击 Hub 顶部分段选择；对话模式不截屏\n"
            f"圈选讲解：{pen} 画红圈 → 说话或 {text_key} 输入「讲解这个按钮」\n"
            "语音：说「停」打断 ·「不对…」纠偏 ·「然后…」排队；文字：文字键输入\n"
            f"会话：{sleep} 休眠/唤醒 · Esc 清除/停止 · 0.6 秒内双击 Esc 休眠\n"
            "命令：查看记忆 · 查找记忆 <关键词/昨天> · 清除记忆 · 用量 · 设置面板 · 重置声纹 · 自检 · 帮助\n"
            "安全：敏感操作先确认；执行中移动鼠标或点击可接管"
        )
        self.bridge.show_callout(
            {
                "x": 520,
                "y": 340,
                "title": f"DeepDive 使用帮助 · v{__version__}",
                "text": card[:500],
                "circle": False,
                "duration_ms": 16000,
            }
        )
        self.bridge.set_status("已显示使用帮助")

    def _handle_diagnose(self) -> None:
        lines: list[str] = [f"版本: DeepDive v{__version__}"]
        try:
            h = self.client.health(timeout=2.0)
            configured = "已配置 API" if h.get("api_configured") else "未配置 API"
            lines.append(f"模型网关: OK · {h.get('model', '?')} · {configured}")
        except Exception as e:
            lines.append(f"模型网关: 不可用（{type(e).__name__}）")
        try:
            ax_ok = bool(is_trusted())
        except Exception:
            ax_ok = False
        screen_ok = screen_capture_ok()
        screen_txt = "?" if screen_ok is None else ("✓" if screen_ok else "✗")
        lines.append(f"权限: 辅助功能 {'✓' if ax_ok else '✗'} · 屏幕录制 {screen_txt}")
        eng = getattr(self.audio, "engine", None)
        audio_ok = bool(getattr(eng, "ready", False))
        vp = getattr(eng, "voiceprint", None) if eng is not None else None
        if vp is not None:
            vp_txt = "已校准" if bool(getattr(vp, "is_calibrated", False)) else "学习中/未校准"
        else:
            vp_txt = "未加载"
        lines.append(f"端侧语音: 模型 {'✓' if audio_ok else '✗'} · 声纹 {vp_txt}")
        lines.append(f"会话: {'唤醒' if self.awake else '休眠'} · 语音回复 {'开' if CONFIG.voice_reply else '关'}")
        lines.append(f"待确认: {'是' if self._has_pending_confirm() else '否'} · 任务: {'执行中' if self.busy else '空闲'}")
        recent_fn = getattr(self.telemetry, "recent", None)
        if recent_fn is not None:
            try:
                evs = recent_fn(400)
                steps = [e for e in evs if isinstance(e, dict) and e.get("event") == "step"]
                if steps:
                    vals = sorted(float(e.get("plan_ms") or 0.0) for e in steps)
                    p50 = vals[len(vals) // 2]
                    lines.append(f"遥测: 最近 {len(steps)} 步 · 规划 p50 {p50:.0f}ms")
                else:
                    lines.append("遥测: 暂无步骤记录")
            except Exception:
                pass
        self.bridge.show_callout(
            {
                "x": 520,
                "y": 340,
                "title": "DeepDive 自检",
                "text": "\n".join(lines)[:400],
                "circle": False,
                "duration_ms": 14000,
            }
        )
        self.bridge.set_status("自检完成")

    def _handle_notice(self, msg: str) -> None:
        log.warning("notice: %s", msg)
        fn = getattr(self.bridge, "show_callout", None)
        if fn is not None:
            fn(
                {
                    "x": 520,
                    "y": 360,
                    "title": "DeepDive 输入监听异常",
                    "text": str(msg)[:200],
                    "circle": False,
                    "duration_ms": 12000,
                }
            )

    def _revert_early_action(self, early: dict[str, Any], reason: str) -> None:
        target = str(early.get("target") or "")
        prev = str(early.get("prev_app") or "")
        restored = False
        if prev and prev != target:
            fn = getattr(self.executor, "focus_window", None)
            if fn is not None:
                try:
                    restored = bool(fn(prev))
                except Exception:
                    restored = False
        lead_ms = round((time.monotonic() - float(early.get("ts", time.monotonic()))) * 1000.0, 1)
        self._telemetry_safe(
            {
                "event": "early_action",
                "phase": "reconcile",
                "outcome": "undone",
                "target": target,
                "reason": reason[:60],
                "restored_prev": restored,
                "lead_ms": lead_ms,
            }
        )
        self.bridge.set_status("已撤销提前动作")

    def _reconcile_early_action(self, final_text: str) -> str | None:
        early = self._early_action
        if early is None:
            return None
        self._early_action = None
        target = str(early.get("target") or "")
        squashed = _squash(final_text)
        target_aliases = _early_target_aliases(target)
        mentions_target = any(a and a in squashed for a in target_aliases)
        correction = any(c in squashed for c in EARLY_CORRECTION_CUES)
        final_intent = extract_quick_open_intent(final_text)
        continuation = any(squashed.startswith(p) for p in EARLY_CONTINUATION_PREFIXES)
        accepted = False
        reason = ""
        if correction:
            reason = "correction"
        elif final_intent is not None and final_intent != target:
            reason = "different_intent"
        elif mentions_target or continuation:
            accepted = True
        else:
            reason = "no_target_mention"
        if accepted:
            lead_ms = round((time.monotonic() - float(early.get("ts", time.monotonic()))) * 1000.0, 1)
            self._telemetry_safe(
                {
                    "event": "early_action",
                    "phase": "reconcile",
                    "outcome": "accepted",
                    "target": target,
                    "lead_ms": lead_ms,
                }
            )
            self.bridge.set_status(f"已提前打开 {target}")
            return target
        self._revert_early_action(early, reason)
        return None

    def _fire_early_open(self, target: str, partial_text: str, zone: str) -> None:
        # Defense in depth: early first-step is a control-mode convenience for
        # a calibrated owner, never allowed in chat/view/meeting/call contexts.
        in_call_app = False
        try:
            in_call_app = bool(detect_call_app())
        except Exception:
            in_call_app = True
        if (
            str(getattr(CONFIG, "interaction_mode", "chat")) != "control"
            or zone not in EARLY_ACTION_ZONES
            or self.call_active
            or in_call_app
        ):
            self._telemetry_safe(
                {
                    "event": "early_action",
                    "phase": "blocked",
                    "outcome": "blocked",
                    "action": "open_app",
                    "target": target,
                    "zone": zone,
                    "trigger": "stable_partial",
                }
            )
            return
        prev = ""
        try:
            prev = str(frontmost_app().get("app") or "")
        except Exception:
            prev = ""
        fn = getattr(self.executor, "open_app", None)
        ok = False
        if fn is not None:
            try:
                ok = bool(fn(target))
            except Exception:
                ok = False
        now = time.monotonic()
        self._last_early_ts = now
        self._telemetry_safe(
            {
                "event": "early_action",
                "phase": "fired",
                "outcome": "fired" if ok else "failed",
                "action": "open_app",
                "target": target,
                "ok": bool(ok),
                "zone": zone,
                "trigger": "stable_partial",
                "partial_chars": len(partial_text),
            }
        )
        if not ok:
            return
        self._early_action = {
            "target": target,
            "prev_app": prev,
            "ts": now,
            "partial": partial_text,
            "ok": True,
            "zone": zone,
        }
        self.bridge.show_toast(f"提前打开 {target}…", 2500)
        self.bridge.set_status(f"已提前打开 {target}")

    def _handle_partial(self, payload: Any) -> None:
        if isinstance(payload, str):
            text, zone = payload, "unknown"
        elif isinstance(payload, Transcript):
            text, zone = payload.text or "", payload.voiceprint_zone or "unknown"
        elif isinstance(payload, (tuple, list)) and payload:
            text = str(payload[0] or "")
            zone = str(payload[1]) if len(payload) > 1 else "unknown"
        else:
            text, zone = str(payload or ""), "unknown"
        text = text.strip()
        if self.busy and is_stop_text(text):
            self._request_stop("语音打断")
            return
        if not text:
            return
        if self._early_action is not None and self._has_pending_confirm():
            early = self._early_action
            self._early_action = None
            self._revert_early_action(early, "pending_confirm")
        if self.busy or self._has_pending_confirm() or not self.awake or self.pen_mode or self._text_input_open:
            self._partial_prev_intent = None
            self._partial_intent_count = 0
            if not self.busy and not self._has_pending_confirm():
                self.bridge.set_status(f"正在听：{text[-18:]}")
            return
        self.bridge.set_status(f"正在听：{text[-18:]}")
        # Stable low-risk early first step: only in explicit control mode, a
        # calibrated owner in no meeting/call app, saying a clear leading
        # "打开 X" clause twice in a row.
        in_call_app = False
        try:
            in_call_app = bool(detect_call_app())
        except Exception:
            in_call_app = True
        if (
            str(getattr(CONFIG, "interaction_mode", "chat")) != "control"
            or zone not in EARLY_ACTION_ZONES
            or self.call_active
            or in_call_app
        ):
            self._partial_prev_intent = None
            self._partial_intent_count = 0
            return
        intent = extract_quick_open_intent(text)
        if intent is None:
            self._partial_prev_intent = None
            self._partial_intent_count = 0
            return
        if intent == self._partial_prev_intent:
            self._partial_intent_count += 1
        else:
            self._partial_prev_intent = intent
            self._partial_intent_count = 1
        if (
            self._partial_intent_count >= 2
            and zone in EARLY_ACTION_ZONES
            and (time.monotonic() - self._last_early_ts) >= 2.0
        ):
            if self._early_action is not None:
                if self._early_action.get("target") == intent:
                    return
                early = self._early_action
                self._early_action = None
                self._revert_early_action(early, "new_intent")
            self._fire_early_open(intent, text, zone)

    def _build_addressee_meta(self, text: str, zone: str) -> dict[str, Any]:
        age = (time.monotonic() - self._last_ai_ts) if self._last_ai_ts else 999.0
        recent = age < 15.0
        in_call = detect_call_app()
        if zone == "text":
            hint = "force"
        elif in_call and not recent and not looks_like_command(text):
            hint = "uncertain"
        else:
            hint = "force"
        return {
            "voiceprint_zone": zone,
            "recent_turn": recent,
            "in_call_app": in_call,
            "last_ai_age_s": round(min(age, 999.0), 1),
            "last_ai_said": self._last_ai_said[-60:],
            "addressee_hint": hint,
        }

    def _has_pending_confirm(self) -> bool:
        return (
            self.pending_sensitive is not None
            or self._pending_confirm_state is not None
            or self._pending_auth is not None
        )

    def _clear_pending_confirm(self, invalidate: bool = True, run_outcome: str = "cancelled") -> None:
        pstate = self._pending_confirm_state
        run_id = str((pstate or {}).get("agent_run_id") or "")
        if run_id:
            self._terminate_agent_run(run_id, run_outcome)
        self.pending_sensitive = None
        self._pending_confirm_state = None
        self._pending_auth = None
        self._confirm_flag.clear()
        self._reject_flag.clear()
        fn = getattr(self.bridge, "set_confirm_pending", None)
        if fn is not None:
            try:
                fn(False)
            except Exception:
                pass
        clear_confirm = getattr(self.bridge, "clear_confirm", None)
        if clear_confirm is not None:
            try:
                clear_confirm()
            except Exception:
                pass
        if invalidate:
            self._plan_token += 1
            self._task_gen += 1

    def _handle_confirm_button(self) -> None:
        if self._has_pending_confirm():
            self._confirm_flag.set()
            self.bridge.set_status("正在复核确认…")
        else:
            self.bridge.set_status("没有待确认的操作")

    def _reject_pending_confirm(self, status: str = "已取消操作") -> None:
        if not self._has_pending_confirm():
            return
        pstate = self._pending_confirm_state
        auth = self._pending_auth
        if auth is not None:
            self._telemetry_safe(
                {
                    "event": "task",
                    "task_id": auth.task_gen,
                    "outcome": "rejected",
                    "steps_executed": int((pstate or {}).get("steps_executed", 0)),
                    "error": status[:60],
                }
            )
        self._clear_pending_confirm(invalidate=True, run_outcome="rejected")
        clear_confirm = getattr(self.bridge, "clear_confirm", None)
        if clear_confirm is None:
            self.bridge.clear_annotations()
        self.bridge.set_status(status)

    def _handle_final(self, tr: Transcript) -> None:
        during_tts = bool(getattr(tr, "during_tts", False))
        if during_tts and not tr.voiceprint_pass:
            return  # TTS echo / third-party speech while reading aloud
        if not tr.voiceprint_pass:
            if self._early_action is not None:
                early = self._early_action
                self._early_action = None
                self._revert_early_action(early, "voiceprint_failed")
            self.bridge.set_status("声纹不匹配，已忽略")
            return
        if during_tts:
            if tr.voiceprint_zone not in ("owner", "disabled", "learning"):
                return
            self._kill_tts()  # voice barge-in accepted: stop the reply immediately
        # Late voice finals after sleep must be discarded (typed input stays allowed).
        audio_awake = bool(getattr(self.audio, "awake", self.awake))
        if not self.awake or not audio_awake:
            return
        text = (tr.text or "").strip()
        if not text:
            return
        early_opened = self._reconcile_early_action(text) if self._early_action is not None else None
        self._handle_user_text(
            text,
            tr.embedding,
            tr.voiceprint_zone,
            [early_opened] if early_opened else None,
        )

    def _handle_user_text(
        self,
        text: str,
        emb: Any = None,
        zone: str = "text",
        early_opened: list[str] | None = None,
    ) -> None:
        text = (text or "").strip()
        if not text:
            return
        # Stop / reject has highest priority and must run BEFORE probing windows/AX.
        if is_stop_text(text):
            if self._early_action is not None:
                early = self._early_action
                self._early_action = None
                self._revert_early_action(early, "stop")
            if self.busy or self._has_pending_confirm():
                self._request_stop("语音停止" if zone != "text" else "文字停止")
            elif self.call_active and self._tts_running():
                self._kill_tts()
                self.bridge.set_status("语音通话中 · 已打断，请继续说")
            return
        if is_clear_command(text):
            if self._early_action is not None:
                early = self._early_action
                self._early_action = None
                self._revert_early_action(early, "clear")
            if self._has_pending_confirm():
                self._reject_pending_confirm("已清除")
                return
            self.bridge.clear_annotations()
            self.bridge.set_status("已清除标注")
            return
        if is_memory_reset_command(text):
            if self._early_action is not None:
                early = self._early_action
                self._early_action = None
                self._revert_early_action(early, "memory_reset")
            if self._has_pending_confirm():
                self._reject_pending_confirm("已清除记忆与上下文")
            self._memory_epoch += 1
            try:
                self.memory.clear()
            except Exception:
                pass
            self.history.clear()
            self.call_chat_history.clear()
            self._last_ai_ts = 0.0
            self._last_ai_said = ""
            self._last_mouse_pos = None
            self.bridge.clear_annotations()
            self._emit_memory_records()
            self.bridge.set_status("已清除记忆与上下文")
            show_toast = getattr(self.bridge, "show_toast", None)
            if show_toast is not None:
                try:
                    show_toast("已清除记忆与上下文", 3000)
                except Exception:
                    pass
            return
        if is_memory_show_command(text):
            recent = self.memory.recent(limit=5, max_age_s=86400.0) if CONFIG.memory_enabled else []
            card = "\n".join(recent) if recent else "暂无近期记忆"
            self.bridge.show_callout(
                {
                    "x": 500,
                    "y": 360,
                    "title": "近期记忆",
                    "text": card[:400],
                    "circle": False,
                    "duration_ms": 12000,
                }
            )
            self.bridge.set_status("已显示近期记忆")
            return
        mem_query = parse_memory_search_command(text)
        if mem_query is not None:
            results: list[str] = []
            if CONFIG.memory_enabled:
                search_fn = getattr(self.memory, "search", None)
                if search_fn is not None:
                    try:
                        results = list(
                            search_fn(
                                mem_query["query"],
                                limit=8,
                                since=mem_query["since"],
                                until=mem_query["until"],
                            )
                        )
                    except Exception:
                        results = []
            keyword = str(mem_query.get("query") or "")
            title = f"记忆搜索：{keyword}" if keyword else "记忆搜索"
            card = "\n".join(results) if results else "没有找到匹配的记忆"
            self.bridge.show_callout(
                {
                    "x": 480,
                    "y": 320,
                    "title": title[:40],
                    "text": card[:480],
                    "circle": False,
                    "duration_ms": 14000,
                }
            )
            self.bridge.set_status(f"找到 {len(results)} 条记忆" if results else "没有找到匹配的记忆")
            return
        if is_usage_command(text):
            events: list[Any] = []
            recent_fn = getattr(self.telemetry, "recent", None)
            if recent_fn is not None:
                try:
                    events = list(recent_fn(2000))
                except Exception:
                    events = []
            if not events:
                raw_events = getattr(self.telemetry, "events", None)
                if isinstance(raw_events, list):
                    events = list(raw_events)
            now = time.time()
            lt = time.localtime(now)
            today0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
            card = build_usage_card(events, today0)
            self.bridge.show_callout(
                {
                    "x": 480,
                    "y": 320,
                    "title": "今日用量",
                    "text": card[:400],
                    "circle": False,
                    "duration_ms": 14000,
                }
            )
            self.bridge.set_status("已显示今日用量")
            return
        if is_settings_command(text):
            fn = getattr(self.bridge, "request_settings", None)
            if fn is not None:
                try:
                    fn()
                except Exception:
                    pass
            self.bridge.set_status("已打开设置面板")
            return
        if is_diagnose_command(text):
            self._handle_diagnose()
            return
        if is_help_command(text):
            self._handle_help()
            return
        if is_voiceprint_reset_command(text):
            if self._early_action is not None:
                early = self._early_action
                self._early_action = None
                self._revert_early_action(early, "voiceprint_reset")
            self._voiceprint_epoch += 1
            fn = getattr(self.audio, "clear_owner_profile", None)
            ok = False
            if fn is not None:
                try:
                    ok = bool(fn())
                except Exception:
                    ok = False
            self.bridge.clear_annotations()
            msg = "已重置声纹，之后两条真实指令会重新校准" if ok else "声纹重置失败"
            self.bridge.set_status(msg)
            show_toast = getattr(self.bridge, "show_toast", None)
            if show_toast is not None:
                try:
                    show_toast(msg, 3000)
                except Exception:
                    pass
            return
        grant = parse_oneshot_permission_command(text)
        if grant is not None:
            self._approve_pending_mode_request(grant)
            return
        mode_cmd = parse_mode_command(text)
        if mode_cmd is not None:
            self._set_interaction_mode(mode_cmd)
            return
        vr = voice_reply_command(text)
        if vr is not None:
            self._set_voice_reply(vr)
            return
        if is_sleep_command(text):
            if self.awake:
                self._handle_awake()
            else:
                self.bridge.set_status("DeepDive 已休眠 (⌥S 唤醒)")
            return
        if is_wake_command(text):
            if not self.awake:
                self._early_action = None
                self.audio.set_awake(True)
                self.awake = True
                self.bridge.set_status("DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)")
            return
        if self._early_action is not None and zone == "text":
            maybe = self._reconcile_early_action(text)
            if maybe:
                early_opened = [maybe]
        # While awaiting authorization the ordinary queue is frozen.
        if self._has_pending_confirm():
            if is_reject_text(text):
                self._reject_pending_confirm("已取消操作")
                return
            if is_strict_confirm(text, zone):
                self._confirm_flag.set()
                self.bridge.set_status("正在复核确认…")
                return
            if zone in ("disabled", "unavailable", "learning", "uncalibrated", "uncertain", "short"):
                self.bridge.set_status("当前语音无法安全验证身份，请点击「确认执行」；Esc /「取消」拒绝")
            else:
                self.bridge.set_status("等待确认：请点击「确认执行」或说「确认」，Esc / 「取消」拒绝")
            return
        meta = self._build_addressee_meta(text, zone)
        if self.pen_mode:
            # Drawing/circling is an explicit, one-task request to look at the
            # screen even when the persisted default is chat-only.
            meta["force_view"] = True
        if early_opened:
            meta["early_opened"] = list(early_opened)
        # Voiceprint self-calibration is deferred until the planner verifies this
        # utterance was actually addressed to us (never learn from overheard talk).
        if emb is not None:
            meta["_emb"] = emb
        if self.busy:
            if is_steer_text(text):
                with self._steering_lock:
                    self._steering.append(text)
                    # Invalidate the in-flight revision so its late response is discarded.
                    self._plan_token += 1
                self.executor.abort_event.set()
                self.bridge.set_status(f"收到纠偏：{text[:16]}")
                return
            # queue the next task while the current one finishes (full-duplex)
            self.task_q.put(("task", text, emb, meta))
            self.bridge.set_status(f"已排队：{text[:18]}")
            return
        # idle: L2 fast filter for short conversational filler outside the 15s window
        if zone != "text" and is_filler_text(text) and not meta.get("recent_turn"):
            self.bridge.set_status("忽略闲聊")
            return
        self.task_q.put(("task", text, emb, meta))
        self.bridge.set_status(f"收到：{text[:20]}")

    def _handle_mouse_move(self, pos: Any) -> None:
        try:
            x, y = float(pos[0]), float(pos[1])
        except Exception:
            return
        last = self._last_mouse_pos
        self._last_mouse_pos = (x, y)
        if not self.busy or self.pen_mode or last is None:
            return
        synth = getattr(self.executor, "is_synthetic_mouse", None)
        if synth is not None and synth(x, y):
            return
        if abs(x - last[0]) + abs(y - last[1]) >= 4.0:
            self._request_stop("用户接管鼠标")
            self.bridge.set_status("已交还控制权")

    def _handle_mouse_click(self, pos: Any) -> None:
        try:
            x, y = float(pos[0]), float(pos[1])
        except Exception:
            return
        if not self.busy or self.pen_mode:
            return
        synth = getattr(self.executor, "is_synthetic_mouse", None)
        if synth is not None and synth(x, y):
            return
        self._request_stop("用户接管鼠标点击")
        self.bridge.set_status("已交还控制权")

    def _handle_user_key(self, payload: Any) -> None:
        if not self.busy or self.pen_mode or self._text_input_open:
            return
        try:
            vk, ch = payload
        except Exception:
            vk, ch = None, ""
        synth = getattr(self.executor, "is_synthetic_key", None)
        if synth is not None and synth(vk, ch):
            return
        self._request_stop("用户接管键盘输入")
        self.bridge.set_status("已交还控制权")

    def _handle_audio_state(self, state: str) -> None:
        if state.startswith("audio-error"):
            self.bridge.set_status(state[:40])
            return
        if self.call_active and not (self.busy or self._has_pending_confirm()):
            if state == "speech":
                self.bridge.set_status("语音通话中 · 正在听你说话…")
            elif state == "listening":
                self.bridge.set_status(self._call_idle_status())
            elif state == "sleeping":
                self.bridge.set_status("通话已静音 · 点击取消静音")
            return
        if self.busy or self._has_pending_confirm():
            return
        if state == "speech":
            self.bridge.set_status("DeepDive 正在听…")
        elif state == "listening":
            self.bridge.set_status("DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)")
        elif state == "sleeping":
            self.bridge.set_status("DeepDive 已休眠 (⌥S 唤醒)")

    def _request_permissions_for_mode(self, mode: str) -> bool:
        """Just-in-time permission guidance when entering View/Control.

        Chat never reaches this method, so a user who only chats is never
        asked for Screen Recording or Accessibility.
        """
        mode_key = str(mode or "chat")
        if mode_key not in ("view", "control"):
            return True
        try:
            snap = permissions.snapshot()
        except Exception:
            snap = {}
        required = ["screen"] + (["accessibility"] if mode_key == "control" else [])
        missing = [key for key in required if snap.get(key) != "granted"]
        if not missing:
            return True
        now = time.monotonic()
        last_mode, last_ts = self._last_permission_prompt
        if last_mode == mode_key and (now - last_ts) < 2.0:
            return False
        self._last_permission_prompt = (mode_key, now)
        names = {"screen": "屏幕录制", "accessibility": "辅助功能"}
        missing_text = "、".join(names[k] for k in missing)
        label = "看屏" if mode_key == "view" else "操作"
        cb = self.on_permission_required
        if callable(cb):
            try:
                cb()
            except Exception:
                log.exception("permission guide callback failed")
        else:
            self.bridge.show_callout(
                {
                    "x": 500,
                    "y": 300,
                    "title": f"「{label}」模式按需授权",
                    "text": f"该模式需要：{missing_text}。请在系统设置 → 隐私与安全性中授权 DeepDive 后重试；只使用「对话」模式无需这些权限。",
                    "circle": False,
                    "duration_ms": 12000,
                }
            )
        return False

    def _handle_pen(self) -> None:
        # Pen mode must NOT open the microphone by itself (text input still works while asleep).
        self.pen_mode = not self.pen_mode
        self.bridge.set_pen_mode(self.pen_mode)
        if self.pen_mode:
            self._request_permissions_for_mode("view")
            if not self.awake:
                self.bridge.set_status("圈选模式（麦克风仍休眠；按唤醒键后可用语音提问）")
            else:
                self.bridge.set_status("圈选模式：按住拖动画红圈 · 说完问题或按文字输入键")
        elif not self.busy:
            self.bridge.set_status(
                "DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)" if self.awake else "DeepDive 已休眠 (⌥S 唤醒)"
            )

    def _handle_escape(self) -> None:
        now = time.monotonic()
        double_escape = (now - self._last_escape_ts) < 0.6
        self._last_escape_ts = now
        if self.pen_mode:
            self.pen_mode = False
            self.bridge.set_pen_mode(False)
        self._kill_tts()
        if self.call_active:
            if double_escape:
                self._handle_call_hangup()
                return
            if self.busy or self._has_pending_confirm():
                self._request_stop("Esc")
            self.bridge.set_status("语音通话中 · 已打断，请继续说")
            return
        if self.busy or self._has_pending_confirm():
            self._request_stop("Esc")
        else:
            self.bridge.clear_annotations()
            with self._steering_lock:
                self._steering.clear()
            try:
                while True:
                    self.task_q.get_nowait()
            except queue.Empty:
                pass
            self.bridge.set_status("DeepDive 聆听中" if self.awake else "DeepDive 已休眠")
        if double_escape:
            # Skydive-style: double Esc exits the session (sleep + hide UI).
            self._clear_pending_confirm(invalidate=True)
            if self.busy:
                self._request_stop("Esc 退出会话")
            self.audio.set_awake(False)
            self.awake = False
            self._deactivate_call()
            self.bridge.set_status("DeepDive 已休眠 (⌥S 唤醒)")

    def _tts_running(self) -> bool:
        proc = self._tts_proc
        return proc is not None and proc.poll() is None

    def _call_idle_status(self) -> str:
        if not self.call_active:
            return "DeepDive 聆听中" if self.awake else "DeepDive 已休眠 (⌥S 唤醒)"
        if self._tts_running():
            return "语音通话中 · DeepDive 说话中…"
        if not self.awake:
            return "通话已静音 · 点击取消静音"
        return "语音通话中 · 在听你说话"

    def _set_call_sub_status(self, text: str) -> None:
        if self.call_active:
            self.bridge.set_status(f"语音通话中 · {text}" if not text.startswith("语音通话中") else text)

    def _notify_call_transcript(self, role: str, text: str) -> None:
        fn = getattr(self.bridge, "notify_call_transcript", None)
        if fn is not None:
            try:
                fn(role, text)
            except Exception:
                pass

    def _emit_call_state(self) -> None:
        fn = getattr(self.bridge, "notify_call_state", None)
        if fn is None:
            return
        try:
            fn(
                {
                    "active": bool(self.call_active),
                    "muted": not bool(self.awake),
                    "started_at": float(self.call_started_at or 0.0),
                }
            )
        except Exception:
            pass

    def _deactivate_call(self) -> None:
        if not self.call_active:
            return
        self.call_active = False
        self.call_started_at = 0.0
        self._emit_call_state()

    def _handle_call_start(self) -> None:
        if self.call_active:
            self._emit_call_state()
            return
        if self.busy or self._has_pending_confirm():
            self._request_stop("开始语音通话")
        self.call_active = True
        self.call_started_at = time.time()
        self.call_chat_history.clear()
        if self.pen_mode:
            self.pen_mode = False
            self.bridge.set_pen_mode(False)
        self._clear_pending_confirm(invalidate=False)
        self.audio.set_awake(True)
        self.awake = True
        self._emit_call_state()
        self.bridge.set_status("语音通话中 · 在听你说话")
        show_toast = getattr(self.bridge, "show_toast", None)
        if show_toast is not None:
            try:
                show_toast("语音通话已接通 · 直接说话或输入", 2600)
            except Exception:
                pass

    def _handle_call_hangup(self) -> None:
        if not self.call_active:
            return
        if self._early_action is not None:
            early = self._early_action
            self._early_action = None
            self._revert_early_action(early, "call_hangup")
        self._clear_pending_confirm(invalidate=True)
        self._set_paused(False)
        # Always invalidate in-flight/queued call work, even when idle (a message
        # may be queued but not yet picked up by the worker thread).
        self._request_stop("挂断通话")
        self._kill_tts()
        self.call_active = False
        self.call_started_at = 0.0
        self.audio.set_awake(False)
        self.awake = False
        self._emit_call_state()
        self.bridge.set_status("通话已结束 · DeepDive 已休眠 (⌥S 唤醒)")

    def _handle_call_mute_toggle(self) -> None:
        if not self.call_active:
            return
        if self.awake:
            self.audio.set_awake(False)
            self.awake = False
            self.bridge.set_status("通话已静音 · 点击取消静音")
        else:
            self.audio.set_awake(True)
            self.awake = True
            self.bridge.set_status(self._call_idle_status())
        self._emit_call_state()

    def _handle_barge_in(self) -> None:
        self._kill_tts()
        if self.call_active:
            self.bridge.set_status("语音通话中 · 正在听你说话…")

    def _handle_awake(self) -> None:
        self._kill_tts()
        was_call = self.call_active
        awake = self.audio.toggle_awake()
        self.awake = awake
        if self.call_active:
            if not awake:
                self.call_active = False
                self.call_started_at = 0.0
                self._emit_call_state()
            else:
                self._emit_call_state()
        if not awake:
            # Ending the session also stops any in-flight task and clears queues.
            self._clear_pending_confirm(invalidate=True)
            if self.busy:
                self._request_stop("休眠")
            else:
                with self._steering_lock:
                    self._steering.clear()
                try:
                    while True:
                        self.task_q.get_nowait()
                except queue.Empty:
                    pass
                self.bridge.clear_annotations()
            self.bridge.set_status("通话已结束 · DeepDive 已休眠 (⌥S 唤醒)" if was_call else "DeepDive 已休眠 (⌥S 唤醒)")
            return
        if self.call_active:
            self._emit_call_state()
            self.bridge.set_status(self._call_idle_status())
            return
        self.bridge.set_status("DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)")

    def _wait_if_paused(self, gen: int, token: int) -> bool:
        if not self._paused.is_set():
            return True
        self.bridge.set_status("已暂停 · 点击继续或按 Esc")
        while self._paused.is_set():
            if self._stop_requested.is_set() or gen != self._task_gen:
                return False
            time.sleep(0.05)
        self.bridge.set_status("已继续执行")
        return True

    def _set_paused(self, paused: bool) -> None:
        if paused:
            self._paused.set()
        else:
            self._paused.clear()
        notify = getattr(self.bridge, "notify_paused", None)
        if notify is not None:
            try:
                notify(bool(paused))
            except Exception:
                pass

    def _handle_pause_toggle(self) -> None:
        if not self.busy:
            self.bridge.set_status("当前没有运行中的任务")
            return
        if self._paused.is_set():
            self._set_paused(False)
            self.bridge.set_status("已继续执行")
        else:
            self._set_paused(True)
            self.bridge.set_status("已暂停 · 点击继续或按 Esc")

    def _handle_end_session(self) -> None:
        if self._early_action is not None:
            early = self._early_action
            self._early_action = None
            self._revert_early_action(early, "end_session")
        self._clear_pending_confirm(invalidate=True)
        self._set_paused(False)
        if self.busy:
            self._request_stop("结束会话")
        self._kill_tts()
        self.audio.set_awake(False)
        self.awake = False
        self._deactivate_call()
        self.bridge.clear_annotations()
        self.bridge.set_status("DeepDive 已休眠 (⌥S 唤醒)")

    def _request_stop(self, reason: str = "") -> None:
        self._set_paused(False)
        self._last_stop_ts = time.monotonic()
        self._stop_requested.set()
        # A stop invalidates everything in flight: task revision and plan revision.
        self._plan_token += 1
        self._task_gen += 1
        self.executor.cancel()
        self._kill_tts()
        with self._steering_lock:
            self._steering.clear()
        try:
            while True:
                self.task_q.get_nowait()
        except queue.Empty:
            pass
        if self._active_run_id:
            try:
                self.agent_runtime.cancel_run(self._active_run_id)
            except Exception:
                pass
        self._clear_pending_confirm(invalidate=False, run_outcome="cancelled")
        self.bridge.clear_annotations()
        self.bridge.set_status("已停止")
        if reason:
            log.info("stop requested: %s", reason)

    # -- worker ------------------------------------------------------------
    def _begin_busy(self) -> None:
        self.busy = True
        self._stop_requested.clear()
        self.executor.reset_abort()
        self.bridge.set_busy(True)

    def _finish_busy(self) -> None:
        self.busy = False
        self._set_paused(False)
        try:
            self.stream.stop()
        except Exception:
            pass
        self._stop_requested.clear()
        self.bridge.set_busy(False)
        self.executor.release_all()
        self.executor.reset_abort()
        with self._steering_lock:
            self._steering.clear()
        awaiting_confirm = self._has_pending_confirm()
        if not awaiting_confirm:
            # Feedback lifecycle: clear only the red-pen input. Callouts, drawings,
            # toasts and error cards stay visible until their own expiry (Esc clears all).
            clear_ink = getattr(self.bridge, "clear_ink", None)
            if clear_ink is not None:
                try:
                    clear_ink()
                except Exception:
                    self.ink_state.clear()
            else:
                self.ink_state.clear()
        if not self._worker_stop.is_set():
            if awaiting_confirm:
                self.bridge.set_status("等待确认：点击「确认执行」或说「确认」，Esc / 「取消」拒绝")
            elif self.call_active:
                self.bridge.set_status(self._call_idle_status())
            else:
                self.bridge.set_status("DeepDive 聆听中" if self.awake else "DeepDive 已休眠")

    def _show_task_error(self, e: Exception) -> None:
        log.exception("task failed")
        self.bridge.show_callout(
            {
                "x": 520,
                "y": 380,
                "title": "DeepDive 出错了",
                "text": f"{type(e).__name__}: {str(e)[:120]}",
                "circle": False,
                "duration_ms": 10000,
            }
        )
        self.bridge.set_status("出错了")

    def _worker_loop(self) -> None:
        while not self._worker_stop.is_set():
            # While authorization is pending, freeze the ordinary task queue.
            if self._has_pending_confirm():
                auth = self._pending_auth
                if auth is not None and time.monotonic() > auth.expires:
                    self._reject_pending_confirm("确认已过期，已取消")
                    continue
                if self._reject_flag.is_set():
                    self._reject_flag.clear()
                    self._reject_pending_confirm("已取消操作")
                    continue
                if self._confirm_flag.is_set():
                    self._confirm_flag.clear()
                    self._begin_busy()
                    try:
                        self._execute_confirmed()
                    except Exception as e:
                        if self._active_run_id:
                            self._terminate_agent_run(self._active_run_id, "error")
                        self._show_task_error(e)
                    finally:
                        self._finish_busy()
                    continue
                time.sleep(0.02)
                continue

            try:
                item = self.task_q.get(timeout=0.05)
            except queue.Empty:
                continue
            kind, text, emb, meta = item
            self._begin_busy()
            try:
                if kind == "confirm":
                    self._execute_confirmed()
                else:
                    self._run_task(text, meta or {})
            except Exception as e:
                if self._active_run_id:
                    self._terminate_agent_run(self._active_run_id, "error")
                self._show_task_error(e)
            finally:
                self._finish_busy()

    def _maybe_learn_voiceprint(self, state: dict[str, Any]) -> None:
        """Update owner voiceprint only after a verified, addressed interaction."""
        emb = state.get("voice_emb")
        if emb is None:
            return
        if int(state.get("voiceprint_epoch", self._voiceprint_epoch)) != self._voiceprint_epoch:
            state["voice_emb"] = None
            return  # a voiceprint reset happened while this task was in flight
        zone = str(state.get("voiceprint_zone") or "")
        if zone not in ("owner", "learning"):
            return
        if state.get("in_call_app"):
            return
        proc = self._tts_proc
        if proc is not None and proc.poll() is None:
            return  # never learn from our own read-aloud
        vp = getattr(getattr(self.audio, "engine", None), "voiceprint", None)
        was_calibrated = bool(getattr(vp, "is_calibrated", False)) if vp is not None else False
        try:
            self.audio.confirm_owner(emb)
        except Exception:
            pass
        state["voice_emb"] = None
        now_calibrated = bool(getattr(vp, "is_calibrated", False)) if vp is not None else False
        if not was_calibrated and now_calibrated:
            self._telemetry_safe({"event": "voiceprint", "outcome": "calibrated"})
            show_toast = getattr(self.bridge, "show_toast", None)
            if show_toast is not None:
                try:
                    show_toast("主人声纹已自动校准", 3000)
                except Exception:
                    pass

    def _commit_history(self, state: dict[str, Any]) -> None:
        if int(state.get("memory_epoch", self._memory_epoch)) != self._memory_epoch:
            return  # context was reset while this task was in flight
        self.history = state["hist"][-8:]

    def _record_memory(self, state: dict[str, Any], gen: int | None = None, token: int | None = None) -> None:
        if not CONFIG.memory_enabled or not state.get("addressed_once") or self.memory is None:
            return
        if int(state.get("memory_epoch", self._memory_epoch)) != self._memory_epoch:
            return  # memory was cleared while this task was in flight
        # Never persist a stale/cancelled task as completed.
        if self._stop_requested.is_set():
            return
        if gen is not None and gen != self._task_gen:
            return
        if token is not None and token != self._plan_token:
            return
        try:
            outcome = str(state.get("outcome") or "")
            if outcome == "cancelled":
                return
            if state.get("redact_memory"):
                self.memory.add_event(
                    user_text="[敏感任务已脱敏]",
                    app=str(state.get("last_app", "")),
                    window="",
                    summary=f"[{outcome}] 敏感任务已脱敏，不保存原文",
                    actions="敏感操作已脱敏",
                )
                return
            hist = state.get("hist") or []
            actions_txt = " | ".join(hist[-4:])
            summary = state.get("last_summary") or (hist[-1] if hist else "")
            if outcome and outcome != "completed":
                summary = f"[{outcome}] {summary}"
            self.memory.add_event(
                user_text=str(state.get("text", "")),
                app=str(state.get("last_app", "")),
                window=str(state.get("last_title", "")),
                summary=str(summary)[:300],
                actions=actions_txt,
                thumbnail=state.get("memory_thumbnail") if CONFIG.memory_thumbnails else None,
            )
        except Exception:
            pass

    def _emit_memory_records(self) -> None:
        notify = getattr(self.bridge, "notify_memory_records", None)
        if notify is None:
            return
        try:
            list_fn = getattr(self.memory, "list_events", None)
            records = list(list_fn(limit=30)) if callable(list_fn) else []
        except Exception:
            records = []
        try:
            notify(records)
        except Exception:
            pass

    def _wipe_local_data(self) -> None:
        """Delete local memory, thumbnails, telemetry and voiceprint.

        Model provider metadata and Keychain credentials are intentionally kept.
        """
        if self._has_pending_confirm():
            self._reject_pending_confirm("已清除本地隐私数据")
        self._pending_mode_request = None
        self._memory_epoch += 1
        self._voiceprint_epoch += 1
        try:
            self.memory.clear()
        except Exception:
            pass
        clear_vp = getattr(self.audio, "clear_owner_profile", None)
        if callable(clear_vp):
            try:
                clear_vp()
            except Exception:
                pass
        clear_tel = getattr(self.telemetry, "clear", None)
        if callable(clear_tel):
            try:
                clear_tel()
            except Exception:
                pass
        clear_sessions = getattr(getattr(self.agent_runtime, "sessions", None), "clear_history", None)
        if callable(clear_sessions):
            try:
                clear_sessions()
            except Exception:
                pass
        notify_activity = getattr(self.bridge, "notify_agent_activity", None)
        if callable(notify_activity):
            try:
                notify_activity([])
            except Exception:
                pass
        self.history.clear()
        self.call_chat_history.clear()
        self._last_ai_ts = 0.0
        self._last_ai_said = ""
        self.bridge.clear_annotations()
        self._emit_memory_records()
        self._emit_usage_stats()
        self.bridge.set_status("已清除全部本地隐私数据")
        toast = getattr(self.bridge, "show_toast", None)
        if toast is not None:
            try:
                toast("已清除本地记忆、缩略图、遥测与声纹", 3000)
            except Exception:
                pass

    def _delete_memory_event(self, event_id: int) -> bool:
        delete_fn = getattr(self.memory, "delete_event", None)
        if not callable(delete_fn):
            return False
        try:
            deleted = bool(delete_fn(int(event_id)))
        except Exception:
            deleted = False
        self.bridge.set_status("已删除这条记忆及缩略图" if deleted else "未找到这条记忆")
        if deleted:
            self._emit_memory_records()
        return deleted

    def _finalize_task(self, state: dict[str, Any], gen: int, token: int) -> None:
        try:
            self.stream.stop()
        except Exception:
            pass
        self._set_paused(False)
        if self._stop_requested.is_set() or gen != self._task_gen:
            state["outcome"] = "cancelled"
        elif state.get("outcome") in (None, "", "running", "pending"):
            state["outcome"] = "max_steps"
            state.setdefault("hist", []).append("达到最大步数上限，任务未完成")
            self.bridge.show_callout(
                {
                    "x": 500,
                    "y": 420,
                    "title": "任务尚未完成",
                    "text": "已达到最大步数上限，请查看当前界面或补充指令后继续。",
                    "circle": False,
                    "duration_ms": 10000,
                }
            )
            self.bridge.set_status("任务未完成（步数上限）")
        run_id = str(state.get("agent_run_id") or "")
        outcome_text = str(state.get("outcome") or "unknown")
        self._last_task_outcome = outcome_text
        self._last_task_error = str(state.get("last_error") or "")[:160]
        if run_id:
            try:
                if outcome_text == "cancelled":
                    self.agent_runtime.cancel_run(run_id)
                self.agent_runtime.finish_run(run_id, outcome_text)
            except Exception:
                pass
            if self._active_run_id == run_id:
                self._active_run_id = ""
        if state.get("consume_pen_mode") and self.pen_mode:
            self.pen_mode = False
            setter = getattr(self.bridge, "set_pen_mode", None)
            if setter is not None:
                try:
                    setter(False)
                except Exception:
                    pass
        if state.get("redact_memory"):
            state.pop("memory_thumbnail", None)
        self._record_memory(state, gen, token)
        self._telemetry_safe(
            {
                "event": "task",
                "task_id": gen,
                "outcome": str(state.get("outcome") or "unknown"),
                "steps_executed": int(state.get("steps_executed", 0)),
                "max_steps": CONFIG.max_steps,
                "requests": int(state.get("requests_count", 0)),
                "upload_bytes": int(state.get("upload_bytes", 0)),
                "error": str(state.get("last_error") or "")[:80],
            }
        )
        self._emit_memory_records()
        self._emit_usage_stats()

    def _execute_confirmed(self) -> None:
        auth = self._pending_auth
        pstate = self._pending_confirm_state
        if auth is None or pstate is None or self.pending_sensitive is None:
            self._clear_pending_confirm(invalidate=False)
            self.bridge.set_status("没有待确认的操作")
            return
        err = auth.check_validity(self._plan_token, self._task_gen)
        if err is None:
            try:
                cur_ctx = collect_context(mode="control")
            except Exception:
                cur_ctx = {}
            if not cur_ctx:
                err = "无法复核当前窗口"
            else:
                err = auth.check_window_and_targets(cur_ctx)
        if err:
            self._telemetry_safe(
                {
                    "event": "confirm",
                    "task_id": auth.task_gen,
                    "outcome": "rejected",
                    "reason": err[:80],
                    "wait_ms": round((time.monotonic() - auth.created) * 1000.0, 1),
                }
            )
            self._reject_pending_confirm(f"确认无效：{err}")
            return
        actions = list(auth.actions)
        errors = validate_actions(actions)
        if errors:
            self._telemetry_safe(
                {
                    "event": "confirm",
                    "task_id": auth.task_gen,
                    "outcome": "rejected",
                    "reason": "validation: " + "; ".join(errors)[:60],
                    "wait_ms": round((time.monotonic() - auth.created) * 1000.0, 1),
                }
            )
            self._clear_pending_confirm(invalidate=True, run_outcome="rejected")
            self.bridge.clear_annotations()
            self.bridge.set_status("确认动作校验失败，已取消")
            return

        # One-time use: consume the authorization BEFORE executing anything.
        auth.used = True
        self.pending_sensitive = None
        self._pending_auth = None
        self._pending_confirm_state = None
        self._confirm_flag.clear()
        clear_confirm = getattr(self.bridge, "clear_confirm", None)
        if clear_confirm is not None:
            try:
                clear_confirm()
            except Exception:
                pass
        set_pending = getattr(self.bridge, "set_confirm_pending", None)
        if set_pending is not None:
            try:
                set_pending(False)
            except Exception:
                pass

        sw, sh = get_screen_size()
        # Fresh pre-action baseline: never compare against the planning frame
        # from before confirmation, which may be seconds old and unrelated.
        confirm_before_jpeg = b""
        if requires_visual_verification(actions):
            try:
                _pre_b64, _pre_sw, _pre_sh, confirm_before_jpeg = capture_jpeg(
                    before=self.bridge.hide_overlay,
                    after=self.bridge.show_overlay,
                )
            except Exception:
                confirm_before_jpeg = b""
        self.bridge.set_status("DeepDive 执行已确认操作…")
        t_exec = time.monotonic()
        results = self._agent_execute_batch(pstate, actions, sw, sh, confirmed=True)
        exec_ms = (time.monotonic() - t_exec) * 1000.0
        desc = ", ".join(f"{r['act']}:{'ok' if r['ok'] else r.get('error', 'failed')}" for r in results)
        pstate["hist"].append("确认执行: " + desc)
        pstate["steps_executed"] = int(pstate.get("steps_executed", 0)) + 1
        failed = [r for r in results if not r.get("ok")]
        self._telemetry_safe(
            {
                "event": "confirm",
                "task_id": auth.task_gen,
                "outcome": "action_failed" if failed else "executed",
                "wait_ms": round((time.monotonic() - auth.created) * 1000.0, 1),
                "execute_ms": round(exec_ms, 1),
                "action_count": len(actions),
                "actions": [str(a.get("act", "")) for a in actions],
            }
        )
        if failed:
            msg = "; ".join(f"{r.get('act')}:{r.get('error') or 'failed'}" for r in failed)
            pstate["outcome"] = "action_failed"
            pstate["last_error"] = msg
            self.bridge.show_callout(
                {
                    "x": 500,
                    "y": 420,
                    "title": "操作未完成",
                    "text": msg[:140],
                    "circle": False,
                    "duration_ms": 10000,
                }
            )
            self.bridge.set_status("操作未完成")
            self._commit_history(pstate)
            self._finalize_task(pstate, auth.task_gen, auth.plan_token)
            return
        if self._stop_requested.is_set() or auth.task_gen != self._task_gen:
            pstate["outcome"] = "cancelled"
            self._commit_history(pstate)
            self._finalize_task(pstate, auth.task_gen, auth.plan_token)
            return
        if pstate.get("was_done", True):
            control_actions = [a for a in actions if a.get("act") not in DISPLAY_ACTIONS]
            if control_actions and requires_visual_verification(actions):
                # Confirmed actions follow the same completed/unverified contract
                # as ordinary actions; authorization is not proof of effect.
                end = time.monotonic() + 0.30
                while time.monotonic() < end and not self._stop_requested.is_set():
                    time.sleep(0.03)
                try:
                    _b64, _sw, _sh, post_jpeg = capture_jpeg(
                        before=self.bridge.hide_overlay,
                        after=self.bridge.show_overlay,
                    )
                    verdict = self.agent_runtime.delegate_verifier(
                        str(pstate.get("agent_run_id") or ""),
                        before_jpeg=confirm_before_jpeg,
                        after_jpeg=post_jpeg,
                        actions=actions,
                    )
                    observed = verdict.verified
                except Exception:
                    observed = False
                if not observed:
                    pstate["outcome"] = "completed_unverified"
                    pstate["last_error"] = "confirmed action executed but effect was not observed"
                    self.bridge.show_callout(
                        {
                            "x": 500,
                            "y": 420,
                            "title": "已执行，但结果未验证",
                            "text": "确认后的动作已执行，但没有观察到明确的界面变化。请检查目标应用。",
                            "circle": False,
                            "duration_ms": 10000,
                        }
                    )
                    self.bridge.set_status("已执行 · 结果未验证")
                    self._commit_history(pstate)
                    self._finalize_task(pstate, auth.task_gen, auth.plan_token)
                    return
            pstate["outcome"] = "completed"
            self._commit_history(pstate)
            self._finalize_task(pstate, auth.task_gen, auth.plan_token)
            return
        # Sensitive action was only one step of a multi-step goal: keep going.
        pstate["outcome"] = "running"
        try:
            self._plan_loop(pstate, start_step=int(pstate.get("next_step", 2)))
        finally:
            try:
                self.stream.stop()
            except Exception:
                pass
            self._set_paused(False)
        self._commit_history(pstate)

    def _run_confirm(self) -> None:
        """Backward-compatible wrapper for direct callers/tests."""
        self._execute_confirmed()

    def _run_task(self, text: str, meta: dict[str, Any] | None = None) -> None:
        meta = dict(meta or {})
        voice_emb = meta.pop("_emb", None)
        self._last_task_request = {
            "text": text,
            "meta": {"addressee_hint": "force", "voiceprint_zone": "text"},
        }
        self._last_task_outcome = ""
        self._last_task_error = ""
        self._pending_mode_request = None
        if self._has_pending_confirm():
            self._clear_pending_confirm(invalidate=False, run_outcome="cancelled")
        elif self._active_run_id:
            self._terminate_agent_run(self._active_run_id, "cancelled")
        self.pending_sensitive = None
        self._pending_confirm_state = None
        self._pending_auth = None
        self._confirm_flag.clear()
        self._reject_flag.clear()
        self._stop_requested.clear()
        self._task_gen += 1
        self._plan_token += 1
        gen = self._task_gen
        token = self._plan_token
        if self.call_active:
            self._notify_call_transcript("user", text)
        task_mode = resolve_interaction_mode(
            text,
            str(getattr(CONFIG, "interaction_mode", "chat")),
            call_active=self.call_active,
            force_view=bool(meta.get("force_view")) or meta.get("one_shot_mode") == "view",
            force_control=meta.get("one_shot_mode") == "control",
        )
        profile_name = "view" if task_mode == "annotate" else task_mode
        agent_run_id = self.agent_runtime.begin_run(profile_name, text)
        self._active_run_id = agent_run_id
        state: dict[str, Any] = {
            "text": text,
            "meta": meta,
            "mode": task_mode,
            "agent_run_id": agent_run_id,
            "consume_pen_mode": bool(meta.get("force_view")),
            "requires_call": bool(self.call_active),
            "hist": list(self.history[-5:]),
            "plan": [],
            "completed": [],
            "stuck_hint": "",
            "last_sig": "",
            "repeat_count": 0,
            "memory_recent": self.memory.recent(5, 3600) if self.memory is not None else [],
            "addressed_once": False,
            "last_app": "",
            "last_title": "",
            "last_summary": "",
            "voice_emb": voice_emb,
            "voiceprint_zone": str(meta.get("voiceprint_zone") or ""),
            "in_call_app": bool(meta.get("in_call_app")),
            "early_opened": list(meta.get("early_opened") or []),
            "progress": "",
            "outcome": "pending",
            "steps_executed": 0,
            "last_error": "",
            "stale_replans": 0,
            "requests_count": 0,
            "upload_bytes": 0,
            "memory_epoch": self._memory_epoch,
            "voiceprint_epoch": self._voiceprint_epoch,
        }
        try:
            if should_gate_before_capture(meta):
                # Hard privacy boundary: no capture_jpeg / collect_context / model
                # request has happened at this point in the task lifecycle.
                state["outcome"] = "not_addressed_local"
                state["last_summary"] = "未明确呼叫，已在本机忽略"
                self.bridge.set_status("未明确叫我 · 已忽略（未看屏）")
                self._telemetry_safe(
                    {
                        "event": "step",
                        "task_id": gen,
                        "plan_token": token,
                        "step": 0,
                        "outcome": "not_addressed_local",
                        "frame_id": 0,
                        "frame_bytes": 0,
                        "upload_bytes": 0,
                        "capture_ms": 0.0,
                        "context_ms": 0.0,
                    }
                )
                self._finalize_task(state, gen, token)
            elif state.get("mode") == "chat" and call_needs_vision(text):
                # Product-level guard: don't waste a model turn pretending to
                # act in chat mode. No capture/AX/model/executor has run.
                required = "control" if requires_control_mode(text) else "view"
                self._last_mode_required = required
                self._pending_mode_request = {
                    "text": text,
                    "meta": dict(meta),
                    "required": required,
                }
                state["outcome"] = "mode_blocked"
                state["last_summary"] = "对话模式未执行桌面指令"
                self.bridge.set_status("对话模式 · 未执行桌面操作")
                if required == "control":
                    callout_text = (
                        "这次指令需要看屏并操作电脑，但当前处于对话模式：本次未截屏、未读取 AX、未调用模型。\n\n"
                        "可点击 Hub 的「允许本次操作」，或直接说「允许本次操作」——仅授权这一次，不改变默认模式。"
                    )
                else:
                    callout_text = (
                        "这次请求需要看屏讲解，但当前处于对话模式：本次未截屏、未读取 AX、未调用模型。\n\n"
                        "可点击 Hub 的「允许本次看屏」，或直接说「允许本次看屏」——仅授权这一次。"
                    )
                self.bridge.show_callout(
                    {
                        "x": 500,
                        "y": 350,
                        "title": "当前为对话模式（未看屏）",
                        "text": callout_text,
                        "circle": False,
                        "duration_ms": 12000,
                    }
                )
                self._telemetry_safe(
                    {
                        "event": "step",
                        "task_id": gen,
                        "plan_token": token,
                        "step": 0,
                        "outcome": "mode_blocked",
                        "frame_id": 0,
                        "frame_bytes": 0,
                        "upload_bytes": 0,
                        "capture_ms": 0.0,
                        "context_ms": 0.0,
                    }
                )
                self._finalize_task(state, gen, token)
            elif state.get("mode") == "chat":
                self._run_call_chat(state, gen, token)
            else:
                self._plan_loop(state, start_step=1)
        finally:
            try:
                self.stream.stop()
            except Exception:
                pass
            self._set_paused(False)
        self._commit_history(state)

    def _request_plan_cancellable(self, payload: dict[str, Any], token: int, gen: int, timeout: float = 80.0) -> dict[str, Any] | None:
        """Run the blocking HTTP plan in a helper thread; abandon it immediately on stop/steering."""
        result: dict[str, Any] = {}
        done = threading.Event()
        cancel_event = threading.Event()

        def _call() -> None:
            try:
                if isinstance(self.client, GatewayClient):
                    result["resp"] = self.client.plan(
                        payload, timeout=timeout, cancel_event=cancel_event
                    )
                else:
                    result["resp"] = self.client.plan(payload, timeout=timeout)
            except Exception as e:
                result["err"] = e
            finally:
                done.set()

        threading.Thread(target=_call, name="dd-plan", daemon=True).start()
        while not done.wait(0.02):
            if self._stop_requested.is_set() or gen != self._task_gen or token != self._plan_token:
                cancel_event.set()
                return None
        if "err" in result:
            raise result["err"]
        return result.get("resp")

    def _request_chat_cancellable(self, payload: dict[str, Any], token: int, gen: int, timeout: float = 35.0) -> dict[str, Any] | None:
        result: dict[str, Any] = {}
        done = threading.Event()
        cancel_event = threading.Event()

        def _call() -> None:
            try:
                chat_fn = getattr(self.client, "chat", None)
                if not callable(chat_fn):
                    raise RuntimeError("gateway chat endpoint unavailable")
                if isinstance(self.client, GatewayClient):
                    result["resp"] = chat_fn(payload, timeout=timeout, cancel_event=cancel_event)
                else:
                    result["resp"] = chat_fn(payload, timeout=timeout)
            except Exception as e:
                result["err"] = e
            finally:
                done.set()

        threading.Thread(target=_call, name="dd-chat", daemon=True).start()
        while not done.wait(0.02):
            if self._stop_requested.is_set() or gen != self._task_gen or token != self._plan_token:
                cancel_event.set()
                return None
        if "err" in result:
            raise result["err"]
        return result.get("resp")

    def _run_call_chat(self, state: dict[str, Any], gen: int, token: int) -> None:
        text = str(state.get("text") or "")
        payload = {
            "user_text": text,
            "history": list(self.call_chat_history[-12:]),
            "memory_recent": list(state.get("memory_recent") or []),
        }
        self._set_call_sub_status("DeepDive 思考中…")
        t0 = time.monotonic()
        try:
            resp = self._request_chat_cancellable(payload, token, gen, timeout=35.0)
        except Exception as e:
            if (
                self._stop_requested.is_set()
                or gen != self._task_gen
                or token != self._plan_token
                or (state.get("requires_call") and not self.call_active)
            ):
                state["outcome"] = "cancelled"
                self._finalize_task(state, gen, token)
                return
            state["outcome"] = "model_error"
            state["last_error"] = str(e)[:120]
            state["requests_count"] = 1
            state["upload_bytes"] = len(text.encode("utf-8"))
            self.bridge.set_status("通话模型请求失败")
            self._notify_call_transcript("assistant", "抱歉，我这边连接模型失败了，请稍后再试。")
            self._finalize_task(state, gen, token)
            return
        if (
            resp is None
            or self._stop_requested.is_set()
            or gen != self._task_gen
            or token != self._plan_token
            or (state.get("requires_call") and not self.call_active)
        ):
            state["outcome"] = "cancelled"
            self._finalize_task(state, gen, token)
            return
        reply = str(resp.get("reply") or "").strip()
        latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
        if not reply:
            reply = "我刚才没想好怎么回答，可以再说一次吗？"
        state["addressed_once"] = True
        self._maybe_learn_voiceprint(state)
        self._last_ai_ts = time.monotonic()
        self._last_ai_said = reply[:80]
        state["last_summary"] = reply[:160]
        state["outcome"] = "completed"
        state["requests_count"] = 1
        state["upload_bytes"] = len(text.encode("utf-8"))
        state["hist"].append(f"通话: {text[:40]} -> {reply[:60]}")
        self.call_chat_history.extend(
            [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        )
        self.call_chat_history = self.call_chat_history[-16:]
        self._notify_call_transcript("assistant", reply)
        if self.call_active or CONFIG.voice_reply:
            self._speak(reply)
        if not self.call_active:
            self.bridge.show_callout(
                {
                    "x": 500,
                    "y": 350,
                    "title": "DeepDive · 对话模式（未看屏）",
                    "text": reply[:500],
                    "circle": False,
                    "duration_ms": 10000,
                }
            )
        self.bridge.set_status(self._call_idle_status())
        self._finalize_task(state, gen, token)

    def _plan_loop(self, state: dict[str, Any], start_step: int = 1) -> None:
        text = str(state["text"])
        meta = dict(state.get("meta") or {})
        mode = str(state.get("mode") or "control")
        hist: list[str] = state["hist"]
        gen = self._task_gen
        token = self._plan_token
        state["outcome"] = "running"

        for step in range(max(1, int(start_step)), max(1, CONFIG.max_steps) + 1):
            if self._stop_requested.is_set() or gen != self._task_gen:
                break
            if self._paused.is_set():
                if not self._wait_if_paused(gen, token):
                    break
            self.executor.reset_abort()
            with self._steering_lock:
                live = list(self._steering)
                self._steering.clear()
                token = self._plan_token
            if live:
                self.bridge.set_status(f"执行纠偏：{live[-1][:16]}")

            t_step = time.monotonic()
            step_metrics: dict[str, Any] = {
                "event": "step",
                "task_id": gen,
                "plan_token": token,
                "step": step,
                "frame_id": 0,
                "frame_bytes": 0,
                "screen_w": 0,
                "screen_h": 0,
                "capture_ms": 0.0,
                "context_ms": 0.0,
                "recheck_ms": 0.0,
                "plan_ms": 0.0,
                "gateway_ms": None,
                "execute_ms": 0.0,
                "settle_ms": 0.0,
                "settle_reason": "",
                "verified": False,
                "action_count": 0,
                "actions": [],
                "upload_bytes": 0,
                "progress": "",
                "frame_source": "direct",
                "frame_age_ms": 0.0,
                "outcome": "running",
            }

            def emit_step(outcome: str, **extra: Any) -> None:
                step_metrics.update(extra)
                step_metrics["outcome"] = outcome
                step_metrics["step_total_ms"] = round((time.monotonic() - t_step) * 1000.0, 1)
                self._telemetry_safe(dict(step_metrics))

            # Privacy boundary: never screenshot / read AX from password managers or
            # private browsing windows.
            try:
                fg_info = frontmost_app()
                fg_app = str(fg_info.get("app") or "")
                fg_pid = int(fg_info.get("pid", 0)) if fg_info.get("pid") else 0
                fg_title = frontmost_title(fg_pid if fg_pid > 0 else None) if fg_app else ""
            except Exception:
                fg_app, fg_title = "", ""
            if is_private_window(fg_app, fg_title):
                hist.append("当前窗口受隐私保护，已跳过截屏与读取")
                state["outcome"] = "private_window_blocked"
                state["last_error"] = "private window blocked"
                self.bridge.show_callout(
                    {
                        "x": 520,
                        "y": 360,
                        "title": "隐私窗口已跳过",
                        "text": "当前窗口属于隐私/密码类应用或无痕浏览窗口，DeepDive 不会截屏或读取其内容。请切换到其他窗口后再试。",
                        "circle": False,
                        "duration_ms": 12000,
                    }
                )
                self.bridge.set_status("隐私窗口：未截屏")
                emit_step("private_window_blocked")
                break

            if bool(getattr(CONFIG, "screen_stream_enabled", False)):
                try:
                    self.stream.start()
                except Exception:
                    pass

            # Ink may be added mid-task; always reflect the latest strokes.
            # Prefer a very fresh frame from the bounded continuous stream; when
            # red ink is present, capture directly so the newest strokes are included.
            draw_ink = bool(self.ink_state)
            streamed = None
            if not draw_ink and bool(getattr(CONFIG, "screen_stream_enabled", False)):
                try:
                    streamed = self.stream.latest(max_age_s=CONFIG.stream_max_age_ms / 1000.0)
                except Exception:
                    streamed = None
            t_cap = time.monotonic()
            if streamed is not None:
                frame_b64 = str(streamed.get("b64") or "")
                sw = int(streamed.get("screen_w") or 0)
                sh = int(streamed.get("screen_h") or 0)
                jpeg_bytes = streamed.get("data") or b""
                frame_age_ms = round(
                    (time.monotonic() - float(streamed.get("ts", time.monotonic()))) * 1000.0, 1
                )
                step_metrics["frame_source"] = "stream"
                step_metrics["frame_age_ms"] = frame_age_ms
            else:
                try:
                    frame_b64, sw, sh, jpeg_bytes = capture_jpeg(
                        strokes=self.ink_state.snapshot(),
                        before=self.bridge.hide_overlay,
                        after=self.bridge.show_overlay,
                    )
                except Exception as e:
                    step_metrics["capture_ms"] = round((time.monotonic() - t_cap) * 1000.0, 1)
                    if self._stop_requested.is_set() or gen != self._task_gen:
                        emit_step("cancelled")
                        break
                    if token != self._plan_token:
                        emit_step("superseded")
                        continue
                    emit_step("capture_error", note=str(e)[:80])
                    state["outcome"] = "capture_error"
                    state["last_error"] = str(e)[:120]
                    self.bridge.show_callout(
                        {
                            "x": 500,
                            "y": 420,
                            "title": "DeepDive 无法截屏",
                            "text": str(e)[:140],
                            "circle": False,
                            "duration_ms": 12000,
                        }
                    )
                    self.bridge.set_status("截屏失败")
                    self._finalize_task(state, gen, token)
                    return
                step_metrics["frame_source"] = "direct"
                step_metrics["frame_age_ms"] = 0.0
            step_metrics["capture_ms"] = round((time.monotonic() - t_cap) * 1000.0, 1)
            frame_bytes = len(jpeg_bytes) if jpeg_bytes is not None else len(frame_b64)
            self._frame_seq += 1
            # Retained only in memory for local post-action comparison; never
            # persisted with task memory and never included in an extra request.
            state["last_frame_jpeg"] = jpeg_bytes
            if bool(getattr(CONFIG, "memory_thumbnails", False)):
                # Reuse the already captured frame; no additional screenshot is
                # taken for memory. Sensitive/redacted tasks discard it below.
                state["memory_thumbnail"] = jpeg_bytes
            step_metrics.update(
                frame_id=self._frame_seq,
                frame_bytes=int(frame_bytes),
                screen_w=int(sw),
                screen_h=int(sh),
            )
            if self._stop_requested.is_set() or gen != self._task_gen:
                emit_step("cancelled")
                break
            if token != self._plan_token:
                emit_step("superseded")
                continue
            self.executor.set_screen(sw, sh)
            try:
                ox, oy = get_screen_origin()
            except Exception:
                ox, oy = 0, 0
            set_origin = getattr(self.executor, "set_screen_origin", None)
            if set_origin is not None:
                try:
                    set_origin(ox, oy)
                except Exception:
                    pass
            t_ctx = time.monotonic()
            ctx = collect_context(mode=mode)
            step_metrics["context_ms"] = round((time.monotonic() - t_ctx) * 1000.0, 1)
            ctx["mode"] = mode
            if self._stop_requested.is_set() or gen != self._task_gen:
                emit_step("cancelled")
                break
            if token != self._plan_token:
                emit_step("superseded")
                continue
            payload = {
                "frame_b64": frame_b64,
                "user_text": text,
                "context": ctx,
                "history": hist,
                "step": step,
                "goal": text,
                "goal_plan": state["plan"],
                "goal_completed": state["completed"],
                "live_steering": live,
                "addressee_hint": meta.get("addressee_hint", "force"),
                "addressee_ctx": {
                    k: v for k, v in meta.items() if k in (
                        "voiceprint_zone", "recent_turn", "in_call_app", "last_ai_age_s", "last_ai_said"
                    )
                },
                "memory_recent": list(state.get("memory_recent") or []),
                "early_opened": list(state.get("early_opened") or []),
                "user_drew_ink": draw_ink,
                "stuck_hint": str(state.get("stuck_hint") or ""),
            }
            self.bridge.set_status("DeepDive 思考中…")
            if self._stop_requested.is_set() or gen != self._task_gen:
                emit_step("cancelled")
                break
            if token != self._plan_token:
                emit_step("superseded")
                continue
            upload_est = len(frame_b64)
            step_metrics["upload_bytes"] = upload_est
            state["requests_count"] = int(state.get("requests_count", 0)) + 1
            state["upload_bytes"] = int(state.get("upload_bytes", 0)) + upload_est
            t_plan = time.monotonic()
            try:
                resp = self._request_plan_cancellable(payload, token, gen, timeout=80.0)
            except Exception as e:
                step_metrics["plan_ms"] = round((time.monotonic() - t_plan) * 1000.0, 1)
                if self._stop_requested.is_set() or gen != self._task_gen:
                    emit_step("cancelled")
                    break
                if token != self._plan_token:
                    emit_step("superseded")
                    continue
                emit_step("model_error", note=str(e)[:80])
                state["outcome"] = "model_error"
                state["last_error"] = str(e)[:120]
                self.bridge.show_callout(
                    {
                        "x": 500,
                        "y": 400,
                        "title": "DeepDive 模型请求失败",
                        "text": f"{str(e)[:160]}",
                        "circle": False,
                        "duration_ms": 12000,
                    }
                )
                self.bridge.set_status("模型请求失败")
                self._finalize_task(state, gen, token)
                return
            step_metrics["plan_ms"] = round((time.monotonic() - t_plan) * 1000.0, 1)
            if resp is None:
                if self._stop_requested.is_set() or gen != self._task_gen:
                    emit_step("cancelled")
                    break
                # Steering invalidated this revision: re-plan immediately with the correction.
                emit_step("superseded")
                continue
            # Never apply a late response after stop/sleep/steering.
            if self._stop_requested.is_set() or gen != self._task_gen:
                emit_step("cancelled")
                break
            if token != self._plan_token:
                emit_step("superseded")
                continue

            gw_latency = resp.pop("_latency_ms", None)
            if gw_latency is not None:
                step_metrics["gateway_ms"] = gw_latency
            if not coerce_bool(resp.get("addressed", True), True):
                # Privacy: overheard/third-party speech is not retained in history.
                hist.append("上一句未对助手说话（已忽略，不保留原文）")
                state["outcome"] = "not_addressed"
                emit_step("not_addressed")
                break
            state["addressed_once"] = True
            self._maybe_learn_voiceprint(state)
            self._last_ai_ts = time.monotonic()
            self._last_ai_said = (str(resp.get("explanation") or "") or str(resp.get("speak") or "") or text)[:80]
            state["last_app"] = str(ctx.get("foreground_app") or "")
            state["last_title"] = str(ctx.get("foreground_title") or "")
            state["last_summary"] = (
                str(resp.get("explanation") or "") or str(resp.get("speak") or "") or text
            )[:160]
            state["plan"] = [str(x) for x in (resp.get("plan") or state["plan"])][:6]
            state["completed"] = [str(x) for x in (resp.get("completed") or state["completed"])][:6]
            progress = str(resp.get("progress") or "").strip()[:16]
            state["progress"] = progress
            step_metrics["progress"] = progress
            actions_raw = resp.get("actions")
            if actions_raw is None:
                actions_raw = []
            if not isinstance(actions_raw, list):
                actions_raw = [actions_raw]
            raw_has_invalid_obj = any(not isinstance(a, dict) for a in actions_raw)
            actions = [a for a in actions_raw if isinstance(a, dict)]

            # Client-side explain-only lock: control actions are stripped in annotate mode.
            if mode == "annotate":
                allowed = [a for a in actions if a.get("act") in DISPLAY_ACTIONS]
                blocked = [str(a.get("act") or "?") for a in actions if a.get("act") not in DISPLAY_ACTIONS]
                if blocked:
                    hist.append(f"步骤{step}: 讲解模式已阻止操作 {','.join(blocked)}")
                    self.bridge.set_status("讲解模式已阻止操作")
                actions = allowed

            errors = ["action: not an object"] if raw_has_invalid_obj else validate_actions(actions)
            if errors:
                msg = "；".join(errors)[:180]
                hist.append(f"步骤{step}: 计划被安全校验拒绝: {msg}")
                state["outcome"] = "rejected_invalid"
                state["last_error"] = msg
                self.bridge.show_callout(
                    {
                        "x": 500,
                        "y": 380,
                        "title": "计划已被安全校验拒绝",
                        "text": msg,
                        "circle": False,
                        "duration_ms": 10000,
                    }
                )
                self.bridge.set_status("已拒绝执行无效计划")
                emit_step(
                    "rejected_invalid",
                    note=msg[:80],
                    action_count=len(actions),
                    actions=[str(a.get("act", "")) for a in actions],
                )
                break

            if self._stop_requested.is_set() or gen != self._task_gen:
                emit_step("cancelled")
                break
            if token != self._plan_token:
                emit_step("superseded")
                continue

            # Bind actions to a fresh observation right before acting. If the window
            # or target controls changed while the model was planning, re-plan instead
            # of clicking stale coordinates.
            has_control_action = any(a.get("act") not in DISPLAY_ACTIONS for a in actions)
            if actions and has_control_action:
                if self._stop_requested.is_set() or gen != self._task_gen:
                    emit_step("cancelled")
                    break
                if token != self._plan_token:
                    emit_step("superseded")
                    continue
                t_recheck = time.monotonic()
                try:
                    fresh_ctx = collect_context(mode=mode)
                except Exception:
                    fresh_ctx = {}
                step_metrics["recheck_ms"] = round((time.monotonic() - t_recheck) * 1000.0, 1)
                stale_reason = ""
                if fresh_ctx:
                    if (
                        str(fresh_ctx.get("foreground_app") or "") != str(ctx.get("foreground_app") or "")
                        or str(fresh_ctx.get("foreground_title") or "") != str(ctx.get("foreground_title") or "")
                    ):
                        stale_reason = "foreground window changed"
                    else:
                        snap = target_snapshot(actions, ctx.get("ax_controls") or [])
                        if not targets_unchanged(snap, actions, fresh_ctx.get("ax_controls") or []):
                            stale_reason = "target controls changed"
                if stale_reason:
                    state["stale_replans"] = int(state.get("stale_replans", 0)) + 1
                    if state["stale_replans"] > 2:
                        state["outcome"] = "stale_observation"
                        state["last_error"] = stale_reason
                        hist.append(f"步骤{step}: 界面持续变化，暂停自动操作")
                        self.bridge.show_callout(
                            {
                                "x": 500,
                                "y": 420,
                                "title": "界面持续变化",
                                "text": "连续多次观察到界面或目标控件变化，已暂停自动操作，请确认界面后重试。",
                                "circle": False,
                                "duration_ms": 10000,
                            }
                        )
                        self.bridge.set_status("界面持续变化，已暂停")
                        emit_step("stale_observation", note=stale_reason[:60])
                        break
                    hist.append(f"步骤{step}: 观察已过期({stale_reason})，重新观察后重规划")
                    self.bridge.set_status("界面已变化，重新观察…")
                    emit_step("stale_observation", note=stale_reason[:60])
                    continue
                if fresh_ctx:
                    ctx = dict(fresh_ctx)
                    ctx["mode"] = mode

            # Native agent authorization gate: model `sensitive` OR independent
            # local risk reasons become an `ask` decision from the active profile.
            local_reasons = assess_risk(actions, ctx, text) if actions else []
            model_sensitive = coerce_bool(resp.get("sensitive", False), False)
            risk_reasons = list(local_reasons)
            if model_sensitive and not risk_reasons:
                risk_reasons = ["模型标记为高风险操作"]
            if model_sensitive:
                # Even a sensitive turn with no actions must not persist an image.
                state["redact_memory"] = True
                state.pop("memory_thumbnail", None)
            batch_tool = self._agent_batch_tool(actions) if actions else ""
            permission = (
                self.agent_runtime.authorize(
                    str(state.get("agent_run_id") or ""),
                    batch_tool,
                    reasons=risk_reasons,
                    confirmed=False,
                )
                if actions
                else None
            )
            if actions and permission is not None and permission.effect == "deny":
                state["outcome"] = "permission_denied"
                state["last_error"] = permission.reason[:120]
                hist.append(f"步骤{step}: 本地权限拒绝 {batch_tool}")
                self.bridge.show_callout(
                    {
                        "x": 500,
                        "y": 380,
                        "title": "当前模式不允许此操作",
                        "text": permission.reason[:160],
                        "circle": False,
                        "duration_ms": 9000,
                    }
                )
                self.bridge.set_status("当前模式不允许此操作")
                emit_step("permission_denied", note=permission.reason[:80])
                break
            if actions and permission is not None and permission.effect == "ask":
                if self._stop_requested.is_set() or gen != self._task_gen:
                    emit_step("cancelled")
                    break
                if token != self._plan_token:
                    emit_step("superseded")
                    continue
                reasons = risk_reasons or [permission.reason]
                auth = PendingAuth(actions, ctx, reasons, token, gen, self.confirm_ttl)
                self.pending_sensitive = actions
                self._pending_confirm_state = state
                self._pending_auth = auth
                state["was_done"] = coerce_bool(resp.get("done", True), True)
                state["next_step"] = step + 1
                state["outcome"] = "awaiting_confirm"
                state["redact_memory"] = True
                summary = summarize_pending(actions, ctx, reasons, self.confirm_ttl)
                self.bridge.show_callout(
                    {
                        "x": 500,
                        "y": 340,
                        "title": "需要确认：高风险操作",
                        "text": summary,
                        "circle": False,
                        "duration_ms": int(max(1.0, self.confirm_ttl) * 1000),
                        "__kind": "confirm",
                    }
                )
                set_pending = getattr(self.bridge, "set_confirm_pending", None)
                if set_pending is not None:
                    try:
                        set_pending(True)
                    except Exception:
                        pass
                hist.append(f"用户: {text} -> 等待确认({len(actions)} actions)")
                self.bridge.set_status("需要确认：高风险操作")
                if self.call_active:
                    self._notify_call_transcript("assistant", "这个操作需要你确认后才会执行。")
                emit_step(
                    "awaiting_confirm",
                    action_count=len(actions),
                    actions=[str(a.get("act", "")) for a in actions],
                )
                return

            speak = str(resp.get("speak") or "").strip()
            done_flag = coerce_bool(resp.get("done", True), True)
            # A model writes its reply before the action has actually happened.
            # Defer completion language until local post-action verification has
            # finished, otherwise a failed click can still announce "已完成".
            defer_speak = bool(speak and actions and has_control_action and done_flag)

            def present_speak() -> None:
                if not speak:
                    return
                if self.call_active:
                    self._notify_call_transcript("assistant", speak)
                self.bridge.set_status(speak[:28])
                self.bridge.show_toast(speak, 3500)
                if CONFIG.voice_reply or self.call_active:
                    self._speak(speak)

            if speak and not defer_speak:
                present_speak()

            if actions:
                if self._paused.is_set():
                    if not self._wait_if_paused(gen, token):
                        break
                if self._stop_requested.is_set() or gen != self._task_gen:
                    emit_step("cancelled")
                    break
                if token != self._plan_token:
                    emit_step("superseded")
                    continue
                prog = str(state.get("progress") or "").strip()
                self.bridge.set_status(f"DeepDive 执行中… {prog}".strip())
                sig = json.dumps(actions, sort_keys=True, ensure_ascii=False)
                if sig == state.get("last_sig"):
                    state["repeat_count"] = int(state.get("repeat_count", 0)) + 1
                else:
                    state["last_sig"] = sig
                    state["repeat_count"] = 1
                if int(state.get("repeat_count", 0)) >= 3:
                    state["stuck_hint"] = "连续多次相同动作未完成，请立即换策略或结束。"
                pre_action_jpeg = b""
                if has_control_action and requires_visual_verification(actions) and not target_apps_from_actions(actions):
                    try:
                        _pre_b64, _pre_sw, _pre_sh, pre_action_jpeg = capture_jpeg(
                            before=self.bridge.hide_overlay,
                            after=self.bridge.show_overlay,
                        )
                    except Exception:
                        pre_action_jpeg = b""
                    step_metrics["pre_action_baseline"] = bool(pre_action_jpeg)
                t_exec = time.monotonic()
                results = self._agent_execute_batch(state, actions, sw, sh)
                step_metrics["agent_tool"] = batch_tool
                step_metrics["execute_ms"] = round((time.monotonic() - t_exec) * 1000.0, 1)
                step_metrics["action_count"] = len(actions)
                step_metrics["actions"] = [str(a.get("act", "")) for a in actions]
                acts_desc = ", ".join(
                    f"{r.get('act')}:{'ok' if r.get('ok') else (r.get('error') or 'failed')}" for r in results
                )
                hist.append(f"步骤{step}: {acts_desc}")
                state["steps_executed"] = int(state.get("steps_executed", 0)) + 1
                failed = [r for r in results if not r.get("ok")]
                step_metrics["failed_actions"] = len(failed)
                if failed:
                    msg = "; ".join(f"{r.get('act')}:{r.get('error') or 'failed'}" for r in failed)
                    state["outcome"] = "action_failed"
                    state["last_error"] = msg
                    self.bridge.show_callout(
                        {
                            "x": 500,
                            "y": 420,
                            "title": "操作未完成",
                            "text": msg[:140],
                            "circle": False,
                            "duration_ms": 10000,
                        }
                    )
                    self.bridge.set_status("操作未完成")
                    emit_step("action_failed", note=msg[:80])
                    break
                state["stale_replans"] = 0
            else:
                hist.append(f"步骤{step}: 无动作 speak={speak[:30]}")

            if self._stop_requested.is_set() or gen != self._task_gen:
                emit_step("cancelled")
                break
            if token != self._plan_token:
                # Steering arrived during execution: discard this revision's `done` and re-plan.
                emit_step("superseded")
                continue
            # Guard against no-progress loops: a model turn that returns neither
            # actions nor done is a clarification/stall, not something to retry
            # max_steps times (which used to burn ~10 identical uploads/requests).
            if not actions and not done_flag:
                if speak:
                    state["outcome"] = "clarified"
                    state["last_error"] = "model clarification"
                    hist.append(f"步骤{step}: 模型未执行动作并给出补充说明，结束任务")
                    self.bridge.show_callout(
                        {
                            "x": 500,
                            "y": 380,
                            "title": "需要补充说明",
                            "text": speak[:200],
                            "circle": False,
                            "duration_ms": 9000,
                        }
                    )
                    emit_step("clarified")
                else:
                    state["outcome"] = "no_actions"
                    state["last_error"] = "model returned no actions and not done"
                    hist.append(f"步骤{step}: 模型未给出可执行动作，结束任务")
                    self.bridge.set_status("模型未给出可执行动作")
                    self.bridge.show_callout(
                        {
                            "x": 500,
                            "y": 380,
                            "title": "需要补充说明",
                            "text": "模型没有给出可执行动作，请换个说法或补充目标后再试。",
                            "circle": False,
                            "duration_ms": 8000,
                        }
                    )
                    emit_step("no_actions")
                break
            if not actions and done_flag and speak:
                # Pure conversational reply (e.g. voice Q&A "你是谁"): besides the
                # short toast, keep a readable reply card on screen for a while.
                self.bridge.show_callout(
                    {
                        "x": 500,
                        "y": 360,
                        "title": "DeepDive 回复",
                        "text": speak[:240],
                        "circle": False,
                        "duration_ms": 9000,
                    }
                )
            verify_targets = target_apps_from_actions(actions) if actions else []
            need_settle = bool(actions) and (not done_flag or bool(verify_targets) or has_control_action)
            if need_settle:
                t_settle = time.monotonic()
                settle_reason = "timeout"
                adaptive_ms: float | None = None
                if verify_targets:
                    cands = list(verify_targets)
                    for raw in list(verify_targets):
                        try:
                            mapped = MacExecutor._norm(raw).lower()
                            if mapped and mapped not in cands:
                                cands.append(mapped)
                        except Exception:
                            pass
                    for key, val in APP_ALIASES.items():
                        vlow = str(val).lower()
                        klow = str(key).lower()
                        if klow in cands or vlow in cands:
                            if klow not in cands:
                                cands.append(klow)
                            if vlow not in cands:
                                cands.append(vlow)

                    def _probe() -> dict[str, Any]:
                        try:
                            fg = str(frontmost_app().get("app") or "")
                        except Exception:
                            fg = ""
                        try:
                            wins = list_open_windows(0)
                        except Exception:
                            wins = []
                        return {"foreground_app": fg, "windows": wins}

                    def _abort() -> bool:
                        return (
                            self._stop_requested.is_set()
                            or gen != self._task_gen
                            or token != self._plan_token
                            or self.executor.abort_event.is_set()
                        )

                    res = wait_for_app_settle(
                        cands, _probe, abort_check=_abort, timeout_s=1.5, interval_s=0.08
                    )
                    settle_reason = str(res.get("reason") or "timeout")
                    if res.get("ms") is not None:
                        try:
                            adaptive_ms = float(res["ms"])
                        except Exception:
                            adaptive_ms = None
                    step_metrics["verified"] = settle_reason in (
                        "target_appeared",
                        "new_window",
                        "already_foreground",
                    )
                else:
                    # Non-app action: short bounded wait, cut short on stop/steering.
                    acts = {str(a.get("act", "")) for a in actions}
                    settle_s = 0.55 if acts & {"open_app", "focus_window"} else 0.30
                    settle_end = time.monotonic() + settle_s
                    while time.monotonic() < settle_end:
                        if (
                            self._stop_requested.is_set()
                            or gen != self._task_gen
                            or token != self._plan_token
                            or self.executor.abort_event.is_set()
                        ):
                            break
                        time.sleep(0.03)
                    settle_reason = (
                        "aborted"
                        if (
                            self._stop_requested.is_set()
                            or gen != self._task_gen
                            or token != self._plan_token
                            or self.executor.abort_event.is_set()
                        )
                        else "timeout"
                    )
                step_metrics["settle_ms"] = (
                    round(adaptive_ms, 1)
                    if adaptive_ms is not None
                    else round((time.monotonic() - t_settle) * 1000.0, 1)
                )
                step_metrics["settle_reason"] = settle_reason
                if self._stop_requested.is_set() or gen != self._task_gen:
                    emit_step("cancelled")
                    break
                if token != self._plan_token:
                    emit_step("superseded")
                    continue
                if verify_targets and settle_reason == "timeout":
                    # Local verification failed: target app never appeared / came to front.
                    state["outcome"] = "verification_failed"
                    state["last_error"] = "target app did not appear"
                    hist.append(f"步骤{step}: 验证失败：目标应用未出现")
                    self.bridge.show_callout(
                        {
                            "x": 500,
                            "y": 420,
                            "title": "操作未完成",
                            "text": "目标应用未出现或未切到前台，已停止并等待你确认界面。",
                            "circle": False,
                            "duration_ms": 10000,
                        }
                    )
                    self.bridge.set_status("操作未完成：目标应用未出现")
                    emit_step("verification_failed", note="target app did not appear")
                    break
            if done_flag and has_control_action and not verify_targets and requires_visual_verification(actions):
                # Generic clicks/typing previously went straight to `completed`
                # even when executor.ok was true but the UI had not changed.
                # Observe one fresh local frame and never upload this extra frame.
                t_verify = time.monotonic()
                try:
                    _post_b64, _post_sw, _post_sh, post_jpeg = capture_jpeg(
                        before=self.bridge.hide_overlay,
                        after=self.bridge.show_overlay,
                    )
                    verdict = self.agent_runtime.delegate_verifier(
                        str(state.get("agent_run_id") or ""),
                        before_jpeg=pre_action_jpeg,
                        after_jpeg=post_jpeg,
                        actions=actions,
                    )
                    observed, mean_delta, changed_ratio = (
                        verdict.verified,
                        verdict.mean_delta,
                        verdict.changed_ratio,
                    )
                    step_metrics["verification_method"] = "local_screen_diff_subagent"
                    step_metrics["verification_reason"] = verdict.reason
                    step_metrics["visual_mean_delta"] = round(mean_delta, 3)
                    step_metrics["visual_changed_ratio"] = round(changed_ratio, 5)
                    step_metrics["verified"] = bool(observed)
                except Exception as e:
                    observed = False
                    step_metrics["verification_method"] = "local_screen_diff"
                    step_metrics["verification_error"] = str(e)[:80]
                    step_metrics["verified"] = False
                step_metrics["verify_ms"] = round((time.monotonic() - t_verify) * 1000.0, 1)
                if self._stop_requested.is_set() or gen != self._task_gen:
                    emit_step("cancelled")
                    break
                if token != self._plan_token:
                    emit_step("superseded")
                    continue
                if not observed:
                    state["outcome"] = "completed_unverified"
                    state["last_error"] = "action executed but no observable screen change"
                    hist.append(f"步骤{step}: 动作已执行，但未观察到明确的界面变化")
                    self.bridge.show_callout(
                        {
                            "x": 500,
                            "y": 420,
                            "title": "已执行，但结果未验证",
                            "text": "没有观察到明确的界面变化。请检查目标应用，或让我重试；不会把这次操作标记为已验证完成。",
                            "circle": False,
                            "duration_ms": 10000,
                        }
                    )
                    self.bridge.set_status("已执行 · 结果未验证")
                    emit_step("completed_unverified", verified=False)
                    break
            if defer_speak:
                present_speak()
            if done_flag:
                state["outcome"] = "completed"
                emit_step("completed")
                break
            state["outcome"] = "running"
            emit_step("continue")
        self._finalize_task(state, gen, token)

    # -- TTS ---------------------------------------------------------------
    def _speak(self, text: str) -> None:
        if not text:
            return
        self._kill_tts()
        set_muted = getattr(self.audio, "set_muted", None)
        set_speaking = getattr(self.audio, "set_speaking", None)
        try:
            if sys.platform == "win32":
                safe = text.replace("'", "''")
                cmd = [
                    "powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Speech; "
                    f"(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{safe}')",
                ]
            else:
                cmd = ["/usr/bin/say"]
                voice = CONFIG.tts_voice if hasattr(CONFIG, "tts_voice") else ""
                if voice:
                    cmd += ["-v", voice]
                cmd.append(text)
            if set_speaking is not None:
                set_speaking(True, allow_barge_in=bool(self.call_active and self.awake))
            elif set_muted is not None:
                set_muted(True)
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._tts_proc = proc
            if self.call_active:
                self.bridge.set_status(self._call_idle_status())

            def _finish_audio() -> None:
                if set_speaking is not None:
                    try:
                        set_speaking(False)
                    except Exception:
                        pass
                elif set_muted is not None:
                    try:
                        set_muted(False)
                    except Exception:
                        pass

            def _watch() -> None:
                try:
                    proc.wait()
                except Exception:
                    pass
                finally:
                    if self._tts_proc is proc:
                        self._tts_proc = None
                        _finish_audio()
                        if self.call_active and not self._worker_stop.is_set():
                            self.bridge.set_status(self._call_idle_status())

            threading.Thread(target=_watch, name="dd-tts", daemon=True).start()
        except Exception:
            self._tts_proc = None
            if set_speaking is not None:
                try:
                    set_speaking(False)
                except Exception:
                    pass
            elif set_muted is not None:
                try:
                    set_muted(False)
                except Exception:
                    pass

    def _apply_runtime_settings(self, changes: dict[str, Any]) -> None:
        """Apply settings-panel changes that need controller-side live updates."""
        if "interaction_mode" in changes:
            mode = str(changes.get("interaction_mode") or "chat")
            if mode != "control" and self._has_pending_confirm():
                self._reject_pending_confirm("已切换模式，待确认操作已取消")
            if mode in ("view", "control"):
                self._request_permissions_for_mode(mode)
        if "voice_reply" in changes:
            self._set_voice_reply(bool(changes.get("voice_reply")))
        if "stream_interval_ms" in changes:
            try:
                ms = float(changes.get("stream_interval_ms"))
            except Exception:
                ms = float(CONFIG.stream_interval_ms)
            setter = getattr(self.stream, "set_interval", None)
            if setter is not None:
                try:
                    setter(ms / 1000.0)
                except Exception:
                    pass
            else:
                try:
                    self.stream._interval = max(0.1, ms / 1000.0)
                except Exception:
                    pass
        if "screen_stream_enabled" in changes and not bool(changes.get("screen_stream_enabled")):
            try:
                self.stream.stop()
            except Exception:
                pass

    def _retry_last_task(self) -> bool:
        req = self._last_task_request
        if not isinstance(req, dict) or not str(req.get("text") or "").strip():
            self.bridge.set_status("还没有可重试的任务")
            return False
        if self.busy or self._has_pending_confirm():
            self.bridge.set_status("当前任务正在运行，请先停止或完成后再重试")
            return False
        if self._last_task_outcome == "mode_blocked":
            self._approve_pending_mode_request()
            return True
        text = str(req.get("text") or "")
        meta = {"addressee_hint": "force", "voiceprint_zone": "text"}
        self.task_q.put(("task", text, None, meta))
        self.bridge.set_status("正在重试最近任务…")
        toast = getattr(self.bridge, "show_toast", None)
        if toast is not None:
            try:
                toast("正在重试最近任务…", 2200)
            except Exception:
                pass
        return True

    def enable_session_persistence(self, path: Any | None = None) -> int:
        """Enable local SQLite Agent session history (production entry point)."""
        target = Path(path) if path is not None else (CONFIG.data_dir / "agent_sessions.db")
        loaded = self.agent_runtime.sessions.enable_persistence(target)
        recent = self.agent_runtime.sessions.recent_runs(1)
        if recent:
            self._on_agent_event(recent[-1].run_id, {})
        return loaded

    def _approve_pending_mode_request(self, grant: str | None = None) -> bool:
        req = self._pending_mode_request
        self._pending_mode_request = None
        if not isinstance(req, dict):
            self.bridge.set_status("没有等待本次授权的请求")
            return False
        required = str(req.get("required") or "control")
        if grant is not None and grant != required:
            self._pending_mode_request = req
            needed = "允许本次操作" if required == "control" else "允许本次看屏"
            self.bridge.set_status(f"该请求需要更高权限：请说「{needed}」")
            return False
        chosen = grant or required
        text = str(req.get("text") or "")
        meta = dict(req.get("meta") or {})
        meta["one_shot_mode"] = chosen
        meta["addressee_hint"] = "force"
        meta.pop("force_view", None)
        meta.pop("_emb", None)
        self._request_permissions_for_mode(chosen)
        self.task_q.put(("task", text, None, meta))
        msg = "已允许本次看屏（仅本次，不改变默认模式）" if chosen == "view" else "已允许本次操作（仅本次，不改变默认模式）"
        self.bridge.set_status(msg)
        toast = getattr(self.bridge, "show_toast", None)
        if toast is not None:
            try:
                toast(msg, 2800)
            except Exception:
                pass
        return True

    def _set_interaction_mode(self, mode: str) -> None:
        mode = str(mode or "chat").strip().lower()
        if mode not in ("chat", "view", "control"):
            mode = "chat"
        self._pending_mode_request = None
        if self._has_pending_confirm() and mode != "control":
            self._reject_pending_confirm("已切换模式，待确认操作已取消")
        if mode in ("view", "control"):
            self._request_permissions_for_mode(mode)
        CONFIG.interaction_mode = mode
        try:
            save_prefs({"interaction_mode": mode}, CONFIG.data_dir / "prefs.json")
        except Exception:
            pass
        changes = {"interaction_mode": mode}
        notify = getattr(self.bridge, "notify_settings_changed", None)
        if notify is not None:
            try:
                notify(changes)
            except Exception:
                pass
        msg = {
            "chat": "已切换到对话模式：不看屏、不读 AX、不操作",
            "view": "已切换到看屏模式：可以讲解，但不会执行桌面动作",
            "control": "已切换到操作模式：明确指令可看屏并执行（从下一个任务生效）",
        }[mode]
        self.bridge.set_status(msg)
        toast = getattr(self.bridge, "show_toast", None)
        if toast is not None:
            try:
                toast(msg, 3200)
            except Exception:
                pass

    def _set_voice_reply(self, enabled: bool) -> None:
        enabled = bool(enabled)
        try:
            CONFIG.voice_reply = enabled
        except Exception:
            pass
        if not enabled:
            self._kill_tts()
        msg = f"语音朗读回复已{'开启' if enabled else '关闭'}"
        self.bridge.set_status(msg)
        notify = getattr(self.bridge, "notify_voice_reply", None)
        if notify is not None:
            try:
                notify(enabled)
            except Exception:
                pass
        show_toast = getattr(self.bridge, "show_toast", None)
        if show_toast is not None:
            try:
                show_toast(msg, 2500)
            except Exception:
                pass

    def _kill_tts(self) -> None:
        proc = self._tts_proc
        self._tts_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        set_speaking = getattr(self.audio, "set_speaking", None)
        set_muted = getattr(self.audio, "set_muted", None)
        if set_speaking is not None:
            try:
                set_speaking(False)
            except Exception:
                pass
        elif set_muted is not None:
            try:
                set_muted(False)
            except Exception:
                pass


class _NoopLock:
    pass


def acquire_instance_lock(path: Path) -> Any | None:
    """Prevent two DeepDive clients from fighting over hotkeys/microphone."""
    try:
        import fcntl
    except Exception:
        return _NoopLock()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a+", encoding="utf-8")
    except Exception:
        return _NoopLock()
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            handle.close()
        except Exception:
            pass
        return None
    try:
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
    except Exception:
        pass
    return handle


def release_instance_lock(handle: Any) -> None:
    try:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        handle.close()
    except Exception:
        pass


def _make_tray_icon() -> QIcon:
    """Monochrome whale-tail template icon for menu-bar / system tray."""
    pm = QPixmap()
    try:
        pm.loadFromData(brand.template_png(44), "PNG")
    except Exception:
        pm = QPixmap(44, 44)
        pm.fill(QColor(0, 0, 0))
    return QIcon(pm)


def _make_status_png() -> bytes:
    """Monochrome whale-tail template glyph for the native macOS menu-bar item."""
    try:
        return brand.template_png(44)
    except Exception:
        return b""


def is_status_right_click(event_type: int, button_number: int = 0) -> bool:
    """True for a right-click on the macOS status item (NSEvent type 3/4 or button 1)."""
    try:
        return int(button_number) == 1 or int(event_type) in (3, 4)
    except Exception:
        return False


def main() -> int:
    try:
        import faulthandler

        faulthandler.enable(all_threads=True)
    except Exception:
        pass
    lock_handle = acquire_instance_lock(CONFIG.data_dir / "client.lock")
    if lock_handle is None:
        print("[DeepDive] another instance is already running.", file=sys.stderr)
        return 1
    app = QApplication(sys.argv)
    app.setApplicationName("DeepDive")
    try:
        app.setFont(QFont("PingFang SC", 13))
    except Exception:
        pass
    app.setQuitOnLastWindowClosed(False)
    try:
        from AppKit import NSApplication

        # Accessory app: tray + overlay without a Dock icon stealing focus.
        NSApplication.sharedApplication().setActivationPolicy_(1)
    except Exception:
        pass

    ink_state = InkState()
    bridge = OverlayBridge()
    try:
        refresh_accessibility_settings()
    except Exception:
        pass

    def _on_system_display_changed(*_args: Any) -> None:
        try:
            refresh_accessibility_settings()
        except Exception:
            pass
        try:
            bridge.theme_changed.emit(theme_is_light())
        except Exception:
            pass

    try:
        app.styleHints().colorSchemeChanged.connect(_on_system_display_changed)
    except Exception:
        pass
    a11y_cleanup = None
    try:
        from AppKit import NSNotificationCenter, NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification
        from Foundation import NSOperationQueue

        # Reduce Motion / Reduce Transparency / Increase Contrast changes.
        # The returned PyObjC token is retained by the closure below; the
        # observer is removed on quit so a future refactor of main() cannot
        # leak a dangling callback.
        a11y_observer = NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
            NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification,
            None,
            NSOperationQueue.mainQueue(),
            lambda _note: _on_system_display_changed(),
        )

        def _remove_a11y_observer(*_args: Any, _token: Any = a11y_observer, _center: Any = NSNotificationCenter) -> None:
            try:
                _center.defaultCenter().removeObserver_(_token)
            except Exception:
                pass

        a11y_cleanup = _remove_a11y_observer if a11y_observer is not None else None
    except Exception:
        a11y_cleanup = None
    if a11y_cleanup is not None:
        try:
            app.aboutToQuit.connect(a11y_cleanup)
        except Exception:
            a11y_cleanup = None
    overlay = OverlayWindow(ink_state, bridge, show_status=False, connect_status_toggle=False)
    stop_button = StopButtonWindow(bridge)
    confirm_bar = ConfirmBarWindow(bridge)
    dock = CommandDockWindow(bridge)
    permission_window = PermissionGuideWindow(bridge)
    control_center = ControlCenterWindow(bridge)
    hub = DeepDiveHub(bridge)
    call_window = CallWindow(bridge)
    overlay.show()
    if bool(getattr(CONFIG, "show_control_bar", True)):
        dock.show()

    controller = DeepDiveController(bridge, ink_state)
    try:
        controller.enable_session_persistence()
    except Exception:
        log.exception("agent session persistence unavailable")
    controller.on_permission_required = lambda: bridge.send_hub_action("permissions")
    controller.on_model_config_required = lambda: bridge.request_model_config()
    bridge.quit_requested.connect(app.quit)
    try:
        pref_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Preferences), control_center)
        pref_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        pref_shortcut.activated.connect(bridge.request_settings)
    except Exception:
        pass

    def _on_global_hub_action(name: str) -> None:
        if name == "permissions":
            permission_window.show_guide()

    if hasattr(bridge, "hub_action"):
        bridge.hub_action.connect(_on_global_hub_action)

    tray = None
    status_item = None
    status_target = None

    def _setup_menu_bar_item() -> None:
        nonlocal tray, status_item, status_target
        # Native NSStatusItem on macOS (created after the event loop starts;
        # creating it before app.exec leaves it unplaced on macOS 26).
        if sys.platform == "darwin":
            try:
                import objc
                from AppKit import NSImage, NSImageOnly, NSObject, NSStatusBar, NSVariableStatusItemLength
                from Foundation import NSData

                class _HubTarget(NSObject):
                    def initWithHub_control_quit_(self, h, control, quit_cb):
                        self = objc.super(_HubTarget, self).init()
                        if self is None:
                            return None
                        self._hub = h
                        self._control = control
                        self._quit_cb = quit_cb
                        self._menu = None
                        return self

                    def _toggle_hub(self, sender):
                        rect = None
                        try:
                            win = sender.window() if sender is not None else None
                            fr = win.frame() if win is not None else None
                            if fr is not None:
                                rect = QRect(
                                    int(fr.origin.x),
                                    int(fr.origin.y),
                                    int(fr.size.width),
                                    int(fr.size.height),
                                )
                        except Exception:
                            rect = None
                        try:
                            self._hub.toggle_from_tray(rect)
                        except Exception:
                            pass

                    def _popup_menu(self, sender):
                        try:
                            from AppKit import NSMenu, NSMenuItem, NSEvent

                            menu = NSMenu.alloc().init()
                            menu.setAutoenablesItems_(False)
                            item_hub = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("打开 Hub", "showHub:", "")
                            item_hub.setTarget_(self)
                            menu.addItem_(item_hub)
                            item_cp = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("设置", "openControlPanel:", ",")
                            item_cp.setTarget_(self)
                            menu.addItem_(item_cp)
                            menu.addItem_(NSMenuItem.separatorItem())
                            item_quit = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("退出 DeepDive", "quitDeepDive:", "q")
                            item_quit.setTarget_(self)
                            menu.addItem_(item_quit)
                            self._menu = menu
                            try:
                                menu.popUpMenuPositioningItem_atLocation_inView_(None, NSEvent.mouseLocation(), None)
                            except Exception:
                                sender.popUpStatusItemMenu_(menu)
                        except Exception:
                            log.exception("failed to show status context menu")

                    def toggleHub_(self, sender):
                        try:
                            from AppKit import NSApp, NSEvent
                            evt = NSApp.currentEvent()
                            etype = int(evt.type()) if evt is not None else 0
                            bnum = int(evt.buttonNumber()) if evt is not None else 0
                            if is_status_right_click(etype, bnum):
                                self._popup_menu(sender)
                                return
                        except Exception:
                            pass
                        self._toggle_hub(sender)

                    def showHub_(self, sender):
                        try:
                            self._hub.toggle_from_tray(None)
                        except Exception:
                            pass

                    def openControlPanel_(self, sender):
                        try:
                            self._control.show_settings()
                        except Exception:
                            pass

                    def quitDeepDive_(self, sender):
                        try:
                            self._quit_cb()
                        except Exception:
                            pass

                # macOS 26 positions new status items in the hidden overflow section
                # by default; set a visible preferred position unless the user has
                # already saved one, and clear any persisted hidden flag.
                # macOS 26: status items tracked as the generic "Item-0" identity can
                # be permanently hidden (and require Menu Bar permission). Give our
                # item a dedicated autosave name for a fresh tracking identity and
                # set it to a visible preferred position on first run.
                status_name = os.environ.get("DEEPDIVE_STATUS_NAME", "DeepDiveMain")
                try:
                    from AppKit import NSUserDefaults

                    ud = NSUserDefaults.standardUserDefaults()
                    for vk in (
                        f"NSStatusItem Visible {status_name}",
                        f"NSStatusItem VisibleCC {status_name}",
                    ):
                        ud.setBool_forKey_(True, vk)
                    for pk in (
                        f"NSStatusItem Preferred Position {status_name}",
                        f"NSStatusItem Preferred PositionCC {status_name}",
                    ):
                        if ud.objectForKey_(pk) is None:
                            ud.setDouble_forKey_(330.0, pk)
                    ud.synchronize()
                except Exception:
                    pass
                status_target = _HubTarget.alloc().initWithHub_control_quit_(
                    hub, control_center, bridge.quit_requested.emit
                )
                status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(
                    NSVariableStatusItemLength
                )
                try:
                    status_item.setAutosaveName_(status_name)
                except Exception:
                    pass
                try:
                    status_item.setVisible_(True)
                except Exception:
                    pass
                btn = status_item.button()
                if btn is not None:
                    png = _make_status_png()
                    data = NSData.dataWithBytes_length_(png, len(png))
                    img = NSImage.alloc().initWithData_(data)
                    if img is not None:
                        img.setSize_((22.0, 22.0))
                        img.setTemplate_(True)
                        btn.setImage_(img)
                        btn.setImagePosition_(NSImageOnly)
                    btn.setToolTip_("DeepDive 深潜 · 左键打开 Hub · 右键菜单")
                    btn.setTarget_(status_target)
                    btn.setAction_("toggleHub:")
                    try:
                        from AppKit import NSEventMaskLeftMouseUp, NSEventMaskRightMouseUp

                        btn.sendActionOn_(NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp)
                    except Exception:
                        pass
                    def _log_status_item() -> None:
                        try:
                            from AppKit import NSBundle, NSProcessInfo

                            win = btn.window()
                            log.info(
                                "status item: bundle=%s proc=%s visible=%s frame=%s",
                                NSBundle.mainBundle().bundleIdentifier(),
                                NSProcessInfo.processInfo().processName(),
                                status_item.isVisible(),
                                win.frame() if win is not None else None,
                            )
                        except Exception:
                            pass

                    QTimer.singleShot(1000, _log_status_item)
            except Exception:
                log.exception("failed to create native status item; falling back to QSystemTrayIcon")
                status_item = None

        if status_item is None:
            tray = QSystemTrayIcon(_make_tray_icon(), app)
            tray.setToolTip("DeepDive 深潜")
            tray_menu = QMenu()
            act_hub = tray_menu.addAction("打开 Hub")
            act_hub.triggered.connect(lambda *_: hub.toggle_from_tray(tray.geometry()))
            act_cp = tray_menu.addAction("控制面板")
            act_cp.triggered.connect(lambda *_: control_center.show_settings())
            tray_menu.addSeparator()
            act_quit = tray_menu.addAction("退出 DeepDive")
            act_quit.triggered.connect(lambda *_: bridge.quit_requested.emit())
            tray.setContextMenu(tray_menu)
            tray._ctx_menu = tray_menu

            def _tray_activated(reason: Any) -> None:
                try:
                    R = QSystemTrayIcon.ActivationReason
                    if reason in (R.Trigger, R.DoubleClick):
                        hub.toggle_from_tray(tray.geometry())
                except Exception:
                    pass

            tray.activated.connect(_tray_activated)
            tray.show()
    try:
        bridge.show_toast("DeepDive 已启动 · 点击菜单栏图标打开 Hub · 右键可退出", 2800)
    except Exception:
        pass

    controller.start()
    controller._emit_usage_stats()
    QTimer.singleShot(1500, _setup_menu_bar_item)
    if os.environ.get("DEEPDIVE_SHOW_HUB") == "1":
        QTimer.singleShot(700, lambda: hub.show_hub(None))
    if os.environ.get("DEEPDIVE_SHOW_PERMISSIONS") == "1":
        QTimer.singleShot(700, permission_window.show_guide)
    if os.environ.get("DEEPDIVE_SHOW_CALL") == "1":
        QTimer.singleShot(700, lambda: bridge.send_hub_action("call_start"))
    if os.environ.get("DEEPDIVE_SHOW_CONTROL") == "1":
        QTimer.singleShot(700, lambda: bridge.request_model_config())

    cleaned = {"done": False}

    def _cleanup() -> None:
        if cleaned["done"]:
            return
        cleaned["done"] = True
        try:
            controller.stop()
        except Exception:
            pass
        try:
            if tray is not None:
                tray.hide()
        except Exception:
            pass
        for w in (
            overlay,
            stop_button,
            confirm_bar,
            dock,
            permission_window,
            control_center,
            hub,
            call_window,
        ):
            try:
                w.hide()
            except Exception:
                pass
        release_instance_lock(lock_handle)
        gw_pid = os.environ.get("DEEPDIVE_GATEWAY_PID", "")
        if gw_pid.isdigit():
            try:
                os.kill(int(gw_pid), signal.SIGTERM)
            except Exception:
                pass

    app.aboutToQuit.connect(_cleanup)
    rc = app.exec()
    _cleanup()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    # Skip Python/PySide interpreter teardown on exit: PySide6 6.12 can race a
    # main-thread QTimer destructor against worker-thread Python GC cleanup of
    # signal slots (SIGSEGV on quit). All resources are stopped/closed above.
    os._exit(int(rc))


if __name__ == "__main__":
    raise SystemExit(main())
