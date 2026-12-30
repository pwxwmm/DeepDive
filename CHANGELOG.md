# Changelog

## v0.1.0 — 2026-12-30

First public release of DeepDive (MIT).

### Highlights

- **macOS desktop copilot**: full-duplex voice + `⌥T` text bar; sees the screen via screenshots + Accessibility tree; performs native actions (click, type, shortcuts, scroll, drag, app switching).
- **Overlay collaboration**: `⌥D` red-pen screen selection, `draw` shapes (arrows, circles, ellipses, rects, triangles, diamonds, stars, checks, crosses, badges, spotlight, polylines, freehand, text, highlights), explanation cards with custom colors.
- **Interrupt & correct**: say “stop” to abort, “wrong, change to…” to steer, “then open…” to queue; move the mouse to take over instantly.
- **Agent Runtime** (`deepdive/agent/`): `chat / view / control / verify` profiles, ordered last-match permission engine (default `ask`), tool registry, redacted run events, checkpoint context compaction, awaited background sub-agents, read-only verification sub-agent.
- **Privacy by default**: on-device Silero VAD + SenseVoice ASR + CAM++ voiceprint lock; raw audio never leaves the Mac; uncertain/meeting speech and privacy windows (password managers, wallets, private browsing) are blocked locally before capture or model requests; AX secure fields skipped.
- **Safety**: fail-closed sensitive-action confirmation bound to task/window/target/fingerprint/TTL, one-time use; fresh baseline frame + ROI comparison; `completed_unverified` instead of fake success.
- **Model configuration**: any OpenAI-compatible endpoint; API keys stored in macOS Keychain; model discovery via `/models`.
- **UI**: menu-bar Hub with usage charts, Call bubble, Magpie-style settings window, 6 themes (Graphite, Twilight Purple, Sage, Deep Ocean, Warm Sand, Rouge), auto light/dark, first-run permission guide.
- **Memory**: local SQLite episodic memory, keyword/time recall, per-item deletion, optional local thumbnails (off by default), local-only telemetry.
- **Packaging**: PyInstaller self-contained `.app` (Python, PySide6, PyObjC, sherpa-onnx, PortAudio, edge models bundled), GitHub Actions CI and signing/notarization release pipeline.

### Install notes

- Prebuilt binaries are **Apple Silicon (arm64)** only and **ad-hoc signed** (not notarized). On first launch: right-click `DeepDive.app` → Open, or run `xattr -dr com.apple.quarantine /Applications/DeepDive.app`.
- Grant Screen Recording, Accessibility and Microphone permissions on first run.
- Configure your own model endpoint and API key in Hub → Settings.
- No API keys, `.env`, user data or models credentials are bundled.

### Known limitations

- macOS only (Windows backend experimental and untested on real Windows).
- True real-time streaming video model protocol not integrated yet (fresh frames + bounded continuous screen-stream cache).
- No Sparkle auto-update yet.

**Checksums:** see `SHA256SUMS.txt` in the release assets.
