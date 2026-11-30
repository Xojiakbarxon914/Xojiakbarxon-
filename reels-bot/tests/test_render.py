from __future__ import annotations

import asyncio

from conftest import ROOT, FakeTranscriber

from bot.media import concat_clips, normalize_clip, probe
from bot.pipeline import Job, Pipeline
from bot.plan import EditPlan, Span, TextCue, Zoom
from bot.render import RenderOptions, render, shrink
from bot.templates import load_templates


def test_normalize_any_orientation_to_vertical(tmp_path, media_dir):
    for name in ("portrait.mp4", "landscape.mp4", "silent.mov"):
        info = normalize_clip(media_dir / name, tmp_path / f"{name}.mkv")
        assert (info.width, info.height) == (1080, 1920)
        assert info.has_audio  # ovozsiz videoga jim yo'lak qo'shiladi


def test_concat_and_render_with_cuts_zoom_subs_music(tmp_path, media_dir):
    a = normalize_clip(media_dir / "portrait.mp4", tmp_path / "a.mkv")
    b = normalize_clip(media_dir / "landscape.mp4", tmp_path / "b.mkv")
    src = concat_clips([tmp_path / "a.mkv", tmp_path / "b.mkv"], tmp_path / "src.mkv")
    assert abs(probe(src).duration - (a.duration + b.duration)) < 0.2

    plan = EditPlan(
        keep=[Span(start=0.5, end=2.5), Span(start=4, end=7.5)],
        hook_text="Hook", titles=[TextCue(start=4.2, end=5.5, text="Ikkinchi")],
        zooms=[Zoom(start=1, end=2, scale=1.2), Zoom(start=5, end=6, scale=1.1)],
        subtitles=True, music=True, notes="",
    )
    ass = tmp_path / "s.ass"
    from bot.media import Word
    from bot.plan import Timeline
    from bot.subtitles import build_ass

    tl = Timeline(plan.keep)
    ass.write_text(build_ass(tl.map_words([Word("salom", 0.6, 1.0), Word("dunyo", 4.1, 4.6)]), [], (0, 2, "Hook")))
    out = render(src, tmp_path / "out.mp4", plan, ass, media_dir / "music.mp3", RenderOptions())
    info = probe(out)
    assert (info.width, info.height) == (1080, 1920) and info.has_audio
    assert abs(info.duration - 5.5) < 0.15


def test_shrink_respects_limit(tmp_path, media_dir):
    src = media_dir / "portrait.mp4"
    limit = 400_000  # 6 s uchun ~530 kbps
    assert src.stat().st_size > limit
    out = shrink(src, limit)
    assert out.stat().st_size <= limit


def test_pipeline_end_to_end_without_claude(tmp_path, media_dir, settings):
    tpl = load_templates(ROOT / "skills", ["reels-montaj"])["reels_montaj"]
    tr = FakeTranscriber("bir ikki uch to'rt besh olti", gap_after=2, gap=1.5)
    pipe = Pipeline(settings, tr, planner=None)
    job = Job.create(1, tpl, settings.work_dir)
    job.clips = [media_dir / "portrait.mp4"]
    pipe.prepare(job)
    assert job.duration > 5.5 and job.credits == 50 and len(job.words) == 6
    result = asyncio.run(pipe.produce(job))
    info = probe(result.video)
    assert (info.width, info.height) == (1080, 1920)
    assert info.duration < job.duration - 1.0  # pauza kesildi
    assert (job.dir / "subs.ass").exists()
