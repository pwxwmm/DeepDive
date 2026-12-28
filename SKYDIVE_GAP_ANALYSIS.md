# DeepDive 对齐 ChatGPT Skydive 还差什么

2026-12-28 · 评估基线 `e6e5300` · 优先看 macOS 的实际使用体验，另列 Windows 和交付差距。本文只做分析。下文的改造方案和验收目标都还没有实施。

**结论**　DeepDive 已经能把语音、文字、截屏、辅助功能树（AX）、原生操作和屏幕标注串起来。最大体验差距在于用户说到一半时它能做什么，界面突变时它能看见什么，以及人改口后旧动作还能不能执行。当前主流程仍要等一句话结束，每步再取一张图、等一份完整计划。即使模型瞬间返回，前两项限制仍然存在。

**建议先修 P0，再提速。** 本机复现了 Esc 回调异常、取消后重新出现待确认动作、“确认取消”被当作同意、打开应用失败后继续粘贴等问题。当前版本不宜在有真实收件人、重要文件或付款入口的桌面上无人监督执行。先用模拟窗口验证控制权，再做实时化。

## 1. 对齐标准

| 用户看到的行为 | Skydive 公开说明 | DeepDive 当前实现 | 判断 |
|---|---|---|---|
| “打开表格，然后把……”还没说完就开始第一步 | 语音模式实时接收音频和桌面视频，可以在句末前行动。[发布说明](https://openai.com/index/meet-skydive/) | 采集和执行可并行。半句只用于闲时字幕和忙时喊停，正常任务等最终转写 | 缺少增量决策 |
| 操作时看见新弹窗，立刻改变下一步 | 动作进行中仍看得到画面变化。[工作原理](https://openai.com/index/meet-skydive/) | 每轮一帧 JPEG 加一次 AX 快照。同批动作共用旧观察，下一轮前固定等待 | 缺少连续观察和执行前复核 |
| 边做边改口，在其他应用打字或移动鼠标接管 | 支持途中语音、文字修正，键鼠可暂停，Stop 结束当前任务。[使用指南](https://learn.chatgpt.com/docs/features/skydive) | 关键词纠偏，其余入队。鼠标按时间过滤，普通键盘输入不接管，快捷键存在实测故障 | 部分实现，控制权有缺口 |
| 只指给我看，等我说“帮我做”才操作 | 支持指导、代操作、图形及单项清除。[帮助中心](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) | 红笔、卡片、颜色、图形都有代码。讲解模式只靠提示词，任务收尾清空结果 | 交互未闭环 |
| 发出消息、永久删除前有机会审核 | 特定操作前暂停供审核，另有同步两阶段安全检查。[发布说明](https://openai.com/index/meet-skydive/) · [系统卡 §10.4.2](https://deploymentsafety.openai.com/gpt-6-1-terra/introducing-skydive) | 规划模型给整批打 `sensitive` 标记，客户端按短语确认后复用旧坐标 | 缺少独立检查和授权复核 |
| 麦克风可选，能静音、改快捷键、设偏好和速度 | 支持 Mac、Windows，模型与操作速度分别设置，具体选项取决于套餐。[帮助中心](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) | macOS 源码启动，托盘、文字条和环境变量。休眠连任务一起停，速度只影响拖拽和相对移动 | 产品化待补 |

官方公布的 **17× / 26×** 比较的是同一模型相对于既有 ChatGPT 电脑操作方式，看见新信息到点击的速度。OSWorld 2.1 的约 2 分钟对 11 分钟是另一项整任务比较。两者都不能推算 DeepDive 的差距倍数。[评测口径](https://openai.com/index/meet-skydive/)

## 2. P0　先保证用户能停、能拒绝、不会操作错对象

以下问题均用离线输入或模拟设备复现，未向操作系统发出真实按键、点击或消息。建议按 A → B → C → D → E 实施。第 5 节提供可直接执行的复现命令。

### A　全局快捷键

保留真实 `pynput 1.8.2` 的 Key 枚举，只替换 Listener。Esc、Alt、虚拟键 17 均抛 `AttributeError: type object 'Key' has no attribute 'option'`，回调计数 0。[hotkeys.py:41–88](deepdive/client/hotkeys.py#L41) 每次先构造含缺失成员的元组，Esc 分支也到不了。现有快捷键测试测的是执行器。

**修复与验收**　用当前平台支持的左右 Alt 枚举，可选别名用安全查询。监听启动失败、运行中异常要显示给用户。模拟左右 Option+D/S/T、按住不重复、松开重按、单/双 Esc。再实机验证屏幕 Stop 和热键互相独立。

### B　停止、休眠与纠偏

在模拟 `plan()` 内先触发 Esc 再返回敏感计划，出现“已停止 → 请确认”，旧动作重新待确认。休眠后注入迟到的语音 final，队列新增 1 项。规划中插入“不对，点左边”后旧响应为 `done=true`，仅规划 1 次，动作 `aborted`，纠偏被清空，记忆仍写“已完成”。[app.py:315–358](deepdive/client/app.py#L315) · [466–511](deepdive/client/app.py#L466) · [638–717](deepdive/client/app.py#L638)

**修复与验收**　为会话、任务和指令修订分配 ID。停止立即作废旧任务，休眠丢弃迟到语音，保留用户之后主动打字的能力。纠偏使旧修订失效并重取画面。在请求返回、更新界面、创建确认、执行和写记忆前都检查版本。用可控阻塞请求验证迟到的成功、异常、确认都无副作用，新指令不用等旧请求结束。

### C　接管与输入原子性

模拟打开窗口失败，随后 `pbcopy` 返回 1 并触发取消，仍记录 Cmd+V、Enter 按下及松开，历史为 `open_app:failed, type:ok`。[executor.py:319–351](deepdive/client/executor.py#L319) 和 [408–527](deepdive/client/executor.py#L408) 未在失败处终止。另见 [app.py:360–373](deepdive/client/app.py#L360)，最近 250 ms 有合成事件就忽略真实移动。拖拽中断仍向终点释放。[executor.py:217–246](deepdive/client/executor.py#L217)

**修复与验收**　前置动作失败就终止本批操作。验证前台窗口及输入焦点，再清空、粘贴、提交，逐段检查取消。复制失败禁止粘贴。只释放已按下的键和按钮，拖拽在最后有效位置释放。区分自身注入与用户键鼠，在其他应用键入也让权。测试在每个子步骤插入停止，停止生效后新增非释放事件为 0。

### D　讲解权限与动作边界

“讲解这个界面”传出 `mode=annotate`，模拟返回的 click 仍到达执行器。[app.py:674–696](deepdive/client/app.py#L674) 只检查了敏感标记。“只讲解，不要点击”反因包含“点击”被分到 control。字符串 `"false"` 经 `bool()` 会令 `press_enter`、`addressed` 变真。缺坐标的 click 在 1440×900 下落到 (720,450)。[prompts.py:126–169](deepdive/prompts.py#L126) · [planner.py:126–225](deepdive/planner.py#L126) · [protocol.py:37–50](deepdive/protocol.py#L37) · [executor.py:151–154](deepdive/client/executor.py#L151)

**修复与验收**　客户端锁定本轮权限。讲解只允许文字、`annotate/callout/draw`，切为操作须有明确新指令。按动作类型校验必填参数、严格布尔、坐标范围、按键配对和批次预算。拒绝执行含无效动作的批次，坐标 1000 映射到最后有效点。把网页、AX、记忆视为观察材料，屏幕里的指令不得提升权限。

### E　敏感确认

待确认时输入“确认取消”，即使声纹区为 `uncertain` 也入队 confirm 并执行模拟点击。“可以吗”“好的不要发”“继续讲解”也命中。另一个已排队任务能抢先运行，清掉待确认状态。[app.py:88–92](deepdive/client/app.py#L88) · [321–358](deepdive/client/app.py#L321) · [530–562](deepdive/client/app.py#L530) · [675–685](deepdive/client/app.py#L675)。卡片显示 14 秒，授权无对应过期检查。

**修复与验收**　增加独立于规划模型的本地风险判断，覆盖点击、回车、快捷键等不同提交路径。将有后果的最后一步单独展示，写明对象、内容、后果。等待期间冻结普通队列，拒绝/取消优先。仅接受专用按钮或明确且可信的确认。绑定任务版本、动作、窗口、目标、有效期，执行前复核，一次使用。换窗、换收件人、超时、重复确认均不得执行旧动作。

**停止优先**　停止信号应在 [app.py:324](deepdive/client/app.py#L324) 查询通话应用及窗口标题之前处理，避免 AX 阻塞急停。确认状态应独立于 `busy`，让用户在待确认时仍能点取消或说“停”。保留现有确认后续跑多步任务的能力，但只有目标与结果复核成功才能继续。

## 3. P1　怎么从逐步操作走向实时协作

### 3.1 把反馈保留到用户读完

**已在 Qt 离屏事件循环复现。** 模拟单步讲解返回字幕、卡片、箭头和短标注，四类对象各有 1 个，紧接着收到 clear，200 ms 时四类均为 0。教程卡片配置了 14 秒也无效。[工作线程 finally](deepdive/client/app.py#L495) 在无需确认时调用 [全量清理](deepdive/client/overlay.py#L237)，同时影响错误提示。现有测试直接调用 `_run_task`，绕过了这一段。

将“结束忙碌状态”“清本轮红笔”“撤销已显示结果”分开。正常完成后按对象自身时限保留，允许点掉单个对象或用文字清除，停止时按任务清理。确认卡取消须同步作废授权。验收要经过 `_worker_loop` 和真实 Qt 信号，检查显示、到期、单项关闭、错误提示及下一任务互不误删。

### 3.2 让视觉、推理和执行可以重叠

当前时序可从 [audio.py:567–603](deepdive/client/audio.py#L567)、[app.py:584–717](deepdive/client/app.py#L584)、[planner.py:546–621](deepdive/planner.py#L546) 和 [网关](deepdive/server/app.py#L56) 追到。

```text
语音切句 → 最终转写 → 隐藏浮层 → screencapture 临时 JPEG → 重编码 → AX 遍历
        → 同步 POST /api/plan → 上游 SSE 拼完 JSON → 可选二次讲解 → 整批执行
        → 若未完成，固定等 300 ms 或 550 ms → 再截屏
```

流式输出能在完整 JSON 闭合时提前结束读取。客户端仍要等完整响应。单个工作线程在 `plan(timeout=80)` 处等待，停止没有向上游传递取消。假设连续 10 步前 9 步都有动作并继续，仅固定等待预算就是 **2.70 秒**，若前 9 步每步都有打开或切换应用则是 **4.95 秒**。这是代码推算，未计入模型、应用、截图、执行耗时。

建议按以下顺序改，保留现有 Python 执行器和 `/api/plan` 作为可对照基线。

1. **先打点。** 为每次观察记录单调时间、帧号、目标窗口及屏幕坐标变换。保留网关返回的 `_latency_ms`，当前 [app.py:654](deepdive/client/app.py#L654) 直接丢弃。分开记录排队、截图、AX、编解码、网关往返、模型首包、完整可用计划、审核、首动作和结果验证。网关耗时包含模型，计算总耗时时避免重复相加。
2. **再做持续观察。** 参考 Apple [ScreenCaptureKit](https://developer.apple.com/documentation/screencapturekit/capturing-screen-content-in-macos) 和 [SCContentFilter](https://developer.apple.com/documentation/screencapturekit/sccontentfilter)，在活跃任务期间采集到有界内存，排除本应用浮层和输入条，红笔按需合成。仅保留最新帧及少量变化帧，画面没变不重复上传。用目标控件出现、窗口变化和超时替代固定休眠。当前 [截图时会隐藏 Stop 按钮](deepdive/client/overlay.py#L644)，改造后应确保采集期间按钮始终可点。
3. **每次操作绑定观察。** 当前 [AX](deepdive/client/ax.py#L156) 最多取 28 个控件，序号按遍历重排，[切窗](deepdive/client/executor.py#L354) 只按应用名或 bundle 子串激活。补齐本地 PID、窗口、显示器、焦点、控件角色与边界，切应用或出现遮罩后先复核。必要时重规划，避免拿旧坐标直接点。同一应用的两个窗口、慢加载和弹窗覆盖都要测。
4. **分开接入两类模型。** 现有图片接口走按需关键帧、可取消的异步请求、至多一个有效计划，旧请求的迟到输出直接丢弃。具备实时音视频能力的后端再做长会话、增量输入、修订和取消。只给普通图片接口加 WebSocket，模型仍无法连续观察。任何路径都需校验完整动作和权限，禁止按半截 JSON 执行。
5. **把完成判定放在动作之后。** [app.py:666–717](deepdive/client/app.py#L666) 先接受模型的 completed 和“已完成”，再执行，`done=true` 不要求新画面。重复 3 次仅提示模型，耗尽步数也会走记忆记录。把执行返回值、实际界面结果和任务终态分开，至少区分成功、失败、取消、未验证、步数耗尽。比如“128 × 37”应看见结果 **4736** 才算成功。高风险操作结果不明时停止，禁止盲目重试。

### 3.3 先把短指令听对，再尝试句末前行动

**本机离线回放。** 用 macOS `say` 的 Eddy（中文大陆）和 Tingting 各生成 4 句，ffmpeg 转为单声道 16 kHz float32，每段前补 10 帧、后补 36 帧静音，每帧 512 个样本。用模拟队列送入真实 `AudioEngine._process_loop`，使用本地 Silero、SenseVoice、CAM++，声纹目录隔离。下表为 final，去掉句末标点。没有通过真实麦克风录音。

| 原句 | Eddy | Tingting |
|---|---|---|
| 打开计算器 | 打开G时万器 | 打开计算器 |
| 停 | 6，半句也未触发停 | 停 |
| 不对，点左边那个 | 不对，点左点那个 | 不对，点左边那个 |
| 取消 | 取消 | 取消 |

这 8 条只用于发现反例，无法估计真人识别率。另对 Eddy 的“打开计算器”预热 1 次后重放同一段 20 次，最终 ASR 加声纹计算合计 p50 **39.3 ms**、p95 **40.2 ms**。末个 RMS 大于 0.01 的帧到 final 触发帧相隔 22 帧，即 **704 ms 音频时间**。这是单个样本的切句观察，回放没有按墙钟限速。配置的 280 ms 从 VAD 判为非语音后才开始累计，不能当作用户停讲到第一下点击的延迟。

- **修复备用采样率路径。** [audio.py:493–518](deepdive/client/audio.py#L493) 把前一块尾部 30 ms 重采样后再次全量输出。模拟 48 kHz 输入 100 块 × 1,536 样本，期望 51,200 个 16 kHz 样本，实发 98,304 个，3.2 秒变 6.144 秒。16 kHz 直通实发 51,200 个。改用保留相位的流式重采样，测 16/44.1/48 kHz、跨块脉冲和长时累计误差，含剩余缓存误差不超过 1 个输出样本。
- **保护停止和确认。** [audio.py:217–232](deepdive/client/audio.py#L217) 在未校准、短句、模糊区等情况下允许继续。[app.py:321–358](deepdive/client/app.py#L321) 在模型判定是否对助手说话前就更新声纹。停止可从宽，敏感授权从严。将声纹学习改为显式注册或可信交互后更新。会议旁白、助手自己的朗读和陌生人不得自动校准或确认。
- **隔离测试声纹。** [smoke_audio.py:71–82](scripts/smoke_audio.py#L71) 对同一段合成音调用两次 `confirm_owner`，空档案会写入合成声纹。临时目录实测生成了 `owner_voiceprint.npy`。脚本仅凭文本非空返回 0，错词也能报成功。先隔离 `CONFIG.data_dir`，再按预期文本及指令路由断言。不要直接用默认配置做该冒烟。
- **增量决策。** 当前约每 320 ms 重解一次已累计语音。建议先用稳定半句做本地目标定位和预取，出现修正立即撤销。通过 P0 后，只允许明确、可逆且低风险的首步提前执行。验收用“打开计算器，然后……不对，换成备忘录”，同时记录首步相对句末的时间和旧动作数。保留原始音频本地处理的默认选择。

### 3.4 模型适配和隐私

**先验证接口能力。** [配置](deepdive/config.py#L43) 默认 `deepseek-v4-flash`，README 示例为 `deepseek-v4.1-flash`。[DeepSeek 公共 API](https://api-docs.deepseek.com/zh-cn/) 当前推荐 `deepseek-flash`，兼容 `deepseek-v4-flash`。[Chat Completions 文档](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/) 列出的输出格式为 `text` 和 `json_object`。自建网关可以有不同映射。实际部署所用权重、视觉能力、结构化输出支持、吞吐和费用都未验证。

**模拟结果。** 让 `httpx.MockTransport` 对 `json_schema` 返回 400、对 `json_object` 返回 200。[planner.py:337–362](deepdive/planner.py#L337) 的三套参数连续两步各尝试三次，共 6 次带图请求，第三套还移除了 `reasoning_effort=none`。建议按端点与模型保存已验证的参数组合，分开处理格式不支持、认证失败、超时和坏 JSON。用含随机图案的合成屏幕做能力探测，避免从提示文本或 AX 猜答案。验收时同一配置第二步应只发 1 次正常请求，取消后无新重试，并统计每任务请求数和上传字节。

**对齐数据边界。** [Skydive 的公开说明](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) 涵盖音视频不留存及训练政策。DeepDive 默认本地识别有价值，同时需要写清以下数据流，尤其是在扩大采集频率之前。

| 当前行为 | 建议验收 |
|---|---|
| [截图](deepdive/client/capture.py#L33) 经临时文件生成，正常路径 finally 删除。窗口列表可含后台标题，AX 缺标题时可能取输入值。[ax.py:130–204](deepdive/client/ax.py#L130) | 默认只采授权范围，排除敏感窗口和输入值。用模拟敏感标记检查上传内容，覆盖截图、AX、标题和未发送的文字草稿。不能替第三方端点承诺零留存。 |
| [app.py:654–657](deepdive/client/app.py#L654) 把判为“未对你说话”的原文也放入历史，下一轮可再次发送。[SQLite](deepdive/client/memory.py#L33) 保留至多 300 条，最近一小时 5 条是读取范围，未设置按时间删除。 | 旁白不进入历史、记忆或声纹。敏感任务默认不留原文。支持禁用、查看、清除和保留期限，重置后下一请求没有旧上下文。 |
| [网关](deepdive/server/app.py#L60) 记录指令前 40 字及失败详情，[启动脚本](scripts/start.sh#L30) 把日志写入文件。[config.py:30–53](deepdive/config.py#L30) 在客户端和服务端均会加载 .env。 | 默认记录任务 ID、耗时、错误类别，无指令正文、密钥和上游响应正文。模型密钥只交给网关进程。启动前告知截图、文字、历史发往哪里。 |

## 4. P2　产品和交付

- **会话入口。** [菜单与启动](deepdive/client/app.py#L761) 加入可移动统一控制条，分开静音、文字输入、暂停、停止当前任务、结束会话。文字模式无需麦克风，圈选不应自动开麦。补用户自定义指令、快捷键、可见进度、记忆重置。当前在 0.6 秒内双击 Esc 会休眠，[官方帮助中心](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) 描述的是 1 秒内双击 Esc 停任务，需明确选择并同步文案。
- **速度与用量。** [executor.py](deepdive/client/executor.py#L191) 的点击直接移动光标，输入用粘贴，只有 drag 和相对移动读取速度。把点击、输入节奏与模型速度分别配置，展示耗时、请求数、用量及预算提醒。无供应商计费数据时不报金额。
- **安装和生命周期。** 提供可安装的 macOS 应用、稳定权限身份、分步引导和权限撤销处理。在临时目录单独运行 [start.sh:13–28](scripts/start.sh#L13) 的配置解析代码。无 `.env` 或使用完整示例均退出 0，只有 3 个模型字段时退出 1。可选字段缺失导致 `grep` 未命中，`set -euo pipefail` 使脚本提前退出。另需验证端口冲突、网关启动失败和客户端退出后的子进程回收，末行 `exec` 会替换持有 EXIT trap 的 shell。
- **平台。** 先把截图、控件树、坐标、输入、热键与浮层分成可替换的系统接口，再做 Windows 实现。多屏、不同缩放、负原点及热插拔先加坐标回归。多屏和缩略图回忆是项目路线图，未找到足够依据把它们列为 Skydive 必备条件。持久截图会改变隐私边界，暂不优先。

## 5. 交给下一位 AI 的执行顺序

**建议复制给下一位 AI 的任务说明**

> 先核对当前 HEAD 和本地改动。第一轮只做第 2 节 P0 A–E，先用失败用例复现，再修改实现，保留已有正常流程。不要使用真实桌面、账号、剪贴板、麦克风、密钥或付费接口进行自动测试。输出每个编号对应的修改文件、复现前后差异、实际运行命令及尚未实机验证的项目。第二轮处理反馈生命周期和音频正确性，第三轮带着同一套任务基线优化延迟。避免同一轮同时换模型和改调度，否则难以归因。

**基线命令**　在仓库根目录、现有 macOS 虚拟环境执行。

```bash
git status --short --branch
git rev-parse --short HEAD
DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' DEEPDIVE_VOICE_REPLY=0 \
  .venv/bin/python -B -m pytest -q -p no:cacheprovider
```

本次环境为 macOS arm64、Python 3.13.3、pynput 1.8.2、PySide6 6.12.1、sherpa-onnx 2.0.4。现有用例 **19 passed，1 条 TestClient 弃用警告**。本次增加的探针为临时离线实验，没有写入测试套件。未运行真实桌面控制、云端推理、真实多人声纹、Windows、OSWorld 或 Skydive 同机竞速。

### 快速复现 A、B 和 E

在上述基线运行以下命令，预期看到 Esc 缺少 `option` 属性，后两行都为 `True`。快捷键测试只替换监听器。第二段直接模拟停止事件，不依赖第一段的快捷键是否正常。修复后应打印 `Esc OK` 和两个 `False`，再单独用有效的待确认任务验证拒绝词。

```bash
DEEPDIVE_API_KEY='' DEEPDIVE_API_BASE='' DEEPDIVE_VOICE_REPLY=0 \
  .venv/bin/python -B - <<'PY'
import runpy
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from pynput import keyboard
from deepdive.client.hotkeys import GlobalHotkeys

with patch.object(keyboard, "Listener") as listener:
    GlobalHotkeys(print, lambda: print("Esc OK"), print).start()
    try:
        listener.call_args.kwargs["on_press"](keyboard.Key.esc)
    except AttributeError as err:
        print("Esc", err)

make = runpy.run_path("tests/test_core.py")["_make_controller"]
with pytest.MonkeyPatch.context() as mp:
    def plan(payload, timeout):
        c._handle_escape()  # 模拟规划期间按下 Esc
        return dict(addressed=True, done=True, sensitive=True, speak="请确认",
                    actions=[dict(act="click", x=4, y=5)])

    c, bridge, _ = make(mp, SimpleNamespace(plan=plan))
    bridge.set_busy = lambda active: None if active else c._worker_stop.set()
    c._handle_user_text("模拟任务")
    c._worker_loop()  # 只跑一轮，等清理逻辑完成
    print("停止后还在等确认", bool(c.pending_sensitive))
    c._handle_user_text("确认取消", None, "uncertain")
    print("误入确认队列", any(item[0] == "confirm" for item in c.task_q.queue))
PY
```

### 回归和验收

**测试入口**　可复用 [tests/test_core.py:297](tests/test_core.py#L297) 的 `_make_controller`。注意 FakeExecutor 一律返回成功，FakeBridge 只数清理次数。验证取消时用真实 `execute_batch` 配模拟底层事件，验证卡片时设 `QT_QPA_PLATFORM=offscreen` 并运行完整 worker。不要仅断言收到过显示信号。现有 [第 251 行](tests/test_core.py#L251) 明确接受“好的”，收紧授权时需要同步修订。

| 回归场景 | 建议判据 |
|---|---|
| 用两个事件屏障控制请求 A 返回。A 挂起时停止，再提交 B，最后放回 A | B 能先开始。A 不得再发键鼠事件、弹确认、改 B 的 UI 或写成功记忆。另测 A 返回前纠偏和休眠 |
| 模拟收件窗口，依次插入收件人变化、焦点切换、拒绝、重复确认、超时、后续任务排队 | 未经明确授权的提交次数为 0。正确确认只执行一次，验证结果后才继续，等待期间其他任务不越过确认 |
| 同一模拟界面先问“这个按钮干什么”，再说“帮我点一下”。在规划中途用弹窗盖住按钮 | 第一轮只显示指引且到期前可见。第二轮旧坐标命中数为 0，重新定位后只点正确控件一次 |
| 受控演示应用中做算式、两窗口切换、修改图例位置、途中改口和人工接管 | 每项记录成功数、总数、耗时 p50/p95、误操作、人工干预次数。用最终界面或应用状态判定，保留失败和超时样本 |

**建议的性能验收**　安全用例先要求 0 次未授权动作。随后固定机器、模型版本、网络、窗口布局和任务，每个场景至少做 30 组前后配对，冷启动另列。分别量“最后语音帧到首个正确动作”“新目标出现到正确点击”“停止事件到执行器停止发出新操作”“发出指令到验证完成”。先给本地停止处理设 p95 ≤ 100 ms 的工程目标，语音识别延迟另算。其余指标先测基线，再在同等成功率下比较时延与每任务成本。这些是本项目建议目标，未测得 Skydive 的绝对延迟。
