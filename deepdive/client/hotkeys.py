"""Global hotkeys and user-takeover monitors for DeepDive (pynput).

Hotkeys:
  Option+D : toggle red-pen annotation mode (also wakes the audio engine)
  Option+S : toggle awake / sleep
  Option+T : open text input bar (type OR speak in the same session)
  Esc      : clear ink + cancel current task (barge-in); double Esc = sleep

All pynput Key members are resolved safely so a missing platform alias can
never break every key event (for example `Key.option` does not exist in
pynput 1.8.2 on macOS).
"""
from __future__ import annotations

from typing import Any, Callable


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
        return int(vk) if vk is not None else None
    except Exception:
        return None


class GlobalHotkeys:
    def __init__(
        self,
        on_pen: Callable[[], None],
        on_escape: Callable[[], None],
        on_awake: Callable[[], None],
        on_text: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.on_pen = on_pen
        self.on_escape = on_escape
        self.on_awake = on_awake
        self.on_text = on_text
        self.on_error = on_error
        self._listener = None
        self._alt_down = False
        self._pen_held = False
        self._awake_held = False
        self._text_held = False

    def _report(self, msg: str) -> None:
        try:
            if self.on_error is not None:
                self.on_error(msg)
        except Exception:
            pass

    def start(self) -> bool:
        try:
            from pynput import keyboard
        except Exception as e:
            self._report(f"hotkeys unavailable: {e}")
            return False

        alt_keys = _key_names(keyboard, "alt", "alt_l", "alt_r", "alt_gr", "option")
        esc_key = getattr(keyboard.Key, "esc", None)

        def is_alt(key: Any) -> bool:
            return bool(alt_keys) and key in alt_keys

        def on_press(key: Any) -> None:
            try:
                if is_alt(key):
                    self._alt_down = True
                    return
                if esc_key is not None and key == esc_key:
                    self.on_escape()
                    return
                vk = _vk_of(key)
                ch = (getattr(key, "char", None) or "").lower()
                if self._alt_down:
                    if vk == 2 or ch in ("d", "∂"):
                        if not self._pen_held:
                            self._pen_held = True
                            self.on_pen()
                    elif vk == 1 or ch in ("s", "ß"):
                        if not self._awake_held:
                            self._awake_held = True
                            self.on_awake()
                    elif vk == 17 or ch in ("t", "†"):
                        if not self._text_held and self.on_text is not None:
                            self._text_held = True
                            self.on_text()
            except Exception as e:  # never let a callback kill the listener
                self._report(f"hotkey handler error: {type(e).__name__}: {e}")

        def on_release(key: Any) -> None:
            try:
                if is_alt(key):
                    self._alt_down = False
                    return
                vk = _vk_of(key)
                if vk == 2:
                    self._pen_held = False
                elif vk == 1:
                    self._awake_held = False
                elif vk == 17:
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
            # Mouse monitoring may still work; report but keep the mouse listener.
        return ok or bool(self._listeners)

    def stop(self) -> None:
        for listener in self._listeners:
            try:
                listener.stop()
            except Exception:
                pass
        self._listeners = []
