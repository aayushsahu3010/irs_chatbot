"""Re-extract scraped web pages' text from their stored HTML with the current
Scraper/extract.py — data tables as Markdown rows — for one bot.

Why: until 2026-10-21 the scraper put every table cell on its own line, so a table
row stopped being a row and answers paired names with the wrong posts (the GAD
officer list). New crawls extract tables as rows; this brings the pages already
imported up to date without crawling again (the raw HTML is kept).

    PIPELINE=fg2 python scripts/refresh_web_text.py        (or --bot fg2)

For each registered web page with its raw HTML: rewrite stage2/<doc>/structured.md
(its "# title" heading kept) and the registry's md_hash when the text changed. A page
a reviewer edited in the Documents panel is left alone. Idempotent. The next index
run (scripts/ingest_corpus.py) re-embeds the web pages — their chunker label
changed with this (chunk_builder.WEB_TEMPLATE_VERSION).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bot", help="pipeline name (default: $PIPELINE)")
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    args = ap.parse_args()
    if args.bot:
        os.environ["PIPELINE"] = args.bot
    sys.path.insert(0, str(REPO / "core"))
    sys.path.insert(0, str(REPO / "Scraper"))
    import pipeline_config as pc
    import doc_registry as registry
    import scrape_import
    import extract

    changed, same, edited, missing = 0, 0, 0, 0
    updates = {}
    for rec in registry.all():
        if rec.get("source_type") != "web":
            continue
        doc_dir = rec.get("doc_dir") or ""
        ext = (rec.get("raw_ext") or "html").lower()
        raw = Path(rec.get("raw_path") or "")
        if not raw.is_file():                      # imported on another machine: same name here
            raw = pc.paths.scrape_raw / f"{doc_dir}.{ext}"
        md_path = pc.paths.stage2 / doc_dir / "structured.md"
        if not raw.is_file() or not md_path.parent.is_dir():
            missing += 1
            continue
        if rec.get("edited_by"):                   # a reviewer's saved edit wins
            edited += 1
            continue
        old = md_path.read_text(encoding="utf-8") if md_path.is_file() else ""
        first = old.split("\n", 1)[0]
        head = f"{first}\n\n" if first.startswith("# ") else ""
        body, stripped = scrape_import._strip_control_chars(extract.html_to_text(raw.read_bytes()))
        new = head + body.strip() + "\n"
        if new == old:
            same += 1
            continue
        changed += 1
        if args.dry_run:
            continue
        md_path.write_text(new, encoding="utf-8")
        if stripped:
            scrape_import._mark_web_cleaned(doc_dir, stripped)
        updates[rec["id"]] = {"md_hash": hashlib.sha256(new.encode("utf-8")).hexdigest()}
    if updates:
        registry.update_many(updates)
    print(f"[refresh-web] {pc.PIPELINE}: {changed} page(s) re-extracted{' (dry run)' if args.dry_run else ''}, "
          f"{same} unchanged, {edited} kept (reviewer-edited), {missing} without raw HTML")
    return 0


if __name__ == "__main__":
    sys.exit(main())
