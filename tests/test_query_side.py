"""Query side (step 4: query_plan, catalogue) and table counts (step 5: table_query).

Run:  uv run python tests/test_query_side.py
"""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))
import catalogue          # noqa: E402
import query_plan as qp   # noqa: E402
import table_query as tq  # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


def main():
    # ── reading the question ─────────────────────────────────────────────────
    cases = {
        "GAD ke published reports kaun se hain?": "catalogue",
        "CHiPS latest notifications kya hain?": "catalogue",
        "सामान्य प्रशासन विभाग के नवीनतम परिपत्र कौन से हैं?": "catalogue",
        "civil list kya hoti hai?": "general",
        "seniority list me kaun se details hote hain?": "general",
        "2026-27 का कुल बजट कितने रुपये का है?": "number",
        "Durg domicile ke kitne Section Officers hain?": "count",
        "अनुकंपा नियुक्ति के लिए पात्रता क्या है?": "general",
        # 2026-10-10 misroutes: a budget-document list was read as an amount question;
        # "which documents are NEEDED" and "what are all the rules" as document lists
        "2025-26 के बजट दस्तावेज़ कौन से हैं?": "catalogue",
        "अनुकंपा नियुक्ति के लिए कौन से दस्तावेज़ चाहिए": "general",
        "anukampa niyukti ke liye kaun se documents chahiye": "general",
        "What are all the rules for transfer?": "general",
        "सभी परिपत्र दिखाएं": "catalogue",
        "परिपत्रों की सूची दें": "catalogue",
        "कौन सी अधिसूचनाएं जारी हुईं": "catalogue",
        "स्वास्थ्य विभाग का बजट कितना है": "number",
    }
    wrong = {q: (qp.plan(q).intent, want) for q, want in cases.items() if qp.plan(q).intent != want}
    check(not wrong, f"intents of the demo questions -> {wrong or 'all right'}")
    p = qp.plan("E&IT department ka budget 2025-26 me kitna hai?")
    check(p.years == ["2025-2026"] and p.intent == "number", "fiscal year read from the question")
    check(not qp.plan("आवेदन से पहले क्या करना होगा").history and qp.plan("पहले क्या नियम था").history,
          "'before applying' is not a history question; 'what was the rule before' is")
    pl23 = qp.plan("2023 ke transfer orders")
    check(qp.score_factor(pl23, {"issue_date": "2023-05-01"}) > qp.score_factor(pl23, {"issue_date": "2021-05-01"}),
          "a plain year in the question lifts documents issued that year")
    check("organisation" not in qp.plan("मुख्यमंत्री अधोसंरचना मिशन क्या है?").topics,
          "'अधोसंरचना' is not the topic 'संरचना' (no match inside a Devanagari word)")
    check(qp.plan("Durg domicile ke kitne Section Officers hain?").districts == ["दुर्ग"], "district from Latin script")

    # ── ranking: what the question states lifts, superseded sinks ────────────
    pl = qp.plan("2026-27 में पूंजीगत व्यय कितना है?")
    base = qp.score_factor(pl, {})
    match = qp.score_factor(pl, {"fiscal_years": ["2026-2027"], "primary_year": "2026-2027",
                                 "chunk_type": "table_rows"})
    other_year = qp.score_factor(pl, {"fiscal_years": ["2019-2020"]})
    old = qp.score_factor(pl, {"status": "superseded"})
    check(match > base > other_year > 0 and 0 < old < base,
          f"matching year + table rows lift; another year and superseded sink; nothing reaches 0 "
          f"({match:.2f} > {base:.2f} > {other_year:.2f}; superseded {old:.2f})")
    check(qp.score_factor(qp.plan("पुराने स्थानांतरण नियम क्या थे?"), {"status": "superseded"}) == 1.0,
          "a question about history does not sink superseded orders")

    # ── the catalogue ────────────────────────────────────────────────────────
    docs = [
        {"doc_id": "a", "doc_dir": "a", "doc_type": "circular", "title": "परिपत्र अ", "issue_date": "2026-08-01",
         "status": "current", "source_url": "https://x/a.pdf", "order_number": "F-1/2026"},
        {"doc_id": "b", "doc_dir": "b", "doc_type": "circular", "title": "परिपत्र ब", "issue_date": "2026-09-01",
         "status": "superseded", "source_url": "https://x/b.pdf"},
        {"doc_id": "c", "doc_dir": "c", "doc_type": "circular", "title": "परिपत्र स", "issue_date": "2025-01-01",
         "status": "current", "source_url": "https://x/c.pdf"},
        {"doc_id": "d", "doc_dir": "d", "doc_type": "circular", "title": "परिपत्र अ (प्रति)", "issue_date": "2026-08-01",
         "status": "duplicate"},
        {"doc_id": "e", "doc_dir": "e", "doc_type": "order", "title": "आदेश", "issue_date": "2026-10-01",
         "status": "current"},
        {"doc_id": "f", "doc_dir": "f", "doc_type": "circular", "title": "202600323_001", "title_source": "filename",
         "listing": {"title": "स्वतंत्रता दिवस निर्देश"}, "issue_date": "2026-08-13", "status": "current"},
    ]
    hits = catalogue.find(qp.plan("नवीनतम परिपत्र कौन से हैं?"), docs)
    check([h["doc_id"] for h in hits] == ["f", "a", "c", "b"],
          f"circulars only, newest first, current before replaced, no duplicates -> {[h['doc_id'] for h in hits]}")
    check(catalogue.display_title(docs[5]) == "स्वतंत्रता दिवस निर्देश",
          "a document without a readable title is shown by the department's own label, not its file name")
    tmp = Path(tempfile.mkdtemp(prefix="cat_"))
    (tmp / "doc_metadata.json").write_text(json.dumps({"documents": {d["doc_id"]: d for d in docs}}), encoding="utf-8")
    out = catalogue.answer("नवीनतम परिपत्र कौन से हैं?", tmp)
    check(out.startswith("मिले दस्तावेज़ (4, नवीनतम पहले)") and "क्र. F-1/2026, 01.08.2026" in out
          and "[लिंक](https://x/a.pdf)" in out and "अधिक्रमित" in out,
          "catalogue answer: dated list with order numbers, links, replaced marked")
    check(catalogue.answer("अनुकंपा नियुक्ति के लिए पात्रता क्या है?", tmp) is None,
          "a question that is not a catalogue question gets no catalogue answer")
    check(catalogue.answer("अनुकंपा नियुक्ति के लिए कौन से दस्तावेज़ चाहिए", tmp) is None,
          "'which documents are needed' gets no document list (it asks what to attach)")
    lists = docs + [{"doc_id": "g", "doc_dir": "g", "doc_type": "list", "title": "स्थानांतरण सूची",
                     "issue_date": "2026-09-09", "status": "current"}]
    ids = [h["doc_id"] for h in catalogue.find(qp.plan("परिपत्रों की सूची दें"), lists, question="परिपत्रों की सूची दें")]
    check("g" not in ids and "a" in ids, "'परिपत्रों की सूची' lists circulars, not documents of the type 'list'")

    # ── table counts ─────────────────────────────────────────────────────────
    check(tq.safe_sql("SELECT COUNT(*) FROM t WHERE c3 LIKE '%Durg%'") is not None, "a plain SELECT on t passes")
    for bad in ("DROP TABLE t", "SELECT * FROM t; DELETE FROM t", "SELECT * FROM sqlite_master",
                "SELECT * FROM t JOIN other ON 1", "PRAGMA table_info(t)"):
        check(tq.safe_sql(bad) is None, f"refused: {bad}")
    stage2 = Path(tempfile.mkdtemp(prefix="tq_"))
    (stage2 / "civ").mkdir()
    (stage2 / "civ" / "structured.md").write_text(
        "<!-- Page 1 -->\n\nCivil List SAS\n\n| S.N. | Name | Domicile District | Present Post |\n|---|---|---|---|\n"
        "| 1 | Saumya | Korba | Deputy Secretary |\n| 2 | Aarti | Durg | Section Officer |\n"
        "| 3 | Ramesh | Durg | Section Officer |\n| 4 | Sita | Raipur | Section Officer |\n"
        "| 5 | Mohan | Durg | Under Secretary |\n", encoding="utf-8")
    hit = {"point": SimpleNamespace(id=1, payload={"chunk_type": "table_rows", "source": "civ",
                                                   "table_id": "p1-t1", "table_group": "p1-t1"})}
    asked = []

    def fake_chat(system, user):
        asked.append(user)
        return json.dumps({"answerable": True,
                           "sql": "SELECT COUNT(*) FROM t WHERE c3 LIKE '%Durg%' AND c4 LIKE '%Section%'"})

    ev = tq.evidence("Durg domicile ke kitne Section Officers hain?", [hit], stage2, fake_chat,
                     lambda d: ("Civil List SAS", None))
    text = ev["point"].payload["text"] if ev else ""
    check(ev is not None and "Result: 2" in text and "Aarti" in text and "Ramesh" in text and "Mohan" not in text,
          "count question: the table is loaded, the model's SELECT runs, the count and the rows counted are evidence")
    check("c3: Domicile District" in asked[0] and "Rows in the table: 5" in asked[0],
          "the model is shown the column meanings and the table size, not the whole table")
    none = tq.evidence("q", [hit], stage2, lambda s, u: json.dumps({"answerable": False, "sql": ""}),
                       lambda d: ("x", None))
    check(none is None, "a table that cannot answer gives no passage (the normal passages still answer)")
    evil = tq.evidence("q", [hit], stage2, lambda s, u: json.dumps({"answerable": True, "sql": "DROP TABLE t"}),
                       lambda d: ("x", None))
    check(evil is None, "a forbidden statement from the model is never run")

    # documents left out of the search index (OCR by another model) are not listed
    root = Path(tempfile.mkdtemp())
    (root / "doc_metadata.json").write_text(json.dumps({"documents": {
        k: {"doc_dir": k, "title": k} for k in ("by32b", "by8b", "web")}}), encoding="utf-8")
    check(len(catalogue.records(root)) == 3, "without a registry every record is listed")
    (root / "documents.json").write_text(json.dumps({"documents": [
        {"doc_dir": "by32b", "indexed": True}, {"doc_dir": "by8b", "indexed": False},
        {"doc_dir": "web", "indexed": True}]}), encoding="utf-8")
    check(sorted(r["doc_dir"] for r in catalogue.records(root)) == ["by32b", "web"],
          "the catalogue lists only documents the search index holds")
    sys.path.insert(0, str(REPO / "scripts"))
    import ingest_corpus as ic
    for name, side in (("a", {"engine": "vlm", "models": {"primary": {"root": "BIG"}}}),
                       ("b", {"engine": "vlm", "models": {"primary": {"root": "SMALL"}}}),
                       ("c", {"engine": "vlm", "models": {"primary": {}}}), ("w", None)):
        d = root / "stage2" / name
        d.mkdir(parents=True)
        if side is not None:
            (d / f"{name}.pdf_confidence.json").write_text(json.dumps(side), encoding="utf-8")
    check([ic.ocr_model_of(root / "stage2" / n) for n in "abcw"] == ["BIG", "SMALL", "", None],
          "the indexer tells which OCR model read a document (none for a web page)")

    print(f"\nALL {len(PASSED)} QUERY-SIDE TESTS PASSED")


if __name__ == "__main__":
    main()
