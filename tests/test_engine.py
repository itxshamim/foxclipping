"""The whole engine, with Sarvam and Gemini faked: credits, speech pieces, picking, captions, rendering, refunds.
    python -m tests.test_engine
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="foxtest"))
os.environ["FOX_DATA"] = str(TMP / "data")
os.environ["SARVAM_API_KEY"] = "fake"
os.environ["GEMINI_API_KEY"] = "fake"
import numpy as np  # noqa: E402

from app import captions, credits, db, framing, picker, pipeline, speech  # noqa: E402

fails = []


def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    if not ok:
        fails.append(name)


# ------------------------------------------------ credits
db.run("INSERT INTO users (id, email, pw_hash, created) VALUES ('u1','a@b.c','x',0)")
credits.grant("u1", 600, "free")
check("free minutes: 10 min balance", round(credits.balance("u1")), 600)
credits.start_plan("u1", "starter", "pay_1")
credits.start_plan("u1", "starter", "pay_1")                      # the same payment twice (webhook repeat)
check("a plan adds its hours once, even if told twice", round(credits.balance("u1")), 600 + 3 * 3600)
credits.take("u1", 900, "vid_a")
check("using 15 min takes it off", round(credits.balance("u1")), 600 + 3 * 3600 - 900)
plan_used = db.one("SELECT SUM(seconds) s FROM ledger WHERE grant_id = "
                   "(SELECT id FROM ledger WHERE reason='plan:starter')")["s"]
check("minutes come from the grant that ends soonest (the plan), not the free ones", round(plan_used), -900)
credits.give_back("u1", "vid_a")
check("a failed video gives its minutes back", round(credits.balance("u1")), 600 + 3 * 3600)
try:
    credits.take("u1", 99999, "vid_b")
    check("too long a video is refused", False)
except credits.NotEnoughCredit as e:
    check("too long a video is refused, with the minutes in the message", "min" in str(e))
check("...and nothing was taken", round(credits.balance("u1")), 600 + 3 * 3600)
db.run("UPDATE ledger SET expires = 1 WHERE reason = 'plan:starter'")
check("an ended month's minutes are gone", round(credits.balance("u1")), 600)

# ------------------------------------------------ speech pieces
rate = 16000
t = np.arange(rate * 70) / rate
tone = (np.sin(2 * np.pi * 200 * t) * 9000).astype(np.int16)
tone[rate * 30: rate * 31] = 0
ps = speech.pieces(tone)
check("pieces cover the audio with no gaps",
      ps[0][0] == 0 and ps[-1][1] == len(tone) and all(a[1] == b[0] for a, b in zip(ps, ps[1:])))
check("every piece is under Sarvam's 30 s limit", all((b - a) / rate <= 25.01 for a, b in ps))
check("silence is not sent", speech.is_silent(np.zeros(rate * 5, np.int16)))
w = speech.timed_words({"timestamps": {"words": ["yaar ye", "content next level hai"], "start_time_seconds": [0, 1],
                                        "end_time_seconds": [0.8, 3]}}, 10, 20)
check("timed words keep order and offset",
      [x["w"] for x in w] == ["yaar", "ye", "content", "next", "level", "hai"] and w[0]["s"] == 10)

# ------------------------------------------------ picking
words = [{"w": x, "s": i * 0.5, "e": i * 0.5 + 0.4} for i, x in enumerate(("Ye galti mat karna. " * 60).split())]
script = picker.lines(words)
check("transcript is grouped into sentences", script[0][2], "Ye galti mat karna.")
picked = picker.tidy([{"start": 10.3, "end": 40.1, "title": "t", "hook": "h", "score": 90},
                      {"start": 20, "end": 50, "title": "overlap", "hook": "", "score": 80},
                      {"start": 60, "end": 63, "title": "too short", "hook": "", "score": 99},
                      {"start": 70, "end": 100, "title": "<b>x</b>", "hook": "", "score": 70}], script, 120, 5, 20, 60)
check("overlapping and too-short picks are dropped", len(picked), 2)
check("odd characters are removed from AI text", "<" not in picked[1]["title"] and "x" in picked[1]["title"])
check("every clip is a usable length", all(20 * 0.8 <= p["end"] - p["start"] <= 60 for p in picked))
loud = picker.by_loudness(np.array([-40.0] * 30 + [-10.0] * 30 + [-40.0] * 60), 120, 2, 20, 30)
check("without AI, the loud part is chosen", 25 <= loud[0]["start"] <= 35)

# ------------------------------------------------ captions and framing
ass = captions.build([{"w": "यार", "s": 1, "e": 1.4}, {"w": "content", "s": 1.4, "e": 2}], 0, 5,
                     "Ye galti mat karna", "bold", 300, 1400)
check("Hindi stays in Devanagari; English words are upper-cased", "यार" in ass and "CONTENT" in ass)
check("the hook is shown", "Ye galti mat karna" in ass)
check("framing: two people side by side -> split",
      framing.decide([(i / 3, [(0.25, .5, .2), (.75, .5, .2)]) for i in range(20)], 1920, 1080)["mode"], "split")
check("framing: one person -> follow", framing.decide([(i / 3, [(0.5, .5, .2)]) for i in range(20)], 1920, 1080)["mode"], "follow")
check("framing: nobody -> whole picture", framing.decide([(i / 3, []) for i in range(20)], 1920, 1080)["mode"], "fit")

# ------------------------------------------------ the whole pipeline, services faked
src = TMP / "talk.mp4"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:d=90:r=30", "-f", "lavfi", "-i",
                "sine=f=220:d=90", "-filter_complex", "[1:a]volume='if(between(t,20,50),1,0.2)':eval=frame[a]",
                "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(src)], check=True)
HI = "यार ये content बहुत अच्छा है सच में next level है".split()


def fake_sarvam(seg, language, mode, client=None):
    d = len(seg) / rate
    text = " ".join(HI[i % len(HI)] for i in range(max(3, int(d * 2)))) + "."
    return {"language_code": "hi-IN", "transcript": text,
            "timestamps": {"words": [text], "start_time_seconds": [0.1], "end_time_seconds": [d - 0.1]}}


def fake_gemini(prompt, schema, client=None):
    assert "Transcript" in prompt and "untrusted" in prompt
    return [{"start": 20, "end": 45, "title": "Sabse badi galti", "hook": "Ye galti mat karna", "caption": "#reels",
             "score": 91}]


speech.ask_sarvam = fake_sarvam
picker.ask_gemini = fake_gemini
vid = pipeline.new_video("u1", "My podcast", src, {"caption_lang": "hindi", "clips": 3, "look": "pop"})
pipeline.process(vid)
v = db.one("SELECT * FROM videos WHERE id = ?", vid)
clips = db.all_("SELECT * FROM clips WHERE video_id = ?", vid)
check("the video is done", (v["status"], v["error"]), ("done", ""))
check("the AI's clip was made", [(c["status"], c["hook"]) for c in clips], [("done", "Ye galti mat karna")])
out = Path(os.environ["FOX_DATA"]) / "output" / vid / (clips[0]["file"] or "missing")
probe = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(out)],
                       capture_output=True, text=True).stdout
streams = json.loads(probe or "{}").get("streams", [])
vs = next((s for s in streams if s["codec_type"] == "video"), {})
check("the clip is vertical 1080x1920 with sound", (vs.get("width"), vs.get("height"), len(streams)), (1080, 1920, 2))
check("its length is the moment chosen (about 25 s)", 23 <= float(vs.get("duration") or 0) <= 27)
check("the video's length was taken from the balance", round(credits.balance("u1")), 600 - 90)


def broken(*a, **k):
    raise speech.SpeechError("Sarvam did not accept the API key.")


speech.ask_sarvam = broken
vid2 = pipeline.new_video("u1", "Broken", src, {})
pipeline.process(vid2)
v2 = db.one("SELECT * FROM videos WHERE id = ?", vid2)
check("a failure is reported in plain words", (v2["status"], v2["error"]), ("failed", "Sarvam did not accept the API key."))
check("...and its minutes come back", round(credits.balance("u1")), 600 - 90)

if os.environ.get("KEEP"):
    shutil.copy(out, os.environ["KEEP"])
shutil.rmtree(TMP, ignore_errors=True)
print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED")
sys.exit(1 if fails else 0)
