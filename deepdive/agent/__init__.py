"""DeepDive's product-native agent runtime.

The runtime borrows the useful architecture of coding agents (typed tools,
ordered permissions, session events, checkpoints and awaited subagents) while
keeping DeepDive's privacy model: models propose tool calls, but local policy
and native confirmation decide whether a call can run.
"""
from .policy import PermissionDecision, PermissionEngine, PermissionRule
from .profiles import PROFILES, AgentProfile, profile_for_mode
from .runtime import AgentRuntime, PermissionDenied, ToolPermissionRequired, create_desktop_runtime
from .session import RunRecord, SessionLog, compact_messages
from .tools import ToolRegistry, ToolResult, ToolSpec

__all__ = [
    "AgentProfile",
    "AgentRuntime",
    "PROFILES",
    "PermissionDecision",
    "PermissionDenied",
    "PermissionEngine",
    "PermissionRule",
    "RunRecord",
    "SessionLog",
    "ToolPermissionRequired",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "compact_messages",
    "create_desktop_runtime",
    "profile_for_mode",
]
