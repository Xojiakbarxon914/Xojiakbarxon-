"""5-bosqich (2-qism): montaj - fon videolari + ovoz + subtitrlar -> 1080x1920 MP4.

Fon: `assets/backgrounds/` dagi kliplaringiz (ekran yozuvlari, b-roll, avatar animatsiyasi).
Har bir ssenariy qismi uchun boshqa klip olinadi, shuning uchun sahnalar almashib turadi.
Kliplar bo'lmasa, to'q rangli fon ishlatiladi.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path

from .media import Word, duration, run
from .subtitles import Style, build_ass, segment_starts

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}


@dataclass
class RenderSettings:
    width: int = 1080
    height: int = 1920
    fps: int = 30
    background_color: str = "0x121417"
    darken: float = 0.12          # fon videosini biroz qoraytirish (matn o'qilishi uchun)
    hook_seconds: float = 2.2
    crf: int = 20
    seed: int | None = None


def list_backgrounds(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in VIDEO_EXT)


def plan_segments(starts: list[float], total: float) -> list[tuple[float, float]]:
    """Qismlar boshlanish vaqtidan (start, davomiylik) ro'yxati. Juda qisqa qismlar qo'shib yuboriladi."""
    bounds = sorted({0.0, *[s for s in starts if 0 < s < total]})
    segs: list[tuple[float, float]] = []
    for i, s in enumerate(bounds):
        e = bounds[i + 1] if i + 1 < len(bounds) else total
        if segs and e - s < 1.0:
            ps, pd = segs[-1]
            segs[-1] = (ps, pd + (e - s))
        else:
            segs.append((s, e - s))
    return segs


def render(audio: Path, words: list[Word], segments_text: list[str], titles_text: list[str],
           on_screen_hook: str, out_path: Path, backgrounds_dir: Path,
           settings: RenderSettings | None = None, style: Style | None = None) -> Path:
    """segments_text: hook, beats..., cta matnlari; titles_text: ularga mos tepadagi sarlavhalar."""
    rs = settings or RenderSettings()
    st = style or Style(width=rs.width, height=rs.height)
    total = duration(audio) + 0.4
    starts = segment_starts(segments_text, words)

    titles = []
    for i, text in enumerate(titles_text):
        s = starts[i] if i < len(starts) else total
        e = starts[i + 1] if i + 1 < len(starts) else total
        if i == 0:
            s = max(s, rs.hook_seconds)  # hook paytida markazdagi yozuv ko'rinadi
        titles.append((s, e, text))
    hook = (0.0, min(rs.hook_seconds, total), on_screen_hook)

    work = out_path.parent / f"{out_path.stem}_work"
    work.mkdir(parents=True, exist_ok=True)
    ass_path = work / "subs.ass"
    ass_path.write_text(build_ass(words, titles, hook, st), encoding="utf-8")

    segs = plan_segments(starts, total)
    bgs = list_backgrounds(backgrounds_dir)
    rng = random.Random(rs.seed)
    w, h, fps = rs.width, rs.height, rs.fps

    inputs: list[str] = []
    filters: list[str] = []
    if bgs:
        picks = _pick(bgs, len(segs), rng)
        for i, ((_, dur), clip) in enumerate(zip(segs, picks)):
            clip_len = max(duration(clip), 0.1)
            offset = rng.uniform(0, max(0.0, clip_len - dur)) if clip_len > dur else 0.0
            inputs += ["-stream_loop", "-1", "-ss", f"{offset:.2f}", "-i", str(clip)]
            filters.append(
                f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,"
                f"fps={fps},trim=duration={dur:.3f},setpts=PTS-STARTPTS[v{i}]"
            )
        concat_in = "".join(f"[v{i}]" for i in range(len(segs)))
        filters.append(f"{concat_in}concat=n={len(segs)}:v=1:a=0,eq=brightness=-{rs.darken:.2f}[bg]")
        audio_idx = len(segs)
    else:
        inputs += ["-f", "lavfi", "-i", f"color=c={rs.background_color}:s={w}x{h}:r={fps}:d={total:.3f}"]
        filters.append("[0:v]null[bg]")
        audio_idx = 1
    inputs += ["-i", str(audio)]
    ass_arg = str(ass_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    filters.append(f"[bg]ass='{ass_arg}'[out]")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    run([
        "ffmpeg", "-y", "-loglevel", "error", *inputs,
        "-filter_complex", ";".join(filters),
        "-map", "[out]", "-map", f"{audio_idx}:a",
        "-t", f"{total:.3f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", str(rs.crf), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
        "-movflags", "+faststart",
        str(out_path),
    ], timeout=1800)
    return out_path


def _pick(items: list[Path], n: int, rng: random.Random) -> list[Path]:
    """Ketma-ket bir xil klip tushmasligiga harakat qiladi."""
    out: list[Path] = []
    for _ in range(n):
        choices = [p for p in items if not out or p != out[-1]] or items
        out.append(rng.choice(choices))
    return out
