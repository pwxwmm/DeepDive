"""Local, model-independent safety checks for DeepDive.

The planner model is treated as untrusted input:
  * explain-only mode locks out control actions
  * high-risk actions are detected locally (even if the model forgets `sensitive`)
  * confirmations require an explicit trusted phrase/button and are bound to
    the task revision, window, target controls and a short TTL (single use)
"""
from __future__ import annotations

import re
import time
from typing import Any

DISPLAY_ACTIONS = {"annotate", "callout", "draw"}
TARGET_ACTIONS = {"click", "double_click", "right_click"}
CONTROL_ACTIONS = {
    "focus_window", "open_app", "click", "double_click", "right_click", "type", "hotkey",
    "scroll", "drag", "mouse_move_relative", "key_hold", "key_down", "key_up",
    "mouse_hold", "mouse_down", "mouse_up",
}

CONFIRM_EXACT = {
    "确认", "确认执行", "确认继续", "确定执行", "同意执行", "确认操作", "确认提交", "确认发送",
}
NEGATIONS = ("取消", "不要", "不用", "别", "不确认", "拒绝", "放弃", "算了", "撤销", "禁止", "不行", "stop", "cancel")
EXACT_REJECT = {"取消", "取消操作", "不要", "不要了", "算了", "拒绝", "放弃", "不确认", "不行", "停下", "停止", "停", "cancel", "no", "stop"}

RISKY_USER_WORDS = (
    "删除", "永久删除", "清空", "格式化", "发送", "发给", "提交", "付款", "支付", "购买", "转账",
    "下单", "发布", "注销", "关机", "重启", "移除", "退出登录",
)
RISKY_CONTROL_WORDS = (
    "发送", "提交", "删除", "永久删除", "付款", "支付", "购买", "转账", "下单", "发布",
    "确认支付", "清空", "格式化", "移除", "注销", "关机", "重启", "退出登录", "退出账号",
    "send", "submit", "delete", "remove", "pay", "purchase", "transfer", "format",
    "shutdown", "log out", "sign out", "trash",
)
RISKY_APPS = ("terminal", "iterm", "终端")


def _squash(text: str) -> str:
    return re.sub(r"[\s，。,.!！?？~、：:；;\"'“”‘’]", "", (text or "").lower())


def _strip_negated(text: str) -> str:
    """Drop negated clauses so '不要发送' doesn't count as a risky request."""
    return re.sub(r"(不要|别|不用|不需要|勿|禁止)[^，。,.!?！？]*", "", text or "")


def is_trusted_confirm_zone(zone: str) -> bool:
    """Whether a confirmation phrase comes from a demonstrably trusted source.

    Typed confirmations and a calibrated owner voice are accepted.  Explicitly
    disabling voiceprints disables an *optional convenience*, not the safety
    boundary: high-risk actions then require the native confirmation button.
    ``unavailable`` deliberately differs from ``disabled`` so a missing/broken
    extractor can never silently turn into a fail-open authorization.
    """
    return zone in ("owner", "text")


def is_strict_confirm(text: str, zone: str = "text") -> bool:
    """Only an exact confirmation phrase from a trusted source is accepted."""
    s = _squash(text)
    if not s or not is_trusted_confirm_zone(zone):
        return False
    if any(neg in s for neg in NEGATIONS) or any(ch in s for ch in ("不", "别", "勿")):
        return False
    return s in CONFIRM_EXACT


def is_reject_text(text: str) -> bool:
    s = _squash(text)
    if not s:
        return False
    if s in EXACT_REJECT:
        return True
    return any(w in s for w in ("取消", "不要", "拒绝", "放弃", "算了"))


def match_ax_target(action: dict[str, Any], ax_controls: list[dict[str, Any]] | None, radius: float = 80.0) -> dict[str, Any] | None:
    """Nearest AX control to an action's normalized coordinates."""
    if not ax_controls:
        return None
    try:
        ax = float(action.get("x"))
        ay = float(action.get("y"))
    except Exception:
        return None
    best = None
    best_d = 1e9
    for c in ax_controls:
        if not isinstance(c, dict):
            continue
        try:
            cx, cy = float(c.get("x")), float(c.get("y"))
        except Exception:
            continue
        d = ((ax - cx) ** 2 + (ay - cy) ** 2) ** 0.5
        if d < best_d:
            best_d = d
            best = c
    return best if best_d <= radius else None


def target_snapshot(actions: list[dict[str, Any]], ax_controls: list[dict[str, Any]] | None) -> list[tuple[Any, ...]]:
    snap: list[tuple[Any, ...]] = []
    for a in actions or []:
        if a.get("act") in TARGET_ACTIONS:
            t = match_ax_target(a, ax_controls)
            snap.append(
                (
                    a.get("act"),
                    a.get("x"),
                    a.get("y"),
                    (str(t.get("role", "")), str(t.get("title", ""))) if t else None,
                )
            )
    return snap


def targets_unchanged(snapshot: list[tuple[Any, ...]], actions: list[dict[str, Any]], ax_controls: list[dict[str, Any]] | None) -> bool:
    now = target_snapshot(actions, ax_controls)
    if len(now) != len(snapshot):
        return False
    for old, new in zip(snapshot, now):
        if old[:3] != new[:3]:
            return False
        if old[3] is not None and old[3] != new[3]:
            return False
        if old[3] is None and new[3] is not None:
            # A control appeared at a previously blind coordinate -> re-plan, don't click blindly.
            return False
    return True


def assess_risk(actions: list[dict[str, Any]], context: dict[str, Any] | None, user_text: str = "") -> list[str]:
    """Local high-risk detection independent of the planner's `sensitive` flag."""
    reasons: list[str] = []
    ctx = context or {}
    ax_controls = ctx.get("ax_controls") or []
    app = str(ctx.get("foreground_app") or "").lower()
    text_risk = any(w in _strip_negated(user_text or "") for w in RISKY_USER_WORDS)

    def add(msg: str) -> None:
        if msg not in reasons:
            reasons.append(msg)

    for a in actions or []:
        if not isinstance(a, dict):
            continue
        act = str(a.get("act", ""))
        if act == "open_app":
            app_name = str(a.get("app", "")).strip().lower()
            if app_name.startswith(("mailto:", "sms:", "tel:")):
                add("通过外部链接发起消息/通话")
            continue
        if act not in CONTROL_ACTIONS:
            continue

        if act in TARGET_ACTIONS:
            target = match_ax_target(a, ax_controls)
            title = str((target or {}).get("title", "")).lower()
            if any(w in title for w in RISKY_CONTROL_WORDS):
                add(f"点击高风险控件「{target.get('title')}」")
            elif text_risk:
                add("用户请求涉及删除/发送/支付等后果性操作")
        elif act == "type":
            content = str(a.get("text", ""))
            if a.get("press_enter"):
                if any(k in app for k in RISKY_APPS):
                    add("在终端中回车执行命令")
                elif not any(k in app for k in ("calculator", "计算器")):
                    add("输入内容并回车提交")
            if any(w in content.lower() for w in RISKY_CONTROL_WORDS) and a.get("press_enter"):
                add("提交的内容包含高风险关键词")
            elif text_risk and a.get("press_enter"):
                add("用户请求涉及删除/发送/支付等后果性操作")
        elif act == "hotkey":
            keys = [str(k).lower() for k in (a.get("keys") or [])]
            has_mod = any(k in ("cmd", "command", "ctrl", "control", "alt", "option") for k in keys)
            if has_mod and ("enter" in keys or "return" in keys):
                add("使用提交/发送快捷键")
            if has_mod and any(k in ("backspace", "delete", "forwarddelete", "del") for k in keys):
                add("使用删除快捷键")
            if text_risk:
                add("用户请求涉及删除/发送/支付等后果性操作")
        else:
            # scroll / drag / app switching / key holds etc. only risk when user asked risky action
            if text_risk and act in ("drag", "key_hold", "key_down", "mouse_hold", "mouse_down"):
                add("用户请求涉及删除/发送/支付等后果性操作")
    return reasons


def describe_action(a: dict[str, Any], ax_controls: list[dict[str, Any]] | None = None) -> str:
    act = str(a.get("act", ""))
    if act in TARGET_ACTIONS:
        t = match_ax_target(a, ax_controls)
        label = f"「{t.get('title')}」" if t and t.get("title") else f"({a.get('x')},{a.get('y')})"
        verb = {"click": "点击", "double_click": "双击", "right_click": "右键"}[act]
        return f"{verb}{label}"
    if act == "type":
        txt = str(a.get("text", ""))
        short = txt if len(txt) <= 24 else txt[:24] + "…"
        s = f"输入「{short}」" if txt else ""
        if a.get("clear"):
            s += "（先清空）"
        if a.get("press_enter"):
            s += "并回车提交"
        return s or "输入"
    if act == "hotkey":
        return "快捷键 " + "+".join(str(k) for k in (a.get("keys") or []))
    if act == "open_app":
        return f"打开 {a.get('app', '')}"
    if act == "focus_window":
        return f"切换到 {a.get('app', '')}"
    if act == "scroll":
        return "滚动页面"
    if act == "drag":
        return "拖拽"
    return act or "操作"


def summarize_pending(
    actions: list[dict[str, Any]],
    context: dict[str, Any] | None,
    reasons: list[str],
    ttl_s: float,
) -> str:
    ctx = context or {}
    ax_controls = ctx.get("ax_controls") or []
    ctrl = [a for a in actions if isinstance(a, dict) and a.get("act") not in DISPLAY_ACTIONS]
    desc = "；".join(describe_action(a, ax_controls) for a in ctrl[:4])
    if len(ctrl) > 4:
        desc += f" 等 {len(ctrl)} 步"
    win = " | ".join(x for x in (str(ctx.get("foreground_app") or ""), str(ctx.get("foreground_title") or "")) if x)
    lines = []
    if win:
        lines.append(f"窗口：{win}")
    lines.append(f"即将执行：{desc}")
    if reasons:
        lines.append("风险：" + "；".join(reasons))
    lines.append(f"有效期 {int(max(1, ttl_s))} 秒；点击「确认执行」或说「确认」，按 Esc / 说「取消」拒绝。")
    return "\n".join(lines)[:400]


class PendingAuth:
    """Authorization bound to task revision, actions, window, targets and TTL."""

    def __init__(
        self,
        actions: list[dict[str, Any]],
        context: dict[str, Any],
        reasons: list[str],
        plan_token: int,
        task_gen: int,
        ttl_s: float,
    ) -> None:
        self.actions = actions
        self.plan_token = plan_token
        self.task_gen = task_gen
        self.created = time.monotonic()
        self.expires = self.created + max(0.05, float(ttl_s))
        self.used = False
        self.app = str(context.get("foreground_app") or "")
        self.title = str(context.get("foreground_title") or "")
        self.ax_fingerprint = str(context.get("ax_fingerprint") or "")
        self.targets = target_snapshot(actions, context.get("ax_controls") or [])
        self.reasons = list(reasons)

    def check_validity(self, plan_token: int, task_gen: int) -> str | None:
        now = time.monotonic()
        if self.used:
            return "该确认已使用过"
        if now > self.expires:
            return "确认已过期"
        if plan_token != self.plan_token or task_gen != self.task_gen:
            return "任务已被新的指令或停止操作取代"
        return None

    def check_window_and_targets(self, current_context: dict[str, Any]) -> str | None:
        app = str(current_context.get("foreground_app") or "")
        title = str(current_context.get("foreground_title") or "")
        if app != self.app or title != self.title:
            return "前台窗口已变化，已取消旧操作"
        if self.ax_fingerprint:
            current_fp = str(current_context.get("ax_fingerprint") or "")
            if current_fp and current_fp != self.ax_fingerprint:
                return "界面内容已变化（如收件人/输入内容变化），已取消旧操作"
        if not targets_unchanged(self.targets, self.actions, current_context.get("ax_controls") or []):
            return "目标控件已变化，已取消旧操作"
        return None
