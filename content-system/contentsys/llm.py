"""Claude bilan ishlash: tahlil ("разбор") va ssenariy yozish."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, TypeVar

import anthropic
from pydantic import BaseModel

from .models import HitAnalysis, Script

T = TypeVar("T", bound=BaseModel)

# Xavfsizlik klassifikatori so'rovni rad etsa, server o'zi zaxira modelda qayta urinadi.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    pass


ANALYST_SYSTEM = """You are a short-form video strategist who reverse-engineers viral Instagram Reels.
You receive the transcript and evenly spaced frames of one reel that strongly outperformed its
author's usual results. Explain precisely WHY it worked: the hook in the first 1-3 seconds, the
beat-by-beat structure, retention devices, format and the call to action. Extract a reusable,
topic-agnostic template. Be concrete; quote the hook verbatim. Write all fields in {language_name}."""

WRITER_SYSTEM = """You write original scripts for vertical short videos (Instagram Reels) for one creator.

Creator profile:
{persona}

Niche: {niche}
Language: write every spoken and on-screen field in {language_name}. Natural spoken style,
short sentences, no filler, no emojis in spoken text.

Rules:
- Use the provided analyses of proven hits only for STRUCTURE, hook mechanics and pacing.
  Never copy their wording, claims, stories or numbers - the script must be fully original
  and about the given topic, told from the creator's own perspective.
- Do not invent statistics, prices, results or personal facts about the creator. If a concrete
  number would help, phrase it so it is clearly an example.
- First sentence (hook) must create curiosity or tension within 2 seconds of speech.
- Target {target_seconds} seconds of speech (about {target_words} words in total across hook,
  beats and cta). 4-7 beats.
- on_screen_hook: 2-6 words, punchy. on_screen_text per beat: 0-5 words.
- cta: {cta_instruction}
- 3-8 relevant hashtags."""

LANGUAGE_NAMES = {
    "uz": "Uzbek (Latin script)",
    "ru": "Russian",
    "en": "English",
}


class Claude:
    def __init__(self, model: str = "claude-opus-5-5", effort: str = "high",
                 client: anthropic.Anthropic | None = None):
        self.model = model
        self.effort = effort
        self.client = client or anthropic.Anthropic()

    def structured(self, system: str, content: list[dict[str, Any]] | str, schema: type[T],
                   max_tokens: int = 16000) -> T:
        resp = self.client.beta.messages.parse(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_format=schema,
            output_config={"effort": self.effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            raise LLMError(f"Claude so'rovni rad etdi: {getattr(details, 'explanation', '')}")
        if resp.stop_reason == "max_tokens":
            raise LLMError("Javob max_tokens chegarasida kesildi")
        if resp.parsed_output is None:
            raise LLMError("Tuzilmali javob olinmadi")
        return resp.parsed_output

    # --- tahlil -------------------------------------------------------------
    def analyze_reel(self, transcript: str, frames: list[Path], meta: dict[str, Any],
                     language: str) -> HitAnalysis:
        content: list[dict[str, Any]] = []
        for f in frames:
            content.append({
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg",
                           "data": base64.b64encode(f.read_bytes()).decode()},
            })
        content.append({
            "type": "text",
            "text": (
                f"Author: @{meta.get('author')}\n"
                f"Performance: {meta.get('outlier_ratio')}x the author's median engagement "
                f"({meta.get('likes')} likes, {meta.get('comments')} comments)\n"
                f"Caption: {meta.get('caption') or '-'}\n\n"
                f"Frames above are evenly spaced through the video.\n\n"
                f"<transcript>\n{transcript or '(no speech detected)'}\n</transcript>"
            ),
        })
        system = ANALYST_SYSTEM.format(language_name=LANGUAGE_NAMES.get(language, language))
        return self.structured(system, content, HitAnalysis)

    # --- ssenariy -----------------------------------------------------------
    def write_script(self, topic: str | None, analyses: list[dict[str, Any]], *, persona: str,
                     niche: str, language: str, target_seconds: int, cta_instruction: str,
                     recent_topics: list[str]) -> Script:
        words_per_second = 2.3
        system = WRITER_SYSTEM.format(
            persona=persona.strip(),
            niche=niche,
            language_name=LANGUAGE_NAMES.get(language, language),
            target_seconds=target_seconds,
            target_words=int(target_seconds * words_per_second),
            cta_instruction=cta_instruction,
        )
        if topic:
            task = f"Topic chosen by the creator: {topic}\nSet `topic` to this topic."
        else:
            task = (
                "No topic was queued. Pick ONE fresh topic in the niche that fits the patterns "
                "of the hits below and differs from the recent topics."
            )
        refs = json.dumps(analyses, ensure_ascii=False, indent=1)
        recent = "\n".join(f"- {t}" for t in recent_topics) or "- (none)"
        user = (
            f"{task}\n\nRecent topics (do not repeat):\n{recent}\n\n"
            f"<hit_analyses>\n{refs}\n</hit_analyses>\n\n"
            "Fill reference_reel_ids with the reel_id values of the analyses you drew on."
        )
        return self.structured(system, user, Script)
