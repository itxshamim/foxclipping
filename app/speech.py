"""Speech to text through Sarvam AI, for English, Hindi and Hinglish.

How the words should be written is chosen up front, and Sarvam writes them that way directly:

    caption language   Sarvam output mode   example
    hinglish           translit             "yaar ye content next level hai"
    hindi              codemix              "यार ये content next level है"   (English words stay in English)
    english            translate            "man, this content is next level"  (for Hindi speech)
    english (English speech)  transcribe    as spoken

Sarvam's quick endpoint takes up to 30 seconds per request, so the sound is cut into pieces of 10-25 seconds at its
quietest moments (so no word is cut in half), sent a few at a time, and put back together with each word's time.
"""
from __future__ import annotations

import io
import time
import wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import settings

RATE = 16000
MODES = {"hinglish": "translit", "hindi": "codemix", "english": "translate"}
SPOKEN = {"auto": "unknown", "hi": "hi-IN", "en": "en-IN"}
PARALLEL = 4


class SpeechError(RuntimeError):
    pass


def pieces(samples: np.ndarray, shortest: float = 10.0, longest: float = 25.0):
    """(start, end) sample positions covering the audio, each cut at the quietest 50 ms between the limits."""
    hop = RATE // 20
    frames = len(samples) // hop
    if frames == 0:
        return []
    energy = np.sqrt((samples[: frames * hop].reshape(frames, hop).astype(np.float32) ** 2).mean(axis=1))
    out, pos = [], 0
    while pos < len(samples):
        if len(samples) - pos <= longest * RATE:
            out.append((pos, len(samples)))
            break
        lo, hi = (pos + int(shortest * RATE)) // hop, (pos + int(longest * RATE)) // hop
        cut = (lo + int(np.argmin(energy[lo:hi]))) * hop
        out.append((pos, cut))
        pos = cut
    return out


def is_silent(seg: np.ndarray) -> bool:
    x = seg.astype(np.float32) / 32768.0
    return len(seg) < RATE * 0.3 or float(np.sqrt((x ** 2).mean())) < 0.004


def _wav(seg: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.asarray(seg, dtype="<i2").tobytes())
    return buf.getvalue()


def ask_sarvam(seg: np.ndarray, language: str, mode: str, client=None) -> dict:
    """One piece of audio to Sarvam. Busy or offline: a few retries. A refused key or empty balance: a clear error."""
    import httpx
    key = settings.SARVAM_KEY()
    if not key:
        raise SpeechError("The Sarvam API key is missing (SARVAM_API_KEY in .env).")
    form = {"model": settings.SARVAM_MODEL, "language_code": language, "mode": mode, "with_timestamps": "true"}
    last = ""
    for attempt in range(5):
        try:
            r = (client or httpx).post(settings.SARVAM_URL, data=form, headers={"api-subscription-key": key},
                                       files={"file": ("audio.wav", _wav(seg), "audio/wav")},
                                       timeout=httpx.Timeout(90, connect=10))
        except httpx.HTTPError as e:
            last = str(e)
            time.sleep(1.5 * (attempt + 1))
            continue
        if r.status_code in (401, 403):
            raise SpeechError("Sarvam did not accept the API key.")
        if r.status_code == 402:
            raise SpeechError("The Sarvam account is out of credit.")
        if r.status_code == 429 or r.status_code >= 500:
            last = f"Sarvam busy ({r.status_code})"
            time.sleep(2.0 * (attempt + 1))
            continue
        if r.status_code >= 400:
            raise SpeechError(f"Sarvam could not read this audio ({r.status_code}): {r.text[:200]}")
        return r.json()
    raise SpeechError(f"Sarvam did not answer: {last}")


def timed_words(reply: dict, offset: float, length: float) -> list:
    """Words with start and end times. Sarvam times short phrases; a phrase's time is shared by its words by length."""
    ts = reply.get("timestamps") or {}
    texts, starts, ends = ts.get("words") or [], ts.get("start_time_seconds") or [], ts.get("end_time_seconds") or []
    if not (texts and len(texts) == len(starts) == len(ends)):
        whole = (reply.get("transcript") or "").strip()
        texts, starts, ends = ([whole], [0.0], [length]) if whole else ([], [], [])
    words = []
    for text, s, e in zip(texts, starts, ends):
        parts = str(text).split()
        if not parts:
            continue
        s = float(s)
        e = max(float(e), s + 0.1)
        total = sum(len(p) for p in parts)
        t = s
        for p in parts:
            d = (e - s) * len(p) / total
            words.append({"w": p, "s": round(offset + t, 2), "e": round(offset + t + d, 2)})
            t += d
    return words


def transcribe(samples: np.ndarray, caption_lang: str = "hinglish", spoken: str = "auto", on_progress=None) -> tuple:
    """(words, language code heard, seconds of audio sent) for the whole sound track."""
    import httpx
    language = SPOKEN.get(spoken, "unknown")
    mode = MODES.get(caption_lang, "translit")
    todo = [(a, b) for a, b in pieces(samples) if not is_silent(samples[a:b])]
    if not todo:
        return [], "", 0.0
    if caption_lang == "english" and spoken == "en":
        mode = "transcribe"
    heard: dict = {}
    done = [0]

    def one(span):
        a, b = span
        reply = ask_sarvam(samples[a:b], language, mode, client)
        code = (reply.get("language_code") or "").lower()
        if code:
            heard[code] = heard.get(code, 0) + (b - a)
        done[0] += 1
        if on_progress:
            on_progress(done[0] / len(todo))
        return timed_words(reply, a / RATE, (b - a) / RATE)

    with httpx.Client() as client, ThreadPoolExecutor(min(PARALLEL, len(todo))) as pool:
        parts = list(pool.map(one, todo))
    words = [w for part in parts for w in part]
    for i, w in enumerate(words):                      # a word lasts until the next begins, never more than a second
        nxt = words[i + 1]["s"] if i + 1 < len(words) else w["e"] + 0.3
        w["e"] = round(min(max(w["e"], w["s"] + 0.15), nxt if nxt > w["s"] else w["e"], w["s"] + 1.0), 2)
    lang = max(heard, key=heard.get) if heard else ""
    sent = sum(b - a for a, b in todo) / RATE
    return words, lang, sent
