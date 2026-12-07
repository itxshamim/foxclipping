"""Processes queued videos in the background, one at a time (a small server works best that way), oldest first,
and deletes old uploads and clips."""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

from . import db, pipeline, settings

_wake = threading.Event()
_started = False


def wake() -> None:
    _wake.set()


def _next_video():
    return db.one("SELECT id FROM videos WHERE status = 'queued' ORDER BY created LIMIT 1")


def _clean_old() -> None:
    cutoff = db.now() - settings.KEEP_DAYS * 86400
    for v in db.all_("SELECT id, src_path FROM videos WHERE created < ? AND status != 'expired'", cutoff):
        Path(v["src_path"]).unlink(missing_ok=True)
        shutil.rmtree(settings.OUTPUT / v["id"], ignore_errors=True)
        db.update("videos", v["id"], status="expired", stage="Deleted after " + str(settings.KEEP_DAYS) + " days")
    db.run("DELETE FROM sessions WHERE expires < ?", db.now())


def _loop() -> None:
    # anything left "running" by a restart goes back in the queue
    db.run("UPDATE videos SET status = 'queued', stage = 'Waiting' WHERE status = 'running'")
    last_clean = 0.0
    while True:
        try:
            if time.time() - last_clean > 3600:
                _clean_old()
                last_clean = time.time()
            v = _next_video()
            if v:
                pipeline.process(v["id"])
                continue
        except Exception:  # noqa: BLE001 - the worker never stops; the video itself records what went wrong
            time.sleep(5)
        _wake.wait(10)
        _wake.clear()


def start() -> None:
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, name="worker", daemon=True).start()
