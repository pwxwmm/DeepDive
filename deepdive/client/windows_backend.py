"""Best-effort Windows backend for DeepDive (experimental, requires real-Windows validation).

Mirrors the macOS backend surface used by client/app.py:
  capture / screen geometry / window context / input executor.
Uses only ctypes Win32 APIs + Pillow ImageGrab; no extra dependencies.
Accessibility tree is not implemented yet (vision-only grounding on Windows).
"""
from __future__ import annotations

import base64
import ctypes
import io
import os
import threading
import time
from ctypes import wintypes
from typing import Any, Callable

from ..config import CONFIG
from .executor import APP_ALIASES  # shared app aliases

# Windows virtual-key codes for user-facing hotkey tokens.
WIN_KEYCODES: dict[str, int] = {
    **{chr(c): ord(chr(c).upper()) for c in range(ord("a"), ord("z") + 1)},
    **{str(d): ord(str(d)) for d in range(10)},
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "page_up": 0x21, "pagedown": 0x22, "page_down": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}

WIN_MODIFIER_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "cmd": 0x5B}
WIN_MODIFIER_SPEC = {
    "alt": "alt", "option": "alt", "opt": "alt",
    "ctrl": "ctrl", "control": "ctrl",
    "shift": "shift",
    "cmd": "cmd", "command": "cmd", "meta": "cmd", "super": "cmd", "win": "cmd",
}


def win_hotkey_keys(keys: list[str] | str) -> tuple[list[int], int | None]:
    """Return (modifier vk codes, main vk code) for a Windows hotkey combo."""
    if isinstance(keys, str):
        keys = [k.strip() for k in keys.split("+") if k.strip()]
    mods: list[int] = []
    main: int | None = None
    for raw in keys:
        k = str(raw).lower().strip()
        if k in WIN_MODIFIER_SPEC:
            mods.append(WIN_MODIFIER_VK[WIN_MODIFIER_SPEC[k]])
        elif k in WIN_KEYCODES:
            main = WIN_KEYCODES[k]
    return mods, main


def _user32():
    return ctypes.windll.user32


def _kernel32():
    return ctypes.windll.kernel32


def get_screen_size() -> tuple[int, int]:
    try:
        u = _user32()
        return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


def get_screen_origin() -> tuple[int, int]:
    return 0, 0


def is_trusted() -> bool:
    return True


def screen_capture_allowed() -> bool:
    return True


def _window_title(hwnd: Any) -> str:
    try:
        u = _user32()
        n = u.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        return str(buf.value)[:120]
    except Exception:
        return ""


def _pid_of(hwnd: Any) -> int:
    try:
        pid = wintypes.DWORD(0)
        _user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _process_name(pid: int) -> str:
    if pid <= 0:
        return ""
    try:
        k = _kernel32()
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value)
        finally:
            k.CloseHandle(h)
    except Exception:
        pass
    return ""


def frontmost_app() -> dict[str, Any]:
    try:
        hwnd = _user32().GetForegroundWindow()
        pid = _pid_of(hwnd)
        name = _process_name(pid)
        return {"app": name, "pid": pid, "bundle_id": "", "title": _window_title(hwnd)}
    except Exception:
        return {"app": "", "pid": 0, "bundle_id": "", "title": ""}


def frontmost_title(pid: int | None = None) -> str:
    try:
        hwnd = _user32().GetForegroundWindow()
        if pid is not None and _pid_of(hwnd) not in (0, int(pid)):
            return ""
        return _window_title(hwnd)
    except Exception:
        return ""


def list_open_windows(front_pid: int = 0) -> list[str]:
    out: list[str] = []
    try:
        u = _user32()
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd: Any, _lparam: Any) -> bool:
            try:
                if not u.IsWindowVisible(hwnd):
                    return True
                title = _window_title(hwnd)
                if not title:
                    return True
                name = _process_name(_pid_of(hwnd)) or "App"
                out.append(f"{name} | {title}")
            except Exception:
                pass
            return len(out) < 12

        u.EnumWindows(WNDENUMPROC(cb), 0)
    except Exception:
        pass
    return out


def collect_context(mode: str = "control") -> dict[str, Any]:
    screen_w, screen_h = get_screen_size()
    info = frontmost_app()
    return {
        "screen_w": screen_w,
        "screen_h": screen_h,
        "screen_origin_x": 0,
        "screen_origin_y": 0,
        "foreground_app": info.get("app", ""),
        "foreground_title": info.get("title", ""),
        "open_windows": list_open_windows(int(info.get("pid", 0))),
        "ax_controls": [],  # UIA not wired yet -> vision-only grounding on Windows
        "ax_fingerprint": "",
        "mode": mode,
        "platform": "windows",
    }


def capture_jpeg(
    strokes: list[list[tuple[float, float]]] | None = None,
    quality: int | None = None,
    before: Callable[[], None] | None = None,
    after: Callable[[], None] | None = None,
    max_width: int | None = None,
    display_index: int | None = None,
) -> tuple[str, int, int, bytes]:
    from PIL import Image, ImageDraw, ImageGrab

    q = CONFIG.jpeg_quality if quality is None else quality
    screen_w, screen_h = get_screen_size()
    if before is not None:
        try:
            before()
        except Exception:
            pass
    try:
        img = ImageGrab.grab(bbox=(0, 0, screen_w, screen_h)).convert("RGB")
    finally:
        if after is not None:
            try:
                after()
            except Exception:
                pass
    if strokes:
        draw = ImageDraw.Draw(img)
        w, h = img.size
        width = max(4, int(w / 320))
        radius = max(3, int(w / 500))
        for stroke in strokes:
            pts = [(p[0] / 1000.0 * w, p[1] / 1000.0 * h) for p in stroke]
            if len(pts) >= 2:
                draw.line(pts, fill=(255, 45, 60), width=width, joint="curve")
                x0, y0 = pts[0]
                draw.ellipse([x0 - radius, y0 - radius, x0 + radius, y0 + radius], fill=(255, 45, 60))
    limit = int(CONFIG.image_max_width if max_width is None else max(320, int(max_width)))
    if img.width > limit:
        ratio = limit / float(img.width)
        img = img.resize((limit, max(1, int(img.height * ratio))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=int(q), optimize=True)
    data = buf.getvalue()
    return base64.b64encode(data).decode("ascii"), screen_w, screen_h, data


class WindowsExecutor:
    """Win32 SendInput-style executor with the same public surface as MacExecutor."""

    def __init__(
        self,
        on_callout: Callable[[dict[str, Any]], None] | None = None,
        on_annotate: Callable[[dict[str, Any]], None] | None = None,
        on_draw: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.on_callout = on_callout
        self.on_annotate = on_annotate
        self.on_draw = on_draw
        self.abort_event = threading.Event()
        self.screen_w = 1920
        self.screen_h = 1080
        self.screen_origin_x = 0
        self.screen_origin_y = 0
        self._held_keys: set[int] = set()
        self._held_buttons: set[int] = set()
        self._last_synthetic_mouse_ts = 0.0
        self._synthetic_mouse_marks: list[tuple[float, float, float]] = []
        self._synthetic_key_marks: list[tuple[float, int]] = []

    # -- interface used by app/controller ---------------------------------
    def reset_abort(self) -> None:
        self.abort_event.clear()

    def cancel(self) -> None:
        self.abort_event.set()
        self.release_all()

    def set_screen(self, w: int, h: int, origin_x: int = 0, origin_y: int = 0) -> None:
        self.screen_w = max(1, int(w))
        self.screen_h = max(1, int(h))
        self.screen_origin_x = int(origin_x)
        self.screen_origin_y = int(origin_y)

    def set_screen_origin(self, origin_x: int, origin_y: int) -> None:
        self.screen_origin_x = int(origin_x)
        self.screen_origin_y = int(origin_y)

    def recent_synthetic(self, age: float = 0.25) -> bool:
        return (time.monotonic() - self._last_synthetic_mouse_ts) < age

    def is_synthetic_mouse(self, x: float, y: float, window: float = 0.20, tol: float = 4.0) -> bool:
        now = time.monotonic()
        for ts, mx, my in reversed(self._synthetic_mouse_marks):
            if now - ts > window:
                break
            if abs(float(x) - mx) <= tol and abs(float(y) - my) <= tol:
                return True
        return False

    def is_synthetic_key(self, vk: int | None, char: str | None = None, window: float = 0.15) -> bool:
        if vk is None:
            return False
        now = time.monotonic()
        for ts, code in reversed(self._synthetic_key_marks):
            if now - ts > window:
                break
            if code == int(vk):
                return True
        return False

    @staticmethod
    def _norm(app: str) -> str:
        key = (app or "").strip().lower()
        return APP_ALIASES.get(key, (app or "").strip())

    def _px(self, a: dict[str, Any]) -> tuple[int, int]:
        x, y = a.get("x"), a.get("y")
        if not isinstance(x, int) or isinstance(x, bool) or not isinstance(y, int) or isinstance(y, bool):
            raise ValueError("missing or non-integer coordinates")
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ValueError("coordinates out of range")
        return (
            self.screen_origin_x + int(round(x / 1000.0 * max(0, self.screen_w - 1))),
            self.screen_origin_y + int(round(y / 1000.0 * max(0, self.screen_h - 1))),
        )

    def _sleep(self, seconds: float) -> bool:
        end = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end:
            if self.abort_event.is_set():
                return False
            time.sleep(min(0.03, max(0.0, end - time.monotonic())))
        return not self.abort_event.is_set()

    def _mouse_event(self, flags: int) -> None:
        try:
            _user32().mouse_event(flags, 0, 0, 0, 0)
        except Exception:
            pass

    def _key_event(self, vk: int, down: bool, extended: bool = False) -> None:
        try:
            KEYEVENTF_KEYUP = 0x0002
            KEYEVENTF_EXTENDEDKEY = 0x0001
            flags = (0 if down else KEYEVENTF_KEYUP) | (KEYEVENTF_EXTENDEDKEY if extended else 0)
            _user32().keybd_event(vk, 0, flags, 0)
            self._synthetic_key_marks.append((time.monotonic(), int(vk)))
            if len(self._synthetic_key_marks) > 256:
                self._synthetic_key_marks = self._synthetic_key_marks[-256:]
        except Exception:
            pass

    def _move_cursor(self, x: int, y: int) -> None:
        try:
            _user32().SetCursorPos(int(x), int(y))
        except Exception:
            pass
        self._mark_mouse(x, y)

    def _mark_mouse(self, x: int, y: int) -> None:
        self._last_synthetic_mouse_ts = time.monotonic()
        self._synthetic_mouse_marks.append((self._last_synthetic_mouse_ts, float(x), float(y)))
        if len(self._synthetic_mouse_marks) > 256:
            self._synthetic_mouse_marks = self._synthetic_mouse_marks[-256:]

    def _click(self, x: int, y: int, right: bool = False, count: int = 1) -> None:
        if self.abort_event.is_set():
            return
        self._move_cursor(x, y)
        down = 0x0008 if right else 0x0002
        up = 0x0010 if right else 0x0004
        for i in range(max(1, count)):
            if self.abort_event.is_set():
                break
            self._mouse_event(down)
            time.sleep(0.03)
            self._mouse_event(up)
            if i + 1 < count:
                time.sleep(0.07)

    def _hotkey(self, keys: list[str]) -> None:
        mods, main = win_hotkey_keys(keys)
        if main is None:
            return
        for m in mods:
            self._key_event(m, True)
        self._key_event(main, True)
        time.sleep(0.02)
        self._key_event(main, False)
        for m in reversed(mods):
            self._key_event(m, False)

    def _set_clipboard(self, text: str) -> bool:
        try:
            CF_UNICODETEXT = 13
            GMEM_MOVEABLE = 0x0002
            k = _kernel32()
            u = _user32()
            data = (text + "\0").encode("utf-16-le")
            if not u.OpenClipboard(0):
                return False
            try:
                u.EmptyClipboard()
                h = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not h:
                    return False
                ptr = k.GlobalLock(h)
                ctypes.memmove(ptr, data, len(data))
                k.GlobalUnlock(h)
                u.SetClipboardData(CF_UNICODETEXT, h)
                return True
            finally:
                u.CloseClipboard()
        except Exception:
            return False

    def _type_text(self, text: str, x: int | None, y: int | None, clear: bool, enter: bool, click_first: bool) -> None:
        if self.abort_event.is_set():
            return
        if click_first and x is not None and y is not None:
            self._click(x, y)
            if self.abort_event.is_set():
                return
            time.sleep(0.05)
        if clear:
            self._hotkey(["ctrl", "a"])
            self._key_event(0x08, True)
            self._key_event(0x08, False)
            time.sleep(0.04)
        if text:
            if not self._set_clipboard(text):
                raise RuntimeError("clipboard copy failed")
            if self.abort_event.is_set():
                return
            self._hotkey(["ctrl", "v"])
            time.sleep(0.12)
        if enter and not self.abort_event.is_set():
            self._key_event(0x0D, True)
            time.sleep(0.02)
            self._key_event(0x0D, False)

    def open_app(self, app: str) -> bool:
        raw = (app or "").strip()
        if not raw:
            return False
        try:
            os.startfile(self._norm(raw))  # type: ignore[attr-defined]
            return True
        except Exception:
            try:
                subprocess_popen = __import__("subprocess").Popen
                subprocess_popen(["cmd", "/c", "start", "", self._norm(raw)])
                return True
            except Exception:
                return False

    def focus_window(self, app: str) -> bool:
        target = (self._norm(app) or app or "").lower()
        if not target:
            return False
        try:
            u = _user32()
            found: list[Any] = []
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

            def cb(hwnd: Any, _lparam: Any) -> bool:
                try:
                    title = _window_title(hwnd)
                    name = _process_name(_pid_of(hwnd))
                    if target in title.lower() or target in name.lower():
                        found.append(hwnd)
                        return False
                except Exception:
                    pass
                return True

            u.EnumWindows(WNDENUMPROC(cb), 0)
            if found:
                hwnd = found[0]
                if u.IsIconic(hwnd):
                    u.ShowWindow(hwnd, 9)  # SW_RESTORE
                u.SetForegroundWindow(hwnd)
                return True
        except Exception:
            pass
        return False

    def release_all(self) -> None:
        for vk in list(self._held_keys):
            self._key_event(vk, False)
        self._held_keys.clear()
        for btn in list(self._held_buttons):
            self._mouse_event(0x0010 if btn == 2 else 0x0004)
        self._held_buttons.clear()

    def execute_batch(self, actions: list[dict[str, Any]], w: int | None = None, h: int | None = None) -> list[dict[str, Any]]:
        if w and h:
            self.set_screen(w, h)
        results: list[dict[str, Any]] = []
        for a in actions or []:
            if self.abort_event.is_set():
                break
            act = str(a.get("act", ""))
            ok, err = True, ""
            try:
                if act == "focus_window":
                    ok = self.focus_window(str(a.get("app", "")))
                elif act == "open_app":
                    ok = self.open_app(str(a.get("app", "")))
                elif act == "click":
                    x, y = self._px(a)
                    self._click(x, y)
                elif act == "double_click":
                    x, y = self._px(a)
                    self._click(x, y, count=2)
                elif act == "right_click":
                    x, y = self._px(a)
                    self._click(x, y, right=True)
                elif act == "type":
                    x = y = None
                    if "x" in a and "y" in a:
                        x, y = self._px(a)
                    self._type_text(
                        str(a.get("text", "")), x, y,
                        bool(a.get("clear", False)), bool(a.get("press_enter", False)),
                        bool(a.get("click_first", False)),
                    )
                elif act == "hotkey":
                    self._hotkey(list(a.get("keys", [])))
                elif act == "scroll":
                    if "x" in a and "y" in a:
                        x, y = self._px(a)
                        self._move_cursor(x, y)
                    try:
                        _user32().mouse_event(0x0800, 0, 0, int(-int(a.get("dy", 0))), 0)
                    except Exception:
                        pass
                elif act == "drag":
                    x1, y1 = self._px(a)
                    x2, y2 = self._px({"x": a.get("x2", a.get("x", 500)), "y": a.get("y2", a.get("y", 500))})
                    self._move_cursor(x1, y1)
                    self._mouse_event(0x0002)
                    steps = 20
                    for i in range(1, steps + 1):
                        if self.abort_event.is_set():
                            break
                        t = i / steps
                        self._move_cursor(int(x1 + (x2 - x1) * t), int(y1 + (y2 - y1) * t))
                        time.sleep(0.015)
                    self._mouse_event(0x0004)
                elif act == "mouse_move_relative":
                    pt = wintypes.POINT()
                    try:
                        _user32().GetCursorPos(ctypes.byref(pt))
                        self._move_cursor(
                            pt.x + int(int(a.get("dx", 0)) / 1000.0 * self.screen_w),
                            pt.y + int(int(a.get("dy", 0)) / 1000.0 * self.screen_h),
                        )
                    except Exception:
                        pass
                elif act == "wait":
                    ok = self._sleep(int(a.get("ms", 300)) / 1000.0)
                elif act == "key_hold":
                    mods, vk = win_hotkey_keys([str(a.get("key", ""))])
                    if vk is not None:
                        self._key_event(vk, True)
                        self._sleep(int(a.get("duration_ms", 500)) / 1000.0)
                        self._key_event(vk, False)
                elif act in ("key_down", "key_up"):
                    mods, vk = win_hotkey_keys([str(a.get("key", ""))])
                    if vk is not None:
                        self._key_event(vk, act == "key_down")
                elif act in ("mouse_down", "mouse_up", "mouse_hold"):
                    btn = 2 if a.get("button") == "right" else 1
                    if act != "mouse_up":
                        self._mouse_event(0x0008 if btn == 2 else 0x0002)
                        self._held_buttons.add(btn)
                    if act == "mouse_hold":
                        self._sleep(int(a.get("duration_ms", 500)) / 1000.0)
                    if act != "mouse_down":
                        self._mouse_event(0x0010 if btn == 2 else 0x0004)
                        self._held_buttons.discard(btn)
                elif act == "release_all":
                    self.release_all()
                elif act == "annotate":
                    if self.on_annotate:
                        self.on_annotate(dict(a))
                elif act == "callout":
                    if self.on_callout:
                        self.on_callout(dict(a))
                elif act == "draw":
                    if self.on_draw:
                        self.on_draw(dict(a))
                else:
                    ok, err = False, f"unknown action {act}"
            except Exception as e:
                ok, err = False, f"{type(e).__name__}: {e}"
            results.append({"act": act, "ok": ok, "error": err})
            if not ok:
                self.release_all()
                break
            if self.abort_event.is_set():
                self.release_all()
                break
        return results
