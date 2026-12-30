"""DeepDive Gateway — zero-GPU FastAPI orchestrator.

Run locally:
    uvicorn deepdive.server.app:app --host 127.0.0.1 --port 8151
"""
from __future__ import annotations

import logging
import time

import httpx
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from .. import __version__, keychain
from ..config import CONFIG, apply_model_config, load_model_config, model_config_path, save_model_config
from ..planner import ModelError, aclose_async_client, chat_completions_url, chat_reply_async, plan_step_async, reset_capability_cache
from ..protocol import ChatRequest, ModelConfigUpdate, ModelListRequest, PlanRequest

log = logging.getLogger("deepdive.gateway")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
apply_model_config(CONFIG)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    yield
    await aclose_async_client()


app = FastAPI(title="DeepDive-Gateway", version=__version__, lifespan=_lifespan)


def _check_token(token: str | None) -> None:
    if CONFIG.gateway_token and token != CONFIG.gateway_token:
        raise HTTPException(status_code=401, detail="invalid gateway token")


@app.get("/api/health")
async def health(token: str | None = Header(default=None, alias="X-DeepDive-Token")) -> JSONResponse:
    _check_token(token)
    return JSONResponse(
        {
            "status": "ok",
            "service": "DeepDive-Gateway",
            "version": __version__,
            "model": CONFIG.model,
            "api_base": chat_completions_url(CONFIG.api_base) if CONFIG.api_base else "",
            "api_configured": bool(CONFIG.api_base),
            "api_key_configured": bool(CONFIG.api_key),
            "voice_reply": CONFIG.voice_reply,
        }
    )


def _model_config_payload() -> dict[str, Any]:
    key = CONFIG.api_key or ""
    if key:
        hint = ("••••" + key[-4:]) if len(key) >= 8 else "已配置"
    else:
        hint = ""
    try:
        has_file = model_config_path(CONFIG).is_file()
    except Exception:
        has_file = False
    stored = load_model_config()
    credential_storage = str(stored.get("credential_storage") or "file")
    if has_file and ("api_base" in stored or "model" in stored):
        source = "model.json"
    elif credential_storage == "keychain":
        source = "keychain"
    elif CONFIG.api_base:
        source = "env"
    else:
        source = "none"
    if credential_storage == "keychain" and not keychain.available():
        credential_storage = "file"
    return {
        "api_base": CONFIG.api_base,
        "model": CONFIG.model,
        "api_key_configured": bool(key),
        "api_key_hint": hint,
        "source": source,
        "credential_storage": credential_storage,
        "cache_path": str(model_config_path(CONFIG)),
    }


@app.get("/api/model")
async def get_model_config(token: str | None = Header(default=None, alias="X-DeepDive-Token")) -> dict[str, Any]:
    _check_token(token)
    return _model_config_payload()


@app.post("/api/model")
async def set_model_config(
    req: ModelConfigUpdate,
    token: str | None = Header(default=None, alias="X-DeepDive-Token"),
) -> dict[str, Any]:
    _check_token(token)
    api_base = (req.api_base or "").strip().rstrip("/")
    model = (req.model or "").strip()
    if not api_base:
        raise HTTPException(status_code=400, detail="API Base URL 不能为空")
    if not (api_base.startswith("http://") or api_base.startswith("https://")):
        raise HTTPException(status_code=400, detail="API Base URL 需以 http:// 或 https:// 开头")
    if not model:
        raise HTTPException(status_code=400, detail="模型名称不能为空")
    new_key = req.api_key.strip() if isinstance(req.api_key, str) else ""
    api_key = new_key if new_key else CONFIG.api_key
    ok = save_model_config({"api_base": api_base, "api_key": api_key, "model": model})
    if not ok:
        raise HTTPException(status_code=500, detail="无法保存模型配置")
    CONFIG.api_base = api_base
    CONFIG.model = model
    CONFIG.api_key = api_key
    try:
        reset_capability_cache()
    except Exception:
        pass
    log.info("model config updated: base=%s model=%s key=%s", api_base, model, bool(api_key))
    return _model_config_payload()


@app.post("/api/models")
async def list_models(
    req: ModelListRequest,
    token: str | None = Header(default=None, alias="X-DeepDive-Token"),
) -> dict[str, Any]:
    _check_token(token)
    base = (req.api_base or CONFIG.api_base or "").strip().rstrip("/")
    if not base:
        raise HTTPException(status_code=400, detail="请先填写 API Base URL")
    if not (base.startswith("http://") or base.startswith("https://")):
        raise HTTPException(status_code=400, detail="API Base URL 需以 http:// 或 https:// 开头")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    models_url = base if base.endswith("/models") else base + "/models"
    key = (req.api_key.strip() if isinstance(req.api_key, str) else "") or CONFIG.api_key
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(models_url, headers=headers)
    except Exception as e:
        log.warning("models list failed: %s", type(e).__name__)
        raise HTTPException(status_code=502, detail=f"无法连接模型服务（{type(e).__name__}）") from e
    if r.status_code in (401, 403):
        raise HTTPException(status_code=400, detail="API Key 认证失败或没有权限")
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"模型服务返回 HTTP {r.status_code}")
    try:
        data = r.json()
    except Exception as e:
        raise HTTPException(status_code=502, detail="模型服务返回非 JSON 响应") from e
    items: Any = []
    if isinstance(data, dict):
        items = data.get("data") or data.get("models") or []
    elif isinstance(data, list):
        items = data
    ids: list[str] = []
    if isinstance(items, list):
        for item in items:
            mid = None
            if isinstance(item, str):
                mid = item
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("name") or item.get("model")
            if mid is not None:
                s_id = str(mid).strip()
                if s_id and s_id not in ids:
                    ids.append(s_id)
    log.info("models list fetched: count=%d endpoint=%s", len(ids), models_url)
    return {"models": ids, "count": len(ids), "endpoint": models_url}


@app.post("/api/plan")
async def api_plan(req: PlanRequest, token: str | None = Header(default=None, alias="X-DeepDive-Token")) -> dict[str, Any]:
    _check_token(token)
    t0 = time.perf_counter()
    try:
        step = await plan_step_async(req)
    except ModelError as e:
        # Privacy: never log instruction text or upstream response bodies.
        log.warning("plan failed: %s", type(e).__name__)
        raise HTTPException(status_code=502, detail=str(e)) from e
    except Exception as e:  # defensive: never leak stack traces with secrets
        log.exception("unexpected plan error")
        raise HTTPException(status_code=500, detail=f"internal error: {type(e).__name__}") from e
    ms = (time.perf_counter() - t0) * 1000.0
    log.info(
        "plan step=%s addressed=%s done=%s actions=%s %.0fms",
        req.step,
        step.addressed,
        step.done,
        [a.get("act") for a in step.actions],
        ms,
    )
    data = step.model_dump()
    data["_latency_ms"] = round(ms, 1)
    return data


@app.post("/api/chat")
async def api_chat(req: ChatRequest, token: str | None = Header(default=None, alias="X-DeepDive-Token")) -> dict[str, Any]:
    _check_token(token)
    t0 = time.perf_counter()
    try:
        reply = await chat_reply_async(req)
    except ModelError as e:
        log.warning("chat failed: %s", type(e).__name__)
        raise HTTPException(status_code=502, detail=str(e)) from e
    except Exception as e:
        log.exception("unexpected chat error")
        raise HTTPException(status_code=500, detail=f"internal error: {type(e).__name__}") from e
    ms = (time.perf_counter() - t0) * 1000.0
    log.info("chat reply_chars=%d %.0fms", len(reply), ms)
    return {"reply": reply, "_latency_ms": round(ms, 1)}


@app.get("/")
async def root() -> dict[str, str]:
    return {"service": "DeepDive-Gateway", "health": "/api/health", "plan": "POST /api/plan"}
