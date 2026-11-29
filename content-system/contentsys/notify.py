"""Tungi ish natijasini Telegramga yuborish (ixtiyoriy)."""

from __future__ import annotations

from pathlib import Path

import requests

TG = "https://api.telegram.org"
MAX_VIDEO_BYTES = 49 * 1024 * 1024  # Bot API chegarasi ~50 MB


def telegram(token: str | None, chat_id: str | None, text: str, video: Path | None = None) -> bool:
    if not token or not chat_id:
        return False
    if video and video.exists() and video.stat().st_size <= MAX_VIDEO_BYTES:
        with video.open("rb") as fh:
            r = requests.post(f"{TG}/bot{token}/sendVideo",
                              data={"chat_id": chat_id, "caption": text[:1024], "supports_streaming": "true"},
                              files={"video": (video.name, fh, "video/mp4")}, timeout=300)
    else:
        r = requests.post(f"{TG}/bot{token}/sendMessage",
                          data={"chat_id": chat_id, "text": text[:4096]}, timeout=60)
    return r.ok
