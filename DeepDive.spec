# -*- mode: python ; coding: utf-8 -*-
"""Self-contained DeepDive.app (PyInstaller onedir + macOS BUNDLE)."""
from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepdive import __version__  # noqa: E402

datas = [(str(ROOT / "deepdive" / "client" / "assets"), "deepdive/client/assets")]
models_dir = ROOT / "models"
if (models_dir / "silero_vad.onnx").is_file() and (models_dir / "sense-voice-int8" / "model.int8.onnx").is_file():
    datas.append((str(models_dir), "models"))
else:
    print("WARNING: edge models missing; building WITHOUT bundled models (selfcheck will fail).")

binaries = []
hiddenimports = []

# Native/extension-heavy dependencies with data files or dynamic imports.
for package in (
    "sherpa_onnx",
    "sounddevice",
    "_sounddevice_data",
    "Quartz",
    "AppKit",
    "ApplicationServices",
    "objc",
):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h

hiddenimports += collect_submodules("uvicorn")
hiddenimports += [m for m in collect_submodules("pynput") if "._util" not in m or True]
hiddenimports += [
    "pynput.keyboard._darwin",
    "pynput.mouse._darwin",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PIL._imaging",
    "deepdive.server.app",
    "deepdive.client.app",
    "scripts.app_entry",
]

a = Analysis(
    [str(ROOT / "scripts" / "frozen_entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tkinter", "matplotlib", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DeepDive",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="DeepDive",
)
app = BUNDLE(
    coll,
    name="DeepDive.app",
    icon=str(ROOT / "deepdive" / "client" / "assets" / "DeepDive.icns"),
    bundle_identifier="com.deepdive.client",
    info_plist={
        "CFBundleDisplayName": "DeepDive 深潜",
        "CFBundleName": "DeepDive",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "LSApplicationCategoryType": "public.app-category.productivity",
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "DeepDive 需要麦克风用于本地语音识别，音频不会上传。",
        "NSAppleEventsUsageDescription": "DeepDive 使用系统自动化切换应用窗口。",
        "NSPrincipalClass": "NSApplication",
    },
)
