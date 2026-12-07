"""Try FoxClipping on a real video with the real Sarvam and Gemini keys, without the website.

    python tools/try_video.py                       every video in clipping-app/test-videos
    python tools/try_video.py my_video.mp4 hindi    one video, captions in hindi (hinglish, hindi or english)

Clips are saved in clipping-app/test-output. Uses a separate test database, so your real data is untouched.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent              # the foxclipping folder
BASE = HERE.parent                                           # the clipping-app folder
os.environ.setdefault("FOX_DATA", str(BASE / "test-data"))
sys.path.insert(0, str(HERE))

from app import credits, db, pipeline, settings  # noqa: E402

VIDEO_TYPES = (".mp4", ".mov", ".mkv", ".webm", ".m4v")


def main() -> None:
    args = sys.argv[1:]
    caption = next((a for a in args if a in ("hinglish", "hindi", "english")), "hinglish")
    files = [Path(a) for a in args if a.lower().endswith(VIDEO_TYPES)]
    if not files:
        files = sorted(p for p in (BASE / "test-videos").glob("*") if p.suffix.lower() in VIDEO_TYPES)
    if not files:
        print("No videos found. Put a video in the clipping-app/test-videos folder and run this again.")
        return
    problems = [n for n, ok in (("SARVAM_API_KEY", settings.SARVAM_KEY()), ("GEMINI_API_KEY", settings.GEMINI_KEY())) if not ok]
    if problems:
        print("Missing in .env:", ", ".join(problems))
        return
    if not shutil.which("ffmpeg"):
        print("ffmpeg is not installed. Run: brew install ffmpeg")
        return

    uid = "tester000001"
    if not db.one("SELECT id FROM users WHERE id = ?", uid):
        db.run("INSERT INTO users (id, email, pw_hash, created) VALUES (?,?,?,?)", uid, "test@foxclipping.local", "x", db.now())
    credits.grant(uid, 10 * 3600, "test")
    out_root = BASE / "test-output"
    for src in files:
        print(f"\n=== {src.name}  (captions: {caption})")
        vid = pipeline.new_video(uid, src.stem, src.resolve(), {"caption_lang": caption, "clips": 4, "look": "bold"})
        t0 = time.time()
        import threading
        done = threading.Event()

        def watch():
            last = ""
            while not done.is_set():
                v = db.one("SELECT stage, progress FROM videos WHERE id = ?", vid)
                line = f"  {v['stage']} ({v['progress'] * 100:.0f}%)"
                if line != last:
                    print(line, flush=True)
                    last = line
                time.sleep(2)

        threading.Thread(target=watch, daemon=True).start()
        pipeline.process(vid)
        done.set()
        v = db.one("SELECT * FROM videos WHERE id = ?", vid)
        mins = (time.time() - t0) / 60
        if v["status"] != "done":
            print(f"  FAILED after {mins:.1f} min: {v['error']}")
            log = (settings.DATA / "errors.log").read_text(encoding="utf-8").split("--- ")[-1].splitlines()
            if len(log) > 1 and "|" in log[1]:
                print("  Why:", log[1].split(" | ")[0][:900])
            print(f"  Details: {settings.DATA / 'errors.log'}")
            continue
        dest = out_root / src.stem
        dest.mkdir(parents=True, exist_ok=True)
        print(f"  Done in {mins:.1f} min. Language heard: {v['lang'] or 'unknown'}. Video length: {v['duration'] / 60:.1f} min")
        for c in db.all_("SELECT * FROM clips WHERE video_id = ? ORDER BY score DESC", vid):
            if c["status"] != "done":
                print(f"  - clip {c['idx']}: failed")
                continue
            target = dest / f"{c['score']:03d}-clip{c['idx']:02d}.mp4"
            shutil.copy(settings.OUTPUT / vid / c["file"], target)
            print(f"  - {target.name}  score {c['score']}  {c['end_'] - c['start']:.0f}s  [{c['layout']}]  hook: {c['hook']}")
        if v["error"]:
            print(f"  Notes: {v['error']}")
    print(f"\nClips are in: {out_root}")


if __name__ == "__main__":
    main()
