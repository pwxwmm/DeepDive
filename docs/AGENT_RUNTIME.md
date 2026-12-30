# DeepDive 产品内 Agent Runtime

DeepDive 不再只把“观察 → 规划 → 执行”写在桌面控制器的单个循环里；从本版本起，它拥有独立的产品级 Agent 内核 `deepdive/agent/`。设计参考 OpenCode V2.7 的运行时语义，但工具域是 **屏幕、辅助功能树、桌面动作、叠加标注与记忆**，不把代码编辑器或 shell 执行器暴露给用户端模型。

## 分层

| 模块 | 职责 |
| --- | --- |
| `agent/profiles.py` | `chat` 纯文本、`view` 只读看屏、`control` 经确认的操作、`verify` 只读校验四类能力档案 |
| `agent/policy.py` | 有序规则、最后匹配优先、默认 `ask` 的权限引擎 |
| `agent/tools.py` | 工具描述、参数契约和统一 `ToolResult`；模型只能调用注册表里的工具 |
| `agent/session.py` | 脱敏运行事件（只记结构/结果，不记原图/密钥）、检查点与上下文压缩 |
| `agent/verifier.py` | 只读观察校验子 Agent 使用的本地视觉变化判定 |
| `agent/runtime.py` | Agent 运行时：`begin_run → authorize → call → delegate → finish_run`，以及包装 `MacExecutor` 的桌面工具 |

## 一次任务的流转

1. 客户端按用户显式模式解析为 `chat / view / control`，再映射成 Agent Profile。
2. `AgentRuntime.begin_run()` 创建带独立 `run_id` 的运行；事件只记录 profile、工具名称、参数键名、结果和耗时。
3. 模型仍输出结构化计划；本地校验后，客户端通过 `authorize()` 让权限引擎决定 `allow / ask / deny`。
4. `ask` 进入原生确认；`deny` 直接拒绝（例如 `chat` 尝试调用桌面工具）。只有 `confirmed=True` 的高风险调用才允许绕过 `ask`。
5. 动作经由已注册工具 `desktop.execute_batch` / `overlay.render` 执行，不再由控制器直接调用执行器。
6. 对通用控制动作，动作执行前会重新抓取一张**新鲜本地基准帧**（确认路径绝不使用确认前的规划帧）；父运行通过 `delegate_verifier()` 启动只读 `verify` 子 Agent，只在动作对应的归一化感兴趣区域（点击/输入目标附近、拖拽包围盒或内容区）比较执行前后变化。菜单栏时钟/角落动画等无关变化不能证明成功；无基准或无可观察变化时终态为 `completed_unverified`。
7. `finish_run()` 按 2.7 语义等待所有后台子任务结束后才写终态（带超时，避免子任务挂死无限阻塞）；停止、休眠、挂断、Esc、拒绝、确认校验失败和取消都会先终止/收尾对应 run。终态或已取消的 run 不能再被 `authorize(..., confirmed=True)` 放行；子 Agent 不能继续委派。

## 从 OpenCode V2.7 借用的语义

- 有序权限规则，最后一条命中的规则生效；未匹配时默认询问，而不是默认允许。
- 受限子 Agent 使用独立 profile，不能继承父 Agent 的控制工具，也不能继续委派。
- 子 Agent 与后台作业完成前，父运行不能报告完成。
- 压缩上下文时固定保留 system / checkpoint / active job / subagent 引用，避免压缩后丢失活跃任务。
- 事件日志严格最小化：不记录用户指令原文、截图、API Key；只用于本地诊断与未来的可解释 UI；allow/ask/deny 与原生确认都记录 permission 事件便于审计。
- 工具处理器自行做防御性能力检查：`overlay.render` 只接受 annotate/callout/draw，任何控制动作即使绕过控制器预过滤也会被拒绝；桌面批处理在处理器入口再次校验动作。
- 语音 early open 仅在显式 `control` 模式、已校准 `owner` 声纹、非通话/会议应用且非语音通话中触发；对话/看屏/关闭声纹均禁止提前执行。

## 已知边界

- ROI 验证是本地像素 diff 启发式：ROI 外（菜单栏时钟、角落通知）变化不会误判，但目标区域内部正在播放动画/进度条/视频时，即使动作未生效也可能判为可见变化。后续应结合 AX 目标/焦点框与双帧稳定基线提高置信度；当前没有此证据时仍不应对外宣称“语义目标已完成”，只表示“动作区域内观察到变化”。

## 当前阶段与后续

当前把既有“每步 JSON 计划 + 批量动作”接入为 `desktop.execute_batch` 工具，并用本地验证子 Agent 替换原先的行内比较；这保证现有网关与行为兼容。下一阶段才会做：

- 将模型协议升级为原生流式 tool calling，同时保留结构化输出的兼容回退；
- 把抓屏/AX/单纯点击/输入拆分独立工具，按工具粒度确认与重试；
- 在时间线中展示更细的窗口/区域观察缩略图与完整重放（当前已展示脱敏事件和重试/复制错误操作）；
- 在跨重启恢复基础上增加完整失败重放与诊断导出（当前脱敏 `SessionLog` 已持久化到本地 SQLite `agent_sessions.db`，崩溃残留的 running run 会恢复为 `crashed_incomplete`）；
- 将可选的远端视觉分析/规划子 Agent 接入同一 `delegate()` 生命周期；
- PermissionEngine 与 `safety.PendingAuth` 进一步合并为唯一授权事实源（当前仍由 PendingAuth 绑定窗口/控件指纹）。

在没有完成上述工作前，不应宣称 DeepDive 已经实现 OpenCode 的全部执行/调度能力；当前已完成的是可测试、已接入主循环的产品 Agent 内核。
