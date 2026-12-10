"""Tests for the OCR word-review spellchecker.

Run:  uv run python tests/test_spellcheck.py

The contract the UI depends on is the OFFSETS: it highlights text[start:end] and, when
a suggestion is clicked, splices the replacement in at exactly those indices. If an
offset is off by one the reviewer silently corrupts the document they were trying to
fix — so that is what most of this file checks.

One real bug is pinned here: find_issues used to NFC-normalise the whole text before
scanning. Devanagari NFC composition changes character counts (nukta forms collapse),
so every offset after the first composed character pointed at the wrong span — measured
87 of 115 wrong on a live document. Normalisation now happens per word, for the
dictionary lookup only, leaving offsets anchored to the caller's exact string.
"""
from importlib import import_module
import sys
from pathlib import Path

# This suite prints Devanagari test strings, and a Windows console defaults to cp1252,
# which cannot encode them — the whole run died on UnicodeEncodeError before asserting
# anything. Same reconfigure the pipeline scripts do.
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))

sc = import_module("02_optimization.spellcheck")

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


# ── the dictionary must actually load ───────────────────────────────────────
# symspellpy returns True from load_dictionary even when it parses NOTHING (wrong
# separator), leaving word_count 0 — every word then looks misspelled and no
# suggestion is ever offered. That failure is silent, so it is asserted here.
sym = sc._load_symspell(str(sc.dictionary_path()))
check(sym.word_count > 50000, f"dictionary loaded ({sym.word_count} words, not 0)")

# ── known-good Hindi must NOT be flagged ────────────────────────────────────
clean = "शासन के आदेश के अनुसार विभाग को सूचित किया जाता है कि नियम लागू रहेंगे।"
r = sc.find_issues(clean)
check(r["counts"]["unknown_word"] <= 2, f"common Hindi mostly recognised ({r['total']} flags)")

# ── the damage this exists to catch ─────────────────────────────────────────
r = sc.find_issues("िवभाग िदनांक अनंितम")
reasons = {i["reason"] for i in r["issues"]}
check("orphan_matra" in reasons, "orphaned matra (dropped conjunct) is flagged")

by_word = {i["word"]: i for i in r["issues"]}
sug = [s["term"] for s in by_word.get("िवभाग", {}).get("suggestions", [])]
check("विभाग" in sug, f"suggests विभाग for िवभाग (got {sug[:3]})")
sug = [s["term"] for s in by_word.get("िदनांक", {}).get("suggestions", [])]
check("दिनांक" in sug, f"suggests दिनांक for िदनांक (got {sug[:3]})")

r = sc.find_issues("छ\x02ीसगढ़ शासन का आदेश जारी किया गया है इस विषय में")
check(any(i["reason"] == "broken_encoding" for i in r["issues"]),
      "control characters flagged as broken encoding")

# ── OFFSET CONTRACT — the thing the UI cannot survive being wrong ───────────
samples = [
    "शासन के आदेश अनुसार िवभाग को सूचित किया जाता है।",
    # Nukta forms (क़ ज़ ड़ ढ़ फ़) are exactly what NFC composition collapses.
    "क़ानून के तहत ज़िला अधिकारी ने बड़ा फ़ैसला िलया और पढ़ाई जारी रही।",
    "पहला वाक्य।\r\nदूसरा वाक्य िवभाग।\r\nतीसरा वाक्य।",   # CRLF must not shift offsets
    "mixed English text with िवभाग embedded 12345 और संख्या 678",
]
for n, text in enumerate(samples, 1):
    res = sc.find_issues(text)
    wrong = [i for i in res["issues"] if text[i["start"]:i["end"]] != i["word"]]
    check(not wrong, f"offsets exact on sample {n} ({len(res['issues'])} flags, 0 wrong)")

# ── offsets survive sequential replacement (what clicking suggestions does) ──
text = "िवभाग ने िदनांक को आदेश जारी किया और िवभाग ने पुष्टि की।"
issues = sc.find_issues(text)["issues"]
work = text
applied = 0
while True:
    idx = next((k for k, o in enumerate(issues) if o["suggestions"]), None)
    if idx is None:
        break
    o = issues[idx]
    term = o["suggestions"][0]["term"]
    work = work[:o["start"]] + term + work[o["end"]:]
    delta = len(term) - (o["end"] - o["start"])
    issues = [x for k, x in enumerate(issues) if k != idx]
    issues = [dict(x, start=x["start"] + delta, end=x["end"] + delta) if x["start"] > o["start"] else x
              for x in issues]
    bad = [x for x in issues if work[x["start"]:x["end"]] != x["word"]]
    if bad:
        raise AssertionError(f"offset drift after replacing {o['word']!r}: {bad[:1]}")
    applied += 1
check(applied >= 2, f"{applied} sequential replacements, offsets valid throughout")
check("विभाग" in work, "replacement actually landed in the text")

# ── things that must NOT be flagged (noise control) ─────────────────────────
r = sc.find_issues("Order No. ESTB-107/36/2025-FINANCE dated 27-07-2026 issued today")
check(r["total"] == 0, "pure Latin/numeric text produces no flags")
check(sc.find_issues("")["total"] == 0, "empty text handled")
check(sc.find_issues("के का है में")["total"] == 0, "short particles below MIN_WORD_LEN skipped")

# ── caps and page hints ─────────────────────────────────────────────────────
r = sc.find_issues("िवभाग " * 500, max_issues=10)
check(r["truncated"] is True and r["total"] == 10, "max_issues caps the payload")
check(r["distinct_words"] == 1, "repeated word computes suggestions once")

r = sc.find_issues("िवभाग", page_scores=[
    {"page_number": 1, "ocr_score": 0.42, "source": "sarvam"},
    {"page_number": 2, "ocr_score": 0.91, "source": "docling"},
])
check([p["page"] for p in r["low_confidence_pages"]] == [1],
      "only pages below the confidence floor are reported")

print(f"\nALL {len(PASSED)} SPELLCHECK TESTS PASSED")
