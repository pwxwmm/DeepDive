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

> 🎬 **30-second demo**: speak → it circles/clicks/types → say “stop” or “wrong, change to…” and it corrects immediately.
>
> Drop a screen recording at `docs/assets/demo.gif` and uncomment the embed below to show it right here:
> `<!-- ![DeepDive 30s demo](docs/assets/demo.gif) -->`

## Why DeepDive?

| | ChatGPT Skydive | Closed-source desktop agents | **DeepDive** |
|---|---|---|---|
| Open source | ❌ | ❌ | ✅ **MIT, full source** |
| Native macOS app | ❌ | ✅ | ✅ Apple Silicon `.app` |
| Full-duplex voice, barge-in & live correction | ✅ | ⚠️ limited | ✅ say “stop” / “wrong, change to…” mid-task |
| On-device voice + owner voiceprint lock | ❌ | ❌ | ✅ Silero VAD + SenseVoice + CAM++ |
| Blocks uncertain / meeting speech locally before upload | ❌ | ❌ | ✅ intercepted **before** screenshot / AX / model call |
| Privacy-window protection | ⚠️ | ⚠️ | ✅ password managers, wallets, private browsing skipped |
| Sensitive-action confirmation | ✅ | ⚠️ | ✅ local policy + fail-closed; voiceprint missing ⇒ button/text only |
| Screen annotation while acting | ⚠️ | ⚠️ | ✅ red pen, arrows, shapes, spotlight, explanation cards |
| Local episodic memory + usage stats | ❌ | ⚠️ | ✅ SQLite, per-item delete, local telemetry only |
| Model provider | GPT-6 (closed) | mostly closed | ✅ any OpenAI-compatible endpoint |
| Themes / UX | — | — | ✅ 6 themes, Hub charts, Call bubble, menu-bar app |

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

1. Open **DeepDive** and grant **Screen Recording**, **Accessibility**, and **Microphone** when prompted.
2. Open the menu-bar icon → **DeepDive Hub** → **Settings** and configure your model provider (`API base`, `model`, `API key`). The API key is stored in **macOS Keychain**; endpoint/model metadata stays in `~/.deepdive/model.json`.
3. Press `⌥S` to wake, then try: *“Open Calculator and compute 12 × 34.”*

**From source:** see [快速开始](#快速开始) below (Python 3.10–3.13, `requirements.txt`, `scripts/download_models.py`).

**Shortcuts:** `⌥S` wake/sleep · `⌥T` text command bar · `⌥D` red-pen screen selection · `Esc` clear/stop · double-`Esc` end session.

## Highlights

- **Agent Runtime** (`deepdive/agent/`): `chat / view / control / verify` capability profiles, ordered last-match permission engine (default `ask`), tool registry, redacted run events, checkpoint context compaction, awaited background sub-agents, and a read-only verification sub-agent.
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
- Telemetry is local-only (`metrics.jsonl`, timings/sizes/outcomes, never instruction text or screenshots).

## Roadmap

- [ ] True real-time streaming video model protocol (see roadmap discussion in Chinese section)
- [ ] Windows backend verification (experimental backend exists, untested on real Windows)
- [ ] Developer ID notarized releases, Sparkle auto-updates, Intel/universal build
- [x] Agent Runtime, Keychain model credentials, themes, Hub charts, local memory thumbnails, PyInstaller release pipeline

See the full Chinese documentation below for configuration, architecture, testing and packaging details.

---

# 中文文档

# DeepDive（深潜）

> macOS 全双工语音 + 视觉桌面副驾驶，**直接对标 ChatGPT Skydive**。
> 张嘴或打字就能让 AI 实时看屏、点击、输入、切换应用，并在屏幕上圈画、标注、讲解；你可以随时打断、纠正、接管。

- **Deep**：DeepSeek-V4.1-Flash 作为多模态大脑（OpenAI 兼容接口，图片 + `json_schema` 结构化规划）
- **Dive**：深入你的桌面实时协作 —— 看屏、动手、圈画、讲解一体化

## 对标 ChatGPT Skydive

| 能力 | ChatGPT Skydive | DeepDive |
|---|---|---|
| 语音控制电脑 | ✅ | ✅ 端侧 VAD + SenseVoice 中英 ASR |
| 打字与语音混合使用 | ✅ | ✅ `⌥T` 呼出文字指令条，同一会话随时切换 |
| 实时看屏并操作 | ✅ | ✅ 每步新鲜截图 + macOS AX 控件树 + 多步状态账本；`对话 / 看屏 / 操作` 三种显式模式 |
| 句末前提前开始第一步 | ✅ | ✅ 仅在 `操作` 模式 + 已校准 `owner` 声纹 + 非会议/通话时，对明确的「打开已知应用」提前执行低风险首步；纠偏后撤销 |
| 执行中实时纠偏 / 打断 | ✅ | ✅ 喊「停」立即急停；说「不对/改成…」注入纠偏；说「然后…」入队接续 |
| 圈选讲解 / 标注应用 | ✅ | ✅ `⌥D` 红笔圈选 + 珊瑚圈 + 箭头 + 悬浮讲解卡片 |
| 在屏幕上绘制简单图形 | ✅ | ✅ 扩展 `draw`：箭头/双向箭头/线/圆/椭圆/矩形/三角形/菱形/星形/对勾/叉号/编号徽章/聚光/折线/自由线/文字/高亮 |
| 自定义卡片文字与背景颜色 | ✅ | ✅ 自然语言直接说（如「用红色背景白色文字的卡片」）或指定 `bg_color` / `fg_color` |
| 用户随时接管 | ✅ | ✅ 执行中移动鼠标立即交还控制权；屏幕「停止」按钮 / `Esc` |
| 敏感操作执行前确认 | ✅ | ✅ 删除、发消息、支付、系统设置等先弹卡片；本地策略+原生确认，声纹不可用时 fail-closed 仅允许按钮/文字确认 |
| 可打断语音对话 | ✅ | ✅ 通话气泡中持续收音、可打断朗读；自适应 3 区间声纹锁只听主人 |
| 随时开始/结束会话 | ✅ | ✅ `⌥S` 唤醒/休眠；双击 `Esc` 退出会话 |
| 屏幕文字回复（非语音反馈） | ✅ | ✅ 底部字幕 Toast + 讲解卡片；可选 macOS `say` 朗读 |
| 连续协作上下文 | ✅ | ✅ 15 秒连续对话窗口 + 本地情景记忆（「刚才那个 / 继续刚才的」）；可选本地缩略图与逐条删除 |
| 自定义鼠标速度 | ✅ | ✅ `DEEPDIVE_CURSOR_SPEED` 0.5 慢动作 / 1.0 正常 / 2.0 加速 |
| 模型 | GPT-6 系列 | DeepSeek-V4.1-Flash（任意 OpenAI 兼容 endpoint） |
| 平台 | macOS + Windows | macOS（Windows 适配暂时搁置） |
| 隐私 | 不保留音视频 | 原始音频完全留在本机；未明确呼叫/隐私窗口在本地拦截，不上传截图；仅转写文本、截图与 AX 摘要发送到你配置的模型 endpoint |

## 核心能力

### 1. 全双工对话与选择性执行
- **端侧音频链路（CPU）**：16kHz WASAPI/CoreAudio 采集 → Silero VAD v5（32ms 帧、280ms 停顿切句、流式半句）→ SenseVoice-Small int8（中英混说、过滤音乐/笑声/咳嗽）→ CAM++ 自适应声纹锁。
- **四层过滤**：
  - L0 声纹（主人 `≥0.48` / 模糊 `0.30–0.48` / 他人 `<0.30` 本地直接拦截；前 2 条真实指令自动校准）
  - L1 声压 + 声学事件（BGM / Laughter / Cough / Applause 过滤）
  - L2 快滤（寒暄/语气词忽略；15 秒连续对话窗口、指令关键词直通；会议/通话场景标记 `uncertain`）
  - L3 DeepSeek 多模态上下文判断 `addressed`
- **执行中可随时插话**：
  - 「停 / 停止 / 取消 / stop」→ 立即急停并释放所有按键
  - 「不对 / 改成… / 换一个 / 点错了」→ `live_steering`，当前步骤立刻中断并在下一步修正
  - 「然后打开… / 顺便…」→ 当前任务结束后排队执行
- **声音与文字同权**：`⌥T` 打开文字输入条，Enter 发送；↑/↓ 可回溯最近 50 条文字指令（未发送草稿会保留）；和语音共享同一任务队列与打断规则。
- **语音通话模式（Call 气泡）**：Hub「操作」页点击「语音通话 · 和 DeepDive 对话」弹出紧凑通话卡片（头像、计时、字幕、静音/挂断、文字输入）。日常闲聊默认走 `/api/chat` 纯文本快速路径（不截屏、不读 AX），明确的桌面操作指令仍走看屏 Agent；通话中朗读回复时保持可打断（声纹已校准时按主人声纹判定，否则用回声能量门限），说话即可打断 `say` 继续对话；`Esc` 打断当前回复，双击 `Esc` 或「挂断」结束通话。调试可用 `DEEPDIVE_SHOW_CALL=1` 启动即进入通话。
- **实时字幕反馈**：说话过程中状态胶囊显示流式半句（`正在听：…`），模型回复 `speak` 时底部弹出字幕 Toast，不用等语音播报。
- **句末前提前首步**：仅在显式 `操作 (control)` 模式、**已校准 `owner` 声纹**、非会议/通话应用且非语音通话中，连续两个半句都给出明确「打开 已知应用」时，直接提前打开该应用（低风险、可逆，不经过模型）；`对话 / 看屏` 模式、声纹 disabled 或会议场景一律禁止。若最终识别到「不对 / 换成… / 其他应用」或停止/清除，立即把前台恢复为之前的应用并记录撤销；确认后把 `early_opened` 提示交给规划模型，避免重复打开。该提前动作只限 `open_app` 白名单别名，不执行任何其他操作。

### 2. 看屏与原生执行（macOS）
- **视觉输入**：`screencapture` 获取所选显示器画面，自动合成红笔圈选；JPEG 控制体积。任务期间后台有界连续屏幕流（`ScreenStream`，约每 0.55s 一帧，只保留最新帧与少量变化帧）持续观察，每步优先复用新鲜缓存帧，带红笔或过旧时直接重取帧。支持 `DEEPDIVE_DISPLAY_INDEX` 选择显示器（含负原点坐标换算）。
- **辅助功能树**：通过 macOS Accessibility API 提取前台窗口可交互控件（按钮/输入框/链接/菜单项等）及归一化 `0..1000` 坐标，与截图一起交给模型。
- **原生动作执行**：Quartz CGEvent / AppKit —— 点击、双击、右键、粘贴输入、快捷键、滚动、拖拽、长按、相对移动、切换/打开应用（Calculator、TextEdit、Safari、Chrome、Terminal、System Settings、Finder、Notes、Mail、WeChat、VS Code、URL 等）。
- **多步状态账本与任务终态**：`plan / completed / next_step / progress / done`，最多 10 步闭环；重复动作卡死检测 `STUCK_WARNING`。任务终态区分 `completed / completed_unverified / action_failed / verification_failed / permission_denied / stale_observation / rejected_invalid / cancelled / max_steps / model_error / not_addressed_local / clarified / no_actions` 等。控制动作执行前重抓**新鲜本地基准帧**，由只读 `verify` 子 Agent 仅在动作相关 ROI 内比较执行前后变化；无可见变化或没有基准时标记 `completed_unverified`，不播报虚假完成，动作失败/未验证/取消均不会写成成功记忆。
- **执行前观察复核**：模型规划期间若前台窗口或目标 AX 控件发生变化，旧坐标不会执行，而是重新观察并重规划（连续 3 次界面剧变会暂停自动操作并提示）。应用打开/窗口切换后采用自适应等待（探测目标应用出现/新窗口/超时），并做本地结果验证；目标应用未出现则判定 `verification_failed` 并停止。
- **模型适配缓存与错误分类**：按 endpoint + 模型缓存已验证的结构化输出参数组合（`json_schema` / `json_object`），兼容端点不会每步重试三次；认证失败、网络超时、坏 JSON、上游 5xx 不再跨参数重复上传截图。
- **本地遥测**：每步记录截图 / AX / 规划 / 网关返回 / 执行 / 等待耗时、帧大小与结果统计（不记录指令正文、截图或音频），任务级汇总请求数与上传字节，可用 `scripts/metrics_report.py` 汇总 p50/p95 与每任务请求/流量。
- **请求可取消**：停止/纠偏/休眠会通过 asyncio task 取消正在等待的网关 HTTP 请求，不再让旧请求线程空挂到超时；连续屏幕流同样受隐私窗口门控，切到隐私窗口时立即清空缓存并停止采样。
- **跨线程 UI 安全**：后台线程不直接 emit PySide 信号，统一经 `OverlayBridge` 队列 + `postEvent` 在主线程派发，避免 PySide6 跨线程信号/GC 竞态导致退出或运行中段错误；另启用 `faulthandler` 记录线程栈便于排障。
- **讲解兜底**：用户要求「讲解/总结/解释/介绍」但模型输出空泛时，自动触发纯视觉补全，保证悬浮卡片输出 60–180 字真实干货。

### 3. 屏幕协作层（Overlay）
- **红笔圈选**：`⌥D` 进入圈选模式，按住鼠标拖动画红笔；截图会把红线合并发给模型，模型能直接理解你圈出的区域。
- **讲解卡片（callout）**：目标处珊瑚圈 + 弯曲箭头 + 毛玻璃多行卡片，支持自定义背景/文字颜色。
- **图形与标注**：`draw` 支持 `arrow / double_arrow / line / circle / ellipse / rect / triangle / diamond / star / check / cross / badge / spotlight / polyline / freehand / text / highlight`；`annotate` 打短标记。
- **状态胶囊**：右下角实时显示聆听中 / 思考中 / 执行中 / 纠正 / 休眠。
- **反馈生命周期**：任务结束后讲解卡片 / 图形 / 字幕保留至各自时效自动消失，不随任务结束被清空；`Esc` 或说/输入「清除」可立即清空全部标注。
- **屏幕停止按钮**：任务执行期间顶部出现「■ 停止 Esc」可点击按钮。
- **可移动控制条**：左下角悬浮控制条（可拖动）：`听/休` 切换麦克风、`文字` 输入条、`暂停`（下一步前暂停，点击继续）、`停止` 当前任务、`结束` 结束会话并休眠；`DEEPDIVE_SHOW_CONTROL_BAR=0` 可关闭。
- **隐私隐身**：所有悬浮窗口设置 `NSWindowSharingNone`，截图前还会瞬时隐藏，避免遮挡或污染模型视野。
- **隐私窗口保护**：默认跳过密码管理器/钱包（1Password、Bitwarden、钥匙串、Passwords/密码、Wallet 等）以及无痕/隐私浏览窗口，不做截屏、不读 AX、不向模型发送任何内容；可用 `DEEPDIVE_PRIVATE_APPS` 追加应用名。
- **AX 输入值不外传**：安全输入框（`AXSecureTextField`）完全跳过；普通输入框只发送标签/占位符，不把 AXValue（未发送草稿、收件人等）当标题发给模型，输入值只在本地参与确认指纹哈希。

### 4. 安全与用户优先
- **敏感操作确认**：除模型的 `sensitive` 标记外，客户端还会本地独立判断高风险动作（点击发送/删除类控件、回车提交、终端回车、提交/删除快捷键等）。客户端通过产品内 Agent Runtime 的权限引擎把模型建议转为 `allow / ask / deny`；`ask` 弹出说明卡片与「确认执行 / 取消」按钮，绑定任务版本、前台窗口、目标控件、AX 内容指纹与有效期，一次性使用，执行前重新复核。仅可信 `owner` 声纹或文字输入可语音/打字确认；声纹关闭、缺失或不可用时 fail-closed，必须点击原生确认按钮。等待确认期间普通任务队列冻结；停止、休眠、挂断、Esc、超时或取消都会终止对应 Agent run，终态 run 不可再授权。多步任务确认后自动继续剩余步骤。
- **用户接管**：任务执行期间检测到真实鼠标移动（自动排除程序自身合成的鼠标事件），立即停止代理动作并交还控制权。
- **一键停止**：`Esc` / 屏幕停止按钮 / 语音喊「停」。
- **双重退出**：连续按两次 `Esc` 进入休眠并清空当前任务。
- **执行中继续圈画**：任务进行中也可以按 `⌥D` 补充圈选，下一步规划会自动带上最新红笔标注。

### 5. 连续协作上下文与情景记忆
- **连续对话窗口**：15 秒内继续说话直接视为对 DeepDive 说；会议/通话中且非指令语句标记为 `addressee_hint=uncertain`，在本地直接忽略，**在截屏、AX 读取或模型请求之前拦截**，不会先上传截图再让模型判断。
- **情景记忆（SQLite）**：每个任务结束记录时间、前台应用/窗口、用户指令与结果摘要到 `~/.deepdive/memory.db`，下次请求自动附带最近 5 条记忆，支持「刚才那个窗口」「继续刚才的」等指代。敏感/高风险任务默认脱敏保存（不存原文，模型标记 sensitive 但无动作也脱敏）；未被叫到的旁白不进入历史。Hub 记忆页可查看结构列表并逐条删除；可选 `DEEPDIVE_MEMORY_THUMBNAILS=1` 保存本地小尺寸缩略图（默认关闭，敏感任务永不保存，删除/过期同步清理图片）。「查找记忆 计算器」「查找记忆 昨天」「搜索历史 最近3天 邮件」可按关键词 + 时间段回溯（受 `DEEPDIVE_MEMORY_DAYS` 限制）；「清除记忆 / 重置上下文」清空历史、通话历史、情景记忆与缩略图。
- **用量速览**：说/输入「用量」弹出今日本地遥测汇总（任务数、步骤数、模型请求数、估算上传流量、规划耗时 p50 与任务结果分布），不调用模型、不显示任何指令正文。
- **首次使用引导**：启动时在权限不完整时弹出分步授权引导（辅助功能 / 屏幕录制 / 麦克风及重启提示）；权限齐全后的首次启动显示一次欢迎快捷卡片（标记 `~/.deepdive/.onboarded`）。
- **语音与声纹保护**：语音流重采样采用相位保持的流式抗混叠重采样；声纹只在对模型确认「确实在叫你」的真实指令后更新，会议旁白、模糊区与助手自己的朗读不会用于校准（朗读时自动静音麦克风输入）。
- **连接复用**：网关与模型 endpoint 复用持久 HTTP 连接（keep-alive），减少每步 TLS 握手延迟。

## 快捷键

| 快捷键 | 作用 |
|---|---|
| `⌥D` (Option+D) | 切换红笔圈选模式（**不会自动开麦**；休眠时圈选后可用文字指令或先唤醒再语音提问） |
| `⌥T` (Option+T) | 打开文字指令输入条（Enter 发送 · Esc 取消） |
| `⌥S` (Option+S) | 切换唤醒 / 休眠（休眠时不打开麦克风） |
| `Esc` | 清除标注与卡片、停止当前任务、交还控制权 |
| `Esc` × 2（0.6 秒内） | 退出会话（进入休眠） |

快捷键可通过 `.env` 自定义：`DEEPDIVE_HOTKEY_PEN` / `DEEPDIVE_HOTKEY_SLEEP` / `DEEPDIVE_HOTKEY_TEXT`（如 `ctrl+shift+p`、`alt+f6`、`cmd+alt+t`；配置无效会提示并回退默认值）。执行多步任务时状态胶囊会显示模型返回的进度（如 `执行中… 1/3`）。

菜单栏 **鲸尾图标 → DeepDive Hub**（左键开/关；右键「打开 Hub / 设置 / 退出」）：Magpie 风格紧凑面板，支持深/浅与命名主题，实时同步状态、忙碌/暂停/圈选/静音/语音回复。顶部有显式「对话 · 不看屏 / 看屏 · 不操作 / 操作 · 看屏并执行」模式选择；提供一键听/休（⌥S）、圈选讲解（⌥D）、文字指令（⌥T）、语音通话、暂停/继续/停止/结束会话。「今日概览」展示今日任务/请求/上传与可切换图表（任务趋势 / 结果分布 / 规划 p50 延迟 / 上传流量）；「记忆」页显示统计、结构化记忆列表与逐条删除；「设置」页含语音朗读、外观、主题配色、模型配置、权限与设备、完整设置、自检、帮助与退出。

**设置窗口**（Hub「设置」或托盘 → 设置，`Cmd+,` 语义）：Magpie 风格顶栏三页（模型 / 通用 / 状态）。通用页可调整语音朗读回复、外观（跟随系统 / 浅色 / 深色）、**主题配色（石墨 / 暮光紫 / 鼠尾草 / 深海蓝 / 暖砂金 / 胭脂粉）**、**交互模式（对话 / 看屏 / 操作）**、情景记忆、本地截图缩略图（默认关闭）、登录时自动启动、鼠标速度、点击滑行动画与悬停、连续屏幕流及间隔、截图宽度、JPEG 质量、状态胶囊与控制条显示。模型页支持服务行摘要、API Base/模型可编辑下拉、API Key 显示/隐藏、自动/手动从供应商 `/models` 获取模型列表、连接状态提示；生产保存优先使用 **macOS Keychain**，`model.json` 仅存非敏感 endpoint/model 元数据（旧明文 Key 配置会在启动/保存时迁移，Keychain 失败绝不静默降级写明文）。设置修改即时生效并持久化到 `~/.deepdive/prefs.json`；优先级 **进程环境变量 > 面板偏好 > `.env` > 默认值**。

### 语音 / 文字快捷命令

| 说或输入 | 作用 |
|---|---|
| 「休眠 / 睡眠 / 关闭麦克风 / 静音 / 暂停聆听」 | 进入休眠并结束当前任务/待确认 |
| 「唤醒 / 打开麦克风 / 开始聆听」 | 从休眠恢复监听 |
| 「清除 / 清空卡片 / 清除标注」 | 清空屏幕标注、卡片与红笔 |
| 「查看记忆 / 最近做了什么」 | 弹出近期任务记忆卡片 |
| 「查找记忆 计算器」「搜索记忆 昨天」「搜索历史 最近3天 邮件」 | 按关键词 / 时间段深度回溯保留期内的情景记忆卡片（不调用模型） |
| 「清除记忆 / 重置上下文 / 清除历史」 | 清空情景记忆、对话历史与上下文指针 |
| 「用量 / 查看用量 / 今天用了多少」 | 显示今日任务数、模型请求数、估算上传流量与规划 p50 |
| 「设置面板 / 打开设置面板 / 显示设置」 | 打开图形化设置面板（不会误触系统设置应用） |
| 「重置声纹 / 清除声纹 / 重新校准声纹」 | 删除本地声纹档案，之后两条真实指令重新校准 |
| 「开启语音回复 / 关闭语音回复 / 开启朗读 / 关闭朗读」 | 运行时切换是否用 `say` 朗读回复（也可在托盘菜单勾选） |
| 「诊断 / 自检 / 系统状态」 | 弹出本地自检卡片（版本、网关/模型、辅助功能、屏幕录制、端侧语音与声纹、会话/确认状态），不调用模型 |
| 「帮助 / help / 使用说明」 | 弹出使用帮助卡片（当前快捷键、常用命令、安全提示），不调用模型 |

## 架构

```text
┌────────────────────────── macOS 客户端（CPU only，0 显存）──────────────────────────┐
│  🎙 16kHz 麦克风 → Silero VAD v5 → SenseVoice-Small int8（中英 ASR / AED / SER）        │
│                        ↘ CAM++ 3 区间自适应声纹锁（只听主人）                          │
│  ⌨ ⌥T 文字输入条（与语音共用同一任务队列）                                              │
│  🖥 screencapture → 合成红笔圈选 → JPEG（每步新鲜帧）                                   │
│  ♿ Accessibility（AX）控件树 → 归一化 0..1000 坐标                                    │
│  🎨 PySide6 透明悬浮层：红笔 / draw 图形 / 珊瑚圈 + 箭头 + Callout / 状态胶囊 / 停止按钮 │
│  🖱 Quartz CGEvent + AppKit：点击 / 输入 / 快捷键 / 滚动 / 拖拽 / 开关应用               │
│  🧠 调度：声纹过滤 · 喊停 barge-in · 实时纠偏 · 任务排队 · 鼠标接管 · 敏感确认            │
│  🤖 deepdive/agent 原生 Agent Runtime：Profile · 权限引擎 · 工具注册 · 事件/检查点 · 验证子 Agent │
└────────────────────────────────────┬────────────────────────────────────────────────┘
                                     │ HTTP POST /api/plan（JSON + JPEG）
                         ┌───────────▼────────────┐
                         │ DeepDive Gateway :8151 │  0 GPU · FastAPI
                         │ json_schema 约束 · 重试 · │
                         │ 颜色/讲解兜底 · 健康检查  │
                         └───────────┬────────────┘
                                     │ OpenAI-compatible API
                         ┌───────────▼────────────┐
                         │ DeepSeek-V4.1-Flash    │  图片 + JSON Schema + 流式
                         └────────────────────────┘
```

原始音频**不出本机**；只有转写文本、窗口/AX 摘要和截图帧会发送给你配置的模型 endpoint。

### 内建 Agent Runtime（参考 OpenCode 2.7 语义）

产品内核新增 `deepdive/agent/`：`chat / view / control / verify` 四类能力档案、有序最后匹配权限引擎（默认 `ask`）、工具注册表、脱敏运行事件、检查点上下文压缩、等待完成的后台子 Agent 委派，以及独立的本地观察验证子 Agent。现有桌面动作通过 `desktop.execute_batch` / `overlay.render` 工具执行，模型不再直接调用执行器。详见 [docs/AGENT_RUNTIME.md](docs/AGENT_RUNTIME.md)；当前仍保留现有结构化 JSON 规划协议兼容，原生流式 tool calling 与 SessionLog 持久化属于后续阶段。

## 快速开始

环境要求：macOS（Apple Silicon / Intel），Python 3.10–3.13。

```bash
cd deepdive
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# 编辑 .env，填入你的模型 endpoint 和 key：
#   DEEPDIVE_API_BASE=https://your-endpoint/v1
#   DEEPDIVE_API_KEY=sk-...
#   DEEPDIVE_MODEL=deepseek-v4.1-flash
.venv/bin/python scripts/download_models.py   # 下载 VAD / SenseVoice / CAM++ (~268MB，支持断点续传)
./scripts/start.sh                           # 启动本地 CPU 网关 + macOS 客户端
```

### 系统权限（首次运行必须授予）

「系统设置 → 隐私与安全性」中给运行 DeepDive 的应用授予（双击 `/Applications/DeepDive.app` 时列表里显示为 **DeepDive**；用 `./scripts/start.sh` 从终端启动时可能归属终端 / Python）：

1. **屏幕录制**：否则无法截屏（会弹出提示卡片）
2. **辅助功能（Accessibility）**：AX 控件树、全局快捷键、鼠标键盘控制、鼠标接管检测
3. **麦克风**：端侧语音输入

授权后请重启终端再运行 `./scripts/start.sh`。同一数据目录只允许一个 DeepDive 客户端实例运行（文件锁 `~/.deepdive/client.lock`）；`.env` 中的数值配置非法时会自动回退默认值并夹紧到安全范围，不会导致启动崩溃。DeepDive 启动时会自动检查权限与网关状态，缺少权限或模型配置会直接弹出提示卡片引导；截屏前还会做系统权限预检，缺少屏幕录制权限时直接报错而不是发送黑屏/壁纸画面。休眠（`⌥S` 或语音「休眠」）会自动停止当前任务并清空队列；声纹首次自动校准完成时会弹出「主人声纹已自动校准」提示。

### 使用示例

- **语音讲解**：按 `⌥D` 圈住一个按钮，说「讲解一下我圈出来的这个按钮」
- **定制卡片**：说「用红色背景白色文字的卡片给我讲解这个界面」
- **教学软件**：说「教我怎么用这个界面，画个箭头指向主按钮并标注」
- **多步任务**：说「打开计算器，然后帮我算 128 乘 37」
- **执行中纠偏**：说「不对，点左边那个」；说「停」立即急停；说「然后打开文本编辑」排队
- **文字与语音混用**：按 `⌥T` 输入「打开系统设置」，回车发送
- **用户接管**：任务执行中直接移动鼠标，或点击顶部「■ 停止 Esc」
- **敏感操作**：涉及删除/发送消息/支付/修改安全设置时，先弹卡片，说「确认」才执行

## 配置项（`.env`）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DEEPDIVE_API_BASE` | 空（必填） | OpenAI 兼容 base URL，通常以 `/v1` 结尾 |
| `DEEPDIVE_API_KEY` | 空 | Bearer token，仅网关读取，不要提交到 Git |
| `DEEPDIVE_MODEL` | `deepseek-v4-flash` | 模型名，如 `deepseek-v4.1-flash` |
| `DEEPDIVE_GATEWAY_HOST` | `127.0.0.1` | 本地网关监听地址 |
| `DEEPDIVE_GATEWAY_PORT` | `8151` | 本地网关端口 |
| `DEEPDIVE_GATEWAY_URL` | `http://127.0.0.1:8151` | 客户端连接的网关地址 |
| `DEEPDIVE_GATEWAY_TOKEN` | 空 | 可选，客户端与网关共享密钥 |
| `DEEPDIVE_START_AWAKE` | `0` | 隐私安全默认：启动休眠；设为 `1` 才启动即监听 |
| `DEEPDIVE_INTERACTION_MODE` | `chat` | 能力边界：`chat` 对话不看屏 / `view` 看屏不操作 / `control` 操作看屏并执行（可在 Hub/设置临时切换；`⌥D` 圈选可为当前任务一次性授权只读看屏） |
| `DEEPDIVE_VOICE_REPLY` | `0` | 1 = 用 `say` 朗读回复（注意回声） |
| `DEEPDIVE_TTS_VOICE` | 系统默认 | `say -v` 音色，如 `Tingting` / `Eddy (中文（中国大陆）)` |
| `DEEPDIVE_VOICEPRINT` | `1` | 声纹锁开关；首次 2 条真实指令自动校准 |
| `DEEPDIVE_JPEG_QUALITY` | `72` | 截图 JPEG 质量 |
| `DEEPDIVE_IMAGE_MAX_WIDTH` | `1920` | 发给模型的截图最大宽度（800–2560；降低可加速并减少图像 token） |
| `DEEPDIVE_SHOW_STATUS` | `1` | 是否显示右下角状态胶囊 |
| `DEEPDIVE_SHOW_CONTROL_BAR` | `1` | 是否显示可移动会话控制条 |
| `DEEPDIVE_APPEARANCE` | `auto` | 外观：`auto` 跟随 macOS 系统深浅色，也可 `light` / `dark` |
| `DEEPDIVE_THEME` | `violet` | 命名配色：`graphite / violet / sage / ocean / sand / rose` |
| `DEEPDIVE_DISPLAY_INDEX` | `0` | 目标显示器索引（0 = 主屏/菜单栏屏） |
| `DEEPDIVE_STREAM_ENABLED` | `1` | 任务期间启用有界连续屏幕流缓存 |
| `DEEPDIVE_STREAM_INTERVAL_MS` | `550` | 屏幕流采样间隔（200–5000ms） |
| `DEEPDIVE_STREAM_MAX_AGE_MS` | `700` | 缓存帧最大可复用时长（100–3000ms） |
| `DEEPDIVE_CURSOR_SPEED` | `1.0` | 鼠标移动/手势速度倍率（0.25–4.0；影响点击滑行、拖拽与相对移动） |
| `DEEPDIVE_CLICK_ANIMATE` | `1` | 1 = 点击前光标短距离滑行到目标；0 = 直接跳转 |
| `DEEPDIVE_CLICK_HOVER_MS` | `20` | 光标到达点击目标后的悬停稳定时间（ms） |
| `DEEPDIVE_MAX_STEPS` | `10` | 单任务最大规划步数 |
| `DEEPDIVE_CONFIRM_TTL` | `30` | 敏感操作确认有效期（秒），超时自动作废 |
| `DEEPDIVE_METRICS` | `1` | 本地遥测开关（仅耗时/大小/结果，无正文）；文件 `~/.deepdive/metrics.jsonl` |
| `DEEPDIVE_METRICS_MAX_MB` | `5` | 遥测文件超过大小后轮转为 `.1` 并重新开始 |
| `DEEPDIVE_MEMORY_ENABLED` | `1` | 情景记忆开关 |
| `DEEPDIVE_MEMORY_THUMBNAILS` | `0` | 可选本地记忆缩略图；默认关闭，敏感任务永不保存，删除/过期同步清理 |
| `DEEPDIVE_MEMORY_DAYS` | `7` | 情景记忆保留天数（写入时自动清理过期记录与缩略图） |
| `DEEPDIVE_PRIVATE_APPS` | 空 | 额外隐私应用名（逗号分隔），命中时不截屏/不读 AX |
| `DEEPDIVE_HOTKEY_PEN` | `alt+d` | 圈选模式快捷键（如 `ctrl+shift+p`） |
| `DEEPDIVE_HOTKEY_SLEEP` | `alt+s` | 唤醒/休眠快捷键 |
| `DEEPDIVE_HOTKEY_TEXT` | `alt+t` | 文字输入条快捷键 |
| `DEEPDIVE_DATA_DIR` | `~/.deepdive` | 记忆数据库、声纹档案、遥测与模型能力缓存目录 |
| `DEEPDIVE_MODELS_DIR` | `./models` | 端侧 ONNX 模型目录 |
| `DEEPDIVE_HF_MIRROR` | `https://hf-mirror.com` | 模型下载镜像 |

声纹档案保存在 `~/.deepdive/owner_voiceprint.npy`；删除该文件或说「重置声纹」即可重新校准。设置偏好保存在 `~/.deepdive/prefs.json`（不含密钥）；模型 API Key 正式保存在 macOS Keychain，`~/.deepdive/model.json`（0600）只保存 api_base/model 与存储标记。

## 目录结构

```text
deepdive/
├── deepdive/
│   ├── agent/             # 产品内 Agent Runtime（profiles / policy / tools / session / verifier / runtime）
│   ├── config.py          # .env / prefs / Keychain model config
│   ├── keychain.py        # macOS Keychain 凭据存取（stdin，不进 argv）
│   ├── protocol.py        # PlanRequest / StepResult / ChatRequest
│   ├── prompts.py         # JSON Schema + 系统提示词
│   ├── planner.py         # OpenAI-compatible 结构化调用 + 动作校验 + 颜色/讲解兜底
│   ├── server/app.py      # FastAPI 网关（/api/health, /api/plan, /api/chat, /api/model, /api/models）
│   └── client/
│       ├── audio.py       # VAD + SenseVoice + CAM++ 声纹 + 采集
│       ├── capture.py     # screencapture + 红笔合成 + JPEG + 本地 ROI 视觉 diff
│       ├── ax.py          # macOS Accessibility 控件树 + 窗口上下文
│       ├── executor.py    # Quartz CGEvent / AppKit 动作执行 + 合成事件标记
│       ├── overlay.py     # Hub / 设置（模型/通用/状态）/ Call / 悬浮层 / 6 主题 / 图表 / 记忆 UI
│       ├── themes.py      # 6 套命名语义色板（亮/暗）
│       ├── hotkeys.py     # 全局快捷键 + 鼠标接管监听 (pynput)
│       ├── memory.py      # SQLite 情景记忆 + 可选本地缩略图生命周期
│       └── app.py         # 调度 + 模式门控 + Agent Runtime 接入 + 托盘 + 主入口
├── scripts/
│   ├── download_models.py # 下载端侧 ONNX 模型（并行分片 + 断点续传）
│   ├── start.sh           # 启动网关 + 客户端
│   ├── build_release.sh   # 自包含 PyInstaller .app 冻结构建 + selfcheck
│   ├── frozen_entry.py    # 冻结版入口（客户端 / gateway 子进程 / selfcheck）
│   ├── sign_macos_app.sh  # 逐层签名 Mach-O + Hardened Runtime entitlements
│   ├── package_dmg.sh     # 生成 DMG
│   ├── notarize_macos.sh  # notarytool 公证 + staple
│   ├── smoke_planner.py   # 真实模型冒烟（直连 / 走网关）
│   └── smoke_audio.py     # 合成语音的 VAD→ASR→声纹冒烟
├── .github/workflows/     # CI 离线测试 + Release macOS 构建/签名/公证/Artifact
├── DeepDive.spec          # PyInstaller onedir + macOS BUNDLE 配置
├── packaging/             # Hardened Runtime entitlements.plist
├── docs/                  # AGENT_RUNTIME.md / RELEASE.md
├── tests/                 # 离线回归（含 p45–p48）
├── requirements.txt
├── requirements-build.txt # 构建依赖（PyInstaller）
├── .env.example
├── LICENSE
└── README.md
```

## 自测

```bash
# 离线全量测试（不读取真实 Key、不调用模型）
QT_QPA_PLATFORM=offscreen DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' DEEPDIVE_VOICE_REPLY=0 \
  .venv/bin/python -B -m pytest -q -p no:cacheprovider

# 真实模型冒烟（.env 配好后）
.venv/bin/python scripts/smoke_planner.py --direct --text "讲解一下这个界面"
.venv/bin/python scripts/smoke_planner.py --gateway http://127.0.0.1:8151 --text "打开计算器"

# 端侧语音冒烟（用 macOS `say` 合成中文语音，不需要麦克风；声纹隔离在临时目录）
.venv/bin/python scripts/smoke_audio.py
.venv/bin/python scripts/smoke_audio.py --text "打开计算器" --expect "计算器" --route command

# 查看本地遥测（耗时 p50/p95、步骤与任务终态、帧大小）
.venv/bin/python scripts/metrics_report.py
```

## 打包为 macOS `.app`

开发包（包装本地 checkout + `.venv`，仅本机调试）：

```bash
./scripts/build_app.sh            # 默认直接构建到 /Applications/DeepDive.app（无写权限或 DEEPDIVE_NO_INSTALL=1 时输出 dist）
open /Applications/DeepDive.app   # 启动本地网关 + 客户端（LSUIElement，无 Dock 图标）
```

独立发布包（自包含 Python、依赖、端侧 ONNX 模型与资源，不依赖仓库或 `.venv`）：

```bash
.venv/bin/python -m pip install -r requirements-build.txt
./scripts/build_release.sh        # 输出 dist/DeepDive.app，并运行 --deepdive-selfcheck
./scripts/sign_macos_app.sh dist/DeepDive.app "Developer ID Application: ..."
./scripts/package_dmg.sh dist/DeepDive.app dist/DeepDive.dmg
./scripts/notarize_macos.sh dist/DeepDive.dmg dist/DeepDive.dmg
```

冻结版通过 PyInstaller `DeepDive.spec` 构建原生 `.app` bundle：同一签名可执行文件以 `--deepdive-gateway` 子进程启动本地 gateway，客户端仍不持有模型 API Key；`--deepdive-selfcheck` 验证冻结后的 Qt/PyObjC/sherpa-onnx/FastAPI、品牌资源和四份端侧模型均可用。测试手机器可将 `.app` 复制到其他目录后直接运行。

GitHub Actions：`.github/workflows/ci.yml` 在 push/PR 跑离线全量测试；`.github/workflows/release.yml` 在 `v*` tag 或手动触发时构建独立 `.app`、签名、公证并上传 Artifact，配置签名 secrets 后会自动创建 GitHub Release。详见 [docs/RELEASE.md](docs/RELEASE.md)。

`App` 使用固定 bundle id `com.deepdive.client`、`LSUIElement` 与 `NSMicrophoneUsageDescription`，方便在「隐私与安全性」中授予屏幕录制 / 辅助功能 / 麦克风权限。`Info.plist` 与应用图标由 `DeepDive.spec` / 打包脚本同步版本号；启动器在 NSApplication 主线程运行，pynput 监听器延迟到启动完成后才启动，避免首次启动的 Carbon/AppKit 线程竞态。

## 已知限制 / 路线图

- [x] 可移动统一控制条（听/休、文字、暂停、停止、结束）
- [x] 多显示器坐标换算与显示器选择（`DEEPDIVE_DISPLAY_INDEX`）
- [x] 有界连续屏幕流缓存（最新帧 + 变化帧）
- [x] `.app` 打包脚本
- [ ] Windows 适配：已提供实验性 `windows_backend.py`（PIL ImageGrab 截屏、ctypes 键鼠/窗口/剪贴板、无 AX 树视觉定位），**尚未在真实 Windows 上验证**，且缺 UIA 控件树
- [ ] 真正实时视频流式模型接入（需支持连续视频输入的模型/协议；当前为新鲜帧 + 连续屏幕流缓存）
- [x] 记忆按时间/关键词深度回溯（`查找记忆 <关键词/昨天/最近3天>`）与今日用量速览
- [x] 首次权限分步引导与一次性欢迎卡片
- [x] 外观跟随 macOS 系统深浅色（`auto` / `light` / `dark`） + 6 套命名主题（石墨/暮光紫/鼠尾草/深海蓝/暖砂金/胭脂粉） + 新鲸尾 Logo + 统一底部 Command Dock + 权限引导窗口 + Magpie 风格 Hub 与设置窗口
- [x] 产品内 Agent Runtime（参考 OpenCode 2.7：Profile / 权限引擎 / 工具注册 / 事件 / 检查点 / 验证子 Agent / 等待子任务语义）
- [x] 隐私门控 + fail-closed 确认 + 新鲜基准帧 ROI 验证 + `completed_unverified` + Keychain
- [x] Hub 今日概览多图表（任务趋势 / 结果分布 / 规划 p50 延迟 / 上传流量）
- [x] 本地记忆缩略图（默认关闭、敏感任务永久脱敏）与逐条删除
- [x] 扩展 draw 图形（双向箭头/椭圆/三角形/菱形/星形/对勾/叉号/编号徽章/聚光/折线/自由线）
- [x] 独立分发级 `.app` PyInstaller 冻结打包 + GitHub Actions CI/Release + Developer ID 签名/公证脚本
- [ ] 模型侧更细粒度的语音流式直连、原生流式 tool calling 与更低首字延迟
- [ ] 正式签名产物真机 TCC/麦克风/AEC 回归门禁与自动更新（Sparkle appcast）

## 致谢

- 端侧模型与推理框架：[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) · [Silero VAD](https://github.com/snakers4/silero-vad) · SenseVoice · 3D-Speaker CAM++

## License

MIT
