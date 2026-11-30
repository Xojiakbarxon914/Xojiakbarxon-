"""ASS subtitrlar: pastda 1-3 so'z, aytilayotgan so'z rang bilan ajratiladi;
markazda hook, tepada sarlavhalar. Ranglar va o'lchamlar shablonning bot.yaml faylidan olinadi."""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any

from .media import Word


@dataclass
class Style:
    font: str = "DejaVu Sans"
    width: int = 1080
    height: int = 1920
    sub_size: int = 78
    title_size: int = 84
    hook_size: int = 110
    text_color: str = "FFFFFF"      # RGB
    accent_color: str = "FF6A2B"    # RGB - aytilayotgan so'z va hook
    outline: int = 6
    sub_margin_v: int = 430         # pastdan masofa
    max_words_per_chunk: int = 3
    max_chunk_seconds: float = 1.4
    uppercase: bool = True
    hook_seconds: float = 2.4

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, **overrides: Any) -> "Style":
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in (data or {}).items() if k in known}
        values.update({k: v for k, v in overrides.items() if v is not None})
        for key in ("text_color", "accent_color"):
            if key in values:
                values[key] = str(values[key]).lstrip("#")
        return cls(**values)


def _ass_color(rgb: str, alpha: str = "00") -> str:
    rgb = rgb.lstrip("#")
    return f"&H{alpha}{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}".upper()


def _ts(seconds: float) -> str:
    cs = int(round(max(0.0, seconds) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def chunk_words(words: list[Word], max_words: int, max_seconds: float) -> list[list[Word]]:
    chunks: list[list[Word]] = []
    cur: list[Word] = []
    for w in words:
        if cur and (len(cur) >= max_words or w.end - cur[0].start > max_seconds
                    or cur[-1].text[-1:] in ".!?,:;" or w.start - cur[-1].end > 0.6):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def build_ass(words: list[Word], titles: list[tuple[float, float, str]], hook: tuple[float, float, str] | None,
              style: Style | None = None) -> str:
    st = style or Style()
    up = (lambda s: s.upper()) if st.uppercase else (lambda s: s)
    white = _ass_color(st.text_color)
    accent = _ass_color(st.accent_color)
    black = _ass_color("000000")
    shadow = _ass_color("000000", "60")
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {st.width}
PlayResY: {st.height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{st.font},{st.sub_size},{white},{white},{black},{shadow},-1,0,0,0,100,100,2,0,1,{st.outline},3,2,80,80,{st.sub_margin_v},1
Style: Title,{st.font},{st.title_size},{white},{white},{black},{shadow},-1,0,0,0,100,100,1,0,1,{st.outline + 1},3,8,70,70,260,1
Style: Hook,{st.font},{st.hook_size},{white},{white},{black},{shadow},-1,0,0,0,100,100,1,0,1,{st.outline + 3},4,5,70,70,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: list[str] = []
    if hook and hook[2].strip():
        s, e, text = hook
        lines.append(f"Dialogue: 2,{_ts(s)},{_ts(e)},Hook,,0,0,0,,"
                     f"{{\\fad(80,150)\\c{accent}}}{_escape(up(text))}")
    for s, e, text in titles:
        if text.strip() and e > s:
            lines.append(f"Dialogue: 1,{_ts(s)},{_ts(e)},Title,,0,0,0,,{{\\fad(120,120)}}{_escape(up(text))}")

    chunks = chunk_words(words, st.max_words_per_chunk, st.max_chunk_seconds)
    for ci, chunk in enumerate(chunks):
        next_start = chunks[ci + 1][0].start if ci + 1 < len(chunks) else chunk[-1].end + 0.3
        for wi, w in enumerate(chunk):
            start = w.start
            end = chunk[wi + 1].start if wi + 1 < len(chunk) else max(w.end, min(next_start, w.end + 0.4))
            if end <= start:
                end = start + 0.05
            parts = []
            for j, other in enumerate(chunk):
                word = _escape(up(other.text))
                parts.append(f"{{\\c{accent}}}{word}{{\\c{white}}}" if j == wi else word)
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Sub,,0,0,0,,{' '.join(parts)}")
    return header + "\n".join(lines) + "\n"
