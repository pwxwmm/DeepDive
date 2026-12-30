<p align="center">
  <a href="README.md"><b>English</b></a> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/assets/social-preview.png" alt="DeepDive — Open-source macOS desktop copilot" width="100%">
</p>

<h1 align="center">DeepDive 深潜</h1>

<p align="center">
  <strong>Open-source macOS desktop copilot — talk to it, it sees your screen and acts.</strong><br/>
  Fully local voice · Private by default · MIT licensed
</p>

<p align="center">
  <a href="https://github.com/pwxwmm/DeepDive/blob/master/LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-7c5cff"></a>
  <img alt="Platform: macOS arm64" src="https://img.shields.io/badge/platform-macOS%20arm64-7c5cff">
  <img alt="Privacy: local voice" src="https://img.shields.io/badge/voice-local%20on--device-7c5cff">
  <a href="https://github.com/pwxwmm/DeepDive/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/pwxwmm/DeepDive?color=7c5cff"></a>
</p>

**DeepDive** is a native macOS desktop copilot that you can talk to or type to. It continuously watches your screen, clicks, types, switches apps, and draws circles, arrows, callouts and explanation cards directly on your display — and you can interrupt, correct or take over at any moment.

Unlike cloud-only agents, **your raw audio never leaves your Mac**. On-device VAD + SenseVoice ASR + CAM++ voiceprint lock decide whether you are actually talking to it, and uncertain speech, meeting chatter and privacy windows are blocked locally *before* any screenshot, accessibility read or model request is made.

## Demo

<p align="center">
  <img src="docs/assets/demo.gif" alt="DeepDive UI preview: Hub, model settings, voice call bubble, and control bar" width="90%">
</p>

**In a 30-second session:** speak → DeepDive circles/clicks/types on your screen → say **“stop”** or **“wrong, change to…”** and it corrects immediately. Raw audio stays on-device; only you control which model endpoint receives screenshots and transcripts.

## Why DeepDive?

> Comparison reflects publicly documented behavior as of Dec 2026; third-party features change often — check current vendor docs before citing.
> “Not documented” means we could not verify a public claim, not that the capability is absent.

| Capability | DeepDive | ChatGPT Skydive | Typical closed cloud desktop agents |
|---|---|---|---|
| Open source | ✅ **MIT, full source** | ❌ | ❌ |
| Runs on macOS | ✅ native Apple Silicon `.app` | ⚠️ platform-dependent | ✅ varies |
| Model provider | ✅ any OpenAI-compatible endpoint | ❌ closed (GPT-6 series) | ⚠️ mostly vendor-hosted |
| Full-duplex voice, barge-in & live correction | ✅ say “stop” / “wrong, change to…” mid-task | ✅ | ⚠️ varies |
| On-device voice + owner voiceprint lock | ✅ Silero VAD + SenseVoice + CAM++ | Not documented | ⚠️ usually cloud ASR |
| Local pre-upload gating for uncertain / meeting speech | ✅ intercepted **before** screenshot / AX / model call | Not documented | ⚠️ vendor-dependent |
| Privacy-window protection (password managers, wallets, private browsing) | ✅ skipped before capture | Not documented | ⚠️ vendor-dependent |
| Sensitive-action confirmation | ✅ local policy + fail-closed; voiceprint missing ⇒ button/text only | ✅ | ⚠️ varies |
| Screen annotation while acting | ✅ red pen, arrows, shapes, spotlight, explanation cards | ⚠️ varies | ⚠️ varies |
| Local episodic memory + usage stats | ✅ SQLite, per-item delete, local telemetry only | Not documented | ⚠️ varies |
| Customization | ✅ 6 themes, Hub charts, Call bubble, menu-bar app, configurable hotkeys | ⚠️ limited | ⚠️ varies |

**What is objectively different in DeepDive:** MIT source, local audio pipeline + voiceprint lock, locally enforced pre-upload privacy gates, fail-closed confirmations, open OpenAI-compatible endpoints, and self-contained macOS packaging. Everything else above is intentionally marked conservatively.

## Install

**Prebuilt app (recommended):** download the latest DMG from [Releases](https://github.com/pwxwmm/DeepDive/releases/latest).

```bash
# Apple Silicon (arm64) macOS
# Or with Homebrew:
brew install --cask pwxwmm/tap/deepdive
```

> **Note:** current builds are ad-hoc signed (not notarized yet). On first launch, right-click `DeepDive.app` → **Open**, or run:
> ```bash
> xattr -dr com.apple.quarantine /Applications/DeepDive.app
> ```
> The prebuilt release is **Apple Silicon (arm64) only**. Intel support is tracked in the roadmap.

1. Open **DeepDive**. The first launch shows a 3-step onboarding card and opens **Settings → Model** only when a provider is missing. Configure `API base`, `model`, `API key` (Keychain; metadata in `~/.deepdive/model.json`).
2. Stay in the privacy-safe default **Chat** mode (no Screen Recording or Accessibility permission needed). Choose **View** or **Control** in the Hub only when you need it — permissions are requested **just-in-time** with a guide and System Settings deep links. For voice, microphone is requested when you first press `⌥S`.
3. Press `⌥S` to wake and try a safe sample: `⌥D` draw a circle → say/type *“讲解这个按钮”*. For desktop actions, choose **Control** (or say *“切换到操作模式”*, or approve a blocked Chat request once with *“允许本次操作”* / the Hub timeline button), then try: *“Open Calculator and compute 12 × 34.”*

**From source:** see [Build from source](#build-from-source) below.

**Shortcuts:** `⌥S` wake/sleep · `⌥T` text command bar · `⌥D` red-pen screen selection · `Esc` clear/stop · double-`Esc` end session.  
**Modes:** Chat (no screen) / View (read-only vision) / Control (explicit actions) — switch in Hub or say “切换到操作模式”; desktop commands in Chat are blocked locally with guidance.

## Build from source


Requirements: macOS, Python 3.10–3.13.

```bash
cd deepdive
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# Edit .env with your endpoint/key, or configure them in the app Settings UI.
.venv/bin/python scripts/download_models.py   # VAD / SenseVoice / CAM++ (~268MB)
./scripts/start.sh                            # local CPU gateway + macOS client
```

## Highlights

- **Agent Runtime** (`deepdive/agent/`): `chat / view / control / verify` capability profiles, ordered last-match permission engine (default `ask`), tool registry, redacted run events, checkpoint context compaction, awaited background sub-agents, and a read-only verification sub-agent.
- **Visible task timeline & recovery**: Hub shows sanitized runtime progress (task started → confirmation needed → permission decision → tool call → verification sub-agent → verified/unverified outcome) without exposing instruction text or screenshots. A blocked Chat-mode desktop request shows a one-click **Allow once** action (also via “允许本次操作 / 允许本次看屏”) that never changes the saved privacy mode. Unverified/error runs expose **Retry last task** and **Copy error** (redacted).
- **Persistent sanitized sessions**: run events are persisted to local SQLite (`~/.deepdive/agent_sessions.db`, allowlisted fields only); crash-interrupted runs are recovered as `crashed_incomplete` and shown in the timeline. Privacy wipe clears persisted sessions too.
- **See & act on macOS**: fresh screenshot + Accessibility tree, 10-step closed-loop tasks, native clicks/typing/shortcuts/scroll/drag/app switching; a bounded continuous screen stream cache keeps observations fresh between steps.
- **Interrupt & correct**: full-duplex voice session; say “stop” to abort, “wrong, click the left one” to steer, “then open TextEdit” to queue the next task; move the mouse to take over instantly.
- **Draw & explain**: `draw` supports arrows, double-arrows, lines, circles, ellipses, rects, triangles, diamonds, stars, checks, crosses, badges, spotlight, polylines, freehand, text and highlights; callout cards support custom colors.
- **Safety first**: high-risk actions require native confirmation bound to task/window/target/fingerprint/TTL, one-time use and re-verified before execution; missing/disabled voiceprint is **fail-closed** (button/text only); terminal-state runs cannot be re-authorized.
- **Verification**: fresh local baseline frame before control actions, ROI-level before/after comparison by the `verify` sub-agent, `completed_unverified` instead of claiming fake success.
- **Memory**: local SQLite episodic memory with time/keyword recall, per-item deletion, optional local thumbnails (off by default, never saved for sensitive tasks), and usage dashboard with charts.
- **Themes**: Graphite / Twilight Purple / Sage / Deep Ocean / Warm Sand / Rouge, plus auto light/dark.
- **Packaging**: PyInstaller frozen `.app` with bundled Python, PySide6, PyObjC, sherpa-onnx, PortAudio and edge models; GitHub Actions CI and signed/notarized release pipeline.

## Privacy & security

- Raw audio stays on-device. Only transcripts, screenshots and AX summaries are sent to the model endpoint **you configure**.
- `uncertain` / not-addressed speech, meetings/calls, password managers, wallets and private-browsing windows are blocked locally **before** capture or upload.
- AX secure text fields are skipped; normal input values are never sent back as titles.
- API keys live in macOS Keychain; `.env` and `~/.deepdive/` are git-ignored / outside the repo.
- Telemetry is local-only (`metrics.jsonl`, timings/sizes/outcomes, never instruction text or screenshots). Settings → Status includes a two-step **Clear all local data** action that wipes memory, thumbnails, telemetry, persisted sanitized sessions and voiceprint while keeping model credentials/config.
- Settings → General includes an **Extra private apps** list (comma-separated app names, persisted in prefs) that is dynamically blocked from screenshots/AX in addition to built-in password managers, wallets and private-browsing windows.
- Edge model downloads are pinned to SHA-256 checksums; GitHub Actions are pinned to full commit SHAs.

## Roadmap

- [ ] True real-time streaming video model protocol (see roadmap discussion in Chinese section)
- [ ] Windows backend verification (experimental backend exists, untested on real Windows)
- [ ] Developer ID notarized releases, Sparkle auto-updates, Intel/universal build
- [x] Agent Runtime, Keychain model credentials, themes, Hub charts, local memory thumbnails, PyInstaller release pipeline

For full configuration, architecture, testing and packaging details, see the [Chinese README](README.zh-CN.md) as well.
