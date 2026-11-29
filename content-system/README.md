# Tungi smena — avtomatik Reels kontent tizimi

Har kecha siz uxlayotganingizda:

| # | Bosqich | Nima qiladi |
|---|---------|-------------|
| 1 | **Ko'rish** | `competitors` ro'yxatidagi akkauntlarning so'nggi roliklarini rasmiy Instagram Graph API orqali oladi |
| 2 | **Tanlash** | Muallifning o'zi uchun odatdagidan bir necha barobar ko'p reaksiya yig'gan roliklarni (outlier) ajratadi |
| 3 | **Tahlil** | Rolikni yuklab oladi, nutqni matnga o'giradi (faster-whisper), 6 ta kadr oladi, Claude hook, tuzilma va formatni tahlil qiladi. Natija **tahlillar bazasi**ga yoziladi |
| 4 | **Ssenariy** | `topics.txt` dagi navbatdagi mavzu (yoki Claude o'zi tanlaydi) + eng yaxshi tahlillar asosida **original** ssenariy yozadi |
| 5 | **Ovoz va montaj** | ElevenLabs'dagi klonlangan ovozingizda o'qiydi, so'zma-so'z subtitr, hook va sarlavhalar qo'shadi, fon kliplaringizdan 1080×1920 video yig'adi |
| 6 | **Joylash** | Instagramga Reels qilib joylaydi (`auto_publish: true` bo'lsa) yoki ko'rib chiqishingiz uchun qoldiradi. Natija Telegramga keladi |

Tahlil qilingan roliklardan faqat **tuzilma va usullar** olinadi — matn, raqam va hikoyalar ko'chirilmaydi.

## 1. Kerakli akkauntlar va kalitlar

| Nima | Qayerdan | O'zgaruvchi |
|------|----------|-------------|
| Claude API kaliti | console.anthropic.com → API Keys | `ANTHROPIC_API_KEY` |
| Instagram Business/Creator akkaunt + Facebook sahifa | Instagram ilovasi → Sozlamalar → Akkaunt turi; keyin Facebook sahifaga ulash | — |
| Meta ilovasi va uzoq muddatli token | developers.facebook.com → ilova yarating → Instagram Graph API. Ruxsatlar: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `business_management`. Graph API Explorer'da token oling va uzoq muddatlisiga almashtiring (sahifa tokeni muddatsiz bo'ladi) | `IG_ACCESS_TOKEN` |
| Instagram akkaunt ID | Graph API Explorer: `me/accounts?fields=instagram_business_account` | `IG_USER_ID` |
| Klonlangan ovoz | elevenlabs.io → Voices → Add voice → Instant/Professional Voice Clone (o'z ovozingizdan 1-3 daqiqa toza yozuv). Voice ID ni nusxalang | `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` |
| Telegram (ixtiyoriy) | @BotFather'da bot yarating; botga yozib, `getUpdates` dan chat ID ni oling | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |

**Muhim cheklovlar**
- Raqobatchilar ham Business/Creator akkaunt bo'lishi kerak — aks holda API ularni ko'rsatmaydi (xato hisobotga yoziladi, qolganlari davom etadi).
- API boshqa akkauntlar uchun ko'rishlar sonini bermaydi, shuning uchun outlier like va kommentlar bo'yicha hisoblanadi.
- Instagram API orqali sutkasiga 50 tagacha post joylash mumkin.

## 2. Kompyuterda ishga tushirish

```bash
cd content-system
pip install -r requirements.txt          # ffmpeg ham o'rnatilgan bo'lishi kerak
cp .env.example .env                     # kalitlarni yozing
cp config.example.yaml config.yaml       # nisha, persona, raqobatchilarni moslang
# fon kliplaringizni assets/backgrounds/ ga qo'ying (mp4/mov, istalgan o'lcham)

python -m contentsys stats               # baza holati
python -m contentsys discover            # 1-2 bosqich
python -m contentsys analyze             # 3 bosqich
python -m contentsys analyze-url https://www.instagram.com/reel/XXXX/   # bitta rolikni qo'lda qo'shish
python -m contentsys write --topic "Mavzu"
python -m contentsys produce 1           # 1-ssenariydan video
python -m contentsys night --no-publish  # butun smena, joylamasdan
```

Natijalar: `data/videos/<sana>_<id>/reel.mp4`, `caption.txt`, `script.json`; hisobotlar `data/runs/`.

## 3. Har kecha avtomatik (GitHub Actions)

1. Repo → Settings → Secrets and variables → Actions → yuqoridagi barcha o'zgaruvchilarni **Secrets** sifatida qo'shing.
2. `config.example.yaml` ni o'zingizga moslang (yoki `config.yaml` yarating va commit qiling — unda sir yo'q).
3. `.github/workflows/night-shift.yml` har kuni **03:55 (Toshkent)** da ishga tushadi. Qo'lda: Actions → Tungi smena → Run workflow (mavzu va joylashni tanlash mumkin).
4. Tayyor video har bir ishga tushirishning **Artifacts** bo'limida 14 kun saqlanadi; tahlillar bazasi keshda saqlanib, kechadan kechaga to'planadi.

## 4. Tavsiya etilgan tartib

1. Birinchi hafta `auto_publish: false` — har kuni videoni ko'rib, o'zingiz joylang. Ssenariy uslubi yoqmasa, `persona` va `write.cta` ni o'zgartiring.
2. Tahlillar bazasi 20-30 taga yetgach, ssenariylar sifati sezilarli oshadi. Tezlashtirish uchun `analyze-url` bilan yaxshi roliklarni qo'lda qo'shing.
3. Hammasi yoqqach `auto_publish: true`.

## Tuzilma

```
contentsys/
  instagram.py   Graph API: Business Discovery + Reels joylash (resumable upload)
  discover.py    outlier hisobi
  media.py       yt-dlp, kadrlar, faster-whisper
  llm.py         Claude: tahlil va ssenariy (tuzilmali JSON)
  voice.py       ElevenLabs, so'zlar vaqti
  subtitles.py   ASS subtitrlar (karaoke uslubi)
  render.py      ffmpeg montaj
  pipeline.py    tungi smena + hisobot
tests/           python -m pytest
```

Claude so'rovlarida server tomonidagi zaxira (`fallbacks: "default"`) yoqilgan: xavfsizlik filtri so'rovni rad etsa, server uni avtomatik ravishda boshqa modelda qayta bajaradi.
