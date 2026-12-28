#!/usr/bin/env python3
"""Smoke-test the on-device audio stack (Silero VAD + SenseVoice + CAM++) without a mic.

Uses macOS `say` + ffmpeg to synthesize a 16kHz mono utterance, then runs the
exact same models the client uses. All mutable state (voiceprint profile) is
isolated inside a temporary directory; the real ~/.deepdive is never touched.

Usage:
  .venv/bin/python scripts/smoke_audio.py
  .venv/bin/python scripts/smoke_audio.py --text "打开计算器" --expect "计算器" --route command
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepdive.config import CONFIG  # noqa: E402
from deepdive.client.audio import (  # noqa: E402
    FRAME_SIZE,
    SAMPLE_RATE,
    LocalSenseVoice,
    LocalSileroVAD,
)


def _list_voices() -> list[str]:
    try:
        r = subprocess.run(["/usr/bin/say", "-v", "?"], capture_output=True, text=True, timeout=10)
    except Exception:
        return []
    names: list[str] = []
    for line in r.stdout.splitlines():
        m = re.match(r"^(.+?)\s{2,}(\S+)\s+#", line)
        if m:
            names.append(m.group(1).strip())
    return names


def _pick_voice(requested: str) -> str:
    if requested and requested != "auto":
        return requested
    names = _list_voices()
    for cand in ("Tingting", "Meijia", "Eddy (中文（中国大陆）)", "Flo (中文（中国大陆）)"):
        for name in names:
            if name == cand or name.startswith(cand):
                return name
    for name in names:
        if "中文" in name:
            return name
    return "Meijia"


def synth(text: str, voice: str) -> np.ndarray:
    with tempfile.TemporaryDirectory(prefix="deepdive_audio_") as td:
        aiff = Path(td) / "utt.aiff"
        raw = Path(td) / "utt.f32"
        r = subprocess.run(["/usr/bin/say", "-v", voice, "-o", str(aiff), text], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"say failed: {r.stderr[:200]}")
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(aiff), "-ar", str(SAMPLE_RATE), "-ac", "1", "-f", "f32le", str(raw)],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {r.stderr[:200]}")
        return np.frombuffer(raw.read_bytes(), dtype=np.float32).copy()


def _clean(text: str) -> str:
    return re.sub(r"[\s，。,.!！?？~、：:；;\"'“”‘’]", "", (text or "")).lower()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default="取消", help="utterance to synthesize")
    ap.add_argument("--expect", default="", help="expected substring in transcript (default: --text)")
    ap.add_argument("--route", default="any", choices=["any", "stop", "command"], help="expected instruction routing")
    ap.add_argument("--voice", default="auto")
    args = ap.parse_args()

    expected = _clean(args.expect or args.text)
    voice = _pick_voice(args.voice)

    from deepdive.client.app import is_reject_text, is_stop_text

    with tempfile.TemporaryDirectory(prefix="deepdive_audio_profile_") as profile_dir:
        CONFIG.data_dir = Path(profile_dir) / "data"
        audio = synth(args.text, voice)
        print(f"synth: {len(audio) / SAMPLE_RATE:.2f}s @ {SAMPLE_RATE}Hz voice={voice!r}")

        engine = LocalSenseVoice()
        vad = LocalSileroVAD()
        profile_path = Path(engine.voiceprint.profile_path)
        if not str(profile_path).startswith(str(CONFIG.data_dir)):
            print(f"FAIL: voiceprint profile is not isolated: {profile_path}")
            return 1
        print(f"sherpa models: asr_ready={engine.ready} vad_ready={vad.ready} voiceprint_ready={engine.voiceprint.ready}")

        if vad.ready:
            speech_frames = 0
            total_frames = 0
            for i in range(0, len(audio) - FRAME_SIZE + 1, FRAME_SIZE):
                total_frames += 1
                if vad.is_speech_frame(audio[i : i + FRAME_SIZE]):
                    speech_frames += 1
            print(f"VAD: {speech_frames}/{total_frames} frames speech")

        tr = engine.transcribe(audio, is_partial=False, voiceprint=True)
        print(f"ASR: text={tr.text!r} lang={tr.lang} emotion={tr.emotion} aed={tr.aed_tags} asr_ms={tr.asr_ms:.0f}")
        print(
            f"Voiceprint: zone={tr.voiceprint_zone} score={tr.voiceprint_score} "
            f"pass={tr.voiceprint_pass} ms={tr.voiceprint_ms:.0f}"
        )

        got = _clean(tr.text)
        text_ok = bool(got) and (expected in got)
        route = "stop" if (is_stop_text(tr.text) or is_reject_text(tr.text)) else "command"
        route_ok = args.route == "any" or route == args.route

        if tr.embedding is not None:
            first = engine.voiceprint.confirm_owner(tr.embedding)
            second = engine.voiceprint.confirm_owner(tr.embedding)
            print(
                f"Voiceprint self-calibration: first={first} second={second} "
                f"calibrated={engine.voiceprint.is_calibrated} profile={profile_path.exists()}"
            )
            if not profile_path.exists():
                print("FAIL: calibration did not write into the isolated temp profile")
                return 1

        print(f"Expectation: expected={expected!r} text_ok={text_ok} route={route} route_ok={route_ok}")
        if not (text_ok and route_ok):
            print("FAIL: ASR result did not match expected text/route")
            return 1
        print("OK")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
