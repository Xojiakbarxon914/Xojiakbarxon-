"""Shablonlar = skill'lar.

Har bir shablon `skills/<nom>/` papkasi:
  SKILL.md   - Claude uchun montaj qoidalari (Claude Code skill formatida, frontmatter bilan)
  *.md, references/*.md - qo'shimcha qoidalar (bo'lsa, ular ham Claude'ga beriladi)
  bot.yaml   - ixtiyoriy: subtitr ranglari, shrift o'lchami, musiqa balandligi va h.k.

Telegram buyrug'i papka nomidan olinadi: `reels-montaj` -> /reels_montaj
(Telegram buyruqlarida chiziqcha ishlatib bo'lmaydi).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

MAX_INSTRUCTION_CHARS = 60_000
_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


@dataclass
class Template:
    name: str
    command: str
    title: str
    description: str
    instructions: str
    style: dict[str, Any] = field(default_factory=dict)
    placeholder: bool = False
    path: Path | None = None


def command_for(name: str) -> str:
    cmd = re.sub(r"[^a-z0-9_]", "_", name.lower())
    return cmd[:32] or "shablon"


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    m = _FRONTMATTER.match(text)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), text[m.end():]


def _extra_docs(folder: Path) -> list[tuple[str, str]]:
    docs = []
    for p in sorted(folder.glob("*.md")) + sorted(folder.glob("references/**/*.md")):
        if p.name.upper() == "SKILL.MD":
            continue
        docs.append((str(p.relative_to(folder)), p.read_text(encoding="utf-8", errors="replace")))
    return docs


def load_template(folder: Path) -> Template:
    skill_md = folder / "SKILL.md"
    meta, body = split_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
    name = str(meta.get("name") or folder.name)
    parts = [body.strip()]
    for rel, text in _extra_docs(folder):
        parts.append(f"\n\n<file path=\"{rel}\">\n{split_frontmatter(text)[1].strip()}\n</file>")
    instructions = "".join(parts)
    if len(instructions) > MAX_INSTRUCTION_CHARS:
        instructions = instructions[:MAX_INSTRUCTION_CHARS] + "\n\n[...qisqartirildi]"

    style: dict[str, Any] = {}
    bot_yaml = folder / "bot.yaml"
    if bot_yaml.exists():
        style = yaml.safe_load(bot_yaml.read_text(encoding="utf-8")) or {}
    title = str(style.pop("title", "") or meta.get("title") or name.replace("-", " ").capitalize())
    return Template(
        name=name,
        command=command_for(folder.name),
        title=title,
        description=str(meta.get("description") or ""),
        instructions=instructions,
        style=style,
        placeholder=bool(meta.get("placeholder", False)),
        path=folder,
    )


def load_templates(skills_dir: Path, enabled: tuple[str, ...] | list[str]) -> dict[str, Template]:
    """Faol shablonlar: buyruq nomi -> Template. Ro'yxatdagi tartib saqlanadi."""
    result: dict[str, Template] = {}
    for name in enabled:
        folder = skills_dir / name
        if not (folder / "SKILL.md").exists():
            raise FileNotFoundError(f"Shablon topilmadi: {folder / 'SKILL.md'}")
        tpl = load_template(folder)
        result[tpl.command] = tpl
    if not result:
        raise ValueError("Hech bo'lmaganda bitta shablon yoqilgan bo'lishi kerak (ENABLED_TEMPLATES)")
    return result
