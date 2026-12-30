"""P42 regression tests: menu-bar right-click context menu helpers."""
from __future__ import annotations

from deepdive.client.app import is_status_right_click


def test_status_right_click_detection():
    assert is_status_right_click(3, 1) is True   # right mouse down
    assert is_status_right_click(4, 1) is True   # right mouse up
    assert is_status_right_click(0, 1) is True   # button number fallback
    assert is_status_right_click(2, 0) is False  # left mouse up
    assert is_status_right_click(1, 0) is False  # left mouse down
