"""Apple SwiftUI/macOS semantic styling overrides for DeepDive's Qt surfaces.

The palette follows macOS semantic colors (window background, grouped surface,
inset control fill, label hierarchy) while keeping DeepDive's selectable accent
palette.  These overrides intentionally avoid decorative gradients, oversized
radii and sub-10pt metadata, following macOS 26/27 SwiftUI guidance.
"""
from __future__ import annotations

import threading

from .themes import palette as named_palette


def _hex_rgb(value: str) -> tuple[int, int, int]:
    h = str(value).lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgba(value: str, alpha: float) -> str:
    r, g, b = _hex_rgb(value)
    return f"rgba({r},{g},{b},{max(0, min(255, int(round(alpha * 255))))})"


_A11Y_LOCK = threading.Lock()
# Replaced as a whole dict on every update (never mutated in place) so readers
# that take a local snapshot can never observe a half-updated combination.
_A11Y: dict[str, bool] = {
    "reduce_motion": False,
    "reduce_transparency": False,
    "increase_contrast": False,
}


def set_accessibility(
    *,
    reduce_motion: bool | None = None,
    reduce_transparency: bool | None = None,
    increase_contrast: bool | None = None,
) -> dict[str, bool]:
    """Update cached macOS accessibility display settings (System Settings → Accessibility)."""
    global _A11Y
    with _A11Y_LOCK:
        updated = dict(_A11Y)
        if reduce_motion is not None:
            updated["reduce_motion"] = bool(reduce_motion)
        if reduce_transparency is not None:
            updated["reduce_transparency"] = bool(reduce_transparency)
        if increase_contrast is not None:
            updated["increase_contrast"] = bool(increase_contrast)
        _A11Y = updated
    return dict(updated)


def accessibility() -> dict[str, bool]:
    return dict(_A11Y)


def reduce_motion() -> bool:
    return bool(_A11Y["reduce_motion"])


def reduce_transparency() -> bool:
    return bool(_A11Y["reduce_transparency"])


def increase_contrast() -> bool:
    return bool(_A11Y["increase_contrast"])


def tokens(light: bool, theme_name: str = "violet") -> dict[str, str]:
    p = named_palette(theme_name)
    accent = p.accent(light)
    on_accent = "#1d1d1f" if _luminance(accent) > 165 else "#ffffff"
    a11y = _A11Y  # atomic snapshot
    t = {
        "window": "#f5f5f7" if light else "#1c1c1e",
        "surface": "#ffffff" if light else "#2c2c2e",
        "surface2": "#f2f2f7" if light else "#3a3a3c",
        "inset": "#e9e9ee" if light else "#323236",
        "text": "#1d1d1f" if light else "#f5f5f7",
        "text2": "#6e6e73" if light else "#a1a1a6",
        "text3": "#8e8e93" if light else "#8e8e93",
        "separator": "#d1d1d6" if light else "#48484a",
        "border": rgba("#3c3c43", 0.18 if light else 0.34) if light else rgba("#ffffff", 0.16),
        "hover": rgba("#000000", 0.055) if light else rgba("#ffffff", 0.08),
        "pressed": rgba("#000000", 0.10) if light else rgba("#ffffff", 0.14),
        "selection": rgba(accent, 0.16),
        "accent": accent,
        "accent_hover": p.accent_hover(light),
        "on_accent": on_accent,
        "accent_soft": rgba(accent, 0.12),
        "accent_border": rgba(accent, 0.42),
        "window_alpha": rgba("#f5f5f7", 0.96) if light else rgba("#1c1c1e", 0.96),
        "surface_alpha": rgba("#ffffff", 0.86) if light else rgba("#2c2c2e", 0.86),
        "control_alpha": rgba("#ffffff", 0.78) if light else rgba("#3a3a3c", 0.78),
        "red": "#ff3b30",
        "green": "#34c759" if light else "#30d158",
        "orange": "#ff9500" if light else "#ff9f0a",
        "gray": "#8e8e93",
        "fill": "#e9e9eb" if light else "#39393d",
        "scrim": rgba("#000000", 0.40),
    }
    if a11y["increase_contrast"]:
        # Increase Contrast: full-strength labels and stronger separators/hairlines.
        t["text"] = "#000000" if light else "#ffffff"
        t["text2"] = "#3a3a3c" if light else "#d1d1d6"
        t["text3"] = "#48484a" if light else "#aeaeb2"
        t["separator"] = "#8e8e93"
        t["border"] = rgba("#000000", 0.42) if light else rgba("#ffffff", 0.42)
        t["hover"] = rgba("#000000", 0.12) if light else rgba("#ffffff", 0.16)
        t["pressed"] = rgba("#000000", 0.18) if light else rgba("#ffffff", 0.24)
    if a11y["reduce_transparency"]:
        # Reduce Transparency: translucent chrome becomes opaque surfaces.
        t["window_alpha"] = t["window"]
        t["surface_alpha"] = t["surface"]
        t["control_alpha"] = t["surface2"]
    return t


def _luminance(value: str) -> float:
    r, g, b = _hex_rgb(value)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def on_color(background: str) -> str:
    """Readable label colour (label or white) for a filled semantic control."""
    try:
        return "#1d1d1f" if _luminance(background) > 150 else "#ffffff"
    except Exception:
        return "#ffffff"


def qss(bundle: str, light: bool, theme_name: str = "violet") -> str:
    t = tokens(light, theme_name)
    if bundle == "control":
        return (
            f"QWidget {{ font-family: \".AppleSystemUIFont\", \"SF Pro Text\", \"PingFang SC\"; font-size: 13px; color: {t['text']}; }}"
            f"QWidget#cpRoot, QWidget#cpContent, QWidget#cpTopBar {{ background: {t['window']}; }}"
            f"QLabel#cpBrandTitle {{ font-size: 14px; font-weight: 600; color: {t['text']}; background: transparent; }}"
            f"QPushButton#cpTopTab {{ background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 4px 14px; min-width: 70px; font-size: 13px; font-weight: 500; color: {t['text2']}; }}"
            f"QPushButton#cpTopTab:hover {{ background: {t['hover']}; color: {t['text']}; }}"
            f"QPushButton#cpTopTab:checked {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']}; font-weight: 600; }}"
            f"QPushButton#cpTopTab:pressed {{ background: {t['pressed']}; color: {t['text']}; }}"
            f"QPushButton#cpIconBtn {{ background: transparent; border: 1px solid transparent; border-radius: 7px; color: {t['text2']}; font-size: 15px; }}"
            f"QPushButton#cpIconBtn:hover {{ background: {t['hover']}; color: {t['text']}; }}"
            f"QPushButton#cpIconBtn:pressed {{ background: {t['pressed']}; color: {t['text']}; }}"
            f"QLabel#cpBrandIcon {{ background: transparent; }}"
            f"QLabel#cpGreenDot {{ font-size: 10px; color: {t['green']}; background: transparent; }}"
            f"QLabel#cpProviderChev {{ font-size: 14px; color: {t['text3']}; background: transparent; }}"
            f"QComboBox#cpCombo QLineEdit {{ background: transparent; border: none; padding: 0; color: {t['text']}; }}"
            f"QFrame#cpCard {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
            f"QFrame#cpProviderRow, QFrame#cpRow {{ background: transparent; border: none; }}"
            f"QFrame#cpSep {{ background: {t['separator']}; border: none; max-height: 1px; }}"
            f"QLabel#cpProviderIcon {{ background: {t['surface2']}; border: 1px solid {t['separator']}; border-radius: 8px; }}"
            f"QLabel#cpSummary, QLabel#cpSource, QLabel#cpHint, QLabel#cpStatus {{ font-size: 11px; color: {t['text2']}; background: transparent; }}"
            f"QLabel#cpProviderName, QLabel#cpRowTitle {{ font-size: 13px; font-weight: 500; color: {t['text']}; background: transparent; }}"
            f"QLabel#cpProviderSub, QLabel#cpProviderKey, QLabel#cpRowValue {{ font-size: 12px; color: {t['text2']}; background: transparent; }}"
            f"QComboBox#cpCombo, QLineEdit#cpEdit, QSpinBox, QDoubleSpinBox {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 6px; padding: 3px 9px; font-size: 13px; color: {t['text']}; selection-background-color: {t['accent_soft']}; }}"
            f"QComboBox#cpCombo:hover, QLineEdit#cpEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {t['text3']}; }}"
            f"QComboBox#cpCombo:focus, QLineEdit#cpEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {t['accent']}; }}"
            f"QComboBox QAbstractItemView {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']}; selection-background-color: {t['accent_soft']}; selection-color: {t['text']}; outline: none; }}"
            f"QPushButton#cpPill, QPushButton#cpSelect {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 6px; padding: 4px 11px; font-size: 12px; color: {t['text']}; }}"
            f"QPushButton#cpPill:hover, QPushButton#cpSelect:hover {{ background: {t['surface2']}; }}"
            f"QPushButton#cpPill:pressed, QPushButton#cpSelect:pressed {{ background: {t['pressed']}; }}"
            f"QPushButton#cpPrimary {{ background: {t['accent']}; color: {t['on_accent']}; border: none; border-radius: 6px; padding: 4px 15px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton#cpPrimary:hover, QPushButton#cpPrimary:pressed {{ background: {t['accent_hover']}; color: {t['on_accent']}; }}"
            f"QPushButton#cpDanger {{ background: {rgba(t['red'], 0.10)}; border: 1px solid {rgba(t['red'], 0.30)}; border-radius: 6px; color: {t['red']}; font-size: 12px; padding: 4px 11px; }}"
            f"QPushButton#cpDanger:hover {{ background: {rgba(t['red'], 0.18)}; }}"
            f"QPushButton#cpDanger:pressed {{ background: {rgba(t['red'], 0.26)}; }}"
            f"QScrollArea#cpScroll {{ background: transparent; border: none; }}"
            f"QPushButton#cpTopTab:focus, QPushButton#cpIconBtn:focus, QPushButton#cpPill:focus, QPushButton#cpSelect:focus, QPushButton#cpDanger:focus {{ border: 2px solid {t['accent']}; }}"
            f"QComboBox#cpCombo::drop-down {{ border: none; width: 24px; }}"
            f"QFrame#numField {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 6px; }}"
            f"QFrame#numField[focused=\"true\"] {{ border: 2px solid {t['accent']}; }}"
            f"QDoubleSpinBox#numEdit {{ background: transparent; border: none; border-radius: 0; padding: 0 6px 0 9px; font-size: 13px; color: {t['text']}; selection-background-color: {t['accent_soft']}; }}"
            f"QDoubleSpinBox#numEdit::up-button, QDoubleSpinBox#numEdit::down-button {{ width: 0px; height: 0px; border: none; background: transparent; }}"
            f"QDoubleSpinBox#numEdit:focus {{ border: none; }}"
            f"QPushButton#numStepBtn {{ background: transparent; border: none; border-left: 1px solid {t['separator']}; border-radius: 0; padding: 0; margin: 0; color: {t['text']}; font-size: 15px; font-weight: 500; }}"
            f"QPushButton#numStepBtn:hover {{ background: {t['hover']}; }}"
            f"QPushButton#numStepBtn:pressed {{ background: {t['pressed']}; }}"
            f"QPushButton#numStepBtn:disabled {{ color: {t['text3']}; background: transparent; }}"
            f"QScrollArea#cpScroll QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 1px; }}"
            f"QScrollArea#cpScroll QScrollBar::handle:vertical {{ background: {rgba(t['text2'], 0.32)}; border-radius: 3px; min-height: 28px; margin: 0 1px; }}"
            f"QScrollArea#cpScroll QScrollBar::handle:vertical:hover {{ background: {rgba(t['text2'], 0.5)}; }}"
            f"QScrollArea#cpScroll QScrollBar::add-line:vertical, QScrollArea#cpScroll QScrollBar::sub-line:vertical {{ border: none; background: transparent; height: 0px; width: 0px; }}"
            f"QScrollArea#cpScroll QScrollBar::add-page:vertical, QScrollArea#cpScroll QScrollBar::sub-page:vertical {{ border: none; background: transparent; }}"
            f"QScrollArea#cpScroll, QScrollArea#cpScroll > QWidget > QWidget {{ background: transparent; }}"
        )
    if bundle == "hub":
        return (
            f"QFrame#card {{ background: {t['window_alpha']}; border: 1px solid {t['border']}; border-radius: 14px; }}"
            f"QLabel#title {{ font-size: 14px; font-weight: 600; color: {t['text']}; background: transparent; }}"
            f"QLabel#subtitle {{ font-size: 11px; color: {t['text2']}; background: transparent; }}"
            f"QLabel#status {{ font-size: 11px; font-weight: 500; color: {t['text']}; background: {t['inset']}; border: none; border-radius: 6px; padding: 3px 8px; }}"
            f"QFrame#tabBar {{ background: {t['inset']}; border: none; border-radius: 8px; }}"
            f"QPushButton#tab {{ background: transparent; border: 1px solid transparent; border-radius: 6px; font-size: 12px; font-weight: 500; color: {t['text2']}; padding: 3px 9px; }}"
            f"QPushButton#tab:hover {{ color: {t['text']}; }}"
            f"QPushButton#tab:pressed {{ background: {t['hover']}; color: {t['text']}; }}"
            f"QPushButton#tab:checked {{ background: {t['surface']}; border: 1px solid {t['border']}; color: {t['text']}; font-weight: 600; }}"
            f"QFrame#statCard, QFrame#insightCard, QFrame#settingsGroup, QFrame#listCard {{ background: {t['surface_alpha']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
            f"QFrame#group {{ background: {t['inset']}; border: 1px solid {t['border']}; border-radius: 9px; }}"
            f"QFrame#dangerCard {{ background: {rgba(t['red'], 0.08)}; border: 1px solid {rgba(t['red'], 0.18)}; border-radius: 10px; }}"
            f"QFrame#rowSep {{ background: {t['separator']}; border: none; max-height: 1px; }}"
            f"QLabel#statLabel, QLabel#miniStatLabel {{ font-size: 10px; color: {t['text2']}; background: transparent; }}"
            f"QLabel#statValue {{ font-size: 17px; font-weight: 600; color: {t['text']}; background: transparent; }}"
            f"QLabel#miniStatValue {{ font-size: 15px; font-weight: 600; color: {t['text']}; background: transparent; }}"
            f"QLabel#insightTitle, QLabel#section {{ font-size: 11px; font-weight: 600; color: {t['text2']}; background: transparent; }}"
            f"QLabel#insightHint {{ font-size: 10px; color: {t['text2']}; background: transparent; }}"
            f"QLabel#note, QLabel#hint {{ font-size: 10px; color: {t['text2']}; background: transparent; }}"
            f"QFrame#memoryRow {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 8px; }}"
            f"QLabel#memoryMeta {{ color: {t['text2']}; font-size: 10px; background: transparent; border: none; }}"
            f"QLabel#memoryTitle, QLabel#agentActivity {{ color: {t['text']}; font-size: 11px; background: transparent; border: none; }}"
            f"QPushButton#memoryDelete {{ background: transparent; border: 1px solid transparent; border-radius: 5px; color: {t['text2']}; font-size: 10px; }}"
            f"QPushButton#memoryDelete:hover {{ background: {rgba(t['red'], 0.12)}; color: {t['red']}; }}"
            f"QPushButton#memoryDelete:pressed {{ background: {rgba(t['red'], 0.2)}; color: {t['red']}; }}"
            f"QScrollArea#memoryScroll, QScrollArea#memoryScroll > QWidget > QWidget {{ background: transparent; }}"
            f"QScrollArea#memoryScroll QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 1px; }}"
            f"QScrollArea#memoryScroll QScrollBar::handle:vertical {{ background: {rgba(t['text2'], 0.32)}; border-radius: 3px; min-height: 28px; margin: 0 1px; }}"
            f"QScrollArea#memoryScroll QScrollBar::add-line:vertical, QScrollArea#memoryScroll QScrollBar::sub-line:vertical {{ border: none; background: transparent; height: 0px; width: 0px; }}"
            f"QScrollArea#memoryScroll QScrollBar::add-page:vertical, QScrollArea#memoryScroll QScrollBar::sub-page:vertical {{ border: none; background: transparent; }}"
            f"QPushButton#tile {{ background: {t['control_alpha']}; border: 1px solid {t['border']}; border-radius: 10px; padding: 7px 6px; font-size: 13px; font-weight: 500; color: {t['text']}; }}"
            f"QPushButton#tile:hover {{ background: {t['accent_soft']}; border-color: {t['accent_border']}; }}"
            f"QPushButton#tile:checked {{ background: {t['accent_soft']}; border-color: {t['accent']}; color: {t['accent']}; }}"
            f"QPushButton#tile:pressed {{ background: {t['pressed']}; }}"
            f"QPushButton#callBtn {{ background: {t['accent']}; color: {t['on_accent']}; border: none; border-radius: 8px; font-size: 13px; font-weight: 600; }}"
            f"QPushButton#callBtn:hover, QPushButton#callBtn:pressed {{ background: {t['accent_hover']}; color: {t['on_accent']}; }}"
            f"QPushButton#settingRow {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 8px; padding: 4px 12px; font-size: 12px; font-weight: 500; color: {t['text']}; text-align: left; }}"
            f"QPushButton#settingRow:hover {{ background: {t['hover']}; border-color: {t['separator']}; }}"
            f"QPushButton#groupbtn {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 3px 8px; font-size: 12px; font-weight: 500; color: {t['text']}; }}"
            f"QPushButton#groupbtn:hover {{ background: {t['hover']}; }}"
            f"QPushButton#groupbtn:pressed {{ background: {t['pressed']}; }}"
            f"QPushButton#groupbtn:disabled {{ color: {t['text3']}; }}"
            f"QPushButton#row {{ background: transparent; border: none; text-align: left; padding: 4px 10px; border-radius: 6px; font-size: 12px; font-weight: 400; color: {t['text']}; }}"
            f"QPushButton#row:hover {{ background: {t['hover']}; }}"
            f"QPushButton#row:pressed {{ background: {t['pressed']}; }}"
            f"QPushButton#rowQuit {{ background: transparent; border: none; text-align: left; padding: 4px 10px; border-radius: 6px; font-size: 12px; color: {t['red']}; }}"
            f"QPushButton#rowQuit:hover {{ background: {rgba(t['red'], 0.12)}; }}"
            f"QPushButton#quickBtn, QPushButton#hubPanelBtn {{ background: {t['control_alpha']}; border: 1px solid {t['border']}; border-radius: 6px; font-size: 11px; font-weight: 500; color: {t['text']}; padding: 2px 8px; }}"
            f"QPushButton#quickBtn:hover, QPushButton#hubPanelBtn:hover {{ background: {t['accent_soft']}; border-color: {t['accent_border']}; color: {t['text']}; }}"
            f"QPushButton#quickBtn:pressed, QPushButton#hubPanelBtn:pressed {{ background: {t['pressed']}; color: {t['text']}; }}"
            f"QPushButton#quickDanger {{ background: {rgba(t['red'], 0.08)}; border: 1px solid {rgba(t['red'], 0.24)}; border-radius: 6px; font-size: 11px; font-weight: 500; color: {t['red']}; }}"
            f"QPushButton#quickDanger:hover {{ background: {rgba(t['red'], 0.15)}; }}"
            f"QPushButton#quickDanger:pressed {{ background: {rgba(t['red'], 0.22)}; }}"
            f"QComboBox#hubMode, QComboBox#chartCombo {{ background: {t['inset']}; border: 1px solid {t['border']}; border-radius: 6px; padding: 3px 8px; font-size: 11px; color: {t['text']}; }}"
            f"QComboBox#hubMode:focus, QComboBox#chartCombo:focus {{ border-color: {t['accent']}; }}"
            f"QPushButton#tab:focus, QPushButton#tile:focus, QPushButton#settingRow:focus, QPushButton#quickBtn:focus, QPushButton#hubPanelBtn:focus, QPushButton#groupbtn:focus, QPushButton#rowQuit:focus {{ border: 2px solid {t['accent']}; }}"
        )
    if bundle == "call":
        return (
            f"QFrame#callCard {{ background: {t['window_alpha']}; border: 1px solid {t['border']}; border-radius: 14px; }}"
            f"QLabel#callTitle {{ font-size: 13px; font-weight: 600; color: {t['text']}; background: transparent; }}"
            f"QLabel#callSub, QLabel#callTimer {{ font-size: 11px; color: {t['text2']}; background: transparent; }}"
            f"QFrame#callBubble {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
            f"QLabel#callTranscript {{ font-size: 13px; color: {t['text']}; background: transparent; }}"
            f"QLineEdit#callEdit {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 7px; padding: 0 9px; font-size: 13px; color: {t['text']}; }}"
            f"QLineEdit#callEdit:focus {{ border-color: {t['accent']}; }}"
            f"QPushButton#callMic {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 7px; font-size: 11px; font-weight: 500; color: {t['text']}; padding: 4px 8px; }}"
            f"QPushButton#callMic:hover {{ background: {t['surface2']}; }}"
            f"QPushButton#callMic:pressed {{ background: {t['pressed']}; }}"
            f"QPushButton#callSend {{ background: {t['accent']}; border: none; border-radius: 7px; font-size: 12px; font-weight: 600; color: {t['on_accent']}; padding: 4px 10px; }}"
            f"QPushButton#callSend:hover, QPushButton#callSend:pressed {{ background: {t['accent_hover']}; color: {t['on_accent']}; }}"
            f"QPushButton#callEnd {{ background: {t['red']}; border: none; border-radius: 7px; font-size: 12px; font-weight: 600; color: #ffffff; padding: 4px 10px; }}"
            f"QPushButton#callEnd:hover, QPushButton#callEnd:pressed {{ background: #d92d20; }}"
        )
    if bundle == "dock":
        return (
            f"QFrame#dockCard {{ background: {t['window_alpha']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
            f"QLabel#dockStatus {{ font-size: 12px; font-weight: 500; color: {t['text']}; background: transparent; }}"
            f"QLineEdit#dockEdit {{ background: transparent; border: none; color: {t['text']}; font-size: 14px; padding: 0 4px; }}"
            f"QPushButton#dockBtn {{ background: {t['control_alpha']}; color: {t['text']}; border: 1px solid {t['border']}; border-radius: 7px; padding: 4px 10px; font-size: 12px; font-weight: 500; }}"
            f"QPushButton#dockBtn:hover {{ background: {t['surface2']}; }}"
            f"QPushButton#dockBtn:pressed {{ background: {t['pressed']}; }}"
            f"QPushButton#dockBtn:focus {{ border: 2px solid {t['accent']}; }}"
            f"QPushButton#dockStop {{ background: {t['red']}; color: #ffffff; border: none; border-radius: 7px; font-size: 13px; font-weight: 600; }}"
            f"QPushButton#dockStop:hover, QPushButton#dockStop:pressed {{ background: #d92d20; }}"
        )
    if bundle == "permission":
        return (
            f"QFrame#permCard {{ background: {t['window_alpha']}; border: 1px solid {t['border']}; border-radius: 14px; }}"
            f"QLabel#permTitle {{ font-size: 17px; font-weight: 600; color: {t['text']}; background: transparent; }}"
            f"QLabel#permSub {{ font-size: 12px; color: {t['text2']}; background: transparent; }}"
            f"QFrame#permRow {{ background: {t['surface_alpha']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
            f"QLabel#permRowTitle {{ font-size: 13px; font-weight: 600; color: {t['text']}; background: transparent; }}"
            f"QLabel#permRowDesc {{ font-size: 11px; color: {t['text2']}; background: transparent; }}"
            f"QLabel#permStatus {{ font-size: 11px; font-weight: 600; background: transparent; }}"
            f"QLabel#permNote {{ font-size: 10px; color: {t['text2']}; background: transparent; }}"
            f"QPushButton#permBtn {{ background: {t['accent_soft']}; color: {t['accent']}; border: 1px solid {t['accent_border']}; border-radius: 6px; padding: 4px 10px; font-size: 12px; font-weight: 500; }}"
            f"QPushButton#permBtn:hover {{ background: {rgba(t['accent'], 0.2)}; }}"
            f"QPushButton#permBtn:disabled {{ background: transparent; border-color: {t['border']}; color: {t['text3']}; }}"
            f"QPushButton#permGhost {{ background: transparent; color: {t['text']}; border: 1px solid {t['border']}; border-radius: 6px; padding: 4px 12px; font-size: 12px; }}"
            f"QPushButton#permGhost:hover {{ background: {t['hover']}; }}"
            f"QPushButton#permPrimary {{ background: {t['accent']}; color: {t['on_accent']}; border: none; border-radius: 6px; padding: 4px 14px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton#permPrimary:hover, QPushButton#permPrimary:pressed {{ background: {t['accent_hover']}; color: {t['on_accent']}; }}"
            f"QPushButton#permBtn:focus, QPushButton#permGhost:focus, QPushButton#permPrimary:focus {{ border: 2px solid {t['accent']}; }}"
        )
    return ""
