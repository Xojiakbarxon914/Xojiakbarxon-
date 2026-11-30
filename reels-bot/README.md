# Reels montaj boti

Foydalanuvchi videoni yuboradi, bot uni tanlangan shablon (skill) bo'yicha tayyor reelsga aylantiradi:
pauza, xato va takrorlarni kesadi, so'zma-so'z subtitr, hook, sarlavha, zoom va fon musiqasini qo'yadi.
Post uchun izoh (caption) yozmaydi: faqat montaj.

## Foydalanuvchi uchun oqim

1. `/start` → «🎬 Yangi montaj» (yoki `/reels_montaj`, yoki videoni darhol yuborish).
2. Video yuboriladi: bitta yoki bir nechta qism (hook, asosiy qism, CTA), 3 daqiqagacha → «✅ Tayyor».
3. Bot nutqni matnga aylantiradi va ko'rsatadi. Foydalanuvchi tasdiqlaydi yoki «✏️ Tuzatish» bilan
   to'g'ri matnni yuboradi. Subtitr shu matndan olinadi.
4. «✅ Tasdiqlash» bosilganda quvvat (⚡) yechiladi va montaj boshlanadi. Xato bilan chiqsa quvvat qaytariladi.
5. Tayyor 1080×1920 video keladi.

## Qanday ishlaydi

```
video(lar) ─► FFmpeg: 1080x1920, 30 fps ga keltirish, ulash
          ─► faster-whisper: nutq + so'z vaqtlari (serverda, bepul)
          ─► foydalanuvchi matnni tasdiqlaydi/tuzatadi
          ─► Claude + skills/<shablon>/SKILL.md: montaj rejasi (JSON)
          ─► FFmpeg: kesish, zoom, ASS subtitr, musiqa, ovoz balandligi ─► Telegram
```

| Fayl | Vazifasi |
|---|---|
| `bot/app.py` | Telegram oqimi, balans, admin buyruqlari |
| `bot/pipeline.py` | Bosqichlar: tayyorlash → reja → render |
| `bot/llm.py` | Claude'ga so'rov (skill matni + transkript → reja) |
| `bot/plan.py` | Reja sxemasi, tekshirish, Claude bo'lmasa oddiy qoidalar |
| `bot/render.py`, `bot/subtitles.py` | FFmpeg render va ASS subtitr |
| `bot/align.py` | Tuzatilgan matnni so'z vaqtlariga moslash |
| `bot/db.py` | SQLite: foydalanuvchilar, quvvat, montajlar tarixi |

## Shablonlar = skill'lar

Har bir shablon `skills/<nom>/` papkasi:

- `SKILL.md`: montaj qoidalari, Claude Code skill formatida. Butunlay Claude'ga beriladi.
  `references/*.md` va papkadagi boshqa `.md` fayllar ham qo'shiladi.
- `bot.yaml` (ixtiyoriy): narx, subtitr ranglari, shrift o'lchami, musiqa balandligi.

Telegram buyrug'i papka nomidan olinadi: `reels-montaj` → `/reels_montaj`. Telegram buyruqlarida
chiziqcha bo'lmaydi.

**Hozir `skills/reels-montaj/SKILL.md` vaqtincha.** Haqiqiy skill'ni ulash uchun Mac'dagi
`~/.claude/skills/reels-montaj/` papkasini shu yerga nusxalang. `bot.yaml` faylini saqlab qoling.
`viral-montaj` va `orange` ham xuddi shunday qo'shiladi, keyin `.env` faylida yoqiladi:
`ENABLED_TEMPLATES=reels-montaj,viral-montaj,orange`.

Bot renderi bajara oladigan amallar: kesish, hook, sarlavha, zoom, subtitr va musiqa. Skill'da bundan
boshqa narsa bo'lsa (B-roll, effektlar, o'tishlar), uni render'ga qo'shish kerak bo'ladi.

## Ishga tushirish

Kompyuterda (Python 3.11+, ffmpeg o'rnatilgan bo'lishi kerak):

```bash
cd reels-bot
pip install -r requirements.txt
cp .env.example .env        # TELEGRAM_BOT_TOKEN va ANTHROPIC_API_KEY ni yozing
python -m bot
```

Docker bilan (server uchun tavsiya):

```bash
cp .env.example .env        # tokenlar, TELEGRAM_API_ID/HASH
docker compose up -d --build
```

Whisper modeli (`large-v3-turbo`, ~1.6 GB) birinchi ishga tushishda Hugging Face'dan yuklanadi.

### Katta videolar (muhim)

Rasmiy Bot API bot uchun faqat 20 MB gacha faylni yuklab olishga ruxsat beradi. 3 daqiqalik
telefon videosi undan katta bo'ladi. `docker-compose.yml` faylida o'zingizning Local Bot API serveringiz
bor, u bilan chegara 2 GB:

1. my.telegram.org → API development tools: `api_id` va `api_hash` oling va `.env` ga yozing.
2. Botni rasmiy serverdan bir marta chiqaring:
   `curl https://api.telegram.org/bot<TOKEN>/logOut`
3. `docker compose up -d`.

### Fon musiqasi

`assets/music/` ga litsenziyali treklarni qo'ying (`.mp3`, `.m4a`, `.wav`). Ma'lum bir shablon uchun:
`assets/music/<shablon-nomi>/`. Treklar tasodifiy tanlanadi va ovoz ostida avtomatik pasaytiriladi.

## Quvvat (⚡) va admin

- Narx `bot.yaml` dan olinadi: `price` quvvat har boshlangan `price_unit_seconds` soniya uchun
  (standart: 50 ⚡ / 90 s).
- `ADMIN_IDS` dagi foydalanuvchilar uchun buyruqlar: `/give <user_id> <quvvat>` balansni to'ldiradi
  (manfiy son ayiradi), `/stats` statistika va Claude xarajatini ko'rsatadi.
- To'lov tizimi (Click, Payme yoki Multicard) hali ulanmagan. Hozircha balans `/give` bilan to'ldiriladi.

## Xarajat (1 daqiqalik video)

| Qism | Narx |
|---|---|
| Whisper (serverda) | $0 |
| Claude Opus 5.5 (standart) | ~$0.10–0.16 |
| Claude Sonnet 5.5 (`CLAUDE_MODEL=claude-sonnet-5-5`) | ~$0.05–0.08 |
| FFmpeg render | server vaqti |

`ANTHROPIC_API_KEY` bo'lmasa, montaj rejasini oddiy qoidalar tuzadi: pauzalarni kesadi, hook va zoom
qo'yadi. Bu holatda Claude xarajati yo'q.

## Testlar

```bash
pip install -r requirements-dev.txt
python -m pytest -q tests
```

Testlar soxta Telegram serveri bilan butun oqimni tekshiradi: /start → video → matnni tuzatish →
tasdiqlash → tayyor video. Shuningdek render, balans va quvvatni qaytarish, Claude so'rovi va
Claude ishlamaganda oddiy qoidalarga o'tish ham tekshiriladi.
