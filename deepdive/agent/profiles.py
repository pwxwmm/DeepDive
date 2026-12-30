"""Capability profiles corresponding to DeepDive's interaction modes."""
from __future__ import annotations

from dataclasses import dataclass

from .policy import PermissionEngine, PermissionRule


@dataclass(frozen=True)
class AgentProfile:
    name: str
    mode: str
    description: str
    allowed_tools: tuple[str, ...]
    system_prompt: str
    permissions: PermissionEngine

    def allows_tool(self, tool_name: str) -> bool:
        return self.permissions.evaluate("tool", tool_name).allowed


def _profile(name: str, mode: str, description: str, tools: tuple[str, ...], prompt: str, extra: tuple[PermissionRule, ...] = ()) -> AgentProfile:
    rules: list[PermissionRule] = [
        PermissionRule("tool", "*", "deny", "profile default deny"),
        *[PermissionRule("tool", tool, "allow", f"{name} profile") for tool in tools],
        *extra,
    ]
    return AgentProfile(name, mode, description, tools, prompt, PermissionEngine(rules))


PROFILES: dict[str, AgentProfile] = {
    "chat": _profile(
        "chat",
        "chat",
        "纯文本对话：不截屏、不读 AX、不操作电脑",
        ("chat.respond", "memory.read"),
        "只用文本和用户交流；没有屏幕或桌面工具可用。绝不声称看过屏幕或执行过桌面操作。",
    ),
    "view": _profile(
        "view",
        "view",
        "看屏讲解：允许观察和叠加标注，但严格只读",
        ("screen.capture", "ax.read", "overlay.render", "memory.read"),
        "只可观察和展示标注/卡片；无法执行点击、输入、打开应用等控制工具。",
    ),
    "control": _profile(
        "control",
        "control",
        "明确授权的桌面操作：控制工具必须经过本地策略和高风险确认",
        ("screen.capture", "ax.read", "overlay.render", "memory.read", "memory.write", "desktop.execute_batch"),
        "可观察并在本地安全策略允许时操作桌面；模型永远无权批准自己的高风险调用。",
    ),
    "verify": _profile(
        "verify",
        "verify",
        "只读校验子 Agent：只比较执行前后观察，不执行动作",
        ("screen.capture", "ax.read", "verify.compare"),
        "独立校验动作是否产生可观察变化；信息不足时判定未验证，而不是猜测成功。",
    ),
}


def profile_for_mode(mode: str) -> AgentProfile:
    key = str(mode or "chat").strip().lower()
    if key == "annotate":
        key = "view"
    return PROFILES.get(key, PROFILES["chat"])
