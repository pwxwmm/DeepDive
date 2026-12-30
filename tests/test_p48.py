"""P48 static release/packaging guards for the GitHub macOS pipeline."""
from __future__ import annotations

import plistlib
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_hardened_runtime_entitlements_include_microphone():
    with open(ROOT / "packaging" / "entitlements.plist", "rb") as f:
        ent = plistlib.load(f)
    assert ent.get("com.apple.security.device.audio-input") is True
    assert ent.get("com.apple.security.cs.allow-unsigned-executable-memory") is True


def test_release_workflow_builds_self_contained_app_and_cleans_secrets():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "scripts/build_release.sh" in text
    assert "schedule" not in text
    assert "workflow_dispatch" in text and '"v*"' in text
    assert "scripts/notarize_macos.sh" in text and "scripts/package_dmg.sh" in text
    # Cleanup must come after the signing/publishing steps, never before signing.
    assert text.rfind("Clean up temporary signing credentials") > text.rfind("Sign, notarize, staple and package")
    assert text.rfind("Clean up temporary signing credentials") > text.rfind("Publish GitHub Release")
    assert "if: always()" in text
    assert "secrets." not in "\n".join(line for line in text.splitlines() if re.match(r"\s*if:", line))
    assert "frozen_entry.py" in (ROOT / "DeepDive.spec").read_text(encoding="utf-8")
    assert "pytest" in ci and "DEEPDIVE_API_KEY" in ci


def test_packaging_scripts_avoid_bad_mktemp_and_deep_signing():
    notarize = (ROOT / "scripts" / "notarize_macos.sh").read_text(encoding="utf-8")
    assert "deepdive-notary.XXXXXX" in notarize
    assert ".XXXXXX.p8" not in notarize
    sign = (ROOT / "scripts" / "sign_macos_app.sh").read_text(encoding="utf-8")
    assert "Never uses --deep" in sign
    assert "--force --deep" not in sign
    assert "--options runtime" in sign
    spec = (ROOT / "DeepDive.spec").read_text(encoding="utf-8")
    assert '"onnxruntime"' not in spec
