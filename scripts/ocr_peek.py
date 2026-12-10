"""Check OCR quality by eye: each document's PDF (web link + file on disk) next to
the text the OCR made of it.

Every OCR output lives in data/<bot>/stage2/<id>/, where <id> is the PDF's own file
name (data/scrapped_data/<bot>/raw/<site>/<id>.pdf) and the scrape manifest knows
its web address. Open the link in a browser, read the text here, compare.

    uv run python scripts/ocr_peek.py fg2                  # 5 random OCR'd documents
    uv run python scripts/ocr_peek.py fg2 --n 10 --chars 3000
    uv run python scripts/ocr_peek.py fg2 --find 2026090016    # part of a URL or id
    uv run python scripts/ocr_peek.py fg2 --worst 10       # the least confident pages
    less data/fg2/stage2/<id>/structured.md                # a whole document's text
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import random
import re
import sys


def manifest(bot: str) -> dict[str, tuple[str, str]]:
    out = {}
    try:
        for ln in open(f"data/scrapped_data/{bot}/manifest.jsonl", encoding="utf-8"):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            rp = str(r.get("raw_path") or "")
            if rp.lower().endswith(".pdf"):
                out[os.path.splitext(os.path.basename(rp))[0]] = (f"data/scrapped_data/{bot}/{rp}", r.get("url") or "")
    except OSError:
        pass
    return out


def sidecar(bot: str, uid: str) -> dict:
    try:
        return json.load(open(f"data/{bot}/stage2/{uid}/{uid}.pdf_confidence.json", encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pages_text(bot: str, uid: str) -> dict[int, str]:
    try:
        md = open(f"data/{bot}/stage2/{uid}/structured.md", encoding="utf-8").read()
    except OSError:
        return {}
    parts = re.split(r"<!--\s*Page\s+(\d+)\s*-->", md)
    return {int(parts[i]): parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}


def show(bot: str, uid: str, where: dict, chars: int, only_page: int | None = None):
    pdf, url = where.get(uid, ("(not in the manifest)", ""))
    side = sidecar(bot, uid)
    doc = side.get("document") or {}
    model = ((side.get("models") or {}).get("primary") or {}).get("root") or "?"
    pages = {p.get("page_number"): p for p in side.get("pages", [])}
    text = pages_text(bot, uid)
    numbers = sorted(pages) or sorted(text)      # no VLM sidecar: just the text's pages
    print(f"\n━━ {bot} {uid}   {doc.get('status', '?')}, {len(numbers)} page(s), read by {model}")
    print(f"   PDF on the web : {url or '?'}")
    print(f"   PDF on the VM  : {pdf}")
    print(f"   OCR text       : data/{bot}/stage2/{uid}/structured.md")
    if os.path.exists(f"data/{bot}/stage2/{uid}/tables.json"):
        print(f"   tables         : data/{bot}/stage2/{uid}/tables.json")
    left = chars
    for n in numbers:
        if only_page is not None and n != only_page:
            continue
        p = pages.get(n, {"status": "ok", "ocr_score": "?"})
        body = text.get(n, "")
        flag = f"  reasons: {'; '.join(p.get('reasons') or [])[:160]}" if p.get("status") != "ok" else ""
        print(f"   --- page {n}: {p.get('status')}, score {p.get('ocr_score')}{flag}")
        if left <= 0:
            print("   (more pages: see the file)")
            break
        print("   " + (body[:left].replace("\n", "\n   ") if body else "(no text kept for this page)"))
        left -= len(body)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bot", choices=("chips", "fg", "fg2"))
    ap.add_argument("--n", type=int, default=5, help="how many random documents (default 5)")
    ap.add_argument("--find", help="documents whose URL or id contains this")
    ap.add_argument("--worst", type=int, help="the N least confident pages instead")
    ap.add_argument("--chars", type=int, default=1500, help="text shown per document (default 1500)")
    ap.add_argument("--seed", type=int, help="repeatable random pick")
    args = ap.parse_args()

    where = manifest(args.bot)
    done = sorted(os.path.basename(os.path.dirname(f))
                  for f in glob.glob(f"data/{args.bot}/stage2/*/structured.md"))
    print(f"{args.bot}: {len(done)} OCR'd document(s) on disk")
    if args.find:
        hits = [u for u in done if args.find in u or args.find in where.get(u, ("", ""))[1]]
        print(f"{len(hits)} match '{args.find}'")
        for u in hits[:20]:
            show(args.bot, u, where, args.chars)
    elif args.worst:
        rows = []
        for u in done:
            side = sidecar(args.bot, u)
            for p in side.get("pages", []) if side.get("engine") == "vlm" else []:
                if p.get("status") != "blank":
                    rows.append((p.get("ocr_score") or 0.0, u, p.get("page_number")))
        for score, u, n in sorted(rows)[:args.worst]:
            show(args.bot, u, where, args.chars, only_page=n)
    else:
        rng = random.Random(args.seed)
        for u in rng.sample(done, min(args.n, len(done))):
            show(args.bot, u, where, args.chars)


if __name__ == "__main__":
    sys.exit(main())
