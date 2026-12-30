"""macOS screen capture + red-ink compositing for DeepDive."""
from __future__ import annotations

import base64
import io
import math
import os
import subprocess
import tempfile
from typing import Callable

from PIL import Image, ImageChops, ImageDraw, ImageStat

from ..config import CONFIG


def screen_capture_allowed() -> bool:
    """Best-effort preflight so missing Screen Recording permission fails early."""
    try:
        from Quartz import CGPreflightScreenCaptureAccess

        return bool(CGPreflightScreenCaptureAccess())
    except Exception:
        return True


def get_screen_size(display_index: int | None = None) -> tuple[int, int]:
    """Logical size of the selected display in points (overlay / AX coordinate space)."""
    idx = CONFIG.display_index if display_index is None else int(display_index)
    try:
        from .display import get_display_rect

        _x, _y, w, h = get_display_rect(idx)
        if w > 0 and h > 0:
            return int(w), int(h)
    except Exception:
        pass
    try:
        from AppKit import NSScreen

        screens = NSScreen.screens()
        if screens:
            s = screens[idx] if 0 <= idx < len(screens) else NSScreen.mainScreen()
            f = s.frame()
            return int(f.size.width), int(f.size.height)
    except Exception:
        pass
    try:
        from Quartz import CGDisplayPixelsHigh, CGDisplayPixelsWide, CGMainDisplayID

        d = CGMainDisplayID()
        return int(CGDisplayPixelsWide(d)), int(CGDisplayPixelsHigh(d))
    except Exception:
        return 1440, 900


def get_screen_origin(display_index: int | None = None) -> tuple[int, int]:
    """Top-left global point of the selected display (multi-monitor aware)."""
    idx = CONFIG.display_index if display_index is None else int(display_index)
    try:
        from .display import get_display_origin

        return get_display_origin(idx)
    except Exception:
        return 0, 0


def _screencapture_args(path: str, display_index: int) -> list[str]:
    args = ["/usr/sbin/screencapture", "-x", "-t", "jpg"]
    if display_index and int(display_index) > 0:
        args += ["-D", str(int(display_index) + 1)]
    args.append(path)
    return args


def screenshot_image(
    before: Callable[[], None] | None = None,
    after: Callable[[], None] | None = None,
    display_index: int | None = None,
) -> Image.Image:
    if not screen_capture_allowed():
        raise RuntimeError(
            "screencapture failed — 缺少「屏幕录制」权限，请在系统设置 → 隐私与安全性中给终端/Python 授权后重启"
        )
    idx = CONFIG.display_index if display_index is None else int(display_index)
    tmp = tempfile.NamedTemporaryFile(prefix="deepdive_", suffix=".jpg", delete=False)
    tmp.close()
    try:
        if before is not None:
            try:
                before()
            except Exception:
                pass
        try:
            proc = subprocess.run(
                _screencapture_args(tmp.name, idx),
                capture_output=True,
                text=True,
                timeout=8,
            )
        finally:
            if after is not None:
                try:
                    after()
                except Exception:
                    pass
        if proc.returncode != 0 or not os.path.exists(tmp.name) or os.path.getsize(tmp.name) < 100:
            detail = (proc.stderr or proc.stdout or "").strip()[:200]
            raise RuntimeError(f"screencapture failed — 请给终端/DeepDive 授予「屏幕录制」权限 {detail}")
        img = Image.open(tmp.name).convert("RGB")
        img.load()
        return img
    finally:
        try:
            os.unlink(tmp.name)
        except Exception:
            pass


def visual_effect_observed(
    before_jpeg: bytes,
    after_jpeg: bytes,
    regions: list[tuple[float, float, float, float]] | None = None,
) -> tuple[bool, float, float]:
    """Return whether a local post-action frame contains a visible effect.

    ``regions`` are normalized 0..1000 ``(x0, y0, x1, y1)`` boxes tied to the
    executed actions. Restricting the diff prevents unrelated animation,
    notification or menu-bar clock changes from masking a no-op action.
    The comparison is local: no extra frame is uploaded. Decode failures are
    conservatively treated as unverified rather than successful.
    """
    if not before_jpeg or not after_jpeg or before_jpeg == after_jpeg:
        return False, 0.0, 0.0
    try:
        before = Image.open(io.BytesIO(before_jpeg)).convert("L").resize((96, 60), Image.BILINEAR)
        after = Image.open(io.BytesIO(after_jpeg)).convert("L").resize((96, 60), Image.BILINEAR)
        diff = ImageChops.difference(before, after)
        w, h = diff.size
        values = list(diff.tobytes())
        if regions is not None:
            if not regions:
                # Action context existed but no provable ROI could be derived:
                # an empty region list is NOT permission to compare full screen.
                return False, 0.0, 0.0
            mask = [False] * (w * h)
            for x0, y0, x1, y1 in regions:
                px0 = max(0, min(w - 1, int(float(x0) / 1000.0 * w)))
                px1 = max(px0 + 1, min(w, int(math.ceil(float(x1) / 1000.0 * w))))
                py0 = max(0, min(h - 1, int(float(y0) / 1000.0 * h)))
                py1 = max(py0 + 1, min(h, int(math.ceil(float(y1) / 1000.0 * h))))
                for py in range(py0, py1):
                    row = py * w
                    for px in range(px0, px1):
                        mask[row + px] = True
            selected = [v for v, keep in zip(values, mask) if keep]
        else:
            selected = values
        if not selected:
            return False, 0.0, 0.0
        mean_delta = float(sum(selected)) / float(len(selected))
        changed = sum(1 for level in selected if level >= 12)
        ratio = float(changed) / float(len(selected))
        return bool(mean_delta >= 1.8 or ratio >= 0.012), mean_delta, ratio
    except Exception:
        return False, 0.0, 0.0


def capture_jpeg(
    strokes: list[list[tuple[float, float]]] | None = None,
    quality: int | None = None,
    before: Callable[[], None] | None = None,
    after: Callable[[], None] | None = None,
    max_width: int | None = None,
    display_index: int | None = None,
) -> tuple[str, int, int, bytes]:
    """Capture the selected display, composite red ink, return JPEG base64.

    Returns ``(frame_b64, screen_w, screen_h, jpeg_bytes)`` where screen_w/h are
    logical points used to map normalized 0..1000 action coordinates.
    """
    q = CONFIG.jpeg_quality if quality is None else quality
    idx = CONFIG.display_index if display_index is None else int(display_index)
    screen_w, screen_h = get_screen_size(idx) if idx != CONFIG.display_index else get_screen_size()
    if idx != 0:
        img = screenshot_image(before=before, after=after, display_index=idx)
    else:
        img = screenshot_image(before=before, after=after)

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
