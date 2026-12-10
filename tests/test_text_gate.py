"""Tests for the text-layer quality gate in core/01_preprocessing/ocr_scanned.py.

Run:  uv run python tests/test_text_gate.py

This gate decides whether a PDF's embedded text is trusted or the page is sent to OCR,
and getting it wrong is expensive in one direction only: OCR'ing a clean PDF costs
time, while keeping damaged text corrupts the index permanently and invisibly. These
cases pin the two real-world failure modes found on the CG government corpus, both of
which the gate originally passed:

  1. BROKEN ENCODING (PyMuPDF)  — Mangal subset fonts with an incomplete ToUnicode
     CMap. Conjuncts come back as raw glyph IDs, i.e. C0 control characters:
     "छत्तीसगढ़" -> "छ\\x02ीसगढ़". Scored "clean Devanagari (67%)" and was kept.

  2. DROPPED CONJUNCTS (pdftotext) — the same PDFs read by poppler, which discards the
     unmapped glyphs instead: "छत्तीसगढ़" -> "छ ीसगढ़". Zero control characters, so the
     check for (1) does not see it. What remains is structurally impossible Devanagari:
     matras stranded at the start of a token.

Pure functions — no PDF, no OCR, no network.
"""
from importlib import import_module
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))

o = import_module("01_preprocessing.ocr_scanned")

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


CLEAN_HI = ("यह एक सामान्य परिपत्र है। छत्तीसगढ़ शासन वित्त विभाग द्वारा जारी किया गया है। "
            "समस्त अधिकारियों को सूचित किया जाता है कि निर्देशों का पालन करें। ") * 4
CLEAN_EN = ("The government of the state has issued this notice for the general public. "
            "This document describes the procedure to be followed by every office. ") * 6

# ── 1. broken font encoding (control characters) ────────────────────────────
broken = "छ\x02ीसगढ़ शासन\nिव\x02 िवभाग\nमं\x0fालय\n\x19मांक ESTB-107/36/2025-FINANCE\n" + CLEAN_HI
ok, why = o.text_quality(broken, 1)
check(ok is False, "control-char text layer is rejected")
check("control char" in why, f"reason names the control characters ({why!r})")

# ── 2. dropped conjuncts (no control chars, orphaned matras) ────────────────
dropped = ("छ ीसगढ़ शासन िव िवभाग मं ालय महानदी भवन नवा रायपुर अटल नगर ित संचालक "
           "संचालनालय छ ीसगढ़ रा य संपरी ा इ ावती भवन िवषय अनंितम पदम सूची जारी")
check(sum(1 for c in dropped if ord(c) < 0x20 and c not in "\t\n\r") == 0,
      "the dropped-conjunct sample genuinely has NO control chars (so check 1 cannot catch it)")
ok, why = o.text_quality(dropped, 1)
check(ok is False, "dropped-conjunct text layer is rejected")
check("dropped conjuncts" in why, f"reason names the dropped conjuncts ({why!r})")

# ── 3. clean text must still be kept (the expensive false positive) ─────────
check(o.text_quality(CLEAN_HI, 1)[0] is True, "clean Devanagari is still kept")
check(o.text_quality(CLEAN_EN, 1)[0] is True, "clean English is still kept")
check(o.text_quality(CLEAN_HI.replace(" ", "\t", 5) + "\n\n\n", 1)[0] is True,
      "tabs and newlines are not mistaken for control junk")

# ── 4. the orphan-matra heuristic itself ────────────────────────────────────
check(o._orphan_matra_ratio(CLEAN_HI) == 0.0, "real Hindi has no orphaned matras")
check(o._orphan_matra_ratio(dropped) > 0.02, "damaged Hindi has many orphaned matras")
check(o._orphan_matra_ratio(CLEAN_EN) == 0.0, "English scores 0 (no Devanagari to judge)")
check(o._orphan_matra_ratio("छत्तीसगढ़ ीसगढ़") == 0.0,
      "too little Devanagari to judge returns 0 rather than a spurious hit")

# ── 5. pre-existing behaviour must not regress ──────────────────────────────
check(o.text_quality("", 1)[0] is False, "empty text rejected")
check(o.text_quality("short", 1)[0] is False, "too little text rejected")
check(o.text_quality("x" * 200, 5)[0] is False,
      "text far too short for its page count is treated as image-only")

# ════════════════════════════════════════════════════════════════════════════
# Page gate for OCR output (core/02_optimization/text_gate.py: clean_page / assess_page).
# Every case below is a pattern seen while calibrating on ~13,800 real pages of
# the fg/fg2 corpus — Sarvam's and EasyOCR's output — or is the engine's known
# failure mode. They pin both directions: junk must not reach the index, and real
# content (lists, tables, names, abbreviations) must not be thrown away with it.
# ════════════════════════════════════════════════════════════════════════════
tg = import_module("02_optimization.text_gate")

TAMIL = "அன்புடைமை ஆன்ற குடிப்பிறத்தல் இவ்விரண்டும் பண்புடைமை என்னும் வழக்கு."
KRUTI = "fooldk lhu dj ;g ,d lkekU; ifji= gS NRrhlx< 'kklu foRr foHkkx }kjk tkjh fd;k x;k gS"

# ── repairs: cut the bad span, keep the page ────────────────────────────────
v = tg.assess_page(CLEAN_EN + "\n" + TAMIL + "\n" + CLEAN_EN)
check(v.status == "ok" and "அன்பு" not in v.text and "procedure" in v.text,
      "a Tamil couplet pasted into an English page (seen from Sarvam) is cut, the page kept")

v = tg.assess_page(CLEAN_EN + "\nWebinar " + ": BUSOPAR " * 400)
check(v.text.count("BUSOPAR") == 1 and "procedure" in v.text,
      "a 400x back-to-back loop (seen from Sarvam) collapses to one copy, real text kept")
check(v.status == "suspect" and v.indexable,
      f"... and the page is flagged for a second read, not rejected ({v.status}: {v.reasons})")

v = tg.assess_page(CLEAN_HI + "\nयह आदेश तत्काल प्रभाव से लागू होगा और सभी विभागों द्वारा पालन किया जाएगाl\n")
check("जाएगा।" in v.text and "जाएगाl" not in v.text, "EasyOCR's danda misread 'है l' is repaired to '।'")

v = tg.assess_page(CLEAN_HI + "\n" + KRUTI + "\n" + CLEAN_HI)
check(v.indexable and "fooldk" not in v.text and "छत्तीसगढ़" in v.text,
      "a Krutidev line inside a Hindi page is dropped, the Hindi kept")

v = tg.assess_page(CLEAN_EN + "\n'-' f 1 - - a r ( t . * i i ~ j 0 . . n\n" + CLEAN_EN)
check(v.status == "ok" and "a r ( t" not in v.text, "an OCR speckle line is dropped")

dist = "\n".join(f"Director, Indian Institute of Information Technology {c}" for c in
                 ("Lucknow", "Kottayam", "Dharwad", "Senapati", "Raichur", "Ranchi", "Nagpur", "Pune"))
v = tg.assess_page("Copy forwarded to:\n" + dist)
check(v.status == "ok" and v.text.count("Director, Indian Institute") == 8,
      "a distribution list (same phrase, different names) is real content: nothing collapsed")

v = tg.assess_page(CLEAN_EN + "\nRemarks\nRemarks\nRemarks\nRemarks\n")
check(v.text.count("Remarks") == 1, "the same line 4x back-to-back collapses to one")

budget = ("मांग संख्या 64 अनुसूचित जाति उपयोजना (आँकड़े हजार रूपयों में)\n\n"
          "| मद | 2023-24 | 2024-25 | 2025-26 |\n|---|---|---|---|\n"
          + "\n".join(f"| योग लघु शीर्ष {k} | 1,98,00,00 | 1,98,00,00 | 1,98,00,00 |" for k in range(101, 109)))
v = tg.assess_page(budget)
check(v.status == "ok" and v.text.count("1,98,00,00") == 24,
      "a budget table repeating the same figures is untouched (numbers are never 'loops')")

staff = "\n".join(f"{i} Kamlesh Banjare kamlesh.banjare{i}@cg.gov.in BCom Raipur 20.03.80 Section Officer, "
                  f"Dt. 05.12.24" for i in range(160, 175))
check(tg.assess_page(staff).status == "ok", "a staff list of names + e-mails is not 'unreadable English'")
check(tg.assess_page(CLEAN_EN + "\nCGST SGST IGST UTGST GSTN HSN\n" + CLEAN_EN).text.count("IGST") == 1,
      "a row of tax abbreviations is not mistaken for legacy-font junk")

mail = ('In-person Singapore Cooperation Programme on "Urban Health Security" from 28th September '
        'to 2nd October, 2026 in Singapore. ANIL KUMAR CHOURASIA Assistant Section Officer, DEA, '
        'Min. Of Finance Thu, 25 Jun 2026 3:11:30 PM +0530 To ' +
        " , ".join(f'"{a}"' for a in ("ash-mohwf", "rohitmathur", "jspc-cpc", "cs-arunachal", "cs-bihar",
                                       "cs-goa", "cs-hp", "cso-meg", "csngl", "js-ship", "chiefsecy",
                                       "cs-jharkhand", "secyugc", "csoficecg")) +
        "\nThe nominations of eligible officers may be forwarded to this office by the due date.")
check(tg.assess_page(mail).status == "ok",
      "an e-mail printout whose recipient list is quoted aliases is not 'unreadable English'")
bench = ("Annexure 13.1 Service Level Benchmark Values under different Category WATER SUPPLY A B C D\n"
         + "".join(f"{k} <= 25 <=50, >25 <=75,>50 >75 Per Capita <= 35 <=70, >35 <=100, >70 >100\n"
                   for k in ("Coverage", "Metering", "Continuity", "Quality and treatment"))
         + "Cost recovery <= 25 <=50, >25 <=75,>50 >75 Collection <=5 <=10,>5 <=20,>10 >20")
check(tg.assess_page(bench).status == "ok", "comparison operators in a benchmark table are not symbol soup")

# ── rejections: nothing indexable survives ──────────────────────────────────
check(tg.assess_page((KRUTI + "\n") * 6).status == "reject", "a page of pure Krutidev junk is rejected")
check(tg.assess_page(broken * 3).status == "reject", "control-character text is rejected")
check(tg.assess_page((dropped + "\n") * 4).status == "reject", "dropped-conjunct Hindi is rejected")
v = tg.assess_page("")
check(v.status == "blank" and not v.indexable, "no text and no ink: blank")
v = tg.assess_page("", ink_ratio=0.02)
check(v.status == "reject" and "ink" in v.reasons[0],
      "no text but the page has ink: rejected (so it is re-read), never 'blank'")

# ── legacy-font page flag (future Krutidev->Unicode conversion candidates) ───
mixed = ("सारणी क्र. 2.20 U;ln 'hil Xle ipl;rii dh I[;h ftlghiu offr dj villjhi\n"
         "बस्तर अ दरभा 2 2 100 27 100\nबस्तर ब) जिगदलपुर 42 42 100 42 100\n" * 3
         + "वर्ष 1998-99 में ijk-LFkkvk dk dy jktLo ikFked {k= d Hkk-km-का 400% था")
check(tg.legacy_font_signature(mixed), "Krutidev words inside a Hindi page are recognised")
check(not tg.legacy_font_signature(CLEAN_EN + " The State's budget and the Department's order."),
      "ordinary English (possessives included) is not flagged as legacy-font")
v = tg.assess_page(mixed)
check(v.stats["repairs"].get("legacy_font") and "जिगदलपुर" in v.text and "ikFked" not in v.text,
      "legacy-font junk words are stripped; Hindi names and figures stay")

# ── document outcome ────────────────────────────────────────────────────────
ok_v, bad_v, blank_v = tg.assess_page(CLEAN_HI), tg.assess_page((KRUTI + "\n") * 6), tg.assess_page("")
check(tg.assess_document([ok_v, bad_v, blank_v])[0] == "partial", "one good + one junk page: partial")
check(tg.assess_document([bad_v, blank_v])[0] == "failed", "no good page: failed")
check(tg.assess_document([blank_v, blank_v])[0] == "blank", "no text anywhere: blank")

# ── a looping model output never takes long ─────────────────────────────────
# 2026-10-10: one page whose output looped into blank lines sat for hours in the
# |---| pattern (cubic backtracking) and, holding the GIL, froze the whole OCR run.
# The full page path (vlm_ocr: normalize -> tables -> gate) on 60,000 characters of
# each loop shape must finish in seconds; the old code needed 36 s for just 2,000
# newlines, and hours for this size.
import time                                                  # noqa: E402
vlm_ocr = import_module("01_preprocessing.vlm_ocr")
tg.assess_page("warm the word lists up")
n = 60000
loops = {"newlines": "\n" * n, "space-newline": " \n" * (n // 2), "nbsp-newline": " \n" * (n // 2),
         "spaces": " " * n, "pipe rows": "|  |  |  |\n" * (n // 11), "rule rows": "|---|---|\n" * (n // 10),
         "rule then x": "|---|---|\n" * (n // 10) + "x", "underscores": "_" * n, "dots": "1." * (n // 2),
         "open <td": "<td " * (n // 4), "open <!--": "<!-- " * (n // 5), "at signs": "@ " * (n // 2),
         "lt signs": "< " * (n // 2), "bullets": "\n- " * (n // 3), "fences": "```\n" * (n // 4),
         "hindi": "सामान्य प्रशासन विभाग " * (n // 22), "hindi lines": "क\n\n" * (n // 3)}
slowest = (0.0, "")
for name, s in loops.items():
    t0 = time.perf_counter()
    raw = vlm_ocr.normalize_output(s)
    legacy = tg.legacy_font_signature(raw)
    text, _tables = vlm_ocr.extract_tables(raw, 1, strip_legacy=legacy)
    tg.assess_page(text, ink_ratio=0.05, finish_reason="length", strip_legacy=legacy)
    slowest = max(slowest, (time.perf_counter() - t0, name))
check(slowest[0] < 8, f"every looping output of {n:,} characters is handled in seconds "
                      f"(slowest: {slowest[1]}, {slowest[0]:.1f} s)")
# 64 OCR workers reaching the cold word lists at once: built once, not 64 times
# (2026-10-11: the 64 parallel builds kept the first page from finishing for 15+ min)
import threading                                             # noqa: E402
tg._lex_cache.clear(); tg._ngram_cache.clear()
errs, statuses = [], []
def _page_check():
    try:
        statuses.append(tg.assess_page(CLEAN_HI).status)
    except Exception as e:                                   # noqa: BLE001
        errs.append(repr(e))
t0 = time.perf_counter()
ts = [threading.Thread(target=_page_check) for _ in range(64)]
[t.start() for t in ts]; [t.join() for t in ts]
check(not errs and set(statuses) == {"ok"} and time.perf_counter() - t0 < 20,
      f"64 threads on cold word lists: one build, no errors ({time.perf_counter() - t0:.1f} s)")
check(tg.is_table_rule("| --- | :---: |") and tg.is_table_rule("|---|---|") and tg.is_table_rule("  ----- ")
      and not tg.is_table_rule("| a | b |") and not tg.is_table_rule("--- x"),
      "table rules are still recognised line by line")

print(f"\nALL {len(PASSED)} TEXT-GATE TESTS PASSED")
