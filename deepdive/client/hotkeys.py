"""Global hotkeys and user-takeover monitors for DeepDive (pynput).

Default hotkeys (all configurable via DEEPDIVE_HOTKEY_PEN / _SLEEP / _TEXT):
  Option+D : toggle red-pen annotation mode (does NOT open the microphone)
  Option+S : toggle awake / sleep
  Option+T : open text input bar (type OR speak in the same session)
  Esc      : clear ink + cancel current task (barge-in); double Esc = sleep

All pynput Key members are resolved safely so a missing platform alias can
never break every key event (for example `Key.option` does not exist in
pynput 1.8.2 on macOS).
"""
from __future__ import annotations

import contextlib
import sys
import threading
from typing import Any, Callable


def prepare_darwin_keyboard_context() -> bool:
    """Compute pynput's Carbon keyboard-layout context on the main thread.

    On macOS 26, TISGetInputSourceProperty asserts it is called on the main
    dispatch queue; pynput normally evaluates it inside the listener thread,
    which can abort with SIGTRAP. Cache it once on the main thread and make the
    listener reuse it.
    """
    if sys.platform != "darwin":
        return False
    if threading.current_thread() is not threading.main_thread():
        return False
    try:
        from pynput.keyboard import _darwin as pkd
        from pynput._util import darwin as pd

        if getattr(pkd, "_dd_cached_context", None) is not None:
            return True
        with pd.keycode_context() as ctx:
            cached = (ctx[0], ctx[1])
        if cached[1] is None:
            return False

        @contextlib.contextmanager
        def _cached_keycode_context():
            yield cached

        pkd._dd_cached_context = cached
        pkd.keycode_context = _cached_keycode_context
        return True
    except Exception:
        return False


def _platform_keycodes() -> dict[str, int]:
    try:
        if sys.platform == "win32":
            from .windows_backend import WIN_KEYCODES

            return WIN_KEYCODES
        from .executor import KEYCODES

        return KEYCODES
    except Exception:
        return {}

_OPTION_CHAR_ALIASES = {
    "d": "∂", "s": "ß", "t": "†", "a": "å", "e": "´", "n": "˜", "u": "¨", "i": "ˆ",
    "o": "ø", "p": "π", "g": "©", "h": "˙", "j": "∆", "k": "˚", "l": "¬", "z": "Ω",
    "x": "≈", "c": "ç", "v": "√", "b": "∫", "m": "µ",
}

_MODIFIER_SPEC_NAMES = {
    "alt": "alt", "option": "alt", "opt": "alt", "⌥": "alt",
    "ctrl": "ctrl", "control": "ctrl", "⌃": "ctrl",
    "shift": "shift", "⇧": "shift",
    "cmd": "cmd", "command": "cmd", "meta": "cmd", "super": "cmd", "win": "cmd", "⌘": "cmd",
}

_MODIFIER_MEMBER_NAMES = {
    "alt": ("alt", "alt_l", "alt_r", "alt_gr", "option"),
    "ctrl": ("ctrl", "ctrl_l", "ctrl_r"),
    "shift": ("shift", "shift_l", "shift_r"),
    "cmd": ("cmd", "cmd_l", "cmd_r"),
}

_reverse_cache: dict[int, set[str]] | None = None


def _key_names(keyboard_mod: Any, *names: str) -> tuple[Any, ...]:
    """Safely collect existing Key enum members by name."""
    out = []
    for name in names:
        member = getattr(keyboard_mod.Key, name, None)
        if member is not None and member not in out:
            out.append(member)
    return tuple(out)


def _vk_of(key: Any) -> int | None:
    try:
        vk = getattr(key, "vk", None)
        if vk is None:
            val = getattr(key, "value", None)
            if val is not None and not isinstance(val, str):
                vk = getattr(val, "vk", None)
        return int(vk) if vk is not None else None
    except Exception:
        return None


def _vk_chars() -> dict[int, set[str]]:
    global _reverse_cache
    if _reverse_cache is not None:
        return _reverse_cache
    table: dict[int, set[str]] = {}
    try:
        for token, code in _platform_keycodes().items():
            if len(token) == 1:
                table.setdefault(int(code), set()).add(token.lower())
                alias = _OPTION_CHAR_ALIASES.get(token.lower())
                if alias:
                    table[int(code)].add(alias)
    except Exception:
        pass
    _reverse_cache = table
    return table


def parse_hotkey_spec(spec: Any) -> tuple[frozenset[str], int] | None:
    """Parse 'alt+d' / 'ctrl+shift+t' / 'f6' -> (frozenset(modifiers), macOS keycode)."""
    if not isinstance(spec, str):
        return None
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        return None
    mods: set[str] = set()
    keys: list[str] = []
    for p in parts:
        if p in _MODIFIER_SPEC_NAMES:
            mods.add(_MODIFIER_SPEC_NAMES[p])
        else:
            keys.append(p)
    if len(keys) != 1:
        return None
    code = _platform_keycodes().get(keys[0])
    if code is None:
        return None
    return frozenset(mods), int(code)


def _combo_key_matches(combo: tuple[frozenset[str], int], vk: int | None, ch: str) -> bool:
    _mods, target_vk = combo
    if vk is not None and vk == target_vk:
        return True
    if ch:
        return ch.lower() in _vk_chars().get(target_vk, set())
    return False


def _combo_matches(
    combo: tuple[frozenset[str], int] | None,
    vk: int | None,
    ch: str,
    mods_down: set[str],
) -> bool:
    if combo is None:
        return False
    mods, _target_vk = combo
    if set(mods) != set(mods_down):
        return False
    return _combo_key_matches(combo, vk, ch)


class GlobalHotkeys:
    def __init__(
        self,
        on_pen: Callable[[], None],
        on_escape: Callable[[], None],
        on_awake: Callable[[], None],
        on_text: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        pen_spec: str = "alt+d",
        sleep_spec: str = "alt+s",
        text_spec: str = "alt+t",
    ) -> None:
        self.on_pen = on_pen
        self.on_escape = on_escape
        self.on_awake = on_awake
        self.on_text = on_text
        self.on_error = on_error
        self._listener = None
        self._mods_down: set[str] = set()
        self._pen_held = False
        self._awake_held = False
        self._text_held = False
        self._init_errors: list[str] = []
        self._pen_combo = self._parse_or_default("pen", pen_spec, "alt+d")
        self._awake_combo = self._parse_or_default("sleep", sleep_spec, "alt+s")
        self._text_combo = self._parse_or_default("text", text_spec, "alt+t")

    def _parse_or_default(self, label: str, spec: str, default: str) -> tuple[frozenset[str], int] | None:
        combo = parse_hotkey_spec(spec)
        if combo is None:
            self._init_errors.append(f"热键配置无效（{label}: {spec!r}），已回退到 {default}")
            combo = parse_hotkey_spec(default)
        return combo

    def _report(self, msg: str) -> None:
        try:
            if self.on_error is not None:
                self.on_error(msg)
        except Exception:
            pass

    def start(self) -> bool:
        for msg in self._init_errors:
            self._report(msg)
        try:
            from pynput import keyboard
        except Exception as e:
            self._report(f"hotkeys unavailable: {e}")
            return False

        mod_members: dict[Any, str] = {}
        for mod, names in _MODIFIER_MEMBER_NAMES.items():
            for member in _key_names(keyboard, *names):
                mod_members.setdefault(member, mod)
        esc_key = getattr(keyboard.Key, "esc", None)
        self._mods_down = set()

        def on_press(key: Any) -> None:
            try:
                mod = mod_members.get(key)
                if mod is not None:
                    self._mods_down.add(mod)
                    return
                if esc_key is not None and key == esc_key:
                    self.on_escape()
                    return
                vk = _vk_of(key)
                ch = (getattr(key, "char", None) or "")
                if _combo_matches(self._pen_combo, vk, ch, self._mods_down):
                    if not self._pen_held:
                        self._pen_held = True
                        self.on_pen()
                elif _combo_matches(self._awake_combo, vk, ch, self._mods_down):
                    if not self._awake_held:
                        self._awake_held = True
                        self.on_awake()
                elif self.on_text is not None and _combo_matches(self._text_combo, vk, ch, self._mods_down):
                    if not self._text_held:
                        self._text_held = True
                        self.on_text()
            except Exception as e:  # never let a callback kill the listener
                self._report(f"hotkey handler error: {type(e).__name__}: {e}")

        def on_release(key: Any) -> None:
            try:
                mod = mod_members.get(key)
                if mod is not None:
                    self._mods_down.discard(mod)
                    return
                vk = _vk_of(key)
                ch = (getattr(key, "char", None) or "")
                if self._pen_combo and _combo_key_matches(self._pen_combo, vk, ch):
                    self._pen_held = False
                if self._awake_combo and _combo_key_matches(self._awake_combo, vk, ch):
                    self._awake_held = False
                if self._text_combo and _combo_key_matches(self._text_combo, vk, ch):
                    self._text_held = False
            except Exception as e:
                self._report(f"hotkey release error: {type(e).__name__}: {e}")

        try:
            self._listener = keyboard.Listener(on_press=on_press, on_release=on_release)
            self._listener.daemon = True
            self._listener.start()
            return True
        except Exception as e:
            self._report(f"hotkey listener failed: {e}")
            return False

    def stop(self) -> None:
        try:
            if self._listener is not None:
                self._listener.stop()
        except Exception:
            pass


class MouseTakeoverMonitor:
    """Detect physical mouse/keyboard activity so the user can take control.

    Synthetic events posted by our executor are filtered in the app layer using
    exact position/keycode logs maintained by MacExecutor, so real user input
    is never ignored just because the agent acted recently.
    """

    def __init__(
        self,
        on_move: Callable[[float, float], None],
        on_error: Callable[[str], None] | None = None,
        on_key: Callable[[int | None, str], None] | None = None,
        on_click: Callable[[float, float], None] | None = None,
    ) -> None:
        self.on_move = on_move
        self.on_error = on_error
        self.on_key = on_key
        self.on_click = on_click
        self._listeners: list[Any] = []
        self._alt_down = False

    def _report(self, msg: str) -> None:
        try:
            if self.on_error is not None:
                self.on_error(msg)
        except Exception:
            pass

    def start(self) -> bool:
        try:
            from pynput import keyboard, mouse
        except Exception as e:
            self._report(f"input monitor unavailable: {e}")
            return False

        alt_keys = _key_names(keyboard, "alt", "alt_l", "alt_r", "alt_gr", "option")
        ok = True

        def safe_move(x: Any, y: Any) -> None:
            try:
                self.on_move(float(x), float(y))
            except Exception as e:
                self._report(f"mouse move handler error: {type(e).__name__}: {e}")

        def safe_click(x: Any, y: Any, button: Any, pressed: bool) -> None:
            try:
                if pressed and self.on_click is not None:
                    self.on_click(float(x), float(y))
            except Exception as e:
                self._report(f"mouse click handler error: {type(e).__name__}: {e}")

        def on_key_press(key: Any) -> None:
            try:
                if alt_keys and key in alt_keys:
                    self._alt_down = True
                    return
                if self.on_key is None or self._alt_down:
                    return
                self.on_key(_vk_of(key), str(getattr(key, "char", None) or ""))
            except Exception as e:
                self._report(f"key handler error: {type(e).__name__}: {e}")

        def on_key_release(key: Any) -> None:
            try:
                if alt_keys and key in alt_keys:
                    self._alt_down = False
            except Exception:
                pass

        try:
            ml = mouse.Listener(on_move=safe_move, on_click=safe_click)
            ml.daemon = True
            ml.start()
            self._listeners.append(ml)
        except Exception as e:
            self._report(f"mouse monitor failed: {e}")
            ok = False
        try:
            kl = keyboard.Listener(on_press=on_key_press, on_release=on_key_release)
            kl.daemon = True
            kl.start()
            self._listeners.append(kl)
        except Exception as e:
            self._report(f"keyboard takeover monitor failed: {e}")
        return ok or bool(self._listeners)

    def stop(self) -> None:
        for listener in self._listeners:
            try:
                listener.stop()
            except Exception:
                pass
        self._listeners = []
