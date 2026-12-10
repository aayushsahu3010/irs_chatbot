"""Pages that may be scanned upside down or sideways — for a person to look at.

The OCR never turns a page (it turned upright English forms too, 2026-10-11); the
orientation check only notes its opinion in each page's sidecar entry
("turn_suggested"). This lists those pages, plus any page read from a turned image
before that change (pass 2 reads those again as printed).

    uv run python scripts/turn_review.py                  # every bot
    uv run python scripts/turn_review.py --bots fg2 --thumbs 30   # + small page images
    uv run python scripts/turn_review.py --sheet review.png       # one contact sheet

--thumbs prints base64 PNG blocks (THUMB <id> BEGIN … END) so the images survive a
text report (deploy/report.sh); --sheet writes them into one PNG instead.
"""
from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import sys

BOTS = ("chips", "fg", "fg2")


def manifest(bot: str) -> dict[str, tuple[str, str]]:
    """uhash -> (raw PDF path, url)."""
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


def flagged(bot: str) -> list[dict]:
    rows = []
    for side_p in sorted(glob.glob(f"data/{bot}/stage2/*/*.pdf_confidence.json")):
        try:
            side = json.load(open(side_p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if side.get("engine") != "vlm":
            continue
        uhash = os.path.basename(os.path.dirname(side_p))
        for p in side.get("pages", []):
            note = p.get("turn_suggested") or {}
            turned = [a.get("rotation") for a in p.get("attempts") or [] if a.get("rotation")]
            if note or turned:
                rows.append({"bot": bot, "uhash": uhash, "page": p.get("page_number"),
                             "degrees": note.get("degrees") or (turned[0] if turned else 0),
                             "reason": note.get("reason", ""), "read_turned": bool(turned),
                             "status": p.get("status")})
    return rows


def thumb(pdf: str, page: int, height: int = 360) -> bytes | None:
    try:
        import fitz
        fitz.TOOLS.mupdf_display_errors(False)
        pg = fitz.open(pdf)[page - 1]
        z = height / max(pg.rect.height, 1)
        return pg.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csGRAY, alpha=False).tobytes("png")
    except Exception:          # noqa: BLE001 — a review aid; a missing PDF is just skipped
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bots", default=",".join(BOTS))
    ap.add_argument("--thumbs", type=int, default=0, help="print small page images for the first N")
    ap.add_argument("--sheet", help="write the page images into one PNG contact sheet")
    args = ap.parse_args()

    rows, where = [], {}
    for bot in [b.strip() for b in args.bots.split(",") if b.strip()]:
        where[bot] = manifest(bot)
        rows += flagged(bot)
    old = sum(1 for r in rows if r["read_turned"])
    print(f"{len(rows)} page(s) the orientation check thinks need turning"
          + (f"; {old} of them were read turned by the old code (pass 2 reads them again as printed)" if old else ""))
    for r in rows:
        pdf, url = where.get(r["bot"], {}).get(r["uhash"], ("", ""))
        r["pdf"] = pdf
        print(f"  {r['bot']:5s} {r['uhash']} p{r['page']:<4} {r['degrees']:>3}°  {r['status'] or '':8s}"
              f"{'  READ TURNED' if r['read_turned'] else ''}  {url}"
              + (f"\n        {r['reason']}" if r["reason"] else ""))

    if args.thumbs:
        for i, r in enumerate(rows[:args.thumbs]):
            png = thumb(r["pdf"], r["page"])
            if png is None:
                continue
            b = base64.b64encode(png).decode()
            print(f"THUMB {r['bot']}_{r['uhash']}_p{r['page']}_{r['degrees']} BEGIN")
            for k in range(0, len(b), 160):
                print(b[k:k + 160])
            print("THUMB END")

    if args.sheet and rows:
        import io
        from PIL import Image, ImageDraw
        w, h, cols = 260, 380, 6
        sheet = Image.new("RGB", (cols * w, -(-len(rows) // cols) * (h + 18)), "white")
        for i, r in enumerate(rows):
            png = thumb(r["pdf"], r["page"], h)
            x, y = (i % cols) * w, (i // cols) * (h + 18)
            ImageDraw.Draw(sheet).text((x + 4, y + 3), f"{i}: {r['bot']} {r['uhash'][:8]} p{r['page']} {r['degrees']}°",
                                       fill="red")
            if png:
                im = Image.open(io.BytesIO(png)).convert("RGB")
                im.thumbnail((w - 6, h))
                sheet.paste(im, (x + 3, y + 18))
        sheet.save(args.sheet)
        print(f"contact sheet -> {args.sheet}")


if __name__ == "__main__":
    sys.exit(main())
