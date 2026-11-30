"""Foydalanuvchi tuzatgan matnni Whisper so'zlarining vaqtlariga moslash.

O'zgarmagan so'zlar o'z vaqtini saqlaydi; almashtirilgan yoki qo'shilgan so'zlar
o'sha joydagi eski so'zlar vaqtiga teng taqsimlanadi.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .media import Word

_PUNCT = re.compile(r"[^\w'ʻʼ‘’`-]+", re.UNICODE)


def _norm(token: str) -> str:
    t = token.lower().replace("ʻ", "'").replace("‘", "'").replace("’", "'").replace("ʼ", "'").replace("`", "'")
    return _PUNCT.sub("", t)


def _spread(tokens: list[str], start: float, end: float) -> list[Word]:
    if not tokens:
        return []
    if end - start < 0.05 * len(tokens):
        end = start + 0.05 * len(tokens)
    step = (end - start) / len(tokens)
    return [Word(t, start + i * step, start + (i + 1) * step) for i, t in enumerate(tokens)]


def realign(original: list[Word], new_text: str) -> list[Word]:
    new_tokens = new_text.split()
    if not original:
        return []
    if not new_tokens:
        return []
    a = [_norm(w.text) for w in original]
    b = [_norm(t) for t in new_tokens]
    out: list[Word] = []
    for op, i1, i2, j1, j2 in SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                w = original[i1 + k]
                out.append(Word(new_tokens[j1 + k], w.start, w.end))
        elif op in ("replace", "insert"):
            if i2 > i1:
                start, end = original[i1].start, original[i2 - 1].end
            else:
                start = out[-1].end if out else (original[i1].start if i1 < len(original) else original[-1].end)
                end = original[i1].start if i1 < len(original) else start + 0.3 * (j2 - j1)
            out.extend(_spread(new_tokens[j1:j2], start, max(end, start)))
        # "delete": foydalanuvchi o'chirgan so'zlar tashlanadi
    # vaqtlar o'smaydigan bo'lib qolmasligi uchun
    for i in range(1, len(out)):
        if out[i].start < out[i - 1].start:
            out[i].start = out[i - 1].start
        if out[i].end < out[i].start:
            out[i].end = out[i].start + 0.05
    return out
