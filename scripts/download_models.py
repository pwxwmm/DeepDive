#!/usr/bin/env python3
"""Download DeepDive edge ONNX models into ./models:

  1. Silero VAD v5 (silero_vad.onnx, ~630 KB)
  2. 3D-Speaker CAM++ voiceprint (3dspeaker_campplus.onnx, ~28 MB)
  3. SenseVoice-Small int8 (sense-voice-int8/model.int8.onnx + tokens.txt, ~239 MB)

Uses HuggingFace mirror (https://hf-mirror.com by default) with parallel range
downloads because GitHub release assets are often very slow on some networks.
Override with DEEPDIVE_HF_MIRROR=...
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXPECTED_SHA256 = {
    "silero_vad.onnx": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
    "3dspeaker_campplus.onnx": "e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25",
    "sense-voice-int8/model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "sense-voice-int8/tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
}


def _sha256_file(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ""


def _verified(path: Path, min_size: int) -> bool:
    if not path.is_file() or path.stat().st_size < min_size:
        return False
    rel = path.relative_to(CONFIG.models_dir).as_posix()
    expected = EXPECTED_SHA256.get(rel)
    if expected and _sha256_file(path) != expected:
        print(f"[Mismatch] {rel}: checksum differs from pinned SHA-256; re-downloading", flush=True)
        return False
    return True

from deepdive.config import CONFIG  # noqa: E402

HF_MIRROR = os.environ.get("DEEPDIVE_HF_MIRROR", "https://hf-mirror.com").rstrip("/")
SV_REPO = f"{HF_MIRROR}/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main"
SV_MODEL_URL = f"{SV_REPO}/model.int8.onnx"
SV_TOKENS_URL = f"{SV_REPO}/tokens.txt"
CAMPPLUS_URL = (
    f"{HF_MIRROR}/csukuangfj/speaker-embedding-models/resolve/main/"
    "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
)

SILERO_URL = f"{HF_MIRROR}/R4kSo1997/sherpa-onnx-silero-vad-v5/resolve/main/silero_vad.onnx"

# Fallbacks (GitHub release assets; potentially slow)
SILERO_GH_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
CAMPPLUS_GH_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
)
SENSEVOICE_GH_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
)


def _content_length(url: str) -> int:
    try:
        r = subprocess.run(["curl", "-sIL", "-m", "30", url], capture_output=True, text=True, timeout=40)
        sizes: list[int] = []
        for line in r.stdout.splitlines():
            if line.lower().startswith("content-length:"):
                try:
                    sizes.append(int(line.split(":", 1)[1].strip()))
                except Exception:
                    pass
        return sizes[-1] if sizes else 0
    except Exception:
        return 0


def _curl(url: str, dst: Path, extra: list[str] | None = None, timeout: float | None = None) -> None:
    cmd = ["curl", "-sSL", "--fail", "--retry", "4", "--retry-delay", "2", "-o", str(dst)]
    if extra:
        cmd += extra
    cmd.append(url)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"curl failed ({r.returncode}): {r.stderr.strip()[:200]}")


def _download_file(url: str, dst: Path, connections: int = 8) -> None:
    """Download url -> dst, using parallel HTTP Range requests for big files."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    total = _content_length(url)
    print(f"[Download] {url}\n        -> {dst} ({total / 1e6:.1f} MB)" if total else f"[Download] {url}\n        -> {dst}", flush=True)
    t0 = time.time()
    if total <= 0 or total < 2 * 1024 * 1024:
        tmp = dst.with_suffix(dst.suffix + ".part")
        _curl(url, tmp, timeout=600)
        tmp.replace(dst)
        print(f"[OK] {dst.name} ({dst.stat().st_size / 1e6:.1f} MB, {time.time() - t0:.1f}s)", flush=True)
        return

    chunk = total // connections + 1
    parts: list[Path] = []
    jobs: list[tuple[int, int, int, Path]] = []
    for i in range(connections):
        s = i * chunk
        e = min(total - 1, (i + 1) * chunk - 1)
        if s > e:
            break
        part = dst.with_suffix(dst.suffix + f".part{i}")
        part.unlink(missing_ok=True)
        parts.append(part)
        jobs.append((i, s, e, part))

    def worker(job: tuple[int, int, int, Path]) -> None:
        _i, s, e, part = job
        expected = e - s + 1
        have = part.stat().st_size if part.exists() else 0
        if have == expected:
            return
        if have > expected:
            part.unlink(missing_ok=True)
            have = 0
        if have > 0:
            # Resume a partial chunk from where it stopped.
            rem = part.with_suffix(part.suffix + ".rem")
            _curl(url, rem, extra=["-r", f"{s + have}-{e}"], timeout=900)
            with open(part, "ab") as out_f, open(rem, "rb") as in_f:
                shutil.copyfileobj(in_f, out_f, 1024 * 1024)
            rem.unlink(missing_ok=True)
            if part.stat().st_size != expected:
                raise RuntimeError(f"resume size mismatch for {part.name}")
            return
        _curl(url, part, extra=["-r", f"{s}-{e}"], timeout=900)

    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        futures = [ex.submit(worker, j) for j in jobs]
        for f in futures:
            f.result()

    tmp = dst.with_suffix(dst.suffix + ".part")
    with open(tmp, "wb") as out:
        for part in parts:
            with open(part, "rb") as f:
                shutil.copyfileobj(f, out, 1024 * 1024)
            part.unlink(missing_ok=True)
    size = tmp.stat().st_size
    if size != total:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"size mismatch for {dst.name}: got {size}, expected {total}")
    tmp.replace(dst)
    print(f"[OK] {dst.name} ({size / 1e6:.1f} MB, {time.time() - t0:.1f}s)", flush=True)


def _download_file_with_fallback(primary: str, fallback: str, dst: Path, connections: int = 8) -> None:
    try:
        _download_file(primary, dst, connections=connections)
    except Exception as e:
        print(f"[Warn] primary source failed ({e}); trying fallback...", flush=True)
        _download_file(fallback, dst, connections=4)


def _download_sensevoice_github(sv_dir: Path) -> None:
    archive = sv_dir.parent / "sense-voice-int8.tar.bz2"
    _download_file(SENSEVOICE_GH_URL, archive, connections=4)
    print(f"[Extract] {archive} -> {sv_dir}", flush=True)
    sv_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:bz2") as tf:
        for member in tf.getmembers():
            base = Path(member.name).name
            if base in ("model.int8.onnx", "tokens.txt") and member.isfile():
                src_f = tf.extractfile(member)
                if src_f is not None:
                    with open(sv_dir / base, "wb") as out_f:
                        shutil.copyfileobj(src_f, out_f)
    archive.unlink(missing_ok=True)


def main() -> None:
    models_dir = CONFIG.models_dir
    sv_dir = CONFIG.sensevoice_dir
    models_dir.mkdir(parents=True, exist_ok=True)
    sv_dir.mkdir(parents=True, exist_ok=True)

    # 1) Silero VAD
    silero_dst = models_dir / "silero_vad.onnx"
    if _verified(silero_dst, 100_000):
        print(f"[Skip] {silero_dst}")
    else:
        _download_file_with_fallback(SILERO_URL, SILERO_GH_URL, silero_dst, connections=1)

    # 2) CAM++
    campplus_dst = models_dir / "3dspeaker_campplus.onnx"
    if _verified(campplus_dst, 10_000_000):
        print(f"[Skip] {campplus_dst}")
    else:
        _download_file_with_fallback(CAMPPLUS_URL, CAMPPLUS_GH_URL, campplus_dst, connections=8)

    # 3) SenseVoice-Small int8
    sv_model = sv_dir / "model.int8.onnx"
    sv_tokens = sv_dir / "tokens.txt"
    if _verified(sv_model, 100_000_000) and _verified(sv_tokens, 1):
        print(f"[Skip] {sv_model}")
    else:
        sv_model.unlink(missing_ok=True)
        sv_tokens.unlink(missing_ok=True)
        try:
            _download_file(SV_TOKENS_URL, sv_tokens, connections=1)
            _download_file(SV_MODEL_URL, sv_model, connections=8)
        except Exception as e:
            print(f"[Warn] HF mirror failed ({e}); trying GitHub archive...", flush=True)
            _download_sensevoice_github(sv_dir)
        if not all(p.is_file() and p.stat().st_size for p in (sv_model, sv_tokens)):
            raise RuntimeError(f"Missing SenseVoice model or tokens in {sv_dir}")

    # Supply-chain gate: refuse to continue with corrupted/unexpected weights.
    for rel, expected in EXPECTED_SHA256.items():
        path = models_dir / rel
        actual = _sha256_file(path)
        if actual != expected:
            path.unlink(missing_ok=True)
            raise RuntimeError(f"SHA-256 verification failed for {rel}: got {actual[:16] or 'missing'}, expected {expected[:16]}")
        print(f"[SHA256 OK] {rel}")

    print("\n[OK] DeepDive edge ONNX models are ready in:", models_dir)


if __name__ == "__main__":
    main()
