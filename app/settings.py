"""FoxClipping settings. Read once from environment variables, or from a `.env` file in the project folder."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip().strip("'\""))


_read_env_file(ROOT / ".env")


def get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# where everything FoxClipping stores lives (database, uploads, finished clips)
DATA = Path(get("FOX_DATA") or ROOT / "data")
UPLOADS = DATA / "uploads"
OUTPUT = DATA / "output"
DB_FILE = DATA / "foxclipping.db"

ASSETS = ROOT / "assets"
FONTS = ASSETS / "fonts"
FACE_MODEL = ASSETS / "models" / "face_detection_yunet_2023mar.onnx"

# outside services (keys are read each time, so a key added to .env is picked up after a restart)
SARVAM_KEY = lambda: get("SARVAM_API_KEY")                       # noqa: E731
SARVAM_URL = get("FOX_SARVAM_URL", "https://api.sarvam.ai/speech-to-text")
SARVAM_MODEL = get("FOX_SARVAM_MODEL", "saaras:v3")
GEMINI_KEY = lambda: get("GEMINI_API_KEY")                       # noqa: E731
GEMINI_MODEL = get("FOX_GEMINI_MODEL", "gemini-3.8-flash")
GEMINI_FALLBACKS = ("gemini-flash-latest", "gemini-3.6-flash")   # tried in turn if Google retires a model name

# the site
PUBLIC_URL = get("FOX_PUBLIC_URL", "http://localhost:8080")
PORT = int(get("FOX_PORT", "8080"))

# limits
MAX_UPLOAD_MB = int(get("FOX_MAX_UPLOAD_MB", "2048"))
MAX_VIDEO_MINUTES = int(get("FOX_MAX_VIDEO_MINUTES", "180"))
KEEP_DAYS = int(get("FOX_KEEP_DAYS", "5"))                        # uploads and clips are deleted after this

OUT_W, OUT_H, OUT_FPS = 1080, 1920, 30


def ensure_dirs() -> None:
    for d in (DATA, UPLOADS, OUTPUT):
        d.mkdir(parents=True, exist_ok=True)
