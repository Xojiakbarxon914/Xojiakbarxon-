"""Montaj bosqichlari.

1) prepare: kliplarni 1080x1920 ga keltirish, ulash, nutqni matnga aylantirish
   (foydalanuvchi keyin matnni tasdiqlaydi yoki tuzatadi);
2) produce: Claude (yoki oddiy qoidalar) bilan reja, subtitr, FFmpeg render.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Protocol

from .config import Settings
from .llm import ClaudeError, ClaudePlanner
from .media import MediaError, Word, concat_clips, extract_audio, normalize_clip
from .plan import EditPlan, Timeline, heuristic_plan, normalize_plan
from .render import RenderOptions, render
from .subtitles import Style, build_ass
from .templates import Template

log = logging.getLogger(__name__)

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".flac"}
Progress = Callable[[str], Awaitable[None]]


class TranscribeFn(Protocol):
    def __call__(self, audio: Path) -> tuple[str, list[Word], str]: ...


@dataclass
class Job:
    id: str
    user_id: int
    template: Template
    dir: Path
    clips: list[Path] = field(default_factory=list)
    source: Path | None = None
    duration: float = 0.0
    text: str = ""
    words: list[Word] = field(default_factory=list)
    language: str = ""
    credits: int = 0
    charged: bool = False

    @classmethod
    def create(cls, user_id: int, template: Template, work_dir: Path) -> "Job":
        job_id = uuid.uuid4().hex[:12]
        d = work_dir / job_id
        d.mkdir(parents=True, exist_ok=True)
        return cls(id=job_id, user_id=user_id, template=template, dir=d)

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


@dataclass
class Result:
    video: Path
    duration: float
    notes: str
    used_claude: bool
    usd: float = 0.0
    warnings: list[str] = field(default_factory=list)


def price_for(template: Template, seconds: float) -> int:
    """Shablon narxi (quvvat) har boshlangan `price_unit_seconds` uchun."""
    price = int(template.style.get("price", 50))
    unit = float(template.style.get("price_unit_seconds", 90))
    return price * max(1, math.ceil(seconds / unit - 1e-6))


def pick_music(music_dir: Path, template: Template) -> Path | None:
    for folder in (music_dir / template.name, music_dir):
        if folder.is_dir():
            tracks = [p for p in folder.iterdir() if p.suffix.lower() in AUDIO_EXT]
            if tracks:
                return random.choice(tracks)
    return None


class Pipeline:
    def __init__(self, settings: Settings, transcribe: TranscribeFn, planner: ClaudePlanner | None):
        self.settings = settings
        self.transcribe = transcribe
        self.planner = planner

    # ---------------------------------------------------------------- 1-bosqich
    def prepare(self, job: Job) -> None:
        """Sinxron (og'ir) - asyncio.to_thread ichida chaqiriladi."""
        landscape = str(job.template.style.get("landscape", "blur"))
        normalized = []
        for i, clip in enumerate(job.clips):
            dst = job.dir / f"norm_{i:02d}.mkv"
            normalize_clip(clip, dst, landscape=landscape)
            normalized.append(dst)
        job.source = concat_clips(normalized, job.dir / "source.mkv")
        from .media import duration as media_duration

        job.duration = media_duration(job.source)
        if job.duration > self.settings.max_video_seconds + 0.5:
            raise MediaError(
                f"Video juda uzun: {job.duration:.0f} s. Eng ko'pi {self.settings.max_video_seconds} s."
            )
        audio = extract_audio(job.source, job.dir / "audio.wav")
        job.text, job.words, job.language = self.transcribe(audio)
        job.credits = price_for(job.template, job.duration)

    # ---------------------------------------------------------------- 2-bosqich
    async def make_plan(self, job: Job) -> tuple[EditPlan, bool, float, list[str]]:
        warnings: list[str] = []
        if self.planner is not None:
            try:
                res = await self.planner.plan(job.template, job.duration, len(job.clips), job.words, job.text)
                return res.plan, True, res.usd, warnings
            except ClaudeError as e:
                log.warning("Claude rejasi olinmadi (%s), oddiy qoidalar ishlatiladi", e)
                warnings.append("AI reja olinmadi, oddiy montaj qilindi.")
        return heuristic_plan(job.duration, job.words), False, 0.0, warnings

    async def produce(self, job: Job, progress: Progress | None = None) -> Result:
        async def say(text: str) -> None:
            if progress:
                await progress(text)

        await say("🧠 Montaj rejasi tuzilmoqda...")
        raw_plan, used_claude, usd, warnings = await self.make_plan(job)
        plan = normalize_plan(raw_plan, job.duration)
        timeline = Timeline(plan.keep)

        style = Style.from_dict(job.template.style, font=self.settings.font_name)
        ass_path = None
        words_out = timeline.map_words(job.words) if plan.subtitles else []
        titles = []
        for t in plan.titles:
            mapped = timeline.map_range(t.start, t.end)
            if mapped:
                titles.append((mapped[0], mapped[1], t.text))
        hook = (0.0, min(style.hook_seconds, timeline.total), plan.hook_text) if plan.hook_text else None
        if words_out or titles or hook:
            ass_path = job.dir / "subs.ass"
            ass_path.write_text(build_ass(words_out, titles, hook, style), encoding="utf-8")

        music = pick_music(self.settings.music_dir, job.template) if plan.music else None
        opts = RenderOptions(
            music_volume=float(job.template.style.get("music_volume", 0.18)),
            fonts_dir=self.settings.fonts_dir,
            max_bytes=int(self.settings.upload_limit * 0.95),
        )
        await say("🎬 Video yig'ilmoqda...")
        assert job.source is not None
        out = await asyncio.to_thread(render, job.source, job.dir / "result.mp4", plan, ass_path, music, opts)
        return Result(video=out, duration=timeline.total, notes=plan.notes, used_claude=used_claude, usd=usd,
                      warnings=warnings)
