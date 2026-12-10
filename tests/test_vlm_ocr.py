"""Tests for the local GPU OCR engine (core/01_preprocessing/vlm_ocr.py) and its ocr_scanned wiring.

Run:  uv run python tests/test_vlm_ocr.py

No GPU and no model: a fake OpenAI-compatible server stands in for vLLM. It
answers each request by the SHA-1 of the page image it receives, so every page of
a test PDF gets a scripted model output — a budget table with merged headers, its
continuation on the next page, a looping page the fallback fixes, a blank page, an
image-only page the model cannot read, legacy-font junk. The assertions check what
reaches structured.md / tables.json / the sidecar / OCR_FAILED, which is what the
rest of the pipeline consumes.
"""
from importlib import import_module
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))

import fitz                                                  # noqa: E402
tg = import_module("02_optimization.text_gate")
v = import_module("01_preprocessing.vlm_ocr")

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


HI_PARA = ("यह एक सामान्य परिपत्र है। छत्तीसगढ़ शासन वित्त विभाग द्वारा जारी किया गया है। "
           "समस्त अधिकारियों को सूचित किया जाता है कि निर्देशों का पालन करें। ") * 3
EN_PARA = ("The government of the state has issued this notice for the general public. "
           "This document describes the procedure to be followed by every office. ") * 3
KRUTIDEV = ("fooldk lhu dj ;g ,d lkekU; ifji= gS NRrhlx< 'kklu foRr foHkkx }kjk tkjh "
            "fd;k x;k gS leLr vf/kdkfj;ksa dks lwfpr fd;k tkrk gS fd funsZ'kksa dk ikyu djsa ") * 3

TABLE_P1 = """# मांग संख्या 24 — लोक निर्माण कार्य

सारणी 2.1 राज्य का बजट सारांश
(राशि करोड़ में)

<table>
<thead>
<tr><th rowspan="2">मद</th><th colspan="2">2025-26</th><th>2026-27</th></tr>
<tr><th>बजट अनुमान</th><th>पुनरीक्षित अनुमान</th><th>बजट अनुमान</th></tr>
</thead>
<tbody>
<tr><td>राजस्व प्राप्तियां</td><td>1,25,000.00</td><td>1,31,500.50</td><td>1,40,200.00</td></tr>
<tr><td>पूंजीगत व्यय</td><td>22,300.00</td><td>16,300.00</td><td>26,500.00</td></tr>
<tr><td rowspan="2">ऋण</td><td>8,000.00</td><td>8,500.00</td><td>9,100.00</td></tr>
<tr><td>1,200.00</td><td>1,150.00</td><td>1,300.00</td></tr>
</tbody>
</table>
"""

TABLE_P2 = """<table>
<tr><td>राजकोषीय घाटा</td><td>14,000.00</td><td>15,200.00</td><td>16,800.00</td></tr>
<tr><td>कुल व्यय</td><td>1,47,000.00</td><td>1,52,000.00</td><td>1,72,000.00</td></tr>
</table>

""" + HI_PARA

LOOP = ": BUSOPAR " * 400


# ── fake vLLM ────────────────────────────────────────────────────────────────
class Fake:
    responses: dict = {}          # (model, image sha1[, "sampled"]) -> (content, finish_reason)
    calls: list = []
    lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.endswith("/models"):
            return self._send(200, {"data": [{"id": "primary-model"}, {"id": "fallback-model"}]})
        self._send(404, {})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        url = req["messages"][0]["content"][0]["image_url"]["url"]
        img = base64.b64decode(url.split(",", 1)[1])
        sha = hashlib.sha1(img).hexdigest()
        model = req["model"]
        sampled = (req.get("temperature") or 0) > 0          # the loop re-read samples
        with Fake.lock:
            Fake.calls.append((model, sha, sampled))
        content, finish = (Fake.responses.get((model, sha, "sampled")) if sampled else None)             or Fake.responses.get((model, sha), ("", "stop"))
        self._send(200, {"model": model, "choices": [{
            "message": {"role": "assistant", "content": content},
            "finish_reason": finish,
            "logprobs": {"content": [{"token": "x", "logprob": -0.05}, {"token": "y", "logprob": -0.10}]},
        }], "usage": {"completion_tokens": len(content) // 3}})


def start_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1"


def make_pdf(path: Path, pages: list[str]):
    """One page per entry: 'blank', 'ink' (a big black box, no text), or text."""
    doc = fitz.open()
    for spec in pages:
        page = doc.new_page(width=595, height=842)
        if spec == "ink":
            page.draw_rect(fitz.Rect(60, 60, 535, 600), color=(0, 0, 0), fill=(0, 0, 0))
        elif spec != "blank":
            page.insert_text((72, 100), spec, fontsize=14)
        doc.save if False else None
    doc.save(str(path))
    doc.close()


def script(pdf: Path, settings: v.OcrSettings, per_page: list[tuple]):
    """per_page: [(primary_output, primary_finish, fallback_output), ...]"""
    for i, (p_out, p_fin, f_out) in enumerate(per_page):
        img_p, _ = v.render_page(pdf, i, settings.primary_render)
        img_f, _ = v.render_page(pdf, i, settings.fallback_render)
        Fake.responses[("primary-model", hashlib.sha1(img_p).hexdigest())] = (p_out, p_fin)
        Fake.responses[("fallback-model", hashlib.sha1(img_f).hexdigest())] = (f_out, "stop")


def settings_for(url: str) -> v.OcrSettings:
    os.environ.update({"OCR_VLM_URL": url, "OCR_VLM_MODEL": "primary-model",
                       "OCR_VLM_FALLBACK_MODEL": "fallback-model", "OCR_VLM_CONCURRENCY": "4"})
    os.environ.pop("OCR_VLM_FALLBACK_URL", None)
    return v.OcrSettings.from_env()


# ═════════════════════════════════════════════════════════════════════════════
# 1. pure functions
# ═════════════════════════════════════════════════════════════════════════════
text, tables = v.extract_tables(v.normalize_output(TABLE_P1), 1)
t = tables[0]
check(len(tables) == 1 and t["source_format"] == "html", "HTML table is found")
check(t["columns"] == ["मद", "2025-26 / बजट अनुमान", "2025-26 / पुनरीक्षित अनुमान", "2026-27 / बजट अनुमान"],
      f"merged header cells flatten into one label per column ({t['columns']})")
check(len(t["header_rows"]) == 2 and len(t["rows"]) == 4, "2 header rows, 4 body rows")
check(t["rows"][3][0] == "ऋण", "a rowspan label is repeated on every row it covers (rows stand alone)")
check(t["unit"] == "crore" and t["unit_confidence"] == "high" and "करोड़" in t["unit_evidence"],
      "unit read from '(राशि करोड़ में)' with high confidence")
check("सारणी 2.1" in t["caption"] and "राशि करोड़ में" in t["caption"], f"caption kept ({t['caption']!r})")
check("<table" not in text and "| मद | 2025-26 / बजट अनुमान |" in text, "page text carries a Markdown table")

check(v.find_unit("(Rs. in lakh)")[0] == "lakh", "English unit note: lakh")
check(v.find_unit("(₹ '000)")[0] == "thousand", "₹ '000 means thousand")
check(v.find_unit("50 हजार आवासों के निर्माण में प्रगति")[2] == "low",
      "a unit word in a title is only LOW confidence")
check(v.find_unit("सारणी 4 राज्य का ऋण")[0] is None, "no unit word -> no unit")

md_page = "Statement of expenditure\n\n| Head | 2024-25 | 2025-26 |\n|---|---|---|\n| Salaries | 100 | 120 |\n| Pension | 40 | 45 |\n"
_, mt = v.extract_tables(md_page, 3)
check(len(mt) == 1 and mt[0]["source_format"] == "markdown" and mt[0]["columns"] == ["Head", "2024-25", "2025-26"],
      "a Markdown pipe table from the model is parsed too")
check(mt[0]["caption"] == "Statement of expenditure", "markdown table caption")

mixed_order = ("Summary\n\n| Head | 2024-25 |\n|---|---|\n| Pay | 10 |\n\nDetails\n\n"
               "<table><thead><tr><th>Item</th><th>2025-26</th></tr></thead>"
               "<tbody><tr><td>Rent</td><td>5</td></tr></tbody></table>")
_, mo = v.extract_tables(mixed_order, 4)
check([t["id"] for t in mo] == ["p4-t1", "p4-t2"] and mo[0]["columns"][0] == "Head",
      "table ids follow page order even when Markdown and HTML tables mix")
nested_txt, nested = v.extract_tables(
    "<table><tr><td>A</td><td><table><tr><td>x</td></tr></table></td></tr><tr><td>B</td><td>2</td></tr></table>", 5)
check("<t" not in nested_txt and "</t" not in nested_txt, "no stray table tags survive a nested table")
check(v.normalize_output("```markdown\nहै १२३४\n```") == "है 1234",
      "code fences stripped, Devanagari digits -> ASCII")
check(v._header_count([["Head", "2024-25"], ["Salaries", "100"]], [False, False]) == 1,
      "year headers are not mistaken for data (header detected without <th>)")

# ═════════════════════════════════════════════════════════════════════════════
# 2. the engine end-to-end against the fake server
# ═════════════════════════════════════════════════════════════════════════════
srv, url = start_server()
tmp = Path(tempfile.mkdtemp(prefix="vlmocr_"))
try:
    s = settings_for(url)
    pdf = tmp / "doc.pdf"
    make_pdf(pdf, ["page one table", "page two continued", "page three", "blank", "ink", "page six"])
    script(pdf, s, [
        (HI_PARA + "\n\n" + TABLE_P1, "stop", ""),   # 1 ok, table runs to the page end
        (TABLE_P2, "stop", ""),                      # 2 ok, continues p1's table
        (LOOP, "length", EN_PARA),                   # 3 loop -> fallback fixes it
        ("", "stop", ""),                            # 4 blank
        ("", "stop", ""),                            # 5 ink but unreadable -> dropped
        (KRUTIDEV, "stop", KRUTIDEV),                # 6 junk twice -> dropped
    ])
    eng = v.VlmEngine(s)
    check("primary-model" in eng.preflight(), "preflight resolves the served models")
    out_root = tmp / "stage2"
    report = tmp / "ocr_quality.jsonl"
    runner = v.DocumentRunner(eng, out_root, report_path=report, concurrency=4)
    res = runner.submit("doc1", pdf) + runner.finish()
    r = [x for x in res if x.uhash == "doc1"][0]
    check(r.status == "partial", f"document is partial ({r.status}: {r.summary})")
    check((r.pages, r.rejected, r.blank, r.fallback_used) == (6, 2, 1, 1),
          f"6 pages: 2 rejected, 1 blank, 1 rescued by the fallback ({r})")

    d = out_root / "doc1"
    md = (d / "structured.md").read_text(encoding="utf-8")
    for n in range(1, 7):
        check(f"<!-- Page {n} -->" in md, f"page marker {n} present (page numbering intact)")
    check("सारणी 2.1" in md and "26,500.00" in md, "page 1 text + table reached structured.md")
    check("The government of the state" in md, "page 3: the fallback's clean text was kept")
    check("BUSOPAR" not in md, "page 3: the looping primary output was NOT kept")
    check("fooldk" not in md and "NRrhlx" not in md, "page 6: legacy-font junk never reaches the index")

    tj = json.loads((d / "tables.json").read_text(encoding="utf-8"))["tables"]
    check(len(tj) == 2, "two tables recorded")
    t1, t2 = tj
    check(t2["continues"] == t1["id"] and t2["table_group"] == t1["id"],
          "page 2's table is linked as the continuation of page 1's")
    _, solo = v.extract_tables(TABLE_P1 + "\n\n" + HI_PARA, 1)
    _, nxt = v.extract_tables(TABLE_P2, 2)
    pg = [{"page": 1, "text": "", "tables": solo}, {"page": 2, "text": "", "tables": nxt}]
    check(v.link_continuations(pg) == 0,
          "a table followed by a paragraph does NOT run over to the next page")
    check(t2["columns"] == t1["columns"] and "header" in t2["inherited"],
          "the continuation inherits the header")
    check(t2["unit"] == "crore" and "unit" in t2["inherited"], "... and the unit")
    check(t2["rows"][0][0] == "राजकोषीय घाटा" and len(t2["rows"]) == 2,
          "continuation keeps ALL its rows as body (first row not eaten as a header)")
    p2 = md.split("<!-- Page 2 -->")[1].split("<!-- Page 3 -->")[0]
    check("| मद | 2025-26 / बजट अनुमान |" in p2,
          "structured.md page 2 shows the inherited header above the continued rows")
    check("markdown" not in t1, "internal fields are not leaked into tables.json")

    side = json.loads((d / "doc1.pdf_confidence.json").read_text(encoding="utf-8"))
    pages = {p["page_number"]: p for p in side["pages"]}
    check(side["document"]["status"] == "partial" and side["engine"] == "vlm", "sidecar records the document verdict")
    check(pages[3]["source"] == "vlm-fallback" and len(pages[3]["attempts"]) == 2, "sidecar: page 3 came from the fallback")
    check(pages[4]["status"] == "blank" and len(pages[4]["attempts"]) == 1, "blank page is not sent for a second read")
    check(pages[5]["status"] == "reject" and "ink" in pages[5]["reasons"][0],
          "image-only page with no readable text is rejected (not mistaken for blank)")
    check(all("page_number" in p and "ocr_score" in p for p in side["pages"]),
          "sidecar keeps the fields the chunker reads")
    rep = [json.loads(x) for x in report.read_text(encoding="utf-8").splitlines()]
    check(rep[-1]["uhash"] == "doc1" and {p["page"] for p in rep[-1]["rejected_pages"]} == {5, 6},
          "quality report lists the dropped pages with reasons")

    # all-junk document: failed, nothing indexable written
    pdf2 = tmp / "junk.pdf"
    make_pdf(pdf2, ["junk a", "junk b"])
    script(pdf2, s, [(KRUTIDEV, "stop", KRUTIDEV), (LOOP, "length", LOOP)])
    runner = v.DocumentRunner(v.VlmEngine(s), out_root, concurrency=2)
    eng2 = runner.engine
    eng2.preflight()
    r = (runner.submit("junk", pdf2) + runner.finish())[0]
    check(r.status == "failed", f"all-junk document fails ({r.summary})")
    check(not (out_root / "junk" / "structured.md").exists(), "a failed document writes NO structured.md")

    # engine down mid-run: no document is marked failed; the run stops
    s_dead = settings_for(url)
    eng3 = v.VlmEngine(s_dead)
    eng3.preflight()
    v.VlmEndpoint.RETRY_WAITS = (0,)
    srv.shutdown()
    srv.server_close()
    runner = v.DocumentRunner(eng3, out_root, concurrency=2)
    results = []
    for k in range(5):
        results += runner.submit(f"down{k}", pdf2)
        if runner.aborted:
            break
    results += runner.finish()
    check(all(x.status == "engine_error" for x in results) and results,
          "server down -> engine_error, never 'failed'")
    check(runner.aborted is not None, "the run aborts after repeated engine failures")
    check(not any((out_root / f"down{k}").exists() for k in range(5)),
          "nothing is written for documents lost to an engine failure (re-run retries them)")
finally:
    v.VlmEndpoint.RETRY_WAITS = (2, 5, 15, 30)

# ═════════════════════════════════════════════════════════════════════════════
# 2b. a looping page is re-read with sampling; an upside-down page is noted, not turned
# ═════════════════════════════════════════════════════════════════════════════
srv, url = start_server()
tmp2 = Path(tempfile.mkdtemp(prefix="vlmocr2_"))
try:
    s = settings_for(url)
    pdf = tmp2 / "loop.pdf"
    make_pdf(pdf, ["loops greedy", "loops always"])
    script(pdf, s, [(LOOP, "length", LOOP), (LOOP, "length", LOOP)])
    img1, _ = v.render_page(pdf, 0, s.primary_render)
    Fake.responses[("primary-model", hashlib.sha1(img1).hexdigest(), "sampled")] = (HI_PARA, "stop")
    Fake.calls.clear()
    eng = v.VlmEngine(s)
    eng.preflight()
    o1 = eng.ocr_page(pdf, 0)
    check(o1.final.verdict.status == "ok" and o1.final.loop_retry and "समस्त अधिकारियों" in o1.final.verdict.text,
          "a page that loops at temperature 0 is re-read with sampling, and the clean read is kept")
    check(len(o1.attempts) == 1 and o1.final.summary().get("loop_retry") is True,
          "... without escalating to the fallback, and the sidecar says it was the re-read")
    sampled_calls = [c for c in Fake.calls if c[2]]
    check(len(sampled_calls) == 1 and sampled_calls[0][0] == "primary-model",
          "exactly one sampled re-read was sent, to the same model")
    o2 = eng.ocr_page(pdf, 1)
    check(o2.final.verdict.status in ("suspect", "reject") and len(o2.attempts) == 2,
          "a page that loops however it is read still escalates to the fallback")
    check(tg.assess_document([o1.final.verdict, o2.final.verdict])[0] == "partial",
          "a document with a page cut short by a loop is 'partial' (pass 2 re-reads it)")
    # pass 2 re-reads only the bad page and patches it in; good pages stay as written
    doc3 = tmp2 / "three.pdf"
    make_pdf(doc3, ["good page with table", "loops every way", "good page three"])
    script(doc3, s, [(HI_PARA + "\n\n" + TABLE_P1, "stop", ""), (LOOP, "length", LOOP), (EN_PARA, "stop", "")])
    out3 = tmp2 / "stage2"
    rep3 = tmp2 / "q.jsonl"
    r3 = v.DocumentRunner(v.VlmEngine(s), out3, report_path=rep3, concurrency=2)
    r3.engine.preflight()
    res3 = (r3.submit("d3", doc3) + r3.finish())[0]
    check(res3.status == "partial" and v.pages_to_reread(out3 / "d3", "d3") == [2],
          f"pass 1: the looping page leaves the document partial, page 2 listed for re-reading ({res3.summary})")
    md_before = (out3 / "d3" / "structured.md").read_text(encoding="utf-8")
    p1_before = md_before.split("<!-- Page 2 -->")[0]
    tables_before = json.loads((out3 / "d3" / "tables.json").read_text(encoding="utf-8"))
    img2f, _ = v.render_page(doc3, 1, s.fallback_render)
    Fake.responses[("fallback-model", hashlib.sha1(img2f).hexdigest())] = (HI_PARA.replace("सामान्य", "विशेष"), "stop")
    Fake.calls.clear()
    r4 = v.DocumentRunner(v.VlmEngine(s), out3, report_path=rep3, concurrency=2)
    r4.engine.preflight()
    res4 = (r4.submit("d3", doc3, pages=[2], patch=True) + r4.finish())[0]
    md_after = (out3 / "d3" / "structured.md").read_text(encoding="utf-8")
    side3 = json.loads((out3 / "d3" / "d3.pdf_confidence.json").read_text(encoding="utf-8"))
    check({c[1] for c in Fake.calls} <= {hashlib.sha1(v.render_page(doc3, 1, cfg)[0]).hexdigest()
                                         for cfg in (s.primary_render, s.fallback_render)},
          "pass 2 sends only page 2 to the model")
    check(res4.status == "ok" and "विशेष परिपत्र" in md_after.split("<!-- Page 2 -->")[1].split("<!-- Page 3 -->")[0],
          f"pass 2: the better read of page 2 is patched in and the document is ok ({res4.summary})")
    check(md_after.split("<!-- Page 2 -->")[0] == p1_before and "The government of the state" in md_after,
          "pages 1 and 3 stay exactly as pass 1 wrote them")
    check(json.loads((out3 / "d3" / "tables.json").read_text(encoding="utf-8")) == tables_before,
          "page 1's table is untouched")
    check(side3["pass2"]["pages_improved"] == [2] and side3["pages"][1].get("pass2") is True
          and v.pages_to_reread(out3 / "d3", "d3") == [],
          "the sidecar records the patch; nothing is left to re-read")
    check(json.loads(rep3.read_text(encoding="utf-8").splitlines()[-1])["status"] == "ok",
          "the quality report's latest record is ok, so a later pass skips it")

    s_off = settings_for(url); s_off.loop_retry = False
    Fake.calls.clear()
    eng_off = v.VlmEngine(s_off); eng_off.preflight()
    eng_off.ocr_page(pdf, 0)
    check(not any(c[2] for c in Fake.calls), "OCR_LOOP_RETRY=0 sends no sampled re-read")

    # an upside-down page: NOTED for a person to look at, but read as printed — turning
    # pages before OCR turned upright English forms too (2026-10-11)
    import numpy as np
    from PIL import Image, ImageDraw
    po = import_module("01_preprocessing.page_orientation")
    page_img = Image.new("L", (1240, 1754), 255)
    dr = ImageDraw.Draw(page_img)
    rng = np.random.default_rng(1)
    for line in range(28):                     # Devanagari-like lines: a headline per word,
        y = 140 + line * 52                    # strokes hanging below, small marks above
        x = 120
        while x < 1080:
            w = int(rng.integers(60, 160))
            dr.rectangle([x, y, x + w, y + 3], fill=0)
            for sx in range(x + 6, x + w - 4, 18):
                dr.rectangle([sx, y + 3, sx + 3, y + 24], fill=0)
            dr.rectangle([x + w // 2, y - 8, x + w // 2 + 3, y - 2], fill=0)
            x += w + 28
    upside = tmp2 / "upside.pdf"
    png = tmp2 / "upside.png"
    page_img.rotate(180).save(png)
    d = fitz.open(); pg = d.new_page(width=595, height=842); pg.insert_image(pg.rect, filename=str(png)); d.save(str(upside)); d.close()
    rd = v.render(upside, 0, s.primary_render, note_orientation=True)
    check(rd.turn_suggested == 180 and rd.image == v.render_page(upside, 0, s.primary_render)[0],
          f"an upside-down Hindi page is noted as needing 180° but sent to the model as printed ({rd.turn_reason})")
    check(v.render(upside, 0, s.primary_render).turn_suggested == 0, "no opinion unless asked for")
    script(upside, s, [(HI_PARA, "stop", "")])
    out4 = tmp2 / "stage2-turn"
    r5 = v.DocumentRunner(v.VlmEngine(s), out4, concurrency=2)
    r5.engine.preflight()
    res5 = (r5.submit("up", upside) + r5.finish())[0]
    side_p = out4 / "up" / "up.pdf_confidence.json"
    side5 = json.loads(side_p.read_text(encoding="utf-8"))
    check(res5.status == "ok" and side5["pages"][0]["turn_suggested"]["degrees"] == 180
          and v.pages_to_reread(out4 / "up", "up") == [],
          "the sidecar keeps the note for review; the page is not re-read for it")
    # a page the old code read from a turned image: pass 2 reads it again as printed
    # and replaces it, even when the turned read scored higher
    side5["pages"][0]["attempts"][0]["rotation"] = 180
    side5["pages"][0]["ocr_score"] = 9.9
    side_p.write_text(json.dumps(side5, ensure_ascii=False), encoding="utf-8")
    check(v.pages_to_reread(out4 / "up", "up") == [1], "a page read turned is listed for pass 2")
    r6 = v.DocumentRunner(v.VlmEngine(s), out4, concurrency=2)
    r6.engine.preflight()
    (r6.submit("up", upside, pages=[1], patch=True) + r6.finish())
    side6 = json.loads(side_p.read_text(encoding="utf-8"))
    check(side6["pass2"]["pages_improved"] == [1] and v.pages_to_reread(out4 / "up", "up") == [],
          "... it replaces the turned read whatever its score, and nothing is left to redo")
    # stall watchdog: no page finished for STALL_SECONDS -> every thread's stack on disk
    import time as _time
    old = (v.DocumentRunner.STALL_SECONDS, v.DocumentRunner.STALL_LOG, v.DocumentRunner._stall_fh)
    v.DocumentRunner.STALL_SECONDS, v.DocumentRunner.STALL_LOG = 1, str(tmp2 / "stall.log")
    v.DocumentRunner._stall_fh = None
    rw = v.DocumentRunner(v.VlmEngine(s), tmp2 / "stage2-w", concurrency=1)
    _time.sleep(1.6)
    rw.finish()
    dump = (tmp2 / "stall.log").read_text(encoding="utf-8")
    check("armed" in dump and "Thread" in dump and "test_vlm_ocr.py" in dump,
          "a run where no page finishes for the watchdog time writes every thread's stack")
    v.DocumentRunner._stall_fh.close()
    v.DocumentRunner.STALL_SECONDS, v.DocumentRunner.STALL_LOG, v.DocumentRunner._stall_fh = old
    gray = np.array(page_img)
    check(po.orientation(gray)[0] == 0 and po.orientation(np.rot90(gray, 1))[0] == 90
          and po.orientation(np.rot90(gray, 3))[0] == 270,
          "orientation: upright stays, both sideways turns are recognised")
    latin = Image.new("L", (1240, 1754), 255)
    dl = ImageDraw.Draw(latin)
    for line in range(28):                     # English-like lines: dense FEET, short runs
        y = 140 + line * 52
        for x in range(120, 1080, 9):
            dl.rectangle([x, y, x + 2, y + 18], fill=0)
            dl.rectangle([x - 1, y + 18, x + 4, y + 20], fill=0)
    la = np.array(latin)
    check(po.orientation(la)[0] == 0 and po.orientation(np.rot90(la, 2))[0] == 0,
          "English-like lines (dense letter feet) never turn a page")
finally:
    srv.shutdown()
    shutil.rmtree(tmp2, ignore_errors=True)

# ═════════════════════════════════════════════════════════════════════════════
# 3. ocr_scanned.py --engine vlm, as deploy/ingest-all.sh runs it
# ═════════════════════════════════════════════════════════════════════════════
Fake.responses.clear()
srv, url = start_server()
try:
    s = settings_for(url)
    data_root = tmp / "data"
    corpus = tmp / "corpus"
    (corpus / "raw").mkdir(parents=True)
    good, bad = "a1b2c3d4e5f60718", "ffeeddccbbaa9988"
    make_pdf(corpus / "raw" / f"{good}.pdf", ["good page"])
    make_pdf(corpus / "raw" / f"{bad}.pdf", ["bad page"])
    script(corpus / "raw" / f"{good}.pdf", s, [(HI_PARA, "stop", "")])
    script(corpus / "raw" / f"{bad}.pdf", s, [(KRUTIDEV, "stop", KRUTIDEV)])
    with open(corpus / "manifest.jsonl", "w", encoding="utf-8") as fh:
        for h in (good, bad):
            fh.write(json.dumps({"url": f"https://x.test/{h}.pdf", "normalized_url": f"https://x.test/{h}.pdf",
                                 "outcome": "fetched_new", "raw_path": f"raw/{h}.pdf"}) + "\n")
    env = dict(os.environ, PIPELINE="fg", RAG_DATA_ROOT=str(data_root), STAGE2_ENGINE="vlm",
               PYTHONIOENCODING="utf-8", PYTHONUTF8="1")

    def run(*extra):
        return subprocess.run([sys.executable, str(REPO / "core" / "01_preprocessing" / "ocr_scanned.py"), "--corpus", str(corpus), *extra],
                              env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")

    p = run()
    check(p.returncode == 0, f"ocr_scanned --engine vlm exits 0 (stderr: {p.stderr[-400:]})")
    s2 = next(data_root.rglob("stage2"))
    check((s2 / good / "structured.md").exists(), "good PDF -> structured.md")
    check((s2 / bad / "OCR_FAILED").exists() and not (s2 / bad / "structured.md").exists(),
          "junk PDF -> OCR_FAILED marker, no structured.md")
    check("RR produced=1 " in p.stdout, "round-robin control line counts produced docs")
    check(not any(s2.parent.joinpath("stage1").glob("*")) if s2.parent.joinpath("stage1").exists() else True,
          "the vlm engine leaves no stage1 page images behind")
    p = run()
    check("2 already present/failed" in p.stdout and "RR produced=0 " in p.stdout,
          "re-running resumes: finished and failed docs are skipped")

    # second pass: only the failed doc is redone; now the "fallback" can read it
    script(corpus / "raw" / f"{bad}.pdf", s, [(KRUTIDEV, "stop", EN_PARA)])
    p = run("--retry-flagged")
    check("--retry-flagged: 1 document(s)" in p.stdout and f"{bad}: OCR ok" in p.stdout
          and good not in p.stdout.split("--retry-flagged")[1],
          "--retry-flagged redoes only the partial/failed document")
    check((s2 / bad / "structured.md").exists() and not (s2 / bad / "OCR_FAILED").exists(),
          "... and a success on the second pass clears its OCR_FAILED marker")

    # moving a corpus to another model: --reread-other-model
    p = run("--reread-other-model")
    check("--reread-other-model: 0 document(s)" in p.stdout,
          "--reread-other-model: nothing to redo when this model read everything")
    mds = {h: (s2 / h / "structured.md").read_text(encoding="utf-8") for h in (good, bad)}
    env["OCR_VLM_MODEL"] = "fallback-model"        # the "bigger model"; first it reads nothing usable
    p = run("--reread-other-model")
    check("--reread-other-model: 2 document(s)" in p.stdout, "a different model re-reads every document")
    check(all((s2 / h / "structured.md").read_text(encoding="utf-8") == mds[h]
              and not (s2 / h / "OCR_FAILED").exists() for h in (good, bad))
          and p.stdout.count("earlier text kept") == 2,
          "a re-read with nothing usable keeps the earlier text (and no OCR_FAILED)")
    for h, text in ((good, HI_PARA.replace("सामान्य", "विशेष")), (bad, EN_PARA.replace("notice", "order"))):
        img = v.render_page(corpus / "raw" / f"{h}.pdf", 0, s.primary_render)[0]
        Fake.responses[("fallback-model", hashlib.sha1(img).hexdigest())] = (text, "stop")
    p = run("--reread-other-model")
    check("--reread-other-model: 2 document(s)" in p.stdout
          and "विशेष" in (s2 / good / "structured.md").read_text(encoding="utf-8")
          and "issued this order" in (s2 / bad / "structured.md").read_text(encoding="utf-8"),
          "resumed: both documents still from the other model are read again, and replaced")
    check(v.read_by(s2 / good, good) == v.read_by(s2 / bad, bad) == "fallback-model",
          "the sidecar records the model that read each document")
    p = run("--reread-other-model")
    check("--reread-other-model: 0 document(s)" in p.stdout, "... and then nothing is left to re-read")
    env["OCR_VLM_MODEL"] = "primary-model"

    env["OCR_VLM_URL"] = "http://127.0.0.1:9/v1"
    p = run("--force")
    check(p.returncode == 2 and "not reachable" in p.stdout, "server not running -> clear message, exit 2, nothing touched")
finally:
    srv.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nALL {len(PASSED)} VLM-OCR TESTS PASSED")
