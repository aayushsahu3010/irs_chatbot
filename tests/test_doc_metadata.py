"""Rules metadata extractor (core/01_preprocessing/doc_metadata.py) and name lists (core/02_optimization/aliases.py).

Run:  uv run python tests/test_doc_metadata.py

Synthetic texts shaped like the corpus (GAD orders/circulars, GoI circulars, Finance
budget books), including the OCR damage seen there: missing matras ("आदश"),
"कमांक" for "क्रमांक", run-on lines, distribution lists that name every district.
"""
from importlib import import_module
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))
aliases = import_module("02_optimization.aliases")
dm = import_module("01_preprocessing.doc_metadata")

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


STATE_ORDER = """<!-- Page 1 -->

## छत्तीसगढ़ शासन सामान्य प्रशासन विभाग ( अधीक्षण शाखा) मंत्रालय

## महानदी भवन, नवा रायपुर अटल नगर

## //आदश//

क्रमांक एफ 1-2/2026/1-3 नवा रायपुर अटल नगर, दिनांक 14/08/2026

विषयः स्वतंत्रता दिवस समारोह आयोजन के संबंध में निर्देश बाबत्|

संदर्भः विभागीय पत्र क्रमांक एफ 1-1/2025/1-3 दिनांक 10.07.2025

राज्य शासन द्वारा इस विभाग के आदेश क्रमांक एफ 1-9/2024/1-3 दिनांक 05.08.2024 को अधिक्रमित करते हुए निम्नानुसार निर्देश जारी किए जाते हैं। दुर्ग एवं बस्तर जिले में आयोजन होगा।
कृपया दिनांक 20.08.2026 तक जानकारी प्रस्तुत करें।
आवेदन अपूर्ण होने पर निरस्त किया जाएगा।

(हेमंत कुमार पाण्डेय) अवर सचिव छत्तीसगढ़ शासन सामान्य प्रशासन विभाग

प्रतिलिपि
1. कलेक्टर, रायपुर, बिलासपुर, कोरबा, सुकमा
"""

GOI_CIRCULAR = """<!-- Page 1 -->

No. A-12034/1/2026-Estt.(B) Government of India Ministry of Personnel, Public Grievances and Pensions
Department of Personnel & Training

North Block, New Delhi, Dated the 11th May, 2026

## CIRCULAR

Subject: Filling up of one post of Director on deputation basis in the Ministry.

The undersigned is directed to say that applications should reach latest by 30.06.2026.
"""

BUDGET = """<!-- Page 1 -->

## मांग संख्या 26 संस्कृति विभाग अनुपूरक अनुदान 2025-26

(राशि करोड़ में)

| मद | 2025-26 बजट अनुमान |
|---|---|
| राजस्व | 26,500.00 |
"""


def main():
    # ── dates ────────────────────────────────────────────────────────────────
    got = [d for _, _, d in dm.find_dates("दिनांक 15 अगस्त, 2026 और 14/08/2026, Dated the 11th May, 2026; "
                                           "September 04, 2017; 61/09/2023")]
    check(got == [date(2026, 8, 15), date(2026, 8, 14), date(2026, 5, 11), date(2017, 9, 4)],
          f"dates: Hindi month, numeric, English both orders; day 61 rejected -> {got}")
    check(dm.sane(date(2071, 1, 1), 2026) is None and dm.sane(date(2026, 1, 1), 2026),
          "an OCR-garbled year after the fetch year is dropped")

    # ── order numbers ────────────────────────────────────────────────────────
    num, _ = dm.find_order_number(dm.prep(STATE_ORDER))
    check(num == "एफ 1-2/2026/1-3", f"Hindi order number after क्रमांक -> {num!r}")
    num, _ = dm.find_order_number("कमांक 378/817/2023/स्था. चार नवा रायपुर, दिनांक 01/09/2023")
    check(num == "378/817/2023/स्था. चार", f"OCR'd 'कमांक' still read -> {num!r}")
    num, _ = dm.find_order_number("पृ. क्रमांक 979/817/2023 नवा रायपुर\nफोन 0771-2510923")
    check(num == "979/817/2023", "a copy's number is used when the original's is unreadable")
    num, _ = dm.find_order_number("दिनांक 16-04-2026\n\nESTB-102(1)/4/2024-GAD-8 एतद्द्वारा निम्नलिखित")
    check(num == "ESTB-102(1)/4/2024-GAD-8", f"a stand-alone e-office number -> {num!r}")
    num, _ = dm.find_order_number("No. of posts 07-12 to be filled")
    check(num is None, "'No. of posts 07-12' is not an order number")
    check(dm.clean_order("12040/26/2018-FTCIIR कैब्रिषट") == "12040/26/2018-FTCIIR",
          "trailing Devanagari after a Latin file number is cut")
    check(dm.norm_order("No. A-12034/1/2026 - Estt") == dm.norm_order("A-12034/1/2026-ESTT"),
          "order numbers compare without spaces/case/keyword")

    # ── subject, references, links ───────────────────────────────────────────
    t = dm.prep(STATE_ORDER)
    check(dm.find_subject(t) == "स्वतंत्रता दिवस समारोह आयोजन के संबंध में निर्देश बाबत्",
          "subject line read up to the references, trailing danda stripped")
    refs = dm.find_references(t)
    check(len(refs) == 1 and refs[0]["date"] == "2025-07-10" and refs[0]["order_number"] == "एफ 1-1/2025/1-3",
          f"reference: order number + date -> {refs}")
    links = dm.find_links(t)
    check(len(links["supersedes"]) == 1 and links["supersedes"][0]["order_number"] == "एफ 1-9/2024/1-3"
          and links["supersedes"][0]["date"] == "2024-08-05" and "अधिक्रमित" in links["supersedes"][0]["evidence"],
          "supersedes: the earlier order's number + date, with the sentence as evidence")
    check(all("आवेदन" not in l["evidence"] for l in links["supersedes"]),
          "'आवेदन … निरस्त किया जाएगा' (no order named) is not a supersession")

    # ── office, scope, signatory ─────────────────────────────────────────────
    office, section, scope = dm.find_office(t[:3000])
    check(office == "सामान्य प्रशासन विभाग" and scope == "state" and section == "अधीक्षण शाखा",
          f"state office + section -> {office}, {section}, {scope}")
    office, _, scope = dm.find_office(dm.prep(GOI_CIRCULAR))
    check(scope == "central" and office and office.startswith("Ministry of Personnel"),
          f"GoI letterhead -> central, ministry -> {office}, {scope}")
    sig = dm.find_signatory(t)
    check(sig == {"name": "हेमंत कुमार पाण्डेय", "post": "अवर सचिव"}, f"signatory, post on the same line -> {sig}")

    # ── years, units, deadlines ──────────────────────────────────────────────
    fy = dm.fiscal_years("2025-26, 2025-2026, 2024-25 और 2023-08 (not a year)")
    check(fy == {"2025-2026": 2, "2024-2025": 1}, f"fiscal years normalised, non-consecutive ignored -> {dict(fy)}")
    check(dm.find_units("(राशि करोड़ में)")[:3] == ("crore", "राशि करोड़ में", "high"), "unit: (राशि करोड़ में)")
    check(dm.find_units("(Rs. in lakh)")[0] == "lakh", "unit: (Rs. in lakh)")
    u = dm.find_units("(राशि करोड़ में) … (हजार रुपये में)")
    check(u[0] is None and u[2] == "mixed" and u[3] == ["crore", "thousand"], "two units -> no single unit")
    check(dm.find_units("कुल 26 लाख रुपये का प्रावधान")[0] is None, "an amount is not a unit statement")
    ld = dm.find_last_date(t, date(2026, 8, 14), 2026)
    check(ld == date(2026, 8, 20), f"last date from 'दिनांक … तक … प्रस्तुत' -> {ld}")
    ld = dm.find_last_date(dm.prep(GOI_CIRCULAR), date(2026, 5, 11), 2026)
    check(ld == date(2026, 6, 30), f"last date from 'latest by' -> {ld}")

    # ── doc type ─────────────────────────────────────────────────────────────
    kw = dict(source_type="pdf", url="https://gad.cg.gov.in/statecirculars/x.pdf", subject="")
    check(dm.doc_type(title="", head=t, **kw)[0] == "order", "printed '//आदश//' (OCR) -> order")
    check(dm.doc_type(title="Filling up of one post of Director on deputation basis",
                      head=GOI_CIRCULAR, **kw)[0] == "vacancy_notice", "deputation vacancy beats the printed CIRCULAR")
    check(dm.doc_type(title="x", head="नमस्कार", source_type="pdf", subject="",
                      url="https://gad.cg.gov.in/Circulardocs/2011/1.pdf", listing_kind="circular")[0] == "circular",
          "the listing column says circular")
    check(dm.doc_type(title="मांग संख्या 26", head=BUDGET, subject="", source_type="pdf",
                      url="https://finance.cg.gov.in/budget_doc/2025-2026/Supplementry/d-26.pdf")[0] == "budget_table",
          "budget_doc URL -> budget_table")
    check(dm.doc_type(title="", head="", subject="", source_type="web", url="https://x/about.aspx")[0] == "web_page",
          "web page")
    check(dm.site_section("https://gad.cg.gov.in/RTI.aspx?action=rti") == "rti", "site section from the URL")

    # ── listing rows ─────────────────────────────────────────────────────────
    gad = {"cells": ["1", "No 12/40/2026-BPC&T", "27/08/2026", "MoF/DoEA(BPC&T)", "In-person Singapore Programme",
                     "23/11/2026 - 27/11/2026", "03/09/2026", "TRAINING"],
           "headers": ["क्रमांक", "सर्कुलर नंबर", "दिनांक", "द्वारा", "विषय", "अवधि", "अंतिम दिनांक", "प्रकार"],
           "anchor": "No 12/40/2026-BPC&T"}
    r = dm.read_row(gad)
    check(r["title"] == "In-person Singapore Programme" and r["order_number"] == "12/40/2026-BPC&T"
          and r["date"] == date(2026, 8, 27) and r["last_date"] == date(2026, 9, 3)
          and r["issued_by"] == "MoF/DoEA(BPC&T)" and r["category"] == "TRAINING" and r["kind"] == "circular",
          f"GAD listing row read by column -> {r}")
    fin = {"cells": ["2", "List of State Finance Service officers (Transfer) ( 6 )", "18-08-2026", "Download"],
           "headers": [], "anchor": "Download"}
    r = dm.read_row(fin)
    check(r["title"] == "List of State Finance Service officers (Transfer) ( 6 )" and r["date"] == date(2026, 8, 18),
          f"headerless row: longest text cell = title, the date cell = date -> {r['title']}, {r['date']}")
    sup = {"cells": ["", "All Scheme, All Books And Schedule", "All Scheme All Book Schedule"],
           "headers": ["Demand No.", "Description", "Downloads"], "anchor": "All Book Schedule"}
    r = dm.read_row(sup)
    check(r["title"] == "All Scheme, All Books And Schedule — All Book Schedule",
          f"one row, several files: the link text tells them apart -> {r['title']}")

    # ── name lists ───────────────────────────────────────────────────────────
    d = aliases.find("उत्तर बस्तर कांकेर, बस्तर, दुर्गा पूजा, दुर्ग, Durg, जांजगीर - चांपा", "district")
    check(d == {"kanker": 1, "bastar": 1, "durg": 2, "janjgir_champa": 1},
          f"districts: longest name wins, 'दुर्गा' is not दुर्ग, Latin + spaced hyphen -> {d}")
    check(aliases.find("अवर सचिव और सचिव", "post") == {"under_secretary": 1, "secretary": 1},
          "posts: 'अवर सचिव' is not also 'सचिव'")
    check(aliases.find("E&IT department", "department") == {"eit": 1}, "department abbreviation")

    # ── a whole document ─────────────────────────────────────────────────────
    tmp = Path(tempfile.mkdtemp(prefix="docmeta_"))
    doc = {"id": "d1", "doc_dir": "abc", "source_url": "https://gad.cg.gov.in/statecirculars/year2026/a.pdf",
           "source_type": "pdf", "text_source": "ocr"}
    man = {"fetched_at": "2026-09-01T00:00:00Z", "parent_url": "https://gad.cg.gov.in/list.aspx", "sha256": "s1"}
    rec = dm.build_record(doc=doc, manifest=man, row=None, text=STATE_ORDER, doc_dir=tmp)
    check(rec["title"].startswith("स्वतंत्रता दिवस") and rec["title_source"] == "subject_line"
          and rec["doc_type"] == "order" and rec["issue_date"] == "2026-08-14"
          and rec["issue_date_source"] == "text" and rec["order_number"] == "एफ 1-2/2026/1-3"
          and rec["last_date"] == "2026-08-20" and rec["scope"] == "state",
          "state order: title, type, number, date, last date, scope")
    check(rec["entities"]["districts"] == ["दुर्ग", "बस्तर"],
          f"districts from the body only — not the distribution list or the letterhead -> {rec['entities']['districts']}")
    check(rec["entities"]["people"] == [{"name": "हेमंत कुमार पाण्डेय", "post": "अवर सचिव",
                                         "as_of": "2026-08-14", "role": "signatory"}],
          "the signatory is a person with an as-of date")
    # Department websites are not standardised: the document's own text wins; the
    # listing row is kept as evidence and used only where the text agrees or is silent.
    row = {**gad, "listing_url": man["parent_url"]}
    rec2 = dm.build_record(doc={**doc, "id": "d2"}, manifest=man, row=row, text=GOI_CIRCULAR, doc_dir=tmp)
    check(rec2["title"].startswith("Filling up of one post of Director") and rec2["title_source"] == "subject_line"
          and rec2["issue_date"] == "2026-05-11" and rec2["issue_date_source"] == "text"
          and rec2["order_number_source"] == "text" and rec2["scope"] == "central",
          "the document's own subject, date and number win over a disagreeing listing row")
    check(rec2["listing"]["title"] == "In-person Singapore Programme" and rec2["listing"]["agrees_with_text"] < 0.6
          and rec2["listing"]["date"] == "2026-08-27", "the listing row is kept as evidence, with its agreement score")
    no_subject = GOI_CIRCULAR.replace("Subject: Filling up of one post of Director on deputation basis in the Ministry.",
                                      "Programme on Public Administration in Singapore for officers.")
    agreeing = {**row, "cells": [c if c != "In-person Singapore Programme" else "Programme on Public Administration"
                                 for c in row["cells"]]}
    rec2b = dm.build_record(doc={**doc, "id": "d2b"}, manifest=man, row=agreeing, text=no_subject, doc_dir=tmp)
    check(rec2b["title"] == "Programme on Public Administration" and rec2b["title_source"] == "listing",
          "a listing title the document bears out is used when the document has no subject line")
    rec2c = dm.build_record(doc={**doc, "id": "d2c"}, manifest=man, row=row, text="<!-- Page 1 -->\n\nscan",
                            doc_dir=tmp)
    check(rec2c["issue_date"] == "2026-08-27" and rec2c["issue_date_source"] == "listing"
          and rec2c["order_number_source"] == "listing" and rec2c["title"] != "In-person Singapore Programme",
          "an unreadable scan: date and number fall back to the listing (marked), its title is not trusted")
    rec3 = dm.build_record(doc={**doc, "id": "d3", "source_url": "https://finance.cg.gov.in/budget_doc/"
                                "2025-2026/Supplementry/1st%20Supplementry/provision/d-26.pdf"},
                           manifest=man, row=None, text=BUDGET, doc_dir=tmp)
    check(rec3["unit"] == "crore" and rec3["primary_year"] == "2025-2026" and rec3["doc_type"] == "budget_table"
          and rec3["has_tables"], f"budget book: unit, year, type, tables -> {rec3['unit']}, {rec3['primary_year']}")
    rec4 = dm.build_record(doc={**doc, "id": "d4", "source_url": "https://finance.cg.gov.in/budget_doc/2025-2026/x.pdf"},
                           manifest=man, row=None, text=BUDGET + "\nराज्य का गठन दिनांक 01.11.2000 को हुआ।",
                           doc_dir=tmp)
    check(rec4["issue_date"] is None, "a budget book's stray date (state formation) is not its issue date")
    r = dm.read_row({"cells": ["x" * 400], "headers": [], "anchor": "Hindi",
                     "near": "1. गठन विवरण अधिसूचना (22-08-2003) Hindi"})
    check(r["title"] == "1. गठन विवरण अधिसूचना (22-08-2003) Hindi",
          "a layout-table row (a whole page section) gives way to the text around the link")

    # the GPU VM's OCR outputs: the vlm sidecar and tables.json
    vdir = tmp / "vlmdoc"
    vdir.mkdir()
    (vdir / "vlmdoc.pdf_confidence.json").write_text(json.dumps({"engine": "vlm", "pages": [
        {"page_number": 1, "status": "ok", "reasons": []},
        {"page_number": 2, "status": "reject", "reasons": ["legacy font (Krutidev) text"]},
        {"page_number": 3, "status": "ok", "reasons": []}]}), encoding="utf-8")
    (vdir / "tables.json").write_text(json.dumps({"tables": [{"id": "p1-t1"}, {"id": "p3-t1"}]}), encoding="utf-8")
    f = dm.ocr_facts(vdir, "", "vlmdoc")
    check(f == {"pages": 3, "pages_dropped": 1, "legacy_font_pages": [2], "has_tables": True, "n_tables": 2},
          f"vlm OCR outputs: pages, dropped, legacy-font pages, tables -> {f}")

    # ── the GPU VM's OCR format: Markdown letterhead headings, bold labels ───
    vlm_text = """<!-- Page 1 -->

RULE-801/78/2026-GAD-13

# छत्तीसगढ़ शासन
## सामान्य प्रशासन विभाग
### (सूचना का अधिकार प्रकोष्ठ)
#### मंत्रालय
महानदी भवन, नवा रायपुर अटल नगर
क्रमांक RULE-801/78/2026-GAD-13 नवा रायपुर अटल नगर, दि. 14-05-2026

प्रति,
समस्त विभागाध्यक्ष,

**विषय:-** छत्तीसगढ़ राज्य सूचना आयोग के वार्षिक प्रतिवेदन वर्ष 2011 की अनुशंसाओं पर कार्यवाई करने बाबत।

**संदर्भ :-** इस विभाग का पत्र क्रमांक एफ 11-1/2013/आरटीआई/सूअप्र, दिनांक 27.04.2013

विषयांतर्गत संदर्भित पत्रों का अवलोकन करें।
"""
    vr = dm.build_record(doc={**doc, "id": "v1"}, manifest=man, row=None, text=vlm_text, doc_dir=tmp)
    check(vr["subject"].startswith("छत्तीसगढ़ राज्य सूचना आयोग") and vr["title_source"] == "subject_line"
          and vr["issue_date"] == "2026-05-14" and vr["order_number"] == "RULE-801/78/2026-GAD-13"
          and vr["references"][0]["date"] == "2013-04-27",
          "VLM format: bold '**विषय:-**' / '**संदर्भ :-**' read, 'दि.' date next to the number")
    check(vr["doc_type"] != "annual_report",
          "a letter ABOUT an annual report is not typed as the report")
    check(dm.is_letterhead("सामान्य प्रशासन विभाग") and dm.is_letterhead("(सूचना का अधिकार प्रकोष्ठ)")
          and not dm.is_letterhead("3. पात्रता") and not dm.is_letterhead("स्थानांतरण नीति वर्ष 2025"),
          "letterhead headings (department name, cell) are told apart from real sections")

    # ── corpus pass ──────────────────────────────────────────────────────────
    old = dm.build_record(doc={**doc, "id": "old"}, manifest={**man, "sha256": "s9"}, row=None,
                          text=STATE_ORDER.replace("एफ 1-2/2026/1-3", "एफ 1-9/2024/1-3")
                          .replace("14/08/2026", "05/08/2024"), doc_dir=tmp)
    dup = dict(rec, doc_id="dup")
    recs = {"d1": rec, "old": old, "dup": dup}
    for r_ in recs.values():
        r_["_text_hash"] = None
    stats = dm.corpus_pass(recs)
    check(old["status"] == "superseded" and old["superseded_by"] == "d1",
          "the order a later order supersedes is marked superseded, pointing at it")
    check(stats["duplicates"] == 1 and {recs["d1"]["status"], recs["dup"]["status"]} == {"current", "duplicate"},
          "same file bytes -> one current, one duplicate")

    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    # a page of blank lines: aliases._norm re-scanned every whitespace run from each
    # position (quadratic — 36 s for 60,000 blank lines, minutes for a bigger page)
    import time
    t0 = time.perf_counter()
    dm.build_record(doc={"id": "x", "source_url": "https://gad.cg.gov.in/a.pdf", "source_type": "scrape",
                         "doc_dir": "x"}, manifest=None, row=None,
                    text="<!-- Page 1 -->\n" + " \n" * 30000, doc_dir=Path(tempfile.mkdtemp()))
    check(time.perf_counter() - t0 < 8, f"a page of 60,000 blank characters is read in seconds "
                                       f"({time.perf_counter() - t0:.1f} s)")
    # the Gazette's registration line is neither the number nor the date (live GAD bot,
    # 2026-10-12: rules of 2008 / 2014 / 2017 all shown as issued 30.05.2001)
    gz = ("छत्तीसगढ़ राजपत्र\nक्रमांक जी. 2-22-छत्तीसगढ़ गजट/38 सि. से. भिलाई, दिनांक 30-05-2001\n\n"
          "सामान्य प्रशासन विभाग\nअधिसूचना\nनवा रायपुर, दिनांक 20 अक्टूबर 2014\n\nक्रमांक एफ 2-1/2014/1-3\nनियम")
    gnum, gpos = dm.find_order_number(gz)
    check(gnum == "एफ 2-1/2014/1-3" and dm.issue_date(gz, gz, gpos, {}, "", 2026, "notification")[0].isoformat()
          == "2014-10-20", "a Gazette notification: its own number and date, not the registration line's")
    junk = {"headers": ["विषय", "आदेश क्रमांक", "दिनांक"], "cells": ["नीति", "वर्तमान व्यवसाय : तिथि 2024 ____", "05.06.2025"]}
    check(dm.read_row(junk)["order_number"] is None and dm.display_order("क्र एफ 13-8/2012/1-3") == "एफ 13-8/2012/1-3",
          "a listing cell that is not an order number is not taken; 'क्र. क्र' is not shown")
    check(aliases._norm("जांजगीर  -\n चांपा") == "जांजगीर-चांपा" and aliases._norm("a \n b") == "a b",
          "names are still normalised the same way (dash and whitespace)")

    print(f"\nALL {len(PASSED)} DOC-METADATA TESTS PASSED")


if __name__ == "__main__":
    main()
