"""Central configuration loaded from environment / .env (no external deps)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception:
        pass


_load_dotenv(ROOT / ".env")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    # model endpoint
    api_base: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_API_BASE", "").rstrip("/"))
    api_key: str = field(
        default_factory=lambda: (
            "" if _env_bool("DEEPDIVE_CLIENT_ONLY", False) else os.environ.get("DEEPDIVE_API_KEY", "")
        )
    )
    model: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_MODEL", "deepseek-v4-flash"))

    # gateway
    gateway_host: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_GATEWAY_HOST", "127.0.0.1"))
    gateway_port: int = field(default_factory=lambda: int(os.environ.get("DEEPDIVE_GATEWAY_PORT", "8151")))
    gateway_url: str = field(
        default_factory=lambda: os.environ.get("DEEPDIVE_GATEWAY_URL", "http://127.0.0.1:8151").rstrip("/")
    )
    gateway_token: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_GATEWAY_TOKEN", ""))

    # paths
    root: Path = ROOT
    data_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("DEEPDIVE_DATA_DIR", str(Path.home() / ".deepdive"))).expanduser()
    )
    models_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("DEEPDIVE_MODELS_DIR", str(ROOT / "models"))).expanduser()
    )

    # client behavior
    start_awake: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_START_AWAKE", True))
    voice_reply: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_VOICE_REPLY", False))
    voiceprint_enabled: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_VOICEPRINT", True))
    jpeg_quality: int = field(default_factory=lambda: int(os.environ.get("DEEPDIVE_JPEG_QUALITY", "72")))
    show_status: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_SHOW_STATUS", True))
    max_steps: int = field(default_factory=lambda: int(os.environ.get("DEEPDIVE_MAX_STEPS", "10")))
    tts_voice: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_TTS_VOICE", ""))
    cursor_speed: float = field(default_factory=lambda: max(0.25, min(4.0, float(os.environ.get("DEEPDIVE_CURSOR_SPEED", "1.0")))))
    click_animate: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_CLICK_ANIMATE", True))
    click_hover_ms: int = field(default_factory=lambda: max(0, min(500, int(os.environ.get("DEEPDIVE_CLICK_HOVER_MS", "20")))))
    metrics_enabled: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_METRICS", True))
    memory_enabled: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_MEMORY_ENABLED", True))
    memory_days: float = field(default_factory=lambda: max(0.1, float(os.environ.get("DEEPDIVE_MEMORY_DAYS", "7"))))
    private_apps: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_PRIVATE_APPS", ""))
    hotkey_pen: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_HOTKEY_PEN", "alt+d"))
    hotkey_sleep: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_HOTKEY_SLEEP", "alt+s"))
    hotkey_text: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_HOTKEY_TEXT", "alt+t"))

    @property
    def sensevoice_dir(self) -> Path:
        return self.models_dir / "sense-voice-int8"

    @property
    def silero_path(self) -> Path:
        return self.models_dir / "silero_vad.onnx"

    @property
    def campplus_path(self) -> Path:
        return self.models_dir / "3dspeaker_campplus.onnx"


CONFIG = Config()
