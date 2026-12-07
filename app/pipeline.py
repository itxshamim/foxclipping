"""From an uploaded video to finished clips, one video at a time.

    1. read the video (length, size, sound)
    2. take credit for its length (given back if processing fails)
    3. speech to text with Sarvam, in the caption language chosen
    4. choose the best moments (Gemini, or loudness without it)
    5. render each clip: framing around faces, captions, hook
"""
from __future__ import annotations

import json
import traceback
import uuid
from pathlib import Path

from . import captions, credits, db, media, picker, render, settings, speech

DEFAULTS = {"clips": 6, "shortest": 20, "longest": 60, "caption_lang": "hinglish", "spoken": "auto",
            "look": "bold", "captions": True}
LIMITS = {"clips": (1, 15), "shortest": (10, 60), "longest": (15, 120)}
CHOICES = {"caption_lang": ("hinglish", "hindi", "english"), "spoken": ("auto", "hi", "en"),
           "look": tuple(captions.LOOKS)}


def clean_options(raw: dict) -> dict:
    o = dict(DEFAULTS)
    for k, v in (raw or {}).items():
        if k in LIMITS:
            try:
                lo, hi = LIMITS[k]
                o[k] = max(lo, min(hi, int(float(v))))
            except (TypeError, ValueError):
                pass
        elif k in CHOICES and v in CHOICES[k]:
            o[k] = v
        elif k == "captions":
            o[k] = bool(v)
    if o["shortest"] >= o["longest"]:
        o["shortest"] = max(10, o["longest"] - 10)
    return o


def _stage(vid: str, stage: str, progress: float) -> None:
    db.update("videos", vid, stage=stage, progress=round(progress, 3))


def process(vid: str) -> None:
    v = db.one("SELECT * FROM videos WHERE id = ?", vid)
    if not v:
        return
    o = clean_options(json.loads(v["options"] or "{}"))
    src = Path(v["src_path"])
    out_dir = settings.OUTPUT / vid
    notes = []
    db.update("videos", vid, status="running", error="")
    try:
        _stage(vid, "Reading the video", 0.02)
        info = media.probe(src)
        if not info["has_video"]:
            raise media.MediaError("This file has no picture.")
        if not info["has_audio"]:
            raise media.MediaError("This video has no sound, so there is nothing to clip from.")
        if info["duration"] > settings.MAX_VIDEO_MINUTES * 60:
            raise media.MediaError(f"Videos can be up to {settings.MAX_VIDEO_MINUTES} minutes long.")
        db.update("videos", vid, duration=info["duration"], width=info["width"], height=info["height"])
        if not v["charged"]:
            credits.take(v["user_id"], info["duration"], vid)        # raises if the balance is too low
            db.update("videos", vid, charged=info["duration"])
        samples = media.audio_samples(src)
        loud = media.loudness(samples)

        _stage(vid, "Listening (speech to text)", 0.08)
        words, lang, _sent = speech.transcribe(samples, o["caption_lang"], o["spoken"],
                                               on_progress=lambda p: _stage(vid, "Listening (speech to text)", 0.08 + 0.5 * p))
        db.update("videos", vid, lang=lang)
        (out_dir).mkdir(parents=True, exist_ok=True)
        (out_dir / "words.json").write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")

        _stage(vid, "Finding the best moments", 0.6)
        chosen = picker.choose(words, loud, info["duration"], v["title"], o["clips"], o["shortest"], o["longest"],
                               o["caption_lang"], note=notes.append)
        db.run("DELETE FROM clips WHERE video_id = ?", vid)
        rows = []
        for i, c in enumerate(chosen):
            cid = f"{vid}-{i + 1:02d}"
            db.run("INSERT INTO clips (id, video_id, idx, start, end_, title, hook, caption, score, status) "
                   "VALUES (?,?,?,?,?,?,?,?,?, 'queued')", cid, vid, i + 1, c["start"], c["end"], c["title"], c["hook"],
                   c["caption"], c["score"])
            rows.append((cid, c))

        made = 0
        for n, (cid, c) in enumerate(rows):
            _stage(vid, f"Making clip {n + 1} of {len(rows)}", 0.65 + 0.33 * n / max(1, len(rows)))
            try:
                out = render.render(src, out_dir, f"clip{n + 1:02d}", c["start"], c["end"], words, c["hook"], o["look"],
                                    info["width"], info["height"], o["captions"])
                db.update("clips", cid, status="done", file=out["file"], cover=out["cover"], layout=out["layout"])
                made += 1
            except Exception as e:  # noqa: BLE001 - one clip failing does not stop the others
                db.update("clips", cid, status="failed")
                notes.append(f"clip {n + 1}: {str(e)[:200]}")
        if made == 0:
            raise render.RenderError("No clip could be made from this video.")
        db.update("videos", vid, status="done", stage="Done", progress=1.0, error="; ".join(notes)[:1000])
    except credits.NotEnoughCredit as e:
        db.update("videos", vid, status="failed", stage="Not enough minutes", error=str(e))
    except Exception as e:  # noqa: BLE001
        friendly = str(e) if isinstance(e, (media.MediaError, speech.SpeechError, render.RenderError)) else \
            "Something went wrong while making the clips. Your minutes have been returned."
        detail = ("; ".join(notes) + " | ") if notes else ""
        db.update("videos", vid, status="failed", stage="Failed", error=friendly[:500])
        if v["charged"] or db.one("SELECT charged FROM videos WHERE id = ?", vid)["charged"]:
            credits.give_back(v["user_id"], vid)
            db.update("videos", vid, charged=0)
        (settings.DATA / "errors.log").open("a", encoding="utf-8").write(
            f"--- {vid}\n{detail}{traceback.format_exc()}\n")


def new_video(user_id: str, title: str, src_path: Path, options: dict) -> str:
    vid = uuid.uuid4().hex[:16]
    db.run("INSERT INTO videos (id, user_id, title, src_path, options, created) VALUES (?,?,?,?,?,?)",
           vid, user_id, title[:200], str(src_path), json.dumps(clean_options(options)), db.now())
    return vid
