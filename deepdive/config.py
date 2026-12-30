"""Central configuration loaded from environment / .env (no external deps)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv(path: Path) -> set[str]:
    """Load .env into os.environ; return keys that came only from .env."""
    loaded: set[str] = set()
    if not path.is_file():
        return loaded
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
                loaded.add(key)
    except Exception:
        pass
    return loaded


_DOTENV_KEYS: set[str] = _load_dotenv(ROOT / ".env")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, lo: int | None = None, hi: int | None = None) -> int:
    raw = os.environ.get(name)
    try:
        val = int(str(raw).strip()) if raw not in (None, "") else int(default)
    except Exception:
        val = int(default)
    if lo is not None:
        val = max(lo, val)
    if hi is not None:
        val = min(hi, val)
    return val


def _env_float(name: str, default: float, lo: float | None = None, hi: float | None = None) -> float:
    raw = os.environ.get(name)
    try:
        val = float(str(raw).strip()) if raw not in (None, "") else float(default)
    except Exception:
        val = float(default)
    if lo is not None:
        val = max(lo, val)
    if hi is not None:
        val = min(hi, val)
    return val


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
    gateway_port: int = field(default_factory=lambda: _env_int("DEEPDIVE_GATEWAY_PORT", 8151, 1, 65535))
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
    jpeg_quality: int = field(default_factory=lambda: _env_int("DEEPDIVE_JPEG_QUALITY", 72, 20, 95))
    image_max_width: int = field(default_factory=lambda: _env_int("DEEPDIVE_IMAGE_MAX_WIDTH", 1920, 800, 2560))
    display_index: int = field(default_factory=lambda: _env_int("DEEPDIVE_DISPLAY_INDEX", 0, 0, 15))
    screen_stream_enabled: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_STREAM_ENABLED", True))
    stream_interval_ms: int = field(default_factory=lambda: _env_int("DEEPDIVE_STREAM_INTERVAL_MS", 550, 200, 5000))
    stream_max_age_ms: int = field(default_factory=lambda: _env_int("DEEPDIVE_STREAM_MAX_AGE_MS", 700, 100, 3000))
    show_status: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_SHOW_STATUS", True))
    show_control_bar: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_SHOW_CONTROL_BAR", True))
    appearance: str = field(default_factory=lambda: (os.environ.get("DEEPDIVE_APPEARANCE", "auto") or "auto").strip().lower())
    light_theme: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_LIGHT_THEME", False))
    max_steps: int = field(default_factory=lambda: _env_int("DEEPDIVE_MAX_STEPS", 10, 1, 50))
    tts_voice: str = field(default_factory=lambda: os.environ.get("DEEPDIVE_TTS_VOICE", ""))
    cursor_speed: float = field(default_factory=lambda: _env_float("DEEPDIVE_CURSOR_SPEED", 1.0, 0.25, 4.0))
    click_animate: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_CLICK_ANIMATE", True))
    click_hover_ms: int = field(default_factory=lambda: _env_int("DEEPDIVE_CLICK_HOVER_MS", 20, 0, 500))
    metrics_enabled: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_METRICS", True))
    metrics_max_mb: float = field(default_factory=lambda: _env_float("DEEPDIVE_METRICS_MAX_MB", 5.0, 0.05, 200.0))
    memory_enabled: bool = field(default_factory=lambda: _env_bool("DEEPDIVE_MEMORY_ENABLED", True))
    memory_days: float = field(default_factory=lambda: _env_float("DEEPDIVE_MEMORY_DAYS", 7.0, 0.1, 3650.0))
    confirm_ttl: float = field(default_factory=lambda: _env_float("DEEPDIVE_CONFIRM_TTL", 30.0, 1.5, 600.0))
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


# Runtime-editable preferences persisted by the settings panel. Each entry maps
# a Config field to (env var, type, min, max). Precedence at startup:
# process env > ~/.deepdive/prefs.json > .env value > built-in default.
PREF_SPECS: dict[str, tuple[str, str, float | None, float | None]] = {
    "voice_reply": ("DEEPDIVE_VOICE_REPLY", "bool", None, None),
    "cursor_speed": ("DEEPDIVE_CURSOR_SPEED", "float", 0.25, 4.0),
    "click_animate": ("DEEPDIVE_CLICK_ANIMATE", "bool", None, None),
    "click_hover_ms": ("DEEPDIVE_CLICK_HOVER_MS", "int", 0, 500),
    "screen_stream_enabled": ("DEEPDIVE_STREAM_ENABLED", "bool", None, None),
    "stream_interval_ms": ("DEEPDIVE_STREAM_INTERVAL_MS", "int", 200, 5000),
    "image_max_width": ("DEEPDIVE_IMAGE_MAX_WIDTH", "int", 800, 2560),
    "jpeg_quality": ("DEEPDIVE_JPEG_QUALITY", "int", 20, 95),
    "memory_enabled": ("DEEPDIVE_MEMORY_ENABLED", "bool", None, None),
    "show_status": ("DEEPDIVE_SHOW_STATUS", "bool", None, None),
    "show_control_bar": ("DEEPDIVE_SHOW_CONTROL_BAR", "bool", None, None),
    "appearance": ("DEEPDIVE_APPEARANCE", "choice", None, None),
    "light_theme": ("DEEPDIVE_LIGHT_THEME", "bool", None, None),
}

PREF_CHOICES: dict[str, tuple[str, ...]] = {"appearance": ("auto", "light", "dark")}


def _parse_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return False


def _coerce_pref(key: str, value: object) -> object | None:
    spec = PREF_SPECS.get(key)
    if spec is None:
        return None
    _env_name, kind, lo, hi = spec
    if kind == "bool":
        return _parse_bool(value)
    if kind == "choice":
        val = str(value or "").strip().lower()
        choices = PREF_CHOICES.get(key, ())
        return val if val in choices else None
    if isinstance(value, bool):
        return None
    try:
        num = float(value)
    except Exception:
        return None
    if num != num or num in (float("inf"), float("-inf")):
        return None
    if lo is not None:
        num = max(float(lo), num)
    if hi is not None:
        num = min(float(hi), num)
    return int(round(num)) if kind == "int" else float(num)


def load_prefs(path: Path | None = None) -> dict[str, object]:
    p = Path(path) if path is not None else (CONFIG.data_dir / "prefs.json")
    try:
        if not p.is_file():
            return {}
        obj = json.loads(p.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def save_prefs(updates: dict[str, object], path: Path | None = None) -> dict[str, object]:
    """Merge validated updates into prefs.json (atomic replace). Returns merged dict."""
    p = Path(path) if path is not None else (CONFIG.data_dir / "prefs.json")
    merged = load_prefs(p)
    for key, value in (updates or {}).items():
        coerced = _coerce_pref(str(key), value)
        if coerced is not None:
            merged[str(key)] = coerced
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        pass
    return merged


def apply_prefs(
    prefs: dict[str, object],
    cfg: Config | None = None,
    env: dict[str, str] | None = None,
    dotenv_keys: set[str] | None = None,
) -> list[str]:
    """Apply saved prefs to cfg.

    Precedence: process env > saved prefs > .env values > built-in defaults.
    A key is skipped only when it is set in the process environment (not merely
    loaded from .env), so settings-panel changes survive restarts even if
    .env spells out the default value.
    """
    target = cfg if cfg is not None else CONFIG
    if env is None:
        environ = os.environ
        dotenv = _DOTENV_KEYS
    else:
        environ = env
        dotenv = set() if dotenv_keys is None else set(dotenv_keys)
    applied: list[str] = []
    if not isinstance(prefs, dict):
        return applied
    for key, (env_name, _kind, _lo, _hi) in PREF_SPECS.items():
        if key not in prefs:
            continue
        if environ.get(env_name) not in (None, "") and env_name not in dotenv:
            continue
        if key == "appearance":
            val = str(prefs[key] or "").strip().lower()
            if val not in PREF_CHOICES["appearance"]:
                continue
            target.appearance = val
            applied.append(key)
            continue
        coerced = _coerce_pref(key, prefs[key])
        if coerced is None:
            continue
        try:
            setattr(target, key, coerced)
            applied.append(key)
        except Exception:
            continue
    return applied


CONFIG = Config()
apply_prefs(load_prefs())


def model_config_path(cfg: Config | None = None) -> Path:
    target = cfg if cfg is not None else CONFIG
    return target.data_dir / "model.json"


def load_model_config(path: Path | None = None) -> dict[str, str]:
    p = Path(path) if path is not None else model_config_path()
    try:
        if not p.is_file():
            return {}
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        out: dict[str, str] = {}
        for key in ("api_base", "api_key", "model"):
            if key in raw and raw[key] is not None:
                val = str(raw[key])
                out[key] = val.rstrip("/") if key == "api_base" else val
        return out
    except Exception:
        return {}


def apply_model_config(cfg: Config | None = None, path: Path | None = None) -> list[str]:
    target = cfg if cfg is not None else CONFIG
    data = load_model_config(path)
    applied: list[str] = []
    for key in ("api_base", "api_key", "model"):
        if key not in data:
            continue
        val = str(data[key])
        if key == "api_base":
            val = val.rstrip("/")
        setattr(target, key, val)
        applied.append(key)
    return applied


def save_model_config(data: dict[str, str], path: Path | None = None) -> bool:
    p = Path(path) if path is not None else model_config_path()
    payload = {
        "api_base": str(data.get("api_base", "") or "").rstrip("/"),
        "api_key": str(data.get("api_key", "") or ""),
        "model": str(data.get("model", "") or ""),
    }
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
        tmp.replace(p)
        try:
            os.chmod(p, 0o600)
        except Exception:
            pass
        return True
    except Exception:
        return False
