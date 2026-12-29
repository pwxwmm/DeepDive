"""P15 regression tests: configurable screenshot max width and mock-screen rendering."""
from __future__ import annotations

import base64
import importlib.util
import io
from pathlib import Path

import numpy as np
from PIL import Image

from deepdive.client import capture as cap
from deepdive.config import CONFIG


def test_capture_respects_image_max_width_and_does_not_upscale(monkeypatch):
    monkeypatch.setattr(cap, "get_screen_size", lambda: (1500, 1000))
    monkeypatch.setattr(
        cap,
        "screenshot_image",
        lambda before=None, after=None: Image.new("RGB", (3000, 2000), (255, 255, 255)),
    )
    monkeypatch.setattr(CONFIG, "image_max_width", 1280)
    b64, sw, sh, data = cap.capture_jpeg(strokes=[[(0, 0), (1000, 1000)]], quality=70)
    assert (sw, sh) == (1500, 1000)
    assert b64 == base64.b64encode(data).decode("ascii")
    img = Image.open(io.BytesIO(data))
    assert img.width == 1280 and img.height == 853
    # Red ink stroke should be present in the composited image.
    arr = np.asarray(img)
    reddish = int(((arr[:, :, 0] > 180) & (arr[:, :, 1] < 90) & (arr[:, :, 2] < 100)).sum())
    assert reddish > 0

    # Explicit max_width override wins.
    _, _, _, data2 = cap.capture_jpeg(max_width=900)
    assert Image.open(io.BytesIO(data2)).width == 900

    # Small screenshots are never upscaled.
    monkeypatch.setattr(
        cap,
        "screenshot_image",
        lambda before=None, after=None: Image.new("RGB", (1000, 700), (255, 255, 255)),
    )
    monkeypatch.setattr(CONFIG, "image_max_width", 1920)
    _, _, _, data3 = cap.capture_jpeg()
    assert Image.open(io.BytesIO(data3)).width == 1000


def test_smoke_planner_mock_screen_is_valid_jpeg():
    script = Path(__file__).parents[1] / "scripts" / "smoke_planner.py"
    spec = importlib.util.spec_from_file_location("dd_smoke_planner", script)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    b64 = mod.make_mock_screen()
    img = Image.open(io.BytesIO(base64.b64decode(b64)))
    assert img.format == "JPEG" and img.size == (1440, 900)
