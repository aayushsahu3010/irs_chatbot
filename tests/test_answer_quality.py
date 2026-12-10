"""Answer-quality fixes from the live GAD traces (2026-10-21) — the causes, not the cases.

  1. lexical arm: only an exact IDENTIFIER (order / reference / phone number, a code,
     an acronym in capitals) may push a passage ahead of the semantic ranking — not an
     ordinary word, however rare ("child", "care", "kisko" put four unrelated English
     notices first)
  2. reranker: every candidate keeps its best score over the query variations (the
     question + its Hindi/English glossary translations), and never fewer than 8 survive
     (a Hinglish question against Hindi passages kept 3)
  3. time: newer documents rank a little higher when the question names no year and is
     not about the past; answer rule 7 says the most recent dated passage governs; a web
     page's label says it is the live site and as of when
  4. web tables keep their rows (Scraper/extract.py) — names stay with their posts
  5. answers are deterministic (ANSWER_TEMPERATURE, default 0)

Run:  uv run python tests/test_answer_quality.py
"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
os.environ.setdefault("PIPELINE", "fg2")
sys.path.insert(0, str(REPO / "core"))
sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))
sys.path.insert(0, str(REPO / "Scraper"))

import rag_pipeline as rp            # noqa: E402  (no model is loaded)
import answer_prompt as ap           # noqa: E402
import query_plan as qp              # noqa: E402
import chunk_builder as cb           # noqa: E402
import extract                       # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


# ── 1. what may jump the queue ───────────────────────────────────────────────
ids = ["9479102304", "07768-299002", "F-4-1/2023", "1329", "GSDP", "क्र.2/4/2026"]
words = ["child", "care", "kisko", "milti", "regular", "मुख्यमंत्री", "CM", "2023", "45", "Leave"]
check(all(rp.is_identifier(t) for t in ids), f"identifiers: {ids}")
check(not any(rp.is_identifier(t) for t in words), f"not identifiers (words, a bare year, short numbers): {words}")
terms = rp.lexical_terms("What does order F-4-1/2023 say?")
check(terms[0] == "F-4-1/2023", f"a whole code is searched as typed: {terms[:3]}")
check(not rp.lexical_forces({"min_freq": 9, "ident_freq": None}),
      "a hit on a rare ordinary word does not go first (the 'child care leave' notices)")
check(rp.lexical_forces({"min_freq": 3, "ident_freq": 3}), "a hit on a rare identifier does")
check(not rp.lexical_forces({"min_freq": 3, "ident_freq": 500}), "…but not on a common one")
saved = rp.LEXICAL_FORCE
rp.LEXICAL_FORCE = "rare_words"
check(rp.lexical_forces({"min_freq": 9, "ident_freq": None}), "LEXICAL_FORCE=rare_words brings the old rule back")
rp.LEXICAL_FORCE = saved

# ── 2. the reranker reads the variations and never starves the answer ───────
class FakeReranker:
    """Hindi-aware like the real cross-encoder: a passage scores only when the query
    shares its Hindi term."""
    def __init__(self):
        self.pairs = []

    def compute_score(self, pairs, normalize=True):
        self.pairs = pairs
        return [0.9 if ("संतान पालन" in q and "संतान पालन" in t) else 0.001 for q, t in pairs]


pts = [SimpleNamespace(id=i, payload={"text": t, "source": f"d{i}"}) for i, t in enumerate(
    ["अवकाश नियम: संतान पालन अवकाश 730 दिन", "दत्तक ग्रहण अवकाश 135 दिन", "e-Governance awards"]
    + [f"असंबंधित परिपत्र {n}" for n in range(10)])]
saved = (rp.reranker, rp.RERANK_ENABLED)
rp.reranker, rp.RERANK_ENABLED = FakeReranker(), True
q = "child care leave kisko milti hai"
plain = rp.rerank_candidates(q, pts)
check(len(plain) == 8, f"all scores near 0: still 8 passages, not 3 (got {len(plain)})")
got = rp.rerank_candidates(q, pts, variations=[q, q + " संतान पालन अवकाश"])
check(got[0] == (0, 0.9), f"scored with the translated variation, the right section ranks first: {got[:2]}")
check(len(rp.reranker.pairs) == 2 * len(pts), "each candidate is read once per distinct variation")
rp.reranker, rp.RERANK_ENABLED = saved

# ── 3. time ──────────────────────────────────────────────────────────────────
cm = qp.plan("who is the CM of Chhattisgarh?")
old = {"issue_date": "2013-12-12"}
new = {"issue_date": "2026-09-23"}
web = {"doc_type": "web_page"}
check(qp.score_factor(cm, new) > qp.score_factor(cm, old) > 1.0, "a 2026 order ranks above a 2013 one for a present-tense question")
check(abs(qp.score_factor(cm, web) - qp.score_factor(cm, {"issue_date": f"{__import__('datetime').date.today().year}-01-01"})) < 1e-9,
      "a web page with no date counts as current (the live site as read)")
check(qp.score_factor(cm, new) <= 1.0 + qp.RECENCY_BOOST + 1e-9, "the lift is mild (at most RECENCY_BOOST)")
hist = qp.plan("पहले मुख्यमंत्री कौन थे?")
yr = qp.plan("2015 में मुख्यमंत्री कौन थे?")
check(qp.score_factor(hist, new) == qp.score_factor(hist, old) and qp.score_factor(yr, new) <= qp.score_factor(yr, old),
      "no recency lift for a question about the past, or one naming a year")
latest = qp.plan("latest transfer order")
check(qp.score_factor(latest, new) - 1 > qp.score_factor(qp.plan("transfer order"), new) - 1,
      "'latest' doubles the lift")
saved = qp.RECENCY_BOOST
qp.RECENCY_BOOST = 0.0
check(qp.score_factor(cm, new) == qp.score_factor(cm, old) == 1.0, "RECENCY_BOOST=0 turns it off")
qp.RECENCY_BOOST = saved
check("MOST RECENT dated passage" in ap.RULES and "never present an older one as the current position" in ap.RULES,
      "answer rule 7: the newest dated passage governs things that change")

saved = (rp._registry_index, rp._meta_by_dir)
rp._registry_index = lambda: {"w1": {"source_type": "web", "original_name": "G.A.D. ONLINE",
                                     "uploaded_at": "2026-08-16T18:12:08", "source_url": "https://gad.cg.gov.in/x.aspx"}}
rp._meta_by_dir = lambda: {"w1": {"title": "सामान्य प्रशासन विभाग के अधिकारियों की सूची", "order_number": "1329",
                                  "issue_date": "2026-09-23", "doc_type": "web_page"}}
label, url = rp.source_label("w1")
check("वेब पेज (16.08.2026 की स्थिति)" in label and "क्र." not in label and "अधिकारियों की सूची" in label,
      f"a web page is labelled as the live site, as of when it was read: {label}")
rp._registry_index, rp._meta_by_dir = saved

# ── 4. web tables keep their rows ────────────────────────────────────────────
html = b"""<html><body><nav>menu</nav>
<table><tr><td>layout</td><td>
  <table><tr><th>S No.</th><th>Name</th><th>Designation</th><th>mobile</th></tr>
  <tr><td>22</td><td>Shri A</td><td>Collector - Gariaband</td><td></td></tr>
  <tr><td>23</td><td>Smt B | X</td><td>Collector - Bemetara</td><td>9479102304</td></tr></table>
</td></tr></table>
<table><tr><td>only one column</td></tr><tr><td>second</td></tr></table>
</body></html>"""
text = extract.html_to_text(html)
check("| 22 | Shri A | Collector - Gariaband | |" in text and "| 23 | Smt B / X | Collector - Bemetara | 9479102304 |" in text,
      "a data table becomes one line per row (an empty cell stays a cell; | in a cell escaped)")
check("| S No. | Name | Designation | mobile |" in text and "menu" not in text, "header row first; page chrome still dropped")
check("only one column\nsecond" in text and "| only one column" not in text, "a one-column table stays plain text")
check("layout" in text and sum(1 for l in text.splitlines() if l and set(l) <= set("|-")) == 1,
      "the layout table around it stays plain text")
long_cells = b"<table><tr><td>" + b"x " * 400 + b"</td><td>y</td></tr><tr><td>a</td><td>b</td></tr></table>"
check("|" not in extract.html_to_text(long_cells), "a table of page sections is layout, not data")
chunks = cb.build_chunks("# List\n\n" + text, {"title": "List"}, lambda s: max(1, len(s) // 3))
rows = [c for c in chunks if c.chunk_type == "table_rows"]
check(rows and "Name: Shri A; Designation: Collector - Gariaband" in rows[0].body,
      "the chunker keeps each row whole, with its column names")
check(cb.version_for("web") != cb.CHUNKER_VERSION and "tables as rows" in cb.version_for("web"),
      "web pages carry a new chunker label (the next index run re-embeds them)")

# ── 5. deterministic answers ─────────────────────────────────────────────────
check(rp.ANSWER_TEMPERATURE == float(os.getenv("ANSWER_TEMPERATURE", "0")), "ANSWER_TEMPERATURE defaults to 0")
seen = {}
saved = (rp.build_answer_messages, rp.call_llm, rp.finish_answer)
rp.build_answer_messages = lambda *a, **k: ("sys", "user", rp.Sources([], []), "en")
rp.call_llm = lambda system, user, temperature=None, **k: (seen.setdefault("t", temperature), ("ok", False))[1]
rp.finish_answer = lambda text, **k: (text, "", [])
rp.answer_question("q", [{"point": SimpleNamespace(payload={"text": "x", "source": "d"}), "score": 1, "rank": 1}])
rp.build_answer_messages, rp.call_llm, rp.finish_answer = saved
check(seen.get("t") == rp.ANSWER_TEMPERATURE, f"the answer call uses it (temperature={seen.get('t')})")
import thinking_mode, inspect                                      # noqa: E402,E401
src = inspect.getsource(thinking_mode)
check("temperature=0.1" not in src and "temperature=0.2" not in src, "thinking mode uses it too")

print(f"\nAll {len(PASSED)} checks passed.")
