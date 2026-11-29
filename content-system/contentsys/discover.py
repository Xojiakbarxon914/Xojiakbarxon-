"""1-bosqich: raqobatchilarning so'nggi roliklarini ko'rish va "outlier"larni topish.

Outlier = muallifning o'zi uchun odatdagidan bir necha barobar ko'p
reaksiya yig'gan rolik (videodagi "в разы больше" ustuni).
Boshqa akkauntlar uchun API ko'rishlar sonini bermaydi, shuning uchun
reaksiya = like + comment_weight * comment.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import Any


def engagement(media: dict[str, Any], comment_weight: float = 3.0) -> float:
    return float(media.get("like_count") or 0) + comment_weight * float(media.get("comments_count") or 0)


def is_reel(media: dict[str, Any]) -> bool:
    product = media.get("media_product_type")
    if product:
        return product == "REELS"
    return media.get("media_type") == "VIDEO"


def score_outliers(media: list[dict[str, Any]], comment_weight: float = 3.0,
                   max_age_days: int | None = None, now: datetime | None = None) -> list[dict[str, Any]]:
    """Har bir rolikka muallif medianasiga nisbatan koeffitsient beradi.

    Mediana muallifning barcha so'nggi postlari bo'yicha hisoblanadi (rolik bo'lmaganlari ham),
    natijada faqat Reels qaytariladi, koeffitsient bo'yicha kamayish tartibida.
    """
    now = now or datetime.now(timezone.utc)
    by_author: dict[str, list[dict[str, Any]]] = {}
    for m in media:
        by_author.setdefault(m["author"], []).append(m)

    out: list[dict[str, Any]] = []
    for author, items in by_author.items():
        values = [engagement(m, comment_weight) for m in items]
        median = statistics.median(values) if values else 0.0
        for m, eng in zip(items, values):
            if not is_reel(m):
                continue
            posted = _parse_ts(m.get("timestamp"))
            if max_age_days and posted and now - posted > timedelta(days=max_age_days):
                continue
            out.append({
                "id": m["id"],
                "author": author,
                "permalink": m.get("permalink", ""),
                "caption": m.get("caption"),
                "likes": int(m.get("like_count") or 0),
                "comments": int(m.get("comments_count") or 0),
                "engagement": eng,
                "author_median": median,
                "outlier_ratio": round(eng / median, 2) if median > 0 else 0.0,
                "posted_at": m.get("timestamp"),
            })
    out.sort(key=lambda r: r["outlier_ratio"], reverse=True)
    return out


def _parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    # Graph API formati: 2026-11-20T18:04:11+0000
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return datetime.strptime(ts, fmt)
        except ValueError:
            continue
    return None
