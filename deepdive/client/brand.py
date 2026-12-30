"""DeepDive brand assets (twilight-purple whale tail logo).

Static artwork lives in ``deepdive/client/assets`` and mirrors ``design/logo``:
``DeepDive.png`` for the app / Dock / Hub / Dock bar / permission guide icon,
``DeepDiveTemplate.png`` for the monochrome macOS menu-bar template, and
``DeepDive.icns`` for the macOS app bundle.

No dependency on Qt so both the UI runtime and build_app.sh can use it.
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
LOGO_ASSET = ASSETS_DIR / "DeepDive.png"
TEMPLATE_ASSET = ASSETS_DIR / "DeepDiveTemplate.png"
ICNS_ASSET = ASSETS_DIR / "DeepDive.icns"

_RESAMPLE = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.LANCZOS)


def _load_asset(path: Path) -> Image.Image:
    with Image.open(path) as img:
        return img.convert("RGBA")


def render_logo(size: int = 512, *, rounded: bool = True) -> Image.Image:
    """Colored app / Hub / Dock icon from the twilight-purple whale-tail artwork.

    The source PNG already carries the rounded tile transparency; ``rounded`` is
    kept for API compatibility with existing callers.
    """
    img = _load_asset(LOGO_ASSET)
    side = max(16, int(size))
    if img.size == (side, side):
        return img
    return img.resize((side, side), _RESAMPLE)


def render_template(size: int = 44) -> Image.Image:
    """Monochrome menu-bar template glyph (black + alpha, tinted by macOS)."""
    img = _load_asset(TEMPLATE_ASSET)
    side = max(16, int(size))
    if img.size == (side, side):
        return img
    return img.resize((side, side), _RESAMPLE)


def logo_png(size: int = 256) -> bytes:
    buf = io.BytesIO()
    render_logo(size).save(buf, format="PNG")
    return buf.getvalue()


def template_png(size: int = 44) -> bytes:
    buf = io.BytesIO()
    render_template(size).save(buf, format="PNG")
    return buf.getvalue()
