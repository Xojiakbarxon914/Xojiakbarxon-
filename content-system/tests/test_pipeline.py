"""Butun tungi smena: tashqi API'lar soxta, montaj esa haqiqiy ffmpeg bilan."""

import json
import shutil
import subprocess

import pytest

from contentsys import pipeline as pl
from contentsys.config import Config, Secrets
from contentsys.db import DB
from contentsys.media import Word
from contentsys.models import HitAnalysis, Script, ScriptBeat

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kerak")


def _probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                          "-show_entries", "format=duration", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


class FakeIG:
    def __init__(self):
        self.published = []

    def recent_media(self, username, limit):
        base = [{"id": f"{username}{i}", "author": username, "like_count": 100, "comments_count": 0,
                 "media_product_type": "REELS", "permalink": f"https://ig/{username}{i}",
                 "timestamp": "2099-01-01T00:00:00+0000"} for i in range(5)]
        base[0]["like_count"] = 900
        return base

    def publish_reel(self, video, caption, share_to_feed=True):
        self.published.append((video, caption))
        return "IG123"


class FakeClaude:
    def __init__(self):
        self.topics = []

    def analyze_reel(self, transcript, frames, meta, language):
        return HitAnalysis(topic="AI", hook_text=transcript[:20], hook_type="result-first", hook_why="w",
                           format="screen recording", structure=[], retention_devices=["fast cuts"],
                           emotional_triggers=["curiosity"], cta="follow", why_it_worked="w",
                           reusable_template="hook -> demo -> payoff")

    def write_script(self, topic, analyses, **kw):
        self.topics.append(topic)
        assert analyses, "tahlillar bazasi ssenariyga berilishi kerak"
        return Script(topic=topic or "Claude tanlagan mavzu", title="T", hook="Bu kecha men uxladim.",
                      on_screen_hook="Tungi smena",
                      beats=[ScriptBeat(text="Claude esa ishladi va video tayyorladi.", on_screen_text="Claude",
                                        visual_hint="screen"),
                             ScriptBeat(text="Ertalab hammasi tayyor edi.", on_screen_text="Natija",
                                        visual_hint="phone")],
                      cta="Izohga SETAP deb yozing.", caption="Tungi smena", hashtags=["ai", "#claude"],
                      estimated_seconds=8, reference_reel_ids=[a["reel_id"] for a in analyses])


def _sine(path, seconds=4.0):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=330:duration={seconds}", "-c:a", "libmp3lame", str(path)], check=True)


@pytest.fixture
def shift(tmp_path, monkeypatch):
    (tmp_path / "topics.txt").write_text("# izoh\nBirinchi mavzu\nIkkinchi mavzu\n", encoding="utf-8")
    raw = {"language": "uz", "competitors": ["alpha", "beta"],
           "discover": {"min_outlier_ratio": 3.0, "max_new_per_night": 5},
           "render": {"backgrounds_dir": "bg", "width": 360, "height": 640, "fps": 15},
           "publish": {"auto_publish": False}}
    cfg = Config(raw=raw, root=tmp_path, secrets=Secrets(*[None] * 6))

    monkeypatch.setattr(pl, "download", lambda url, d: (d.mkdir(parents=True, exist_ok=True), d / "v.mp4")[1])
    monkeypatch.setattr(pl, "keyframes", lambda v, d, n: [])
    monkeypatch.setattr(pl, "transcribe", lambda p, m=None, l=None: ("Men uxlayotganimda Claude ishlaydi", []))

    def fake_tts(text, out, **kw):
        _sine(out)
        n = len(text.split())
        return [Word(w, i * 3.8 / n, (i + 0.8) * 3.8 / n) for i, w in enumerate(text.split())]

    monkeypatch.setattr(pl, "synthesize", fake_tts)
    return pl.NightShift(cfg, db=DB(tmp_path / "data" / "content.db"), claude=FakeClaude(), instagram=FakeIG())


@needs_ffmpeg
def test_full_night_without_publish(shift, tmp_path):
    report = shift.run()
    assert all(s["ok"] for s in report["steps"].values()), report
    st = report["steps"]
    assert st["discover"]["posts_seen"] == 10 and st["discover"]["new_reels"] == 10
    assert sorted(st["analyze"]["analyzed"]) == ["alpha0", "beta0"]   # 900 / 100 = 9x
    assert st["write"]["topic"] == "Birinchi mavzu" and st["write"]["topic_source"] == "siz tanladingiz"
    assert shift._ig.published == []

    info = _probe(st["produce"]["video"])
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (360, 640)
    assert any(s["codec_type"] == "audio" for s in info["streams"])
    assert float(info["format"]["duration"]) >= 4.0
    assert (tmp_path / "data" / "runs").exists()
    assert "#claude" in (tmp_path / "data" / "videos").glob("*/caption.txt").__next__().read_text()

    # Ikkinchi kecha: navbatdagi mavzu, tahlil qilingan roliklar qayta tahlil qilinmaydi
    report2 = shift.run(publish=True)
    assert report2["steps"]["write"]["topic"] == "Ikkinchi mavzu"
    assert report2["steps"]["analyze"]["picked"] == 0
    assert report2["steps"]["publish"]["ig_media_id"] == "IG123"
    # Uchinchi kecha: navbat tugadi -> Claude o'zi tanlaydi
    report3 = shift.run(skip_discover=True, publish=False)
    assert report3["steps"]["write"]["topic_source"] == "Claude tanladi"
    assert shift.claude.topics == ["Birinchi mavzu", "Ikkinchi mavzu", None]


@needs_ffmpeg
def test_render_with_background_clips(shift, tmp_path):
    bg = tmp_path / "bg"
    bg.mkdir()
    for i, color in enumerate(["red", "blue"]):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"color=c={color}:s=640x360:d=1.5", str(bg / f"clip{i}.mp4")], check=True)
    report = shift.run(skip_discover=True, topic="Qo'lda mavzu")
    # tahlillar bazasi bo'sh bo'lgani uchun FakeClaude assert qiladi -> write bosqichi xato
    assert not report["steps"]["write"]["ok"]
    shift.analyze_pending()  # baza bo'sh: hali discover qilinmagan
    shift.discover()
    shift.analyze_pending()
    report = shift.run(skip_discover=True, topic="Qo'lda mavzu")
    assert report["steps"]["produce"]["ok"], report
    info = _probe(report["steps"]["produce"]["video"])
    assert float(info["format"]["duration"]) >= 4.0


def test_discover_survives_failed_account(shift):
    calls = []

    def flaky(username, limit):
        calls.append(username)
        if username == "alpha":
            raise RuntimeError("akkaunt business emas")
        return FakeIG().recent_media(username, limit)

    shift._ig.recent_media = flaky
    out = shift.discover()
    assert out["failed_accounts"] == {"alpha": "akkaunt business emas"}
    assert out["posts_seen"] == 5 and calls == ["alpha", "beta"]
