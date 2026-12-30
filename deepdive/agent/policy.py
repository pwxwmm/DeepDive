"""Ordered, last-match-wins tool permissions inspired by OpenCode V2.7."""
from __future__ import annotations

import re
from dataclasses import dataclass


def _wildcard_regex(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    for ch in str(pattern or "*"):
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        else:
            out.append(re.escape(ch))
    return re.compile("^" + "".join(out) + "$", re.IGNORECASE)


@dataclass(frozen=True)
class PermissionRule:
    action: str
    resource: str
    effect: str  # allow | ask | deny
    reason: str = ""

    def matches(self, action: str, resource: str) -> bool:
        if self.action not in ("*", action):
            return False
        return bool(_wildcard_regex(self.resource).match(str(resource or "")))


@dataclass(frozen=True)
class PermissionDecision:
    effect: str
    reason: str = ""
    rule: PermissionRule | None = None

    @property
    def allowed(self) -> bool:
        return self.effect == "allow"


class PermissionEngine:
    """Evaluate rules in order; the last matching rule wins.

    Default is ``ask`` rather than allow, matching OpenCode's most important
    least-privilege property: an unconfigured capability is never silently
    granted.
    """

    VALID_EFFECTS = ("allow", "ask", "deny")

    def __init__(self, rules: list[PermissionRule] | tuple[PermissionRule, ...] = ()) -> None:
        self.rules: list[PermissionRule] = []
        for rule in rules:
            self.add(rule.action, rule.resource, rule.effect, rule.reason)

    def add(self, action: str, resource: str, effect: str, reason: str = "") -> None:
        normalized = str(effect or "").strip().lower()
        if normalized not in self.VALID_EFFECTS:
            raise ValueError(f"invalid permission effect: {effect!r}")
        self.rules.append(PermissionRule(str(action), str(resource), normalized, str(reason or "")))

    def evaluate(self, action: str, resource: str) -> PermissionDecision:
        for rule in reversed(self.rules):
            if rule.matches(action, resource):
                return PermissionDecision(rule.effect, rule.reason or f"rule {rule.action}:{rule.resource}={rule.effect}", rule)
        return PermissionDecision("ask", "未配置的工具权限默认需要确认")

    def extend(self, rules: list[PermissionRule] | tuple[PermissionRule, ...]) -> "PermissionEngine":
        engine = PermissionEngine(self.rules)
        for rule in rules:
            engine.rules.append(rule)
        return engine
