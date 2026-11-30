"""Telegram bot: shablon tanlash -> video(lar) yuklash -> matnni tasdiqlash -> tayyor reels.

Quvvat (⚡) faqat matn tasdiqlanganda yechiladi; montaj bizning tomonimizdagi xato bilan
chiqmasa, avtomatik qaytariladi.
"""

from __future__ import annotations

import asyncio
import html
import logging
from dataclasses import dataclass, field
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup)

from .align import realign
from .config import Settings
from .db import Store
from .media import MediaError
from .pipeline import Job, Pipeline, price_for
from .templates import Template

log = logging.getLogger(__name__)


def esc(text: str) -> str:
    return html.escape(text, quote=False)

BTN_NEW = "🎬 Yangi montaj"
BTN_BALANCE = "⚡ Balans"
BTN_HELP = "❓ Yordam"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".3gp"}
MAX_CLIPS = 10
MAX_TEXT_SHOWN = 3500

MAIN_KB = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=BTN_NEW)], [KeyboardButton(text=BTN_BALANCE), KeyboardButton(text=BTN_HELP)]],
    resize_keyboard=True,
)


@dataclass
class Clip:
    file_id: str
    size: int
    name: str


@dataclass
class Session:
    stage: str = "idle"  # idle | uploading | preparing | confirm | editing | producing
    template: str | None = None
    clips: list[Clip] = field(default_factory=list)
    job: Job | None = None
    panel_id: int | None = None


def kb(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows]
    )


class ReelsBot:
    def __init__(self, settings: Settings, templates: dict[str, Template], store: Store, pipeline: Pipeline):
        self.settings = settings
        self.templates = templates
        self.store = store
        self.pipeline = pipeline
        self.welcome_credits = settings.welcome_credits
        self.payment_info = settings.payment_info or "Balansni to'ldirish uchun administratorga yozing."
        self.sessions: dict[int, Session] = {}
        self.semaphore = asyncio.Semaphore(settings.max_parallel_jobs)
        self.waiting = 0
        self.tasks: set[asyncio.Task] = set()
        self.router = Router()
        self._register()

    # ------------------------------------------------------------------ helpers
    def session(self, user_id: int) -> Session:
        return self.sessions.setdefault(user_id, Session())

    @property
    def default_template(self) -> Template:
        return next(iter(self.templates.values()))

    def spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def wait_idle(self) -> None:
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)

    async def safe_edit(self, bot: Bot, chat_id: int, message_id: int, text: str,
                        markup: InlineKeyboardMarkup | None = None) -> None:
        try:
            await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id, reply_markup=markup)
        except TelegramBadRequest as e:
            if "not modified" not in str(e):
                log.debug("edit xato: %s", e)

    async def safe_delete(self, bot: Bot, chat_id: int, message_id: int | None) -> None:
        if message_id is None:
            return
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except TelegramBadRequest:
            pass

    def reset(self, user_id: int) -> None:
        s = self.session(user_id)
        if s.job and not self.settings.keep_files:
            s.job.cleanup()
        self.sessions[user_id] = Session()

    async def guard(self, message: Message) -> bool:
        user = message.from_user
        if user is None:
            return False
        if not self.settings.is_allowed(user.id):
            await message.answer(f"Bu bot yopiq rejimda ishlayapti. Sizning ID: <code>{user.id}</code>")
            return False
        self.store.ensure_user(user.id, user.full_name, self.welcome_credits)
        return True

    def price_text(self, tpl: Template) -> str:
        price = int(tpl.style.get("price", 50))
        unit = int(float(tpl.style.get("price_unit_seconds", 90)))
        return f"{price} ⚡ (har {unit} soniyagacha)"

    # ------------------------------------------------------------------ flow
    async def start_montage(self, message: Message, tpl: Template) -> None:
        uid = message.chat.id
        self.reset(uid)
        s = self.session(uid)
        s.stage = "uploading"
        s.template = tpl.command
        await message.answer(
            f"🎬 <b>{esc(tpl.title)}</b>\n"
            f"Narx: {self.price_text(tpl)}. Balansingiz: {self.store.balance(uid)} ⚡\n\n"
            f"Videoni yuboring: MP4 yoki MOV, ovozi bilan, {self.settings.max_video_seconds // 60} daqiqagacha.\n"
            "Hook, asosiy qism va CTA alohida yozilgan bo'lsa, ketma-ket yuboring: bitta reels qilib ulayman.\n"
            "Pauza, xato va takrorlar bo'lsa ham mayli, ularni kesaman.",
            reply_markup=MAIN_KB,
        )

    async def add_clip(self, message: Message, clip: Clip) -> None:
        uid = message.chat.id
        s = self.session(uid)
        if clip.size and clip.size > self.settings.download_limit:
            mb = self.settings.download_limit // (1024 * 1024)
            await message.answer(
                f"⚠️ Fayl juda katta ({clip.size / 1024 / 1024:.0f} MB). Bot hozir {mb} MB gacha qabul qiladi.\n"
                "Videoni siqib yoki qisqartirib yuboring."
            )
            return
        if len(s.clips) >= MAX_CLIPS:
            await message.answer(f"Eng ko'pi {MAX_CLIPS} ta qism. «✅ Tayyor» ni bosing.")
            return
        s.clips.append(clip)
        await self.safe_delete(message.bot, uid, s.panel_id)
        panel = await message.answer(
            f"📥 {len(s.clips)}-qism qabul qilindi. Yana qism bo'lsa yuboring, bo'lmasa «Tayyor» ni bosing.",
            reply_markup=kb([(f"✅ Tayyor ({len(s.clips)} ta qism)", "done")], [("❌ Bekor qilish", "cancel")]),
        )
        s.panel_id = panel.message_id

    async def run_prepare(self, bot: Bot, chat_id: int, status_id: int) -> None:
        s = self.session(chat_id)
        tpl = self.templates[s.template or self.default_template.command]
        job = Job.create(chat_id, tpl, self.settings.work_dir)
        s.job = job
        self.store.job_started(job.id, chat_id, tpl.name)
        self.waiting += 1
        acquired = False
        try:
            if self.semaphore.locked():
                await self.safe_edit(bot, chat_id, status_id, f"⏳ Navbatdasiz ({self.waiting}-o'rin)...")
            async with self.semaphore:
                acquired = True
                self.waiting -= 1
                await self.safe_edit(bot, chat_id, status_id, "⬇️ Video yuklab olinmoqda...")
                for i, clip in enumerate(s.clips):
                    dst = job.dir / f"clip_{i:02d}{Path(clip.name).suffix.lower() or '.mp4'}"
                    await bot.download(clip.file_id, destination=dst)
                    job.clips.append(dst)
                await self.safe_edit(bot, chat_id, status_id, "🎧 Nutq matnga aylantirilmoqda...")
                await asyncio.to_thread(self.pipeline.prepare, job)
        except MediaError as e:
            self.store.job_update(job.id, status="failed", error=str(e))
            await self.safe_edit(bot, chat_id, status_id, f"⚠️ {esc(str(e))}")
            self.reset(chat_id)
            return
        except Exception as e:  # noqa: BLE001
            log.exception("prepare xato")
            self.store.job_update(job.id, status="failed", error=repr(e)[:500])
            await self.safe_edit(bot, chat_id, status_id,
                                 "⚠️ Videoni tayyorlashda xato chiqdi. Qaytadan urinib ko'ring.")
            self.reset(chat_id)
            return
        finally:
            if not acquired:
                self.waiting -= 1
        self.store.job_update(job.id, status="prepared", duration=job.duration)
        s.stage = "confirm"
        await self.safe_delete(bot, chat_id, status_id)
        await self.show_transcript(bot, chat_id)

    async def show_transcript(self, bot: Bot, chat_id: int) -> None:
        s = self.session(chat_id)
        job = s.job
        assert job is not None
        bal = self.store.balance(chat_id)
        if job.text:
            text = job.text if len(job.text) <= MAX_TEXT_SHOWN else job.text[:MAX_TEXT_SHOWN] + "…"
            body = (f"📝 <b>Matnni tekshiring</b>: subtitr shundan olinadi.\n\n{esc(text)}\n\n"
                    "Xato bo'lsa «✏️ Tuzatish» ni bosing va to'g'ri matnni yuboring.")
        else:
            body = "🔇 Videoda nutq topilmadi. Subtitrsiz montaj qilinadi."
        body += (f"\n\n⏱ {job.duration:.0f} s · Narx: <b>{job.credits} ⚡</b> · Balans: {bal} ⚡\n"
                 "Quvvat faqat tasdiqlaganingizdan keyin yechiladi.")
        rows = [[("✅ Tasdiqlash va montaj", "ok")]]
        if job.text:
            rows.append([("✏️ Tuzatish", "edit")])
        rows.append([("❌ Bekor qilish", "cancel")])
        await bot.send_message(chat_id, body, reply_markup=kb(*rows))

    async def run_produce(self, bot: Bot, chat_id: int, status_id: int) -> None:
        s = self.session(chat_id)
        job = s.job
        assert job is not None

        async def progress(text: str) -> None:
            await self.safe_edit(bot, chat_id, status_id, text)

        self.waiting += 1
        acquired = False
        try:
            if self.semaphore.locked():
                await progress(f"⏳ Navbatdasiz ({self.waiting}-o'rin)...")
            async with self.semaphore:
                acquired = True
                self.waiting -= 1
                self.store.job_update(job.id, status="producing")
                result = await self.pipeline.produce(job, progress)
                await progress("📤 Yuborilmoqda...")
                caption = "✅ Tayyor! " + esc(result.notes)[:800]
                if result.warnings:
                    caption += "\n" + esc(" ".join(result.warnings))
                if chat_id in self.settings.admin_ids:
                    caption += f"\n\n[admin] Claude: ~${result.usd:.3f}" if result.used_claude else "\n\n[admin] Claude ishlatilmadi"
                await bot.send_video(
                    chat_id, FSInputFile(result.video, filename="reels.mp4"), caption=caption,
                    width=1080, height=1920, duration=int(round(result.duration)), supports_streaming=True,
                    reply_markup=MAIN_KB,
                )
                self.store.job_update(job.id, status="done", usd=result.usd)
                await self.safe_delete(bot, chat_id, status_id)
        except Exception as e:  # noqa: BLE001
            log.exception("produce xato")
            if job.charged:
                self.store.add(chat_id, job.credits, f"qaytarildi: {job.id}")
            self.store.job_update(job.id, status="failed", error=repr(e)[:500])
            await self.safe_edit(bot, chat_id, status_id,
                                 f"⚠️ Montajda xato chiqdi. {job.credits} ⚡ balansingizga qaytarildi.")
        finally:
            if not acquired:
                self.waiting -= 1
            self.reset(chat_id)

    # ------------------------------------------------------------------ handlers
    def _register(self) -> None:
        r = self.router
        commands = list(self.templates)

        @r.message(CommandStart())
        async def on_start(message: Message) -> None:
            if not await self.guard(message):
                return
            names = "\n".join(f"/{t.command} — {esc(t.title)}, {self.price_text(t)}"
                              for t in self.templates.values())
            await message.answer(
                "Salom! Men videongizni tayyor reelsga aylantiraman: pauza va takrorlarni kesaman, "
                "subtitr, hook, zoom va musiqa qo'yaman.\n\n"
                f"Shablonlar:\n{names}\n\n"
                f"Balansingiz: {self.store.balance(message.chat.id)} ⚡\n"
                "Boshlash uchun «🎬 Yangi montaj» ni bosing yoki videoni darhol yuboring.",
                reply_markup=MAIN_KB,
            )

        @r.message(Command("help"))
        @r.message(F.text == BTN_HELP)
        async def on_help(message: Message) -> None:
            if not await self.guard(message):
                return
            await message.answer(
                "1. Shablonni tanlang (yoki videoni darhol yuboring).\n"
                "2. Video yuboring: bir yoki bir nechta qism, ovozi bilan.\n"
                "3. Matnni tekshiring: subtitr shundan olinadi. Kerak bo'lsa tuzating.\n"
                "4. Tasdiqlang: tayyor reels keladi.\n\n"
                "Quvvat faqat tasdiqlashda yechiladi; xato bilan chiqsa qaytariladi.\n"
                "/balans — balans, /cancel — joriy montajni bekor qilish."
            )

        @r.message(Command(*commands))
        async def on_template(message: Message, command: CommandObject) -> None:
            if not await self.guard(message):
                return
            if self.session(message.chat.id).stage in {"preparing", "producing"}:
                await message.answer("⏳ Avvalgi montaj tugashini kuting.")
                return
            await self.start_montage(message, self.templates[command.command.lower()])

        @r.message(F.text == BTN_NEW)
        async def on_new(message: Message) -> None:
            if not await self.guard(message):
                return
            if self.session(message.chat.id).stage in {"preparing", "producing"}:
                await message.answer("⏳ Avvalgi montaj tugashini kuting.")
                return
            if len(self.templates) == 1:
                await self.start_montage(message, self.default_template)
                return
            await message.answer("Shablonni tanlang:", reply_markup=kb(
                *[[(f"{t.title} · {t.style.get('price', 50)} ⚡", f"tpl:{t.command}")] for t in self.templates.values()]
            ))

        @r.callback_query(F.data.startswith("tpl:"))
        async def on_pick(cb: CallbackQuery) -> None:
            cmd = cb.data.split(":", 1)[1]
            await cb.answer()
            if cmd in self.templates and isinstance(cb.message, Message):
                pending = list(self.session(cb.message.chat.id).clips)
                await self.start_montage(cb.message, self.templates[cmd])
                for clip in pending:
                    await self.add_clip(cb.message, clip)

        @r.message(Command("balans", "balance"))
        @r.message(F.text == BTN_BALANCE)
        async def on_balance(message: Message) -> None:
            if not await self.guard(message):
                return
            await message.answer(
                f"⚡ Balansingiz: <b>{self.store.balance(message.chat.id)}</b> quvvat\n\n"
                f"{esc(self.payment_info)}\nSizning ID: <code>{message.chat.id}</code>"
            )

        @r.message(Command("cancel"))
        async def on_cancel_cmd(message: Message) -> None:
            s = self.session(message.chat.id)
            if s.stage in {"preparing", "producing"}:
                await message.answer("⏳ Bu bosqichda bekor qilib bo'lmaydi, biroz kuting.")
                return
            self.reset(message.chat.id)
            await message.answer("Bekor qilindi.", reply_markup=MAIN_KB)

        @r.message(Command("give"))
        async def on_give(message: Message, command: CommandObject) -> None:
            if message.chat.id not in self.settings.admin_ids:
                return
            try:
                uid_s, amount_s = (command.args or "").split()
                uid, amount = int(uid_s), int(amount_s)
            except ValueError:
                await message.answer("Foydalanish: /give <user_id> <quvvat>  (manfiy son ayiradi)")
                return
            bal = self.store.add(uid, amount, f"admin {message.chat.id}")
            await message.answer(f"OK. {uid} balansi: {bal} ⚡")
            try:
                await message.bot.send_message(uid, f"⚡ Balansingizga {amount} quvvat qo'shildi. Jami: {bal} ⚡")
            except Exception:  # noqa: BLE001
                pass

        @r.message(Command("stats"))
        async def on_stats(message: Message) -> None:
            if message.chat.id not in self.settings.admin_ids:
                return
            st = self.store.stats()
            await message.answer(
                f"Foydalanuvchilar: {st['users']}\nTayyor montaj: {st['done']}\nXato: {st['failed']}\n"
                f"Sarflangan quvvat: {st['credits_spent']} ⚡\nClaude xarajati: ~${st['usd']:.2f}"
            )

        @r.message(F.video | F.video_note | F.document)
        async def on_video(message: Message) -> None:
            if not await self.guard(message):
                return
            if message.video:
                v = message.video
                clip = Clip(v.file_id, v.file_size or 0, v.file_name or "video.mp4")
            elif message.video_note:
                v = message.video_note
                clip = Clip(v.file_id, v.file_size or 0, "note.mp4")
            else:
                d = message.document
                name = d.file_name or ""
                if not ((d.mime_type or "").startswith("video/") or Path(name).suffix.lower() in VIDEO_EXT):
                    await message.answer("Bu video fayl emas. MP4 yoki MOV yuboring.")
                    return
                clip = Clip(d.file_id, d.file_size or 0, name or "video.mp4")
            s = self.session(message.chat.id)
            if s.stage in {"preparing", "producing"}:
                await message.answer("⏳ Avvalgi montaj tugashini kuting.")
                return
            if s.stage in {"confirm", "editing"}:
                await message.answer("Avval joriy montajni tasdiqlang yoki /cancel bilan bekor qiling.")
                return
            if s.stage == "idle":
                if len(self.templates) > 1:
                    s.clips.append(clip)
                    await message.answer("Qaysi shablonda montaj qilay?", reply_markup=kb(
                        *[[(t.title, f"tpl:{t.command}")] for t in self.templates.values()]))
                    return
                await self.start_montage(message, self.default_template)
            await self.add_clip(message, clip)

        @r.callback_query(F.data == "done")
        async def on_done(cb: CallbackQuery) -> None:
            chat_id = cb.message.chat.id
            s = self.session(chat_id)
            if s.stage != "uploading" or not s.clips:
                await cb.answer("Avval video yuboring")
                return
            tpl = self.templates[s.template or self.default_template.command]
            minimum = price_for(tpl, 1)
            if self.store.balance(chat_id) < minimum:
                await cb.answer()
                await cb.message.answer(
                    f"⚡ Balans yetarli emas: kamida {minimum} quvvat kerak, sizda {self.store.balance(chat_id)}.\n"
                    f"{esc(self.payment_info)}\nSizning ID: <code>{chat_id}</code>"
                )
                return
            await cb.answer()
            s.stage = "preparing"
            s.panel_id = None
            await self.safe_edit(cb.bot, chat_id, cb.message.message_id, "⏳ Qabul qilindi...")
            self.spawn(self.run_prepare(cb.bot, chat_id, cb.message.message_id))

        @r.callback_query(F.data == "edit")
        async def on_edit(cb: CallbackQuery) -> None:
            s = self.session(cb.message.chat.id)
            await cb.answer()
            if s.stage != "confirm" or not s.job:
                return
            s.stage = "editing"
            await cb.message.answer("✏️ To'g'ri matnni bitta xabar qilib yuboring. "
                                    "Yuqoridagi matnni nusxalab, xatolarini tuzatsangiz bo'ladi.")
            await cb.message.answer(esc(s.job.text[:4000]))

        @r.message(F.text)
        async def on_text(message: Message) -> None:
            s = self.session(message.chat.id)
            if s.stage != "editing" or not s.job:
                if await self.guard(message):
                    await message.answer("Video yuboring yoki «🎬 Yangi montaj» ni bosing.", reply_markup=MAIN_KB)
                return
            new_text = message.text.strip()
            s.job.words = realign(s.job.words, new_text)
            s.job.text = new_text
            s.stage = "confirm"
            await self.show_transcript(message.bot, message.chat.id)

        @r.callback_query(F.data == "ok")
        async def on_ok(cb: CallbackQuery) -> None:
            chat_id = cb.message.chat.id
            s = self.session(chat_id)
            if s.stage != "confirm" or not s.job:
                await cb.answer("Bu montaj eskirgan")
                return
            job = s.job
            if not self.store.charge(chat_id, job.credits, f"montaj {job.id}"):
                await cb.answer()
                await cb.message.answer(
                    f"⚡ Balans yetarli emas: {job.credits} kerak, sizda {self.store.balance(chat_id)}.\n"
                    f"{esc(self.payment_info)}\nTo'ldirgach yana «Tasdiqlash» ni bosing."
                )
                return
            job.charged = True
            self.store.job_update(job.id, credits=job.credits)
            await cb.answer()
            s.stage = "producing"
            await self.safe_edit(cb.bot, chat_id, cb.message.message_id, "⏳ Montaj boshlandi...")
            self.spawn(self.run_produce(cb.bot, chat_id, cb.message.message_id))

        @r.callback_query(F.data == "cancel")
        async def on_cancel(cb: CallbackQuery) -> None:
            chat_id = cb.message.chat.id
            s = self.session(chat_id)
            await cb.answer()
            if s.stage in {"preparing", "producing"}:
                return
            if s.job:
                self.store.job_update(s.job.id, status="cancelled")
            self.reset(chat_id)
            await self.safe_edit(cb.bot, chat_id, cb.message.message_id, "Bekor qilindi.")

    async def set_commands(self, bot: Bot) -> None:
        cmds = [BotCommand(command="start", description="Boshlash")]
        cmds += [BotCommand(command=t.command, description=(t.title or t.name)[:256]) for t in self.templates.values()]
        cmds += [BotCommand(command="balans", description="Balans"),
                 BotCommand(command="cancel", description="Bekor qilish"),
                 BotCommand(command="help", description="Yordam")]
        await bot.set_my_commands(cmds)

    def dispatcher(self) -> Dispatcher:
        dp = Dispatcher()
        dp.include_router(self.router)
        return dp
