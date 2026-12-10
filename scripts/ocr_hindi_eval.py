#!/usr/bin/env python
"""Hindi OCR accuracy on this corpus's own pages: how many words does the OCR get right?

The page gate (core/02_optimization/text_gate.py) catches GARBAGE — loops, legacy-font mojibake,
wrong scripts. It cannot see a fluent page with wrong letters: "निर्धारित" read as
"निधारित" passes every check, and then an exact search for that word misses the
document; one wrong digit in a budget table is a wrong answer. Every answer the
bots give stands on this text, so it is measured here against reference text:

  reference   sarvam      the old pipeline's Sarvam Vision reading of the same page
                          (an Indic-specialised OCR service; these are the pages the
                          old local OCR could not read — scans, the hard cases)
              text_layer  the PDF's own Unicode text, on pages where it is clean

Neither reference is perfect (Sarvam makes its own mistakes, e.g. a Gurmukhi
"ਭਾਗ" for "भाग"), so the numbers are AGREEMENT with the reference. Words where the
OCR and the reference disagree are listed (--diffs) so a person can look at the
page image and say who is right; `show` cuts that spot out of the page.

    # where the old Sarvam output lives (the maintainer's copy): pick the pages
    python scripts/ocr_hindi_eval.py make-set

    # GPU VM, OCR server up: read the pages exactly as the pipeline does
    python scripts/ocr_hindi_eval.py run --label 8b-fp8-200
    python scripts/ocr_hindi_eval.py run --label 8b-fp8-300 --dpi 300 --max-side 3200
    python scripts/ocr_hindi_eval.py stage2           # what the pipeline already wrote

    python scripts/ocr_hindi_eval.py score            # every run, side by side
    python scripts/ocr_hindi_eval.py score --diffs 30 --pages
    python scripts/ocr_hindi_eval.py show fg2/<doc>/p3 "निर्धारित"   # crop for a person

What is measured, per run, on the pages every compared run has:
  Hindi words      share of the reference's Devanagari words the OCR reproduced
                   exactly (order-free, so reading-order differences don't count);
                   "loose" also forgives nukta, chandrabindu/anusvara, a final halant
  word / char error rate   aligned edit distance against the reference
  numbers          digits sequences: share of the reference's numbers found exactly,
                   and share of the OCR's numbers that are in the reference
  bad pages        output < 55% or > 180% of the reference length, or dropped by the gate
  error classes    for one-word substitutions: reph (र्), matra, nukta, anusvara,
                   halant, a different letter, spacing
"""

from __future__ import annotations

from importlib import import_module
import argparse
import collections
import concurrent.futures as cf
import difflib
import glob
import hashlib
import html
import json
import os
import random
import re
import statistics
import sys
import time
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))

SET_PATH = REPO / "tests" / "eval" / "ocr_hindi_set.json"
RUN_DIR = REPO / "logs" / "ocr_eval"
DATA_ROOT = Path(os.path.expanduser(os.getenv("RAG_DATA_ROOT", str(REPO / "data"))))
CORPUS_ROOT = REPO / "data" / "scrapped_data"
BOTS = ("fg2", "fg", "chips")

# pages per bot in the set: (text pages, table pages)
SET_QUOTA = {"fg2": (16, 6), "fg": (8, 8), "chips": (7, 3)}
MIN_DEV_SHARE = 0.60        # Devanagari share of the letters on a reference page
MIN_DEV_WORDS = 60
MAX_REF_CHARS = 7000        # very long pages make a slow, noisy comparison
BAD_LEN_LOW, BAD_LEN_HIGH = 0.55, 1.80

# ── normalising text for comparison ──────────────────────────────────────────
_DEV_DIGITS = str.maketrans("०१२३४५६७८९॰", "01234567890")
_ZW = dict.fromkeys(map(ord, "​‌‍­﻿"), None)
_TAG = re.compile(r"<[^>]+>")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HEADING = re.compile(r"(?m)^\s*#{1,6}\s*")
_EMPH = re.compile(r"\*\*|__")
_MD_RULE = re.compile(r"(?m)^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
# A Devanagari word: letters, signs, matras, halant, nukta (U+0900-0963, 0971-097F).
# Python's \w does NOT include combining marks, so it would split "हिन्दी" apart.
TOKEN = re.compile(r"[ऀ-ॣॱ-ॿ]+|[A-Za-z]+|\d+(?:[.,]\d+)*")
DEV = re.compile(r"[ऀ-ॿ]")

NUKTA, VIRAMA = "़", "्"
VOWEL_SIGNS = set("ऺऻािीुूृॄॅॆे"
                  "ैॉॊोौॎॏॕॖॗॢॣ")


def plain(text: str) -> str:
    """Page text as a reader sees it: tables and Markdown flattened, NFC, ASCII digits."""
    t = text or ""
    t = _COMMENT.sub(" ", t)
    t = re.sub(r"(?i)<br\s*/?>", " ", t)
    t = re.sub(r"(?i)</t[dh]\s*>", " ", t)
    t = re.sub(r"(?i)</tr\s*>", "\n", t)
    t = _TAG.sub(" ", t)
    t = html.unescape(t)
    t = _MD_RULE.sub(" ", t)
    t = _HEADING.sub("", t)
    t = _EMPH.sub("", t).replace("|", " ")
    return unicodedata.normalize("NFC", t).translate(_DEV_DIGITS).translate(_ZW)


def tokens(text: str) -> list[str]:
    return [w.lower() if w.isascii() else w for w in TOKEN.findall(plain(text))]


def is_dev(w: str) -> bool:
    return bool(DEV.match(w))


def is_num(w: str) -> bool:
    return w[:1].isdigit()


def loose(w: str) -> str:
    """Forgive what rarely changes meaning: nukta, chandrabindu vs anusvara, final halant."""
    w = w.replace(NUKTA, "").replace("ँ", "ं")
    return w[:-1] if w.endswith(VIRAMA) else w


def num_key(w: str) -> str:
    return w.replace(",", "")


# ── alignment ────────────────────────────────────────────────────────────────
def char_dist(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _pair_up(ref: list[str], hyp: list[str]) -> list[tuple[str | None, str | None]]:
    """Optimal word alignment inside one differing stretch (small: DP is fine)."""
    n, m = len(ref), len(hyp)
    if n * m > 250_000:          # pathological stretch (a loop, a lost page): no pairing
        return [(r, None) for r in ref] + [(None, h) for h in hyp]
    INF = 10 ** 9
    d = [[INF] * (m + 1) for _ in range(n + 1)]
    d[0] = list(range(m + 1))
    for i in range(1, n + 1):
        d[i][0] = i
        for j in range(1, m + 1):
            sub = 0 if ref[i - 1] == hyp[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + sub)
    out, i, j = [], n, m
    while i or j:
        if i and j and d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            out.append((ref[i - 1], hyp[j - 1])); i -= 1; j -= 1
        elif i and d[i][j] == d[i - 1][j] + 1:
            out.append((ref[i - 1], None)); i -= 1
        else:
            out.append((None, hyp[j - 1])); j -= 1
    return out[::-1]


def align(ref: list[str], hyp: list[str]) -> dict:
    """Word and character errors of hyp against ref, plus the substituted pairs."""
    sm = difflib.SequenceMatcher(None, ref, hyp, autojunk=False)
    S = D = I = 0
    cerr = 0
    subs, spacing = [], 0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        r, h = ref[i1:i2], hyp[j1:j2]
        if r and h and "".join(r) == "".join(h):      # only the spaces differ
            spacing += max(len(r), len(h))
            S += min(len(r), len(h)); D += max(0, len(r) - len(h)); I += max(0, len(h) - len(r))
            continue
        for a, b in _pair_up(r, h):
            if a is not None and b is not None:
                if a != b:
                    S += 1
                    cerr += char_dist(a, b)
                    subs.append((a, b, i1))
            elif a is not None:
                D += 1; cerr += len(a)
            else:
                I += 1; cerr += len(b)
    n_ref = max(len(ref), 1)
    n_chars = max(sum(len(w) for w in ref), 1)
    return {"wer": (S + D + I) / n_ref, "cer": cerr / n_chars, "S": S, "D": D, "I": I,
            "subs": subs, "spacing": spacing}


def bag_match(ref: list[str], hyp: list[str]) -> int:
    rc, hc = collections.Counter(ref), collections.Counter(hyp)
    return sum(min(c, hc[w]) for w, c in rc.items())


def error_class(a: str, b: str) -> str:
    if is_num(a) or is_num(b):
        return "number"
    if not (is_dev(a) and is_dev(b)):
        return "latin" if a.isascii() and b.isascii() else "script"
    for name, f in (("reph", lambda w: w.replace("र" + VIRAMA, "")),
                    ("nukta", lambda w: w.replace(NUKTA, "")),
                    ("anusvara", lambda w: w.replace("ँ", "").replace("ं", "")),
                    ("halant", lambda w: w.replace(VIRAMA, "")),
                    ("matra", lambda w: "".join(c for c in w if c not in VOWEL_SIGNS))):
        if f(a) == f(b):
            return name
    return "letter" if char_dist(a, b) <= 2 else "word"


def compare(ref_text: str, hyp_text: str) -> dict:
    ref, hyp = tokens(ref_text), tokens(hyp_text)
    al = align(ref, hyp)
    rdev, hdev = [w for w in ref if is_dev(w)], [w for w in hyp if is_dev(w)]
    rnum = [num_key(w) for w in ref if is_num(w) and len(num_key(w)) >= 2]
    hnum = [num_key(w) for w in hyp if is_num(w) and len(num_key(w)) >= 2]
    rlen, hlen = len("".join(ref)), len("".join(hyp))
    return {
        "ref_words": len(ref), "hyp_words": len(hyp),
        "dev_ref": len(rdev), "dev_hyp": len(hdev),
        "dev_match": bag_match(rdev, hdev),
        "dev_match_loose": bag_match([loose(w) for w in rdev], [loose(w) for w in hdev]),
        "num_ref": len(rnum), "num_hyp": len(hnum), "num_match": bag_match(rnum, hnum),
        "wer": al["wer"], "cer": al["cer"], "len_ratio": hlen / max(rlen, 1),
        "subs": [(a, b, error_class(a, b), pos) for a, b, pos in al["subs"]],
        "spacing": al["spacing"],
        "ref_tokens": ref,
    }


# ── the page set ─────────────────────────────────────────────────────────────
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_pdf(bot: str, doc: str) -> Path | None:
    hits = glob.glob(str(CORPUS_ROOT / bot / "raw" / "*" / f"{doc}.pdf"))
    return Path(hits[0]) if hits else None


def dev_share(t: str) -> float:
    letters = [c for c in t if c.isalpha()]
    return sum(1 for c in letters if DEV.match(c)) / max(len(letters), 1)


def reference_ok(text: str) -> tuple[bool, str]:
    """A reference must be clean itself: the gate finds nothing to repair, no legacy font."""
    tg = import_module("02_optimization.text_gate")
    if tg.legacy_font_signature(text):
        return False, "legacy-font tokens"
    _, rep = tg.clean_page(text, strip_legacy=False)
    rep = {k: v for k, v in rep.items() if k != "danda_fixed" and v}   # *_share: summaries
    if rep:
        return False, "gate repairs: " + ", ".join(f"{k}={v}" for k, v in rep.items())
    v = tg.assess_page(text)
    if v.status != "ok":
        return False, f"gate {v.status}: {'; '.join(v.reasons)[:80]}"
    words = re.findall(r"[ऀ-ॿ]+", text)
    if tg._illegal_sequences(words) or tg._orphan_matra_ratio(text) > 0:
        return False, "illegal Devanagari sequences"
    return True, ""


def sarvam_text(page: dict) -> str:
    """Sarvam's page text without its image blocks.

    Sarvam is a VLM: for a photo or logo it writes what it SEES ("तस्वीर में एक
    वर्कबेंच है…"), which is not printed text — and our OCR prompt says to skip
    images. Kept in, every such description would count as words the OCR "missed".
    """
    t = page.get("text") or ""
    for b in (page.get("sarvam_json") or {}).get("blocks", []):
        if b.get("layout_tag") == "image" and (b.get("text") or "").strip():
            t = t.replace(b["text"].strip(), " ", 1)
    return t


def is_table_page(t: str) -> bool:
    return "<table" in t.lower() or sum(1 for ln in t.splitlines() if ln.count("|") >= 3) >= 3


def cmd_make_set(args) -> None:
    rng = random.Random(args.seed)
    items, why_not = [], collections.Counter()
    for bot in BOTS:
        text_q, table_q = SET_QUOTA[bot]
        cands = {"text": [], "table": []}
        for f in sorted(glob.glob(str(DATA_ROOT / bot / "stage2" / "*" / "structured.json"))):
            doc = Path(f).parent.name
            try:
                s = json.loads(Path(f).read_text(encoding="utf-8"))
            except Exception:
                continue
            for p in s.get("pages", []):
                if p.get("source") != "sarvam":
                    continue
                t = sarvam_text(p)
                if dev_share(t) < MIN_DEV_SHARE or len(re.findall(r"[ऀ-ॿ]{2,}", t)) < MIN_DEV_WORDS:
                    why_not["too little Hindi"] += 1; continue
                if len(t) > MAX_REF_CHARS:
                    why_not["too long"] += 1; continue
                ok, why = reference_ok(t)
                if not ok:
                    why_not[why.split(":")[0]] += 1; continue
                cands["table" if is_table_page(t) else "text"].append((doc, p["page_num"], t))
        for kind, quota in (("text", text_q), ("table", table_q)):
            pool = cands[kind]
            rng.shuffle(pool)
            seen, picked = set(), 0
            for doc, page, t in pool:
                if picked >= quota or doc in seen:
                    continue
                pdf = find_pdf(bot, doc)
                if pdf is None:
                    why_not["PDF not found"] += 1; continue
                seen.add(doc); picked += 1
                items.append({"id": f"{bot}/{doc}/p{page}", "bot": bot, "doc": doc, "page": page,
                              "kind": kind, "ref_source": "sarvam", "pdf_sha256": sha256(pdf),
                              "ref": t})
            print(f"{bot:6s} {kind:5s}: {picked}/{quota} picked from {len(pool)} clean Sarvam pages")

    # PDFs whose own Unicode text layer is clean Hindi: an independent reference
    import fitz
    tg = import_module("02_optimization.text_gate")
    n_layer = 0
    for f in sorted(glob.glob(str(DATA_ROOT / "*" / "stage2" / "*" / "extraction.json"))):
        try:
            rec = json.loads(Path(f).read_text(encoding="utf-8"))
        except Exception:
            continue
        if not str(rec.get("reason", "")).startswith("clean Devanagari"):
            continue
        bot, doc = Path(f).parts[-4], Path(f).parent.name
        pdf = find_pdf(bot, doc)
        if pdf is None:
            continue
        d = fitz.open(str(pdf))
        took = 0
        for i in range(d.page_count):
            t = unicodedata.normalize("NFC", d[i].get_text("text"))
            if took >= 2 or dev_share(t) < MIN_DEV_SHARE or len(re.findall(r"[ऀ-ॿ]{2,}", t)) < MIN_DEV_WORDS:
                continue
            keep, _ = tg.text_layer_quality(t, 1)
            if keep and reference_ok(t)[0]:
                items.append({"id": f"{bot}/{doc}/p{i + 1}", "bot": bot, "doc": doc, "page": i + 1,
                              "kind": "table" if is_table_page(t) else "text",
                              "ref_source": "text_layer", "pdf_sha256": sha256(pdf), "ref": t})
                took += 1; n_layer += 1
        d.close()
    print(f"text-layer references: {n_layer} pages")
    print("not used:", ", ".join(f"{k} {v}" for k, v in why_not.most_common()))
    SET_PATH.parent.mkdir(parents=True, exist_ok=True)
    SET_PATH.write_text(json.dumps({"about": "Hindi OCR accuracy set - scripts/ocr_hindi_eval.py",
                                    "seed": args.seed, "pages": items}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    print(f"{len(items)} pages -> {SET_PATH.relative_to(REPO)}")


def load_set() -> list[dict]:
    if not SET_PATH.exists():
        sys.exit(f"no page set at {SET_PATH} — build it with: make-set")
    return json.loads(SET_PATH.read_text(encoding="utf-8"))["pages"]


# ── runs ─────────────────────────────────────────────────────────────────────
def run_path(label: str) -> Path:
    return RUN_DIR / f"{label}.jsonl"


def load_run(label: str) -> dict[str, dict]:
    out = {}
    p = run_path(label)
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if "id" in r:
                out[r["id"]] = r
    return out


def cmd_run(args) -> None:
    """Read the set's pages through vlm_ocr's own code — the same rendering, page
    turning, loop re-read and gate as the pipeline. --full adds the pipeline's
    second read (same server, 300 dpi) for pages the gate flags."""
    import pipeline_config  # noqa: F401  (.env: OCR_VLM_* settings)
    vo = import_module("01_preprocessing.vlm_ocr")

    s = vo.OcrSettings.from_env()
    url = (args.url or s.primary_url).rstrip("/")
    s.primary_url = s.fallback_url = url
    s.primary_model, s.fallback_model = args.model or "", ""
    s.primary_render = vo.RenderConfig(args.dpi or s.primary_render.dpi,
                                       args.max_side or s.primary_render.max_side)
    s.fallback_enabled = args.full
    s.loop_retry = not args.no_loop_retry
    if args.max_tokens:
        s.max_tokens = args.max_tokens
    eng = vo.VlmEngine(s)
    if args.prompt == "fallback":
        eng.primary.prompt = vo.OCR_PROMPT + vo.FALLBACK_NOTE
    print(eng.preflight())
    cfg = s.primary_render
    pages = load_set()
    done = load_run(args.label)
    todo, skipped = [], collections.Counter()
    for it in pages:
        if it["id"] in done:
            continue
        pdf = find_pdf(it["bot"], it["doc"])
        if pdf is None:
            skipped["PDF not on this machine"] += 1; continue
        if sha256(pdf) != it["pdf_sha256"]:
            skipped["PDF changed since the set was made"] += 1; continue
        todo.append((it, pdf))
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    meta = {"label": args.label, "model": args.about or eng.primary.model, "url": url,
            "dpi": cfg.dpi, "max_side": cfg.max_side, "prompt": args.prompt, "full": args.full,
            "loop_retry": s.loop_retry, "max_tokens": s.max_tokens,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (RUN_DIR / f"{args.label}.meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"run {args.label}: {len(todo)} pages to read ({len(done)} already done)"
          + (f"; skipped: {dict(skipped)}" if skipped else "")
          + f"; {cfg.dpi} dpi, <= {cfg.max_side} px" + ("; with the second read" if args.full else ""))

    def one(job):
        it, pdf = job
        if args.full:
            o = eng.ocr_page(pdf, it["page"] - 1)
            a, attempts, turn = o.final, [x.summary() for x in o.attempts], o.turn_suggested
        else:
            a, rd = eng._attempt(eng.primary, cfg, pdf, it["page"] - 1, "vlm", note_orientation=True)
            attempts, turn = [a.summary()], rd.turn_suggested
        v = a.verdict
        return {"id": it["id"], "text": v.text if v.indexable else "", "status": v.status,
                "reasons": v.reasons, "seconds": round(sum(x["seconds"] for x in attempts), 1),
                "mean_logprob": a.mean_logprob, "finish_reason": a.finish_reason,
                "output_tokens": a.output_tokens, "turn_suggested": turn,
                "loop_retry": a.loop_retry, "engine": a.engine, "attempts": attempts}

    t0, n = time.monotonic(), 0
    with open(run_path(args.label), "a", encoding="utf-8") as out, \
            cf.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        for rec in pool.map(one, todo):
            out.write(json.dumps(rec, ensure_ascii=False) + "\n"); out.flush()
            n += 1
            if n % 5 == 0 or n == len(todo):
                print(f"  {n}/{len(todo)} pages  ({time.monotonic() - t0:.0f}s)", flush=True)


def cmd_stage2(args) -> None:
    """Score what the pipeline itself wrote (stage2/<doc>/structured.md) for the set's pages."""
    marker = re.compile(r"<!--\s*Page\s+(\d+)\s*-->")
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    recs, missing = [], 0
    for it in load_set():
        md = DATA_ROOT / it["bot"] / "stage2" / it["doc"] / "structured.md"
        conf = DATA_ROOT / it["bot"] / "stage2" / it["doc"] / f"{it['doc']}.pdf_confidence.json"
        if not md.exists() or not conf.exists():
            missing += 1; continue
        try:
            sidecar = json.loads(conf.read_text(encoding="utf-8"))
        except ValueError:
            missing += 1; continue
        if sidecar.get("engine") != "vlm":
            missing += 1; continue           # written by the old engine
        parts = marker.split(md.read_text(encoding="utf-8"))
        by_page = {int(parts[i]): parts[i + 1] for i in range(1, len(parts) - 1, 2)}
        pinfo = next((p for p in sidecar.get("pages", []) if p.get("page_number") == it["page"]), {})
        recs.append({"id": it["id"], "text": by_page.get(it["page"], ""),
                     "status": "ok" if it["page"] in by_page else "dropped",
                     "engine": pinfo.get("engine")})
    run_path(args.label).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs),
                                    encoding="utf-8")
    (RUN_DIR / f"{args.label}.meta.json").write_text(json.dumps(
        {"label": args.label, "model": "the pipeline's own output (stage2)",
         "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1), encoding="utf-8")
    print(f"stage2: {len(recs)} of the set's pages are OCR'd by the VLM pipeline so far "
          f"({missing} not yet) -> {run_path(args.label).relative_to(REPO)}")


# ── scoring ──────────────────────────────────────────────────────────────────
def _pct(a, b):
    return f"{100 * a / b:5.1f}%" if b else "   — "


def summarize(rows: list[dict]) -> dict:
    tot = collections.Counter()
    for r in rows:
        for k in ("dev_ref", "dev_match", "dev_match_loose", "dev_hyp", "num_ref", "num_hyp", "num_match"):
            tot[k] += r[k]
    bad = [r for r in rows if r["status"] not in ("ok", "suspect")
           or not BAD_LEN_LOW <= r["len_ratio"] <= BAD_LEN_HIGH]
    return {"pages": len(rows), "tot": tot, "bad": bad,
            "wer_med": statistics.median(r["wer"] for r in rows) if rows else 0,
            "wer_mean": statistics.fmean(r["wer"] for r in rows) if rows else 0,
            "cer_med": statistics.median(r["cer"] for r in rows) if rows else 0}


def fmt_summary(s: dict) -> str:
    t = s["tot"]
    return (f"Hindi words {_pct(t['dev_match'], t['dev_ref'])} (loose {_pct(t['dev_match_loose'], t['dev_ref'])})"
            f" | WER median {100 * s['wer_med']:4.1f}% mean {100 * s['wer_mean']:4.1f}%"
            f" | CER median {100 * s['cer_med']:4.1f}%"
            f" | numbers found {_pct(t['num_match'], t['num_ref'])} correct {_pct(t['num_match'], t['num_hyp'])}"
            f" | bad pages {len(s['bad'])}/{s['pages']}")


def spearman(xs, ys) -> float | None:
    if len(xs) < 5:
        return None
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for k, i in enumerate(order):
            r[i] = k
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else None


def cmd_score(args) -> None:
    pages = {it["id"]: it for it in load_set()}
    labels = args.labels or sorted(p.stem for p in RUN_DIR.glob("*.jsonl"))
    runs = {lb: load_run(lb) for lb in labels}
    runs = {lb: r for lb, r in runs.items() if r}
    if not runs:
        sys.exit("no runs yet — read the pages first: run --label <name>")
    # Runs over (nearly) the whole set are compared on the pages they all have. A
    # run that covers only part of it — `stage2`, while the pipeline is still on its
    # way through the corpus — is shown on its own pages next to the first full run.
    full = {lb: r for lb, r in runs.items() if len(r) >= 0.9 * len(pages)}
    common = set(pages)
    for r in (full or runs).values():
        common &= set(r)
    print(f"set: {len(pages)} pages; runs: {', '.join(f'{lb} ({len(r)})' for lb, r in runs.items())}")
    print(f"compared on the {len(common)} pages every full run has\n")
    report = {}
    for lb, run in (full or runs).items():
        meta_p = RUN_DIR / f"{lb}.meta.json"
        meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
        rows = []
        for pid in sorted(common):
            it, rec = pages[pid], run[pid]
            c = compare(it["ref"], rec.get("text") or "")
            c.update(id=pid, bot=it["bot"], kind=it["kind"], src=it["ref_source"],
                     status=rec.get("status", "ok"), seconds=rec.get("seconds"),
                     mean_logprob=rec.get("mean_logprob"), out_tokens=rec.get("output_tokens"))
            rows.append(c)
        report[lb] = rows
        desc = meta.get("model", "?")
        if meta.get("dpi"):
            desc += f", {meta['dpi']} dpi <= {meta.get('max_side')} px"
        if meta.get("full"):
            desc += ", with the second read"
        turned = sum(1 for pid in common if run[pid].get("rotation"))      # runs before 2026-10-11
        noted = sum(1 for pid in common if run[pid].get("turn_suggested"))
        reread = sum(1 for pid in common if run[pid].get("loop_retry"))
        if turned or noted or reread:
            desc += ((f"; {turned} page(s) turned before reading" if turned else "")
                     + (f"; {noted} page(s) noted as maybe needing a turn (read as printed)" if noted else "")
                     + f"; {reread} kept from the loop re-read")
        print(f"━━ {lb}  ({desc})")
        print("   all       " + fmt_summary(summarize(rows)))
        for key, vals in (("bot", BOTS), ("kind", ("text", "table")), ("src", ("sarvam", "text_layer"))):
            for v in vals:
                sub = [r for r in rows if r[key] == v]
                if sub:
                    print(f"   {v:9s} " + fmt_summary(summarize(sub)))
        secs = [r["seconds"] for r in rows if r.get("seconds")]
        if secs:
            print(f"   seconds/page (server busy with the OCR run too): median {statistics.median(secs):.0f}")
        lp = [(r["mean_logprob"], r["wer"]) for r in rows if r.get("mean_logprob") is not None]
        rho = spearman([a for a, _ in lp], [b for _, b in lp]) if lp else None
        if rho is not None:
            lp.sort()
            q = max(1, len(lp) // 4)
            low = statistics.fmean(b for _, b in lp[:q]); rest = statistics.fmean(b for _, b in lp[q:])
            print(f"   model confidence vs errors: spearman {rho:+.2f}; WER on the least-confident quarter "
                  f"{100 * low:.1f}% vs {100 * rest:.1f}% on the rest")
        cls = collections.Counter(s[2] for r in rows for s in r["subs"])
        nsub = sum(cls.values())
        if nsub:
            print("   one-word substitutions by kind: "
                  + ", ".join(f"{k} {100 * v / nsub:.0f}%" for k, v in cls.most_common()))
        pairs = collections.Counter((s[0], s[1]) for r in rows for s in r["subs"] if is_dev(s[0]))
        if pairs:
            print("   most frequent Hindi substitutions (reference → OCR): "
                  + "; ".join(f"{a}→{b}" + (f" ×{n}" if n > 1 else "") for (a, b), n in pairs.most_common(12)))
        for r in summarize(rows)["bad"]:
            print(f"   bad page {r['id']}: status {r['status']}, length {r['len_ratio']:.2f}× the reference")
        print()

    lbs = list(report)
    if len(lbs) > 1:
        print("━━ runs against each other (word error rate of the second, reading the first as reference)")
        for i, a in enumerate(lbs):
            for b in lbs[i + 1:]:
                ws = [min(1.0, compare(runs[a][pid].get("text") or "", runs[b][pid].get("text") or "")["wer"])
                      for pid in sorted(common)]
                better = sum(1 for ra, rb in zip(report[a], report[b]) if rb["wer"] < ra["wer"] - 0.005)
                worse = sum(1 for ra, rb in zip(report[a], report[b]) if rb["wer"] > ra["wer"] + 0.005)
                print(f"   {a} vs {b}: they differ on {100 * statistics.fmean(ws):.1f}% of words; "
                      f"against the reference {b} is better on {better} pages, worse on {worse}")
        print()

    first = next(iter(full), None)
    for lb, run in runs.items():
        if lb in full or not full:
            continue
        ids = sorted(set(run) & set(pages) & set(full[first]))
        mine = [dict(compare(pages[i]["ref"], run[i].get("text") or ""), status=run[i].get("status", "ok"))
                for i in ids]
        theirs = [dict(compare(pages[i]["ref"], full[first][i].get("text") or ""),
                       status=full[first][i].get("status", "ok")) for i in ids]
        print(f"━━ {lb} — only {len(ids)} pages so far")
        print(f"   {lb[:24]:24s} " + fmt_summary(summarize(mine)))
        print(f"   {first[:24]:24s} " + fmt_summary(summarize(theirs)) + "   (same pages)")
        print()

    if args.pages:
        for lb, rows in report.items():
            print(f"━━ per page: {lb}")
            for r in sorted(rows, key=lambda r: -r["wer"]):
                print(f"   {r['id']:32s} {r['kind']:5s} {r['src']:10s} WER {100 * r['wer']:5.1f}% "
                      f"Hindi {_pct(r['dev_match'], r['dev_ref'])} numbers {r['num_match']}/{r['num_ref']} "
                      f"len {r['len_ratio']:.2f} {r['status']}")
            print()

    if args.diffs:
        for lb, rows in report.items():
            print(f"━━ disagreements to check on the page image: {lb} (reference → OCR)")
            shown = 0
            for r in rows:
                for a, b, kind, pos in r["subs"]:
                    if shown >= args.diffs:
                        break
                    ctx = r["ref_tokens"][max(0, pos - 3):pos + 4]
                    print(f"   {r['id']:32s} {kind:8s} {a} → {b}    [{' '.join(ctx)}]")
                    shown += 1
            print()

    if args.json:
        Path(args.json).write_text(json.dumps(
            {lb: [{k: v for k, v in r.items() if k != "ref_tokens"} for r in rows] for lb, rows in report.items()},
            ensure_ascii=False, indent=1), encoding="utf-8")


def cmd_show(args) -> None:
    """Cut the spot of a disagreement out of the page image, for a person to read.

    Uses the Sarvam block coordinates in stage2/<doc>/structured.json (the old
    output), so it works where that output lives; otherwise the whole page is saved.
    """
    import fitz
    it = next((p for p in load_set() if p["id"] == args.page_id), None)
    if it is None:
        sys.exit(f"{args.page_id} is not in the set")
    pdf = find_pdf(it["bot"], it["doc"])
    if pdf is None:
        sys.exit("PDF not found on this machine")
    page = fitz.open(str(pdf))[it["page"] - 1]
    clip = None
    sj = DATA_ROOT / it["bot"] / "stage2" / it["doc"] / "structured.json"
    if args.word and sj.exists():
        s = json.loads(sj.read_text(encoding="utf-8"))
        pg = next((p for p in s.get("pages", []) if p.get("page_num") == it["page"]), {})
        sv = pg.get("sarvam_json") or {}
        W, H = sv.get("image_width") or 1, sv.get("image_height") or 1
        want = unicodedata.normalize("NFC", args.word)
        for b in sv.get("blocks", []):
            if want in unicodedata.normalize("NFC", b.get("text") or ""):
                c = b["coordinates"]
                r = page.rect
                clip = fitz.Rect(c["x1"] / W * r.width - 10, c["y1"] / H * r.height - 6,
                                 c["x2"] / W * r.width + 10, c["y2"] / H * r.height + 6) & r
                break
    out = RUN_DIR / "crops"
    out.mkdir(parents=True, exist_ok=True)
    name = out / (args.page_id.replace("/", "_") + (f"_{abs(hash(args.word)) % 10 ** 6}" if clip else "") + ".png")
    page.get_pixmap(matrix=fitz.Matrix(3, 3) if clip else fitz.Matrix(2, 2), clip=clip, alpha=False).save(str(name))
    print(name)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make-set"); m.add_argument("--seed", type=int, default=7)
    r = sub.add_parser("run")
    r.add_argument("--label", required=True)
    r.add_argument("--url", help="OCR server (default OCR_VLM_URL)")
    r.add_argument("--model", help="model id (default: whatever the server serves)")
    r.add_argument("--dpi", type=int); r.add_argument("--max-side", type=int)
    r.add_argument("--max-tokens", type=int)
    r.add_argument("--prompt", choices=("primary", "fallback"), default="primary")
    r.add_argument("--concurrency", type=int, default=8)
    r.add_argument("--full", action="store_true", help="also the second read (300 dpi) for flagged pages")
    r.add_argument("--no-loop-retry", action="store_true", help="no sampled re-read (OCR_LOOP_RETRY=0)")
    r.add_argument("--about", help="model name for the report (the server only knows its alias)")
    s2 = sub.add_parser("stage2"); s2.add_argument("--label", default="pipeline")
    sc = sub.add_parser("score")
    sc.add_argument("labels", nargs="*")
    sc.add_argument("--diffs", type=int, default=0, help="list N disagreements per run")
    sc.add_argument("--pages", action="store_true", help="one line per page")
    sc.add_argument("--json", help="write every page's numbers to this file")
    sh = sub.add_parser("show"); sh.add_argument("page_id"); sh.add_argument("word", nargs="?")
    args = ap.parse_args()
    {"make-set": cmd_make_set, "run": cmd_run, "stage2": cmd_stage2,
     "score": cmd_score, "show": cmd_show}[args.cmd](args)


if __name__ == "__main__":
    main()
