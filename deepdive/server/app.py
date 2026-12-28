"""DeepDive Gateway — zero-GPU FastAPI orchestrator.

Run locally:
    uvicorn deepdive.server.app:app --host 127.0.0.1 --port 8151
"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from .. import __version__
from ..config import CONFIG
from ..planner import ModelError, aclose_async_client, chat_completions_url, plan_step_async
from ..protocol import PlanRequest

log = logging.getLogger("deepdive.gateway")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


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


@app.get("/")
async def root() -> dict[str, str]:
    return {"service": "DeepDive-Gateway", "health": "/api/health", "plan": "POST /api/plan"}
