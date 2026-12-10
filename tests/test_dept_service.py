"""Department bots, the Python half (core/05_webui/dept_service.py).

No model is loaded: chunk sizes are counted by a stand-in, embeddings are faked.
  · Word (headings, tables), PowerPoint (slides as pages), plain text and a PDF
    with a real text layer are read into page-marked Markdown, then chunked by the
    bots' own chunker (no metadata doc card), each chunk with the header the answer
    prompt reads (Document / Pages)
  · a scanned PDF and an image come back "needs_ocr" (OCR is its own step);
    legacy-font text, a password-protected PDF, an empty file come back "failed"
    with a reason a department admin can act on
  · only files inside <RAG_DATA_ROOT>/platform/departments/ are read
  · every route needs the internal key; without it 403

Run:  uv run python tests/test_dept_service.py
"""
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="dept-svc-"))
os.environ["RAG_DATA_ROOT"] = str(TMP)
os.environ["JWT_SECRET"] = "test-secret-not-used-in-production"
for k in ("GAD_SESSION_SECRET", "SESSION_SECRET"):
    os.environ.pop(k, None)
sys.path.insert(0, str(REPO / "core"))
sys.path.insert(0, str(REPO / "core" / "05_webui"))
sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))
import dept_service as ds          # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


DEPT = TMP / "platform" / "departments" / "1" / "files"
DEPT.mkdir(parents=True)
count = lambda s: max(1, len(s) // 4)          # noqa: E731 — a stand-in token counter

HINDI = ("अनुकंपा नियुक्ति के लिए आवेदन मृत्यु की तारीख से तीन वर्ष के भीतर किया जाना चाहिए। "
         "आवेदन के साथ मृत्यु प्रमाण पत्र, परिवार का विवरण और शैक्षणिक योग्यता के प्रमाण पत्र संलग्न करें। ")
ENGLISH = ("Compassionate appointment applications must be filed within three years of the date of death. "
           "Attach the death certificate, family details and proof of educational qualification. ")


def make_docx(path):
    import docx
    d = docx.Document()
    d.add_heading("Compassionate Appointment Rules", level=1)
    for _ in range(6):
        d.add_paragraph(ENGLISH)
    d.add_heading("Documents required", level=2)
    t = d.add_table(rows=3, cols=2)
    for r, (a, b) in enumerate([("Document", "Copies"), ("Death certificate", "2"), ("Income certificate", "1")]):
        t.cell(r, 0).text, t.cell(r, 1).text = a, b
    d.add_paragraph(HINDI * 3)
    d.save(path)


def make_pptx(path):
    from pptx import Presentation
    from pptx.util import Inches
    deck = Presentation()
    for i in range(3):
        s = deck.slides.add_slide(deck.slide_layouts[1])
        s.shapes.title.text = f"Slide {i + 1}: Leave rules"
        s.placeholders[1].text = ENGLISH * 2
    deck.save(path)


def make_pdf(path, pages, text=True):
    import fitz
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page()
        if text:
            page.insert_textbox(fitz.Rect(50, 50, 550, 800), (ENGLISH * 6) + f" Page {i + 1}.", fontsize=10)
    doc.save(str(path))
    doc.close()


# ── reading ──────────────────────────────────────────────────────────────────
docx_path = DEPT / "a.docx"
make_docx(docx_path)
md, pages = ds.read_markdown(docx_path, "docx")
check("## Compassionate Appointment Rules" in md and "### Documents required" in md,
      "docx: headings become Markdown headings")
check("| Death certificate | 2 |" in md, "docx: a table becomes a Markdown table, in body order")
check("अनुकंपा नियुक्ति" in md, "docx: Hindi text is kept")

pptx_path = DEPT / "b.pptx"
make_pptx(pptx_path)
md, pages = ds.read_markdown(pptx_path, "pptx")
check(pages == 3 and md.count("<!-- Page") == 3 and "Slide 2: Leave rules" in md, "pptx: each slide is a page")

pdf_path = DEPT / "c.pdf"
make_pdf(pdf_path, 3)
md, pages = ds.read_markdown(pdf_path, "pdf")
check(pages == 3 and "<!-- Page 3 -->" in md and "Compassionate" in md, "pdf: the text layer, page by page")

txt_path = DEPT / "d.txt"
txt_path.write_text("﻿" + HINDI * 4, encoding="utf-8")
md, _ = ds.read_markdown(txt_path, "txt")
check(md.startswith("अनुकंपा"), "txt: UTF-8 (a BOM is dropped)")

# ── what is not read here ────────────────────────────────────────────────────
scan = DEPT / "scan.pdf"
make_pdf(scan, 4, text=False)
out = ds.extract(str(scan), "pdf", "scan.pdf")
check(out["status"] == "needs_ocr" and out["chunks"] == [], "a scanned PDF needs OCR (not read here)")
mixed = DEPT / "mixed.pdf"
import fitz                                         # noqa: E402
doc = fitz.open()
for i in range(5):
    p = doc.new_page()
    if i < 2:
        p.insert_textbox(fitz.Rect(50, 50, 550, 800), ENGLISH * 8, fontsize=10)
doc.save(str(mixed)); doc.close()
out = ds.extract(str(mixed), "pdf", "mixed.pdf")
check(out["status"] == "needs_ocr" and "scanned" in out["reason"], "a PDF with many scanned pages needs OCR")
img = DEPT / "e.png"
img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)
check(ds.extract(str(img), "png", "e.png")["status"] == "needs_ocr", "an image needs OCR")

kruti = DEPT / "k.txt"
kruti.write_text("'kklu fnukad ds vk/kkj ij vuqdEik fu;qfDr ds fy, vkosnu i= ;g gS " * 30, encoding="utf-8")
out = ds.extract(str(kruti), "txt", "k.txt")
check(out["status"] == "failed" and "Unicode" in out["reason"], "legacy-font (Krutidev) text fails with how to fix it")
empty = DEPT / "f.txt"
empty.write_text("   \n", encoding="utf-8")
check(ds.extract(str(empty), "txt", "f.txt")["status"] == "failed", "an empty file fails")
locked = DEPT / "g.pdf"
d = fitz.open(); d.new_page().insert_text((50, 50), ENGLISH)
d.save(str(locked), encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u"); d.close()
out = ds.extract(str(locked), "pdf", "g.pdf")
check(out["status"] == "failed" and "password" in out["reason"], "a password-protected PDF fails, saying why")
olddoc = DEPT / "h.doc"
olddoc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600)
if not (ds.shutil.which("soffice") or ds.shutil.which("libreoffice")):
    out = ds.extract(str(olddoc), "doc", "h.doc")
    check(out["status"] == "failed" and ".docx" in out["reason"], "old .doc without LibreOffice: asks for .docx")

outside = TMP / "secret.txt"
outside.write_text(ENGLISH * 3, encoding="utf-8")
for p in (str(outside), str(DEPT / ".." / ".." / ".." / ".." / "secret.txt"), str(DEPT / "missing.txt")):
    out = ds.extract(p, "txt", "x.txt")
    check(out["status"] == "failed" and "not where" in out["reason"], f"only department files are read ({Path(p).name})")

# ── chunks ───────────────────────────────────────────────────────────────────
ds.embed = lambda texts: [([0.1] * 4, {"7": 0.5}) for _ in texts]          # no model


class FakeTok:
    def encode(self, s, add_special_tokens=False):
        return [0] * max(1, len(s) // 4)


class FakeRag:
    model = type("M", (), {"tokenizer": FakeTok()})()
    def ensure_models_loaded(self):
        pass


ds._rag = lambda: FakeRag()
out = ds.extract(str(docx_path), "docx", "Rules 2024.docx")
chunks = out["chunks"]
check(out["status"] == "done" and len(chunks) >= 2, f"docx -> {len(chunks)} chunks")
check(all(c["text"].startswith("# Chunk ") and "Document: Rules 2024.docx" in c["text"] and "\n---\n" in c["text"]
          for c in chunks), "each chunk carries the header the answer prompt reads")
check(all(c["dense"] == [0.1] * 4 and c["sparse"] == {"7": 0.5} for c in chunks), "each chunk carries its vectors")
check(not any("Type: doc_card" in c["text"] for c in chunks), "no metadata doc card")
check([c["seq"] for c in chunks] == list(range(1, len(chunks) + 1)), "chunks are numbered in order")
out = ds.extract(str(pdf_path), "pdf", "c.pdf")
check(out["pages"] == 3 and out["chunks"][0]["page_from"] == 1 and out["chunks"][-1]["page_to"] == 3
      and "Pages: 1" in out["chunks"][0]["text"], "PDF chunks know their pages")

# ── the routes need the internal key ─────────────────────────────────────────
from flask import Flask                               # noqa: E402
app = Flask(__name__)
app.register_blueprint(ds.blueprint())
client = app.test_client()
key = ds.internal_key()
check(len(key) == 64, "the internal key is derived from the session secret")
r = client.post("/api/dept/extract", json={"path": str(txt_path), "kind": "txt", "name": "d.txt"})
check(r.status_code == 403, "no key: 403")
r = client.post("/api/dept/extract", json={"path": str(txt_path), "kind": "txt"}, headers={"X-Dept-Internal": "0" * 64})
check(r.status_code == 403, "a wrong key: 403")
r = client.post("/api/dept/extract", json={"path": str(txt_path), "kind": "txt", "name": "d.txt"},
                headers={"X-Dept-Internal": key})
check(r.status_code == 200 and r.get_json()["status"] == "done", "the right key: the file is read")
r = client.post("/api/dept/encode", json={"question": ""}, headers={"X-Dept-Internal": key})
check(r.status_code == 400, "encode: an empty question is refused")
r = client.post("/api/dept/answer", json={"question": "q", "candidates": []}, headers={"X-Dept-Internal": key})
check(r.status_code == 400, "answer: no candidates is refused")
os.environ.pop("JWT_SECRET")
check(ds.internal_key() == "" and client.post("/api/dept/encode", json={"question": "q"},
      headers={"X-Dept-Internal": ""}).status_code == 403, "no secret configured: every call is refused")

print(f"\nAll {len(PASSED)} checks passed.")

# ── the answer: the bots' prompt, citations and Sources over department passages ──
os.environ["JWT_SECRET"] = "test-secret-not-used-in-production"
ds._rag = lambda: __import__("rag_pipeline")
import rag_pipeline as rag                            # noqa: E402  (no model is loaded)


class StubLLM:
    model = "stub-model"
    def evidence_budget(self, system, user, max_tokens, thinking=False):
        return 6000
    def count_tokens(self, text=None, messages=None):
        return max(1, len(text or "") // 4)


seen = {}
rag.llm_client.client = lambda: StubLLM()
rag._count_tokens_fn = lambda: (lambda t: max(1, len(t) // 4))
rag.RERANK_ENABLED = False
def fake_llm(system, user, temperature=0.2, **kw):
    seen["system"], seen["user"] = system, user
    return "<think>looking</think>Apply within three years of the death [1]. Attach the death certificate [2].", False
rag.call_llm = fake_llm
cands = [
    {"id": 11, "file_id": "f-rules", "file_name": "Compassionate Rules 2024.pdf", "seq": 1,
     "text": "# Chunk 1\nDocument: Compassionate Rules 2024.pdf\nPages: 2\n---\n" + ENGLISH},
    {"id": 12, "file_id": "f-list", "file_name": "Checklist.docx", "seq": 3,
     "text": "# Chunk 3\nDocument: Checklist.docx\nPages: Unknown\n---\nDeath certificate: 2 copies."},
    {"id": 13, "file_id": "f-other", "file_name": "Leave Rules.pdf", "seq": 1,
     "text": "# Chunk 1\nDocument: Leave Rules.pdf\nPages: 1\n---\nEarned leave is 30 days a year."},
]
out = ds.answer("Health Department", "What is the time limit for compassionate appointment?",
                "What is the time limit for compassionate appointment?", None, cands, 8)
check("Health Department Document Assistant" in seen["system"], "answer: the prompt names the department's assistant")
check("Compassionate Rules 2024.pdf" in seen["user"] and "[1]" in seen["user"], "answer: passages numbered with file names")
check("<think>" not in out["answer"] and out["answer"].startswith("Apply within three years"),
      "answer: the model's thinking is not shown")
check("[1] Compassionate Rules 2024.pdf" in out["answer"] and "[2] Checklist.docx" in out["answer"]
      and "Leave Rules" not in out["answer"], "answer: Sources list only the cited files, by name")
check([s["file_id"] for s in out["sources"]] == ["f-rules", "f-list"], "answer: cited sources returned for the page")
rag.call_llm = lambda *a, **k: (_ for _ in ()).throw(rag.LLMError("connection refused"))
from flask import Flask as _F                       # noqa: E402
a2 = _F(__name__); a2.register_blueprint(ds.blueprint())
r = a2.test_client().post("/api/dept/answer", json={"question": "q", "candidates": cands},
                          headers={"X-Dept-Internal": ds.internal_key()})
check(r.status_code == 503 and r.get_json()["error"], "answer: a model failure is a plain 503 message")

print(f"\nAll {len(PASSED)} checks passed (with the answer path).")
