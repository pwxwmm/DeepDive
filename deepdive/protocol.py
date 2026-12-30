"""Wire protocol models shared by the gateway and the macOS client."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ScreenContext(BaseModel):
    screen_w: int = 1440
    screen_h: int = 900
    foreground_app: str = ""
    foreground_title: str = ""
    open_windows: list[str] = Field(default_factory=list)
    ax_controls: list[dict[str, Any]] = Field(default_factory=list)
    ax_fingerprint: str = ""
    mode: str = "control"  # "control" | "annotate"
    platform: str = "macos"


class PlanRequest(BaseModel):
    frame_b64: str
    user_text: str
    context: ScreenContext = Field(default_factory=ScreenContext)
    history: list[str] = Field(default_factory=list)
    step: int = 1
    goal: str = ""
    goal_plan: list[str] = Field(default_factory=list)
    goal_completed: list[str] = Field(default_factory=list)
    live_steering: list[str] = Field(default_factory=list)
    addressee_hint: str = ""  # "" | "force" | "uncertain"
    addressee_ctx: dict[str, Any] = Field(default_factory=dict)
    memory_recent: list[str] = Field(default_factory=list)
    early_opened: list[str] = Field(default_factory=list)
    user_drew_ink: bool = False
    stuck_hint: str = ""


class StepResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    addressed: bool = True
    reason: str = ""
    plan: list[str] = Field(default_factory=list)
    completed: list[str] = Field(default_factory=list)
    next_step: str = ""
    progress: str = ""
    done: bool = True
    sensitive: bool = False
    speak: str = ""
    explanation: str = ""
    actions: list[dict[str, Any]] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)


class ChatRequest(BaseModel):
    """Fast conversational turn used by call mode (no screenshot / AX)."""

    user_text: str
    history: list[dict[str, Any]] = Field(default_factory=list)
    memory_recent: list[str] = Field(default_factory=list)


class ModelConfigUpdate(BaseModel):
    api_base: str = ""
    model: str = ""
    api_key: str | None = None


class ModelListRequest(BaseModel):
    api_base: str = ""
    api_key: str | None = None
