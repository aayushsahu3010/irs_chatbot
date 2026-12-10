"""Run the page garbage gate (core/02_optimization/text_gate.py) over existing OCR output and report.

Use this to (re)calibrate the gate's thresholds against real pages, and to check a
new OCR engine's output before trusting it:

    uv run python scripts/calibrate_text_gate.py                    # fg + fg2
    uv run python scripts/calibrate_text_gate.py --pipelines fg2 --samples 8
    uv run python scripts/calibrate_text_gate.py --dump logs/gate_samples.md

Each page is grouped by what produced it, read from the stage2 confidence sidecar:
    sarvam       Sarvam Document Intelligence (the clean reference)
    vlm          the local VLM engine (core/01_preprocessing/vlm_ocr.py)
    docling-hi   EasyOCR via Docling, page score >= 0.6
    docling-lo   EasyOCR via Docling, page score < 0.6 or failed
    text-layer   a PDF's embedded text kept without OCR (whole doc = one "page")

A good gate rejects almost nothing in `sarvam`/`vlm` and catches the junk in
`docling-lo`. `--dump` writes example pages for every rejection reason so the
verdicts can be eyeballed, which is the step that actually builds trust.
"""

from importlib import import_module
import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))
tg = import_module("02_optimization.text_gate")

_PAGE = re.compile(r"<!--\s*Page\s+(\d+)\s*-->")


def split_pages(md: str) -> dict[int, str]:
    """{page_number: text} from a structured.md with <!-- Page N --> markers."""
    parts = _PAGE.split(md)
    if len(parts) == 1:
        return {1: md}
    out = {}
    for i in range(1, len(parts) - 1, 2):
        out[int(parts[i])] = parts[i + 1]
    return out


def page_groups(doc_dir: Path) -> tuple[dict[int, str], str | None]:
    """({page: group}, doc-level group) from the doc's sidecars."""
    side = next(doc_dir.glob("*_confidence.json"), None)
    if side is not None:
        try:
            pages = json.loads(side.read_text(encoding="utf-8")).get("pages", [])
        except Exception:
            pages = []
        groups = {}
        for p in pages:
            src, score = p.get("source"), p.get("ocr_score")
            if src == "sarvam":
                groups[p["page_number"]] = "sarvam"
            elif src in ("vlm", "vlm-fallback"):
                groups[p["page_number"]] = "vlm"
            elif score is not None and score >= 0.6:
                groups[p["page_number"]] = "docling-hi"
            else:
                groups[p["page_number"]] = "docling-lo"
        return groups, None
    if (doc_dir / "extraction.json").exists():
        return {}, "text-layer"
    return {}, None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data-root", default=str(REPO / "data"))
    ap.add_argument("--pipelines", default="fg,fg2")
    ap.add_argument("--samples", type=int, default=3, help="examples per reason to print")
    ap.add_argument("--dump", default=None, help="write example pages per reason to this .md file")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--max-chars", type=int, default=60000,
                    help="judge at most this many characters per page — whole-document "
                         "'pages' (kept text layers) run to 400k chars and dominate the run time")
    args = ap.parse_args()
    random.seed(args.seed)

    by_group = defaultdict(Counter)          # group -> status counts
    reasons = defaultdict(Counter)           # group -> first-reason counts
    examples = defaultdict(list)             # (group, reason) -> [(doc, page, text, verdict)]
    for pl in args.pipelines.split(","):
        s2 = Path(args.data_root) / pl / "stage2"
        if not s2.is_dir():
            print(f"(no stage2 for {pl})")
            continue
        for d in sorted(p for p in s2.iterdir() if p.is_dir()):
            md = d / "structured.md"
            if not md.exists():
                continue
            groups, doc_group = page_groups(d)
            text = md.read_text(encoding="utf-8", errors="replace")
            pages = {1: text} if doc_group else split_pages(text)
            for pno, ptext in pages.items():
                group = doc_group or groups.get(pno)
                if group is None:
                    continue
                ptext = ptext[:args.max_chars]
                v = tg.assess_page(ptext)
                by_group[group][v.status] += 1
                key = re.sub(r"[\d.%,()'×…]+", "#", v.reasons[0]).split(" (")[0][:70] if v.reasons else "-"
                if v.status in ("reject", "suspect"):
                    reasons[group][f"{v.status}: {key}"] += 1
                    examples[(group, f"{v.status}: {key}")].append((f"{pl}/{d.name}", pno, ptext, v))

    print("\n=== verdicts by producer ===")
    for g in ("sarvam", "vlm", "docling-hi", "docling-lo", "text-layer"):
        c = by_group.get(g)
        if not c:
            continue
        tot = sum(c.values())
        cells = "  ".join(f"{s} {c[s]:>5} ({c[s] / tot:5.1%})" for s in ("ok", "blank", "suspect", "reject"))
        print(f"{g:11s} n={tot:>6}  {cells}")

    print("\n=== top reasons ===")
    for g, cnt in reasons.items():
        print(f"\n[{g}]")
        for r, k in cnt.most_common(8):
            print(f"  {k:>5}  {r}")

    dump = []
    for (g, r), lst in sorted(examples.items()):
        for doc, pno, ptext, v in random.sample(lst, min(args.samples, len(lst))):
            snippet = re.sub(r"\s+", " ", tg.normalize_for_scoring(ptext)).strip()[:300]
            dump.append(f"### [{g}] {r}\n`{doc}` page {pno} — {'; '.join(v.reasons)}\n\n> {snippet}\n")
    if args.dump:
        Path(args.dump).parent.mkdir(parents=True, exist_ok=True)
        Path(args.dump).write_text("\n".join(dump), encoding="utf-8")
        print(f"\nexamples written to {args.dump}")


if __name__ == "__main__":
    main()
