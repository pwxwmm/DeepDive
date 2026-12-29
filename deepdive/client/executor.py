"""Native macOS action executor for DeepDive (Quartz CGEvent + AppKit)."""
from __future__ import annotations

import math
import subprocess
import threading
import time
from collections import deque
from typing import Any, Callable

try:
    from Quartz import (
        CGEventCreate,
        CGEventCreateKeyboardEvent,
        CGEventCreateMouseEvent,
        CGEventCreateScrollWheelEvent,
        CGEventGetLocation,
        CGEventPost,
        CGEventSetFlags,
        CGEventSetIntegerValueField,
        CGEventSourceCreate,
        CGWarpMouseCursorPosition,
        kCGEventFlagMaskAlternate,
        kCGEventFlagMaskCommand,
        kCGEventFlagMaskControl,
        kCGEventFlagMaskShift,
        kCGEventLeftMouseDown,
        kCGEventLeftMouseDragged,
        kCGEventLeftMouseUp,
        kCGEventMouseMoved,
        kCGEventRightMouseDown,
        kCGEventRightMouseUp,
        kCGEventSourceStateHIDSystemState,
        kCGHIDEventTap,
        kCGMouseButtonLeft,
        kCGMouseButtonRight,
        kCGScrollEventUnitPixel,
    )

    _QUARTZ_OK = True
except Exception:  # pragma: no cover - non-macOS / missing pyobjc
    _QUARTZ_OK = False

KEYCODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29,
    "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35,
    "enter": 36, "return": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44,
    "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "backspace": 51, "delete": 51, "esc": 53, "escape": 53,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "home": 115, "pageup": 116, "page_up": 116, "forwarddelete": 117, "del": 117,
    "end": 119, "pagedown": 121, "page_down": 121, "left": 123, "right": 124, "down": 125, "up": 126,
}

MODIFIER_KEYS = {
    "cmd": "cmd", "command": "cmd", "meta": "cmd", "super": "cmd", "⌘": "cmd",
    "ctrl": "ctrl", "control": "ctrl", "⌃": "ctrl",
    "alt": "alt", "option": "alt", "opt": "alt", "⌥": "alt",
    "shift": "shift", "⇧": "shift",
}

APP_ALIASES = {
    "计算器": "Calculator", "calculator": "Calculator",
    "终端": "Terminal", "terminal": "Terminal",
    "文本编辑": "TextEdit", "记事本": "TextEdit", "textedit": "TextEdit", "notepad": "TextEdit",
    "系统设置": "System Settings", "设置": "System Settings", "system settings": "System Settings",
    "访达": "Finder", "finder": "Finder",
    "谷歌浏览器": "Google Chrome", "chrome": "Google Chrome", "google chrome": "Google Chrome",
    "浏览器": "Safari", "safari": "Safari", "edge": "Microsoft Edge", "microsoft edge": "Microsoft Edge",
    "邮件": "Mail", "mail": "Mail",
    "备忘录": "Notes", "笔记": "Notes", "notes": "Notes",
    "信息": "Messages", "messages": "Messages",
    "微信": "WeChat", "wechat": "WeChat",
    "代码": "Visual Studio Code", "vs code": "Visual Studio Code", "vscode": "Visual Studio Code",
    "visual studio code": "Visual Studio Code",
    "预览": "Preview", "preview": "Preview",
    "音乐": "Music", "music": "Music",
}

MODIFIER_FLAGS: dict[str, int] = {}
if _QUARTZ_OK:
    MODIFIER_FLAGS = {
        "cmd": kCGEventFlagMaskCommand,
        "ctrl": kCGEventFlagMaskControl,
        "alt": kCGEventFlagMaskAlternate,
        "shift": kCGEventFlagMaskShift,
    }


def parse_hotkey(keys: list[str] | str) -> tuple[int | None, int]:
    """Return (macOS virtual keycode, modifier flags) for a key combination."""
    if isinstance(keys, str):
        keys = [k.strip() for k in keys.split("+") if k.strip()]
    flags = 0
    keycode: int | None = None
    for raw in keys or []:
        k = str(raw).lower().strip()
        if not k:
            continue
        if k in MODIFIER_KEYS:
            mod = MODIFIER_KEYS[k]
            flags |= MODIFIER_FLAGS.get(mod, 0)
            continue
        code = KEYCODES.get(k)
        if code is None and len(k) == 1:
            code = KEYCODES.get(k)
        if code is not None:
            keycode = code
    return keycode, flags


class MacExecutor:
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
        self._held_keys: set[int] = set()
        self._held_buttons: set[str] = set()
        self._src = CGEventSourceCreate(kCGEventSourceStateHIDSystemState) if _QUARTZ_OK else None
        self.screen_w = 1440
        self.screen_h = 900
        self.screen_origin_x = 0
        self.screen_origin_y = 0
        self._last_synthetic_mouse_ts = 0.0
        self._synthetic_mouse_marks: deque[tuple[float, float, float]] = deque(maxlen=256)
        self._synthetic_key_marks: deque[tuple[float, int]] = deque(maxlen=256)

    def recent_synthetic(self, age: float = 0.25) -> bool:
        """True if we posted synthetic mouse events very recently."""
        return (time.monotonic() - self._last_synthetic_mouse_ts) < age

    def _mark_synthetic_mouse(self, x: float | None = None, y: float | None = None) -> None:
        now = time.monotonic()
        self._last_synthetic_mouse_ts = now
        if x is not None and y is not None:
            self._synthetic_mouse_marks.append((now, float(x), float(y)))

    def _mark_synthetic_key(self, keycode: int) -> None:
        self._synthetic_key_marks.append((time.monotonic(), int(keycode)))

    def is_synthetic_mouse(self, x: float, y: float, window: float = 0.20, tol: float = 4.0) -> bool:
        """Exact-ish match: was this point one of our own recent synthetic mouse events?"""
        now = time.monotonic()
        for ts, mx, my in reversed(self._synthetic_mouse_marks):
            if now - ts > window:
                break
            if abs(float(x) - mx) <= tol and abs(float(y) - my) <= tol:
                return True
        return False

    def is_synthetic_key(self, vk: int | None, char: str | None = None, window: float = 0.15) -> bool:
        """Was this key one of our own recent synthetic key presses?"""
        now = time.monotonic()
        candidates: set[int] = set()
        if vk is not None:
            try:
                candidates.add(int(vk))
            except Exception:
                pass
        if char:
            code = KEYCODES.get(str(char).lower())
            if code is not None:
                candidates.add(code)
        if not candidates:
            return False
        for ts, code in reversed(self._synthetic_key_marks):
            if now - ts > window:
                break
            if code in candidates:
                return True
        return False

    # -- lifecycle ---------------------------------------------------------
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

    # -- coordinate helpers ------------------------------------------------
    def _px(self, a: dict[str, Any]) -> tuple[int, int]:
        x, y = a.get("x"), a.get("y")
        if not isinstance(x, int) or isinstance(x, bool) or not isinstance(y, int) or isinstance(y, bool):
            raise ValueError("missing or non-integer coordinates")
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ValueError("coordinates out of range")
        # Normalized 1000 maps to the LAST valid pixel on the selected display,
        # offset by that display's top-left global origin (multi-monitor aware).
        px = self.screen_origin_x + int(round(x / 1000.0 * max(0, self.screen_w - 1)))
        py = self.screen_origin_y + int(round(y / 1000.0 * max(0, self.screen_h - 1)))
        return px, py

    @staticmethod
    def _norm(app: str) -> str:
        key = (app or "").strip().lower()
        return APP_ALIASES.get(key, (app or "").strip())

    # -- low level events --------------------------------------------------
    def _sleep(self, seconds: float) -> bool:
        """Interruptible sleep; returns False if aborted."""
        end = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end:
            if self.abort_event.is_set():
                return False
            time.sleep(min(0.03, max(0.0, end - time.monotonic())))
        return not self.abort_event.is_set()

    def _post(self, event: Any) -> None:
        if _QUARTZ_OK and event is not None:
            CGEventPost(kCGHIDEventTap, event)

    def _mouse_event(self, ev_type: int, x: int, y: int, button: int) -> None:
        if not _QUARTZ_OK:
            return
        self._mark_synthetic_mouse(x, y)
        ev = CGEventCreateMouseEvent(self._src, ev_type, (x, y), button)
        self._post(ev)

    def _key_event(self, keycode: int, down: bool, flags: int = 0) -> None:
        if not _QUARTZ_OK:
            return
        self._mark_synthetic_key(keycode)
        ev = CGEventCreateKeyboardEvent(self._src, keycode, down)
        if flags:
            CGEventSetFlags(ev, flags)
        self._post(ev)

    def _tap_key(self, keycode: int, flags: int = 0, hold: float = 0.02) -> None:
        """Press + release one key, respecting cancellation before the press."""
        if self.abort_event.is_set():
            return
        self._key_event(keycode, True, flags)
        time.sleep(hold)
        # Always send the release for a key we pressed.
        self._key_event(keycode, False, flags)

    # -- mouse actions -----------------------------------------------------
    def glide_to(self, x: int, y: int) -> None:
        """Move cursor to target respecting DEEPDIVE_CURSOR_SPEED (short visible glide)."""
        if not _QUARTZ_OK or self.abort_event.is_set():
            return
        try:
            from ..config import CONFIG

            animate = bool(getattr(CONFIG, "click_animate", True))
            speed = max(0.25, min(4.0, float(getattr(CONFIG, "cursor_speed", 1.0))))
            hover_ms = max(0, min(500, int(getattr(CONFIG, "click_hover_ms", 20))))
        except Exception:
            animate, speed, hover_ms = True, 1.0, 20
        if not animate:
            try:
                CGWarpMouseCursorPosition((x, y))
            except Exception:
                pass
            self._mark_synthetic_mouse(x, y)
            if hover_ms > 0:
                self._sleep(hover_ms / 1000.0)
            return
        try:
            loc = CGEventGetLocation(CGEventCreate(None))
            sx, sy = float(loc.x), float(loc.y)
        except Exception:
            sx, sy = float(x), float(y)
        dist = math.hypot(x - sx, y - sy)
        if dist >= 3.0:
            base_ms = max(40.0, min(160.0, dist / max(1, self.screen_w) * 180.0))
            duration_ms = max(20.0, base_ms / speed)
            steps = max(3, min(24, int(round(duration_ms / 14.0))))
            for i in range(1, steps + 1):
                if self.abort_event.is_set():
                    return
                t = i / steps
                px = int(round(sx + (x - sx) * t))
                py = int(round(sy + (y - sy) * t))
                ev = CGEventCreateMouseEvent(self._src, kCGEventMouseMoved, (px, py), kCGMouseButtonLeft)
                self._mark_synthetic_mouse(px, py)
                self._post(ev)
                time.sleep(max(0.004, duration_ms / 1000.0 / steps))
            if self.abort_event.is_set():
                return
        try:
            CGWarpMouseCursorPosition((x, y))
        except Exception:
            pass
        self._mark_synthetic_mouse(x, y)
        if hover_ms > 0 and not self.abort_event.is_set():
            self._sleep(hover_ms / 1000.0)

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        if not _QUARTZ_OK or self.abort_event.is_set():
            return
        b = kCGMouseButtonRight if button == "right" else kCGMouseButtonLeft
        down_t = kCGEventRightMouseDown if button == "right" else kCGEventLeftMouseDown
        up_t = kCGEventRightMouseUp if button == "right" else kCGEventLeftMouseUp
        self.glide_to(x, y)
        if self.abort_event.is_set():
            return
        if count == 1:
            self._mark_synthetic_mouse(x, y)
            # glide_to already handled hover time
        for i in range(1, max(1, count) + 1):
            if self.abort_event.is_set():
                break
            down = CGEventCreateMouseEvent(self._src, down_t, (x, y), b)
            up = CGEventCreateMouseEvent(self._src, up_t, (x, y), b)
            try:
                CGEventSetIntegerValueField(down, 1, i)  # kCGMouseEventClickState = 1
                CGEventSetIntegerValueField(up, 1, i)
            except Exception:
                pass
            self._mark_synthetic_mouse(x, y)
            self._post(down)
            time.sleep(0.025)
            # Always release a button we pressed.
            self._mark_synthetic_mouse(x, y)
            self._post(up)
            if i < count:
                time.sleep(0.07)

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400) -> None:
        if not _QUARTZ_OK or self.abort_event.is_set():
            return
        try:
            from ..config import CONFIG

            duration_ms = max(60, int(duration_ms / max(0.25, min(4.0, float(CONFIG.cursor_speed)))))
        except Exception:
            pass
        self._mark_synthetic_mouse(x1, y1)
        try:
            CGWarpMouseCursorPosition((x1, y1))
        except Exception:
            pass
        if self.abort_event.is_set():
            return
        time.sleep(0.03)
        if self.abort_event.is_set():
            return
        last_x, last_y = x1, y1
        down = CGEventCreateMouseEvent(self._src, kCGEventLeftMouseDown, (x1, y1), kCGMouseButtonLeft)
        self._post(down)
        steps = max(6, min(60, int(duration_ms / 16)))
        for i in range(1, steps + 1):
            if self.abort_event.is_set():
                break
            t = i / steps
            px = int(x1 + (x2 - x1) * t)
            py = int(y1 + (y2 - y1) * t)
            ev = CGEventCreateMouseEvent(self._src, kCGEventLeftMouseDragged, (px, py), kCGMouseButtonLeft)
            self._mark_synthetic_mouse(px, py)
            self._post(ev)
            last_x, last_y = px, py
            time.sleep(max(0.005, duration_ms / 1000.0 / steps))
        # Release at the last valid position (never teleport to the planned endpoint on abort).
        self._mark_synthetic_mouse(last_x, last_y)
        up = CGEventCreateMouseEvent(self._src, kCGEventLeftMouseUp, (last_x, last_y), kCGMouseButtonLeft)
        self._post(up)

    def scroll(self, x: int | None, y: int | None, dy: int) -> None:
        if not _QUARTZ_OK or self.abort_event.is_set():
            return
        if x is not None and y is not None:
            self._mark_synthetic_mouse(x, y)
            try:
                CGWarpMouseCursorPosition((x, y))
                time.sleep(0.02)
            except Exception:
                pass
        if self.abort_event.is_set():
            return
        # Model convention: dy > 0 scrolls DOWN; Quartz positive wheel = up.
        ev = CGEventCreateScrollWheelEvent(self._src, kCGScrollEventUnitPixel, 1, -int(dy))
        self._post(ev)

    def move_relative(self, dx: int, dy: int, duration_ms: int = 250) -> None:
        if not _QUARTZ_OK or self.abort_event.is_set():
            return
        try:
            from ..config import CONFIG

            duration_ms = max(40, int(duration_ms / max(0.25, min(4.0, float(CONFIG.cursor_speed)))))
        except Exception:
            pass
        try:
            loc = CGEventGetLocation(CGEventCreate(None))
            sx, sy = float(loc.x), float(loc.y)
        except Exception:
            sx, sy = float(self.screen_w // 2), float(self.screen_h // 2)
        self._mark_synthetic_mouse(sx, sy)
        lo_x, hi_x = float(self.screen_origin_x), float(self.screen_origin_x + max(0, self.screen_w - 1))
        lo_y, hi_y = float(self.screen_origin_y), float(self.screen_origin_y + max(0, self.screen_h - 1))
        tx = max(lo_x, min(hi_x, sx + dx / 1000.0 * self.screen_w))
        ty = max(lo_y, min(hi_y, sy + dy / 1000.0 * self.screen_h))
        steps = max(4, min(40, int(duration_ms / 16)))
        for i in range(1, steps + 1):
            if self.abort_event.is_set():
                break
            t = i / steps
            px, py = int(sx + (tx - sx) * t), int(sy + (ty - sy) * t)
            ev = CGEventCreateMouseEvent(self._src, kCGEventMouseMoved, (px, py), kCGMouseButtonLeft)
            self._mark_synthetic_mouse(px, py)
            self._post(ev)
            time.sleep(max(0.005, duration_ms / 1000.0 / steps))

    # -- keyboard ----------------------------------------------------------
    def hotkey(self, keys: list[str]) -> None:
        keycode, flags = parse_hotkey(keys)
        if keycode is None:
            return
        self._tap_key(keycode, flags)

    def key_hold(self, key: str, duration_ms: int) -> None:
        if self.abort_event.is_set():
            return
        keycode, _flags = parse_hotkey([key])
        if keycode is None:
            return
        self._key_event(keycode, True)
        self._held_keys.add(keycode)
        self._sleep(duration_ms / 1000.0)
        # Always release a key we pressed.
        self._key_event(keycode, False)
        self._held_keys.discard(keycode)

    def key_edge(self, key: str, down: bool) -> None:
        if down and self.abort_event.is_set():
            return
        keycode, flags = parse_hotkey([key])
        if keycode is None:
            return
        self._key_event(keycode, down, flags)
        if down:
            self._held_keys.add(keycode)
        else:
            self._held_keys.discard(keycode)

    def _front_pid(self) -> int | None:
        try:
            from AppKit import NSWorkspace

            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            return int(app.processIdentifier()) if app is not None else None
        except Exception:
            return None

    def _focus_accepts_text(self) -> bool:
        """Best-effort AX check that the focused control accepts text input."""
        try:
            from ApplicationServices import (
                AXUIElementCopyAttributeValue,
                AXUIElementCreateSystemWide,
                kAXFocusedUIElementAttribute,
                kAXRoleAttribute,
            )

            el = AXUIElementCreateSystemWide()
            err, focused = AXUIElementCopyAttributeValue(el, kAXFocusedUIElementAttribute, None)
            if err != 0 or focused is None:
                return True  # cannot verify (e.g. permission missing) -> fall back
            err2, role = AXUIElementCopyAttributeValue(focused, kAXRoleAttribute, None)
            if err2 != 0 or not role:
                return True
            role_s = str(role)
            return role_s in ("AXTextField", "AXTextArea", "AXComboBox", "AXSearchField") or "Text" in role_s or "Combo" in role_s
        except Exception:
            return True

    def _verify_input_target(self, pid0: int | None) -> None:
        cur = self._front_pid()
        if pid0 is not None and cur is not None and cur != pid0:
            raise RuntimeError("foreground app changed; typing aborted")
        if not self._focus_accepts_text():
            raise RuntimeError("focused control does not accept text input")

    def type_text(
        self,
        text: str,
        x: int | None = None,
        y: int | None = None,
        clear: bool = False,
        press_enter: bool = False,
        click_first: bool = False,
    ) -> None:
        if self.abort_event.is_set():
            return
        pid0 = self._front_pid()
        if click_first and x is not None and y is not None:
            self.click(x, y)
            if self.abort_event.is_set():
                return
            time.sleep(0.05)
            pid0 = self._front_pid()
        if self.abort_event.is_set():
            return
        self._verify_input_target(pid0)
        if clear:
            self.hotkey(["cmd", "a"])
            if self.abort_event.is_set():
                return
            time.sleep(0.05)
            self._verify_input_target(pid0)
            keycode, _ = parse_hotkey(["backspace"])
            if keycode is not None:
                self._tap_key(keycode)
            if self.abort_event.is_set():
                return
            time.sleep(0.05)
        if text:
            if self.abort_event.is_set():
                return
            self._verify_input_target(pid0)
            try:
                proc = subprocess.run(
                    ["/usr/bin/pbcopy"],
                    input=text.encode("utf-8"),
                    timeout=3,
                    capture_output=True,
                    check=False,
                )
            except Exception as e:
                raise RuntimeError(f"pbcopy failed: {type(e).__name__}") from e
            if proc.returncode != 0:
                raise RuntimeError(f"pbcopy failed (exit {proc.returncode})")
            if self.abort_event.is_set():
                return
            self._verify_input_target(pid0)
            self.hotkey(["cmd", "v"])
            time.sleep(0.12)
        if press_enter:
            if self.abort_event.is_set():
                return
            self._verify_input_target(pid0)
            keycode, _ = parse_hotkey(["enter"])
            if keycode is not None:
                self._tap_key(keycode)

    # -- apps / windows ----------------------------------------------------
    def focus_window(self, app: str) -> bool:
        name = self._norm(app)
        needle = (app or "").strip().lower()
        target = name.lower()
        try:
            from AppKit import NSApplicationActivateIgnoringOtherApps, NSWorkspace

            for running in NSWorkspace.sharedWorkspace().runningApplications():
                localized = str(running.localizedName() or "")
                bundle = str(running.bundleIdentifier() or "")
                if target and (target in localized.lower() or target in bundle.lower()) or (
                    needle and needle in localized.lower()
                ):
                    running.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
                    return True
        except Exception:
            pass
        return False

    def open_app(self, app: str) -> bool:
        raw = (app or "").strip()
        if not raw:
            return False
        try:
            if raw.startswith(("http://", "https://")):
                subprocess.Popen(["/usr/bin/open", raw])
                return True
            name = self._norm(raw)
            for candidate in (name, raw):
                r = subprocess.run(["/usr/bin/open", "-a", candidate], capture_output=True, timeout=5)
                if r.returncode == 0:
                    return True
            return False
        except Exception:
            return False

    def release_all(self) -> None:
        for kc in list(self._held_keys):
            try:
                self._key_event(kc, False)
            except Exception:
                pass
        self._held_keys.clear()
        for btn in list(self._held_buttons):
            b = kCGMouseButtonRight if btn == "right" else kCGMouseButtonLeft
            up_t = kCGEventRightMouseUp if btn == "right" else kCGEventLeftMouseUp
            try:
                loc = CGEventGetLocation(CGEventCreate(None))
                self._mouse_event(up_t, int(loc.x), int(loc.y), b)
            except Exception:
                pass
        self._held_buttons.clear()

    # -- batch -------------------------------------------------------------
    def execute_batch(self, actions: list[dict[str, Any]], screen_w: int | None = None, screen_h: int | None = None) -> list[dict[str, Any]]:
        if screen_w and screen_h:
            self.set_screen(screen_w, screen_h)
        results: list[dict[str, Any]] = []
        for a in actions or []:
            if self.abort_event.is_set():
                results.append({"act": a.get("act"), "ok": False, "error": "aborted"})
                break
            act = str(a.get("act", ""))
            ok = True
            err = ""
            try:
                if act == "focus_window":
                    ok = self.focus_window(str(a.get("app", "")))
                elif act == "open_app":
                    ok = self.open_app(str(a.get("app", "")))
                elif act == "click":
                    x, y = self._px(a)
                    self.click(x, y)
                elif act == "double_click":
                    x, y = self._px(a)
                    self.click(x, y, count=2)
                elif act == "right_click":
                    x, y = self._px(a)
                    self.click(x, y, button="right")
                elif act == "type":
                    x = y = None
                    if "x" in a and "y" in a:
                        x, y = self._px(a)
                    self.type_text(
                        str(a.get("text", "")),
                        x=x,
                        y=y,
                        clear=bool(a.get("clear", False)),
                        press_enter=bool(a.get("press_enter", False)),
                        click_first=bool(a.get("click_first", False)),
                    )
                elif act == "hotkey":
                    self.hotkey(list(a.get("keys", [])))
                elif act == "scroll":
                    x = y = None
                    if "x" in a and "y" in a:
                        x, y = self._px(a)
                    self.scroll(x, y, int(a.get("dy", 0)))
                elif act == "drag":
                    x1, y1 = self._px(a)
                    x2, y2 = self._px({"x": a.get("x2", a.get("x", 500)), "y": a.get("y2", a.get("y", 500))})
                    self.drag(x1, y1, x2, y2, int(a.get("duration_ms", 400)))
                elif act == "mouse_move_relative":
                    self.move_relative(int(a.get("dx", 0)), int(a.get("dy", 0)), int(a.get("duration_ms", 250)))
                elif act == "wait":
                    ok = self._sleep(int(a.get("ms", 300)) / 1000.0)
                elif act == "key_hold":
                    self.key_hold(str(a.get("key", "")), int(a.get("duration_ms", 500)))
                elif act == "key_down":
                    self.key_edge(str(a.get("key", "")), True)
                elif act == "key_up":
                    self.key_edge(str(a.get("key", "")), False)
                elif act == "mouse_down":
                    btn = "right" if a.get("button") == "right" else "left"
                    if _QUARTZ_OK:
                        loc = CGEventGetLocation(CGEventCreate(None))
                        self._mouse_event(
                            kCGEventRightMouseDown if btn == "right" else kCGEventLeftMouseDown,
                            int(loc.x),
                            int(loc.y),
                            kCGMouseButtonRight if btn == "right" else kCGMouseButtonLeft,
                        )
                    self._held_buttons.add(btn)
                elif act == "mouse_up":
                    btn = "right" if a.get("button") == "right" else "left"
                    if _QUARTZ_OK:
                        loc = CGEventGetLocation(CGEventCreate(None))
                        self._mouse_event(
                            kCGEventRightMouseUp if btn == "right" else kCGEventLeftMouseUp,
                            int(loc.x),
                            int(loc.y),
                            kCGMouseButtonRight if btn == "right" else kCGMouseButtonLeft,
                        )
                    self._held_buttons.discard(btn)
                elif act == "mouse_hold":
                    btn = "right" if a.get("button") == "right" else "left"
                    if _QUARTZ_OK:
                        loc = CGEventGetLocation(CGEventCreate(None))
                        self._mouse_event(
                            kCGEventRightMouseDown if btn == "right" else kCGEventLeftMouseDown,
                            int(loc.x),
                            int(loc.y),
                            kCGMouseButtonRight if btn == "right" else kCGMouseButtonLeft,
                        )
                    self._held_buttons.add(btn)
                    self._sleep(int(a.get("duration_ms", 500)) / 1000.0)
                    if _QUARTZ_OK:
                        loc = CGEventGetLocation(CGEventCreate(None))
                        self._mouse_event(
                            kCGEventRightMouseUp if btn == "right" else kCGEventLeftMouseUp,
                            int(loc.x),
                            int(loc.y),
                            kCGMouseButtonRight if btn == "right" else kCGMouseButtonLeft,
                        )
                    self._held_buttons.discard(btn)
                elif act == "release_all":
                    self.release_all()
                elif act == "annotate":
                    if self.on_annotate is not None:
                        self.on_annotate(dict(a))
                elif act == "callout":
                    if self.on_callout is not None:
                        self.on_callout(dict(a))
                elif act == "draw":
                    if self.on_draw is not None:
                        self.on_draw(dict(a))
                else:
                    ok = False
                    err = f"unknown action {act}"
            except Exception as e:
                ok = False
                err = f"{type(e).__name__}: {e}"
            results.append({"act": act, "ok": ok, "error": err})
            if not ok:
                # A failed prerequisite cancels the rest of the batch.
                self.release_all()
                break
            if self.abort_event.is_set():
                self.release_all()
                break
        return results
