# DeepDive Launch Kit

Ready-to-paste launch copy. Replace `v0.1.0` / links when publishing a newer release.

---

## Show HN

**Title**

> Show HN: DeepDive – Open-source macOS copilot that sees your screen and acts by voice

**Body**

Hi HN,

I built DeepDive, an open-source (MIT) macOS desktop copilot. You talk to it (or type), and it watches your screen, clicks, types, switches apps, and draws annotations/explanation cards on your display. You can interrupt or correct it mid-task by saying "stop" or "wrong, click the left one".

What makes it a bit different from other desktop agents:

- **Voice stays local.** Silero VAD + SenseVoice ASR + CAM++ speaker verification run on-device (CPU / sherpa-onnx). Raw audio never leaves the Mac; only transcripts, screenshots and accessibility summaries go to the model endpoint you configure.
- **Privacy gates before upload.** Uncertain / meeting speech, password managers, wallets and private-browsing windows are blocked locally before any screenshot, AX read or model request. This isn't a prompt-level filter — nothing is captured or sent.
- **Fail-closed confirmations.** Destructive or outbound actions require a native confirmation bound to the task, window, target and content fingerprint, with a TTL and one-time use. If owner voiceprint is unavailable, only button/text confirmation is allowed.
- **Verified actions.** Before control actions it grabs a fresh baseline frame; a read-only verifier sub-agent compares the relevant ROI afterwards and reports `completed_unverified` instead of claiming fake success.
- **No vendor lock-in.** Any OpenAI-compatible endpoint works; API keys are stored in macOS Keychain.
- **Native app, not a browser hack.** PySide6 + PyObjC, menu-bar Hub with charts, 6 themes, local SQLite episodic memory, ScreenCapture + Accessibility APIs.

Current state: Apple Silicon `.app` (ad-hoc signed, not notarized yet; Developer ID is next), macOS only, Python 3.10–3.13. The prebuilt DMG is on GitHub Releases.

I'd love feedback on two things: (1) whether the "uncertain speech never uploads" design holds up in real meetings, and (2) which streaming-video model/protocol would be the best fit for true continuous screen input (currently it uses fresh frames + a bounded screen-stream cache).

GitHub: https://github.com/pwxwmm/DeepDive
Demo: [INSERT 30s GIF/VIDEO LINK]
Release: https://github.com/pwxwmm/DeepDive/releases/latest

Happy to answer anything about the architecture, safety model, or packaging.

---

## X / Twitter thread

**1/**

Meet DeepDive 深潜 — an open-source (MIT) macOS desktop copilot that sees your screen and acts by voice.

Talk → it circles, clicks, types, switches apps.
Say "stop" or "wrong, click the left one" → it corrects instantly.

🎬 [INSERT 30s DEMO VIDEO]
⭐ https://github.com/pwxwmm/DeepDive

**2/**

Most desktop agents upload everything the moment they're listening.

DeepDive doesn't.

• Silero VAD + SenseVoice ASR + CAM++ voiceprint run on-device
• Raw audio never leaves your Mac
• Uncertain/meeting speech, password managers, wallets & private windows are blocked locally before any screenshot or model call

**3/**

It's built like a real agent runtime, not a prompt wrapper:

• chat / view / control / verify capability profiles
• ordered permission engine, default "ask"
• tool registry + redacted run events + checkpoints + awaited sub-agents
• verify sub-agent compares before/after ROI: `completed_unverified` instead of fake success

**4/**

Safety is fail-closed:

• high-risk actions need native confirmation bound to task/window/target/fingerprint + TTL
• one-time use, re-verified before execution
• voiceprint missing/disabled → button/text confirm only
• moving your mouse hands control back immediately

**5/**

Under the hood:

• native macOS: ScreenCapture, Accessibility API, Quartz CGEvent, PySide6 + PyObjC
• any OpenAI-compatible model endpoint; API key in macOS Keychain
• local SQLite episodic memory (per-item delete, no sensitive originals)
• 6 themes, menu-bar Hub, charts, Call bubble
• PyInstaller self-contained .app + GitHub Actions CI/release

**6/**

Open source (MIT), free to self-host:
https://github.com/pwxwmm/DeepDive

Current: Apple Silicon macOS, ad-hoc signed (notarization & streaming-video models next).

What should I build next: real-time streaming video screen input, Windows backend, or a Homebrew one-liner? Reply and I'll prioritize by votes 🙏

---

## Reddit (r/macapps / r/LocalLLaMA / r/selfhosted)

**Title**

> I open-sourced DeepDive: a macOS voice+vision copilot that watches your screen, clicks/types/annotates, and keeps raw audio on-device

**Body**

I've been building DeepDive, an MIT-licensed macOS desktop assistant. You hold a conversation (full-duplex voice or `⌥T` text bar) and it can see your screen via screenshots + Accessibility tree, then act: click, type, scroll, switch apps, and draw arrows/circles/callouts on screen.

Things I focused on:

- **Privacy**: local Silero VAD + SenseVoice ASR + CAM++ voiceprint lock. Uncertain speech/meetings/private windows are blocked *before* capture or upload. API keys in macOS Keychain.
- **Interruptible**: say "stop", "wrong, change to…", "then open…" mid-task; move the mouse to take over.
- **Safety**: sensitive actions pop a confirmation bound to context with TTL; fail-closed when voiceprint isn't available; verify sub-agent marks `completed_unverified` when it can't see a change.
- **Native & open**: any OpenAI-compatible endpoint, menu-bar Hub, 6 themes, local SQLite memory, self-contained `.app`, MIT.

Current limitations: Apple Silicon only, ad-hoc signed (right-click Open / xattr on first launch), macOS only. Roadmap: notarized builds, streaming-video model integration, Windows.

Repo + DMG: https://github.com/pwxwmm/DeepDive
Demo: [INSERT LINK]

Feedback very welcome — especially on privacy gates and what to build next.

---

## V2EX（分享创造）

**标题**

> 开源了一个 macOS 语音+视觉桌面副驾驶：张嘴就能让 AI 看屏、点击、圈画，还能随时打断

**正文**

做了个 macOS 桌面助手 DeepDive（MIT 开源）：

- 全双工语音 / `⌥T` 文字指令，边看屏边操作（点击、输入、切应用）
- `⌥D` 红笔圈选，`draw` 画箭头/圆圈/高亮/聚光灯，悬浮卡片讲解
- 随时打断纠正：说「停」急停，说「不对，改成…」下一步纠偏
- 端侧 Silero VAD + SenseVoice + CAM++ 声纹锁，原始音频不出本机；会议旁白/隐私窗口在截图和请求之前本地拦截，不上传
- 敏感操作弹原生确认，声纹不可用时 fail-closed 只允许按钮/文字确认
- 任意 OpenAI 兼容 endpoint，Key 存 macOS Keychain；本地 SQLite 记忆；6 套主题；菜单栏 Hub
- 自包含 .app 安装包（需要 Apple Silicon；目前 ad-hoc 签名，首次需右键打开）

GitHub（MIT，欢迎 Star / Issue / PR）：
https://github.com/pwxwmm/DeepDive

下一步想做：真正的流式视频模型接入 / 签名公证 / Windows 适配。欢迎拍砖。

---

## Product Hunt

- **Name:** DeepDive — Open-source macOS desktop copilot
- **Tagline:** Talk, it sees your screen and acts. Local voice, private by default.
- **Topics:** Artificial Intelligence, Developer Tools, Productivity, Privacy, Open Source
- **First comment:** paste Show HN body (shortened) + GIF + GitHub link.

---

## 发布检查清单

- [ ] `docs/assets/demo.gif` 已替换为真实 30 秒录屏，README Demo 段已取消注释
- [ ] GitHub Release `v0.1.0` 已发布（DMG + ZIP + SHA256SUMS）
- [ ] About 简介与 Topics 已配置
- [ ] Social Preview 已上传 `docs/assets/social-preview.png`
- [ ] 发布前再跑一遍 `deepdive-publish-guard` 检查（无 `.env`、无内部域名/路径、无真实 Key）
- [ ] 首发后 1 小时内回复所有评论；记录各渠道 Star / 下载数据
