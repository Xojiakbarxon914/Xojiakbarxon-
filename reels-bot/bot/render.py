"""Rejani FFmpeg bilan bajarish: kesish + ulash, zoom, subtitr/hook/sarlavha, musiqa, ovoz balandligi."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from .media import FPS, H, RATE, W, duration, run
from .plan import EditPlan, Timeline

log = logging.getLogger(__name__)


@dataclass
class RenderOptions:
    crf: int = 21
    preset: str = "veryfast"
    audio_bitrate: str = "160k"
    music_volume: float = 0.18
    loudness: float = -14.0
    fonts_dir: Path | None = None
    max_bytes: int | None = None


def _filter_path(p: Path) -> str:
    s = str(p.resolve())
    return s.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def zoom_expr(zooms: list[tuple[float, float, float]]) -> str:
    expr = "1"
    for s, e, scale in reversed(zooms):
        expr = f"if(between(it,{s:.3f},{e:.3f}),{scale:.3f},{expr})"
    return expr


def build_filter(plan: EditPlan, timeline: Timeline, ass_path: Path | None, has_music: bool,
                 opts: RenderOptions) -> str:
    parts: list[str] = []
    labels = []
    for i, seg in enumerate(plan.keep):
        d = seg.end - seg.start
        fade = min(0.03, d / 4)
        parts.append(f"[0:v]trim=start={seg.start:.3f}:end={seg.end:.3f},setpts=PTS-STARTPTS[v{i}]")
        parts.append(
            f"[0:a]atrim=start={seg.start:.3f}:end={seg.end:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={fade:.3f},afade=t=out:st={max(0.0, d - fade):.3f}:d={fade:.3f}[a{i}]"
        )
        labels.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(labels)}concat=n={len(plan.keep)}:v=1:a=1[vc][ac]")

    vchain = "[vc]"
    zooms = []
    for z in plan.zooms:
        mapped = timeline.map_range(z.start, z.end)
        if mapped and mapped[1] - mapped[0] >= 0.2:
            zooms.append((mapped[0], mapped[1], z.scale))
    steps = []
    if zooms:
        steps.append(
            f"zoompan=z='{zoom_expr(zooms)}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d=1:s={W}x{H}:fps={FPS}"
        )
    if ass_path is not None:
        fonts = f":fontsdir='{_filter_path(opts.fonts_dir)}'" if opts.fonts_dir else ""
        steps.append(f"ass=filename='{_filter_path(ass_path)}'{fonts}")
    steps.append("format=yuv420p")
    parts.append(f"{vchain}{','.join(steps)}[vout]")

    loud = f"loudnorm=I={opts.loudness}:TP=-1.5:LRA=11,aresample={RATE}"
    if has_music:
        parts.append("[ac]asplit=2[voice][sc]")
        parts.append(f"[1:a]aresample={RATE},aformat=channel_layouts=stereo,"
                     f"atrim=0:{timeline.total:.3f},volume={opts.music_volume}[mus]")
        parts.append("[mus][sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck]")
        parts.append(f"[voice][duck]amix=inputs=2:duration=first:normalize=0,{loud}[aout]")
    else:
        parts.append(f"[ac]{loud}[aout]")
    return ";".join(parts)


def render(source: Path, out: Path, plan: EditPlan, ass_path: Path | None, music: Path | None,
           opts: RenderOptions | None = None) -> Path:
    opts = opts or RenderOptions()
    timeline = Timeline(plan.keep)
    has_music = music is not None and plan.music
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source)]
    if has_music:
        cmd += ["-stream_loop", "-1", "-i", str(music)]
    cmd += [
        "-filter_complex", build_filter(plan, timeline, ass_path, has_music, opts),
        "-map", "[vout]", "-map", "[aout]",
        "-t", f"{timeline.total:.3f}",
        "-c:v", "libx264", "-preset", opts.preset, "-crf", str(opts.crf), "-r", str(FPS),
        "-c:a", "aac", "-b:a", opts.audio_bitrate, "-ar", str(RATE),
        "-movflags", "+faststart", str(out),
    ]
    run(cmd)
    if opts.max_bytes and out.stat().st_size > opts.max_bytes:
        out = shrink(out, opts.max_bytes, opts.audio_bitrate)
    return out


def shrink(path: Path, max_bytes: int, audio_bitrate: str = "128k") -> Path:
    """Telegram chegarasidan katta bo'lsa, bitreytni pasaytirib qayta kodlaydi."""
    dur = max(duration(path), 1.0)
    audio_kbps = int(audio_bitrate.rstrip("k"))
    video_kbps = max(300, int(max_bytes * 8 * 0.92 / dur / 1000) - audio_kbps)
    small = path.with_name(path.stem + "_small.mp4")
    log.info("Fayl katta (%s bayt), %s kbps ga siqilmoqda", path.stat().st_size, video_kbps)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-c:v", "libx264", "-preset", "veryfast",
         "-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.2)}k", "-bufsize", f"{video_kbps * 2}k",
         "-c:a", "aac", "-b:a", audio_bitrate, "-movflags", "+faststart", str(small)])
    return small
