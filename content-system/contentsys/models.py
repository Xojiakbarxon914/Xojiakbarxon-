"""Claude qaytaradigan tuzilmali (structured) javoblar sxemalari."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Beat(_Strict):
    section: str = Field(description="Bo'lim nomi: hook, problem, demo, payoff, cta ...")
    purpose: str = Field(description="Bu bo'lim tomoshabinni nima uchun ushlab turadi")
    approx_seconds: float


class HitAnalysis(_Strict):
    """Raqobatchining viral roligi tahlili ("разбор")."""

    topic: str
    hook_text: str = Field(description="Birinchi 1-3 soniyada aytilgan/ko'rsatilgan gap")
    hook_type: str = Field(description="Masalan: shocking claim, curiosity gap, result-first, contrarian")
    hook_why: str
    format: str = Field(description="Masalan: talking head, screen recording, avatar animation, b-roll + voiceover")
    structure: list[Beat]
    retention_devices: list[str]
    emotional_triggers: list[str]
    cta: str
    why_it_worked: str
    reusable_template: str = Field(
        description="Mavzuga bog'liq bo'lmagan, qayta ishlatsa bo'ladigan ssenariy qolipi"
    )


class ScriptBeat(_Strict):
    text: str = Field(description="Ovoz bilan o'qiladigan matn")
    on_screen_text: str = Field(description="Ekranning tepasidagi qisqa sarlavha (0-5 so'z)")
    visual_hint: str = Field(description="Bu qismda ekranda nima ko'rinishi kerak")


class Script(_Strict):
    topic: str
    title: str
    hook: str = Field(description="Birinchi gap - ovoz bilan o'qiladi")
    on_screen_hook: str = Field(description="Hook paytida katta yozuv, 2-6 so'z")
    beats: list[ScriptBeat]
    cta: str = Field(description="Yakuniy chaqiriq - ovoz bilan o'qiladi")
    caption: str = Field(description="Instagram post matni")
    hashtags: list[str]
    estimated_seconds: int
    reference_reel_ids: list[str] = Field(description="Ilhom olingan tahlillar ID lari")

    def narration_segments(self) -> list[str]:
        """Ovoz bilan o'qiladigan qismlar tartibda: hook, beats..., cta."""
        return [self.hook, *[b.text for b in self.beats], self.cta]

    def narration(self) -> str:
        return " ".join(s.strip() for s in self.narration_segments() if s.strip())

    def full_caption(self) -> str:
        tags = " ".join(t if t.startswith("#") else f"#{t}" for t in self.hashtags)
        return f"{self.caption.strip()}\n\n{tags}".strip()
