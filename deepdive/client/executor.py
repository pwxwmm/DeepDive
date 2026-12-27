"""Native macOS action executor for DeepDive (Quartz CGEvent + AppKit)."""
from __future__ import annotations

import subprocess
import threading
import time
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
        self._last_synthetic_mouse_ts = 0.0

    def recent_synthetic(self, age: float = 0.25) -> bool:
        """True if we posted synthetic mouse events very recently."""
        return (time.monotonic() - self._last_synthetic_mouse_ts) < age

    def _mark_synthetic_mouse(self) -> None:
        self._last_synthetic_mouse_ts = time.monotonic()

    # -- lifecycle ---------------------------------------------------------
    def reset_abort(self) -> None:
        self.abort_event.clear()

    def cancel(self) -> None:
        self.abort_event.set()
        self.release_all()

    def set_screen(self, w: int, h: int) -> None:
        self.screen_w = max(1, int(w))
        self.screen_h = max(1, int(h))

    # -- coordinate helpers ------------------------------------------------
    def _px(self, a: dict[str, Any]) -> tuple[int, int]:
        x = float(a.get("x", 500)) / 1000.0 * self.screen_w
        y = float(a.get("y", 500)) / 1000.0 * self.screen_h
        return int(round(x)), int(round(y))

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
        self._mark_synthetic_mouse()
        ev = CGEventCreateMouseEvent(self._src, ev_type, (x, y), button)
        self._post(ev)

    def _key_event(self, keycode: int, down: bool, flags: int = 0) -> None:
        if not _QUARTZ_OK:
            return
        ev = CGEventCreateKeyboardEvent(self._src, keycode, down)
        if flags:
            CGEventSetFlags(ev, flags)
        self._post(ev)

    # -- mouse actions -----------------------------------------------------
    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        if not _QUARTZ_OK:
            return
        b = kCGMouseButtonRight if button == "right" else kCGMouseButtonLeft
        down_t = kCGEventRightMouseDown if button == "right" else kCGEventLeftMouseDown
        up_t = kCGEventRightMouseUp if button == "right" else kCGEventLeftMouseUp
        self._mark_synthetic_mouse()
        try:
            CGWarpMouseCursorPosition((x, y))
        except Exception:
            pass
        time.sleep(0.02)
        for i in range(1, max(1, count) + 1):
            down = CGEventCreateMouseEvent(self._src, down_t, (x, y), b)
            up = CGEventCreateMouseEvent(self._src, up_t, (x, y), b)
            try:
                CGEventSetIntegerValueField(down, 1, i)  # kCGMouseEventClickState = 1
                CGEventSetIntegerValueField(up, 1, i)
            except Exception:
                pass
            self._post(down)
            time.sleep(0.025)
            self._post(up)
            if i < count:
                time.sleep(0.07)

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400) -> None:
        if not _QUARTZ_OK:
            return
        try:
            from ..config import CONFIG

            duration_ms = max(60, int(duration_ms / max(0.25, min(4.0, float(CONFIG.cursor_speed)))))
        except Exception:
            pass
        self._mark_synthetic_mouse()
        try:
            CGWarpMouseCursorPosition((x1, y1))
        except Exception:
            pass
        time.sleep(0.03)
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
            self._mark_synthetic_mouse()
            self._post(ev)
            time.sleep(max(0.005, duration_ms / 1000.0 / steps))
        up = CGEventCreateMouseEvent(self._src, kCGEventLeftMouseUp, (x2, y2), kCGMouseButtonLeft)
        self._post(up)

    def scroll(self, x: int | None, y: int | None, dy: int) -> None:
        if not _QUARTZ_OK:
            return
        self._mark_synthetic_mouse()
        if x is not None and y is not None:
            try:
                CGWarpMouseCursorPosition((x, y))
                time.sleep(0.02)
            except Exception:
                pass
        # Model convention: dy > 0 scrolls DOWN; Quartz positive wheel = up.
        ev = CGEventCreateScrollWheelEvent(self._src, kCGScrollEventUnitPixel, 1, -int(dy))
        self._post(ev)

    def move_relative(self, dx: int, dy: int, duration_ms: int = 250) -> None:
        if not _QUARTZ_OK:
            return
        try:
            from ..config import CONFIG

            duration_ms = max(40, int(duration_ms / max(0.25, min(4.0, float(CONFIG.cursor_speed)))))
        except Exception:
            pass
        self._mark_synthetic_mouse()
        try:
            loc = CGEventGetLocation(CGEventCreate(None))
            sx, sy = float(loc.x), float(loc.y)
        except Exception:
            sx, sy = float(self.screen_w // 2), float(self.screen_h // 2)
        tx = max(0.0, min(float(self.screen_w - 1), sx + dx / 1000.0 * self.screen_w))
        ty = max(0.0, min(float(self.screen_h - 1), sy + dy / 1000.0 * self.screen_h))
        steps = max(4, min(40, int(duration_ms / 16)))
        for i in range(1, steps + 1):
            if self.abort_event.is_set():
                break
            t = i / steps
            px, py = int(sx + (tx - sx) * t), int(sy + (ty - sy) * t)
            ev = CGEventCreateMouseEvent(self._src, kCGEventMouseMoved, (px, py), kCGMouseButtonLeft)
            self._mark_synthetic_mouse()
            self._post(ev)
            time.sleep(max(0.005, duration_ms / 1000.0 / steps))

    # -- keyboard ----------------------------------------------------------
    def hotkey(self, keys: list[str]) -> None:
        keycode, flags = parse_hotkey(keys)
        if keycode is None:
            return
        self._key_event(keycode, True, flags)
        time.sleep(0.02)
        self._key_event(keycode, False, flags)

    def key_hold(self, key: str, duration_ms: int) -> None:
        keycode, _flags = parse_hotkey([key])
        if keycode is None:
            return
        self._key_event(keycode, True)
        self._held_keys.add(keycode)
        self._sleep(duration_ms / 1000.0)
        self._key_event(keycode, False)
        self._held_keys.discard(keycode)

    def key_edge(self, key: str, down: bool) -> None:
        keycode, flags = parse_hotkey([key])
        if keycode is None:
            return
        self._key_event(keycode, down, flags)
        if down:
            self._held_keys.add(keycode)
        else:
            self._held_keys.discard(keycode)

    def type_text(
        self,
        text: str,
        x: int | None = None,
        y: int | None = None,
        clear: bool = False,
        press_enter: bool = False,
        click_first: bool = False,
    ) -> None:
        if click_first and x is not None and y is not None:
            self.click(x, y)
            time.sleep(0.05)
        if clear:
            self.hotkey(["cmd", "a"])
            time.sleep(0.05)
            keycode, _ = parse_hotkey(["backspace"])
            if keycode is not None:
                self._key_event(keycode, True)
                self._key_event(keycode, False)
            time.sleep(0.05)
        if text:
            try:
                subprocess.run(["/usr/bin/pbcopy"], input=text.encode("utf-8"), timeout=3, check=False)
            except Exception:
                pass
            self.hotkey(["cmd", "v"])
            time.sleep(0.12)
        if press_enter:
            keycode, _ = parse_hotkey(["enter"])
            if keycode is not None:
                self._key_event(keycode, True)
                time.sleep(0.02)
                self._key_event(keycode, False)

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
        return results
