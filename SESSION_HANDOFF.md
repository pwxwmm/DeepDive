# DeepDive 会话交接总结（新会话从这里开始）

> 最后更新：2026-12-29 · 仓库本地路径 `/Users/jw/opencodes/core_pro/deepdive`
> 私有远端：`https://github.com/pwxwmm/DeepDive`（分支 `master`）
> 当前 HEAD：见 `git log -1` · 自动化测试：**179 passed, 1 warning**

---

## 0. 一分钟了解

**DeepDive（深潜）** 是一个面向 macOS 的个人版 ChatGPT Skydive：全双工语音 + 视觉 + 桌面原生操作 + 屏幕圈画讲解，大脑使用 **DeepSeek-V4.1-Flash**（OpenAI 兼容 `/v1/chat/completions`，已实测支持图片 + `json_schema` + 流式）。

- 语音/文字指挥电脑（点击、输入、快捷键、滚动、拖拽、开关应用）
- `⌥D` 红笔圈选 + 悬浮讲解卡片（支持自然语言定制颜色、draw 图形）
- 执行中喊「停」急停、说「不对…」纠偏、说「然后…」排队
- 移动鼠标/在其他应用键入可随时接管
- 敏感操作独立本地风控 + 确认卡片/确认栏，绑定窗口/目标/有效期/一次性授权
- 隐私窗口跳过、输入值不外传、声纹延迟学习、记忆脱敏
- 本地遥测、任务终态、模型能力缓存、多显示器、连续屏幕流缓存、可移动控制条、`.app` 打包脚本

**重要提醒**：`.env` 已在本地配置好真实 endpoint + key，**被 `.gitignore` 忽略，绝不要提交/外传**；`models/`（ONNX ~268MB）与 `.venv/` 也均未入库。

---

## 1. 常用命令

所有命令在 `/Users/jw/opencodes/core_pro/deepdive` 下执行。

```bash
# 1) 基准测试（离线、屏蔽真实 API）
QT_QPA_PLATFORM=offscreen DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' \
  DEEPDIVE_VOICE_REPLY=0 .venv/bin/python -B -m pytest -q -p no:cacheprovider
# 期望：179 passed, 1 warning (StarletteDeprecationWarning)

# 2) 启动应用（本地 CPU 网关 :8151 + macOS 客户端）
./scripts/start.sh

# 3) 打包 .app（dist/DeepDive.app；包装本地 checkout + .venv）
./scripts/build_app.sh
open dist/DeepDive.app

# 4) 端侧语音离线冒烟（macOS say 合成语音，声纹隔离在临时目录）
.venv/bin/python scripts/smoke_audio.py
.venv/bin/python scripts/smoke_audio.py --text "打开计算器" --expect "计算器" --route command

# 5) 真实模型规划冒烟（消耗真实 API token；.env 已配置 endpoint）
.venv/bin/python scripts/smoke_planner.py --direct --text "打开计算器"
.venv/bin/python scripts/smoke_planner.py --direct --text "用红色背景白色文字的卡片给我讲解一下这个界面"
.venv/bin/python scripts/smoke_planner.py --gateway http://127.0.0.1:8151 --text "打开计算器"

# 6) 查看本地遥测（时长 p50/p95、请求数、上传字节、早动作、任务终态）
.venv/bin/python scripts/metrics_report.py
```

系统权限（给运行 DeepDive 的终端 / Python 或 `.app`）：**屏幕录制、辅助功能、麦克风**；授权后重启终端。应用内说/输入 **「诊断」** 或 **「帮助」** 可查看权限/网关/模型/声纹/遥测状态与快捷键。

---

## 2. 目录与代码地图

```text
deepdive/
├── deepdive/
│   ├── config.py            # 全部环境变量配置（容错解析 + 范围夹紧）
│   ├── protocol.py          # PlanRequest / StepResult（含 early_opened / validation_errors 等）
│   ├── prompts.py           # JSON Schema + 系统提示词 + is_annotate_only 等
│   ├── planner.py           # DeepSeek 同步/异步流式调用、能力缓存、动作校验、颜色/讲解兜底
│   ├── safety.py            # 严格确认词、独立风险评估、PendingAuth（窗口/目标/指纹/TTL/单次）
│   ├── metrics.py           # 本地遥测（无正文），超阈值轮转
│   ├── server/app.py        # FastAPI 网关 /api/health /api/plan（脱敏日志）
│   └── client/
│       ├── app.py           # 主控制器：事件循环、工作线程、暂停、确认、记忆、遥测、热键、托盘
│       ├── audio.py         # Silero VAD + SenseVoice + CAM++ 声纹 + 流式重采样 + 静音
│       ├── capture.py       # screencapture（多显示器/权限预检）+ 红笔合成 + 宽度配置
│       ├── stream.py        # 有界连续屏幕流缓存（最新帧 + 变化帧 + 隐私门控）
│       ├── display.py       # 多显示器坐标换算（Cocoa -> top-left，负原点）
│       ├── ax.py            # macOS Accessibility 控件树（脱敏/安全框跳过/原点归一化）
│       ├── executor.py      # Quartz CGEvent 执行器（原子性/滑行点击/合成事件追踪/校验）
│       ├── overlay.py       # PySide6 悬浮层：红笔/draw/Callout/Toast/停止按钮/确认栏/控制条/文字条
│       ├── hotkeys.py       # 可配置全局热键 + 鼠标/键盘接管监听
│       ├── memory.py        # SQLite 情景记忆（保留天数、脱敏、epoch 保护）
│       ├── privacy.py       # 隐私应用/无痕窗口识别
│       ├── settle.py        # 应用切换自适应等待
│       ├── autostart.py     # 登录自启 LaunchAgent plist（设置面板开关）
│       ├── windows_backend.py # 实验性 Windows 后端（未实机验证，无 UIA）
│       └── (兼容入口) app.py / 其他
├── scripts/
│   ├── start.sh             # 启动网关 + 客户端；lib_env.sh 安全解析 .env；退出回收网关
│   ├── run_gateway.sh       # 前台运行网关（app_entry.py / .app 使用）
│   ├── app_entry.py         # .app 入口：确保网关 + 同进程运行客户端 Qt/NSApplication
│   ├── build_app.sh         # 生成 dist/DeepDive.app
│   ├── download_models.py   # 并行分片 + 断点续传下载 VAD/SenseVoice/CAM++（默认 hf-mirror）
│   ├── smoke_planner.py     # 真实模型规划冒烟（模拟界面 + 中文字体）
│   ├── smoke_audio.py       # 端侧语音冒烟（隔离声纹临时目录 + 文本/路由断言）
│   ├── metrics_report.py    # 遥测汇总
│   └── lib_env.sh
├── tests/                   # test_core.py + test_p0..p22.py
├── models/                  # 本地 ONNX 模型（gitignored）
├── .env                     # 真实 endpoint + key（gitignored，勿提交）
├── README.md                # 产品说明/使用文档（对外定位：直接对标 ChatGPT Skydive）
├── SKYDIVE_GAP_ANALYSIS.md  # 第三方差距分析（P0/P1/P2 与源码定位）
└── SESSION_HANDOFF.md       # 本文件
```

---

## 3. 已实现功能清单

### 全双工语音与指令
- 端侧 Silero VAD v5 → SenseVoice-Small int8（中英 ASR/AED/SER）→ CAM++ 自适应 3 区间声纹锁
- 声纹仅在对模型确认 `addressed=true` 且非会议/非朗读时更新；前两条真实命令自动校准并 Toast「主人声纹已自动校准」
- 朗读回复时自动静音麦克风输入；支持命令/托盘运行时开关语音回复
- 稳定半句低风险提前首步：仅已校准主人（或显式关闭声纹）连续两次「打开已知应用」→ 提前 `open_app`；纠偏/改口立即恢复原应用；接受后 `early_opened` 传给规划模型避免重复打开
- 会话命令：休眠/唤醒、清除、查看/清除记忆、查找记忆（关键词/昨天/最近N天/本周）、今日用量、设置面板、重置声纹、开启/关闭语音回复、诊断、帮助
- 流式字幕状态胶囊；说「停」语音打断（含半句）；「不对…」实时纠偏（立即取消旧修订并重规划，不等待旧请求）；「然后…」任务排队
- 文本输入条 `⌥T`（Enter 发送/Esc 取消）；圈选 `⌥D` **不自动开麦**；`⌥S` 休眠/唤醒；0.6s 内双击 Esc 休眠
- 快捷键可通过 `.env` 自定义：`DEEPDIVE_HOTKEY_PEN / _SLEEP / _TEXT`（如 `ctrl+shift+p`、`f6`，无效回退默认并提示）

### 视觉与执行
- 每步截图 + AX 控件树；`ScreenStream` 有界连续流缓存（约 0.55s，最新帧 + ≤4 变化帧，新鲜帧优先，红笔/超龄直接重截，隐私窗口门控清空缓存）
- 执行前新鲜观察复核：窗口/title 或目标 AX 控件变化 → 旧坐标不执行并重规划；连续 3 次剧变暂停
- 应用打开/切换后自适应等待（目标出现/新窗口/超时），本地验证失败判 `verification_failed`
- 鼠标接管（精确合成事件位置/键码匹配，不再 250ms 一刀切）、键盘接管（文字输入条内键入不算）、Windows/其它应用键入也算
- 点击光标滑行 + 悬停稳定（`DEEPDIVE_CURSOR_SPEED`、`DEEPDIVE_CLICK_ANIMATE`、`DEEPDIVE_CLICK_HOVER_MS`）；拖拽中断在最后有效位置释放
- 多显示器：`DEEPDIVE_DISPLAY_INDEX`；本机 3 屏实测映射正确（DELL 2560×1440 / 内建 2940×1912 原生 / U27 5120×2880 原生）

### 安全 / 隐私 / 稳定性
- 讲解模式客户端锁：`mode=annotate` 只允许 callout/annotate/draw（即便模型返回 click 也会被剥离）
- 动作严格校验：必填参数、整数/坐标范围、严格布尔、按键配对、批次 ≤12 动作/≤16s、未知动作 → 整批拒绝；`1000` 映射屏幕最后有效像素
- 敏感确认：模型 `sensitive` 或本地独立风控（发送/删除类控件、回车提交、终端回车、提交/删除快捷键、高风险请求词；计算器回车豁免）；确认方式为确认栏按钮或可信声纹的精确「确认」；`PendingAuth` 绑定任务版本、动作、前台窗口/标题、目标控件、AX 内容指纹（含输入值哈希 → 收件人变化可检出）、TTL 30s、一次性；确认等待期间冻结任务队列；取消/过期/换窗/换目标/换收件人/重复确认全部拒绝
- 隐私窗口（1Password、Bitwarden、钥匙串、Passwords/密码、Wallet/钱包、InPrivate/无痕/隐私浏览）不截屏不读 AX 不调模型；连续流同样门控
- 安全输入框（AXSecureTextField）完全跳过；AXValue 不再作为控件标题发给模型（只本地参与指纹哈希）
- 旁白不进入历史；敏感任务记忆脱敏；记忆/上下文重置与声纹重置使用 epoch 防止在途任务回填或重新校准
- 单实例文件锁 `~/.deepdive/client.lock`；配置数值非法自动回退/夹紧；优雅退出关闭 HTTP/SQLite；悬浮层 paint 异常隔离
- 模型能力缓存：按 endpoint+model 持久化已验证 `json_schema/json_object` 组合；错误分类（仅 400/404/422 降级，401/403 认证失败直接报错，网络/坏 JSON/5xx 不重复上传）
- 请求真正可取消（asyncio task cancel，停止/纠偏/休眠立即中断在途 `/api/plan`）
- 跨线程 UI 安全：`OverlayBridge` 方法检测调用线程，非主线程写入 `SimpleQueue` 并 `QCoreApplication.postEvent(QEvent.User)` 唤醒主线程统一 emit；避免 PySide6 跨线程信号/GC 竞态（真机 SIGSEGV/SIGBUS 修复）；`faulthandler.enable(all_threads=True)`

### 界面与产品化
- 悬浮层：红笔、draw（arrow/line/circle/rect/text/highlight）、Callout（颜色可定制）、标注、Toast、状态胶囊
- 可移动控制条 `ControlBarWindow`：听/休、文字、暂停/继续（状态同步）、停止、结束
- 停止按钮（执行中顶部）、确认栏（确认执行/取消）、文字输入条；全部 `NSWindowSharingNone`，实测不出现在截图中
- 托盘菜单：唤醒/休眠、圈选、文字、清除/停止、查看/恢复记忆、语音朗读开关、设置…、自检、帮助、退出
- 图形化设置面板 `SettingsWindow`（PySide6，托盘 → 设置…）：语音回复、鼠标速度、点击动画/悬停、连续屏幕流开关与间隔、截图最大宽度、JPEG 质量、情景记忆开关、状态胶囊/控制条显示开关；即时写 `CONFIG` + `prefs.json` 并 emit `settings_changed`/`show_status_changed`/`show_control_bar_changed`，控制器 `_apply_runtime_settings` 同步语音状态与屏幕流间隔/停止；`OverlayWindow.set_status_enabled` / `ControlBarWindow.set_bar_visible` 实时显示隐藏；`voice_reply_changed` 反向同步勾选
- 托盘「搜索记忆…」经 `OverlayBridge.request_text_input("查找记忆 ")` → `text_input_prefill` 信号打开文字输入条并预填光标到末尾
- 反馈生命周期：任务结束不清空卡片，按自身时限过期；清除命令清空；确认取消只移除确认卡
- 记忆/诊断/帮助/清除/声纹/朗读命令；自检卡片含版本、网关、权限、端侧语音、声纹、会话/确认、遥测规划 p50
- `.app` 打包脚本 `scripts/build_app.sh`（bundle id `com.deepdive.client`、LSUIElement、权限描述）

### 遥测与任务终态
- 每步记录：capture/context/recheck/plan/gateway_ms/execute/settle + `settle_reason`、`verified`、`frame_source`、`frame_age_ms`、帧号/大小/分辨率、上传字节、progress、动作名、结果
- 任务级：outcome、steps_executed、requests、upload_bytes、error；outcome 区分 `completed / action_failed / verification_failed / stale_observation / rejected_invalid / cancelled / max_steps / model_error / clarified / no_actions / capture_error / not_addressed / awaiting_confirm / private_window_blocked / rejected`
- 遥测不记录正文/截图/音频；超过 `DEEPDIVE_METRICS_MAX_MB`（默认 5MB）轮转 `.1`
- 示例真实冒烟结果：`打开计算器` 1.25s 返回 `open_app Calculator`；红底白字讲解 1.81s 自动补色，`validation_errors=[]`

---

## 4. 配置速查（完整见 `.env.example` / README）

核心：`DEEPDIVE_API_BASE`、`DEEPDIVE_API_KEY`、`DEEPDIVE_MODEL=deepseek-v4-flash`（用户 .env 实际填 `deepseek-v4.1-flash` 系列）、`DEEPDIVE_GATEWAY_URL`、`DEEPDIVE_GATEWAY_TOKEN`
模型/链路：`DEEPDIVE_CONFIRM_TTL=30`、`DEEPDIVE_MAX_STEPS=10`、`DEEPDIVE_JPEG_QUALITY=72`、`DEEPDIVE_IMAGE_MAX_WIDTH=1920`
界面/交互：`DEEPDIVE_SHOW_STATUS=1`、`DEEPDIVE_SHOW_CONTROL_BAR=1`、`DEEPDIVE_VOICE_REPLY=0`、`DEEPDIVE_TTS_VOICE`、`DEEPDIVE_CURSOR_SPEED=1.0`、`DEEPDIVE_CLICK_ANIMATE=1`、`DEEPDIVE_CLICK_HOVER_MS=20`、`DEEPDIVE_HOTKEY_PEN=alt+d`、`DEEPDIVE_HOTKEY_SLEEP=alt+s`、`DEEPDIVE_HOTKEY_TEXT=alt+t`
隐私/记忆：`DEEPDIVE_MEMORY_ENABLED=1`、`DEEPDIVE_MEMORY_DAYS=7`、`DEEPDIVE_PRIVATE_APPS=`、`DEEPDIVE_METRICS=1`、`DEEPDIVE_METRICS_MAX_MB=5`、`DEEPDIVE_DATA_DIR=~/.deepdive`
流/多屏：`DEEPDIVE_DISPLAY_INDEX=0`、`DEEPDIVE_STREAM_ENABLED=1`、`DEEPDIVE_STREAM_INTERVAL_MS=550`、`DEEPDIVE_STREAM_MAX_AGE_MS=700`
其它：`DEEPDIVE_CLIENT_ONLY=1`（start.sh 在客户端进程设置，客户端不拿 API key）；`DEEPDIVE_HF_MIRROR=https://hf-mirror.com`

运行期数据（默认 `~/.deepdive/`，可用 `DEEPDIVE_DATA_DIR` 覆盖）：
`owner_voiceprint.npy`（声纹）、`memory.db`（情景记忆）、`metrics.jsonl(.1)`（遥测）、`planner_caps.json`（模型能力缓存）、`client.lock`（单实例锁）、`.onboarded`（首次欢迎卡标记）、`prefs.json`（设置面板偏好）

---

## 5. 测试体系（179 项）

- `tests/test_core.py`：核心模型/schema/动作校验、控制器流（_make_controller 提供全链路离线 Fake）
- `tests/test_p0.py`：P0 安全：热键、停止/休眠/纠偏竞态、执行器原子性、接管、explain 锁、严格确认/风控/授权绑定
- `tests/test_p1.py`：反馈生命周期（真实 Qt 信号 offscreen）、重采样精度、声纹学习门控、TTS 静音
- `tests/test_p2.py`：规划能力缓存/错误分类、遥测字段、任务终态、记忆保留、metrics 报告
- `tests/test_p3.py`：stale observation、自适应 settle、应用动作本地校验
- `tests/test_p4.py`：稳定半句提前打开 + 撤销 + early_opened 提示
- `tests/test_p5.py`：隐私窗口阻断、AX 安全字段/无值标题、记忆查看/清除、敏感任务脱敏、start.sh env 解析
- `tests/test_p6.py`：休眠/唤醒命令、自检卡片、托盘事件
- `tests/test_p7.py`：声纹重置、运行时语音回复开关、依赖校验
- `tests/test_p8.py`：点击滑行/速度/中断、每任务请求/上传统计
- `tests/test_p9.py`：权限预检、声纹校准 Toast、同位置 hover
- `tests/test_p10.py`：paint 异常隔离、优雅退出资源关闭
- `tests/test_p11.py`：可配置热键、圈选不开麦、进度显示
- `tests/test_p12.py`：帮助/版本化自检
- `tests/test_p13.py`：配置容错夹紧、单实例锁
- `tests/test_p14.py`：遥测轮转、诊断延迟摘要
- `tests/test_p15.py`：截图宽度配置、mock 字体/JPEG
- `tests/test_p16.py`：记忆/声纹 epoch 隔离在途任务
- `tests/test_p17.py`：ScreenStream、控制条、暂停阻断/恢复、结束会话
- `tests/test_p18.py`：`.app` 构建产物/plist/launcher
- `tests/test_p19.py`：多屏坐标换算/执行器原点/AX 归一化/`-D`
- `tests/test_p20.py`：Windows 后端纯函数
- `tests/test_p21.py`：连续流隐私门控、隐私窗口不启动流、HTTP 取消
- `tests/test_p22.py`：暂停状态与控制条同步
- `tests/test_p23.py`：情景记忆按关键词/时间段深度回溯（`查找记忆` 命令、LIKE 转义、保留期、禁用、不调用模型）
- `tests/test_p24.py`：首次权限分步引导、一次性欢迎卡片（`.onboarded` 标记）
- `tests/test_p25.py`：今日用量卡片（`用量` 命令、遥测汇总与估算回退）
- `tests/test_p26.py`：预持久化 prefs（校验/夹紧/优先级）+ 图形化设置面板（即时生效/持久化/托盘/外部同步）+ 控制器运行期应用设置
- `tests/test_p27.py`：状态胶囊/控制条实时显示隐藏（含截图隐藏周期不复活已关闭控制条）、设置面板显示开关信号持久化、文字输入条预填（托盘「搜索记忆…」）
- `tests/test_p28.py`：登录自启 LaunchAgent（plist 字段、优先 .app/回退 start.sh、launchctl bootstrap/bootout、不可写路径失败）+ 设置面板开关（成功 Toast / 失败回滚与提示）
- `tests/test_p29.py`：设置面板语音命令（不误触系统设置/不调用模型）、文字输入条历史 ↑↓ 回溯与草稿恢复
- `tests/test_p30.py`：浅色外观主题（`_surface/_ink` 调色、设置面板开关持久化 + `theme_changed` 广播、设置面板/文字输入条样式实时切换）
- `tests/test_p31.py`：真机观测到的空动作澄清循环修复（`done=false + actions=[]` 立即结束 `clarified`/`no_actions`，不空转 max_steps）+ prompt 第 17 条
- `tests/test_p32.py`：后台线程调用 `OverlayBridge` 信号必须经主线程队列 + `postEvent` 派发（不在工作线程直接 emit）
- `tests/test_p33.py`：工作线程 `hide_overlay/show_overlay` 往返 <0.2s（不再等 300ms 超时），且窗口显隐在 GUI 线程完成
- `tests/test_p34.py`：纯对话回复（`done=true + actions=[] + speak`）弹出 9s「DeepDive 回复」卡片（不只是 3.5s Toast）
- `tests/test_p35.py`：`.app` 入口脚本 `scripts/app_entry.py` 的 env/健康检查辅助函数 + 输入监听器延迟启动/停止保护
- `tests/test_p36.py`：悬浮 UI 避开 Dock/菜单栏（`_screen_insets`、控制条可用区域放置、Toast/状态胶囊绘制坐标）
- `tests/test_p37.py`：DeepDive Hub（动作信号、状态同步/暂停文案/忙碌禁用、外观 auto/light/dark 循环写 prefs、菜单栏下方定位与屏幕边缘夹紧）
- `tests/test_p38.py`：品牌 PNG（新鲸尾 Logo）、统一 Command Dock（提交/预填/Esc/忙碌停止/避让 Dock）、权限模块与权限引导窗口（去授权/已授权/开始使用）、Hub 权限按钮
- `tests/test_p39.py`：Hub 记忆页今日用量统计卡（任务/请求/上传 MB）+ 控制器 `_today_usage_stats/_emit_usage_stats`

测试约定：FakeAudio/FakeExecutor/FakeMemory/FakeTelemetry/FakeScreenStream 在 `_make_controller` 中注入；Qt 测试用 `QT_QPA_PLATFORM=offscreen`；不调用真实桌面/麦克风/剪贴板/付费接口（除手动 smoke）。

---

## 6. 尚未完成 / 已知限制（新会话优先看这里）

1. **真实桌面端到端验收未做**：真实麦克风多人场景、真实 TCC 权限流程、真实多步点击/输入成功率、真实模型视觉定位准确率与 p50/p95 延迟，需要用户实际运行 `./scripts/start.sh` 或 `.app`，看 `~/.deepdive/metrics.jsonl` + `scripts/metrics_report.py`（可用「诊断」卡片）。
2. **不是连续视频 token 通路**：当前是每步最新帧 + 连续帧缓存 + AX + 执行前复核；首步提前仅限「打开已知应用」。真正实时音视频模型接入需要支持视频/音频 token 流的上游模型与协议。
3. **Windows**：`windows_backend.py` 只是实验性（PIL ImageGrab、ctypes 键鼠/剪贴板/窗口、无 UIA 控件树，未在真实 Windows 跑过）；`requirements` 针对 macOS。
4. **`.app`**：`build_app.sh` 生成的是包装本地 checkout + `.venv` 的 launcher bundle（固定 bundle id），移动仓库需重建；独立分发级冻结打包（PyInstaller/py2app）未做。
5. **未与 ChatGPT Skydive 同机定量对比**；模型实际表现依赖 DeepSeek-V4.1-Flash 的视觉定位能力和提示词。
6. **无独立会话历史 UI**：已有图形化设置面板（托盘 → 设置…，`SettingsWindow`）与深/浅外观主题；尚未做单独的会话历史浏览器。
7. **未做**：记忆截图缩略图、多屏幕同时覆盖（当前选择单个 display index）、Windows 安装包。
8. **近期补齐（五轮）**：① 连续流隐私门控读取时立即生效（修时序 flake）；② `查找记忆 <关键词/昨天/最近3天/本周>` 深度回溯；③ `用量` 今日遥测卡片；④ 启动权限分步引导 + 一次性欢迎卡片；⑤ 图形化设置面板（语音回复/鼠标速度/点击动画/悬停/连续流开关与间隔/截图宽度/JPEG/记忆开关；即时生效并持久化 `prefs.json`；菜单项“设置…”）；⑥ prefs 优先级 **进程环境变量 > 面板偏好 > `.env` > 默认值**（`_DOTENV_KEYS` 跟踪 .env 来源，面板改动不会被 .env 默认值压掉）；⑦ 设置面板新增状态胶囊/控制条实时显示开关；⑧ 托盘新增「搜索记忆…」预填文字输入条；⑨ 设置面板新增「登录时自动启动」（`autostart.py` 写 `~/Library/LaunchAgents/com.deepdive.client.autostart.plist`，优先 `open -a dist/DeepDive.app` 否则 `scripts/start.sh`，`launchctl bootstrap/bootout` 尽力而为，失败回滚勾选并 Toast）；⑩ `build_app.sh` 自动同步版本号 + 生成 `AppIcon.icns` + 效率分类；⑪ 「设置面板/显示设置」语音命令打开设置面板；⑫ 文字输入条 ↑/↓ 历史回溯（最近 50 条、去重、保留草稿）；⑬ 深色/浅色外观主题（`CONFIG.light_theme` / `DEEPDIVE_LIGHT_THEME` / prefs；`overlay._surface/_ink/_border` 调色，覆盖卡片/标注/Toast/状态胶囊/停止/确认/控制条/设置面板/文字输入条；`bridge.theme_changed` 实时重绘；模型显式 `bg_color/fg_color` 仍优先）；⑭ 真机运行发现模型澄清回复 `done=false, actions=[]` 会空转到 max_steps（10 次重复上传 + 13s）：现在客户端立即结束为 `clarified`（speak 显示 9s 卡片）或 `no_actions`，并在系统 prompt 加第 17 条要求澄清时 `done=true, actions=[]`；⑮ 修复真机退出/运行中段错误（SIGSEGV/SIGBUS）：`OverlayBridge` 所有方法在非主线程调用时改为入队 + `QCoreApplication.postEvent(QEvent.User)` 唤醒主线程统一 emit，绝不在后台线程直接 emit PySide 信号；主题信号改绑定方法；退出时 `_cleanup` 幂等隐藏窗口 + flush + `os._exit` 跳过 Qt 包装器析构竞态；`faulthandler.enable(all_threads=True)` 便于后续抓线程栈；⑯ faulthandler 定位到 `QTimer.singleShot(15/20, evt.set)` 的临时绑定方法被 PySide 弱引用/跨线程析构导致 SIGSEGV，且连接失效后每次直接截屏都要等满 `hide_overlay/show_overlay` 的 0.3s 超时（`capture_ms≈250–310ms`）——改为 `threading.Timer(...).start()` 纯 Python 唤醒，往返实测约 20ms（省 ~0.25s/步），并移除 `OverlayBridge` 的 `_flush_timer`（只靠 `postEvent` 唤醒）；⑰ `.app` 双击修复（后接 ⑱）：启动器从 bash 包装改为内嵌绝对路径 + `exec` 进 Python（`scripts/app_entry.py`），由同一 PID 运行 Qt/NSApplication 并拉起/复用网关子进程、退出时 `DEEPDIVE_GATEWAY_PID` 清理网关；pynput 热键/鼠标监听延迟 300ms 到 NSApplication 启动后启动（避免首次由 Finder 启动时 pynput Carbon TIS 调用与 AppKit 菜单栏初始化竞态 SIGABRT）；`dist/DeepDive.app` 重建后验证首次 `open` 与重复 `open` 均单实例稳定运行、可拖到 /Applications（ROOT 绝对路径）；⑱ 菜单栏 **DeepDive Hub**（`overlay.DeepDiveHub`）：设计稿 `design/phase0-liquid-glass-v4-iris.*`；执行「Phase 0」：① 暮光紫晶配色（强调色 `#7C5CFF` / `#6A4AE6`，深色文字提亮），新「深潜鲸尾+声纳气泡」Logo（`client/brand.py`，`build_app.sh` 图标同步）；② 外观跟随系统：`CONFIG.appearance`（`DEEPDIVE_APPEARANCE=auto/light/dark`，prefs 持久化），`overlay.theme_is_light()` 读 `QStyleHints.colorScheme()` / `NSApp.effectiveAppearance`，主线程监听 `colorSchemeChanged` 广播 `theme_changed`，设置页「外观　跟随系统 ›」循环切换；③ 统一底部 **CommandDockWindow**（状态声波/输入框/⌥T/休眠/红色停止/避让 Dock），替代旧控制条+文字条+状态胶囊；④ **PermissionGuideWindow** 三步权限引导（实时快照、去授权深链、重新检测、开始使用，`client/permissions.py` + AVFoundation 麦克风状态）；⑤ Hub 重做 Magpie 风格三 Tab（操作/记忆/设置）+ 开关行 + `_SwitchRow` 绘制；⑥ 修复 pynput 在 macOS 26 后台线程调 Carbon TIS 触发 SIGTRAP：`prepare_darwin_keyboard_context()` 主线程预计算缓存 layout context；⑦ 菜单栏状态项专用 `autosaveName="DeepDive"` + 可见位 330（macOS 26 Menu Bar 身份机制）。

---

## 7. 新会话建议工作顺序

1. 先读本文件 + `README.md` + `SKYDIVE_GAP_ANALYSIS.md`；跑基准 pytest 确认 135 passed。
2. 需要真实推进时，先让用户在真机跑 `./scripts/start.sh`，执行 `诊断`、真实任务并查看 `scripts/metrics_report.py`；据真实失败样本修复。
3. 工程化候选：PyInstaller 独立 `.app`；Windows UIA 控件树/实机验证；真正可用的流式音视频模型接入；控制条/设置面板优化；真实模型延迟优化（命中 telemetry p50/p95 后再改）。
4. 改代码后保持：`pytest` 全绿、只增不删既有安全护栏、离线/离屏测试不触碰真实桌面/密钥/付费接口。

---

## 8. 重要约定与坑

- 不要把 `.env`、`models/`、`.venv/`、真实 key 提交到 Git。
- 在测试里 `DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE=''` 屏蔽真实模型；真实 smoke 会消耗 `.env` 中的 token。
- 真实模型 smoke 曾确认：`deepseek-v4.1-flash` 需要 `reasoning_effort: "none"` + `chat_template_kwargs: {"enable_thinking": false}` 才不输出 reasoning_content；规划器已默认携带并按能力缓存降级。
- 本机有 3 台显示器（DELL / 内建视网膜 / U27U3XD）；`screencapture -D` 1/2/3 与 NSScreen/Qt 顺序一致，已实测。
- 截图前 `CGPreflightScreenCaptureAccess()` 预检；悬浮窗口依赖 `NSWindowSharingNone` 不入镜（已实测洋红窗口像素为 0）。
- 新会话若继续用 `git`：仓库是私有 `pwxwmm/DeepDive`，`master` 分支；提交前跑测试并 `git push`。
