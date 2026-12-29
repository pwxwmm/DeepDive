"""P18 regression tests: macOS .app bundle builder."""
from __future__ import annotations

import os
import plistlib
import stat
import subprocess
from pathlib import Path

from deepdive import __version__

ROOT = Path(__file__).parents[1]


def test_build_app_script_creates_valid_bundle(tmp_path):
    r = subprocess.run(
        ["/bin/bash", str(ROOT / "scripts" / "build_app.sh"), str(tmp_path)],
        capture_output=True, text=True, timeout=20,
    )
    assert r.returncode == 0, r.stderr
    app = tmp_path / "DeepDive.app"
    plist_path = app / "Contents" / "Info.plist"
    exe = app / "Contents" / "MacOS" / "DeepDive"
    assert plist_path.is_file() and exe.is_file()
    mode = exe.stat().st_mode
    assert mode & stat.S_IXUSR
    with open(plist_path, "rb") as f:
        info = plistlib.load(f)
    assert info["CFBundleIdentifier"] == "com.deepdive.client"
    assert info["CFBundleExecutable"] == "DeepDive"
    assert info["LSUIElement"] is True
    assert "NSMicrophoneUsageDescription" in info
    assert info["CFBundleShortVersionString"] == __version__
    assert info["CFBundleVersion"] == __version__
    assert info["CFBundleIconFile"] == "AppIcon"
    assert info["LSApplicationCategoryType"] == "public.app-category.productivity"
    if Path("/usr/bin/iconutil").exists():
        icon = app / "Contents" / "Resources" / "AppIcon.icns"
        assert icon.is_file() and icon.stat().st_size > 1000
    text = exe.read_text(encoding="utf-8")
    assert "scripts/app_entry.py" in text
    assert str(ROOT) in text  # absolute checkout path embedded at build time
    assert "exec " in text  # exec replaces bash so LaunchServices owns a real NSApplication
    # Launcher must be valid shell syntax.
    r2 = subprocess.run(["/bin/bash", "-n", str(exe)], capture_output=True, text=True, timeout=10)
    assert r2.returncode == 0, r2.stderr
    # Optional: macOS plutil validates the plist.
    if Path("/usr/bin/plutil").exists():
        r3 = subprocess.run(["/usr/bin/plutil", "-lint", str(plist_path)], capture_output=True, text=True, timeout=10)
        assert r3.returncode == 0, r3.stdout + r3.stderr
