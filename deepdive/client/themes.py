"""Named, light/dark semantic palettes for DeepDive's macOS UI."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    key: str
    label: str
    surface_light: str
    surface_dark: str
    ink_light: str
    ink_dark: str
    border_light: str
    border_dark: str
    muted_light: str
    muted_dark: str
    accent_light: str
    accent_dark: str
    accent_hover_light: str
    accent_hover_dark: str

    @staticmethod
    def _hex(value: str) -> str:
        # Declarative literals may carry a trailing alpha byte; semantic QSS
        # colors deliberately use Qt's unambiguous #RRGGBB form.
        return str(value)[:7]

    def surface(self, light: bool) -> str:
        return self._hex(self.surface_light if light else self.surface_dark)

    def ink(self, light: bool) -> str:
        return self._hex(self.ink_light if light else self.ink_dark)

    def border(self, light: bool) -> str:
        return self._hex(self.border_light if light else self.border_dark)

    def muted(self, light: bool) -> str:
        return self._hex(self.muted_light if light else self.muted_dark)

    def accent(self, light: bool) -> str:
        return self._hex(self.accent_light if light else self.accent_dark)

    def accent_hover(self, light: bool) -> str:
        return self._hex(self.accent_hover_light if light else self.accent_hover_dark)


THEMES: dict[str, Palette] = {
    "graphite": Palette(
        "graphite", "石墨", "#f5f5f7ff", "#1c1c1eff", "#1d1d1fff", "#f5f5f7ff",
        "#282d3a33", "#ffffff2e", "#6e6e73ff", "#98989dff",
        "#007affff", "#0a84ffff", "#0062ccff", "#409cffff",
    ),
    "violet": Palette(
        "violet", "暮光紫", "#faf8ffff", "#1e1c2aff", "#1c1a26ff", "#f5f3ffff",
        "#281e4633", "#fff5ff2e", "#7a7190ff", "#a39ab8ff",
        "#7c5cffff", "#a690ffff", "#6546e6ff", "#c0b2ffff",
    ),
    "sage": Palette(
        "sage", "鼠尾草", "#f8fbf8ff", "#1d2521ff", "#1d2923ff", "#eef8f1ff",
        "#29413733", "#e7fff02e", "#6f8075ff", "#98aaa0ff",
        "#39775aff", "#77c49fff", "#2c654aff", "#a1ddbeff",
    ),
    "ocean": Palette(
        "ocean", "深海蓝", "#f7faffff", "#19232eff", "#172534ff", "#edf6ffff",
        "#163b5533", "#e0f5ff2e", "#667e92ff", "#8ea6baff",
        "#2476c9ff", "#65b5f6ff", "#185fa7ff", "#93cdfdff",
    ),
    "sand": Palette(
        "sand", "暖砂金", "#fdfaf4ff", "#29251eff", "#30291eff", "#fff7e8ff",
        "#59482c33", "#ffefd52e", "#8c7d68ff", "#b4a48dff",
        "#9b6b25ff", "#dfac5aff", "#81551bff", "#f0c77dff",
    ),
    "rose": Palette(
        "rose", "胭脂粉", "#fff9fbff", "#2b1e24ff", "#321f28ff", "#ffedf3ff",
        "#592b3c33", "#ffe5ef2e", "#8e6b77ff", "#bc939fff",
        "#b64c70ff", "#ee8cacff", "#9d3b5dff", "#f6b3c8ff",
    ),
}

THEME_ORDER = tuple(THEMES)
THEME_LABELS = {key: value.label for key, value in THEMES.items()}


def palette(name: str) -> Palette:
    return THEMES.get(str(name or "graphite").strip().lower(), THEMES["graphite"])
