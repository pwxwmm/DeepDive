# DeepDive 会话交接总结（新会话从这里开始）

> 最后更新：2026-12-30 晚 · 仓库 `/Users/jw/opencodes/core_pro/deepdive`
> 当前 HEAD：`fb411fd` + **大量未提交工作区改动**（不要回退）
> 自动化测试：**199 passed, 1 warning**（StarletteDeprecationWarning）
> 当前运行：`/Applications/DeepDive.app` 客户端 PID 60252，本地网关 `:8151` PID 60254
> 独立评审目录：`/Users/jw/opencodes/core_pro/DeepDive-Review-20261230/`（`REPORT.md`、`offline_review.py`、`observations.txt`、`images/`）

---

## 0. 一句话状态

DeepDive 已从“能跑的原型”打磨到：暮光紫鲸尾图标 + 原生 DeepDive.app 身份 + 菜单栏右键菜单 + Magpie 风格 Hub/控制面板 + 语音通话模式 + 模型配置/自动拉取模型列表 + 一批隐私/状态一致性 bug 修复。仍有若干发布前遗留项（见 §5）。

## 1. 重要约定（勿丢）

- `.env` 有真实 endpoint/key，**被 gitignore，绝不提交/外传**。
- 用户已通过控制面板配置模型服务，持久化在 `~/.deepdive/model.json`（权限 `0600`，含 API Key，**不要打印/提交**）；当前模型 `deepseek-v4.1-flash`，`/api/models` 实测可拉到 16 个模型。
- 测试/离线运行：`QT_QPA_PLATFORM=offscreen DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' DEEPDIVE_VOICE_REPLY=0 .venv/bin/python -B -m pytest -q -p no:cacheprovider`
- 工作区未提交改动都很重要：不要 `git checkout -- .` 或覆盖 `SESSION_HANDOFF.md` 之外的评审文件。
- `/Applications/DeepDive.app` 仍是**包装本地 checkout + .venv** 的 launcher（`Contents/lib -> 仓库/.venv/lib`、`Contents/pyvenv.cfg`）；不要移动仓库目录。
- 改 Python 代码后重启 app 即可生效（app 直接运行仓库源码）；改 launcher/图标/Info.plist 才需要重新 `./scripts/build_app.sh`。

## 2. 常用命令

```bash
cd /Users/jw/opencodes/core_pro/deepdive

# 全量离线测试（期望 199 passed）
QT_QPA_PLATFORM=offscreen DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' \
  DEEPDIVE_VOICE_REPLY=0 .venv/bin/python -B -m pytest -q -p no:cacheprovider

# 构建并安装到 /Applications/DeepDive.app（默认直接输出到 Applications，不再保留 dist 重复副本）
./scripts/build_app.sh
open /Applications/DeepDive.app

# 重启（避免旧 gateway 加载旧代码）
pkill -f "DeepDive.app/Contents/MacOS/DeepDive" || true
pkill -f "uvicorn deepdive.server.app:app" || true
sleep 1 && open -n /Applications/DeepDive.app

# 独立评审离线复核
.venv/bin/python -B /Users/jw/opencodes/core_pro/DeepDive-Review-20261230/offline_review.py "$PWD"

# 调试环境变量
DEEPDIVE_SHOW_HUB=1       # 启动显示 Hub
DEEPDIVE_SHOW_CALL=1      # 启动进入语音通话
DEEPDIVE_SHOW_CONTROL=1   # 启动打开控制面板模型页
DEEPDIVE_SHOW_PERMISSIONS=1
```

菜单栏交互：左键鲸尾图标开/关 Hub；右键原生菜单「打开 Hub / 控制面板 / 退出 DeepDive」。Hub 顶部右侧有可见的「控制面板」按钮。

## 3. 本轮已完成的主要改动

### 3.1 品牌与打包
- `brand.py` 改为读取静态资产 `deepdive/client/assets/{DeepDive.png,DeepDiveTemplate.png,DeepDive.icns}`；菜单栏使用单色 `DeepDiveTemplate.png`。
- 新增满版方形图标源 `design/logo/DeepDive-app-icon.svg`，重新生成 `design/logo/DeepDive.icns` 与 `DeepDive-macOS.png`，解决 macOS 26 Finder 灰色底板外框问题。
- `scripts/build_app.sh` 重写：
  - 编译原生 Mach-O launcher（进程内加载 libpython，**不再 exec 到 Homebrew Python.app 桩**），修复 RunningBoard/`MenuBarAgent` pid version mismatch、菜单栏状态项不显示、TCC 识别成 Python.app 的问题；现在 `bundleID=com.deepdive.client`、`DeepDive.app`。
  - 生成 `Contents/pyvenv.cfg` + `Contents/lib` symlink。
  - 默认直接构建到 `/Applications/DeepDive.app`（指定目录或 `DEEPDIVE_NO_INSTALL=1` 才输出 dist），避免 Spotlight 出现两个 DeepDive.app。
  - 图标直接复制 `DeepDive.icns`，不再 Pillow 绘制。

### 3.2 菜单栏 / Hub / UI
- 原生菜单栏支持右键菜单：打开 Hub / 控制面板 / 退出 DeepDive；托盘回退也有同样菜单。
- Hub（356px 紧凑 Magpie 风格）：
  - 副标题从「桌面副驾驶」改为「看屏 · 对话 · 动手」。
  - 顶部右侧新增「控制面板」按钮；设置列表含 模型配置 / 权限与设备 / 控制面板 / 自检状态 / 使用帮助 / 退出。
  - 快捷卡片 `_ActionTile`（主标题 + 快捷键两行层级）；声纹/主题/列表行使用统一自绘。
  - 「今日概览」卡片：今日任务/请求/上传 + 近 7 天任务趋势柱图 + 状态驱动声音波形 + 快捷操作栏（休眠/唤醒、暂停/继续、停止、结束）。
  - 所有主要按钮加入 `:pressed` / `isDown()` 按下反馈（Dock、Hub、Call、控制面板）。
  - 底部 Dock 隐藏后 `⌥T` 仍会临时弹出输入条，提交/Esc 后自动隐藏。
  - 静音状态统一：Call「通话已静音」、Hub「已静音/取消静音」、Dock「唤醒」。
- 控制面板 `ControlCenterWindow` 严格参考 Magpie 重做：
  - 去掉侧边栏；隐藏标题栏文字/全尺寸顶栏；左上单色鲸尾标志+DeepDive、中间白色胶囊 Tab（模型/通用/状态）、右上刷新/设置图标。
  - 中性 Magpie 色系：浅色 `#f5f5f7/#fff/#e5e5ea/#1d1d1f/#86868b`，深色 `#1c1c1e/#2c2c2e/#3a3a3c`；黑白开关、黑底主按钮、白色胶囊按钮，无紫色渐变控件。
  - 模型页：Magpie Providers 风格服务行（图标/名称/域名·模型/绿点/脱敏 Key/箭头）+ 白卡片表单；接口地址与模型名称均为可编辑下拉（内置预设），表单右列统一 438px 完全对齐；API Key 显示/隐藏；底部状态+重新读取/保存并应用紧贴卡片。
  - 通用页单张全宽白卡片 13 行（开关/选择器/数值）；状态页单张白卡片显示版本、网关、当前模型、API Base、系统权限。
- 首次启动缺模型时只弹「需要配置模型」并触发打开控制面板，不再弹「已就绪」或写 `.onboarded`。

### 3.3 语音通话模式（Call）
- 新增 `CallWindow` 通话气泡：计时、实时字幕、静音/挂断、文字输入、状态更新。
- 新增 `/api/chat` 纯文本快速路径（不截屏/不读 AX），聊天记录维护在 `call_chat_history`。
- 通话桌面路由 `call_needs_vision()` 收窄：普通聊天/否定句走 `/api/chat`；明确桌面动作/看屏请求才走 plan（修复「什么是搜索引擎？」「不要打开任何应用，只讲原理」「如何保存体力？」误触发看屏）。
- 朗读中可打断（声纹已校准按主人声纹；否则能量门限），`AudioEngine.set_speaking()`。
- 已修：
  - 清除记忆同时清空 `call_chat_history`。
  - 挂断无条件清空队列/取消在途任务，迟到回复不朗读/不写历史、任务终态 cancelled。
  - 通话聊天不再双写 task 遥测（概览任务/请求数不再翻倍）。
  - 敏感操作确认前不再 Toast/朗读模型给的「已经提交」类文本，统一提示等待确认。
  - 控制面板从通用切回模型会刷新 `/api/model`；登录自启按最终状态判断不再误报失败。

### 3.4 模型配置与模型发现
- 网关新增：
  - `GET /api/model`（脱敏返回配置、Key hint、source）
  - `POST /api/model`（保存 `model.json` 0600、热更新 `CONFIG.api_base/api_key/model`、重置 planner capability cache）
  - `POST /api/models`（代理请求供应商 `/models`，支持传表单里的 api_base/api_key，或回退已保存 key；规范化 `/chat/completions`、错误脱敏）
- 控制面板模型页：
  - 新增「获取模型」按钮；
  - 在 API Base/API Key 输入框 `editingFinished` 后自动拉取（后台线程 + Qt Signal 回 UI）；获取后填充模型下拉并保留当前模型；显示「正在获取…」「已获取 N 个模型」/错误。
- 后台模型配置 `config.py` 新增 `model_config_path/load_model_config/apply_model_config/save_model_config`；网关启动时 apply。
- 当前实测：`POST /api/models` 返回 16 个模型，含 `deepseek-v4.1-flash`。

### 3.5 新增测试
`tests/test_p40.py`（call UI/chat/barge-in）、`test_p41.py`（模型配置 API + 窗口）、`test_p42.py`（右键判定）、`test_p43.py`（评审修复回归）、`test_p44.py`（`/api/models` + 下拉拉取）；修改了 `test_p18/p39`。当前 **199 passed**。

## 4. 评审目录与已验证但仍未处理的问题

`/Users/jw/opencodes/core_pro/DeepDive-Review-20261230/REPORT.md` 有完整证据与优先级分析（包含 14 组离线观察与界面截图）。仍遗留：

1. **会议旁白/未被叫到仍先抓屏上传**：`addressee_hint=uncertain` 时仍发送截图/AX 给模型，模型再 `not_addressed`；本机遥测 116 个带 gateway_ms 的看屏步骤里 52 个最终 not_addressed（口径不是误唤醒率，但截图已上传）。建议先本地/文本地址判断或更严格门控。
2. **动作后验证与 completed 语义**：点击等动作返回成功但界面未变时 `verified=False` 仍能 `completed`；需要 AX/截图复核或显式标记未验证。
3. **声纹模型缺失 fail-open**：`AdaptiveVoiceprintLock.evaluate` 在 `enabled=True` 但 extractor 缺失时返回 `disabled`，`is_strict_confirm("确认","disabled")` 为 True；发布前需要明确安全策略（缺模型时提示/拒绝或 UI 显式说明）。
4. **对外发布形态**：`.app` 仍依赖仓库 `.venv` 绝对路径；ad-hoc linker-signed（`Info.plist` 未绑定、无 Team ID/Sealed Resources），无公证/自动更新；API Key 存 `model.json` 而非 Keychain；无脱敏诊断包导出；需要独立打包 + 正式签名 + Keychain + 真机回归门禁。
5. **语音质量**：仍是停顿切句→ASR→模型→`say` 轮次式，打断依赖声纹/能量门限，没有系统 AEC；离真正电话式低延迟实时语音仍有差距。
6. **仓库仍未提交**：所有上述改动都在工作区未 commit；`SESSION_HANDOFF.md` 本轮已重写；需要时再确认 diff 后提交。

## 5. 关键文件地图（本轮改动）

- `deepdive/client/app.py`：控制器（call 模式、路由、挂起/挂断、模型配置回调、菜单栏右键、主入口）
- `deepdive/client/overlay.py`：Hub、CallWindow、ControlCenterWindow、Dock、PermissionGuide、自定义按钮/开关/趋势/波形、主题
- `deepdive/client/audio.py`：`set_speaking` / barge-in / energy gate
- `deepdive/config.py`：`model.json` 读写
- `deepdive/protocol.py`：`ChatRequest` / `ModelConfigUpdate` / `ModelListRequest`
- `deepdive/planner.py`、`deepdive/prompts.py`：`/api/chat` 快速回复与 prompt
- `deepdive/server/app.py`：`/api/chat`、`/api/model`、`/api/models`
- `scripts/build_app.sh`：原生 launcher + `/Applications` 安装
- `design/logo/`、`deepdive/client/assets/`：品牌图标
- `tests/test_p40.py` ~ `test_p44.py`：本轮回归测试

## 6. 新会话建议起点

1. 先跑全量离线测试确认 199 passed；`git status` 查看未提交改动（勿覆盖）。
2. 如需继续优化，优先处理 §4 的 1/2/3（隐私门控、完成验证、声纹安全策略），再进入正式打包签名/Keychain。
3. 任何改动后记得：重启 app + gateway、跑全量测试、必要时更新 `DeepDive-Review-20261230/REPORT.md`。
