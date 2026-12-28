"""Privacy boundary helpers: block screenshots/AX from sensitive apps/windows."""
from __future__ import annotations

from ..config import CONFIG

DEFAULT_PRIVATE_APPS = (
    "1password",
    "bitwarden",
    "keychain access",
    "keysmith",
    "passwords",
    "密码",
    "钱包",
    "wallet",
)
PRIVATE_TITLE_HINTS = (
    "inprivate",
    "private browsing",
    "private window",
    "无痕",
    "隐私浏览",
    "隐私模式",
    "私密浏览",
)


def configured_private_apps() -> list[str]:
    extra_raw = str(getattr(CONFIG, "private_apps", "") or "")
    extra = [x.strip().lower() for x in extra_raw.split(",") if x.strip()]
    out: list[str] = list(DEFAULT_PRIVATE_APPS)
    for x in extra:
        if x not in out:
            out.append(x)
    return out


def is_private_window(app: str, title: str = "") -> bool:
    a = (app or "").strip().lower()
    t = (title or "").strip().lower()
    if not a and not t:
        return False
    if a and any(p and p in a for p in configured_private_apps()):
        return True
    if t and any(h in t for h in PRIVATE_TITLE_HINTS):
        return True
    return False
