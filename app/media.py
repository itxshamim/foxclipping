"""Reading videos with ffmpeg: size, length, sound, a still frame."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np

RATE = 16000          # speech is handled as 16 kHz mono


class MediaError(RuntimeError):
    pass


def probe(path: Path) -> dict:
    """{'duration', 'width', 'height', 'has_audio', 'has_video'} of a file."""
    p = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                       capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise MediaError("This file could not be read as a video.")
    info = json.loads(p.stdout or "{}")
    streams = info.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    w, h = (int(video.get("width") or 0), int(video.get("height") or 0)) if video else (0, 0)
    rot = 0
    if video:
        for sd in video.get("side_data_list") or []:
            if "rotation" in sd:
                rot = abs(int(sd["rotation"])) % 180
        rot = rot or abs(int((video.get("tags") or {}).get("rotate", 0))) % 180
    if rot == 90:                         # phone videos stored sideways
        w, h = h, w
    dur = float((info.get("format") or {}).get("duration") or 0)
    return {"duration": dur, "width": w, "height": h, "has_audio": audio is not None, "has_video": video is not None}


def audio_samples(path: Path) -> np.ndarray:
    """The whole sound track as 16 kHz mono 16-bit samples."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                       capture_output=True, timeout=3600)
    if p.returncode != 0 or not p.stdout:
        raise MediaError("The sound of this video could not be read.")
    return np.frombuffer(p.stdout, dtype="<i2").copy()


def loudness(samples: np.ndarray) -> np.ndarray:
    """Loudness of each second, in decibels (quiet is very negative)."""
    n = len(samples) // RATE
    if n == 0:
        return np.zeros(0)
    x = samples[: n * RATE].reshape(n, RATE).astype(np.float32) / 32768.0
    return 20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) + 1e-6)


def still(path: Path, at: float, out: Path, width: int = 720) -> bool:
    p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, at):.2f}", "-i", str(path), "-frames:v", "1",
                        "-vf", f"scale={width}:-2", "-q:v", "3", str(out)], capture_output=True, timeout=120)
    return p.returncode == 0 and out.is_file()
