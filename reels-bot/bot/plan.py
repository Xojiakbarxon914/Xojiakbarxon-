"""Montaj rejasi: Claude (yoki oddiy qoidalar) yozadi, render.py bajaradi.

Barcha vaqtlar MANBA videoning (birlashtirilgan, 1080x1920 ga keltirilgan) vaqt o'qida, soniyalarda.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, Field

from .media import Word

MIN_KEEP = 0.25        # bundan qisqa bo'laklar tashlanadi
MERGE_GAP = 0.05       # orasidagi bo'shliq bundan kichik bo'lsa, bo'laklar qo'shiladi
MAX_ZOOMS = 40
MAX_TITLES = 20


class Span(BaseModel):
    start: float = Field(description="Boshlanish, soniya (manba vaqti)")
    end: float = Field(description="Tugash, soniya (manba vaqti)")


class TextCue(BaseModel):
    start: float = Field(description="Ekranda paydo bo'lish vaqti, soniya (manba vaqti)")
    end: float = Field(description="Yo'qolish vaqti, soniya (manba vaqti)")
    text: str = Field(description="1-5 so'zli qisqa matn")


class Zoom(BaseModel):
    start: float
    end: float
    scale: float = Field(description="Kattalashtirish: 1.05 dan 1.4 gacha")


class EditPlan(BaseModel):
    keep: list[Span] = Field(
        description="Saqlanadigan bo'laklar, vaqt tartibida, bir-birini qoplamaydi. Qolgan hammasi kesiladi."
    )
    hook_text: str = Field(description="Boshida 2-3 soniya katta chiqadigan hook, 2-6 so'z. Kerak bo'lmasa bo'sh.")
    titles: list[TextCue] = Field(description="Yuqorida chiqadigan sarlavhalar (bo'lim nomi, kalit fikr)")
    zooms: list[Zoom] = Field(description="Urg'u joylarida punch-in zoom")
    subtitles: bool = Field(description="So'zma-so'z subtitr yoqilsinmi")
    music: bool = Field(description="Ovoz ostida sokin fon musiqasi qo'yilsinmi")
    notes: str = Field(description="Foydalanuvchiga 1-2 gapda: nima qilindi (masalan, qancha pauza kesildi)")


# ---------------------------------------------------------------------------
# Tekshirish va tuzatish
# ---------------------------------------------------------------------------

def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def normalize_plan(plan: EditPlan, duration: float) -> EditPlan:
    """Claude rejasini xavfsiz holatga keltiradi: chegaralar, tartib, qoplanishlar."""
    spans = sorted(
        (Span(start=_clamp(s.start, 0, duration), end=_clamp(s.end, 0, duration)) for s in plan.keep),
        key=lambda s: s.start,
    )
    merged: list[Span] = []
    for s in spans:
        if s.end - s.start <= 0:
            continue
        if merged and s.start <= merged[-1].end + MERGE_GAP:
            merged[-1].end = max(merged[-1].end, s.end)
        else:
            merged.append(Span(start=s.start, end=s.end))
    merged = [s for s in merged if s.end - s.start >= MIN_KEEP]
    if not merged:
        merged = [Span(start=0.0, end=duration)]

    zooms = []
    for z in sorted(plan.zooms, key=lambda z: z.start)[:MAX_ZOOMS]:
        s, e = _clamp(z.start, 0, duration), _clamp(z.end, 0, duration)
        if e - s >= 0.2:
            zooms.append(Zoom(start=s, end=e, scale=_clamp(z.scale, 1.0, 1.4)))

    titles = []
    for t in sorted(plan.titles, key=lambda t: t.start)[:MAX_TITLES]:
        s, e = _clamp(t.start, 0, duration), _clamp(t.end, 0, duration)
        if e - s >= 0.3 and t.text.strip():
            titles.append(TextCue(start=s, end=e, text=t.text.strip()[:60]))

    return EditPlan(
        keep=merged,
        hook_text=plan.hook_text.strip()[:60],
        titles=titles,
        zooms=zooms,
        subtitles=plan.subtitles,
        music=plan.music,
        notes=plan.notes.strip()[:500],
    )


# ---------------------------------------------------------------------------
# Manba vaqti -> tayyor video vaqti
# ---------------------------------------------------------------------------

@dataclass
class Timeline:
    keep: list[Span]

    def __post_init__(self) -> None:
        self.offsets: list[float] = []
        acc = 0.0
        for s in self.keep:
            self.offsets.append(acc)
            acc += s.end - s.start
        self.total = acc

    def to_out(self, t: float) -> float | None:
        for s, off in zip(self.keep, self.offsets):
            if s.start <= t <= s.end:
                return off + (t - s.start)
        return None

    def map_range(self, start: float, end: float) -> tuple[float, float] | None:
        """Manba oralig'ining saqlangan qismlari tayyor videoda qayerga tushishi (birlashtirilgan)."""
        pieces = []
        for s, off in zip(self.keep, self.offsets):
            a, b = max(start, s.start), min(end, s.end)
            if b > a:
                pieces.append((off + a - s.start, off + b - s.start))
        if not pieces:
            return None
        return pieces[0][0], pieces[-1][1]

    def map_words(self, words: list[Word]) -> list[Word]:
        out = []
        for w in words:
            for s, off in zip(self.keep, self.offsets):
                mid = (w.start + w.end) / 2
                if s.start <= mid <= s.end:
                    a = max(w.start, s.start)
                    b = min(w.end, s.end)
                    out.append(Word(w.text, off + a - s.start, off + max(b, a + 0.05) - s.start))
                    break
        return out


# ---------------------------------------------------------------------------
# Claude bo'lmasa: oddiy qoidalar bilan reja
# ---------------------------------------------------------------------------

def heuristic_plan(duration: float, words: list[Word], *, max_pause: float = 0.45, pad: float = 0.12,
                   zoom_every: float = 5.0) -> EditPlan:
    """Pauzalarni kesadi, birinchi so'zlardan hook, har ~5 soniyada zoom."""
    if words:
        keep: list[Span] = []
        for w in words:
            s, e = max(0.0, w.start - pad), min(duration, w.end + pad)
            if keep and s - keep[-1].end <= max_pause:
                keep[-1].end = max(keep[-1].end, e)
            else:
                keep.append(Span(start=s, end=e))
    else:
        keep = [Span(start=0.0, end=duration)]

    hook_words = []
    for w in words[:6]:
        hook_words.append(w.text)
        if w.text[-1:] in ".!?":
            break
    zooms = []
    t = 2.5
    big = True
    while t + 1.5 < duration:
        zooms.append(Zoom(start=t, end=t + 1.6, scale=1.15 if big else 1.08))
        big = not big
        t += zoom_every
    return EditPlan(
        keep=keep,
        hook_text=" ".join(hook_words)[:60],
        titles=[],
        zooms=zooms,
        subtitles=bool(words),
        music=True,
        notes="Pauzalar kesildi, subtitr va zoom qo'shildi.",
    )
