"""The FoxClipping web server: pages, sign-in, uploads, progress and clips.

Run locally:  python -m app.main     then open http://localhost:8080
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import accounts, credits, db, pipeline, settings, worker

app = FastAPI(title="FoxClipping", docs_url=None, redoc_url=None)
WEB = settings.ROOT / "web"
COOKIE = "fox_session"
VIDEO_TYPES = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi")


@app.on_event("startup")
def _startup() -> None:
    settings.ensure_dirs()
    db.connect()
    worker.start()


# ---------------------------------------------------------------- helpers
def current_user(request: Request) -> dict:
    u = accounts.user_for(request.cookies.get(COOKIE))
    if not u:
        raise HTTPException(401, "Please log in.")
    return u


def _set_session(resp: Response, user_id: str) -> None:
    resp.set_cookie(COOKIE, accounts.new_session(user_id), max_age=accounts.SESSION_DAYS * 86400, httponly=True,
                    samesite="lax", secure=settings.PUBLIC_URL.startswith("https"))


def _me(u: dict) -> dict:
    return {"email": u["email"], "name": u["name"], "plan": u["plan"], "plan_until": u["plan_until"],
            "minutes_left": round(credits.balance(u["id"]) / 60, 1), "is_admin": bool(u["is_admin"])}


def _video_json(v: dict) -> dict:
    clips = db.all_("SELECT * FROM clips WHERE video_id = ? ORDER BY score DESC, idx", v["id"])
    return {"id": v["id"], "title": v["title"], "status": v["status"], "stage": v["stage"], "progress": v["progress"],
            "duration": v["duration"], "error": v["error"] if v["status"] == "failed" else "", "created": v["created"],
            "options": json.loads(v["options"] or "{}"),
            "clips": [{"id": c["id"], "title": c["title"], "hook": c["hook"], "caption": c["caption"], "score": c["score"],
                       "length": round(c["end_"] - c["start"], 1), "status": c["status"], "layout": c["layout"],
                       "url": f"/files/{v['id']}/{c['file']}" if c["file"] else "",
                       "cover": f"/files/{v['id']}/{c['cover']}" if c["cover"] else ""} for c in clips]}


# ---------------------------------------------------------------- pages
@app.get("/", response_class=HTMLResponse)
def home() -> HTMLResponse:
    return HTMLResponse((WEB / "app.html").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- accounts
@app.post("/api/signup")
async def signup(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        u = accounts.sign_up(body.get("email", ""), body.get("password", ""), body.get("name", ""))
    except accounts.AccountError as e:
        raise HTTPException(400, str(e))
    resp = JSONResponse(_me(u))
    _set_session(resp, u["id"])
    return resp


@app.post("/api/login")
async def login(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        u = accounts.log_in(body.get("email", ""), body.get("password", ""))
    except accounts.AccountError as e:
        raise HTTPException(400, str(e))
    resp = JSONResponse(_me(u))
    _set_session(resp, u["id"])
    return resp


@app.post("/api/logout")
def logout(request: Request) -> JSONResponse:
    accounts.end_session(request.cookies.get(COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


@app.get("/api/me")
def me(u: dict = Depends(current_user)) -> dict:
    return _me(u)


@app.get("/api/plans")
def plans() -> dict:
    return {"plans": credits.PLANS, "topups": credits.TOPUPS, "free_minutes": credits.FREE_MINUTES}


# ---------------------------------------------------------------- videos
@app.post("/api/videos")
async def upload(file: UploadFile = File(...), options: str = Form("{}"), u: dict = Depends(current_user)) -> dict:
    name = Path(file.filename or "video.mp4").name
    if not name.lower().endswith(VIDEO_TYPES):
        raise HTTPException(400, "Please upload a video file (MP4, MOV, MKV or WEBM).")
    if credits.balance(u["id"]) < 60:
        raise HTTPException(402, "You have no minutes left. Choose a plan or add an extra hour.")
    busy = db.one("SELECT COUNT(*) n FROM videos WHERE user_id = ? AND status IN ('queued','running')", u["id"])["n"]
    if busy >= 3:
        raise HTTPException(429, "You already have 3 videos in progress. Please wait for one to finish.")
    try:
        opts = json.loads(options or "{}")
    except ValueError:
        opts = {}
    dest = settings.UPLOADS / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
    limit, size = settings.MAX_UPLOAD_MB * 1024 * 1024, 0
    with dest.open("wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, f"Videos can be up to {settings.MAX_UPLOAD_MB // 1024} GB.")
            out.write(chunk)
    title = re.sub(r"\.[A-Za-z0-9]+$", "", name).replace("_", " ")[:120]
    vid = pipeline.new_video(u["id"], title, dest, opts)
    worker.wake()
    return {"id": vid}


@app.get("/api/videos")
def list_videos(u: dict = Depends(current_user)) -> dict:
    vids = db.all_("SELECT * FROM videos WHERE user_id = ? ORDER BY created DESC LIMIT 50", u["id"])
    return {"videos": [_video_json(v) for v in vids], "me": _me(u)}


@app.get("/api/videos/{vid}")
def get_video(vid: str, u: dict = Depends(current_user)) -> dict:
    v = db.one("SELECT * FROM videos WHERE id = ? AND user_id = ?", vid, u["id"])
    if not v:
        raise HTTPException(404, "Video not found.")
    return _video_json(v)


@app.delete("/api/videos/{vid}")
def delete_video(vid: str, u: dict = Depends(current_user)) -> dict:
    v = db.one("SELECT * FROM videos WHERE id = ? AND user_id = ?", vid, u["id"])
    if not v:
        raise HTTPException(404, "Video not found.")
    if v["status"] == "running":
        raise HTTPException(409, "This video is being processed. Delete it when it is done.")
    Path(v["src_path"]).unlink(missing_ok=True)
    shutil.rmtree(settings.OUTPUT / vid, ignore_errors=True)
    db.run("DELETE FROM videos WHERE id = ?", vid)
    return {"ok": True}


@app.get("/files/{vid}/{name}")
def clip_file(vid: str, name: str, download: int = 0, u: dict = Depends(current_user)) -> FileResponse:
    if not re.fullmatch(r"clip\d{2}\.(mp4|jpg)", name) or not db.one(
            "SELECT id FROM videos WHERE id = ? AND user_id = ?", vid, u["id"]):
        raise HTTPException(404, "Not found.")
    path = settings.OUTPUT / vid / name
    if not path.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(path, filename=f"foxclipping-{name}" if download else None,
                        media_type="video/mp4" if name.endswith(".mp4") else "image/jpeg")


def run() -> None:
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.PORT, log_level="info")


if __name__ == "__main__":
    run()
