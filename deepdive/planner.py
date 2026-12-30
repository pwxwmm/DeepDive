"""DeepSeek (OpenAI-compatible) planner client for DeepDive.

Supports:
  * structured output via ``response_format: json_schema``
  * SSE streaming with early return as soon as the JSON object is complete
  * graceful fallbacks for providers that reject vLLM/SGLang-specific fields
  * lazy-explanation guard (never show empty meta text for "讲解/总结" requests)
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from .config import CONFIG
from .prompts import (
    DEEPDIVE_STEP_SCHEMA,
    EXPLAIN_SYSTEM_PROMPT,
    ACTION_TYPES,
    is_explain_request,
    is_lazy_meta_text,
    should_use_planning_mode,
)
from .protocol import PlanRequest, StepResult

CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 35.0
EXPLAIN_TIMEOUT = 20.0

_NUMERIC_INT_FIELDS = ("x", "y", "x2", "y2", "dx", "dy", "ms", "duration_ms")
_BOOL_FIELDS = ("clear", "press_enter", "click_first", "circle")


_sync_client: httpx.Client | None = None
_async_client: httpx.AsyncClient | None = None

# Verified payload-variant cache per (endpoint, model), persisted locally so a
# provider that rejects json_schema doesn't cost 3 attempts on every single step.
_caps_lock = threading.Lock()
_caps_loaded = False
_caps_cache: dict[str, int] = {}


def _cap_key() -> str:
    raw = f"{CONFIG.api_base}|{CONFIG.model}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _caps_path() -> Path:
    return CONFIG.data_dir / "planner_caps.json"


def _load_caps_locked() -> None:
    global _caps_loaded
    if _caps_loaded:
        return
    _caps_loaded = True
    try:
        p = _caps_path()
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(k, str) and isinstance(v, int) and 0 <= v <= 2:
                        _caps_cache[k] = v
    except Exception:
        pass


def _get_cached_variant_index() -> int | None:
    key = _cap_key()
    with _caps_lock:
        _load_caps_locked()
        return _caps_cache.get(key)


def _save_cached_variant_index(index: int) -> None:
    key = _cap_key()
    with _caps_lock:
        _load_caps_locked()
        if _caps_cache.get(key) == index:
            return
        _caps_cache[key] = int(index)
        try:
            p = _caps_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(p.suffix + ".tmp")
            tmp.write_text(json.dumps(_caps_cache, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
        except Exception:
            pass


def reset_capability_cache() -> None:
    """Test/helper hook: forget in-memory persisted variant choices."""
    global _caps_loaded
    with _caps_lock:
        _caps_loaded = False
        _caps_cache.clear()


def _get_sync_client() -> httpx.Client:
    global _sync_client
    if _sync_client is None or _sync_client.is_closed:
        _sync_client = httpx.Client(limits=httpx.Limits(max_connections=10, max_keepalive_connections=5))
    return _sync_client


def _get_async_client() -> httpx.AsyncClient:
    global _async_client
    if _async_client is None or _async_client.is_closed:
        _async_client = httpx.AsyncClient(limits=httpx.Limits(max_connections=20, max_keepalive_connections=10))
    return _async_client


async def aclose_async_client() -> None:
    global _async_client
    if _async_client is not None and not _async_client.is_closed:
        try:
            await _async_client.aclose()
        except Exception:
            pass
    _async_client = None


class ModelError(RuntimeError):
    pass


class _HTTPStatusError(ModelError):
    def __init__(self, status: int, body: str):
        super().__init__(f"model endpoint returned HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


def chat_completions_url(api_base: str) -> str:
    base = (api_base or "").rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def auth_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def extract_json_object(raw: str) -> dict[str, Any] | None:
    """Robustly extract the first complete top-level JSON object from text."""
    s = (raw or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.S).strip()
    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(s[start : i + 1])
                        return obj if isinstance(obj, dict) else None
                    except Exception:
                        return None
    return None


def _coerce_bool(value: Any, default: bool = False) -> bool:
    """Strict-ish boolean coercion: string 'false' must NOT become True."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off", "", "none", "null"):
            return False
    return default


coerce_bool = _coerce_bool


def _normalize_actions(raw_actions: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_actions, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_actions:
        if not isinstance(item, dict):
            out.append({"act": "__invalid__", "raw": repr(item)[:80]})
            continue
        a: dict[str, Any] | None = None
        if item.get("act"):
            a = dict(item)
        else:
            for k in ACTION_TYPES:
                if k in item:
                    a = dict(item)
                    val = a.pop(k)
                    a["act"] = k
                    if k == "open_app" and isinstance(val, str):
                        a.setdefault("app", val)
                    elif k == "wait" and isinstance(val, (int, float)) and not isinstance(val, bool):
                        a.setdefault("ms", int(val))
                    elif k == "hotkey" and isinstance(val, (list, tuple)):
                        a.setdefault("keys", list(val))
                    elif isinstance(val, (list, tuple)) and len(val) >= 2:
                        a.setdefault("x", val[0])
                        a.setdefault("y", val[1])
                    break
        if a is None:
            out.append({"act": ""})
            continue
        act = str(a.get("act", "")).strip()
        a["act"] = act
        for f in _NUMERIC_INT_FIELDS:
            if f in a and a[f] is not None:
                if isinstance(a[f], bool):
                    continue  # keep raw bool so validation rejects it
                try:
                    a[f] = int(float(a[f]))
                except Exception:
                    pass  # keep raw value so validation rejects it
        for f in _BOOL_FIELDS:
            if f in a:
                a[f] = _coerce_bool(a[f], False)
        for f in ("color", "bg_color", "fg_color"):
            if f in a:
                val = str(a[f] or "").strip()
                a[f] = val if re.fullmatch(r"#[0-9a-fA-F]{6}", val) else ""
                if not a[f]:
                    a.pop(f, None)
        if "shape" in a:
            a["shape"] = str(a["shape"] or "").strip().lower()
        if "points" in a:
            pts: list[dict[str, Any]] = []
            if isinstance(a["points"], (list, tuple)):
                for point in a["points"][:32]:
                    if not isinstance(point, dict):
                        pts.append({"x": point, "y": None})
                        continue
                    p = dict(point)
                    for axis in ("x", "y"):
                        try:
                            if not isinstance(p.get(axis), bool):
                                p[axis] = int(float(p.get(axis)))
                        except Exception:
                            pass
                    pts.append({"x": p.get("x"), "y": p.get("y")})
            else:
                a["points"] = []
            if pts:
                a["points"] = pts
        if "keys" in a:
            if isinstance(a["keys"], str):
                a["keys"] = [k.strip() for k in a["keys"].split("+") if k.strip()]
            elif isinstance(a["keys"], (list, tuple)):
                a["keys"] = [str(k).strip() for k in a["keys"] if str(k).strip()]
            else:
                a["keys"] = []
        if "key" in a:
            a["key"] = str(a["key"])
        if "button" in a:
            a["button"] = str(a["button"]).lower()
        for f in ("app", "text", "title", "label"):
            if f in a and a[f] is not None:
                a[f] = str(a[f])
        out.append(a)
    return out


# ---------------------------------------------------------------------------
# Action validation (client refuses to execute a batch containing ANY error)
# ---------------------------------------------------------------------------

MAX_BATCH_ACTIONS = 12
MAX_BATCH_MS = 16000

_MODIFIER_TOKENS = {"cmd", "command", "meta", "super", "ctrl", "control", "alt", "option", "opt", "shift"}
_BASE_KEY_TOKENS = set("abcdefghijklmnopqrstuvwxyz0123456789-=[]\\;',./`") | {
    "enter", "return", "esc", "escape", "tab", "space", "backspace", "delete", "forwarddelete", "del",
    "home", "end", "pageup", "page_up", "pagedown", "page_down", "left", "right", "up", "down",
    "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
}
_SHAPES = {
    "line", "arrow", "double_arrow", "circle", "ellipse", "rect", "triangle", "diamond", "star",
    "check", "cross", "badge", "spotlight", "polyline", "freehand", "text", "highlight",
}
_CLICK_ACTS = {"click", "double_click", "right_click"}


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _coord_ok(a: dict[str, Any]) -> bool:
    x, y = a.get("x"), a.get("y")
    return _is_int(x) and _is_int(y) and 0 <= x <= 1000 and 0 <= y <= 1000


def _valid_key_token(token: str) -> bool:
    k = str(token or "").strip().lower()
    return k in _MODIFIER_TOKENS or k in _BASE_KEY_TOKENS


def validate_actions(actions: Any, mode: str | None = None) -> list[str]:
    """Validate a complete action batch; return human-readable errors."""
    if not isinstance(actions, list):
        return ["actions must be a list"]
    errors: list[str] = []
    if len(actions) > MAX_BATCH_ACTIONS:
        errors.append(f"too many actions: {len(actions)} > {MAX_BATCH_ACTIONS}")
    total_ms = 0
    key_down: dict[str, int] = {}
    mouse_down: dict[str, int] = {}
    display_only = {"annotate", "callout", "draw"}

    for i, a in enumerate(actions):
        tag = f"action[{i}]"
        if not isinstance(a, dict):
            errors.append(f"{tag}: not an object")
            continue
        act = str(a.get("act", "")).strip()
        tag = f"{tag}:{act or '?'}"
        if act not in ACTION_TYPES:
            errors.append(f"{tag}: unknown action")
            continue
        if mode == "annotate" and act not in display_only:
            errors.append(f"{tag}: blocked in explain-only mode")
            continue

        for f in ("x", "y", "x2", "y2"):
            if f in a and not _is_int(a[f]):
                errors.append(f"{tag}: {f} must be an integer")
        for f in ("x", "y", "x2", "y2"):
            if _is_int(a.get(f)) and not (0 <= a[f] <= 1000):
                errors.append(f"{tag}: {f} out of range (0..1000)")
        for f in ("dx", "dy"):
            if f in a and not _is_int(a[f]):
                errors.append(f"{tag}: {f} must be an integer")
            elif f in a and not (-5000 <= a[f] <= 5000):
                errors.append(f"{tag}: {f} out of range")
        if "duration_ms" in a:
            if not _is_int(a["duration_ms"]):
                errors.append(f"{tag}: duration_ms must be an integer")
            elif act in display_only:
                if not (0 <= a["duration_ms"] <= 60000):
                    errors.append(f"{tag}: duration_ms out of range")
            elif not (1 <= a["duration_ms"] <= 5000):
                errors.append(f"{tag}: duration_ms out of range")

        if act in _CLICK_ACTS:
            if not _coord_ok(a):
                errors.append(f"{tag}: missing/invalid x,y")
        elif act in ("focus_window", "open_app"):
            if not str(a.get("app") or "").strip():
                errors.append(f"{tag}: app is required")
        elif act == "type":
            text = a.get("text")
            if not isinstance(text, str):
                errors.append(f"{tag}: text must be a string")
            elif len(text) > 5000:
                errors.append(f"{tag}: text too long")
            elif not (text.strip() or a.get("clear") or a.get("press_enter")):
                errors.append(f"{tag}: empty type action")
            if a.get("click_first") or ("x" in a) or ("y" in a):
                if not _coord_ok(a):
                    errors.append(f"{tag}: click_first/x/y must be valid coordinates")
            if not isinstance(a.get("clear", False), bool) or not isinstance(a.get("press_enter", False), bool):
                errors.append(f"{tag}: clear/press_enter must be booleans")
        elif act == "hotkey":
            keys = a.get("keys")
            if not isinstance(keys, list) or not keys:
                errors.append(f"{tag}: keys is required")
            else:
                if not all(_valid_key_token(k) for k in keys):
                    errors.append(f"{tag}: invalid key token")
                if not any(str(k).strip().lower() not in _MODIFIER_TOKENS for k in keys):
                    errors.append(f"{tag}: hotkey needs a non-modifier key")
        elif act == "scroll":
            if not _is_int(a.get("dy")) or not (-5000 <= a.get("dy", 0) <= 5000):
                errors.append(f"{tag}: dy must be an integer in range")
            elif a.get("dy") == 0:
                errors.append(f"{tag}: dy must be non-zero")
            if ("x" in a) != ("y" in a):
                errors.append(f"{tag}: x and y must be provided together")
            elif ("x" in a) and not _coord_ok(a):
                errors.append(f"{tag}: invalid x,y")
        elif act == "drag":
            if not _coord_ok(a):
                errors.append(f"{tag}: missing/invalid x,y")
            if not (_is_int(a.get("x2")) and _is_int(a.get("y2"))):
                errors.append(f"{tag}: missing/invalid x2,y2")
            elif not (0 <= a["x2"] <= 1000 and 0 <= a["y2"] <= 1000):
                errors.append(f"{tag}: x2/y2 out of range")
            total_ms += int(a.get("duration_ms", 400)) if _is_int(a.get("duration_ms", 400)) else 400
        elif act == "wait":
            if not _is_int(a.get("ms")) or not (0 <= a["ms"] <= 16000):
                errors.append(f"{tag}: ms must be an integer 0..16000")
            else:
                total_ms += a["ms"]
        elif act in ("key_hold", "key_down", "key_up"):
            key = str(a.get("key", "")).strip().lower()
            if not key or key in _MODIFIER_TOKENS or not _valid_key_token(key):
                errors.append(f"{tag}: invalid key")
            if act == "key_hold":
                if not _is_int(a.get("duration_ms")) or not (1 <= a["duration_ms"] <= 5000):
                    errors.append(f"{tag}: invalid duration_ms")
                elif _is_int(a.get("duration_ms")):
                    total_ms += a["duration_ms"]
            elif act == "key_down":
                key_down[key] = key_down.get(key, 0) + 1
            else:
                key_down[key] = key_down.get(key, 0) - 1
        elif act in ("mouse_down", "mouse_up"):
            btn = str(a.get("button", "left")).lower()
            if btn not in ("left", "right"):
                errors.append(f"{tag}: invalid button")
            elif act == "mouse_down":
                mouse_down[btn] = mouse_down.get(btn, 0) + 1
            else:
                mouse_down[btn] = mouse_down.get(btn, 0) - 1
        elif act == "mouse_hold":
            btn = str(a.get("button", "left")).lower()
            if btn not in ("left", "right"):
                errors.append(f"{tag}: invalid button")
            if not _is_int(a.get("duration_ms")) or not (1 <= a["duration_ms"] <= 5000):
                errors.append(f"{tag}: invalid duration_ms")
            elif _is_int(a.get("duration_ms")):
                total_ms += a["duration_ms"]
        elif act == "mouse_move_relative":
            if not _is_int(a.get("dx")) or not _is_int(a.get("dy")):
                errors.append(f"{tag}: dx and dy are required integers")
            total_ms += int(a.get("duration_ms", 250)) if _is_int(a.get("duration_ms", 250)) else 250
        elif act == "release_all":
            pass
        elif act in ("annotate", "callout"):
            if not _coord_ok(a):
                errors.append(f"{tag}: missing/invalid x,y")
            if act == "callout":
                text = a.get("text")
                if not isinstance(text, str) or not text.strip():
                    errors.append(f"{tag}: callout text is required")
                elif len(text) > 2000:
                    errors.append(f"{tag}: callout text too long")
        elif act == "draw":
            if not _coord_ok(a):
                errors.append(f"{tag}: missing/invalid x,y")
            shape = str(a.get("shape", "")).lower()
            if shape not in _SHAPES:
                errors.append(f"{tag}: invalid shape")
            if shape in ("line", "arrow", "double_arrow", "circle", "ellipse", "rect", "triangle", "diamond", "star", "spotlight", "highlight"):
                if not (_is_int(a.get("x2")) and _is_int(a.get("y2"))):
                    errors.append(f"{tag}: x2,y2 required for {shape}")
                elif not (0 <= a["x2"] <= 1000 and 0 <= a["y2"] <= 1000):
                    errors.append(f"{tag}: x2/y2 out of range")
            if shape in ("polyline", "freehand"):
                points = a.get("points")
                if not isinstance(points, list) or not points:
                    errors.append(f"{tag}: points required for {shape}")
                elif len(points) > 31:  # x,y is the first point; max total = 32
                    errors.append(f"{tag}: too many points (maximum total 32)")
                elif any(not isinstance(p, dict) or not _coord_ok(p) for p in points):
                    errors.append(f"{tag}: every point needs normalized integer x,y")
            if shape == "text" and not str(a.get("text") or a.get("label") or "").strip():
                errors.append(f"{tag}: text draw requires text/label")

    for k, bal in key_down.items():
        if bal != 0:
            errors.append(f"unpaired key_down/key_up: {k}")
    for b, bal in mouse_down.items():
        if bal != 0:
            errors.append(f"unpaired mouse_down/mouse_up: {b}")
    if total_ms > MAX_BATCH_MS:
        errors.append(f"batch duration budget exceeded: {total_ms}ms > {MAX_BATCH_MS}ms")
    return errors


def normalize_step(raw: dict[str, Any]) -> StepResult:
    raw = raw or {}
    plan = raw.get("plan") if isinstance(raw.get("plan"), list) else []
    completed = raw.get("completed") if isinstance(raw.get("completed"), list) else []
    step = StepResult(
        addressed=_coerce_bool(raw.get("addressed", True), True),
        reason=str(raw.get("reason", "") or ""),
        plan=[str(x) for x in plan][:6],
        completed=[str(x) for x in completed][:6],
        next_step=str(raw.get("next_step", "") or ""),
        progress=str(raw.get("progress", "") or ""),
        done=_coerce_bool(raw.get("done", True), True),
        sensitive=_coerce_bool(raw.get("sensitive", False), False),
        speak=str(raw.get("speak", "") or "")[:120],
        explanation=str(raw.get("explanation", "") or "")[:500],
        actions=_normalize_actions(raw.get("actions")),
    )
    # If the model produced an explanation but forgot the callout action, surface it.
    has_callout = any(a.get("act") == "callout" for a in step.actions)
    if step.explanation and not has_callout:
        step.actions.append(
            {
                "act": "callout",
                "x": 560,
                "y": 340,
                "title": "DeepDive 讲解",
                "text": step.explanation,
                "circle": False,
                "duration_ms": 14000,
                "label": "讲解卡片",
            }
        )
    # If a callout exists without text, fill from explanation.
    for a in step.actions:
        if a.get("act") == "callout" and not (a.get("text") or "").strip() and step.explanation:
            a["text"] = step.explanation
    # Deduplicate callouts with identical body text (models sometimes repeat the
    # same explanation on several targets).
    deduped: list[dict[str, Any]] = []
    seen_callouts: set[str] = set()
    for a in step.actions:
        if a.get("act") == "callout":
            key = (a.get("text") or "").strip()[:100]
            if key and key in seen_callouts:
                continue
            if key:
                seen_callouts.add(key)
        deduped.append(a)
    step.actions = deduped
    step.validation_errors = validate_actions(step.actions)
    return step


_COLOR_WORDS: tuple[tuple[str, str], ...] = (
    ("红色", "#ff3b30"), ("红", "#ff3b30"),
    ("蓝色", "#0a84ff"), ("蓝", "#0a84ff"),
    ("绿色", "#34c759"), ("绿", "#34c759"),
    ("黄色", "#ffd60a"), ("黄", "#ffd60a"),
    ("紫色", "#af52de"), ("紫", "#af52de"),
    ("橙色", "#ff9500"), ("橙", "#ff9500"),
    ("粉色", "#ff375f"), ("粉", "#ff375f"),
    ("灰色", "#8e8e93"), ("灰", "#8e8e93"),
    ("黑色", "#181920"), ("黑", "#181920"),
    ("白色", "#ffffff"), ("白", "#ffffff"),
)


def _luminance(hex_color: str) -> float:
    try:
        s = hex_color.lstrip("#")
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    except Exception:
        return 0.0


_COLOR_PATTERN = "|".join(re.escape(w) for w, _ in sorted(_COLOR_WORDS, key=lambda x: -len(x[0])))
_COLOR_HEX = dict(_COLOR_WORDS)


def detect_color_request(text: str) -> tuple[str | None, str | None]:
    """Detect 'red background' / 'white text' style requests -> (bg, fg)."""
    t = text or ""
    bg: str | None = None
    fg: str | None = None
    for m in re.finditer(_COLOR_PATTERN, t):
        hexv = _COLOR_HEX.get(m.group(0))
        if not hexv:
            continue
        after = t[m.end() : m.end() + 4]
        before = t[max(0, m.start() - 4) : m.start()]
        is_bg = any(k in after for k in ("背景", "底色", "卡片")) or any(k in before for k in ("背景", "底色"))
        is_fg = any(k in after for k in ("文字", "字体", "字")) or any(k in before for k in ("文字", "字体"))
        if is_bg and bg is None:
            bg = hexv
        elif is_fg and fg is None:
            fg = hexv
    if bg is None and fg is None:
        # e.g. "用红色卡片" where the role word is farther away
        if any(k in t for k in ("卡片", "背景", "底色")):
            m = re.search(_COLOR_PATTERN, t)
            if m:
                bg = _COLOR_HEX.get(m.group(0))
        elif any(k in t for k in ("文字", "字体")):
            m = re.search(_COLOR_PATTERN, t)
            if m:
                fg = _COLOR_HEX.get(m.group(0))
    return bg, fg


def apply_style_request(user_text: str, step: StepResult) -> None:
    """Honor explicit card color requests even if the model forgot the fields."""
    bg, fg = detect_color_request(user_text)
    if not bg and not fg:
        return
    for a in step.actions:
        if a.get("act") != "callout":
            continue
        if bg and not a.get("bg_color"):
            a["bg_color"] = bg
        if fg and not a.get("fg_color"):
            a["fg_color"] = fg
        if a.get("bg_color") and not a.get("fg_color"):
            a["fg_color"] = "#111111" if _luminance(a["bg_color"]) > 0.62 else "#ffffff"
        if a.get("fg_color") and not a.get("bg_color"):
            if _luminance(a["fg_color"]) < 0.5:
                a["bg_color"] = "#ffffff"


def _variants(stream: bool, max_tokens: int, schema: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Payload variants from richest to most portable."""
    base: dict[str, Any] = {
        "model": CONFIG.model,
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "stream": stream,
    }
    full = dict(base)
    full["reasoning_effort"] = "none"
    full["chat_template_kwargs"] = {"enable_thinking": False}
    if schema is not None:
        full["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "deepdive_step", "schema": schema},
        }
    mid = dict(base)
    if schema is not None:
        mid["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "deepdive_step", "schema": schema},
        }
    minimal = dict(base)
    if schema is not None:
        minimal["response_format"] = {"type": "json_object"}
    return [full, mid, minimal]


def _ordered_variants(variants: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    cached = _get_cached_variant_index()
    if cached is not None and 0 <= cached < len(variants):
        order = [cached] + [i for i in range(len(variants)) if i != cached]
    else:
        order = list(range(len(variants)))
    return [(i, variants[i]) for i in order]


def _extract_content_from_sse_line(line: str) -> str:
    if not line.startswith("data:"):
        return ""
    data = line[5:].strip()
    if not data or data == "[DONE]":
        return ""
    try:
        obj = json.loads(data)
        choice = obj["choices"][0]
        delta = choice.get("delta") or {}
        return delta.get("content") or ""
    except Exception:
        return ""


def _content_from_completion(body: dict[str, Any]) -> str:
    try:
        return body["choices"][0]["message"].get("content") or ""
    except Exception:
        return ""


def _build_messages(req: PlanRequest) -> list[dict[str, Any]]:
    from .prompts import build_plan_messages

    return build_plan_messages(req)


def _prepare(req: PlanRequest) -> tuple[list[dict[str, Any]], int]:
    messages = _build_messages(req)
    use_plan = should_use_planning_mode(req.user_text, req.step)
    return messages, (580 if use_plan else 360)


def _plan_payload_variants(req: PlanRequest) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    messages, max_tokens = _prepare(req)
    variants = _variants(True, max_tokens, DEEPDIVE_STEP_SCHEMA)
    for v in variants:
        v["messages"] = messages
    return messages, variants


# --------------------------------------------------------------------------
# Synchronous path (direct mode / CLI / tests)
# --------------------------------------------------------------------------

def _sync_stream_once(
    client: httpx.Client, url: str, headers: dict[str, str], payload: dict[str, Any], timeout: httpx.Timeout
) -> dict[str, Any]:
    with client.stream("POST", url, headers=headers, json=payload, timeout=timeout) as resp:
        if resp.status_code >= 400:
            body = resp.read().decode("utf-8", errors="replace")
            raise _HTTPStatusError(resp.status_code, body)
        ctype = resp.headers.get("content-type", "")
        if "application/json" in ctype and "event-stream" not in ctype:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            text = _content_from_completion(body)
            parsed = extract_json_object(text)
            if parsed is not None:
                return parsed
            raise ModelError("model returned non-JSON content")
        buf = ""
        for line in resp.iter_lines():
            delta = _extract_content_from_sse_line(line)
            if delta:
                buf += delta
                parsed = extract_json_object(buf)
                if parsed is not None:
                    return parsed
        parsed = extract_json_object(buf)
        if parsed is not None:
            return parsed
    raise ModelError("model stream ended without a complete JSON object")


def _regenerate_sync(
    client: httpx.Client, url: str, headers: dict[str, str], payload: dict[str, Any]
) -> str:
    timeout = httpx.Timeout(EXPLAIN_TIMEOUT, connect=CONNECT_TIMEOUT)
    with client.stream("POST", url, headers=headers, json=payload, timeout=timeout) as resp:
        if resp.status_code >= 400:
            body = resp.read().decode("utf-8", errors="replace")
            raise _HTTPStatusError(resp.status_code, body)
        buf = ""
        for line in resp.iter_lines():
            buf += _extract_content_from_sse_line(line)
    return buf


def plan_step(req: PlanRequest) -> StepResult:
    """Synchronous plan call against the configured model endpoint."""
    if not CONFIG.api_base:
        raise ModelError("DEEPDIVE_API_BASE is not configured")
    url = chat_completions_url(CONFIG.api_base)
    headers = auth_headers(CONFIG.api_key)
    timeout = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
    _, variants = _plan_payload_variants(req)
    last_err: Exception | None = None
    client = _get_sync_client()
    for idx, variant in _ordered_variants(variants):
        try:
            raw = _sync_stream_once(client, url, headers, variant, timeout)
            step = normalize_step(raw)
            _ensure_explanation_sync(client, url, headers, req, step)
            apply_style_request(req.user_text, step)
            _save_cached_variant_index(idx)
            return step
        except _HTTPStatusError as e:
            last_err = e
            if e.status in (400, 404, 422):
                continue
            if e.status in (401, 403):
                raise ModelError(f"model authentication failed (HTTP {e.status})") from e
            raise ModelError(str(e)) from e
        except ModelError as e:
            raise ModelError(str(e)) from e
        except Exception as e:  # network / timeout -> don't multiply uploads by retries
            raise ModelError(f"model request failed: {type(e).__name__}: {e}") from e
    raise ModelError(str(last_err) if last_err else "model request failed")


def _ensure_explanation_sync(
    client: httpx.Client, url: str, headers: dict[str, str], req: PlanRequest, step: StepResult
) -> None:
    if not step.addressed or not is_explain_request(req.user_text):
        return
    callout_text = next((a.get("text", "") for a in step.actions if a.get("act") == "callout"), "")
    if step.explanation and not is_lazy_meta_text(step.explanation):
        return
    if callout_text and not is_lazy_meta_text(callout_text):
        return
    ctx = req.context
    user_content = [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{req.frame_b64}"}},
        {
            "type": "text",
            "text": f"当前窗口：{ctx.foreground_app} | {ctx.foreground_title}\n用户想了解：{req.user_text}\n请直接基于屏幕内容给出干货讲解：",
        },
    ]
    payload_variants = [
        {
            "model": CONFIG.model,
            "messages": [
                {"role": "system", "content": EXPLAIN_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0.2,
            "max_tokens": 300,
            "stream": True,
            "reasoning_effort": "none",
            "chat_template_kwargs": {"enable_thinking": False},
        },
        {
            "model": CONFIG.model,
            "messages": [
                {"role": "system", "content": EXPLAIN_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0.2,
            "max_tokens": 300,
            "stream": True,
        },
    ]
    for pv in payload_variants:
        try:
            txt = _regenerate_sync(client, url, headers, pv)
            txt = re.sub(r"[`*_#]+", "", txt).strip()[:220]
            if txt and not is_lazy_meta_text(txt):
                _apply_explanation(step, txt)
                return
        except _HTTPStatusError as e:
            if e.status in (400, 404, 422):
                continue
            return
        except Exception:
            return


# --------------------------------------------------------------------------
# Asynchronous path (gateway)
# --------------------------------------------------------------------------

async def _async_stream_once(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: httpx.Timeout,
) -> dict[str, Any]:
    async with client.stream("POST", url, headers=headers, json=payload, timeout=timeout) as resp:
        if resp.status_code >= 400:
            body = (await resp.aread()).decode("utf-8", errors="replace")
            raise _HTTPStatusError(resp.status_code, body)
        ctype = resp.headers.get("content-type", "")
        if "application/json" in ctype and "event-stream" not in ctype:
            body = json.loads((await resp.aread()).decode("utf-8", errors="replace"))
            text = _content_from_completion(body)
            parsed = extract_json_object(text)
            if parsed is not None:
                return parsed
            raise ModelError("model returned non-JSON content")
        buf = ""
        async for line in resp.aiter_lines():
            delta = _extract_content_from_sse_line(line)
            if delta:
                buf += delta
                parsed = extract_json_object(buf)
                if parsed is not None:
                    return parsed
        parsed = extract_json_object(buf)
        if parsed is not None:
            return parsed
    raise ModelError("model stream ended without a complete JSON object")


async def _regenerate_async(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], payload: dict[str, Any]
) -> str:
    timeout = httpx.Timeout(EXPLAIN_TIMEOUT, connect=CONNECT_TIMEOUT)
    async with client.stream("POST", url, headers=headers, json=payload, timeout=timeout) as resp:
        if resp.status_code >= 400:
            body = (await resp.aread()).decode("utf-8", errors="replace")
            raise _HTTPStatusError(resp.status_code, body)
        buf = ""
        async for line in resp.aiter_lines():
            buf += _extract_content_from_sse_line(line)
    return buf


async def plan_step_async(req: PlanRequest) -> StepResult:
    """Async plan call used by the FastAPI gateway."""
    if not CONFIG.api_base:
        raise ModelError("DEEPDIVE_API_BASE is not configured")
    url = chat_completions_url(CONFIG.api_base)
    headers = auth_headers(CONFIG.api_key)
    timeout = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
    _, variants = _plan_payload_variants(req)
    last_err: Exception | None = None
    client = _get_async_client()
    for idx, variant in _ordered_variants(variants):
        try:
            raw = await _async_stream_once(client, url, headers, variant, timeout)
            step = normalize_step(raw)
            await _ensure_explanation_async(client, url, headers, req, step)
            apply_style_request(req.user_text, step)
            _save_cached_variant_index(idx)
            return step
        except _HTTPStatusError as e:
            last_err = e
            if e.status in (400, 404, 422):
                continue
            if e.status in (401, 403):
                raise ModelError(f"model authentication failed (HTTP {e.status})") from e
            raise ModelError(str(e)) from e
        except ModelError as e:
            raise ModelError(str(e)) from e
        except Exception as e:
            raise ModelError(f"model request failed: {type(e).__name__}: {e}") from e
    raise ModelError(str(last_err) if last_err else "model request failed")


async def _ensure_explanation_async(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], req: PlanRequest, step: StepResult
) -> None:
    if not step.addressed or not is_explain_request(req.user_text):
        return
    callout_text = next((a.get("text", "") for a in step.actions if a.get("act") == "callout"), "")
    if step.explanation and not is_lazy_meta_text(step.explanation):
        return
    if callout_text and not is_lazy_meta_text(callout_text):
        return
    ctx = req.context
    user_content = [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{req.frame_b64}"}},
        {
            "type": "text",
            "text": f"当前窗口：{ctx.foreground_app} | {ctx.foreground_title}\n用户想了解：{req.user_text}\n请直接基于屏幕内容给出干货讲解：",
        },
    ]
    base = {
        "model": CONFIG.model,
        "messages": [
            {"role": "system", "content": EXPLAIN_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.2,
        "max_tokens": 300,
        "stream": True,
    }
    payload_variants = [dict(base, reasoning_effort="none", chat_template_kwargs={"enable_thinking": False}), base]
    for pv in payload_variants:
        try:
            txt = await _regenerate_async(client, url, headers, pv)
            txt = re.sub(r"[`*_#]+", "", txt).strip()[:220]
            if txt and not is_lazy_meta_text(txt):
                _apply_explanation(step, txt)
                return
        except _HTTPStatusError as e:
            if e.status in (400, 404, 422):
                continue
            return
        except Exception:
            return


def _apply_explanation(step: StepResult, txt: str) -> None:
    step.explanation = txt
    for a in step.actions:
        if a.get("act") == "callout":
            if not (a.get("text") or "").strip() or is_lazy_meta_text(a.get("text", "")):
                a["text"] = txt
            return
    step.actions.append(
        {
            "act": "callout",
            "x": 560,
            "y": 340,
            "title": "DeepDive 讲解",
            "text": txt,
            "circle": False,
            "duration_ms": 14000,
            "label": "讲解卡片",
        }
    )


# --------------------------------------------------------------------------
# Fast call-mode conversation (text-only, no screenshot / AX / tool schema)
# --------------------------------------------------------------------------

def _chat_payload_variants(req: Any) -> list[dict[str, Any]]:
    from .prompts import build_call_messages

    messages = build_call_messages(req)
    base: dict[str, Any] = {
        "model": CONFIG.model,
        "messages": messages,
        "temperature": 0.6,
        "max_tokens": 260,
        "stream": True,
    }
    full = dict(base, reasoning_effort="none", chat_template_kwargs={"enable_thinking": False})
    return [full, base]


def _clean_call_reply(text: str) -> str:
    s = re.sub(r"```.*?```", "", text or "", flags=re.S)
    s = re.sub(r"[`*_#]+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:600]


def _sync_text_once(
    client: httpx.Client, url: str, headers: dict[str, str], payload: dict[str, Any], timeout: httpx.Timeout
) -> str:
    with client.stream("POST", url, headers=headers, json=payload, timeout=timeout) as resp:
        if resp.status_code >= 400:
            body = resp.read().decode("utf-8", errors="replace")
            raise _HTTPStatusError(resp.status_code, body)
        ctype = resp.headers.get("content-type", "")
        if "application/json" in ctype and "event-stream" not in ctype:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            return _content_from_completion(body)
        buf = ""
        for line in resp.iter_lines():
            delta = _extract_content_from_sse_line(line)
            if delta:
                buf += delta
        return buf


async def _async_text_once(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: httpx.Timeout,
) -> str:
    async with client.stream("POST", url, headers=headers, json=payload, timeout=timeout) as resp:
        if resp.status_code >= 400:
            body = (await resp.aread()).decode("utf-8", errors="replace")
            raise _HTTPStatusError(resp.status_code, body)
        ctype = resp.headers.get("content-type", "")
        if "application/json" in ctype and "event-stream" not in ctype:
            body = json.loads((await resp.aread()).decode("utf-8", errors="replace"))
            return _content_from_completion(body)
        buf = ""
        async for line in resp.aiter_lines():
            delta = _extract_content_from_sse_line(line)
            if delta:
                buf += delta
        return buf


def chat_reply(req: Any) -> str:
    """Synchronous fast conversational reply (direct mode / tests)."""
    if not CONFIG.api_base:
        raise ModelError("DEEPDIVE_API_BASE is not configured")
    url = chat_completions_url(CONFIG.api_base)
    headers = auth_headers(CONFIG.api_key)
    timeout = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
    last_err: Exception | None = None
    client = _get_sync_client()
    for variant in _chat_payload_variants(req):
        try:
            txt = _clean_call_reply(_sync_text_once(client, url, headers, variant, timeout))
            if txt:
                return txt
            last_err = ModelError("model returned empty reply")
        except _HTTPStatusError as e:
            last_err = e
            if e.status in (400, 404, 422):
                continue
            if e.status in (401, 403):
                raise ModelError(f"model authentication failed (HTTP {e.status})") from e
            raise ModelError(str(e)) from e
        except ModelError as e:
            raise ModelError(str(e)) from e
        except Exception as e:
            raise ModelError(f"model request failed: {type(e).__name__}: {e}") from e
    raise ModelError(str(last_err) if last_err else "model request failed")


async def chat_reply_async(req: Any) -> str:
    """Async fast conversational reply used by gateway /api/chat."""
    if not CONFIG.api_base:
        raise ModelError("DEEPDIVE_API_BASE is not configured")
    url = chat_completions_url(CONFIG.api_base)
    headers = auth_headers(CONFIG.api_key)
    timeout = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
    last_err: Exception | None = None
    client = _get_async_client()
    for variant in _chat_payload_variants(req):
        try:
            txt = _clean_call_reply(await _async_text_once(client, url, headers, variant, timeout))
            if txt:
                return txt
            last_err = ModelError("model returned empty reply")
        except _HTTPStatusError as e:
            last_err = e
            if e.status in (400, 404, 422):
                continue
            if e.status in (401, 403):
                raise ModelError(f"model authentication failed (HTTP {e.status})") from e
            raise ModelError(str(e)) from e
        except ModelError as e:
            raise ModelError(str(e)) from e
        except Exception as e:
            raise ModelError(f"model request failed: {type(e).__name__}: {e}") from e
    raise ModelError(str(last_err) if last_err else "model request failed")
