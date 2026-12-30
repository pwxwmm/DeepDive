# DeepDive 会话交接总结（新会话从这里开始）

> 最后更新：2026-12-30 · 仓库本地路径 `/Users/jw/opencodes/core_pro/deepdive`
> 私有远端：`https://github.com/pwxwmm/DeepDive`（分支 `master`）
> 当前 HEAD：`fb411fd`（工作区有**未提交**改动，见 §0.2，务必先看）
> 自动化测试：**179 passed, 1 warning**
> 当前进程：客户端 PID 75668 / 网关 PID 75670 仍在运行（`scripts/app_entry.py` 路径），新会话可先决定是否保留。

---

## 0. 一分钟了解

**DeepDive（深潜）** 是一个面向 macOS 的个人版 ChatGPT Skydive：全双工语音 + 视觉 + 桌面原生操作 + 屏幕圈画讲解，大脑使用 **DeepSeek-V4.1-Flash**（OpenAI 兼容，已实测图片 + `json_schema` + 流式）。

### 0.1 重要提醒（勿丢）
- `.env` 已在本地配置真实 endpoint + key，**被 `.gitignore` 忽略，绝不要提交/外传**；`models/`（ONNX ~268MB）、`.venv/`、`dist/`、`.DS_Store` 均未入库。
- 测试/离线运行必须：`DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' DEEPDIVE_VOICE_REPLY=0`。
- 用户的系统权限曾授权给 `Python.app`（辅助功能/屏幕录制）；**通过 `.app` 启动时 TCC 身份可能与 Python.app 不同**，Onboarding 窗口会显示当前实时状态并提供「去授权」跳转。macOS 26 还有独立的 **系统设置 → 菜单栏 → 允许在菜单栏显示** 权限。

### 0.2 工作区未提交改动（疑似并行/后续工作，先核对再提交！）
当前 `git status` 有：
- `M README.md`、`M deepdive/client/app.py`、`M deepdive/client/brand.py`、`M design/logo/README.md`、`M scripts/build_app.sh`
- `?? deepdive/client/assets/`（`DeepDive.png` / `DeepDiveTemplate.png` / `DeepDive.icns`，时间戳 14:23）
- 这些改动把品牌资源从 Pillow 程序化绘制切换为 **静态资产**：
  - `brand.py` 改为读取 `deepdive/client/assets/DeepDive.png`、`DeepDiveTemplate.png`、`DeepDive.icns`
  - `_make_tray_icon()` 改用 `brand.template_png(44)`
  - `build_app.sh` 改为直接复制预构建 `DeepDive.icns`（回退 `design/logo/DeepDive.icns`）
  - README / `design/logo/README.md` 同步说明
- 测试在本工作区下仍 179 passed，但**未提交也未重新构建 dist**。新会话应先审阅这些 diff、确认素材无误后提交，再 `./scripts/build_app.sh`。

---

## 1. 常用命令

所有命令在 `/Users/jw/opencodes/core_pro/deepdive` 下执行。

```bash
# 1) 基准测试（离线、屏蔽真实 API）
QT_QPA_PLATFORM=offscreen DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' \
  DEEPDIVE_VOICE_REPLY=0 .venv/bin/python -B -m pytest -q -p no:cacheprovider
# 期望：179 passed, 1 warning (StarletteDeprecationWarning)

# 2) 启动应用（推荐：构建好的 .app；先 ./scripts/build_app.sh）
./scripts/build_app.sh
open dist/DeepDive.app
# 或者终端直接跑（受终端 TCC 身份影响）：
./scripts/start.sh
.venv/bin/python scripts/app_entry.py

# 3) 端侧语音离线冒烟（macOS say 合成语音，声纹隔离在临时目录）
.venv/bin/python scripts/smoke_audio.py
.venv/bin/python scripts/smoke_audio.py --text "打开计算器" --expect "计算器" --route command

# 4) 真实模型规划冒烟（消耗真实 API token；.env 已配置 endpoint）
.venv/bin/python scripts/smoke_planner.py --direct --text "打开计算器"
.venv/bin/python scripts/smoke_planner.py --gateway http://127.0.0.1:8151 --text "打开计算器"

# 5) 遥测 / 调试辅助
.venv/bin/python scripts/metrics_report.py
# 调试用环境变量：DEEPDIVE_SHOW_HUB=1、DEEPDIVE_SHOW_PERMISSIONS=1、DEEPDIVE_APPEARANCE=dark、DEEPDIVE_STATUS_NAME=xxx

# 6) 启动/停止（后台）
pkill -f "scripts/app_entry.py" 2>/dev/null || true
pkill -f "uvicorn deepdive.server.app:app" 2>/dev/null || true
```

系统权限（给运行 DeepDive 的终端 / Python 或 `.app` 对应身份）：**屏幕录制、辅助功能、麦克风**；macOS 26 还要在 **系统设置 → 菜单栏** 中允许显示。应用内基说/输入「诊断」「帮助」可查看状态与快捷键；首次有权限缺失时会弹 **PermissionGuideWindow**。

---

## 2. 当前架构与目录地图

```text
deepdive/
├── deepdive/
│   ├── __init__.py          # __version__ = 0.1.0
│   ├── config.py            # env/.env + prefs.json（appearance/voice_reply/...）
│   ├── protocol.py / prompts.py / planner.py / safety.py / metrics.py
│   ├── server/app.py        # FastAPI 网关 :8151 /api/health /api/plan
│   └── client/
│       ├── app.py           # DeepDiveController、GatewayClient、main()
│       ├── overlay.py       # OverlayBridge、OverlayWindow、CommandDockWindow、
│       │                    # DeepDiveHub、PermissionGuideWindow、SettingsWindow、
│       │                    # ControlBarWindow / TextInputWindow（保留给旧测试）
│       ├── brand.py         # 品牌资源（工作区改动：改读 deepdive/client/assets/）
│       ├── assets/          # 【未跟踪】DeepDive.png / DeepDiveTemplate.png / DeepDive.icns
│       ├── permissions.py   # 权限快照（AX/屏幕录制/AVFoundation 麦克风）+ 设置深链
│       ├── autostart.py     # LaunchAgent 登录自启
│       ├── audio.py / capture.py / stream.py / display.py / ax.py
│       ├── executor.py / hotkeys.py / memory.py / privacy.py / settle.py
│       └── windows_backend.py（实验性）
├── scripts/
│   ├── start.sh / run_gateway.sh / app_entry.py
│   ├── build_app.sh         # 构建 dist/DeepDive.app（工作区改动：复制预构建 icns）
│   └── download_models.py / smoke_planar.py / smoke_audio.py / metrics_report.py
├── design/                  # 设计稿（见 §5）
├── tests/                   # test_core + test_p0..p39（179 项）
├── models/ .env .venv/ dist/ （gitignored）
└── SESSION_HANDOFF.md       # 本文件
```

---

## 3. 最近完成的关键修复与功能（按主题）

### 3.1 稳定性 / 真机崩溃修复（重要）
- **空动作澄清循环**：模型 `done=false + actions=[]` 以前会空转到 max_steps（实测 10 次请求/13 秒）。现在立即结束为 `clarified`（speak 弹 9 秒卡片）或 `no_actions`；prompt 加第 17 条要求澄清时 `done=true + actions=[]`。
- **PySide6 退出/运行崩溃**：
  - 主题信号全部改绑定方法（去 lambda 循环引用）；退出 `_cleanup` 幂等隐藏窗口 + flush + `os._exit`，避免 QTimer 析构竞态。
  - `OverlayBridge` 所有方法检测线程：非 GUI 线程调用只入队 + `QCoreApplication.postEvent(QEvent.User)` 唤醒主线程统一 emit（修复 SIGSEGV/SIGBUS）。
  - `QTimer.singleShot(15/20, evt.set)` 临时回调被 PySide 弱引用导致崩溃且每次截屏等 300ms → 改 `threading.Timer` 唤醒，overlay 显隐约 20ms。
  - `faulthandler.enable(all_threads=True)` 已开。
- **pynput / Carbon TIS SIGTRAP（macOS 26）**：pynput listener 线程调 `TISGetInputSourceProperty` 触发 main-queue 断言；`hotkeys.prepare_darwin_keyboard_context()` 在主线程预计算并缓存 layout context，`controller._start_input_listeners` 延迟 300ms 后在主线程调用。
- **`.app` 双击/重复点击无响应**：launcher 从 bash 包装改为内嵌绝对路径 + `exec` Python（`scripts/app_entry.py`），同一 PID 运行 Qt/NSApplication、拉起/复用网关，退出由 `DEEPDIVE_GATEWAY_PID` 清理。
- **真实模型对话回复不可见**：`done=true + actions=[] + speak` 现在弹 9 秒「DeepDive 回复」卡片；`voice_reply` 已在本地 prefs 打开（用户偏好）。

### 3.2 品牌 / 视觉（Phase 0 设计落地）
- 设计最终选定 **C · 暮光紫晶** + macOS Liquid Glass 自适应：
  - `design/phase0-liquid-glass-v4-iris.html/.png`
  - 早期对照：`design/phase0-liquid-glass-v3.*`、`phase0-liquid-glass.*`、`phase0-mockup.*`、`palette-options.*`
- **外观跟随系统**：`CONFIG.appearance`（`DEEPDIVE_APPEARANCE=auto|light|dark`，默认 auto），`overlay.theme_is_light()` 读取 `QStyleHints.colorScheme()` / `NSApp.effectiveAppearance`；主线程监听 `colorSchemeChanged` 广播 `bridge.theme_changed`；Hub 设置页「外观　跟随系统 ›」点击可循环 auto→light→dark 并写 `prefs.json`。旧的 `DEEPDIVE_LIGHT_THEME`/`CONFIG.light_theme` 仅保留兼容。
- 配色：强调色 `#7C5CFF` / hover `#6A4AE6`，深色中性背景紫调 `rgba(30,28,42,...)`、浅色 `rgba(250,248,255,...)`；系统绿/橙/红保留。所有 QSS/绘制颜色已从蓝色全局替换为紫色系。
- 新 Logo：深潜鲸尾 + 声纳气泡（蓝紫色/紫色渐变徽章），菜单栏用单色模板；**工作区未提交改动**正把 logo 切到 `deepdive/client/assets/` 里的静态设计稿资产（`design/logo/` 有设计源文件）。
- 玻璃窗修复：
  - 去掉了被窗口裁切的 `QGraphicsDropShadowEffect`（之前一圈硬黑边）；改 `_enable_native_shadow()` 调 AppKit `setHasShadow_(True)`（仅 cocoa 平台）。
  - Hub / Dock / PermissionGuide 用渐变半透明 QSS + 圆角；**未做真正的 NSVisualEffectView 背景模糊**（曾试验在 Qt 窗口内注入 NSVisualEffectView，造成内容白屏/风险，已放弃；后续若追求真正液态玻璃可在原生壳实现）。

### 3.3 Phase 0 界面重构
- **菜单栏 Hub**（`DeepDiveHub`，Magpie 风格）：
  - 3 个 Tab：操作 / 记忆 / 设置；操作页 3 个行动卡（听/休、圈选、文字）+ 会话控制；记忆页 **今日任务/模型请求/上传 MB 统计卡**（`bridge.usage_stats` ← 控制器 `_today_usage_stats/_emit_usage_stats`）+ 查看/查找/用量/清除记忆；设置页 `_SwitchRow` 语音朗读、外观行、权限与设备、设置…、自检/状态、使用帮助、退出。
  - 头部状态实时同步并着色，淡入下滑动画、WindowDeactivate/Esc 淡出、0.25s 防抖。
- **统一 Command Dock**（`CommandDockWindow`，替代旧控制条+文字条+状态胶囊）：
  - 底部居中、避让 Dock；品牌小图标 + 声波状态 + QLineEdit 输入（Enter 提交、Esc 取消、FocusIn/Out 发 `text_input_visibility`）+ 休眠/唤醒 + 忙碌时红色停止；`text_input_requested/prefill` 由控制器/Hub/托盘触发。
  - 旧 `ControlBarWindow` / `TextInputWindow` 类保留兼容旧测试，main 不再实例化它们。
- **权限引导**（`PermissionGuideWindow` + `permissions.py`）：
  - 三步：辅助功能 / 屏幕录制 / 麦克风（AVFoundation `authorizationStatusForMediaType_("soun")` 经 `objc.loadBundle`），实时 ✓/✗/待确认，去授权打开精确 Privacy 设置深链，1.5s 自动刷新，重新检测 / 稍后再说 / 全部授权后「开始使用」。
  - `controller.on_permission_required = lambda: bridge.send_hub_action("permissions")`（main 里连接 show_guide，主线程安全）。
  - 提示：若列表没有 DeepDive/Python，点 `+` 添加当前终端/Python；macOS 26 菜单栏权限提示。
- **设置面板**（`SettingsWindow`）：移除手动浅色外观勾选；保留语音回复、鼠标速度、点击动画/悬停、屏幕流开关与间隔、截图宽度、JPEG、记忆、Dock 状态/Dock 显示、登录自启；实时写 `CONFIG` + `prefs.json`，监听 `theme_changed` 换肤。
- **透明/浅色面板状态**：`SettingsWindow`、`PermissionGuide`、`Dock`、`Hub` 均已连 `theme_changed`；`OverlayWindow(show_status=False, connect_status_toggle=False)`（main）避免与 Dock 状态重复。

### 3.4 菜单栏 NSStatusItem（仍在排查的体验点）
- 使用原生 **NSStatusItem**（不再依赖 QSystemTrayIcon；无 context menu，点击/右键 → `hub.toggle_from_tray(btn.window().frame())`）。
- 已做：
  - 延迟到事件循环启动后创建（当前 `QTimer.singleShot(1500, _setup_menu_bar_item)`；曾尝试 250ms 与 1500ms）。
  - 专用 `autosaveName`（`DEEPDIVE_STATUS_NAME`，默认 `DeepDiveMain`）+ 写 `NSStatusItem Visible/VisibleCC` 与 `Preferred Position/PositionCC`=330（未设过才写）到 `NSUserDefaults.standardUserDefaults()`（进程域实测 `org.python.python`）。
  - 模板图标：`brand.template_png(44)`（当前 HEAD 版本是圆角方块+鲸尾镂空；工作区未提交改动切到 `assets/DeepDiveTemplate.png` 静态稿）；`setTemplate_(True)` / 22pt。
  - `_log_status_item` 启动 1s 后写日志：bundle/proc/visible/frame。
- **真实现象（必须知道）**：
  - 通过终端直接跑 `.venv/bin/python scripts/app_entry.py` 时，截图对比确认顶栏多出鲸尾图标（可见）。
  - 通过 `open dist/DeepDive.app` 启动时，app 进程（`app_entry.py`）日志显示 NSStatusItem `visible=True`，但顶栏看不到（CGWindowList 只看到 Dock/Overlay/主窗口，没有其 status 窗口）。
  - 极可能原因：**macOS 26 新增「菜单栏」隐私权限按 responsible app 生效**；从终端启动继承终端权限可显示，通过 LaunchServices 启动的 `.app` 需要在 **系统设置 → 菜单栏** 中允许 DeepDive/Python 显示（参考外部 issue：Stats/TokenEater 的 macOS 26 Menu Bar 权限与 Item-0 身份污染）。另外可用 `defaults read org.python.python | grep NSStatusItem` 查看键；尝试过新 autosaveName 仍被 .app 隐藏。
  - 下一步建议：① 在 Onboarding / Hub 增加「打开菜单栏设置」按钮（URL 可用 `x-apple.systempreferences:com.apple.ControlCenter-Settings.extension?MenuBar`，本机已验证可打开「菜单栏」面板）；② 启动后 2s 检测 `status_item.button().window().frame()` 是否在屏幕内/命中 `CGWindowList`，若离屏或被隐藏则弹指引卡片；③ 或改由原生 Swift/AppKit helper 常驻 NSStatusItem（彻底脱离 Python/Qt 进程身份）。
- 相关环境变量：`DEEPDIVE_STATUS_NAME` 可自定义 autosaveName（调试用）。

---

## 4. 配置与运行期数据

核心：`DEEPDIVE_API_BASE`、`DEEPDIVE_API_KEY`、`DEEPDIVE_MODEL`、`DEEPDIVE_GATEWAY_URL`、`DEEPDIVE_GATEWAY_TOKEN`
新增/相关：`DEEPDIVE_APPEARANCE=auto|light|dark`、`DEEPDIVE_VOICE_REPLY`、`DEEPDIVE_SHOW_STATUS`（Dock 状态）、`DEEPDIVE_SHOW_CONTROL_BAR`（底部 Dock 显示）、`DEEPDIVE_CONFIRM_TTL`、`DEEPDIVE_MAX_STEPS`、`DEEPDIVE_CURSOR_SPEED`、`DEEPDIVE_CLICK_ANIMATE`、`DEEPDIVE_CLICK_HOVER_MS`、`DEEPDIVE_STREAM_*`、`DEEPDIVE_MEMORY_*`、`DEEPDIVE_PRIVATE_APPS`、`DEEPDIVE_HOTKEY_*`。

优先级：**进程环境变量 > `~/.deepdive/prefs.json` 面板偏好 > `.env`（`_DOTENV_KEYS` 仅跟踪来自 .env 的键）> 默认值**。
运行期数据（默认 `~/.deepdive/`，`DEEPDIVE_DATA_DIR` 可覆盖）：
`owner_voiceprint.npy`、`memory.db`、`metrics.jsonl(.1)`、`planner_caps.json`、`client.lock`、`.onboarded`、`prefs.json`（含 `voice_reply`、`cursor_speed`、`appearance`、`show_status`、`show_control_bar` 等）。

当前本地 `prefs.json` 里 `voice_reply` 已被打开；用户 `.env` 有真实 key，`DEEPDIVE_JPEG_QUALITY`、`DEEPDIVE_VOICE_REPLY` 等。

---

## 5. 设计稿与素材索引

| 文件 | 说明 |
|---|---|
| `design/phase0-liquid-glass-v4-iris.html/.png` | **当前选定主设计稿**：C·暮光紫晶 + 浅/深色 Liquid Glass 对照（Hub 三 Tab、Command Dock 三态、权限引导） |
| `design/phase0-liquid-glass-v3.html/.png` | 质感强化版（蓝色系，用于对比） |
| `design/phase0-liquid-glass.html/.png` | 早期 Liquid Glass 浅/深对照 |
| `design/phase0-mockup.html/.png` | 第一版深色 mockup（已废弃） |
| `design/palette-options.html/.png` | A 松石青玉 / B 曜石暖金 / C 暮光紫晶 三色板对照 |
| `design/logo/` | 【部分被并行工作新增/修改，见 git status】Logo SVG/PNG/ICNS（DeepDive.png、DeepDiveTemplate.png、DeepDive.icns、SVG 源文件、README） |
| `deepdive/client/assets/` | 【未跟踪】运行时用的 DeepDive.png / DeepDiveTemplate.png / DeepDive.icns（brand.py 将被改为读取它们） |

设计语言要点：中性玻璃底（不整体染紫）+ 暮光紫强调色 `#7C5CFF/#6A4AE6`、系统绿/橙/红；PingFang SC/SF；12–20px 字阶；圆角 10–18；Liquid Glass 高光边、渐变和原生窗口阴影；外观自动跟随 macOS。

---

## 6. 测试体系（179 项）

- 既有 `test_core.py`、`test_p0..p29`（见 git 历史 / 旧版本文档）：核心/安全/反馈/规划/记忆/多屏/设置面板/登录自启/语音命令/输入历史等。
- 新增：
  - `test_p30.py`：外观跟随系统（`_system_is_light`/`theme_is_light`/`appearance` auto/light/dark、prefs 校验、`theme_changed` 重刷 Settings/TextInput 样式）。
  - `test_p31.py`：无进展空动作循环修复（`done=false+actions=[]` → clarified/no_actions）+ prompt 第 17 条。
  - `test_p32.py`：后台线程调用 `OverlayBridge` 必须经主线程队列 + postEvent 派发。
  - `test_p33.py`：工作线程 hide/show overlay <0.2s。
  - `test_p34.py`：纯对话回复显示 9s 回复卡片。
  - `test_p35.py`：`app_entry.py` 环境/健康检查 + 输入监听器延迟启动/停止保护。
  - `test_p36.py`：悬浮 UI 避让 Dock/菜单栏（`_screen_insets`、控制条可用区域、Toast/状态胶囊绘制）。
  - `test_p37.py`：Hub 动作信号、状态同步/暂停文案/忙碌禁用、外观 auto→light→dark 写 prefs、菜单栏下方定位夹紧。
  - `test_p38.py`：品牌 PNG、统一 Dock（提交/预填/Esc/忙碌停止/避让 Dock）、权限模块/引导窗口、Hub 权限按钮。
  - `test_p39.py`：Hub 今日用量统计卡 + 控制器 `_today_usage_stats/_emit_usage_stats`。
- 测试约定：`QT_QPA_PLATFORM=offscreen`；`FakeAudio/FakeExecutor/FakeMemory/FakeTelemetry/FakeScreenStream` 注入 `_make_controller`；不触碰真实桌面/麦克风/密钥/付费接口（除手动 smoke）。`_enable_native_shadow` 在非 cocoa 平台直接 return，避免 offscreen 崩。

---

## 7. 已知限制 / 新会话优先看

1. **工作区未提交的品牌静态资产改动**（§0.2）——先审阅、重构建 `.app`、提交。
2. **菜单栏图标在 `.app` 启动下不可见**（§3.4）——优先处理 macOS 26 Menu Bar 权限引导/检测；这是用户当前最在意的体验缺口之一。
3. **权限身份**：用户已给 `Python.app` 授过 AX/屏幕录制，但通过 `.app` 启动时 Onboarding 仍显示未授权；需要引导用户按当前进程身份（Python/DeepDive）重新授权，或未来做独立签名原生 App 固定身份。
4. **真正 Liquid Glass 模糊未实现**：目前是半透明 QSS 渐变 + 原生窗口阴影；`NSGlassEffectView`/`NSVisualEffectView` 注入 Qt 窗口试验失败（空白）；如需真正毛玻璃，考虑原生 Swift 壳或正确包一层容器视图。
5. **旧组件残留**：`ControlBarWindow`、`TextInputWindow`、`OverlayWindow` 状态胶囊仍保留在 overlay.py 供旧测试/兼容；main 已使用 `CommandDockWindow` + `OverlayWindow(show_status=False)`。Settings 中 `show_status`/`show_control_bar` 语义已改为 Dock 状态 / 底部 Dock 显示。
6. **Hub 外观切换是手动循环覆盖**（auto/light/dark），默认 auto 会读系统；切换后写 prefs，重启/系统变化由 `colorSchemeChanged` 广播；深色模式下部分强调文字（紫色）需确保对比度（用 `#B4A7E8` 一类浅紫）。
7. **模型/语音体验**：语音 ASR 偶有误识别；现在 `clarified` 卡片 + prompt 收敛，但还缺真正「候选按钮」交互（设计稿中的 chips 未实现点击回调，仅设计）；P0 已修停/纠偏/授权大部分逻辑。
8. **未做**：独立分发给第三方冻结 `.app`（PyInstaller/py2app）、Windows UIA/实机、持续视频 token 流、多屏同时覆盖、记忆截图缩略图、完整 GUI 会话历史。
9. **推送**：`b1b9749`、`fb411fd` 已推送；此后工作区改动未提交；GitHub 网络偶发 `SSL_ERROR_SYSCALL`，失败可重试。`design/logo/` 已入 HEAD（commit b1b9749/后续）；`.DS_Store` 已加入 `.gitignore`（commit fb411fd）。

---

## 8. 重要约定与坑

- 不要把 `.env`、`models/`、`.venv/`、`dist/`、真实 key 提交到 Git；`.DS_Store` 已 ignore。
- 在测试里 `DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE=''` 屏蔽真实模型；真实 smoke 会消耗 `.env` token。
- `deepseek-v4.1-flash` 需 `reasoning_effort: "none"` + `chat_template_kwargs: {"enable_thinking": false}` 才不输出 reasoning_content（planner 默认携带 + 能力缓存）。
- 本机多屏：有时主屏是内建 1710×1112（retina 3420×2224），有时是外接 2560×1440；`screencapture` 默认抓当前主屏；设计/定位使用 `QScreen.availableGeometry()` 避让 Dock/菜单栏。
- 截图/悬浮层 `NSWindowSharingNone` 会隐藏于 screencapture；Hub/Dock 等新的半透明窗是否能被截到取决于 `setSharingType_` 调用——实测 Hub/Dock 会出现在截图中，OverlayWindow 不会。
- 调试状态项可看：`~/.deepdive/client.lock`、`defaults read org.python.python | grep NSStatusItem`、`~/Library/Logs/DiagnosticReports/Python-*.ips`（flauthtrace 日志若从终端启动写到 stderr）。
- 原生 `NSStatusItem` 的 `setTarget_/setAction_` 需要 `_HubTarget(NSObject)` 持有强引用；`NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)` 当前在 `_setup_menu_bar_item` 里创建。
- **设计资源/未提交改动不要覆盖**：先 `git diff` 确认保存好再合并到自己的改动里。

---

## 9. 新会话建议工作顺序

1. 读本文件顶部 §0.2；跑基准 `179 passed`；检查 `git status` 与 `dist/DeepDive.app` 是否需重建。
2. 先审阅未提交的品牌资产变更（`brand.py`/`app.py`/`build_app.sh`/assets），跑测试 + `./scripts/build_app.sh`，然后提交推送。
3. 解决 **菜单栏图标在 `.app` 启动下的可见性**：
   - 打开系统设置 → 菜单栏，检查「允许在菜单栏显示」里 DeepDive/Python 开关；
   - 给 Onboarding/Hub 添加「打开菜单栏设置」按钮 + 启动后检测 NSStatusItem 是否被系统隐藏/离屏（`button().window().frame()` / CGWindowList）并提示；
   - 必要时考虑原生 Swift helper 常驻菜单栏。
4. 继续按设计稿 v4-iris 打磨：给 Hub 记忆页/权限引导做视觉验收，修正深色紫色文字对比度；可选实现真正的 `NSGlassEffectView`/vibrancy。
5. 再推进体验层：澄清 chips 点击、任务进度/停止按钮在 Dock 的细化、真实桌面端到端验收（用户真机跑 `open dist/DeepDive.app` 说「诊断」「用量」「打开计算器」等并查看 metrics）。
6. 任何改代码后保持：`pytest` 全绿、只增不减既有安全护栏、离线/离屏测试不触碰真实桌面/密钥/付费接口。
