"""Permission checks and System Settings deep links for macOS onboarding."""
from __future__ import annotations

import subprocess
import sys

PANES = {
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
}

_MIC_NAMES = {0: "not_determined", 1: "restricted", 2: "denied", 3: "authorized"}


def accessibility_granted() -> bool:
    try:
        from .ax import is_trusted

        return bool(is_trusted())
    except Exception:
        return False


def screen_recording_granted() -> bool | None:
    try:
        from Quartz import CGPreflightScreenCaptureAccess

        return bool(CGPreflightScreenCaptureAccess())
    except Exception:
        return None


def microphone_status() -> str:
    """Return authorized / denied / not_determined / restricted / unknown."""
    if sys.platform != "darwin":
        return "unknown"
    try:
        import objc

        ns = {}
        objc.loadBundle(
            "AVFoundation",
            ns,
            bundle_path="/System/Library/Frameworks/AVFoundation.framework",
            scan_classes=False,
        )
        cls = ns.get("AVCaptureDevice")
        if cls is None:
            return "unknown"
        status = int(cls.authorizationStatusForMediaType_("soun"))
        return _MIC_NAMES.get(status, "unknown")
    except Exception:
        return "unknown"


def open_pane(kind: str) -> bool:
    url = PANES.get(str(kind))
    if not url:
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["/usr/bin/open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def snapshot() -> dict[str, str]:
    """Permission states for onboarding UI."""
    ax = "granted" if accessibility_granted() else "missing"
    scr = screen_recording_granted()
    screen = "granted" if scr is True else ("missing" if scr is False else "unknown")
    mic = microphone_status()
    if mic == "authorized":
        mic = "granted"
    elif mic in ("denied", "restricted"):
        mic = "missing"
    elif mic == "not_determined":
        mic = "unknown"
    return {"accessibility": ax, "screen": screen, "microphone": mic}
