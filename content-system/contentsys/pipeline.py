"""Tungi smena: barcha bosqichlarni ketma-ket bajaradi va hisobot yozadi.

  1. Ko'rish      - raqobatchilarning so'nggi roliklari (Instagram Graph API)
  2. Tanlash      - muallif medianasidan bir necha barobar ko'p yig'gan "outlier"lar
  3. Tahlil       - yuklab olish, nutq -> matn, kadrlar, Claude "разбор" -> tahlillar bazasi
  4. Ssenariy     - topics.txt dagi navbatdagi mavzu (yoki Claude tanlaydi) + eng yaxshi tahlillar
  5. Ovoz+montaj  - ElevenLabs (sizning ovozingiz), subtitrlar, fon kliplari -> MP4
  6. Joylash      - Instagram Reels (auto_publish: true bo'lsa), aks holda ko'rib chiqishga
"""

from __future__ import annotations

import json
import logging
import shutil
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config
from .db import DB
from .discover import score_outliers
from .instagram import InstagramClient
from .llm import Claude
from .media import download, keyframes, transcribe
from .models import Script
from .notify import telegram
from .render import RenderSettings, render
from .subtitles import Style
from .voice import synthesize

log = logging.getLogger("contentsys")


class Step:
    """Hisobotdagi bitta katakcha (videodagi ✓ ro'yxati kabi)."""

    def __init__(self, report: dict[str, Any], key: str, label: str, fatal: bool = True):
        self.report, self.key, self.label, self.fatal = report, key, label, fatal

    def __enter__(self) -> dict[str, Any]:
        log.info("▶ %s", self.label)
        self.entry = {"label": self.label, "ok": False}
        self.report["steps"][self.key] = self.entry
        return self.entry

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is None:
            self.entry["ok"] = True
            log.info("✓ %s", self.label)
            return False
        self.entry["error"] = f"{exc_type.__name__}: {exc}"
        log.error("✗ %s: %s\n%s", self.label, exc, "".join(traceback.format_tb(tb)))
        return not self.fatal  # fatal bo'lmasa keyingi bosqichlar davom etadi


class NightShift:
    def __init__(self, cfg: Config, db: DB | None = None, claude: Claude | None = None,
                 instagram: InstagramClient | None = None):
        self.cfg = cfg
        self.db = db or DB(cfg.data_dir / "content.db")
        self.claude = claude or Claude(model=cfg.get("claude.model", "claude-opus-5-5"),
                                       effort=cfg.get("claude.effort", "high"))
        self._ig = instagram
        self.language = cfg.get("language", "uz")

    @property
    def ig(self) -> InstagramClient:
        if self._ig is None:
            s = self.cfg.secrets
            self._ig = InstagramClient(s.ig_user_id or "", s.ig_access_token or "",
                                       self.cfg.get("instagram.api_version", "v21.0"))
        return self._ig

    # --- 1-2: ko'rish va tanlash --------------------------------------------
    def discover(self) -> dict[str, Any]:
        accounts = self.cfg.get("competitors", []) or []
        limit = int(self.cfg.get("discover.posts_per_account", 30))
        media: list[dict[str, Any]] = []
        failed: dict[str, str] = {}
        for username in accounts:
            try:
                media.extend(self.ig.recent_media(username, limit))
            except Exception as e:  # bitta akkaunt xatosi butun tunni to'xtatmasin
                failed[username] = str(e)
                log.warning("@%s o'qilmadi: %s", username, e)
        scored = score_outliers(
            media,
            comment_weight=float(self.cfg.get("discover.comment_weight", 3.0)),
            max_age_days=self.cfg.get("discover.max_age_days", 60),
        )
        new = sum(self.db.upsert_reel(r) for r in scored)
        return {"accounts": len(accounts), "posts_seen": len(media), "reels_scored": len(scored),
                "new_reels": new, "failed_accounts": failed}

    # --- 3: tahlil ----------------------------------------------------------
    def analyze_pending(self) -> dict[str, Any]:
        min_ratio = float(self.cfg.get("discover.min_outlier_ratio", 3.0))
        limit = int(self.cfg.get("discover.max_new_per_night", 5))
        picked = self.db.pending_outliers(min_ratio, limit)
        done, failed = [], {}
        for row in picked:
            try:
                self.analyze_one(dict(row))
                done.append(row["id"])
            except Exception as e:
                failed[row["id"]] = str(e)
                self.db.set_reel_status(row["id"], "failed", str(e)[:500])
        return {"picked": len(picked), "analyzed": done, "failed": failed,
                "database_size": self.db.count("analyses")}

    def analyze_one(self, reel: dict[str, Any]) -> None:
        work = self.cfg.data_dir / "reels" / reel["id"]
        try:
            video = download(reel["permalink"], work)
            transcript, _ = transcribe(video, self.cfg.get("transcribe.model", "small"),
                                       self.cfg.get("transcribe.language"))
            frames = keyframes(video, work / "frames", int(self.cfg.get("analyze.frames", 6)))
            analysis = self.claude.analyze_reel(transcript, frames, reel, self.language)
            self.db.save_analysis(reel["id"], transcript, analysis.model_dump())
            self.db.set_reel_status(reel["id"], "analyzed")
        finally:
            if not self.cfg.get("analyze.keep_media", False):
                shutil.rmtree(work, ignore_errors=True)

    # --- 4: ssenariy --------------------------------------------------------
    def next_topic(self) -> str | None:
        """topics.txt dagi hali ishlatilmagan birinchi mavzu (ishlatilganlari bazada)."""
        path = self.cfg.path("paths.topics", "topics.txt")
        if not path.exists():
            return None
        used = {t.casefold() for t in self.db.all_topics()}
        for line in path.read_text(encoding="utf-8").splitlines():
            topic = line.strip()
            if topic and not topic.startswith("#") and topic.casefold() not in used:
                return topic
        return None

    def write(self, topic: str | None = None) -> tuple[int, Script]:
        refs = self.db.top_analyses(int(self.cfg.get("write.reference_count", 8)))
        script = self.claude.write_script(
            topic,
            refs,
            persona=self.cfg.get("persona", ""),
            niche=self.cfg.get("niche", ""),
            language=self.language,
            target_seconds=int(self.cfg.get("write.target_seconds", 45)),
            cta_instruction=self.cfg.get("write.cta", "invite viewers to follow for more"),
            recent_topics=self.db.recent_topics(),
        )
        script_id = self.db.save_script(topic or script.topic, script.model_dump())
        return script_id, script

    # --- 5: ovoz va montaj ----------------------------------------------------
    def produce(self, script_id: int, script: Script) -> Path:
        out_dir = self.cfg.data_dir / "videos" / f"{datetime.now():%Y-%m-%d}_{script_id}"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "script.json").write_text(script.model_dump_json(indent=2), encoding="utf-8")
        (out_dir / "caption.txt").write_text(script.full_caption(), encoding="utf-8")

        s = self.cfg.secrets
        audio = out_dir / "voice.mp3"
        words = synthesize(
            script.narration(), audio,
            api_key=s.elevenlabs_api_key, voice_id=s.elevenlabs_voice_id,
            model_id=self.cfg.get("voice.model_id", "eleven_v3"),
            language_code=self.cfg.get("voice.language_code"),
            voice_settings=self.cfg.get("voice.settings"),
        )
        if not words:  # vaqt kelmasa - o'z ovozimizdan olamiz
            _, words = transcribe(audio, self.cfg.get("transcribe.model", "small"), self.language)

        r = self.cfg.get("render", {}) or {}
        settings = RenderSettings(**{k: v for k, v in r.items() if k in RenderSettings.__dataclass_fields__})
        style = Style(**{k: v for k, v in (r.get("style") or {}).items() if k in Style.__dataclass_fields__})
        titles = ["", *[b.on_screen_text for b in script.beats], ""]
        return render(
            audio, words, script.narration_segments(), titles, script.on_screen_hook,
            out_dir / "reel.mp4", self.cfg.path("render.backgrounds_dir", "assets/backgrounds"),
            settings, style,
        )

    # --- 6: joylash -----------------------------------------------------------
    def publish(self, script_id: int, script: Script, video: Path) -> str | None:
        if not self.cfg.get("publish.auto_publish", False):
            self.db.save_post(script_id, str(video), "rendered")
            return None
        media_id = self.ig.publish_reel(video, script.full_caption(),
                                        share_to_feed=self.cfg.get("publish.share_to_feed", True))
        self.db.save_post(script_id, str(video), "published", media_id)
        return media_id

    # --- hammasi --------------------------------------------------------------
    def run(self, *, skip_discover: bool = False, topic: str | None = None,
            publish: bool | None = None) -> dict[str, Any]:
        if publish is not None:
            self.cfg.raw.setdefault("publish", {})["auto_publish"] = publish
        run_id = self.db.start_run()
        report: dict[str, Any] = {"run_id": run_id, "started": datetime.now().isoformat(timespec="seconds"),
                                  "steps": {}}
        video: Path | None = None
        script: Script | None = None
        try:
            if not skip_discover:
                with Step(report, "discover", "Raqobatchilar roliklari ko'rildi", fatal=False) as e:
                    e.update(self.discover())
                with Step(report, "analyze", "Namunalar tanlandi va kadrma-kadr tahlil qilindi",
                          fatal=False) as e:
                    e.update(self.analyze_pending())
            with Step(report, "write", "Ssenariy yozildi") as e:
                chosen = topic or self.next_topic()
                e["topic_source"] = "siz tanladingiz" if chosen else "Claude tanladi"
                script_id, script = self.write(chosen)
                e.update({"script_id": script_id, "topic": script.topic, "hook": script.hook})
            with Step(report, "produce", "Ovoz, montaj, subtitrlar") as e:
                video = self.produce(script_id, script)
                e["video"] = str(video)
            with Step(report, "publish", "Joylandi" if self.cfg.get("publish.auto_publish") else
                      "Tayyor - ko'rib chiqib joylang") as e:
                e["ig_media_id"] = self.publish(script_id, script, video)
        except Exception:
            pass  # xato Step ichida hisobotga yozilgan
        finally:
            report["finished"] = datetime.now().isoformat(timespec="seconds")
            self.db.finish_run(run_id, report)
            self._save_report(report)
            telegram(self.cfg.secrets.telegram_bot_token, self.cfg.secrets.telegram_chat_id,
                     format_report(report), video)
        return report

    def _save_report(self, report: dict[str, Any]) -> None:
        d = self.cfg.data_dir / "runs"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{datetime.now():%Y-%m-%d_%H%M}_run{report['run_id']}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def format_report(report: dict[str, Any]) -> str:
    lines = [f"🌙 Tungi smena #{report['run_id']} ({report.get('started', '')})"]
    for entry in report["steps"].values():
        mark = "✅" if entry.get("ok") else "❌"
        extra = ""
        if "posts_seen" in entry:
            extra = f" - {entry['posts_seen']} ta post, {entry['new_reels']} ta yangi rolik"
        elif "picked" in entry:
            extra = f" - {len(entry['analyzed'])} ta tahlil, bazada {entry['database_size']} ta"
        elif "topic" in entry:
            extra = f" - {entry['topic']} ({entry['topic_source']})"
        if entry.get("error"):
            extra += f"\n    {entry['error'][:300]}"
        lines.append(f"{mark} {entry['label']}{extra}")
    return "\n".join(lines)
