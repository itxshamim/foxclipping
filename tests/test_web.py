"""The web app end to end, Sarvam and Gemini faked: sign up, upload, processing, clips, privacy between users.
    python -m tests.test_web
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="foxweb"))
os.environ["FOX_DATA"] = str(TMP / "data")
os.environ["SARVAM_API_KEY"] = "fake"
os.environ["GEMINI_API_KEY"] = "fake"
from fastapi.testclient import TestClient  # noqa: E402

from app import main, picker, speech  # noqa: E402

fails = []


def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    if not ok:
        fails.append(name)


def fake_sarvam(seg, language, mode, client=None):
    d = len(seg) / 16000
    text = " ".join(["yaar", "ye", "content", "next", "level", "hai."] * max(1, int(d / 3)))
    return {"language_code": "hi-IN", "transcript": text,
            "timestamps": {"words": [text], "start_time_seconds": [0.1], "end_time_seconds": [d - 0.1]}}


speech.ask_sarvam = fake_sarvam
picker.ask_gemini = lambda prompt, schema, client=None: [
    {"start": 5, "end": 30, "title": "Best part", "hook": "Ye dekh ke shock ho jaoge", "caption": "Watch till end #reels",
     "score": 88}]

src = TMP / "podcast.mp4"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:d=60:r=30", "-f", "lavfi", "-i",
                "sine=f=220:d=60", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(src)], check=True)

with TestClient(main.app) as a, TestClient(main.app) as b:
    check("the app page loads", a.get("/").status_code == 200 and "FoxClipping" in a.get("/").text)
    check("not logged in: asked to log in", a.get("/api/me").status_code, 401)
    r = a.post("/api/signup", json={"email": "Shamim@Example.com", "password": "short"})
    check("a short password is refused with a reason", (r.status_code, "8 characters" in r.json()["detail"]), (400, True))
    r = a.post("/api/signup", json={"email": "shamim@example.com", "password": "foxclip123", "name": "Shamim"})
    check("sign-up works and gives 10 free minutes", (r.status_code, r.json()["minutes_left"]), (200, 10.0))
    check("the first account is the admin", r.json()["is_admin"])
    check("the same email cannot sign up twice",
          a.post("/api/signup", json={"email": "SHAMIM@example.com", "password": "foxclip123"}).status_code, 400)
    check("wrong password is refused", b.post("/api/login", json={"email": "shamim@example.com", "password": "nope12345"}).status_code, 400)
    check("a non-video file is refused",
          a.post("/api/videos", files={"file": ("notes.txt", b"hi", "text/plain")}).status_code, 400)

    with src.open("rb") as f:
        r = a.post("/api/videos", files={"file": ("My Podcast_ep1.mp4", f, "video/mp4")},
                   data={"options": '{"caption_lang":"hinglish","clips":3,"look":"bold"}'})
    check("a video uploads", r.status_code, 200)
    vid = r.json()["id"]
    for _ in range(120):
        v = a.get(f"/api/videos/{vid}").json()
        if v["status"] in ("done", "failed"):
            break
        time.sleep(1)
    check("the video is processed in the background", (v["status"], v["error"]), ("done", ""))
    check("its title comes from the file name", v["title"], "My Podcast ep1")
    clip = v["clips"][0]
    check("the clip has the AI's hook, score and caption",
          (clip["hook"], clip["score"], clip["caption"]), ("Ye dekh ke shock ho jaoge", 88, "Watch till end #reels"))
    got = a.get(clip["url"])
    check("the clip plays", (got.status_code, got.headers["content-type"], len(got.content) > 50_000), (200, "video/mp4", True))
    check("download asks the browser to save it", "attachment" in a.get(clip["url"] + "?download=1").headers.get("content-disposition", ""))
    check("one minute of video was used", a.get("/api/me").json()["minutes_left"], 9.0)

    b.post("/api/signup", json={"email": "other@example.com", "password": "otherpass1"})
    check("another user cannot see this clip", b.get(clip["url"]).status_code, 404)
    check("...or this video", b.get(f"/api/videos/{vid}").status_code, 404)
    check("...or delete it", b.delete(f"/api/videos/{vid}").status_code, 404)
    check("odd file names are refused", a.get(f"/files/{vid}/..%2Fwords.json").status_code, 404)

    check("the owner can delete it", a.delete(f"/api/videos/{vid}").status_code, 200)
    check("...and it is gone", a.get(f"/api/videos/{vid}").status_code, 404)
    a.post("/api/logout")
    check("after logging out, nothing is shown", a.get("/api/videos").status_code, 401)

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED")
sys.exit(1 if fails else 0)
