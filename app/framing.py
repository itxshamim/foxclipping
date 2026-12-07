"""Framing a horizontal video for a vertical clip, around the people in it.

    one person  -> "follow": a 9:16 window that pans smoothly to keep their face in frame
    two people  -> "split":  each person framed in one half of the frame, one above the other
    nobody      -> "fit":    the whole picture, with a blurred copy filling the space above and below

Faces are found with YuNet (a small face detector, MIT licence) on 3 frames a second, scaled down. If OpenCV is not
installed, every clip uses "fit".
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from . import settings

SCAN_W = 640
FPS = 3
MIN_FACE = 0.035     # faces smaller than this share of the width are background
SCORE = 0.72
PRESENT = 0.4        # people must be seen in this share of the frames
DEADZONE = 0.07      # the window does not move for smaller drifts
PAN = 0.45           # seconds a pan takes

_detector = None


def available() -> bool:
    try:
        import cv2  # noqa: F401
    except ImportError:
        return False
    return settings.FACE_MODEL.is_file()


def _detect(frame: np.ndarray):
    global _detector
    import cv2
    h, w = frame.shape[:2]
    if _detector is None:
        _detector = cv2.FaceDetectorYN.create(str(settings.FACE_MODEL), "", (w, h), SCORE, 0.3, 50)
    _detector.setInputSize((w, h))
    return _detector.detect(frame)[1]


def scan(src: Path, start: float, end: float, src_w: int, src_h: int) -> list:
    """[(t, [(centre_x, centre_y, height), ...])] as shares of the frame, for frames through the clip."""
    h = max(2, int(round(SCAN_W * src_h / max(1, src_w) / 2)) * 2)
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{max(0.5, end - start):.2f}", "-i", str(src),
                        "-vf", f"fps={FPS},scale={SCAN_W}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                       capture_output=True, timeout=600)
    size = SCAN_W * h * 3
    out = []
    for i in range(len(p.stdout) // size):
        frame = np.frombuffer(p.stdout[i * size:(i + 1) * size], np.uint8).reshape(h, SCAN_W, 3)
        found = []
        faces = _detect(frame)
        for f in (faces if faces is not None else []):
            x, y, fw, fh, score = float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[-1])
            if score >= SCORE and fw / SCAN_W >= MIN_FACE:
                found.append(((x + fw / 2) / SCAN_W, (y + fh / 2) / h, fh / h))
        out.append((i / FPS, found))
    return out


def decide(samples: list, src_w: int, src_h: int) -> dict:
    """{'mode': 'follow'|'split'|'fit', ...} from face samples. Pure, so it is tested without video."""
    if not samples or src_h >= src_w:
        return {"mode": "fit"}
    n = len(samples)
    pairs = []
    for _t, faces in samples:
        if len(faces) >= 2:
            a, b = sorted(sorted(faces, key=lambda f: -f[2])[:2], key=lambda f: f[0])
            if b[0] - a[0] >= 0.22:
                pairs.append((a, b))
    if len(pairs) / n >= PRESENT:
        mid = lambda fs: tuple(float(np.median([f[i] for f in fs])) for i in range(3))  # noqa: E731
        return {"mode": "split", "people": [mid([p[0] for p in pairs]), mid([p[1] for p in pairs])]}
    if sum(1 for _t, f in samples if f) / n < PRESENT:
        return {"mode": "fit"}
    path, prev = [], None
    for t, faces in samples:
        if faces:
            pick = (max(faces, key=lambda f: f[2]) if prev is None
                    else min(faces, key=lambda f: abs(f[0] - prev) - f[2] * 0.5))
            prev = pick[0]
        if prev is not None:
            path.append((t, prev))
    xs = np.array([x for _t, x in path])
    smooth = [float(np.median(xs[max(0, i - 2): i + 3])) for i in range(len(xs))]
    keys, hold = [(0.0, smooth[0])], smooth[0]
    for (t, _x), x in zip(path, smooth):
        if abs(x - hold) > DEADZONE:
            if t - PAN > keys[-1][0]:
                keys.append((t - PAN, hold))
            keys.append((t, x))
            hold = x
    return {"mode": "follow", "keys": keys[:60]}


def analyze(src: Path, start: float, end: float, src_w: int, src_h: int) -> dict:
    if src_h >= src_w:
        return {"mode": "fill"}           # already vertical: fill the frame
    if not available():
        return {"mode": "fit"}
    try:
        return decide(scan(src, start, end, src_w, src_h), src_w, src_h)
    except Exception:  # noqa: BLE001 - framing is a nicety: any trouble and the whole picture is shown
        return {"mode": "fit"}


def _even(v) -> int:
    return max(2, int(v) // 2 * 2)


def video_filter(plan: dict, src_w: int, src_h: int) -> str:
    """ffmpeg filter from [0:v] to [v0]: the 1080x1920 picture, before captions."""
    W, H, fps = settings.OUT_W, settings.OUT_H, settings.OUT_FPS
    mode = plan.get("mode")
    if mode == "follow":
        cw = _even(min(src_w, src_h * W / H))
        pts = [(t, max(0, min(src_w - cw, int(cx * src_w - cw / 2)))) for t, cx in plan["keys"]]
        expr = str(pts[-1][1])
        for (t0, x0), (t1, x1) in reversed(list(zip(pts, pts[1:]))):
            seg = str(x0) if x0 == x1 or t1 <= t0 else f"{x0}+({x1 - x0})*(t-{t0:.2f})/{t1 - t0:.2f}"
            expr = f"if(lt(t\\,{t1:.2f})\\,{seg}\\,{expr})"
        return f"[0:v]fps={fps},crop={cw}:{_even(src_h)}:x='{expr}':y=0,scale={W}:{H},setsar=1[v0];"
    if mode == "split":
        half = H // 2
        parts = []
        for i, (cx, cy, size) in enumerate(plan["people"]):
            rh = min(src_h, max(src_h * 0.45, size * src_h * 3.4))
            rw = rh * W / half
            if rw > src_w:
                rw, rh = src_w, src_w * half / W
            rw, rh = _even(rw), _even(rh)
            x = max(0, min(src_w - rw, int(cx * src_w - rw / 2)))
            y = max(0, min(src_h - rh, int(cy * src_h - rh * 0.42)))
            parts.append(f"[s{i}]crop={rw}:{rh}:{x}:{y},scale={W}:{half},setsar=1[p{i}];")
        return (f"[0:v]fps={fps},split=2[s0][s1];{''.join(parts)}"
                f"[p0][p1]vstack=inputs=2,drawbox=x=0:y={half - 3}:w={W}:h=6:color=black@0.9:t=fill[v0];")
    if mode == "fill":
        return f"[0:v]fps={fps},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[v0];"
    fg_h = min(H, _even(W * src_h / max(1, src_w)))
    return (f"[0:v]fps={fps},split=2[a][b];"
            f"[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=12,"
            f"scale={W}:{H},eq=brightness=-0.12:saturation=1.1[bg];"
            f"[b]scale={W}:{fg_h}[fg];[bg][fg]overlay=0:(H-h)/2,setsar=1[v0];")


def text_positions(plan: dict, src_w: int, src_h: int) -> tuple:
    """(hook y, caption y) in the 1080x1920 frame for this framing."""
    H = settings.OUT_H
    mode = plan.get("mode")
    if mode == "split":
        return 150, H // 2
    if mode in ("follow", "fill"):
        return 300, 1400
    fg_h = min(H, _even(settings.OUT_W * src_h / max(1, src_w)))
    top = (H - fg_h) // 2
    return max(200, top - 170), min(1650, top + fg_h + 170)
