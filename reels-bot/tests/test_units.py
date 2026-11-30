from __future__ import annotations

from types import SimpleNamespace

from conftest import ROOT, fake_words

from bot.align import realign
from bot.db import Store
from bot.llm import build_user_message, estimate_cost
from bot.media import Word
from bot.pipeline import price_for
from bot.plan import EditPlan, Span, TextCue, Timeline, Zoom, heuristic_plan, normalize_plan
from bot.subtitles import Style, build_ass
from bot.templates import command_for, load_template, load_templates, split_frontmatter


def test_reels_montaj_template_loads():
    tpls = load_templates(ROOT / "skills", ["reels-montaj"])
    tpl = tpls["reels_montaj"]
    assert tpl.name == "reels-montaj"
    assert tpl.title == "Reels montaj"
    assert tpl.style["price"] == 50
    assert "Hook" in tpl.instructions and "---" not in tpl.instructions[:5]


def test_command_names_are_telegram_safe():
    assert command_for("reels-montaj") == "reels_montaj"
    assert command_for("Viral-Montaj") == "viral_montaj"
    assert command_for("orange") == "orange"


def test_skill_without_bot_yaml_and_with_references(tmp_path):
    d = tmp_path / "orange"
    (d / "references").mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: orange\ndescription: test\n---\nAsosiy qoida.\n")
    (d / "references" / "ranglar.md").write_text("To'q sariq rang.")
    tpl = load_template(d)
    assert tpl.command == "orange" and tpl.style == {}
    assert "Asosiy qoida." in tpl.instructions and "To'q sariq rang." in tpl.instructions


def test_frontmatter_missing():
    meta, body = split_frontmatter("faqat matn")
    assert meta == {} and body == "faqat matn"


def test_price_per_started_unit():
    tpl = load_templates(ROOT / "skills", ["reels-montaj"])["reels_montaj"]
    assert price_for(tpl, 30) == 50
    assert price_for(tpl, 90) == 50
    assert price_for(tpl, 91) == 100
    assert price_for(tpl, 180) == 100


def test_realign_keeps_times_and_spreads_edits():
    words = [Word("salom", 0.0, 0.4), Word("dustlar", 0.5, 1.0), Word("bugun", 1.2, 1.5)]
    out = realign(words, "Salom do'stlar, bugun")
    assert [w.text for w in out] == ["Salom", "do'stlar,", "bugun"]
    assert out[0].start == 0.0 and out[2].start == 1.2
    assert out[1].start == 0.5 and out[1].end == 1.0
    out = realign(words, "salom aziz do'stlar bugun")
    assert len(out) == 4 and all(b.start >= a.start for a, b in zip(out, out[1:]))
    assert realign(words, "salom") == [Word("salom", 0.0, 0.4)]


def test_normalize_plan_clamps_and_merges():
    plan = EditPlan(
        keep=[Span(start=5, end=9), Span(start=-1, end=2), Span(start=1.9, end=3), Span(start=8, end=20),
              Span(start=12, end=12.1)],
        hook_text="  Hook  ", titles=[TextCue(start=1, end=1.1, text="qisqa"), TextCue(start=2, end=4, text="ok")],
        zooms=[Zoom(start=1, end=2, scale=3.0), Zoom(start=4, end=4.1, scale=1.1)],
        subtitles=True, music=False, notes="n",
    )
    p = normalize_plan(plan, duration=10)
    assert [(s.start, s.end) for s in p.keep] == [(0, 3), (5, 10)]
    assert p.zooms[0].scale == 1.4 and len(p.zooms) == 1
    assert [t.text for t in p.titles] == ["ok"]
    assert p.hook_text == "Hook"


def test_normalize_plan_empty_keep_falls_back_to_whole_video():
    p = normalize_plan(EditPlan(keep=[], hook_text="", titles=[], zooms=[], subtitles=False, music=False,
                                notes=""), 7.5)
    assert [(s.start, s.end) for s in p.keep] == [(0, 7.5)]


def test_timeline_maps_words_and_ranges():
    tl = Timeline([Span(start=1, end=3), Span(start=5, end=6)])
    assert tl.total == 3
    assert tl.to_out(2) == 1 and tl.to_out(5.5) == 2.5 and tl.to_out(4) is None
    assert tl.map_range(2.5, 5.5) == (1.5, 2.5)
    words = tl.map_words([Word("a", 1.2, 1.5), Word("cut", 3.5, 4.0), Word("b", 5.1, 5.3)])
    assert [w.text for w in words] == ["a", "b"]
    assert abs(words[1].start - 2.1) < 1e-9


def test_heuristic_plan_cuts_long_pauses():
    words = fake_words("bir ikki uch to'rt besh", gap_after=1, gap=2.0)
    p = normalize_plan(heuristic_plan(10, words), 10)
    assert len(p.keep) == 2  # pauza kesildi
    assert p.subtitles and p.hook_text.startswith("bir")


def test_ass_highlights_current_word():
    ass = build_ass([Word("o'zbek", 0, 0.5), Word("tili", 0.5, 1)], [(1, 2, "Sarlavha")], (0, 2, "Hook"),
                    Style(accent_color="00FF00"))
    assert "&H0000FF00" in ass
    assert "O'ZBEK" in ass and "SARLAVHA" in ass and "HOOK" in ass
    assert ass.count("Dialogue: 0,") == 2


def test_style_from_template_yaml_ignores_unknown_keys():
    st = Style.from_dict({"accent_color": "#123456", "price": 50, "sub_size": 90}, font="Arial")
    assert st.accent_color == "123456" and st.sub_size == 90 and st.font == "Arial"


def test_store_charge_and_refund(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    assert s.ensure_user(1, "A", welcome_credits=60) is True
    assert s.ensure_user(1, "A", welcome_credits=60) is False
    assert s.balance(1) == 60
    assert s.charge(1, 50, "montaj") and s.balance(1) == 10
    assert not s.charge(1, 50, "montaj") and s.balance(1) == 10
    assert s.add(1, 50, "qaytarildi") == 60
    assert s.stats()["credits_spent"] == 50


def test_cost_estimate_and_prompt():
    usage = SimpleNamespace(input_tokens=10_000, output_tokens=5_000, cache_read_input_tokens=0,
                            cache_creation_input_tokens=0)
    assert abs(estimate_cost("claude-opus-5-5", usage) - 0.14) < 1e-9
    assert abs(estimate_cost("claude-sonnet-5-5", usage) - 0.07) < 1e-9
    msg = build_user_message(10, 2, fake_words("bir ikki", gap_after=0), "bir ikki")
    assert "0.30-0.66 bir" in msg and "Pauses of 0.4 s or more: 0.66-" in msg
