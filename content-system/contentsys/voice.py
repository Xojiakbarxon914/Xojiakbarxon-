"""4-bosqich: ssenariyni sizning ovozingizda o'qish (ElevenLabs, klonlangan ovoz).

ElevenLabs har bir harf vaqtini qaytaradi - undan so'zlar vaqti chiqariladi va
subtitrlar shu vaqtga moslanadi. Agar vaqt kelmasa, ovoz faylidan whisper bilan olinadi.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import requests

from .media import Word

API = "https://api.elevenlabs.io/v1/text-to-speech"


class VoiceError(RuntimeError):
    pass


def synthesize(text: str, out_path: Path, *, api_key: str | None, voice_id: str | None,
               model_id: str = "eleven_v3", language_code: str | None = None,
               voice_settings: dict[str, Any] | None = None,
               session: requests.Session | None = None) -> list[Word]:
    if not api_key or not voice_id:
        raise VoiceError("ELEVENLABS_API_KEY va ELEVENLABS_VOICE_ID o'rnatilmagan")
    body: dict[str, Any] = {"text": text, "model_id": model_id}
    if language_code:
        body["language_code"] = language_code
    if voice_settings:
        body["voice_settings"] = voice_settings
    http = session or requests.Session()
    resp = http.post(
        f"{API}/{voice_id}/with-timestamps",
        params={"output_format": "mp3_44100_128"},
        headers={"xi-api-key": api_key, "Content-Type": "application/json"},
        json=body,
        timeout=300,
    )
    if resp.status_code >= 400:
        raise VoiceError(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(base64.b64decode(data["audio_base64"]))
    alignment = data.get("alignment") or data.get("normalized_alignment")
    return words_from_alignment(alignment) if alignment else []


def words_from_alignment(alignment: dict[str, list]) -> list[Word]:
    """Harflar vaqtidan so'zlar vaqtini yig'adi (bo'sh joy bo'yicha ajratadi)."""
    chars = alignment.get("characters", [])
    starts = alignment.get("character_start_times_seconds", [])
    ends = alignment.get("character_end_times_seconds", [])
    words: list[Word] = []
    buf, w_start, w_end = "", 0.0, 0.0
    for ch, s, e in zip(chars, starts, ends):
        if ch.isspace():
            if buf:
                words.append(Word(buf, w_start, w_end))
                buf = ""
            continue
        if not buf:
            w_start = float(s)
        buf += ch
        w_end = float(e)
    if buf:
        words.append(Word(buf, w_start, w_end))
    return words
