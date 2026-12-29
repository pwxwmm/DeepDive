"""P20 regression tests: experimental Windows backend pure helpers."""
from __future__ import annotations

from deepdive.client.windows_backend import WIN_KEYCODES, WindowsExecutor, win_hotkey_keys


def test_windows_hotkey_key_mapping():
    assert WIN_KEYCODES["p"] == ord("P")
    assert WIN_KEYCODES["enter"] == 0x0D
    assert WIN_KEYCODES["f6"] == 0x75
    assert win_hotkey_keys(["ctrl", "shift", "p"]) == ([0x11, 0x10], ord("P"))
    assert win_hotkey_keys("alt+f4") == ([0x12], 0x73)
    assert win_hotkey_keys(["win", "e"]) == ([0x5B], ord("E"))
    assert win_hotkey_keys(["cmd"]) == ([0x5B], None)
    assert win_hotkey_keys(["notakey"]) == ([], None)


def test_windows_executor_coords_and_aliases():
    ex = WindowsExecutor()
    ex.set_screen(1920, 1080, origin_x=100, origin_y=-50)
    assert ex._px({"x": 0, "y": 0}) == (100, -50)
    assert ex._px({"x": 1000, "y": 1000}) == (100 + 1919, -50 + 1079)
    assert ex._norm("计算器") == "Calculator"
    assert ex.is_synthetic_mouse(1, 1) is False
    assert ex.is_synthetic_key(None, "a") is False
