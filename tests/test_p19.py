"""P19 regression tests: multi-display coordinate math and capture args."""
from __future__ import annotations

from deepdive.client.ax import normalize_point
from deepdive.client.capture import _screencapture_args
from deepdive.client.display import cocoa_to_top_left
from deepdive.client.executor import MacExecutor


def test_cocoa_to_top_left_multi_display_layouts():
    # primary 1440x900
    assert cocoa_to_top_left(0, 900, 1440, 900, 900) == (0, -900, 1440, 900)   # display above
    assert cocoa_to_top_left(0, -900, 1440, 900, 900) == (0, 900, 1440, 900)   # display below
    assert cocoa_to_top_left(-1440, 0, 1440, 900, 900) == (-1440, 0, 1440, 900)  # display left
    assert cocoa_to_top_left(1440, 0, 1920, 1080, 900) == (1440, -180, 1920, 1080)  # right + taller


def test_executor_px_respects_display_origin():
    ex = MacExecutor()
    ex.set_screen(1440, 900, origin_x=-1440, origin_y=120)
    assert ex._px({"x": 0, "y": 0}) == (-1440, 120)
    assert ex._px({"x": 1000, "y": 1000}) == (-1, 1019)  # origin + (w-1), origin + (h-1)
    ex.set_screen_origin(0, 0)
    assert ex._px({"x": 500, "y": 500}) == (720, 450)


def test_ax_normalize_point_relative_to_display_origin():
    # same global point on a secondary display placed left of primary
    assert normalize_point(-1440, 0, -1440, 0, 1440, 900) == (0, 0)
    assert normalize_point(-1, 899, -1440, 0, 1440, 900) == (999, 999)
    assert normalize_point(720, 450, 0, 0, 1440, 900) == (500, 500)
    # clamped
    assert normalize_point(-9999, 9999, 0, 0, 1440, 900) == (0, 1000)


def test_screencapture_args_display_selection():
    primary = _screencapture_args("/tmp/a.jpg", 0)
    assert "-D" not in primary and primary[-1] == "/tmp/a.jpg"
    second = _screencapture_args("/tmp/b.jpg", 1)
    assert "-D" in second and second[second.index("-D") + 1] == "2"
    assert second[-1] == "/tmp/b.jpg"
