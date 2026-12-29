"""macOS Accessibility (AX) tree + frontmost window context.

Gracefully degrades when Accessibility permission is not granted: the model
still gets a screenshot, just without AX control hints.
"""
from __future__ import annotations

import hashlib
from typing import Any

from .capture import get_screen_origin, get_screen_size

INTERACTIVE_ROLES = {
    "AXButton",
    "AXCheckBox",
    "AXRadioButton",
    "AXTextField",
    "AXTextArea",
    "AXSearchField",
    "AXComboBox",
    "AXPopUpButton",
    "AXMenuButton",
    "AXSlider",
    "AXIncrementor",
    "AXLink",
    "AXTab",
    "AXCell",
    "AXMenuItem",
}

MAX_VISITED = 260
MAX_DEPTH = 8


def is_secure_control(role: str, subrole: str = "") -> bool:
    """Secure/password fields must never be extracted or uploaded."""
    r = str(role or "")
    s = str(subrole or "")
    return r in ("AXSecureTextField",) or s == "AXSecureTextField"


def control_display_title(title: Any, description: Any) -> str:
    """Model-visible title comes from AXTitle/AXDescription only — never AXValue."""
    t = str(title or "").strip()
    if t:
        return t
    return str(description or "").strip()


def frontmost_title(pid: int | None = None) -> str:
    """Title of the frontmost window (used for private-window detection)."""
    try:
        if pid is None:
            pid = int(frontmost_app().get("pid", 0))
        return _window_title(int(pid)) if pid and int(pid) > 0 else ""
    except Exception:
        return ""


def is_trusted() -> bool:
    try:
        from ApplicationServices import AXIsProcessTrusted

        return bool(AXIsProcessTrusted())
    except Exception:
        return False


def _copy_attr(el: Any, attr: str) -> Any:
    try:
        from ApplicationServices import AXUIElementCopyAttributeValue

        err, val = AXUIElementCopyAttributeValue(el, attr, None)
        if err != 0 or val is None:
            return None
        return val
    except Exception:
        return None


def _ax_value(val: Any, value_type: Any) -> Any:
    if val is None:
        return None
    try:
        from ApplicationServices import AXValueGetValue

        res = AXValueGetValue(val, value_type, None)
        if isinstance(res, tuple):
            if len(res) == 2:
                ok, out = res
                return out if ok else None
            return res[-1] if res and res[0] else None
        return res
    except Exception:
        return None


def _point_of(el: Any) -> tuple[float, float] | None:
    try:
        from ApplicationServices import kAXPositionAttribute, kAXValueCGPointType

        val = _copy_attr(el, kAXPositionAttribute)
        pt = _ax_value(val, kAXValueCGPointType)
        if pt is None:
            return None
        return float(getattr(pt, "x", pt[0])), float(getattr(pt, "y", pt[1]))
    except Exception:
        return None


def _size_of(el: Any) -> tuple[float, float] | None:
    try:
        from ApplicationServices import kAXSizeAttribute, kAXValueCGSizeType

        val = _copy_attr(el, kAXSizeAttribute)
        sz = _ax_value(val, kAXValueCGSizeType)
        if sz is None:
            return None
        return float(getattr(sz, "width", sz[0])), float(getattr(sz, "height", sz[1]))
    except Exception:
        return None


def frontmost_app() -> dict[str, Any]:
    """Return {'app', 'pid', 'bundle_id'} of the frontmost application."""
    try:
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return {"app": "", "pid": 0, "bundle_id": ""}
        return {
            "app": str(app.localizedName() or ""),
            "pid": int(app.processIdentifier()),
            "bundle_id": str(app.bundleIdentifier() or ""),
        }
    except Exception:
        return {"app": "", "pid": 0, "bundle_id": ""}


def _window_title(pid: int) -> str:
    try:
        from ApplicationServices import AXUIElementCreateApplication, kAXTitleAttribute, kAXWindowsAttribute

        el = AXUIElementCreateApplication(pid)
        wins = _copy_attr(el, kAXWindowsAttribute)
        if wins and len(wins) > 0:
            title = _copy_attr(wins[0], kAXTitleAttribute)
            if title:
                return str(title)[:80]
    except Exception:
        pass
    return ""


def list_open_windows(front_pid: int = 0) -> list[str]:
    """Format: ``App | WindowTitle`` for running regular apps (up to 8)."""
    out: list[str] = []
    try:
        from AppKit import NSWorkspace

        apps = NSWorkspace.sharedWorkspace().runningApplications()
        for app in apps:
            try:
                if int(app.activationPolicy()) != 0:  # NSApplicationActivationPolicyRegular
                    continue
                name = str(app.localizedName() or "").strip()
                if not name:
                    continue
                pid = int(app.processIdentifier())
                title = _window_title(pid) if (pid == front_pid or len(out) < 4) else ""
                out.append(f"{name} | {title}" if title else name)
                if len(out) >= 8:
                    break
            except Exception:
                continue
    except Exception:
        pass
    return out


def normalize_point(
    cx: float,
    cy: float,
    origin_x: float,
    origin_y: float,
    screen_w: int,
    screen_h: int,
) -> tuple[int, int]:
    """Global top-left points -> normalized 0..1000 relative to the selected display."""
    w = max(1, int(screen_w))
    h = max(1, int(screen_h))
    nx = (float(cx) - float(origin_x)) / w * 1000.0
    ny = (float(cy) - float(origin_y)) / h * 1000.0
    return (
        int(round(max(0.0, min(1000.0, nx)))),
        int(round(max(0.0, min(1000.0, ny)))),
    )


def extract_controls(
    pid: int,
    screen_w: int,
    screen_h: int,
    max_controls: int = 28,
    meta: dict[str, Any] | None = None,
    origin_x: int = 0,
    origin_y: int = 0,
) -> list[dict[str, Any]]:
    """BFS the application's AX tree and return interactive controls with coords.

    A local-only digest of interactive control values (including text field
    contents such as an email recipient) is stored in ``meta['fingerprint']``
    for confirmation binding; raw values are never sent to the model.
    """
    if meta is not None:
        meta["fingerprint"] = ""
    if pid <= 0 or not is_trusted():
        return []
    try:
        from ApplicationServices import (
            AXUIElementCreateApplication,
            kAXChildrenAttribute,
            kAXDescriptionAttribute,
            kAXRoleAttribute,
            kAXSubroleAttribute,
            kAXTitleAttribute,
            kAXValueAttribute,
        )
    except Exception:
        return []

    hasher = hashlib.sha256()
    controls: list[dict[str, Any]] = []
    try:
        root = AXUIElementCreateApplication(pid)
        queue: list[tuple[Any, int]] = [(root, 0)]
        visited = 0
        while queue and visited < MAX_VISITED and len(controls) < max_controls:
            el, depth = queue.pop(0)
            visited += 1
            try:
                role = _copy_attr(el, kAXRoleAttribute) or ""
                role = str(role)
                subrole = str(_copy_attr(el, kAXSubroleAttribute) or "")
                if role in INTERACTIVE_ROLES:
                    # Never read or upload secure/password fields at all.
                    if is_secure_control(role, subrole):
                        continue
                    title = control_display_title(
                        _copy_attr(el, kAXTitleAttribute) or "",
                        _copy_attr(el, kAXDescriptionAttribute) or "",
                    )
                    raw_value = _copy_attr(el, kAXValueAttribute)
                    value_str = raw_value if isinstance(raw_value, str) else ""
                    # Values (unsent drafts, recipient names, etc.) stay local-only:
                    # they feed the confirmation fingerprint hash, never model-visible titles.
                    pos = _point_of(el)
                    size = _size_of(el)
                    try:
                        hasher.update(
                            f"{role}|{title}|{value_str}|{pos}|{size}".encode("utf-8", errors="ignore")
                        )
                    except Exception:
                        pass
                    if title and pos is not None and size is not None:
                        cx = pos[0] + size[0] / 2.0
                        cy = pos[1] + size[1] / 2.0
                        rel_x, rel_y = cx - origin_x, cy - origin_y
                        if 0 <= rel_x <= screen_w and 0 <= rel_y <= screen_h:
                            nx, ny = normalize_point(cx, cy, origin_x, origin_y, screen_w, screen_h)
                            controls.append(
                                {
                                    "id": len(controls) + 1,
                                    "role": role,
                                    "title": title[:24],
                                    "x": nx,
                                    "y": ny,
                                }
                            )
                if depth < MAX_DEPTH:
                    children = _copy_attr(el, kAXChildrenAttribute)
                    if children:
                        for ch in list(children)[:60]:
                            queue.append((ch, depth + 1))
            except Exception:
                continue
    except Exception:
        pass
    if meta is not None and visited > 0:
        meta["fingerprint"] = hasher.hexdigest()[:32]
    return controls


def collect_context(mode: str = "control") -> dict[str, Any]:
    """Collect everything the planner needs about the current screen."""
    screen_w, screen_h = get_screen_size()
    origin_x, origin_y = get_screen_origin()
    info = frontmost_app()
    pid = int(info.get("pid", 0))
    title = _window_title(pid) if pid > 0 else ""
    meta: dict[str, Any] = {}
    controls = (
        extract_controls(pid, screen_w, screen_h, meta=meta, origin_x=origin_x, origin_y=origin_y)
        if pid > 0
        else []
    )
    windows = list_open_windows(pid)
    return {
        "screen_w": screen_w,
        "screen_h": screen_h,
        "screen_origin_x": origin_x,
        "screen_origin_y": origin_y,
        "foreground_app": info.get("app", ""),
        "foreground_title": title,
        "open_windows": windows,
        "ax_controls": controls,
        "ax_fingerprint": str(meta.get("fingerprint") or ""),
        "mode": mode,
        "platform": "macos",
    }
