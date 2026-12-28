"""DeepDive macOS client — full-duplex voice + vision desktop co-pilot."""
from __future__ import annotations

import json
import logging
import queue
import re
import subprocess
import sys
import threading
import time
from typing import Any

import httpx
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from ..config import CONFIG
from ..prompts import is_annotate_only
from .audio import AudioEngine, Transcript
from .ax import collect_context, frontmost_app, is_trusted, list_open_windows
from .capture import capture_jpeg, get_screen_size
from .executor import MacExecutor
from .hotkeys import GlobalHotkeys, MouseTakeoverMonitor
from .memory import MemoryStore
from .overlay import InkState, OverlayBridge, OverlayWindow, StopButtonWindow, TextInputWindow

log = logging.getLogger("deepdive.client")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

STOP_PHRASES = ("停", "停下", "停止", "停一下", "别动", "不要动", "取消", "算了", "stop", "cancel")
STEER_CUES = (
    "不对", "错了", "不是", "改成", "换一个", "换一下", "别点", "不要点", "点错了",
    "重新", "应该", "回到", "别打开", "不用了",
)
CONFIRM_WORDS = ("确认", "继续", "可以", "好的", "执行", "同意", "确定", "确认执行")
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


def is_filler_text(text: str) -> bool:
    s = _squash(text)
    return len(s) <= 4 and (s in FILLER_WORDS or len(s) <= 1)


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


def is_confirm_text(text: str) -> bool:
    s = _squash(text)
    if not s:
        return False
    return any(s == w or s.startswith(w) for w in CONFIRM_WORDS) and len(s) <= 8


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

    def health(self) -> dict[str, Any]:
        r = self._client.get(f"{self.base_url}/api/health", headers=self._headers(), timeout=5.0)
        r.raise_for_status()
        return r.json()

    def plan(self, payload: dict[str, Any], timeout: float = 75.0) -> dict[str, Any]:
        r = self._client.post(f"{self.base_url}/api/plan", json=payload, headers=self._headers(), timeout=timeout)
        if r.status_code != 200:
            detail = ""
            try:
                detail = str(r.json().get("detail", ""))
            except Exception:
                detail = r.text[:200]
            raise RuntimeError(f"gateway HTTP {r.status_code}: {detail[:300]}")
        return r.json()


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

        self.event_q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.task_q: queue.Queue[tuple[str, str, Any]] = queue.Queue()
        self._steering_lock = threading.Lock()
        self._steering: list[str] = []
        self._stop_requested = threading.Event()
        self._worker_stop = threading.Event()
        self.busy = False
        self.pen_mode = False
        self.awake = CONFIG.start_awake
        self.pending_sensitive: list[dict[str, Any]] | None = None
        self._pending_confirm_state: dict[str, Any] | None = None
        self.memory = MemoryStore()
        self.history: list[str] = []
        self._tts_proc: subprocess.Popen | None = None
        self._last_stop_ts = 0.0
        self._last_escape_ts = 0.0
        self._last_ai_ts = 0.0
        self._last_ai_said = ""
        self._last_mouse_pos: tuple[float, float] | None = None
        self._threads: list[threading.Thread] = []

        self.audio = AudioEngine(
            on_partial=lambda t: self.event_q.put(("partial", t)),
            on_final=lambda tr: self.event_q.put(("final", tr)),
            on_state=lambda s: self.event_q.put(("audio_state", s)),
            start_awake=CONFIG.start_awake,
        )
        self.hotkeys = GlobalHotkeys(
            on_pen=lambda: self.event_q.put(("pen", None)),
            on_escape=lambda: self.event_q.put(("escape", None)),
            on_awake=lambda: self.event_q.put(("awake", None)),
            on_text=lambda: self.event_q.put(("text_input", None)),
            on_error=lambda e: log.warning("hotkeys: %s", e),
        )
        self.mouse_monitor = MouseTakeoverMonitor(
            on_move=lambda x, y: self.event_q.put(("mouse_move", (x, y))),
            on_error=lambda e: log.warning("mouse monitor: %s", e),
        )

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self.audio.start()
        for target, name in ((self._event_loop, "dd-events"), (self._worker_loop, "dd-worker")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        self.hotkeys.start()
        self.mouse_monitor.start()
        self.bridge.stop_requested.connect(lambda: self.event_q.put(("escape", None)))
        self.bridge.text_submitted.connect(lambda t: self.event_q.put(("text", t)))
        threading.Thread(target=self._startup_checks, name="dd-startup", daemon=True).start()

    def stop(self) -> None:
        self._worker_stop.set()
        self._stop_requested.set()
        self.executor.cancel()
        self.audio.stop()
        self.hotkeys.stop()
        self.mouse_monitor.stop()
        self._kill_tts()

    def _startup_checks(self) -> None:
        # gateway health
        try:
            h = self.client.health()
            if not h.get("api_configured"):
                self.bridge.show_callout(
                    {
                        "x": 520,
                        "y": 360,
                        "title": "DeepDive 需要配置模型",
                        "text": "请在 .env 填入 DEEPDIVE_API_BASE / DEEPDIVE_API_KEY / DEEPDIVE_MODEL，然后重启网关与客户端。",
                        "circle": False,
                        "duration_ms": 16000,
                    }
                )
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
        # model / permission hints
        if not self.audio.engine.ready:
            self.bridge.set_status("缺少端侧语音模型：运行 scripts/download_models.py")
        missing: list[str] = []
        if not is_trusted():
            missing.append("辅助功能（Accessibility）")
            log.warning("Accessibility permission not granted: AX tree + global hotkeys + input control may be limited")
        try:
            from Quartz import CGPreflightScreenCaptureAccess

            if not CGPreflightScreenCaptureAccess():
                missing.append("屏幕录制")
        except Exception:
            pass
        if missing:
            self.bridge.show_callout(
                {
                    "x": 520,
                    "y": 360,
                    "title": "DeepDive 需要系统授权",
                    "text": "请在「系统设置 → 隐私与安全性」中给终端 / Python 开启："
                    + "、".join(missing)
                    + "。授权后请重启 DeepDive；未授权时对应能力会降级或不可用。",
                    "circle": False,
                    "duration_ms": 20000,
                }
            )

    # -- executor callbacks ------------------------------------------------
    def _on_callout(self, data: dict[str, Any]) -> None:
        self.bridge.show_callout(data)

    def _on_annotate(self, data: dict[str, Any]) -> None:
        self.bridge.show_annotation(data)

    def _on_draw(self, data: dict[str, Any]) -> None:
        self.bridge.show_drawing(data)

    # -- event loop (audio / hotkey events) --------------------------------
    def _event_loop(self) -> None:
        while not self._worker_stop.is_set():
            try:
                kind, payload = self.event_q.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                if kind == "partial":
                    self._handle_partial(str(payload))
                elif kind == "final":
                    self._handle_final(payload)
                elif kind == "text":
                    self._handle_user_text(str(payload), None, "text")
                elif kind == "text_input":
                    self.bridge.request_text_input()
                elif kind == "mouse_move":
                    self._handle_mouse_move(payload)
                elif kind == "audio_state":
                    self._handle_audio_state(str(payload))
                elif kind == "pen":
                    self._handle_pen()
                elif kind == "escape":
                    self._handle_escape()
                elif kind == "awake":
                    self._handle_awake()
            except Exception:
                log.exception("event handler error (%s)", kind)

    def _handle_partial(self, text: str) -> None:
        if self.busy and is_stop_text(text):
            self._request_stop("语音打断")
            return
        if not self.busy and text.strip():
            self.bridge.set_status(f"正在听：{text.strip()[-18:]}")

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

    def _handle_final(self, tr: Transcript) -> None:
        if not tr.voiceprint_pass:
            self.bridge.set_status("声纹不匹配，已忽略")
            return
        self._handle_user_text((tr.text or "").strip(), tr.embedding, tr.voiceprint_zone)

    def _handle_user_text(self, text: str, emb: Any = None, zone: str = "text") -> None:
        if not text:
            return
        meta = self._build_addressee_meta(text, zone)
        if self.busy:
            if is_stop_text(text):
                self._request_stop("语音停止" if zone != "text" else "文字停止")
                return
            if is_steer_text(text):
                with self._steering_lock:
                    self._steering.append(text)
                # cut the current batch short so the next planning step obeys the correction
                self.executor.abort_event.set()
                self.bridge.set_status(f"收到纠偏：{text[:16]}")
                if emb is not None:
                    self.audio.confirm_owner(emb)
                return
            # queue the next task while the current one finishes (full-duplex)
            self.task_q.put(("task", text, emb, meta))
            self.bridge.set_status(f"已排队：{text[:18]}")
            if emb is not None:
                self.audio.confirm_owner(emb)
            return
        # idle
        if self.pending_sensitive is not None and is_confirm_text(text):
            self.task_q.put(("confirm", text, emb, meta))
            self.bridge.set_status("确认执行…")
            if emb is not None:
                self.audio.confirm_owner(emb)
            return
        # L2 fast filter: ignore short conversational filler outside the 15s dialogue window
        if zone != "text" and is_filler_text(text) and not meta.get("recent_turn"):
            self.bridge.set_status("忽略闲聊")
            return
        self.task_q.put(("task", text, emb, meta))
        if emb is not None:
            self.audio.confirm_owner(emb)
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
        if self.executor.recent_synthetic(0.25):
            return
        if abs(x - last[0]) + abs(y - last[1]) >= 4.0:
            self._request_stop("用户接管鼠标")
            self.bridge.set_status("已交还控制权")

    def _handle_audio_state(self, state: str) -> None:
        if state.startswith("audio-error"):
            self.bridge.set_status(state[:40])
            return
        if self.busy:
            return
        if state == "speech":
            self.bridge.set_status("DeepDive 正在听…")
        elif state == "listening":
            self.bridge.set_status("DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)")
        elif state == "sleeping":
            self.bridge.set_status("DeepDive 已休眠 (⌥S 唤醒)")

    def _handle_pen(self) -> None:
        self.pen_mode = not self.pen_mode
        if self.pen_mode and not self.audio.awake:
            self.audio.set_awake(True)
            self.awake = True
        self.bridge.set_pen_mode(self.pen_mode)
        if not self.pen_mode and not self.busy:
            self.bridge.set_status("DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)")

    def _handle_escape(self) -> None:
        now = time.monotonic()
        double_escape = (now - self._last_escape_ts) < 0.6
        self._last_escape_ts = now
        if self.pen_mode:
            self.pen_mode = False
            self.bridge.set_pen_mode(False)
        self.bridge.clear_annotations()
        self._kill_tts()
        self.pending_sensitive = None
        self._pending_confirm_state = None
        if self.busy:
            self._request_stop("Esc")
        else:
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
            self.audio.set_awake(False)
            self.awake = False
            self.bridge.set_status("DeepDive 已休眠 (⌥S 唤醒)")

    def _handle_awake(self) -> None:
        self._kill_tts()
        awake = self.audio.toggle_awake()
        self.awake = awake
        if not awake:
            # Ending the session also stops any in-flight task and clears queues.
            self.pending_sensitive = None
            self._pending_confirm_state = None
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
            self.bridge.set_status("DeepDive 已休眠 (⌥S 唤醒)")
            return
        self.bridge.set_status("DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)")

    def _request_stop(self, reason: str = "") -> None:
        self._last_stop_ts = time.monotonic()
        self._stop_requested.set()
        self.executor.cancel()
        self._kill_tts()
        with self._steering_lock:
            self._steering.clear()
        try:
            while True:
                self.task_q.get_nowait()
        except queue.Empty:
            pass
        self.bridge.clear_annotations()
        self.bridge.set_status("已停止")
        if reason:
            log.info("stop requested: %s", reason)

    # -- worker ------------------------------------------------------------
    def _worker_loop(self) -> None:
        while not self._worker_stop.is_set():
            try:
                item = self.task_q.get(timeout=0.08)
            except queue.Empty:
                continue
            kind, text, emb, meta = item
            self.busy = True
            self._stop_requested.clear()
            self.executor.reset_abort()
            self.bridge.set_busy(True)
            try:
                if kind == "confirm":
                    self._run_confirm()
                else:
                    self._run_task(text, meta or {})
            except Exception as e:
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
            finally:
                self.busy = False
                self._stop_requested.clear()
                self.bridge.set_busy(False)
                self.executor.release_all()
                self.executor.reset_abort()
                with self._steering_lock:
                    self._steering.clear()
                awaiting_confirm = self.pending_sensitive is not None or self._pending_confirm_state is not None
                if not awaiting_confirm:
                    self.bridge.clear_annotations()
                    self.ink_state.clear()
                if not self._worker_stop.is_set():
                    if awaiting_confirm:
                        self.bridge.set_status("等待确认：说「确认」或按 Esc 取消")
                    else:
                        self.bridge.set_status("DeepDive 聆听中" if self.awake else "DeepDive 已休眠")

    def _record_memory(self, state: dict[str, Any]) -> None:
        if not state.get("addressed_once") or self.memory is None:
            return
        try:
            hist = state.get("hist") or []
            actions_txt = " | ".join(hist[-4:])
            summary = state.get("last_summary") or (hist[-1] if hist else "")
            self.memory.add_event(
                user_text=str(state.get("text", "")),
                app=str(state.get("last_app", "")),
                window=str(state.get("last_title", "")),
                summary=str(summary),
                actions=actions_txt,
            )
        except Exception:
            pass

    def _run_confirm(self) -> None:
        actions = self.pending_sensitive or []
        pstate = self._pending_confirm_state
        self.pending_sensitive = None
        self._pending_confirm_state = None
        if not actions:
            self.bridge.set_status("没有待确认的操作")
            return
        sw, sh = get_screen_size()
        self.bridge.set_status("DeepDive 执行已确认操作…")
        results = self.executor.execute_batch(actions, sw, sh)
        desc = ", ".join(f"{r['act']}:{'ok' if r['ok'] else r['error']}" for r in results)
        if pstate is None:
            self.history.append("确认执行: " + desc)
            self.history = self.history[-8:]
            return
        pstate["hist"].append("确认执行: " + desc)
        if pstate.get("was_done", True):
            self.history = pstate["hist"][-8:]
            self._record_memory(pstate)
            return
        # Sensitive action was only one step of a multi-step goal: keep going.
        self._plan_loop(pstate, start_step=int(pstate.get("next_step", 2)))
        self.history = pstate["hist"][-8:]

    def _run_task(self, text: str, meta: dict[str, Any] | None = None) -> None:
        meta = dict(meta or {})
        self.pending_sensitive = None
        self._pending_confirm_state = None
        state: dict[str, Any] = {
            "text": text,
            "meta": meta,
            "mode": "annotate" if is_annotate_only(text) else "control",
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
        }
        self._plan_loop(state, start_step=1)
        self.history = state["hist"][-8:]

    def _plan_loop(self, state: dict[str, Any], start_step: int = 1) -> None:
        text = str(state["text"])
        meta = dict(state.get("meta") or {})
        mode = str(state.get("mode") or "control")
        hist: list[str] = state["hist"]

        for step in range(max(1, int(start_step)), max(1, CONFIG.max_steps) + 1):
            if self._stop_requested.is_set():
                break
            self.executor.reset_abort()
            with self._steering_lock:
                live = list(self._steering)
                self._steering.clear()
            if live:
                self.bridge.set_status(f"执行纠偏：{live[-1][:16]}")

            # Ink may be added mid-task; always reflect the latest strokes.
            draw_ink = bool(self.ink_state)
            try:
                frame_b64, sw, sh, _ = capture_jpeg(
                    strokes=self.ink_state.snapshot(),
                    before=self.bridge.hide_overlay,
                    after=self.bridge.show_overlay,
                )
            except Exception as e:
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
                return
            self.executor.set_screen(sw, sh)
            ctx = collect_context(mode=mode)
            ctx["mode"] = mode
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
                "user_drew_ink": draw_ink,
                "stuck_hint": str(state.get("stuck_hint") or ""),
            }
            self.bridge.set_status("DeepDive 思考中…")
            try:
                resp = self.client.plan(payload, timeout=80.0)
            except Exception as e:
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
                return
            resp.pop("_latency_ms", None)
            if not resp.get("addressed", True):
                hist.append(f"用户: {text} -> 未对你说话({str(resp.get('reason', ''))[:24]})")
                break
            state["addressed_once"] = True
            self._last_ai_ts = time.monotonic()
            self._last_ai_said = (str(resp.get("explanation") or "") or str(resp.get("speak") or "") or text)[:80]
            state["last_app"] = str(ctx.get("foreground_app") or "")
            state["last_title"] = str(ctx.get("foreground_title") or "")
            state["last_summary"] = (
                str(resp.get("explanation") or "") or str(resp.get("speak") or "") or text
            )[:160]
            state["plan"] = [str(x) for x in (resp.get("plan") or state["plan"])][:6]
            state["completed"] = [str(x) for x in (resp.get("completed") or state["completed"])][:6]
            speak = str(resp.get("speak") or "").strip()
            if speak:
                self.bridge.set_status(speak[:28])
                self.bridge.show_toast(speak, 3500)
                if CONFIG.voice_reply:
                    self._speak(speak)
            actions = resp.get("actions") or []
            if resp.get("sensitive") and actions:
                self.pending_sensitive = actions
                card = str(resp.get("explanation") or f"{speak or '这个操作有风险'}。确认执行请说「确认」，取消按 Esc。")[:200]
                self.bridge.show_callout(
                    {"x": 500, "y": 380, "title": "需要确认", "text": card, "circle": False, "duration_ms": 14000}
                )
                hist.append(f"用户: {text} -> 等待确认({len(actions)} actions)")
                state["was_done"] = bool(resp.get("done", True))
                state["next_step"] = step + 1
                self._pending_confirm_state = state
                return
            if actions:
                self.bridge.set_status("DeepDive 执行中…")
                sig = json.dumps(actions, sort_keys=True, ensure_ascii=False)
                if sig == state.get("last_sig"):
                    state["repeat_count"] = int(state.get("repeat_count", 0)) + 1
                else:
                    state["last_sig"] = sig
                    state["repeat_count"] = 1
                if int(state.get("repeat_count", 0)) >= 3:
                    state["stuck_hint"] = "连续多次相同动作未完成，请立即换策略或结束。"
                results = self.executor.execute_batch(actions, sw, sh)
                acts_desc = ", ".join(
                    f"{r.get('act')}:{'ok' if r.get('ok') else (r.get('error') or 'failed')}" for r in results
                )
                hist.append(f"步骤{step}: {acts_desc}")
            else:
                hist.append(f"步骤{step}: 无动作 speak={speak[:30]}")
            if self._stop_requested.is_set():
                break
            if actions and not bool(resp.get("done", True)):
                # Let the UI settle before the next fresh frame, but cut short on stop/steering.
                # App launches / window switches need a little extra time to appear.
                acts = {str(a.get("act", "")) for a in actions}
                settle_s = 0.55 if acts & {"open_app", "focus_window"} else 0.30
                settle_end = time.monotonic() + settle_s
                while time.monotonic() < settle_end:
                    if self._stop_requested.is_set() or self.executor.abort_event.is_set():
                        break
                    time.sleep(0.03)
            if bool(resp.get("done", True)):
                break
        self._record_memory(state)

    # -- TTS ---------------------------------------------------------------
    def _speak(self, text: str) -> None:
        if not text:
            return
        self._kill_tts()
        try:
            cmd = ["/usr/bin/say"]
            voice = CONFIG.tts_voice if hasattr(CONFIG, "tts_voice") else ""
            if voice:
                cmd += ["-v", voice]
            cmd.append(text)
            self._tts_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            self._tts_proc = None

    def _kill_tts(self) -> None:
        proc = self._tts_proc
        self._tts_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass


def _make_tray_icon() -> QIcon:
    pm = QPixmap(44, 44)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(58, 124, 255))
    p.drawEllipse(2, 2, 40, 40)
    p.setBrush(QColor(255, 255, 255))
    font = QFont("Helvetica", 22)
    font.setBold(True)
    p.setFont(font)
    p.drawText(pm.rect(), Qt.AlignCenter, "D")
    p.end()
    return QIcon(pm)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("DeepDive")
    app.setQuitOnLastWindowClosed(False)
    try:
        from AppKit import NSApplication

        # Accessory app: tray + overlay without a Dock icon stealing focus.
        NSApplication.sharedApplication().setActivationPolicy_(1)
    except Exception:
        pass

    ink_state = InkState()
    bridge = OverlayBridge()
    overlay = OverlayWindow(ink_state, bridge, show_status=CONFIG.show_status)
    stop_button = StopButtonWindow(bridge)
    text_input = TextInputWindow(bridge)
    overlay.show()

    controller = DeepDiveController(bridge, ink_state)

    # tray menu
    tray = QSystemTrayIcon(_make_tray_icon(), app)
    tray.setToolTip("DeepDive 深潜")
    menu = QMenu()
    act_awake = menu.addAction("唤醒 / 休眠  (⌥S)")
    act_pen = menu.addAction("圈选模式  (⌥D)")
    act_text = menu.addAction("文字指令  (⌥T)")
    act_clear = menu.addAction("清除 / 停止  (Esc)")
    menu.addSeparator()
    act_quit = menu.addAction("退出 DeepDive")
    act_awake.triggered.connect(lambda: controller.event_q.put(("awake", None)))
    act_pen.triggered.connect(lambda: controller.event_q.put(("pen", None)))
    act_text.triggered.connect(lambda: controller.event_q.put(("text_input", None)))
    act_clear.triggered.connect(lambda: controller.event_q.put(("escape", None)))
    act_quit.triggered.connect(app.quit)
    tray.setContextMenu(menu)

    def _tray_activated(reason: Any) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            controller.event_q.put(("awake", None))

    tray.activated.connect(_tray_activated)
    tray.show()

    controller.start()

    def _cleanup() -> None:
        controller.stop()
        tray.hide()

    app.aboutToQuit.connect(_cleanup)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
