"""Butun bot oqimi soxta Telegram serveri bilan: /start -> video -> matnni tuzatish -> tasdiqlash -> reels."""

from __future__ import annotations

import asyncio
import itertools
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.types import CallbackQuery, Chat, File, Message, Update, User, Video
from conftest import ROOT, FakeTranscriber

from bot.app import ReelsBot
from bot.db import Store
from bot.llm import ClaudeError, PlanResult
from bot.media import probe
from bot.pipeline import Pipeline
from bot.plan import EditPlan, Span, Zoom
from bot.templates import load_templates

USER_ID = 555


class FakeTelegram(BaseSession):
    def __init__(self, files: dict[str, Path], out_dir: Path):
        super().__init__()
        self.files = files
        self.out_dir = out_dir
        self.calls: list = []
        self.sent_videos: list[Path] = []
        self.ids = itertools.count(1000)

    async def close(self) -> None:
        pass

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name == "GetFile":
            p = self.files[method.file_id]
            return File(file_id=method.file_id, file_unique_id=method.file_id, file_size=p.stat().st_size,
                        file_path=f"videos/{method.file_id}")
        if name == "SendVideo":
            copy = self.out_dir / f"sent_{len(self.sent_videos)}.mp4"
            shutil.copy(method.video.path, copy)
            self.sent_videos.append(copy)
        if name in {"SendMessage", "SendVideo", "EditMessageText"}:
            return Message(message_id=next(self.ids), date=datetime.now(),
                           chat=Chat(id=getattr(method, "chat_id", USER_ID), type="private"),
                           text=getattr(method, "text", None))
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        data = self.files[url.rsplit("/", 1)[-1]].read_bytes()
        for i in range(0, len(data), chunk_size):
            yield data[i:i + chunk_size]

    def texts(self, method: str = "SendMessage") -> list[str]:
        return [c.text for c in self.calls if type(c).__name__ == method]


class Harness:
    def __init__(self, settings, media_dir, tmp_path, planner=None, transcriber=None):
        self.tg = FakeTelegram({"vid1": media_dir / "portrait.mp4", "vid2": media_dir / "landscape.mp4"}, tmp_path)
        self.bot = Bot(settings.telegram_token, session=self.tg,
                       default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        templates = load_templates(ROOT / "skills", ["reels-montaj"])
        self.transcriber = transcriber or FakeTranscriber("Salom dustlar bugun reels haqida gaplashamiz",
                                                          gap_after=1, gap=1.5)
        self.store = Store(settings.db_path)
        self.app = ReelsBot(settings, templates, self.store, Pipeline(settings, self.transcriber, planner))
        self.dp = self.app.dispatcher()
        self.user = User(id=USER_ID, is_bot=False, first_name="Test")
        self.chat = Chat(id=USER_ID, type="private")
        self.n = itertools.count(1)

    def msg(self, **kw) -> Message:
        return Message(message_id=next(self.n), date=datetime.now(), chat=self.chat, from_user=self.user, **kw)

    async def send(self, **kw) -> None:
        await self.dp.feed_update(self.bot, Update(update_id=next(self.n), message=self.msg(**kw)))

    async def video(self, file_id: str) -> None:
        size = self.tg.files[file_id].stat().st_size
        await self.send(video=Video(file_id=file_id, file_unique_id=file_id, width=720, height=1280, duration=6,
                                    file_size=size, file_name=f"{file_id}.mp4"))

    async def press(self, data: str) -> None:
        cb = CallbackQuery(id=str(next(self.n)), from_user=self.user, chat_instance="x", data=data,
                           message=self.msg(text="panel"))
        await self.dp.feed_update(self.bot, Update(update_id=next(self.n), callback_query=cb))
        await self.app.wait_idle()


def test_full_flow_two_clips_edit_text_confirm(settings, media_dir, tmp_path):
    async def scenario():
        h = Harness(settings, media_dir, tmp_path)
        await h.send(text="/start")
        assert "Salom!" in h.tg.texts()[-1]
        assert h.store.balance(USER_ID) == 100

        await h.video("vid1")
        await h.video("vid2")
        assert any("2-qism qabul qilindi" in t for t in h.tg.texts())

        await h.press("done")
        confirm = h.tg.texts()[-1]
        assert "Matnni tekshiring" in confirm and "Salom dustlar" in confirm and "50 ⚡" in confirm
        assert h.store.balance(USER_ID) == 100  # tasdiqlashdan oldin yechilmaydi

        await h.press("edit")
        await h.send(text="Salom do'stlar bugun reels haqida gaplashamiz")
        assert "Salom do'stlar" in h.tg.texts()[-1]

        await h.press("ok")
        assert h.store.balance(USER_ID) == 50
        assert len(h.tg.sent_videos) == 1
        info = probe(h.tg.sent_videos[0])
        assert (info.width, info.height) == (1080, 1920)
        assert info.duration < 10.0 - 1.0  # 6 s + 4 s dan pauzalar kesildi
        assert h.app.session(USER_ID).stage == "idle"
        assert not list(settings.work_dir.iterdir())  # vaqtinchalik fayllar tozalandi
        await h.bot.session.close()

    asyncio.run(scenario())


def test_not_enough_credits(settings, media_dir, tmp_path):
    async def scenario():
        h = Harness(settings, media_dir, tmp_path)
        await h.send(text="/start")
        h.store.add(USER_ID, -100, "test")
        await h.send(text="/reels_montaj")
        await h.video("vid1")
        await h.press("done")
        assert "Balans yetarli emas" in h.tg.texts()[-1]
        assert h.transcriber.calls == 0

    asyncio.run(scenario())


def test_render_failure_refunds_credits(settings, media_dir, tmp_path, monkeypatch):
    async def scenario():
        h = Harness(settings, media_dir, tmp_path)
        await h.send(text="/start")
        await h.video("vid1")
        await h.press("done")

        async def boom(job, progress=None):
            raise RuntimeError("ffmpeg tushib qoldi")

        monkeypatch.setattr(h.app.pipeline, "produce", boom)
        await h.press("ok")
        assert h.store.balance(USER_ID) == 100
        assert "qaytarildi" in h.tg.texts("EditMessageText")[-1]
        assert h.store.stats()["failed"] == 1

    asyncio.run(scenario())


class FakePlanner:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls = []

    async def plan(self, template, duration, clips, words, text):
        self.calls.append((template.name, duration, clips, text))
        if self.fail:
            raise ClaudeError("test")
        plan = EditPlan(keep=[Span(start=0.2, end=2.0), Span(start=3.0, end=5.0)], hook_text="Claude hook",
                        titles=[], zooms=[Zoom(start=1, end=1.8, scale=1.15)], subtitles=True, music=False,
                        notes="Pauzalar kesildi.")
        return PlanResult(plan, "claude-opus-5-5", 0.05, 9000, 3000)


@pytest.mark.parametrize("fail", [False, True])
def test_claude_plan_and_fallback(settings, media_dir, tmp_path, fail):
    async def scenario():
        planner = FakePlanner(fail=fail)
        h = Harness(settings, media_dir, tmp_path, planner=planner)
        await h.send(text="/start")
        await h.video("vid1")
        await h.press("done")
        await h.press("ok")
        assert planner.calls and planner.calls[0][0] == "reels-montaj"
        assert len(h.tg.sent_videos) == 1
        dur = probe(h.tg.sent_videos[0]).duration
        caption = [c.caption for c in h.tg.calls if type(c).__name__ == "SendVideo"][0]
        if fail:
            assert "oddiy montaj" in caption
        else:
            assert abs(dur - 3.8) < 0.15
            assert "Pauzalar kesildi." in caption

    asyncio.run(scenario())


def test_closed_mode_blocks_strangers(settings, media_dir, tmp_path):
    from dataclasses import replace

    closed = replace(settings, allowed_user_ids=frozenset({1}))

    async def scenario():
        h = Harness(closed, media_dir, tmp_path)
        await h.send(text="/start")
        assert "yopiq rejimda" in h.tg.texts()[-1]

    asyncio.run(scenario())
