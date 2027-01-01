# DeepDive 会话交接总结（新会话从这里开始）

> 最后更新：2026-12-31
> 仓库：`<repo>`（GitHub: `pwxwmm/DeepDive`，默认分支 `master`）
> 当前 HEAD：`236c009` (`feat: product polish — one-shot permissions, timeline recovery, session persistence, privacy controls`)
> **当前未提交工作区**：SwiftUI/macOS 现代视觉重构（Overlay 自绘层 + 自绘控件 + 旧样式清理 + SF Symbols + 辅助功能运行态）（不要回退）
> 自动化测试：**273 passed, 1 warning**（StarletteDeprecationWarning）
> 用户最新要求：**把所有页面和任何细节都严格做到 SwiftUI/macOS 现代观感，全部做完再交付。**

---

## 0. 一句话状态

DeepDive 是 macOS 菜单栏桌面协作 Agent（Python + PySide6 + PyObjC/Quartz + sherpa-onnx + FastAPI 本地网关）。核心安全/Agent 内核/功能/打包基线已经建立；产品 UI 正从旧 Magpie/紫色渐变风格迁移到 **Apple SwiftUI/macOS 语义设计语言**。主窗口已完成一轮重构，但任务中的 Overlay 自绘层、旧样式遗留、原生材质/无障碍运行态等尚未全部精修。

## 1. 重要约定（勿丢）

- `.env`、`~/.deepdive/model.json`、Keychain 凭据、声纹文件均敏感：**不读取、不打印、不提交、不放进截图/文档/提交历史**。
- `.env` 与 `models/`、`.venv/`、`dist/`、`build/`、`certs/` 已被 gitignore；不要 `git add -f .env`。
- 当前未提交改动必须保留；禁止 `git checkout -- .`、`git reset --hard`、覆盖用户改动。
- 当前是 **PySide6 实现 SwiftUI 视觉语言**，不是重写为真正 SwiftUI；不能在报告里写成“原生 SwiftUI/Liquid Glass 已 1:1 完成”。
- 用户已授权本轮可 commit/push；但未提交的视觉重构需要先跑全量测试、脱敏复核、确认 diff 后再提交。
- 本地开发版 `/Applications/DeepDive.app` 包装本地 checkout + `.venv`（改 Python 代码重启即生效）；独立发布包由 PyInstaller 冻结生成。
- 项目级 OpenCode 配置在上级目录 `../.opencode/`（默认 Agent 为 `deepdive-lead`，只读评审 `deepdive-reviewer`，Apple 产品审计 `deepdive-apple-designer`，技能 `deepdive-dev`）。
- 当前 `SESSION_HANDOFF.md` 已随仓库公开过：路径使用 `<repo>` 占位，不写本机用户名绝对路径或内部域名。

## 2. 当前工作区与最近提交

HEAD `236c009` 已包含：

- Agent Runtime + 验证子 Agent + 会话持久化
- 一次性本次授权、任务时间线、重试/复制错误
- 3 步首启、按需权限引导
- Keychain 模型凭据、本地隐私清除、按应用隐私名单
- 6 主题/图表/记忆缩略图/扩展图形
- PyInstaller 自包含 `.app`、CI/Release 工作流、模型 SHA-256、Actions SHA 固定

`236c009` 之后用户已补过 README/演示 GIF/Launch Kit 等文档提交（HEAD 之后工作区曾有 `b39293a` 等）。

当前未提交文件（2026-12-31 视觉重构）：

```text
 M SESSION_HANDOFF.md              # 本交接文档
 M deepdive/client/app.py          # 接入 macOS 辅助功能/外观变化通知
 M deepdive/client/overlay.py      # SwiftUI 风格控件/QSS/布局/交互 + Overlay 自绘层/自绘控件语义化 + SF Symbols
 M deepdive/client/themes.py       # graphite 主题改为 macOS system blue 强调色
 M tests/test_p30.py               # 语义 surface/window 颜色断言
 M tests/test_p37.py               # Hub 浅色卡片改为语义 token 断言
?? deepdive/client/apple_style.py  # Apple 语义色板 + QSS + 辅助功能状态（Reduce Motion/Transparency/Contrast）
?? docs/DESIGN.md                  # 设计计划、参考 skill、已实现语言、验证与遗留项
?? tests/conftest.py               # 公共 fixture：每个测试前后复位辅助功能全局状态
?? tests/test_p53.py               # 语义 token、无渐变、数值控件、Settings 几何等回归
?? tests/test_p54.py               # Overlay 自绘层/自绘控件语义像素、无旧色/无渐变、spotlight 半透明、SF Symbols 回归
?? tests/test_p55.py               # Reduce Motion/Transparency/Contrast、Hub 动画降级、无 AppKit 回退回归
```

## 3. 常用命令

```bash
cd <repo>

# 全量离线测试（期望 273 passed）
QT_QPA_PLATFORM=offscreen DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' \
  DEEPDIVE_VOICE_REPLY=0 .venv/bin/python -B -m pytest -q -p no:cacheprovider

# 开发包（包装本地 checkout）
./scripts/build_app.sh
open /Applications/DeepDive.app

# 独立自包含包
.venv/bin/python -m pip install -r requirements-build.txt
./scripts/build_release.sh
./dist/DeepDive.app/Contents/MacOS/DeepDive --deepdive-selfcheck

# 本地 ad-hoc 签名验证（正式签名/公证需 Apple Developer 证书）
bash scripts/sign_macos_app.sh dist/DeepDive.app -
bash scripts/package_dmg.sh dist/DeepDive.app /tmp/DeepDive.dmg

# 重启本地 App（务必先确认当前运行进程）
pkill -f "DeepDive.app/Contents/MacOS/DeepDive" || true
pkill -f "uvicorn deepdive.server.app:app" || true
sleep 1 && open -n /Applications/DeepDive.app
```

切换 SwiftUI 视觉主题可通过 `CONFIG.theme_name='graphite'`（系统蓝强调色）测试；当前 `config.py` 默认仍是 `violet`，是否把默认改为 `graphite` 待产品决定。

## 4. 已完成的重大能力（2026-12-30 ~ 12-31）

### 4.1 产品内 Agent Runtime（`deepdive/agent/`）

- `profiles.py`：`chat / view / control / verify` 能力 Profile。
- `policy.py`：有序、最后匹配优先权限引擎（默认 `ask`，`allow/deny/ask`）。
- `tools.py`：ToolRegistry + ToolSpec/ToolResult。
- `runtime.py`：`begin_run → authorize → call → delegate → finish_run`；工具处理器内再次校验动作；`overlay.render` 强制 annotate；禁止只读子 Agent 再委派；终态/取消 run 不可再授权；等待子 Agent 有 30s 超时并记录 `run_timeout`。
- `verifier.py`：只读本地观察验证；新鲜动作前基准帧；点击 ROI 为 ±150/±160，拖拽包围盒，键盘/滚动/无坐标输入/打开应用使用内容区 ROI `(25,120,975,920)`；`wait/release_all` 不要求视觉变化；ROI 为空返回 unverified，绝不回退全屏；`completed_unverified` 显式终态。
- `session.py`：脱敏事件、边界保护（最多 200 runs / 600 events）、checkpoint、`compact_messages` 保留 system/job/subagent；可选本地 SQLite `agent_sessions.db`，只持久化字段白名单，崩溃残留 `running` 恢复为 `crashed_incomplete`；隐私清除会清空持久化会话。
- Controller 接入：特殊/停止/休眠/挂断/Esc/校验失败都会收尾 run；worker 异常收尾 `error`；`_run_task` 重入先收尾旧 run。

### 4.2 隐私 / 安全 / 结果真实

- `uncertain` / 会议旁白在**截图、AX、模型请求之前本地拦截**（`not_addressed_local`）。
- `chat` 模式纯文本 `/api/chat`；桌面指令在本地拦 `mode_blocked`，可点击 Hub 时间线“允许本次操作/看屏”或说对应口令，仅授权当前一次、不改保存模式；view 请求需要更高权限时会提示。
- 对话模式不看屏、不请求权限；模式命令「对话模式 / 看屏模式 / 操作模式 / 切换到操作模式」。
- 3 步首启欢迎卡 + 缺模型只打开模型设置页；进入看屏/操作/圈选/一次性授权时才按需弹出权限引导；麦克风首次语音时申请。
- 声纹 extractor 缺失返回 `unavailable`；`is_strict_confirm` 只信任 `owner/text`，`disabled/unavailable` 均 fail-closed，只能按钮确认。
- 敏感操作提示不提前播报模型“已提交”；执行前验证确认绑定；`model_sensitive` 即使无动作也脱敏并丢缩略图。
- 停止/休眠/挂断/双重 Esc/切换模式离开 control/确认校验失败都会取消并收尾 Agent run。
- Keychain 保存模型 API Key（stdin 写入不进 argv）；`model.json` 不下明文；缺文件/损坏 JSON 回退 Keychain；`/api/model` 返回真实凭证存储与 source。
- 隐私名单：内置密码管理器/钱包/无痕窗口 + 设置 → 通用“额外隐私应用”（逗号分隔，prefs 持久化，即时生效）；清除全部本地数据两步确认清记忆/缩略图/遥测/会话/声纹，保留 Keychain 与模型配置。
- 模型下载 `scripts/download_models.py` 固定 4 份 SHA-256，不匹配删除并报错。
- GitHub Actions 全部固定 commit SHA；release workflow 有签名/公证脚本、临时凭据 always 清理、无 secrets 只出 unsigned artifact 不创建 release；`packaging/entitlements.plist` 含 `com.apple.security.device.audio-input`。
- 尚未真正 Developer ID 签名/公证（用户暂无证书）；正式签名后仍需干净机器 + 麦克风/TCC 真机回归。

### 4.3 产品功能与恢复

- 任务时间线：Hub 操作页显示脱敏运行事件（开始/需确认/权限/工具/验证子 Agent/已验证或未验证终态），不包含指令正文或截图。
- 时间线按钮：被对话模式拦截显示一次性授权；可重试/失败/未验证显示“重试最近任务”和“复制错误”（脱敏）；任务运行时间线实时刷新。
- 记忆：SQLite + 可选本地缩略图（默认关闭）、逐条删除、清空时清理缩略图；Hub 空状态居中。
- 多图表：任务趋势 / 结果分布 / 规划 p50 延迟 / 上传流量。
- 扩展绘制：arrow/double_arrow/line/circle/ellipse/rect/triangle/diamond/star/check/cross/badge/spotlight/polyline/freehand/text/highlight。
- 6 主题：graphite/violet/sage/ocean/sand/rose（graphite 现在用 macOS system blue `#007aff/#0a84ff`；默认仍是 violet）。
- 无障碍：自绘按钮全部取消 `NoFocus` → StrongFocus；焦点环；App 级 `Cmd+,` / StandardKey.Preferences；菜单栏右键“设置”快捷键；点击/键盘焦点模式。

### 4.4 自包含构建 / GitHub

- `DeepDive.spec`：PyInstaller onedir + BUNDLE；打包 Qt/PyObjC/sherpa-onnx/PortAudio/FastAPI/模型/图标。
- `scripts/frozen_entry.py`：冻结入口，`--deepdive-gateway` 启动 gateway 子进程，`--deepdive-selfcheck` 验证模块+文件；已实测复制到任意临时目录自包含运行（438MB，含模型）。
- `scripts/app_entry.py` 支持 frozen 与原开发模式；gateway 子进程不向客户端传 API Key。
- `.github/workflows/ci.yml`：离线全量测试。
- `.github/workflows/release.yml`：tag `v*` / 手动触发，构建 arm64 `.app`、模型缓存、可选 Developer ID 签名 + notarize + staple DMG/ZIP + SHA256SUMS + Artifact + 仅签名 tag 创建 Release。
- 文档：`docs/RELEASE.md`、`docs/AGENT_RUNTIME.md`、`docs/DESIGN.md`；中英文 README 已多次同步。

## 5. 本轮 SwiftUI/macOS 视觉重构状态

### 5.1 参考的开源设计 skills / 资料

已查证（star 为查询时）：

| 来源 | Stars | 用途 |
|---|---:|---|
| `daveebbelaar/bama` → `skills/design/mac-design` (`SKILL.md`/`settings.md`/`design-rules.md`) | 2,378 | 主要依据：Apple 8 原则、Settings 工具栏 tabs + Grouped Form、无初始焦点、字号/间距/语义色/材料/无障碍 |
| `github/awesome-copilot` → `skills/macos-golden-gate-design` | 42,574（整仓库） | 少嵌套卡片、内容面平静、材质克制、清晰 pane 边界 |
| `ceorkm/macos-design-skill` | 185 | macOS 设计系统 token/布局 |
| `Fanch-hui/Apple-design` → `macos-design` | 12 | 中文精确字号/间距/颜色/检查清单 |
| `al1h3n/apple-skills` | 5 | HIG/Liquid Glass 规则 |
| `time-attack/ada-swiftui-design` | 3 | Award 级工艺清单 |

仅借鉴规范，不复制代码；完整来源与设计计划记录在 `docs/DESIGN.md`。

### 5.2 已完成的视觉改造（未提交）

- `deepdive/client/apple_style.py`：
  - 语义 tokens：window `#f5f5f7/#1c1c1e`、surface `#ffffff/#2c2c2e`、surface2 `#f2f2f7/#3a3a3c`、label hierarchy `#1d1d1f/#f5f5f7`、secondary `#6e6e73/#a1a1a6`、separator、hover/pressed/selection/accent 派生。
  - QSS bundles `control/hub/call/dock/permission` 追加在旧样式之后覆盖；无渐变、最小字号 10px、13px 正文、6pt 控件圆角、10pt 分组卡、14pt 浮层。
- ControlCenter：
  - 820pt 紧凑宽度/三页内容高度 `(452,676,580)`，min 760×440；工具栏 tabs（模型/通用/状态）随窗口标题切换；无初始焦点环（showEvent 将焦点给窗口）。
  - 分组 Form 布局、字体字号提升、按钮/输入框语义样式、危险操作二次点击、API Base 去掉 `/chat/completions` 且不换行、滚动条现代细轨（无箭头线按钮）。
  - 顶栏图标仍是 Unicode `↻`/`⚙`（不是 SF Symbols，待做）。
- Hub：
  - 半透明中性 Popover、分段 tabs、分组区、实心 accent 主按钮；combos 用细线 chevron 资源（无原生方形箭头）；滚动条细轨；空记忆居中；时间线按钮/重试/复制。
- Modern numeric field `_NumberField`：
  - `QDoubleSpinBox` 隐藏原生双三角箭头，圆角统一表面 + 右侧 `−` / `+` 独立步进按钮；支持范围/步长/小数/后缀/value/valueChanged；accent 焦点边框；边界按钮禁用；旧 SettingsWindow 也替换。
- Toggle `_ToggleSwitch`：开启态改用当前 accent（石墨系统蓝），不再黑/白反色。
- Call / Dock / Permission / TextInput：中性材质、系统红/绿/橙、accent 按钮、无旧紫色渐变；Call showEvent 重新应用主题（修复隐藏期间切主题旧 QSS），TextInput 中性材质 + accent focus ring。
- 已离屏渲染检查（浅/深）：ControlCenter 模型/通用/状态、Hub 操作/记忆/设置、Call、Dock、PermissionGuide、TextInput。最新数字字段截图观感明显现代化。
- **Overlay 自绘层语义化（已提交到工作区）**：`_surface/_ink/_border/_accent` 统一读 `apple_style.tokens`（中性 `#ffffff/#2c2c2e`，不再带主题紫调）；新增 `_semantic/_on_color/_surface2/_ink_soft/_overlay_fill`；`STATUS_COLORS` 改为 `status_color()`（系统绿/橙/红/灰 + 主题 accent）；状态胶囊、Callout 卡片（accent 圆环+箭头）、Annotation、Toast、红笔/绘制（系统红、语义 scrim）、Hint、`StopButtonWindow`、`ConfirmBarWindow`（accent 确认 + 中性取消）、`ControlBarWindow`（系统红停止、橙暂停、可读前景）全部改语义色。
- **窗口内自绘控件语义化**：`_ToggleSwitch`、`_TrendWidget`（标签 8→10px）、`_WaveWidget`、`_ActionTile`、`_ValueRow`、`_ListRow`、`_SwitchRow` 使用语义 token（accent 轨道、inset 底、中性 hover/pressed、危险行系统红）。
- **旧样式单一来源**：Call/Dock/Hub/Permission、ControlCenter 与旧 `SettingsWindow` 的 per-mode 渐变/硬编码 QSS 块全部删除，只保留 `apple_style.qss(...)` + 少量动态规则（combo 箭头资源、hub item view）；`overlay.py` 已无 `qlineargradient/qradialgradient`；Permission/CC 状态点颜色读 token。
- **评审修复（P1）**：`_semantic()` 现在解析 `rgba(...)` token（`_token_color`），`scrim` 恢复约 40% 半透明；spotlight 之前因 `QColor("rgba(...)")` 无效变成纯黑遮罩，已修复并加像素回归。
- **长文本边界（验证后修复）**：`_fit_wrapped_text()` 让 Callout 正文（240pt 上限）与 Toast（屏幕内上限）用省略号截断而不是静默裁切；状态胶囊用 `Qt.ElideRight` 单行省略，不再跑出屏幕左侧；新增 `test_long_text_is_elided_and_stays_within_bounds`。Hub 时间线/CC 网关状态色改为读 token（移除最后 2 处硬编码 `#34c759/#30d158/...`）。
- **状态矩阵验证**：6 主题 × 浅/深 × 6 状态（运行中/确认/静音/空/错误/长文本）× Overlay/Hub/CC/ConfirmBar/ControlBar/Call/Dock/StopButton 共 516 张离屏图，自动像素与几何断言 0 问题（临时目录，未入库）。
- **已验证但未支持（如实记录）**：
  - 系统字号动态缩放：Qt 无 macOS 字号信号（`QStyleHints` 仅 `fontSmoothingGamma`），主要文本用固定 px（QSS/`_ui_font`），把 app 字体调到 22pt 后 Hub 标签仍为 10/11/15px、窗口仍 356×480；仅未显式设字号的少数标签跟随 app 字体。
  - 原生材质 / Liquid Glass：仓库无 `NSVisualEffectView`/`NSGlassEffectView`/`setMaterial` 引用；Hub/Call/Dock/Overlay 是 frameless `WA_TranslucentBackground` + rgba token 近似（0.96/0.86/0.78），Reduce Transparency 下变不透明。
- **SF Symbols**：`_sf_symbol_pixmap()`（`NSImage.imageWithSystemSymbolName` → PNG → 着色 QPixmap，失败返回 None）；ControlCenter 顶栏 `↻`/`⚙` 用 `arrow.clockwise`/`gearshape`，带 Tooltip + 可访问名称 + `sfSymbol` 属性，非 macOS 回退文本字形。
- **辅助功能运行态**：`apple_style.set_accessibility(...)` 缓存 Reduce Motion / Reduce Transparency / Increase Contrast；`refresh_accessibility_settings()` 通过 `NSWorkspace` 读取；`app.py` 启动读取并监听 `NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification` + `colorSchemeChanged`。Reduce Motion 下 Hub 显示/隐藏无动画；Reduce Transparency 下 overlay surface 与 `window_alpha/surface_alpha/control_alpha` 变不透明；Increase Contrast 下文字/分隔线/描边加强。
- **本轮新增测试**：`tests/test_p54.py`（自绘层/控件像素、无旧色/无渐变、窗口样式无旧紫/渐变、SF Symbols）、`tests/test_p55.py`（三个辅助功能开关与 Hub 动画降级）；`test_p30/test_p37` 更新为语义断言。全量 **273 passed**（评审后新增 spotlight 半透明遮罩、token 解析、长文本省略/边界、SF Symbols 回退、无 AppKit 回退等回归）。

### 5.3 剩余事项（本轮已完成 1~4 的代码部分，以下为仍待做）

1. ~~Overlay 自绘层重构~~ ✅ 已完成（见 §5.2）。
2. ~~旧 `_apply_theme` 渐变清理 / `SettingsWindow` 隔离~~ ✅ 已清理并注释为兼容测试保留；`TextInputWindow` 已中性材质；旧 `SettingsWindow` 不再拼接 control bundle（仅保留自身 token 样式）。
   - ~~ControlCenter 切换标签重置用户手动拉高窗口~~ ✅ 已修：当前高度与上一页默认高度不同时视为用户调整，切页保持该高度（`test_p53` 回归）。
3. ~~SF Symbols 替换 CC 顶栏图标~~ ✅ 已完成。**仍未做**：真实 `NSVisualEffectView`/Liquid Glass 材质（当前是 Qt 半透明近似，文档已如实写明，非原生 SwiftUI）。
4. ~~Reduce Motion / Reduce Transparency / Increase Contrast 监听与降级~~ ✅ 已完成。**仍未做**：
   - 系统字号/动态字体缩放（Qt 当前固定 px 尺寸，未跟随 macOS 文字大小）；
   - 全量 VoiceOver 标签/角色/顺序、Tab 焦点顺序、Esc/Return 语义在真实 mac 验证（离屏无法验证 VoiceOver）；
   - Call/Dock 无显隐动画，Overlay 无需降级；已确认仅 Hub 有动画。
5. **截图审计矩阵**：已离屏抽检 Overlay（浅/深）、CC 通用/状态（graphite/violet × 浅/深）、Hub 操作（graphite/violet × 浅/深）、Call/Dock/Permission/TextInput（浅/深）；**仍未做**：6 主题全量 × 全部状态（运行中/确认/静音/空/错误/长文本）、真机 Retina 1x/2x、多显示器、刘海避让、焦点环、减少透明度真机目视。
6. **发布前剩余项（不阻塞 UI 本轮但记着）**：
   - 没有 Apple Developer 证书，正式签名/公证/真实干净机器麦克风+TCC 回归尚未执行；`packaging/entitlements.plist` 已含 audio-input。
   - Windows 适配暂缓；不触碰。
   - 模型/运行时未做原生流式 tool calling/AEC（已有 ROI 视觉验证边界、ToolSpec timeout 仍非硬取消等低风险项）。
7. **提交与 CI**：本地已提交 `f6ffd81`、`5c54c38`、`7d33a76`（及后续 P3 提交），工作区干净；**origin/master 尚未同步（push 被本机工具权限拦截）**。CI 失败根因已修：`ci.yml` 先在仓库创建 `.venv`（修 `test_p18`），`_make_controller` 固定 `start_awake=True`（修 6 个 test_p4/test_p6 对本机 `.env` 的依赖）；在无 `.env` 的干净 clone 中模拟 CI 结果为 273 passed。push 后需看 GitHub Actions 实际转绿。

## 6. 关键文件地图

- `deepdive/client/apple_style.py`：**新增** SwiftUI 语义 tokens + QSS bundles + 辅助功能状态（Reduce Motion/Transparency/Increase Contrast）。
- `deepdive/client/overlay.py`：Hub、ControlCenter、Call、Dock、PermissionGuide、TextInput、OverlayWindow 及其自绘层；`_NumberField`、`_ToggleSwitch`、`_TrendWidget`、`_WaveWidget`、`_ActionTile`、`_ValueRow`、`_ListRow`、`_SwitchRow`；`_sf_symbol_pixmap()`、`refresh_accessibility_settings()`。
- `deepdive/client/themes.py`：6 套 Palette（graphite accent 改 system blue）。
- `deepdive/client/app.py`：Mode/权限门控、Agent Runtime 接入回调、时间线事件、一次性授权/重试、会话持久化启用、隐私清除、窗口/菜单/快捷键创建、系统外观/辅助功能变化监听。
- `deepdive/agent/`：Runtime/Profile/Policy/Tool/Session/Verifier。
- `deepdive/client/memory.py`、`capture.py`、`audio.py`、`config.py`、`keychain.py`、`server/app.py`、`metrics.py`：见 §4。
- `scripts/`：`build_release.sh`、`frozen_entry.py`、`sign_macos_app.sh`、`package_dmg.sh`、`notarize_macos.sh`、`download_models.py`。
- `tests/test_p45.py` ~ `test_p55.py`：最近回归（Agent runtime/verifier/一次性授权/持久化/隐私名单/Apple 样式/Overlay 自绘层/SF Symbols/辅助功能运行态）。
- `docs/DESIGN.md`、`docs/RELEASE.md`、`docs/AGENT_RUNTIME.md`：设计来源/发布/运行时说明。

## 7. 新会话建议起点

1. 读本文件 + `docs/DESIGN.md`；运行全量测试确认 **273 passed**；`git status --short --branch` 查看未提交的 12 个文件（不要覆盖/回退）。
2. 剩余优先项：§5.3 第 4 项的 **系统字号/动态字体缩放**、**真机 VoiceOver/Tab/Esc**；第 5 项 **6 主题全量截图矩阵与真机 Retina/多显示器/刘海/减少透明度**。
3. 每改一类界面：
   - 离屏渲染 light/dark + 至少 graphite/violet 截图检查；
   - 添加/更新视觉/交互回归（p53/p54/p55/p30 等）；
   - 全量 273 项测试保持绿。
4. 提交前：更新 `README.md` / `README.zh-CN.md` / `docs/DESIGN.md`（如实写 SwiftUI-style Qt，不写原生 SwiftUI 1:1）；复查 `git diff --stat` 与 `deepdive-publish-guard` 脱敏扫描；用户已授权时可 commit/push，但注意 `.env`/本机配置/模型绝不能被 add。
5. 不要重启或杀死用户正在运行的 App，除非先确认/用户允许；偏重离屏验证。
