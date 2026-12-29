"""macOS screen capture + red-ink compositing for DeepDive."""
from __future__ import annotations

import base64
import io
import os
import subprocess
import tempfile
from typing import Callable

from PIL import Image, ImageDraw

from ..config import CONFIG


def screen_capture_allowed() -> bool:
    """Best-effort preflight so missing Screen Recording permission fails early."""
    try:
        from Quartz import CGPreflightScreenCaptureAccess

        return bool(CGPreflightScreenCaptureAccess())
    except Exception:
        return True


def get_screen_size() -> tuple[int, int]:
    """Logical size of the main display in points (overlay / AX coordinate space)."""
    try:
        from AppKit import NSScreen

        f = NSScreen.mainScreen().frame()
        return int(f.size.width), int(f.size.height)
    except Exception:
        try:
            from Quartz import CGDisplayPixelsHigh, CGDisplayPixelsWide, CGMainDisplayID

            d = CGMainDisplayID()
            return int(CGDisplayPixelsWide(d)), int(CGDisplayPixelsHigh(d))
        except Exception:
            return 1440, 900


def screenshot_image(before: Callable[[], None] | None = None, after: Callable[[], None] | None = None) -> Image.Image:
    if not screen_capture_allowed():
        raise RuntimeError(
            "screencapture failed — 缺少「屏幕录制」权限，请在系统设置 → 隐私与安全性中给终端/Python 授权后重启"
        )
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
                ["/usr/sbin/screencapture", "-x", "-t", "jpg", tmp.name],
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


def capture_jpeg(
    strokes: list[list[tuple[float, float]]] | None = None,
    quality: int | None = None,
    before: Callable[[], None] | None = None,
    after: Callable[[], None] | None = None,
    max_width: int | None = None,
) -> tuple[str, int, int, bytes]:
    """Capture the main screen, composite the user's red ink, return JPEG base64.

    Returns ``(frame_b64, screen_w, screen_h, jpeg_bytes)`` where screen_w/h are
    logical points used to map normalized 0..1000 action coordinates.
    """
    q = CONFIG.jpeg_quality if quality is None else quality
    screen_w, screen_h = get_screen_size()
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
