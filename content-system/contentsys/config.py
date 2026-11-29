"""config.yaml + muhit o'zgaruvchilari (sirlar) ni yuklash."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Secrets:
    ig_user_id: str | None
    ig_access_token: str | None
    elevenlabs_api_key: str | None
    elevenlabs_voice_id: str | None
    telegram_bot_token: str | None
    telegram_chat_id: str | None

    @classmethod
    def from_env(cls) -> "Secrets":
        g = lambda k: os.environ.get(k) or None  # noqa: E731
        return cls(
            ig_user_id=g("IG_USER_ID"),
            ig_access_token=g("IG_ACCESS_TOKEN"),
            elevenlabs_api_key=g("ELEVENLABS_API_KEY"),
            elevenlabs_voice_id=g("ELEVENLABS_VOICE_ID"),
            telegram_bot_token=g("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=g("TELEGRAM_CHAT_ID"),
        )


@dataclass
class Config:
    raw: dict[str, Any]
    root: Path
    secrets: Secrets = field(default_factory=Secrets.from_env)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def path(self, dotted: str, default: str) -> Path:
        p = Path(self.get(dotted, default))
        return p if p.is_absolute() else self.root / p

    @property
    def data_dir(self) -> Path:
        d = self.path("paths.data_dir", "data")
        d.mkdir(parents=True, exist_ok=True)
        return d


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config(path: str | Path | None = None) -> Config:
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    if not cfg_path.exists():
        cfg_path = ROOT / "config.example.yaml"
    _load_dotenv(cfg_path.parent / ".env")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return Config(raw=raw, root=cfg_path.parent, secrets=Secrets.from_env())
