"""Burned-in captions and the hook headline, written as an ASS subtitle file for ffmpeg's subtitle renderer.

Three caption looks:
    bold   big white words with a thick outline, the word being spoken in yellow (the classic Reels look)
    clean  smaller white words on a soft shadow, the spoken word in light blue
    pop    one or two words at a time, very large, the spoken word in green

Hindi (Devanagari) is drawn with the same font, which includes Devanagari letters. Words are shown in short groups
(about three words) so they are easy to read on a phone.
"""
from __future__ import annotations

import re

from . import settings

LOOKS = {
    "bold":  {"size": 96,  "outline": 9, "shadow": 0, "base": "FFFFFF", "active": "00E1FF", "group": 3, "upper": True},
    "clean": {"size": 74,  "outline": 4, "shadow": 3, "base": "FFFFFF", "active": "FFD27A", "group": 4, "upper": False},
    "pop":   {"size": 124, "outline": 10, "shadow": 0, "base": "FFFFFF", "active": "6CFF6C", "group": 2, "upper": True},
}
FONT = "Poppins ExtraBold"
DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def _ts(t: float) -> str:
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def _safe(text: str) -> str:
    return re.sub(r"[\x00-\x1f{}\\]", "", str(text or "")).strip()


def groups(words: list, per: int) -> list:
    out, cur = [], []
    for w in words:
        if cur and (len(cur) >= per or sum(len(x["w"]) for x in cur) + len(w["w"]) > 18
                    or w["s"] - cur[-1]["e"] > 0.5 or cur[-1]["w"][-1:] in ".?!।,"):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out


def _wrap_hook(hook: str, max_chars: int = 22) -> str:
    words, lines, cur = hook.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > max_chars:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return "\\N".join(lines[:3])


def build(words: list, start: float, end: float, hook: str, look: str, hook_y: int, cap_y: int) -> str:
    """The ASS file for one clip. `words` carry times in the source video; `start`..`end` is the clip."""
    st = LOOKS.get(look, LOOKS["bold"])
    W, H = settings.OUT_W, settings.OUT_H
    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {W}\nPlayResY: {H}\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Cap,{FONT},{st['size']},&H00{st['base']},&H00{st['base']},&H00000000,&H90000000,0,0,0,0,100,100,0,0,1,"
        f"{st['outline']},{st['shadow']},5,60,60,0,1\n"
        f"Style: Hook,{FONT},64,&H00121212,&H00121212,&H00FFFFFF,&H00FFFFFF,0,0,0,0,100,100,0,0,3,18,0,5,80,80,0,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    ev = []
    hook = _safe(hook)
    if hook:
        show = min(end - start, 4.0)
        ev.append(f"Dialogue: 2,{_ts(0)},{_ts(show)},Hook,,0,0,0,,{{\\an5\\pos({W // 2},{hook_y})"
                  f"\\fad(120,250)\\fscx90\\fscy90\\t(0,140,\\fscx100\\fscy100)}}{_wrap_hook(hook)}")
    inside = [w for w in words if start - 0.05 <= w["s"] < end]
    gs = groups(inside, st["group"])
    for gi, g in enumerate(gs):
        texts = [_safe(w["w"]) for w in g]
        if st["upper"]:
            texts = [t if DEVANAGARI.search(t) else t.upper() for t in texts]
        g_end = min(end, g[-1]["e"] + 0.2)
        if gi + 1 < len(gs):                       # never overlap the next group: two lines would draw on top of each other
            g_end = min(g_end, gs[gi + 1][0]["s"])
        g_end -= start
        for i, w in enumerate(g):
            a = w["s"] - start
            b = min(g[i + 1]["s"] - start, g_end) if i + 1 < len(g) else g_end
            if b - a < 0.02:
                continue
            parts = []
            for j, t in enumerate(texts):
                if j == i:
                    parts.append(f"{{\\c&H{st['active']}&\\fscx108\\fscy108}}{t}{{\\c&H{st['base']}&\\fscx100\\fscy100}}")
                else:
                    parts.append(t)
            pop = "\\fscx92\\fscy92\\t(0,90,\\fscx100\\fscy100)" if i == 0 else ""
            ev.append(f"Dialogue: 1,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{{\\an5\\pos({W // 2},{cap_y}){pop}}}{' '.join(parts)}")
    return head + "\n".join(ev) + "\n"
