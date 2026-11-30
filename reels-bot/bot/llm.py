"""Claude: shablon skill'i bo'yicha montaj rejasini yozadi (strukturali javob)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import anthropic

from .media import Word
from .plan import EditPlan
from .templates import Template

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Server tomonidagi refusal fallback shu modellarda ishlaydi.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2"}

# 1M token uchun $: kirish, chiqish, keshdan o'qish. Keshga yozish = kirish x 1.25.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
}

SYSTEM = """You are the editor behind a Telegram bot that edits short vertical videos (Reels, TikTok, Shorts).
A creator recorded themselves talking and uploaded the clips. The bot has already joined the clips in order,
converted them to 1080x1920, transcribed the speech, and the creator confirmed the transcript.
Your job: write the edit plan that the bot's FFmpeg renderer will execute, following the editing template
(a "skill") the creator chose. The template is given below inside <template_skill>.

The renderer can ONLY do the following, so translate the template's rules into these controls and ignore
any template instructions about tools, files, commands, apps or effects it cannot do:
- keep: ranges of the source to keep, joined in order; everything else is cut.
- hook_text: big on-screen hook in the center for the first ~2.4 seconds of the final video.
- titles: short text cards at the top of the frame, timed to the source.
- zooms: punch-in zooms (scale 1.05-1.4) on source ranges, for emphasis and pacing.
- subtitles: word-by-word captions generated from the confirmed transcript (style fixed by the template).
- music: quiet background music ducked under the voice.
- notes: 1-2 sentences to the creator about what you did.
The bot only edits the video: it does not write post captions, descriptions or hashtags.

Rules:
- All times are seconds on the SOURCE timeline, taken from the word timings. Never cut inside a word:
  start a kept range ~0.08 s before its first word and end it ~0.12 s after its last word.
- Cut silences longer than ~0.4 s, false starts, stumbles, filler and repeated takes. When the creator
  repeats a sentence, keep the last complete take. Keep the meaning and order of what they say.
- The first kept second must be a strong line: if the best hook is a later sentence and the template
  allows it, you may start with it, but never invent words that were not said.
- Zooms and titles must fall inside kept ranges. Do not overload: a zoom every 3-8 s, titles only where useful.
- Write hook_text, titles and notes in the language of the transcript. For Uzbek use the Latin
  script with o' and g' as the creator wrote them. Do not invent facts, numbers or claims.
"""


@dataclass
class PlanResult:
    plan: EditPlan
    model: str
    usd: float
    input_tokens: int
    output_tokens: int


class ClaudeError(RuntimeError):
    pass


def estimate_cost(model: str, usage) -> float:
    inp, out, cached = PRICES.get(model, PRICES["claude-opus-5-5"])
    read = getattr(usage, "cache_read_input_tokens", 0) or 0
    write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    return (usage.input_tokens * inp + write * inp * 1.25 + read * cached + usage.output_tokens * out) / 1e6


def _pauses(words: list[Word], min_gap: float = 0.4) -> list[str]:
    out = []
    for a, b in zip(words, words[1:]):
        if b.start - a.end >= min_gap:
            out.append(f"{a.end:.2f}-{b.start:.2f}")
    return out


def build_user_message(duration: float, clips: int, words: list[Word], text: str) -> str:
    word_lines = "\n".join(f"{w.start:.2f}-{w.end:.2f} {w.text}" for w in words) or "(no speech)"
    pauses = ", ".join(_pauses(words)) or "none"
    return (
        f"Source video: {duration:.2f} s, joined from {clips} clip(s), 1080x1920.\n\n"
        f"<confirmed_transcript>\n{text or '(no speech)'}\n</confirmed_transcript>\n\n"
        f"<word_timings format=\"start-end word\">\n{word_lines}\n</word_timings>\n\n"
        f"Pauses of 0.4 s or more: {pauses}\n\n"
        "Write the edit plan."
    )


class ClaudePlanner:
    def __init__(self, model: str = "claude-opus-5-5", effort: str = "medium",
                 client: anthropic.AsyncAnthropic | None = None):
        self.model = model
        self.effort = effort
        self.client = client or anthropic.AsyncAnthropic()

    async def plan(self, template: Template, duration: float, clips: int, words: list[Word],
                   text: str) -> PlanResult:
        system = [{
            "type": "text",
            "text": f"{SYSTEM}\n<template_skill name=\"{template.name}\">\n{template.instructions}\n</template_skill>",
            "cache_control": {"type": "ephemeral"},
        }]
        kwargs = {}
        if self.model in FALLBACK_MODELS:
            kwargs = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        try:
            resp = await self.client.beta.messages.parse(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": build_user_message(duration, clips, words, text)}],
                output_format=EditPlan,
                output_config={"effort": self.effort},
                **kwargs,
            )
        except anthropic.APIStatusError as e:
            raise ClaudeError(f"Claude API xatosi {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ClaudeError("Claude API'ga ulanib bo'lmadi") from e
        if resp.stop_reason == "refusal":
            raise ClaudeError("Claude so'rovni rad etdi")
        if resp.stop_reason == "max_tokens" or resp.parsed_output is None:
            raise ClaudeError("Claude to'liq reja qaytarmadi")
        usd = estimate_cost(resp.model, resp.usage)
        log.info("Claude reja: model=%s in=%s out=%s ~$%.4f", resp.model, resp.usage.input_tokens,
                 resp.usage.output_tokens, usd)
        return PlanResult(resp.parsed_output, resp.model, usd, resp.usage.input_tokens, resp.usage.output_tokens)
