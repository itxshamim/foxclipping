"""Making one finished clip: framing, captions, sound levelled, encoded for Reels and Shorts."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from . import captions, framing, settings


class RenderError(RuntimeError):
    pass


def render(src: Path, out_dir: Path, name: str, start: float, end: float, words: list, hook: str, look: str,
           src_w: int, src_h: int, with_captions: bool = True) -> dict:
    """Writes <name>.mp4 and <name>.jpg into out_dir. Returns {'file', 'cover', 'layout'}."""
    out_dir.mkdir(parents=True, exist_ok=True)
    plan = framing.analyze(src, start, end, src_w, src_h)
    hook_y, cap_y = framing.text_positions(plan, src_w, src_h)
    ass = captions.build(words if with_captions else [], start, end, hook, look, hook_y, cap_y)
    # ffmpeg's filter syntax trips on drive letters and long paths, so the clip is made in a short work folder
    # with plain relative names, then moved into place.
    work = Path(tempfile.mkdtemp(prefix="fox"))
    try:
        (work / "c.ass").write_text(ass, encoding="utf-8")
        shutil.copytree(settings.FONTS, work / "fonts")
        graph = framing.video_filter(plan, src_w, src_h) + "[v0]ass=c.ass:fontsdir=fonts[v]"
        cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(src),
               "-filter_complex", graph, "-map", "[v]", "-map", "0:a:0?",
               "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", "clip.mp4"]
        p = subprocess.run(cmd, cwd=work, capture_output=True, text=True, errors="replace", timeout=1200)
        if p.returncode != 0:
            raise RenderError(f"ffmpeg failed: {p.stderr[-600:]}")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{min(1.0, (end - start) / 2):.2f}", "-i", "clip.mp4",
                        "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "3", "cover.jpg"], cwd=work, timeout=120)
        shutil.move(str(work / "clip.mp4"), str(out_dir / f"{name}.mp4"))
        if (work / "cover.jpg").is_file():
            shutil.move(str(work / "cover.jpg"), str(out_dir / f"{name}.jpg"))
        return {"file": f"{name}.mp4", "cover": f"{name}.jpg", "layout": plan["mode"]}
    finally:
        shutil.rmtree(work, ignore_errors=True)
