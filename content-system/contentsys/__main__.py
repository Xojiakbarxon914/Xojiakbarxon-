"""Buyruq qatori: python -m contentsys <buyruq>

  night                 butun tungi smena (cron / GitHub Actions shuni ishga tushiradi)
  discover              faqat raqobatchilarni ko'rish va outlier topish
  analyze               navbatdagi outlierlarni tahlil qilish
  analyze-url URL       bitta rolikni qo'lda tahlil bazasiga qo'shish
  write [--topic T]     faqat ssenariy yozish
  produce SCRIPT_ID     ssenariydan video yasash
  publish VIDEO --script-id N   tayyor videoni Instagramga joylash
  stats                 baza holati
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from pathlib import Path

from .config import load_config
from .models import Script
from .pipeline import NightShift, format_report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="contentsys", description="Avtomatik Reels kontent tizimi")
    p.add_argument("--config", help="config.yaml yo'li")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("night")
    n.add_argument("--skip-discover", action="store_true", help="1-3 bosqichlarni o'tkazib yuborish")
    n.add_argument("--topic")
    g = n.add_mutually_exclusive_group()
    g.add_argument("--publish", dest="publish", action="store_true", default=None)
    g.add_argument("--no-publish", dest="publish", action="store_false")

    sub.add_parser("discover")
    sub.add_parser("analyze")
    a = sub.add_parser("analyze-url")
    a.add_argument("url")
    a.add_argument("--author", default="manual")
    w = sub.add_parser("write")
    w.add_argument("--topic")
    pr = sub.add_parser("produce")
    pr.add_argument("script_id", type=int)
    pb = sub.add_parser("publish")
    pb.add_argument("video")
    pb.add_argument("--script-id", type=int, required=True)
    sub.add_parser("stats")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(args.config)
    shift = NightShift(cfg)

    if args.cmd == "night":
        report = shift.run(skip_discover=args.skip_discover, topic=args.topic, publish=args.publish)
        print(format_report(report))
        return 0 if all(s.get("ok") for s in report["steps"].values()) else 1
    if args.cmd == "discover":
        out = shift.discover()
    elif args.cmd == "analyze":
        out = shift.analyze_pending()
    elif args.cmd == "analyze-url":
        reel_id = "manual_" + hashlib.sha1(args.url.encode()).hexdigest()[:12]
        shift.db.upsert_reel({"id": reel_id, "author": args.author, "permalink": args.url, "likes": 0,
                              "comments": 0, "engagement": 0, "author_median": 0, "outlier_ratio": 0})
        shift.analyze_one(shift.db.conn.execute("SELECT * FROM reels WHERE id=?", (reel_id,)).fetchone())
        out = {"analyzed": reel_id}
    elif args.cmd == "write":
        script_id, script = shift.write(args.topic)
        out = {"script_id": script_id, **script.model_dump()}
    elif args.cmd == "produce":
        script = Script.model_validate(shift.db.get_script(args.script_id))
        out = {"video": str(shift.produce(args.script_id, script))}
    elif args.cmd == "publish":
        script = Script.model_validate(shift.db.get_script(args.script_id))
        shift.cfg.raw.setdefault("publish", {})["auto_publish"] = True
        out = {"ig_media_id": shift.publish(args.script_id, script, Path(args.video))}
    else:  # stats
        out = {t: shift.db.count(t) for t in ("reels", "analyses", "scripts", "posts", "runs")}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
