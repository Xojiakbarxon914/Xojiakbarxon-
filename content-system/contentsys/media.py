"""Yuklab olish (yt-dlp), kadrlar (ffmpeg) va nutqni matnga o'girish (faster-whisper)."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass
class Word:
    text: str
    start: float
    end: float


def run(cmd: list[str], timeout: int = 900) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} xato berdi ({proc.returncode}): {proc.stderr[-800:]}")
    return proc.stdout


def download(url: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    template = str(out_dir / "source.%(ext)s")
    run(["yt-dlp", "--no-playlist", "-f", "mp4/best", "-o", template, "--no-progress", url])
    files = sorted(out_dir.glob("source.*"))
    if not files:
        raise RuntimeError(f"yt-dlp fayl yaratmadi: {url}")
    return files[0]


def duration(path: Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)])
    return float(json.loads(out)["format"]["duration"])


def keyframes(video: Path, out_dir: Path, count: int = 6, width: int = 540) -> list[Path]:
    """Video bo'ylab teng taqsimlangan `count` ta JPEG kadr."""
    out_dir.mkdir(parents=True, exist_ok=True)
    total = duration(video)
    frames = []
    for i in range(count):
        t = total * (i + 0.5) / count
        p = out_dir / f"frame_{i + 1:02d}.jpg"
        run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video),
             "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(p)])
        frames.append(p)
    return frames


@lru_cache(maxsize=2)
def _whisper(model_size: str):
    from faster_whisper import WhisperModel  # og'ir import - faqat kerak bo'lganda

    return WhisperModel(model_size, device="cpu", compute_type="int8")


def transcribe(path: Path, model_size: str = "small", language: str | None = None) -> tuple[str, list[Word]]:
    """Matn va so'zlar vaqti. language=None bo'lsa avtomatik aniqlanadi."""
    segments, _info = _whisper(model_size).transcribe(
        str(path), language=language, word_timestamps=True, vad_filter=True
    )
    words: list[Word] = []
    texts: list[str] = []
    for seg in segments:
        texts.append(seg.text.strip())
        for w in seg.words or []:
            if w.word.strip():
                words.append(Word(w.word.strip(), float(w.start), float(w.end)))
    return " ".join(texts).strip(), words
