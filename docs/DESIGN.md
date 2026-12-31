# DeepDive macOS SwiftUI-style Design System

## Design plan

- **Archetype**: menu bar extra + compact Hub popover + separate Settings window + transient Call/Dock/permission surfaces.
- **Information architecture**: one live session across Hub, Dock, Call and overlays; Hub tabs are Actions / Memory / Settings; Settings has three toolbar tabs (模型 / 通用 / 状态).
- **Command map**: `⌥S` wake/sleep, `⌥T` quick text, `⌥D` red-pen view, `⌘,` Settings, `Esc` stop/clear, `double-Esc` end session; every frequent action is also visible in Hub.
- **Empty states**: Hub timeline says “尚无任务活动”; memory list says “暂无记忆 · 完成的任务会显示在这里”; no fake charts or disabled controls pretending to work.
- **Feeling**: calm, native, trustworthy, fast.

## Reference skills consulted

| Repository | Stars at review | Why it is relevant |
|---|---:|---|
| [daveebbelaar/bama](https://github.com/daveebbelaar/bama) — `skills/design/mac-design` | 2,378 | Largest directly relevant macOS/SwiftUI agent skill: Apple's eight principles, Settings-as-toolbar-tabs, grouped Form, calm initial focus, 4pt grid, semantic text/colour rules, Reduce Motion/Transparency. |
| [github/awesome-copilot](https://github.com/github/awesome-copilot) — `skills/macos-golden-gate-design` | 42,574 (whole repo) | macOS 27 Golden Gate design contract: avoid box-in-box cards, restrained material on chrome/transient surfaces only, flat lists/forms, clear pane boundaries. |
| [ceorkm/macos-design-skill](https://github.com/ceorkm/macos-design-skill) | 185 | Native macOS layout/typography/vibrancy token system. |
| [Fanch-hui/Apple-design](https://github.com/Fanch-hui/Apple-design) — `macos-design` | 12 | Detailed Chinese macOS design handbook with explicit typography/layout values and verification checklist. |
| [al1h3n/apple-skills](https://github.com/al1h3n/apple-skills) | 5 | Apple HIG / Liquid Glass material rules. |
| [time-attack/ada-swiftui-design](https://github.com/time-attack/ada-swiftui-design) | 3 | Apple Design Award-oriented product craft checklist. |

These are references, not copied code. DeepDive keeps its Python + PySide6 stack and applies the same visual/interaction language through semantic tokens.

## Implemented language

Implemented in `deepdive/client/apple_style.py` as semantic QSS overrides layered after the legacy styles:

- **Semantic palette**: window `#f5f5f7/#1c1c1e`, grouped surface `#ffffff/#2c2c2e`, inset fill `#f2f2f7/#3a3a3c`, label hierarchy `#1d1d1f/#f5f5f7` and secondary `#6e6e73/#a1a1a6`, separate dark-mode palette.
- **Graphite theme** now uses the macOS system blue accent (`#007aff` light / `#0a84ff` dark) for a true Apple-default appearance; other accent themes remain available.
- **No decorative gradients**: Hub, Call, Dock and Permission surfaces use neutral translucent materials; content cards stay calm.
- **SwiftUI Settings layout**: narrower 820pt grouped form, toolbar tabs that follow window title (模型/通用/状态), content-fitting heights, 13pt body, 11–12pt secondary, minimum 10pt metadata, 6pt control radius / 10pt grouped-form radius.
- **Calm windows**: Settings and Hub clear initial focus so no control opens with a focus ring; Tab/click introduces focus. Focus rings stay visible and use the accent colour.
- **Controls**: 28–34pt height target, action labels explicit, destructive action red with two-step confirmation, no spinners for optimistic settings.
- **Numeric fields**: Qt's dated double-triangle `QSpinBox` arrows are replaced by `_NumberField`: rounded semantic surface + clean value + dedicated `− / +` step buttons, accent focus border, disabled boundary states and accessible names; keyboard/wheel editing and existing valueChanged API preserved.
- **Detail audit fixes**: Hub combo boxes use custom chevron assets (no native square arrow button); scroll areas use thin rounded overlay-style scrollbars with arrow line buttons suppressed; switches use the selected accent colour for ON state; empty memory state is centered; Call re-applies current theme on show; TextInput uses neutral material with accent focus ring; About page API Base strips `/chat/completions` and does not wrap; permission copy and system semantic status colours updated.
- **Reviewed snapshots**: light/dark ControlCenter (model/general/status), Hub (actions/memory/settings), Call, Dock, PermissionGuide and TextInput were rendered offscreen and inspected for arrow/widget/colour regressions.
- **Menu bar Hub**: neutral material popover, segmented tabs, grouped section cards, solid accent primary call button; no iOS-sized 17–22pt body text.
- **Call/Dock/Permission**: same neutral material system, system red hangup/stop, accent send button, 10pt minimum text.
- **Overlay paint layer (SwiftUI tokens)**: the on-screen self-drawn layer now reads the same semantic tokens instead of hardcoded colours — status pill dot (system green / orange / red / gray, theme accent for *executing*), callout card (neutral surface `#ffffff/#2c2c2e`, accent ring + pointer), annotations, toasts, red-pen ink (system red), spotlight scrim, badges, hint pill, `StopButtonWindow`, `ConfirmBarWindow` (accent-filled confirm, neutral cancel) and `ControlBarWindow` (system red stop, orange paused, readable on-colour labels).
- **Self-drawn widgets**: `_ToggleSwitch`, `_TrendWidget`, `_WaveWidget`, `_ActionTile`, `_ValueRow`, `_ListRow` and `_SwitchRow` paint with the semantic palette (accent tracks, inset fills, neutral hover/pressed washes, system red for destructive rows); chart labels were raised to 10pt minimum.
- **Single style source**: legacy per-mode QSS blocks with violet gradients were removed from Call/Dock/Hub/Permission, Control Center and the legacy `SettingsWindow`; each surface now applies one `apple_style.qss(...)` bundle plus a few dynamic rules (chevron asset URL, hub combo item view). `qlineargradient` no longer appears anywhere in `overlay.py`.
- **SF Symbols**: Control Center's top-bar `↻`/`⚙` buttons use `NSImage.imageWithSystemSymbolName` (`arrow.clockwise`, `gearshape`) rendered to tinted QPixmaps with tooltip + accessible name; the text glyph remains the fallback when AppKit/SF Symbols are unavailable.
- **Long-text robustness**: `_fit_wrapped_text()` trims callout bodies (240pt cap) and toasts (screen-bounded cap) with an ellipsis instead of silently clipping, and the single-line status pill elides long status text (`Qt.ElideRight`) so it never runs off-screen.
- **Semantic colour parsing**: `_semantic()` understands both `#rrggbb` and `rgba(r,g,b,a)` tokens (alpha scaled, never silently opaque), so translucent tokens such as the ~40% spotlight scrim keep their intended strength.
- **macOS accessibility runtime**: `apple_style.set_accessibility(...)` caches macOS **Reduce Motion**, **Reduce Transparency** and **Increase Contrast**; `refresh_accessibility_settings()` reads them through `NSWorkspace` and `app.py` also observes `NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification` and `colorSchemeChanged`. Effects: Hub show/hide skips fade/slide under Reduce Motion; translucent overlay surfaces and chrome tokens become opaque under Reduce Transparency; labels, separators and hairlines strengthen under Increase Contrast.

## Verification

- Offscreen snapshots rendered for light and dark ControlCenter + Hub + Overlay (status pill, callout, annotation, toast, ink, ConfirmBar, StopButton, ControlBar) + Call/Dock/Permission/TextInput (`QT_QPA_PLATFORM=offscreen`) and inspected; graphite and violet accents checked.
- Automated tests cover semantic token generation, overlay paint layer and self-drawn widget pixel checks, absence of legacy gradients/violet literals, no gradient QSS in window stylesheets, status colours, SF Symbol icon buttons with accessible names, and the accessibility runtime (`tests/test_p53.py`, `tests/test_p54.py`, `tests/test_p55.py`).
- **State matrix**: 516 offscreen images rendered across 6 themes × light/dark × 6 states (running / confirm / muted / empty / error / long text) × Overlay, Hub, Control Center, ConfirmBar, ControlBar, Call, Dock, StopButton with automated pixel/geometry checks (0 issues). Long-text probes confirmed status/callout/toast now elide within bounds.
- **System text size (not supported, verified)**: Qt exposes no macOS text-size signal (only `fontSmoothingGamma` in `QStyleHints`); most labels use fixed px sizes from QSS/`_ui_font`, so bumping the application font to 22pt leaves Hub labels (10/11/15px) and window size unchanged. Only labels without an explicit size inherit the app font.
- **Native material / Liquid Glass (not used, verified)**: no `NSVisualEffectView` / `NSGlassEffectView` / `setMaterial` references exist; Hub/Call/Dock/Overlay are frameless `WA_TranslucentBackground` Qt windows with `rgba` token surfaces (`window_alpha` 0.96 / `surface_alpha` 0.86 / `control_alpha` 0.78), which become opaque under Reduce Transparency. This is a Qt approximation, not a native macOS material.
- The accessibility observer and SF Symbol rendering were exercised on macOS offscreen only; real-device visual/hover/VoiceOver, Reduce Motion/Transparency/Contrast toggling in System Settings and a signed run still require manual acceptance on a Mac.
