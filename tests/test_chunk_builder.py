"""Index chunks with metadata (core/chunk_builder.py) — METADATA_LAYER_PLAN.md step 2.

Run:  uv run python tests/test_chunk_builder.py

Word counts stand in for the bge-m3 tokenizer, so no model is loaded.
"""
import json
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))
sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))
import chunk_builder as cb          # noqa: E402
import answer_prompt as ap          # noqa: E402

PASSED = []
count = lambda s: len(s.split())    # noqa: E731


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


REC = {"doc_id": "d1", "doc_dir": "abc", "title": "स्वतंत्रता दिवस समारोह आयोजन के संबंध में निर्देश",
       "doc_type": "circular", "order_number": "एफ 1-2/2026/1-3", "issue_date": "2026-08-14",
       "issuing_office": "सामान्य प्रशासन विभाग", "scope": "state", "status": "current",
       "subject": "स्वतंत्रता दिवस समारोह आयोजन के संबंध में निर्देश", "fiscal_years": ["2026-2027"],
       "primary_year": "2026-2027", "unit": None, "topics": [], "last_date": "2026-08-20",
       "entities": {"districts": ["दुर्ग"]},
       "listing": {"title": "Independence Day 2026 instructions"}}

PARA = "राज्य शासन द्वारा जिलों में समारोह आयोजन हेतु निम्नानुसार निर्देश जारी किए जाते हैं। " * 12

DOC = f"""<!-- Page 1 -->

## छत्तीसगढ़ शासन सामान्य प्रशासन विभाग

## Email ID:- gad@cg.gov.in, Phone No. 0771-2510973

## 1. उद्देश्य

{PARA}

## 2. पात्रता

दुर्ग जिले के अधिकारी पात्र होंगे।

<!-- Page 2 -->

## 3. व्यय (राशि करोड़ में)

| मद | 2025-26 बजट अनुमान | 2025-26 पुनरीक्षित अनुमान | 2026-27 बजट अनुमान |
|---|---|---|---|
| पूंजीगत व्यय | 22,300.00 | 16,300.00 | 26,500.00 |
| राजस्व व्यय | 1,38,196.00 | 1,39,500.00 | 1,45,000.00 |

<!-- Page 3 -->

| ऋण | 8,000.00 | 8,500.00 | 9,100.00 |
| ब्याज | 1,200.00 | 1,150.00 | 1,300.00 |

अंतिम पृष्ठ का पाठ यहाँ है और यह निर्देश तत्काल प्रभाव से लागू होंगे।
"""


def main():
    # ── the context line ─────────────────────────────────────────────────────
    line = cb.context_line(REC, "2. पात्रता")
    check(line == "[परिपत्र · सामान्य प्रशासन विभाग · क्र. एफ 1-2/2026/1-3 · 14.08.2026] "
                  "स्वतंत्रता दिवस समारोह आयोजन के संबंध में निर्देश › 2. पात्रता",
          f"context line: type · office · number · date, title › section -> {line}")
    check("REPLACED" in cb.context_line({**REC, "status": "superseded"}),
          "a superseded document is marked REPLACED, as the answer rules expect")
    check(cb.context_line(None, None, "Budget 2026-27") == "Budget 2026-27",
          "no metadata record: the document's own heading")
    modelled = {**REC, "title": "मॉडल का शीर्षक", "title_source": "model", "_rules": {"title": None}}
    check("मॉडल का शीर्षक" not in cb.context_line(modelled, None, "दस्तावेज़ का अपना शीर्षक")
          and "दस्तावेज़ का अपना शीर्षक" in cb.context_line(modelled, None, "दस्तावेज़ का अपना शीर्षक"),
          "a model-written title never goes into the embedded context line (the document's own heading does)")

    # ── a whole document ─────────────────────────────────────────────────────
    chunks = cb.build_chunks(DOC, REC, count)
    kinds = [c.chunk_type for c in chunks]
    check(kinds[-1] == "doc_card" and chunks[-1].n == "card" and "table_rows" in kinds and "text" in kinds,
          f"text, table rows and one doc card (numbered 'card', outside neighbour expansion) -> {kinds}")
    check([c.n for c in chunks[:-1]] == [str(i) for i in range(1, len(chunks))], "chunks numbered in order")
    check(all(c.tokens <= cb.MAX_TOKENS for c in chunks), "no chunk over the maximum")
    text = [c for c in chunks if c.chunk_type == "text"]
    check(not any("Email" in s or "Phone" in s for c in chunks for s in c.section_path),
          "letterhead lines ('## Email ID… Phone…') are not sections")
    check(all(c.section_path == ["3. व्यय (राशि करोड़ में)"] for c in chunks if 2 in c.pages or 3 in c.pages
              if c.chunk_type == "table_rows"),
          "a heading replaces its sibling in the section path (not '1. उद्देश्य › 3. व्यय')")
    check(not any(c.content.lstrip().startswith("#") for c in chunks), "no markdown heading marks left in the text")
    check(all(c.body.startswith(c.context + "\n\n") for c in chunks), "every chunk starts with its context line")

    rows = [c for c in chunks if c.chunk_type == "table_rows"]
    first = rows[0]
    check("पूंजीगत व्यय — 2025-26 बजट अनुमान: 22,300.00; 2025-26 पुनरीक्षित अनुमान: 16,300.00; "
          "2026-27 बजट अनुमान: 26,500.00" in first.body,
          "a table row with every value under its column name (BE vs RE can't be confused)")
    check("इकाई: करोड़ रुपये" in first.body and "कॉलम: मद | 2025-26 बजट अनुमान" in first.body,
          "the table's unit and column line head the chunk")
    check(first.table["estimate_types"] == ["", "BE", "RE", "BE"]
          and first.table["column_years"] == [None, "2025-2026", "2025-2026", "2026-2027"],
          f"estimate type and year per column -> {first.table['estimate_types']}, {first.table['column_years']}")
    cont = [c for c in rows if c.pages == [3]]
    check(cont and "ऋण — 2025-26 बजट अनुमान: 8,000.00" in cont[0].body
          and cont[0].table["table_group"] == first.table["table_group"] and "जारी" in cont[0].body,
          "page 3's rows continue page 2's table: same group, same header, marked continued")

    # ── tables without a usable header ───────────────────────────────────────
    t = {"id": "p1-t1", "columns": None, "rows": [["कमांक शीर्ष", "2024-2025 लेखा", "2026-2027 अनुमान"],
                                                    ["राजस्व प्राप्तियां", "120290.35", "143000.00"]] +
         [[f"मद {i}", f"{i}.00", f"{i}.50"] for i in range(20)]}
    tc = cb.table_chunks(t, REC, count, [], 1, None)
    check(len(tc) == 2 and all("कॉलम: कमांक शीर्ष | 2024-2025 लेखा | 2026-2027 अनुमान" in c.body for c in tc)
          and "2026-2027 अनुमान: 143000.00" in tc[0].body,
          "an unmarked header row is detected and repeated in every rows chunk")
    poor = {"id": "p1-t2", "columns": ["", "", "राजस्व", "", "", ""],
            "rows": [["", "मतदय", "3,60,00,000", "", "3,60,00,000", ""]]}
    pc = cb.table_chunks(poor, REC, count, [], 1, None)
    check("मतदय | 3,60,00,000" in pc[0].body and "स्तंभ" not in pc[0].body and "कॉलम:" not in pc[0].body,
          "a mostly-unnamed header: plain rows, repeated cells once, no made-up column names")
    check(cb.estimate_type("2025-26 / पुनरीक्षित अनुमान") == "RE" and cb.estimate_type("Actuals 2024-25") == "Actuals",
          "estimate types from column labels")

    # ── the doc card ─────────────────────────────────────────────────────────
    card = chunks[-1].content
    check("दस्तावेज़: स्वतंत्रता दिवस" in card and "क्रमांक: एफ 1-2/2026/1-3" in card and "दिनांक: 14.08.2026" in card
          and "अंतिम तिथि: 20.08.2026" in card and "वेबसाइट पर: Independence Day 2026 instructions" in card,
          "doc card: title, number, date, last date, and the website's own label as a finding aid")

    # ── payload and file ─────────────────────────────────────────────────────
    p = cb.payload(rows[0], REC, doc_id="d1", doc_dir="abc", file="abc/2", suspect_pages={2})
    check(p["chunk_type"] == "table_rows" and p["doc_type"] == "circular" and p["issue_date"] == "2026-08-14"
          and p["order_number"] == "एफ 1-2/2026/1-3" and p["status"] == "current" and p["pages"] == [2]
          and p["table_group"] and p["columns"][0] == "मद" and p["context_line"] == rows[0].context
          and p["chunker"] == cb.CHUNKER_VERSION and p["page_flags"] == ["suspect"],
          "payload: document fields inherited, chunk type, pages, table fields, OCR doubt flag")
    pt = cb.payload(next(c for c in text if "पात्र" in c.content), REC, doc_id="d1", doc_dir="abc", file="f")
    check(pt.get("districts") == ["दुर्ग"], "districts named in the chunk's own text")
    ft = rows[0].file_text("abc")
    check(ft.find("\n---\n") < 400 and ap.chunk_meta(ft)[0] == "2",
          "the chunk file header still parses (Pages:) and ends within 400 chars (clean_chunk_text)")

    # ── switching the context line off (for measuring it) ────────────────────
    saved = cb.CONTEXT_ON
    try:
        cb.CONTEXT_ON = False
        off = cb.build_chunks(DOC, REC, count)
        check(all(c.context == "" and c.content == c.body for c in off)
              and any("उद्देश्य" in c.body for c in off), "CHUNK_CONTEXT=0: bodies are content only, nothing lost")
    finally:
        cb.CONTEXT_ON = saved

    # ── tables.json from the GPU OCR overrides the re-parsed table ───────────
    d = Path(tempfile.mkdtemp(prefix="cbtest_"))
    (d / "tables.json").write_text(json.dumps({"tables": [
        {"id": "p2-t1", "n_cols": 4, "caption": "व्यय का सार", "unit": "lakh", "unit_evidence": "(राशि लाख में)",
         "unit_confidence": "high", "header_rows": [["मद", "BE", "RE", "BE"]], "columns": ["मद", "BE 2025-26",
         "RE 2025-26", "BE 2026-27"], "continues": None, "table_group": "p2-t1", "inherited": []}]}),
        encoding="utf-8")
    vc = [c for c in cb.build_chunks(DOC, REC, count, d) if c.chunk_type == "table_rows"]
    check("तालिका: व्यय का सार · इकाई: लाख रुपये (राशि लाख में)" in vc[0].body and "BE 2026-27: 26,500.00" in vc[0].body,
          "the OCR engine's tables.json caption, unit and columns are used")
    import shutil
    shutil.rmtree(d, ignore_errors=True)

    # a "word" with no space far over the limit (a looped run of dots / underscores)
    # used to recurse until RecursionError — and stop indexing for the whole bot
    for run in ("_" * 30000, "." * 30000, "क" * 30000):
        cs = cb.build_chunks("<!-- Page 1 -->\n" + run, None, lambda s: len(s) // 3)
        check(cs and all(c.tokens <= cb.MAX_TOKENS * 2 for c in cs),
              f"a 30,000-character run with no space is cut into chunks ({run[0]!r}: {len(cs)} chunks)")

    print(f"\nALL {len(PASSED)} CHUNK-BUILDER TESTS PASSED")


if __name__ == "__main__":
    main()
