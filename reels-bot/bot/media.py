"""FFmpeg yordamchilari va nutqni matnga aylantirish (faster-whisper)."""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

W, H, FPS, RATE = 1080, 1920, 30, 48000


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class VideoInfo:
    duration: float
    width: int
    height: int
    has_audio: bool
    has_video: bool


class MediaError(RuntimeError):
    """Foydalanuvchiga ko'rsatsa bo'ladigan xato (masalan, fayl video emas)."""


def run(cmd: list[str], timeout: int = 1800) -> str:
    log.debug("run: %s", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} xato berdi ({proc.returncode}): {proc.stderr[-1500:]}")
    return proc.stdout


def probe(path: Path) -> VideoInfo:
    try:
        out = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], 120)
    except RuntimeError as e:
        raise MediaError("Faylni o'qib bo'lmadi: bu video emas yoki buzilgan") from e
    data = json.loads(out)
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    width = int(v.get("width", 0)) if v else 0
    height = int(v.get("height", 0)) if v else 0
    rotation = 0
    if v:
        rotation = int(float(v.get("tags", {}).get("rotate", 0) or 0))
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rotation = int(float(sd["rotation"]))
    if abs(rotation) % 180 == 90:
        width, height = height, width
    dur = float(data.get("format", {}).get("duration") or (v or {}).get("duration") or 0)
    return VideoInfo(duration=dur, width=width, height=height, has_audio=a is not None, has_video=v is not None)


def duration(path: Path) -> float:
    return probe(path).duration


def normalize_clip(src: Path, dst: Path, *, landscape: str = "blur") -> VideoInfo:
    """Har qanday klipni 1080x1920, 30 fps, 48 kHz stereo ko'rinishiga keltiradi (oraliq .mkv).

    Gorizontal/kvadrat video: landscape="blur" - xira fon ustida to'liq kadr; "crop" - markazdan qirqish.
    Ovozi yo'q video uchun jim ovoz yo'lagi qo'shiladi.
    """
    info = probe(src)
    if not info.has_video or info.width == 0:
        raise MediaError("Faylda video yo'q")
    if info.duration <= 0.2:
        raise MediaError("Video juda qisqa")
    wide = info.width / max(info.height, 1) > 0.8
    cover = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    if wide and landscape == "blur":
        vf = (f"[0:v]split=2[bg][fg];[bg]{cover},boxblur=24:2,eq=brightness=-0.06[bgb];"
              f"[fg]scale={W}:-2[fgs];[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS},format=yuv420p[v]")
    else:
        vf = f"[0:v]{cover},setsar=1,fps={FPS},format=yuv420p[v]"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src)]
    if info.has_audio:
        af = f"[0:a]aresample={RATE},aformat=sample_fmts=s16:channel_layouts=stereo[a]"
    else:
        cmd += ["-f", "lavfi", "-t", f"{info.duration:.3f}", "-i", f"anullsrc=r={RATE}:cl=stereo"]
        af = "[1:a]aformat=sample_fmts=s16:channel_layouts=stereo[a]"
    cmd += ["-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[a]", "-t", f"{info.duration:.3f}",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "17", "-c:a", "pcm_s16le", str(dst)]
    run(cmd)
    return probe(dst)


def concat_clips(clips: list[Path], dst: Path) -> Path:
    """normalize_clip'dan o'tgan klipni ketma-ket ulaydi (qayta kodlamasdan)."""
    if len(clips) == 1:
        clips[0].replace(dst)
        return dst
    lst = dst.with_suffix(".txt")
    lst.write_text("".join(f"file '{c.resolve()}'\n" for c in clips), encoding="utf-8")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(dst)])
    return dst


def extract_audio(src: Path, dst: Path) -> Path:
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(dst)])
    return dst


# Lotin yozuvidagi o'zbekcha imloga yo'naltiradi (o', g', sh, ch).
UZ_PROMPT = "Assalomu alaykum. Bugun sizga o'zbek tilida gapiraman: g'oya, o'qish, sho'ng'ish, choy."


class Transcriber:
    """faster-whisper modeli birinchi chaqiruvda yuklanadi va keyin qayta ishlatiladi."""

    def __init__(self, model: str = "large-v3-turbo", device: str = "cpu", compute_type: str = "int8",
                 language: str | None = None):
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel  # og'ir import

                log.info("Whisper modeli yuklanmoqda: %s", self.model_name)
                self._model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute_type)
        return self._model

    def warmup(self) -> None:
        self._load()

    def __call__(self, audio: Path) -> tuple[str, list[Word], str]:
        model = self._load()
        segments, info = model.transcribe(
            str(audio), language=self.language, word_timestamps=True, vad_filter=True,
            initial_prompt=UZ_PROMPT if (self.language or "uz") == "uz" else None,
        )
        words: list[Word] = []
        texts: list[str] = []
        for seg in segments:
            texts.append(seg.text.strip())
            for w in seg.words or []:
                if w.word.strip():
                    words.append(Word(w.word.strip(), float(w.start), float(w.end)))
        return " ".join(texts).strip(), words, info.language
