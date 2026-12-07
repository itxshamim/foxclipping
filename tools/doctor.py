"""Checks everything FoxClipping needs on this computer and says plainly what is wrong.

    python tools/doctor.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from app import picker, settings  # noqa: E402

ok_all = True


def say(ok: bool, what: str, fix: str = "") -> None:
    global ok_all
    ok_all &= ok
    print(("  OK    " if ok else "  PROBLEM ") + what + ("" if ok or not fix else f"\n          fix: {fix}"))


print("FoxClipping check-up\n")
ff = shutil.which("ffmpeg")
say(bool(ff), f"ffmpeg installed ({ff})", "brew install ffmpeg")
if ff:
    ver = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.splitlines()[0]
    print("        ", ver[:90])
    filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    names = {line.split()[1] for line in filters.splitlines() if len(line.split()) > 2}
    for f in ("ass", "subtitles", "drawtext", "gblur", "loudnorm"):
        say(f in names, f"ffmpeg has the '{f}' feature",
            "brew uninstall ffmpeg && brew tap homebrew-ffmpeg/ffmpeg && brew install homebrew-ffmpeg/ffmpeg/ffmpeg")
    with tempfile.TemporaryDirectory() as t:
        tp = Path(t)
        (tp / "c.ass").write_text("[Script Info]\nPlayResX: 320\nPlayResY: 240\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\n"
                                  "Style: Default,Poppins ExtraBold,40\n\n[Events]\nFormat: Layer, Start, End, Style, Text\n"
                                  "Dialogue: 0,0:00:00.00,0:00:01.00,Default,यार test\n", encoding="utf-8")
        shutil.copytree(settings.FONTS, tp / "fonts")
        p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x240:d=1",
                            "-vf", "ass=c.ass:fontsdir=fonts", "-c:v", "libx264", "-pix_fmt", "yuv420p", "t.mp4"],
                           cwd=tp, capture_output=True, text=True)
        say(p.returncode == 0, "captions can be drawn on video", (p.stderr.strip()[-300:] or "see above"))

say(bool(settings.SARVAM_KEY()), "Sarvam key found in .env", "add SARVAM_API_KEY=... to foxclipping/.env")
say(bool(settings.GEMINI_KEY()), "Gemini key found in .env", "add GEMINI_API_KEY=... to foxclipping/.env")
if settings.GEMINI_KEY():
    try:
        got = picker.ask_gemini('Return [{"start":1,"end":2,"title":"t","hook":"h","score":5}] exactly.', picker.SCHEMA)
        say(isinstance(got, list), f"Gemini answers ({settings.GEMINI_MODEL})")
    except Exception as e:  # noqa: BLE001
        say(False, f"Gemini answers ({settings.GEMINI_MODEL})", str(e)[:400])
try:
    import cv2  # noqa: F401
    say(settings.FACE_MODEL.is_file(), "face detection ready")
except ImportError:
    say(False, "face detection ready", "pip install opencv-python-headless")
print("\nAll good!" if ok_all else "\nSend a screenshot of this to Claude.")
