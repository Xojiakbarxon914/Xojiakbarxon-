from datetime import datetime, timezone
from types import SimpleNamespace

from contentsys.discover import score_outliers
from contentsys.llm import FALLBACK_BETA, Claude
from contentsys.media import Word
from contentsys.models import HitAnalysis
from contentsys.subtitles import _ts, build_ass, chunk_words, segment_starts
from contentsys.voice import words_from_alignment


def _m(i, author, likes, comments=0, kind="REELS", ts="2026-11-20T10:00:00+0000"):
    return {"id": str(i), "author": author, "like_count": likes, "comments_count": comments,
            "media_product_type": kind, "media_type": "VIDEO", "permalink": f"https://x/{i}", "timestamp": ts}


def test_score_outliers_ratio_and_filters():
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    media = [
        _m(1, "a", 100), _m(2, "a", 100), _m(3, "a", 100), _m(4, "a", 1000),
        _m(5, "a", 100, kind="FEED"),                      # rolik emas -> chiqmaydi, lekin medianaga kiradi
        _m(6, "a", 5000, ts="2025-01-01T10:00:00+0000"),   # juda eski
        _m(7, "b", 10, comments=10),                        # 10 + 3*10 = 40
        _m(8, "b", 40),
    ]
    out = score_outliers(media, comment_weight=3.0, max_age_days=60, now=now)
    ids = [r["id"] for r in out]
    assert "5" not in ids and "6" not in ids
    assert out[0]["id"] == "4"
    assert out[0]["outlier_ratio"] == 10.0  # median(100,100,100,1000,100,5000) = 100
    b = {r["id"]: r for r in out if r["author"] == "b"}
    assert b["7"]["engagement"] == 40 and b["7"]["outlier_ratio"] == 1.0


def test_words_from_alignment():
    chars = list("Salom  dunyo!")
    starts = [i * 0.1 for i in range(len(chars))]
    ends = [s + 0.1 for s in starts]
    words = words_from_alignment({"characters": chars, "character_start_times_seconds": starts,
                                  "character_end_times_seconds": ends})
    assert [w.text for w in words] == ["Salom", "dunyo!"]
    assert words[0].start == 0.0 and abs(words[0].end - 0.5) < 1e-9
    assert abs(words[1].start - 0.7) < 1e-9


def test_chunking_breaks_on_punctuation_and_size():
    ws = [Word(t, i * 0.3, i * 0.3 + 0.25) for i, t in enumerate("bir ikki. uch to'rt besh olti".split())]
    chunks = chunk_words(ws, max_words=3, max_seconds=5)
    assert [[w.text for w in c] for c in chunks] == [["bir", "ikki."], ["uch", "to'rt", "besh"], ["olti"]]


def test_segment_starts_maps_by_word_count():
    words = [Word(str(i), float(i), float(i) + 0.5) for i in range(10)]
    assert segment_starts(["a b", "c d e f", "g h i j"], words) == [0.0, 2.0, 6.0]
    assert segment_starts(["a", "b"], []) == [0.0, 0.0]


def test_build_ass_highlights_current_word():
    ws = [Word("salom", 0.0, 0.4), Word("do'stlar", 0.45, 1.0)]
    ass = build_ass(ws, [(2.0, 4.0, "Sarlavha")], (0.0, 2.0, "Hook {x}"))
    assert "PlayResX: 1080" in ass
    assert "SALOM DO'STLAR" not in ass  # har doim bitta so'z rangli
    assert "&H002B6AFF" in ass             # FF6A2B -> BGR
    assert "HOOK (X)" in ass               # { } ASS teglari bilan to'qnashmasligi uchun almashtiriladi
    assert "0:00:02.00,0:00:04.00,Title" in ass
    assert ass.count(",Sub,") == 2
    assert _ts(3725.456) == "1:02:05.46"


def test_claude_structured_sends_fallbacks_and_effort():
    calls = {}
    parsed = HitAnalysis(topic="t", hook_text="h", hook_type="x", hook_why="y", format="f", structure=[],
                         retention_devices=[], emotional_triggers=[], cta="c", why_it_worked="w",
                         reusable_template="r")

    def parse(**kw):
        calls.update(kw)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=parsed)

    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))
    out = Claude(model="claude-opus-5-5", effort="high", client=fake).structured("sys", "hi", HitAnalysis)
    assert out is parsed
    assert calls["model"] == "claude-opus-5-5"
    assert calls["output_format"] is HitAnalysis
    assert calls["output_config"] == {"effort": "high"}
    assert calls["betas"] == [FALLBACK_BETA] and calls["fallbacks"] == "default"
