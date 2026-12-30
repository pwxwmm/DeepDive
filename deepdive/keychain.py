"""Small, dependency-free macOS Keychain store for model credentials.

Secrets are passed to ``security`` over stdin (``-w`` as the final option), not
in process arguments.  No plaintext secret is ever logged or included in errors.
"""
from __future__ import annotations

import shutil
import subprocess
import sys

SERVICE = "com.deepdive.client.model"
ACCOUNT = "default"


def available() -> bool:
    return sys.platform == "darwin" and shutil.which("security") is not None


def load_secret(service: str = SERVICE, account: str = ACCOUNT) -> str:
    if not available():
        return ""
    try:
        proc = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode != 0:
            return ""
        return proc.stdout.rstrip("\r\n")
    except Exception:
        return ""


def save_secret(secret: str, service: str = SERVICE, account: str = ACCOUNT) -> bool:
    if not available():
        return False
    value = str(secret or "")
    if not value:
        return True
    try:
        # `security` prompts for the password when -w is last. Feeding stdin
        # avoids exposing the API key in argv / local process inspection.
        proc = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", service, "-a", account, "-w"],
            input=value + "\n",
            capture_output=True,
            text=True,
            timeout=8,
        )
        return proc.returncode == 0
    except Exception:
        return False


def delete_secret(service: str = SERVICE, account: str = ACCOUNT) -> bool:
    if not available():
        return False
    try:
        proc = subprocess.run(
            ["security", "delete-generic-password", "-s", service, "-a", account],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return proc.returncode == 0
    except Exception:
        return False
