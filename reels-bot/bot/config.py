"""Sozlamalar: .env fayli va muhit o'zgaruvchilaridan o'qiladi."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

# Telegram cheklovlari (bayt). Rasmiy bulutli Bot API: yuklab olish 20 MB, yuborish 50 MB.
# O'zingizning Local Bot API serveringiz bilan ikkalasi ham 2000 MB.
CLOUD_DOWNLOAD_LIMIT = 20 * 1024 * 1024
CLOUD_UPLOAD_LIMIT = 50 * 1024 * 1024
LOCAL_LIMIT = 2000 * 1024 * 1024


def _ids(value: str | None) -> frozenset[int]:
    if not value:
        return frozenset()
    return frozenset(int(x) for x in value.replace(" ", "").split(",") if x)


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "ha", "on"}


def _path(value: str | None, default: str) -> Path:
    p = Path(value or default)
    return p if p.is_absolute() else ROOT / p


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    telegram_api_url: str | None = None  # Local Bot API server, masalan http://telegram-bot-api:8081

    use_claude: bool = True
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"

    whisper_model: str = "large-v3-turbo"
    whisper_language: str | None = None  # None - avtomatik aniqlash; o'zbekcha uchun "uz"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"

    max_video_seconds: int = 180
    max_parallel_jobs: int = 1
    allowed_user_ids: frozenset[int] = frozenset()
    admin_ids: frozenset[int] = frozenset()
    enabled_templates: tuple[str, ...] = ("reels-montaj",)

    welcome_credits: int = 0
    payment_info: str = ""
    db_path: Path = ROOT / "data" / "bot.sqlite3"

    skills_dir: Path = ROOT / "skills"
    music_dir: Path = ROOT / "assets" / "music"
    work_dir: Path = ROOT / "data" / "jobs"
    font_name: str = "DejaVu Sans"
    fonts_dir: Path | None = None
    keep_files: bool = False

    @property
    def is_local_api(self) -> bool:
        return bool(self.telegram_api_url)

    @property
    def download_limit(self) -> int:
        return LOCAL_LIMIT if self.is_local_api else CLOUD_DOWNLOAD_LIMIT

    @property
    def upload_limit(self) -> int:
        return LOCAL_LIMIT if self.is_local_api else CLOUD_UPLOAD_LIMIT

    def is_allowed(self, user_id: int) -> bool:
        return not self.allowed_user_ids or user_id in self.allowed_user_ids or user_id in self.admin_ids

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "Settings":
        load_dotenv(env_file or ROOT / ".env")
        g = os.environ.get
        token = g("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            raise SystemExit("TELEGRAM_BOT_TOKEN topilmadi: .env fayliga yozing (namuna: .env.example)")
        has_key = bool(g("ANTHROPIC_API_KEY") or g("ANTHROPIC_AUTH_TOKEN"))
        fonts_dir = g("FONTS_DIR")
        return cls(
            telegram_token=token,
            telegram_api_url=(g("TELEGRAM_API_URL") or "").strip() or None,
            use_claude=has_key and _bool(g("USE_CLAUDE"), True),
            claude_model=g("CLAUDE_MODEL", "claude-opus-5-5"),
            claude_effort=g("CLAUDE_EFFORT", "medium"),
            whisper_model=g("WHISPER_MODEL", "large-v3-turbo"),
            whisper_language=(g("WHISPER_LANGUAGE") or "").strip() or None,
            whisper_device=g("WHISPER_DEVICE", "cpu"),
            whisper_compute_type=g("WHISPER_COMPUTE_TYPE", "int8"),
            max_video_seconds=int(g("MAX_VIDEO_SECONDS", "180")),
            max_parallel_jobs=max(1, int(g("MAX_PARALLEL_JOBS", "1"))),
            allowed_user_ids=_ids(g("ALLOWED_USER_IDS")),
            admin_ids=_ids(g("ADMIN_IDS")),
            enabled_templates=tuple(
                t.strip() for t in g("ENABLED_TEMPLATES", "reels-montaj").split(",") if t.strip()
            ),
            welcome_credits=int(g("WELCOME_CREDITS", "0")),
            payment_info=g("PAYMENT_INFO", ""),
            db_path=_path(g("DB_PATH"), "data/bot.sqlite3"),
            skills_dir=_path(g("SKILLS_DIR"), "skills"),
            music_dir=_path(g("MUSIC_DIR"), "assets/music"),
            work_dir=_path(g("WORK_DIR"), "data/jobs"),
            font_name=g("FONT_NAME", "DejaVu Sans"),
            fonts_dir=_path(fonts_dir, fonts_dir) if fonts_dir else None,
            keep_files=_bool(g("KEEP_FILES"), False),
        )
