"""Display geometry helpers (multi-monitor aware, top-left global coordinates)."""
from __future__ import annotations

from typing import Any


def cocoa_to_top_left(x: float, y: float, w: float, h: float, primary_h: float) -> tuple[int, int, int, int]:
    """Convert a Cocoa NSScreen frame (origin bottom-left, y up) to top-left global points.

    macOS AX / CGEvent coordinates use the primary display's top-left as (0,0)
    with x right and y down; secondary displays can have negative origins.
    """
    return int(round(x)), int(round(primary_h - (y + h))), int(round(w)), int(round(h))


def list_displays() -> list[dict[str, Any]]:
    try:
        from AppKit import NSScreen

        screens = list(NSScreen.screens())
        if not screens:
            return []
        primary = screens[0].frame()
        primary_h = float(primary.size.height)
        out: list[dict[str, Any]] = []
        for i, s in enumerate(screens):
            f = s.frame()
            w, h = float(f.size.width), float(f.size.height)
            if i == 0:
                rect = (0, 0, int(round(w)), int(round(h)))
            else:
                rect = cocoa_to_top_left(float(f.origin.x), float(f.origin.y), w, h, primary_h)
            try:
                name = str(s.localizedName() or f"Display {i + 1}")
            except Exception:
                name = f"Display {i + 1}"
            out.append({"index": i, "name": name, "x": rect[0], "y": rect[1], "w": rect[2], "h": rect[3]})
        return out
    except Exception:
        return []


def get_display(index: int | None = None) -> dict[str, Any]:
    displays = list_displays()
    if not displays:
        try:
            from AppKit import NSScreen

            f = NSScreen.mainScreen().frame()
            w, h = int(round(f.size.width)), int(round(f.size.height))
        except Exception:
            w, h = 1440, 900
        return {"index": 0, "name": "Primary", "x": 0, "y": 0, "w": w, "h": h}
    idx = 0 if index is None else int(index)
    if idx < 0 or idx >= len(displays):
        idx = 0
    return dict(displays[idx])


def get_display_rect(index: int | None = None) -> tuple[int, int, int, int]:
    d = get_display(index)
    return int(d["x"]), int(d["y"]), int(d["w"]), int(d["h"])


def get_display_origin(index: int | None = None) -> tuple[int, int]:
    x, y, _w, _h = get_display_rect(index)
    return x, y
