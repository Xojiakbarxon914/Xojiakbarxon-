from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.config import Settings  # noqa: E402
from bot.media import Word  # noqa: E402


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def make_video(path: Path, w: int, h: int, seconds: float, audio: bool = True, rate: int = 25) -> Path:
    args = ["-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate={rate}:duration={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}", "-c:a", "aac", "-shortest"]
    ffmpeg(*args, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path))
    return path


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("media")
    make_video(d / "portrait.mp4", 720, 1280, 6)
    make_video(d / "landscape.mp4", 1280, 720, 4)
    make_video(d / "silent.mov", 720, 1280, 3, audio=False)
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=200:duration=2", "-c:a", "libmp3lame", str(d / "music.mp3"))
    return d


@pytest.fixture
def settings(tmp_path, media_dir) -> Settings:
    music = tmp_path / "music"
    music.mkdir()
    (music / "track.mp3").write_bytes((media_dir / "music.mp3").read_bytes())
    return Settings(
        telegram_token="123456:TEST-TOKEN",
        use_claude=False,
        skills_dir=ROOT / "skills",
        music_dir=music,
        work_dir=tmp_path / "jobs",
        db_path=tmp_path / "bot.sqlite3",
        welcome_credits=100,
        admin_ids=frozenset({999}),
    )


def fake_words(text: str, start: float = 0.3, step: float = 0.45, gap_after: int | None = None,
               gap: float = 1.2) -> list[Word]:
    words, t = [], start
    for i, token in enumerate(text.split()):
        words.append(Word(token, t, t + step * 0.8))
        t += step
        if gap_after is not None and i == gap_after:
            t += gap
    return words


class FakeTranscriber:
    def __init__(self, text: str = "Salom do'stlar. Bugun reels montaj haqida gaplashamiz.", **kw):
        self.text = text
        self.kw = kw
        self.calls = 0

    def __call__(self, audio: Path):
        self.calls += 1
        return self.text, fake_words(self.text, **self.kw), "uz"
