"""DeepSeek (OpenAI-compatible) planner client for DeepDive.

Supports:
  * structured output via ``response_format: json_schema``
  * SSE streaming with early return as soon as the JSON object is complete
  * graceful fallbacks for providers that reject vLLM/SGLang-specific fields
  * lazy-explanation guard (never show empty meta text for "讲解/总结" requests)
"""
from __future__ import annotations

import json
import re
import time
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


def _normalize_actions(raw_actions: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_actions, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_actions:
        if not isinstance(item, dict):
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
                    elif k == "wait" and isinstance(val, (int, float)):
                        a.setdefault("ms", int(val))
                    elif k == "hotkey" and isinstance(val, (list, tuple)):
                        a.setdefault("keys", list(val))
                    elif isinstance(val, (list, tuple)) and len(val) >= 2:
                        a.setdefault("x", val[0])
                        a.setdefault("y", val[1])
                    break
        if a is None:
            continue
        act = str(a.get("act", "")).strip()
        if act not in ACTION_TYPES:
            continue
        a["act"] = act
        for f in _NUMERIC_INT_FIELDS:
            if f in a and a[f] is not None:
                try:
                    a[f] = int(float(a[f]))
                except Exception:
                    a.pop(f, None)
        for f in ("x", "y", "x2", "y2"):
            if f in a:
                a[f] = max(0, min(1000, int(a[f])))
        for f in ("dx", "dy"):
            if f in a:
                a[f] = max(-5000, min(5000, int(a[f])))
        if "duration_ms" in a:
            if act in ("callout", "annotate", "draw"):
                a["duration_ms"] = max(0, min(60000, int(a["duration_ms"])))
            else:
                a["duration_ms"] = max(1, min(5000, int(a["duration_ms"])))
        if "ms" in a:
            a["ms"] = max(0, min(16000, int(a["ms"])))
        for f in _BOOL_FIELDS:
            if f in a:
                a[f] = bool(a[f])
        for f in ("color", "bg_color", "fg_color"):
            if f in a:
                val = str(a[f] or "").strip()
                a[f] = val if re.fullmatch(r"#[0-9a-fA-F]{6}", val) else ""
                if not a[f]:
                    a.pop(f, None)
        if "shape" in a:
            shape = str(a["shape"] or "").strip().lower()
            if shape not in ("line", "arrow", "circle", "rect", "text", "highlight"):
                shape = "arrow"
            a["shape"] = shape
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
            a["button"] = "right" if str(a["button"]).lower() == "right" else "left"
        for f in ("app", "text", "title", "label"):
            if f in a and a[f] is not None:
                a[f] = str(a[f])
        out.append(a)
    return out


def normalize_step(raw: dict[str, Any]) -> StepResult:
    raw = raw or {}
    plan = raw.get("plan") if isinstance(raw.get("plan"), list) else []
    completed = raw.get("completed") if isinstance(raw.get("completed"), list) else []
    step = StepResult(
        addressed=bool(raw.get("addressed", True)),
        reason=str(raw.get("reason", "") or ""),
        plan=[str(x) for x in plan][:6],
        completed=[str(x) for x in completed][:6],
        next_step=str(raw.get("next_step", "") or ""),
        progress=str(raw.get("progress", "") or ""),
        done=bool(raw.get("done", True)),
        sensitive=bool(raw.get("sensitive", False)),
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
    for variant in variants:
        try:
            raw = _sync_stream_once(client, url, headers, variant, timeout)
            step = normalize_step(raw)
            _ensure_explanation_sync(client, url, headers, req, step)
            apply_style_request(req.user_text, step)
            return step
        except _HTTPStatusError as e:
            last_err = e
            if e.status in (400, 404, 422):
                continue
            raise ModelError(str(e)) from e
        except ModelError as e:
            last_err = e
            continue
        except Exception as e:  # network / timeout
            last_err = ModelError(f"model request failed: {type(e).__name__}: {e}")
            continue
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
    for variant in variants:
        try:
            raw = await _async_stream_once(client, url, headers, variant, timeout)
            step = normalize_step(raw)
            await _ensure_explanation_async(client, url, headers, req, step)
            apply_style_request(req.user_text, step)
            return step
        except _HTTPStatusError as e:
            last_err = e
            if e.status in (400, 404, 422):
                continue
            raise ModelError(str(e)) from e
        except ModelError as e:
            last_err = e
            continue
        except Exception as e:
            last_err = ModelError(f"model request failed: {type(e).__name__}: {e}")
            continue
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
