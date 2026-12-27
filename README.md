# DeepDive（深潜）

> 全双工语音 + 视觉 + macOS 桌面副驾驶，大脑使用 **DeepSeek-V4.1-Flash**。
> 参考 [QwenDive](https://github.com/SSS-Sunshine/QwenDive) 的端云协同交互范式，为 macOS 重新实现。

- **Deep**：DeepSeek 大模型（OpenAI 兼容 `/v1/chat/completions`，支持图片 + `json_schema` 结构化规划）
- **Dive**：致敬 QwenDive —— 圈选讲解、悬浮卡片、全双工打断/纠偏/排队

## 架构

```text
┌──────────────────────── macOS 客户端 (CPU only) ───────────────────────┐
│  🎙 16kHz 麦克风 → Silero VAD v5 → SenseVoice-Small int8 (中英 ASR)      │
│                        ↘ CAM++ 3 区间自适应声纹锁（只听主人）            │
│  🖥 screencapture → 合成红笔圈选 → JPEG 1920px                          │
│  ♿ Accessibility AX 控件树（归一化 0..1000 坐标）                      │
│  🎨 PySide6 透明悬浮层：红笔 / 珊瑚圈 + 蓝色弯箭头 + 毛玻璃 Callout      │
│  ⌨ Quartz CGEvent 执行：点击 / 输入 / 快捷键 / 滚动 / 拖拽 / 开关应用     │
│  🧠 全双工调度：喊停 barge-in / 实时纠偏 live steering / 任务排队        │
└───────────────────────────────┬────────────────────────────────────────┘
                                │ HTTP  POST /api/plan  (JSON + JPEG)
                    ┌───────────▼────────────┐
                    │ DeepDive Gateway :8151 │  0 GPU · FastAPI
                    │  schema 约束 · 重试 ·   │
                    │  反敷衍讲解兜底          │
                    └───────────┬────────────┘
                                │ OpenAI-compatible API
                    ┌───────────▼────────────┐
                    │ DeepSeek-V4.1-Flash    │  vision + json_schema
                    └────────────────────────┘
```

本地端侧语音模型在 macOS CPU 上运行，**音频不出本机**；只有转写文本、窗口/AX 摘要和截图帧会发给你配置的模型 endpoint。

## 功能

- **全双工语音**：端侧 VAD + SenseVoice（中英混说、AED 过滤音乐/笑声/咳嗽）+ CAM++ 声纹锁（前 2 条真实指令自动校准；`owner ≥0.48` / `uncertain 0.30–0.48` / `stranger <0.30` 拦截）
- **执行中可打断**：
  - 说「停 / 停止 / 取消 / stop」→ 立即急停并释放所有按键
  - 说「不对 / 改成… / 换一个 / 点错了」→ 注入 `live_steering`，下一步立刻纠偏
  - 说「然后打开… / 顺便…」→ 当前任务结束后排队接续
- **圈选讲解（⌥D）**：按住拖动画红笔，截图会合成红笔发给模型；模型返回珊瑚圈 + 箭头 + 悬浮讲解卡片
- **多步任务状态账本**：`plan / completed / next_step`，最多 10 步闭环，内置重复动作卡死检测
- **敏感操作确认**：删除、发送消息、支付、系统安全设置等会先弹卡片，需说「确认」才执行；`Esc` 取消
- **原生 macOS 执行**：`open_app` / `focus_window` / 点击 / 双击 / 右键 / 粘贴输入 / 快捷键 / 滚动 / 拖拽 / 按键保持 / 相对移动

## 快捷键

| 快捷键 | 作用 |
|---|---|
| `⌥D` (Option+D) | 切换红笔圈选模式（同时唤醒麦克风） |
| `⌥S` (Option+S) | 切换唤醒 / 休眠（休眠时不开麦克风） |
| `Esc` | 清除红笔与卡片、停止当前任务 |

托盘图标（菜单栏）左键 = 唤醒/休眠，右键菜单含全部操作与退出。

## 快速开始

环境要求：macOS（Apple Silicon / Intel），Python 3.10–3.13，`ffmpeg` 非必需。

```bash
cd deepdive
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# 编辑 .env，填入你的 endpoint 和 key：
#   DEEPDIVE_API_BASE=https://your-endpoint/v1
#   DEEPDIVE_API_KEY=sk-...
#   DEEPDIVE_MODEL=deepseek-v4-flash
.venv/bin/python scripts/download_models.py   # 下载 VAD / SenseVoice / CAM++ (~255MB)
./scripts/start.sh                           # 启动本地网关 + 客户端
```

### 系统权限（首次运行必须授予）

「系统设置 → 隐私与安全性」中给运行 DeepDive 的终端 / Python 授予：

1. **屏幕录制**：否则 `screencapture` 无法截屏
2. **辅助功能（Accessibility）**：用于 AX 控件树、全局快捷键、鼠标键盘控制
3. **麦克风**：用于语音输入

授权后通常需要重启终端 / 重新运行 `./scripts/start.sh`。

### 使用示例

1. 按 `⌥D`，在屏幕上圈住一个按钮，说：**「讲解一下我圈出来的这个按钮」**
2. 说：**「打开计算器，然后帮我算 128 乘 37」**（多步任务）
3. 执行中途说：**「不对，点左边那个」**（纠偏）；或说 **「停」**（急停）
4. 说：**「打开设置」** 后改口 **「然后打开文本编辑」**（排队接续）

## 配置项（`.env`）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DEEPDIVE_API_BASE` | 空（必填） | OpenAI 兼容 base URL，通常以 `/v1` 结尾 |
| `DEEPDIVE_API_KEY` | 空 | Bearer token；仅网关进程读取 |
| `DEEPDIVE_MODEL` | `deepseek-v4-flash` | 模型名 |
| `DEEPDIVE_GATEWAY_PORT` | `8151` | 本地网关端口 |
| `DEEPDIVE_GATEWAY_URL` | `http://127.0.0.1:8151` | 客户端连接的网关地址 |
| `DEEPDIVE_GATEWAY_TOKEN` | 空 | 可选，客户端/网关共享密钥 |
| `DEEPDIVE_START_AWAKE` | `1` | 1 = 启动即监听；0 = 启动休眠 |
| `DEEPDIVE_VOICE_REPLY` | `0` | 1 = 用 `say` 朗读回复（注意回声） |
| `DEEPDIVE_TTS_VOICE` | 系统默认 | `say -v` 指定音色，如 `Tingting` |
| `DEEPDIVE_VOICEPRINT` | `1` | 声纹锁开关；首次前 2 条指令自动校准 |
| `DEEPDIVE_JPEG_QUALITY` | `72` | 截图 JPEG 质量 |
| `DEEPDIVE_SHOW_STATUS` | `1` | 是否显示右下角状态胶囊 |
| `DEEPDIVE_MAX_STEPS` | `10` | 单任务最大规划步数 |
| `DEEPDIVE_MODELS_DIR` | `./models` | 端侧 ONNX 模型目录 |

声纹档案保存在 `~/.deepdive/owner_voiceprint.npy`；删除该文件即可重新校准。

## 目录结构

```text
deepdive/
├── deepdive/
│   ├── config.py          # .env / 环境变量配置
│   ├── protocol.py        # PlanRequest / StepResult
│   ├── prompts.py         # JSON schema + 系统提示词
│   ├── planner.py         # DeepSeek 流式/结构化调用 + 兜底
│   ├── server/app.py      # FastAPI 网关 (/api/health, /api/plan)
│   └── client/
│       ├── audio.py       # VAD + SenseVoice + CAM++ 声纹 + 采集
│       ├── capture.py     # screencapture + 红笔合成
│       ├── ax.py          # macOS Accessibility 控件树
│       ├── executor.py    # Quartz CGEvent / AppKit 动作执行
│       ├── overlay.py     # PySide6 悬浮层（红笔/卡片/状态）
│       ├── hotkeys.py     # 全局快捷键 (pynput)
│       └── app.py         # 全双工调度 + 托盘 + 主入口
├── scripts/
│   ├── download_models.py # 下载端侧 ONNX 模型
│   ├── start.sh           # 启动网关 + 客户端
│   └── smoke_planner.py   # 真实模型冒烟测试（直连 / 走网关）
├── tests/test_core.py
└── requirements.txt
```

## 自测

```bash
.venv/bin/python -m pytest -q

# 用真实模型冒烟（在 .env 配好 endpoint 后）
.venv/bin/python scripts/smoke_planner.py --direct --text "讲解一下这个界面"
.venv/bin/python scripts/smoke_planner.py --gateway http://127.0.0.1:8151 --text "打开计算器"
```

## 与 QwenDive 的差异

| | QwenDive | DeepDive |
|---|---|---|
| 大脑 | 本地 Qwen4-35B-A3B-FP8（vLLM，2×4090） | DeepSeek-V4.1-Flash API（任意 OpenAI 兼容 endpoint） |
| 平台 | Windows（UIA / SendInput / WASAPI） | macOS（Accessibility / Quartz CGEvent / CoreAudio） |
| 屏幕流 | H.264 AUD over WSS | 本地 HTTP 按步发送 JPEG（本地回环，零公网视频流） |
| 本地快捷动作 | `<20ms` Win32 本地捷径 | 暂未实现（可后续加 AppleScript / Shortcuts） |
| 记忆 / 后台子任务 | SQLite 情景记忆 + PowerShell `bg_subtask` | 路线图（见下） |

## 已知限制 / 路线图

- [ ] 多显示器支持（当前只覆盖主屏）
- [ ] 本地零延迟快捷指令（音量、打开常见应用、滚动等）
- [ ] 情景记忆（SQLite）与 `bg_subtask` 后台子任务
- [ ] 打包 `.app` 与更完善的权限引导
- [ ] Windows 适配层（保持 `client/` 平台接口可替换）
- [ ] 若走远程模型，评估截图压缩（H.264 / WebP）与频率控制

## 致谢

- 交互范式与端侧语音设计参考：[QwenDive (MIT)](https://github.com/SSS-Sunshine/QwenDive)
- 端侧模型：[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) · [Silero VAD](https://github.com/snakers4/silero-vad) · SenseVoice · 3D-Speaker CAM++

## License

MIT
