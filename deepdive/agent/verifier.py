"""Read-only observation verifier used by the runtime's verifier subagent."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VerificationVerdict:
    verified: bool
    reason: str
    mean_delta: float = 0.0
    changed_ratio: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "verified": self.verified,
            "reason": self.reason,
            "mean_delta": self.mean_delta,
            "changed_ratio": self.changed_ratio,
        }


_TARGET_ACTS = {"click", "double_click", "right_click", "type"}
_NO_EFFECT_ACTS = {"wait", "release_all"}
# Large area of the foreground window, excluding the macOS menu bar/status
# items and Dock. Used for keyboard/app-level effects where no pointer target
# exists (typing into a focused field, app switch/open).
_CONTENT_ROI = (25.0, 120.0, 975.0, 920.0)
_OTHER_VISUAL_ACTS = {
    "hotkey", "scroll", "drag", "key_hold", "key_down", "key_up",
    "mouse_hold", "mouse_down", "mouse_up", "mouse_move_relative",
}


def _clamp_box(x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
    x0, x1 = sorted((max(0.0, min(1000.0, float(x0))), max(0.0, min(1000.0, float(x1)))))
    y0, y1 = sorted((max(0.0, min(1000.0, float(y0))), max(0.0, min(1000.0, float(y1)))))
    if x1 - x0 < 12.0:
        mid = (x0 + x1) / 2.0
        x0, x1 = max(0.0, mid - 6.0), min(1000.0, mid + 6.0)
    if y1 - y0 < 12.0:
        mid = (y0 + y1) / 2.0
        y0, y1 = max(0.0, mid - 6.0), min(1000.0, mid + 6.0)
    return x0, y0, x1, y1


def action_effect_regions(actions: list[dict] | None) -> list[tuple[float, float, float, float]]:
    """Derive conservative normalized ROIs from the actions just executed.

    A click's effect should be visible around the click target; unrelated menu
    bar clocks, videos or notifications elsewhere must not count as proof.
    """
    regions: list[tuple[float, float, float, float]] = []
    for action in actions or []:
        if not isinstance(action, dict):
            continue
        act = str(action.get("act") or "")
        try:
            x = float(action.get("x")) if action.get("x") is not None else None
            y = float(action.get("y")) if action.get("y") is not None else None
            x2 = float(action.get("x2")) if action.get("x2") is not None else None
            y2 = float(action.get("y2")) if action.get("y2") is not None else None
        except Exception:
            x = y = x2 = y2 = None
        if act in _TARGET_ACTS and x is not None and y is not None:
            rx = 300.0 if act == "type" else 150.0
            ry = 230.0 if act == "type" else 160.0
            regions.append(_clamp_box(x - rx, y - ry, x + rx, y + ry))
        elif act == "type":
            # Typing without x/y targets the currently focused field; only the
            # content region is predictable (never the menu bar/clock shell).
            regions.append(_CONTENT_ROI)
        elif act == "drag" and None not in (x, y, x2, y2):
            regions.append(_clamp_box(min(x, x2) - 100, min(y, y2) - 100, max(x, x2) + 100, max(y, y2) + 100))
        elif act in _OTHER_VISUAL_ACTS or act in ("open_app", "focus_window"):
            # Keyboard/scroll/app switching can redraw a large content area;
            # exclude the outer shell rather than using 100% full screen.
            regions.append(_CONTENT_ROI)
    return regions


def requires_visual_verification(actions: list[dict] | None) -> bool:
    """Whether at least one executed action should produce a visible effect."""
    for action in actions or []:
        if not isinstance(action, dict):
            continue
        act = str(action.get("act") or "")
        if act in _TARGET_ACTS or act in _OTHER_VISUAL_ACTS:
            return True
        if act == "open_app" or act == "focus_window":
            return True
        if act not in _NO_EFFECT_ACTS and act not in {"annotate", "callout", "draw"}:
            return True
    return False


def verify_frame_change(
    before_jpeg: bytes,
    after_jpeg: bytes,
    *,
    actions: list[dict] | None = None,
) -> VerificationVerdict:
    """Compare local frames; decode failure or no visible effect is unverified."""
    if not before_jpeg or not after_jpeg:
        return VerificationVerdict(False, "missing_fresh_baseline")
    try:
        from ..client.capture import visual_effect_observed

        regions = action_effect_regions(actions) if actions is not None else None
        observed, mean_delta, changed_ratio = visual_effect_observed(before_jpeg, after_jpeg, regions=regions)
    except Exception:
        return VerificationVerdict(False, "verifier_unavailable")
    if observed:
        return VerificationVerdict(True, "visible_change_in_action_region", mean_delta, changed_ratio)
    return VerificationVerdict(False, "no_observable_change_in_action_region", mean_delta, changed_ratio)
