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
from ..prompts import is_annotate_only, is_explain_request, should_use_planning_mode
from .audio import AudioEngine, Transcript
from .ax import collect_context, is_trusted
from .capture import capture_jpeg, get_screen_size
from .executor import MacExecutor
from .hotkeys import GlobalHotkeys
from .overlay import InkState, OverlayBridge, OverlayWindow

log = logging.getLogger("deepdive.client")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

STOP_PHRASES = ("停", "停下", "停止", "停一下", "别动", "不要动", "取消", "算了", "stop", "cancel")
STEER_CUES = (
    "不对", "错了", "不是", "改成", "换一个", "换一下", "别点", "不要点", "点错了",
    "重新", "应该", "回到", "别打开", "不用了",
)
CONFIRM_WORDS = ("确认", "继续", "可以", "好的", "执行", "同意", "确定", "确认执行")


def _squash(text: str) -> str:
    return re.sub(r"[\s，。,.!！?？~、：:；;\"'“”‘’]", "", (text or "").lower())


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
        self.executor = MacExecutor(on_callout=self._on_callout, on_annotate=self._on_annotate)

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
        self.history: list[str] = []
        self._tts_proc: subprocess.Popen | None = None
        self._last_stop_ts = 0.0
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
            on_error=lambda e: log.warning("hotkeys: %s", e),
        )

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self.audio.start()
        for target, name in ((self._event_loop, "dd-events"), (self._worker_loop, "dd-worker")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        self.hotkeys.start()
        threading.Thread(target=self._startup_checks, name="dd-startup", daemon=True).start()

    def stop(self) -> None:
        self._worker_stop.set()
        self._stop_requested.set()
        self.executor.cancel()
        self.audio.stop()
        self.hotkeys.stop()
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
        if not is_trusted():
            log.warning("Accessibility permission not granted: AX tree + global hotkeys + input control may be limited")

    # -- executor callbacks ------------------------------------------------
    def _on_callout(self, data: dict[str, Any]) -> None:
        self.bridge.show_callout(data)

    def _on_annotate(self, data: dict[str, Any]) -> None:
        self.bridge.show_annotation(data)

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

    def _handle_final(self, tr: Transcript) -> None:
        if not tr.voiceprint_pass:
            self.bridge.set_status("声纹不匹配，已忽略")
            return
        text = (tr.text or "").strip()
        if not text:
            return
        if self.busy:
            if is_stop_text(text):
                self._request_stop("语音停止")
                return
            if is_steer_text(text):
                with self._steering_lock:
                    self._steering.append(text)
                # cut the current batch short so the next planning step obeys the correction
                self.executor.abort_event.set()
                self.bridge.set_status(f"收到纠偏：{text[:16]}")
                self.audio.confirm_owner(tr.embedding)
                return
            # queue the next task while the current one finishes (full-duplex)
            self.task_q.put(("task", text, tr.embedding))
            self.bridge.set_status(f"已排队：{text[:18]}")
            self.audio.confirm_owner(tr.embedding)
            return
        # idle
        if self.pending_sensitive is not None and is_confirm_text(text):
            self.task_q.put(("confirm", text, tr.embedding))
            self.bridge.set_status("确认执行…")
            self.audio.confirm_owner(tr.embedding)
            return
        self.task_q.put(("task", text, tr.embedding))
        self.audio.confirm_owner(tr.embedding)
        self.bridge.set_status(f"收到：{text[:20]}")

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
        if self.pen_mode:
            self.pen_mode = False
            self.bridge.set_pen_mode(False)
        self.bridge.clear_annotations()
        self._kill_tts()
        self.pending_sensitive = None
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

    def _handle_awake(self) -> None:
        self._kill_tts()
        awake = self.audio.toggle_awake()
        self.awake = awake
        self.bridge.set_status("DeepDive 聆听中 (⌥D 圈选 · ⌥S 休眠)" if awake else "DeepDive 已休眠 (⌥S 唤醒)")

    def _request_stop(self, reason: str = "") -> None:
        now = time.monotonic()
        if now - self._last_stop_ts < 0.35:
            return
        self._last_stop_ts = now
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
            kind, text, emb = item
            self.busy = True
            self._stop_requested.clear()
            self.executor.reset_abort()
            try:
                if kind == "confirm":
                    self._run_confirm()
                else:
                    self._run_task(text)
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
                self.executor.release_all()
                self.executor.reset_abort()
                with self._steering_lock:
                    self._steering.clear()
                self.bridge.clear_annotations()
                self.ink_state.clear()
                if not self._worker_stop.is_set():
                    self.bridge.set_status("DeepDive 聆听中" if self.awake else "DeepDive 已休眠")

    def _run_confirm(self) -> None:
        actions = self.pending_sensitive or []
        self.pending_sensitive = None
        if not actions:
            self.bridge.set_status("没有待确认的操作")
            return
        sw, sh = get_screen_size()
        self.bridge.set_status("DeepDive 执行已确认操作…")
        results = self.executor.execute_batch(actions, sw, sh)
        self.history.append("确认执行: " + ", ".join(f"{r['act']}:{'ok' if r['ok'] else r['error']}" for r in results))
        self.history = self.history[-8:]

    def _run_task(self, text: str) -> None:
        self.pending_sensitive = None
        draw_ink = bool(self.ink_state)
        annotate_only = is_annotate_only(text)
        mode = "annotate" if annotate_only else "control"
        hist = list(self.history[-5:])
        plan: list[str] = []
        completed: list[str] = []
        stuck_hint = ""
        last_sig = ""
        repeat_count = 0

        for step in range(1, max(1, CONFIG.max_steps) + 1):
            if self._stop_requested.is_set():
                break
            self.executor.reset_abort()
            with self._steering_lock:
                live = list(self._steering)
                self._steering.clear()
            if live:
                self.bridge.set_status(f"执行纠偏：{live[-1][:16]}")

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
                "goal_plan": plan,
                "goal_completed": completed,
                "live_steering": live,
                "addressee_hint": "force",
                "user_drew_ink": draw_ink,
                "stuck_hint": stuck_hint,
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
            plan = [str(x) for x in (resp.get("plan") or plan)][:6]
            completed = [str(x) for x in (resp.get("completed") or completed)][:6]
            speak = str(resp.get("speak") or "").strip()
            if speak:
                self.bridge.set_status(speak[:28])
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
                self.history = hist[-8:]
                return
            if actions:
                self.bridge.set_status("DeepDive 执行中…")
                sig = json.dumps(actions, sort_keys=True, ensure_ascii=False)
                if sig == last_sig:
                    repeat_count += 1
                else:
                    last_sig = sig
                    repeat_count = 1
                if repeat_count >= 3:
                    stuck_hint = "连续多次相同动作未完成，请立即换策略或结束。"
                results = self.executor.execute_batch(actions, sw, sh)
                acts_desc = ", ".join(
                    f"{r.get('act')}:{'ok' if r.get('ok') else (r.get('error') or 'failed')}" for r in results
                )
                hist.append(f"步骤{step}: {acts_desc}")
            else:
                hist.append(f"步骤{step}: 无动作 speak={speak[:30]}")
            if self._stop_requested.is_set():
                break
            if bool(resp.get("done", True)):
                break
        self.history = hist[-8:]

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
    overlay.show()

    controller = DeepDiveController(bridge, ink_state)

    # tray menu
    tray = QSystemTrayIcon(_make_tray_icon(), app)
    tray.setToolTip("DeepDive 深潜")
    menu = QMenu()
    act_awake = menu.addAction("唤醒 / 休眠  (⌥S)")
    act_pen = menu.addAction("圈选模式  (⌥D)")
    act_clear = menu.addAction("清除 / 停止  (Esc)")
    menu.addSeparator()
    act_quit = menu.addAction("退出 DeepDive")
    act_awake.triggered.connect(lambda: controller.event_q.put(("awake", None)))
    act_pen.triggered.connect(lambda: controller.event_q.put(("pen", None)))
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
