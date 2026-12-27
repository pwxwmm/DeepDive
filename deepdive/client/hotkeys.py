"""Global hotkeys for DeepDive via pynput (needs Accessibility permission).

  Option+D : toggle red-pen annotation mode (also wakes the audio engine)
  Option+S : toggle awake / sleep
  Option+T : open text input bar (type OR speak in the same session)
  Esc      : clear ink + cancel current task (barge-in); double Esc = sleep
"""
from __future__ import annotations

from typing import Callable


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

    def start(self) -> bool:
        try:
            from pynput import keyboard
        except Exception as e:
            if self.on_error:
                self.on_error(f"hotkeys unavailable: {e}")
            return False

        def is_alt(key) -> bool:
            return key in (
                keyboard.Key.alt,
                keyboard.Key.alt_l,
                keyboard.Key.alt_r,
                keyboard.Key.alt_gr,
                keyboard.Key.option,
            )

        def on_press(key) -> None:
            if is_alt(key):
                self._alt_down = True
                return
            if key == keyboard.Key.esc:
                self.on_escape()
                return
            vk = getattr(key, "vk", None)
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

        def on_release(key) -> None:
            if is_alt(key):
                self._alt_down = False
                return
            vk = getattr(key, "vk", None)
            if vk == 2:
                self._pen_held = False
            elif vk == 1:
                self._awake_held = False
            elif vk == 17:
                self._text_held = False
            if key == keyboard.Key.esc:
                pass

        try:
            self._listener = keyboard.Listener(on_press=on_press, on_release=on_release)
            self._listener.daemon = True
            self._listener.start()
            return True
        except Exception as e:
            if self.on_error:
                self.on_error(f"hotkey listener failed: {e}")
            return False

    def stop(self) -> None:
        try:
            if self._listener is not None:
                self._listener.stop()
        except Exception:
            pass


class MouseTakeoverMonitor:
    """Detect physical mouse movement so the user can take control at any time."""

    def __init__(self, on_move: Callable[[float, float], None], on_error: Callable[[str], None] | None = None) -> None:
        self.on_move = on_move
        self.on_error = on_error
        self._listener = None

    def start(self) -> bool:
        try:
            from pynput import mouse
        except Exception as e:
            if self.on_error:
                self.on_error(f"mouse monitor unavailable: {e}")
            return False
        try:
            self._listener = mouse.Listener(on_move=lambda x, y: self.on_move(float(x), float(y)))
            self._listener.daemon = True
            self._listener.start()
            return True
        except Exception as e:
            if self.on_error:
                self.on_error(f"mouse monitor failed: {e}")
            return False

    def stop(self) -> None:
        try:
            if self._listener is not None:
                self._listener.stop()
        except Exception:
            pass
