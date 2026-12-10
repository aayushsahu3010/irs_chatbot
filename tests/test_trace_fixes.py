"""Fixes from the GAD query trace of 2026-10-15 ("what is gad" answered with a greeting):

  · the answer prompt has no greeting rule (app.py answers small talk) and names each
    bot by its own label, not GAD's for all three
  · small talk (thanks / how are you / bye, Hindi and Hinglish too) is answered without
    a search; a question is never mistaken for it
  · the reranker works again (FlagReranker needs a tokenizer method transformers 5
    removed): same scores as sentence-transformers' cross-encoder
  · the website's header/menus/footer are cut from web pages — when chunked (only web
    pages get a new chunker label, so only they re-embed) and when the evidence and the
    reranker read a chunk indexed before
  · query expansion: the translated variation is no longer halved (best score kept);
    Hinglish, abbreviations, GAD phrases translated; generic words and "कर"-inside-"करना"
    style substring matches gone; a phrase is not added again for each of its words
  · a failed search says so instead of "No context documents found"

Run:  uv run python tests/test_trace_fixes.py
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
DATA = Path(tempfile.mkdtemp(prefix="trace_fixes_"))
os.environ.update(PIPELINE="fg2", PIPELINE_DATA_ROOT=str(DATA),
                  CHIPPY_QDRANT_LOCAL_PATH=str(DATA / "db"), CHIPPY_QDRANT_COLLECTION="t")
sys.path[:0] = [str(REPO / "core"), str(REPO / "core" / "04_embeddings_and_kg" / "scripts")]

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


# ── a bot with four scraped web pages sharing the site template ──────────────
MENU = ["# GAD CG | General Administration Department", "", "भाषा बदलें :", "हिंदी", "English",
        "|| सेवाएं ||", "समय सीमा सॉफ्टवेयर", "विभागीय संरचना", "नियम तथा परिपत्र"]
FOOT = ["|| मुख्य लिंक ||", "जनशिकायत", "दावा त्याग: इस साईट का निर्माण एनआईसी द्वारा किया गया है।"]
BODIES = {
    "web1": ["विभाग कार्मिक सूची", "नाम", "1", "Shri A. Kumar", "Chief Secretary"],
    "web2": ["सामान्य प्रशासन विभाग राज्य शासन का प्रमुख विभाग है।", "नाम", "1", "सेवा नियम बनाना"],
    "web3": ["मंत्रालय परिपत्र", "नाम", "1", "परिपत्र दिनांक 01.01.2026"],
    "web4": ["सम्मान एवं अनुदान", "अहिंसा पुरस्कार"],
}
docs = {}
for d, body in BODIES.items():
    (DATA / "stage2" / d).mkdir(parents=True)
    (DATA / "stage2" / d / "structured.md").write_text("\n".join(MENU + body + FOOT), encoding="utf-8")
    docs[d] = {"id": d, "doc_dir": d, "source_type": "web", "status": "processed"}
(DATA / "stage2" / "pdf1").mkdir(parents=True)
(DATA / "stage2" / "pdf1" / "structured.md").write_text("छत्तीसगढ़ शासन\nभाषा बदलें :\nआदेश", encoding="utf-8")
docs["pdf1"] = {"id": "pdf1", "doc_dir": "pdf1", "source_type": "pdf", "status": "processed"}
(DATA / "documents.json").write_text(json.dumps({"documents": list(docs.values())}), encoding="utf-8")

import web_boilerplate as wb            # noqa: E402
import chunk_builder as cb              # noqa: E402
import rag_pipeline as rp               # noqa: E402
import answer_prompt as ap              # noqa: E402

# ── 1. prompt ────────────────────────────────────────────────────────────────
check("Greetings" not in ap.RULES and "Hello! Ask me" not in ap.RULES and "small talk" not in ap.RULES.lower(),
      "the answer prompt has no greeting rule and no reply to copy")
system, *_ = ap.build_messages("q", [], rules=ap.RULES, language_rule="LANG", closing_line="c",
                               budget=100, count=len, clean=str, label=lambda s: (s, None), terms=[])
check(system.startswith("You are the GAD Governance Assistant.") and "{assistant}" not in system
      and "{language_rule}" not in system, "the prompt names the bot by its pipelines.json label")
reg = json.loads((REPO / "pipelines.json").read_text(encoding="utf-8"))
check(reg["fg"]["label"] == "CG Finance Intelligence AI" and "GAD" not in reg["fg"]["label"],
      "…so the Finance bot is no longer told it is the GAD assistant")
system, *_ = ap.build_messages("q", [], rules=ap.SYNTH_RULES, language_rule="L", closing_line="c",
                               budget=100, count=len, clean=str, label=lambda s: (s, None), terms=[])
check("{assistant}" not in system and "timeline" in system, "thinking mode's rules get the name too")

# ── 2. small talk ────────────────────────────────────────────────────────────
src = (REPO / "core" / "05_webui" / "app.py").read_text(encoding="utf-8")
ns = {"re": re}
exec(src[src.index("_GREETING = ("):src.index("@app.route('/api/query', methods=['POST'])")], ns)
reply = lambda q: (ns["_greeting_result"](q) or {}).get("answer")      # noqa: E731
check(reply("thanks").startswith("You're welcome") and reply("ok thank you sir").startswith("You're welcome")
      and reply("धन्यवाद जी").startswith("आपका स्वागत है") and reply("dhanyavad").startswith("You're welcome"),
      "thanks (English, Hinglish, Hindi) gets a you're-welcome reply")
check(reply("how are you?").startswith("I'm here") and reply("aap kaise hain").startswith("I'm here")
      and reply("bye").startswith("Goodbye") and reply("hi").startswith("Hello")
      and reply("नमस्ते").startswith("नमस्ते"), "how are you / bye / greetings answered without a search")
check(all(reply(q) is None for q in ("what is gad", "ok", "ji", "Hi, what is the pension rule?",
                                     "high court order", "thanks for the transfer policy details")),
      "a question (or a lone 'ok') is never answered as small talk")

# ── 3. site template ─────────────────────────────────────────────────────────
pages = ["\n".join(MENU + b + FOOT) for b in BODIES.values()]
tmpl = wb.template_lines(pages)
check({"भाषा बदलें :", "|| सेवाएं ||", "GAD CG | General Administration Department", "जनशिकायत"} <= tmpl
      and "Shri A. Kumar" not in tmpl, "template lines: the ones on at least half of the web pages")
check("नाम" in tmpl and "1" in tmpl, "(a common content line can be 'template' by count…)")
page = wb.strip_page(pages[0], tmpl)
check(page.startswith("विभाग कार्मिक सूची") and page.endswith("Chief Secretary") and "\nनाम\n1\n" in page
      and "भाषा बदलें" not in page and "जनशिकायत" not in page,
      "…but only the start and end of a page are cut: 'नाम' and '1' inside the content stay")
only_menu = "\n".join(MENU + FOOT)
check(wb.strip_page(only_menu, tmpl) == only_menu, "a page with almost nothing else keeps its text")
chunk = "# Chunk 1\nDocument: web1\n---\n\n[वेब पेज · सामान्य प्रशासन विभाग] dept\n\n" + "\n".join(MENU + BODIES["web2"][:1])
cut = wb.strip_chunk(chunk, tmpl, "[वेब पेज · सामान्य प्रशासन विभाग] dept")
check(cut.startswith("# Chunk 1\nDocument: web1\n---\n") and "[वेब पेज · सामान्य प्रशासन विभाग] dept\n\nसामान्य प्रशासन विभाग राज्य" in cut
      and "भाषा बदलें" not in cut, "a stored chunk keeps its header and context line, loses the menu")
menu_chunk = "# Chunk 1\nDocument: web1\n---\n\n[ctx]\n\n" + "\n".join(MENU)
check(wb.strip_chunk(menu_chunk, tmpl, "[ctx]").rstrip().endswith("[ctx]"),
      "a chunk that is only the menu keeps nothing but header + context line")
check(wb.for_registry(DATA / "documents.json", DATA / "stage2") == tmpl, "the bot's template from its web pages")

check(cb.version_for("web") == f"{cb.CHUNKER_VERSION} + {cb.WEB_TEMPLATE_VERSION}"
      and cb.version_for("pdf") == cb.CHUNKER_VERSION == cb.version_for(None),
      "only web pages get the new chunker label (so only they re-embed)")
import doc_pipeline as dp               # noqa: E402
check(dp.chunker_version({"source_type": "web"}) == cb.version_for("web")
      and dp.chunker_version({"source_type": "pdf"}) == cb.CHUNKER_VERSION == dp.chunker_version(),
      "doc_pipeline.chunker_version per document")

def hit(source, text, ctx=None, pid=1):
    return {"point": SimpleNamespace(id=pid, payload={"source": source, "text": text, "context_line": ctx,
                                                      "chunk": "1"}), "score": 1.0, "rank": 1}
web_hit = hit("web1", "# Chunk 1\nDocument: web1\n---\n\n[ctx]\n\n" + "\n".join(MENU + BODIES["web1"]), "[ctx]")
pdf_text = "# Chunk 1\nDocument: pdf1\n---\n\nभाषा बदलें :\nआदेश"
out = rp.without_site_template([web_hit, hit("pdf1", pdf_text, pid=2)])
check("भाषा बदलें" not in out[0]["point"].payload["text"] and "Shri A. Kumar" in out[0]["point"].payload["text"]
      and out[1]["point"].payload["text"] == pdf_text,
      "evidence: a web chunk indexed before loses the menu; a PDF chunk is untouched")
check("भाषा बदलें" not in rp.readable_text(web_hit["point"].payload)
      and web_hit["point"].payload["text"].count("भाषा बदलें") == 1,
      "the reranker reads the same cleaned text; the stored hit is not changed")

# ── 4. query expansion ───────────────────────────────────────────────────────
tr = rp.glossary_translations
check("सामान्य प्रशासन विभाग" in tr("what is gad"), "'gad' -> सामान्य प्रशासन विभाग")
check(tr("anukampa niyukti ke liye max age kitni honi chahiye?") == ["अनुकंपा नियुक्ति"],
      "Hinglish 'anukampa niyukti' -> अनुकंपा नियुक्ति")
check(tr("अर्जित अवकाश कितने दिन का मिलता है?") == ["earned leave"] and "holiday" not in tr("अवकाश"),
      "अर्जित अवकाश <-> earned leave; अवकाश is not 'holiday'")
check(tr("What is the dearness allowance for state government employees?") == ["महंगाई भत्ता"],
      "generic words (state, government, employees) add nothing")
check(tr("compassionate appointment").count("अनुकंपा नियुक्ति") == 1 and "अनुकंपा" not in tr("compassionate appointment"),
      "a matched phrase is not added again for each of its words")
check("tax" not in tr("आवेदन कैसे करना है?") and "rules" not in tr("नियमितीकरण का आदेश"),
      "Hindi terms match whole words: 'कर' is not found inside 'करना', 'नियम' not inside 'नियमितीकरण'")
check(tr("नियम क्या हैं") in (["rules"], ["rule"]) and "anukampa" not in " ".join(tr("अनुकंपा नियुक्ति")),
      "Hindi -> English: one of rule/rules; no Roman-Hindi spelling added back")

# merge: each chunk keeps its best score across variations (no halving)
class FakeQdrant:
    def query_batch_points(self, collection_name, requests):
        a, b = SimpleNamespace(id="hi_doc", score=0.30, payload={}), SimpleNamespace(id="en_doc", score=0.47, payload={})
        a2 = SimpleNamespace(id="hi_doc", score=0.62, payload={})
        return [SimpleNamespace(points=[b, a]), SimpleNamespace(points=[a2])]

saved = (rp.ensure_models_loaded, rp.encode_queries, rp.ensure_qdrant_client)
try:
    rp.ensure_models_loaded = lambda: None
    rp.encode_queries = lambda qs: [([0.1], {}) for _ in qs]
    rp.ensure_qdrant_client = lambda: FakeQdrant()
    _res, scores, _sp = rp.multi_query_retrieval("earned leave rules")
    scores = dict(scores)
    check(scores == {"hi_doc": 0.62, "en_doc": 0.47},
          "a chunk the translated variation found keeps its own score (0.62 > 0.47), not half of it")
finally:
    rp.ensure_models_loaded, rp.encode_queries, rp.ensure_qdrant_client = saved

# ── 5. a failed search is reported ───────────────────────────────────────────
saved = rp.multi_query_retrieval
try:
    def boom(q):
        raise ConnectionError("Qdrant at 127.0.0.1:6333 refused the connection")
    rp.multi_query_retrieval = boom
    check(rp.retrieve_context("q") is None and "refused" in (rp.last_retrieval_error() or ""),
          "a search that fails records why (the chat says the search failed)")
    rp.multi_query_retrieval = lambda q: (None, [], {})
    check(rp.retrieve_context("q") is None and rp.last_retrieval_error() is None,
          "a search that finds nothing is not reported as a failure")
finally:
    rp.multi_query_retrieval = saved
web = (REPO / "core" / "05_webui" / "app.py").read_text(encoding="utf-8")
check(web.count("_search_failed() or 'No context documents found for this query'") == 1
      and "failed or 'No context documents found for this query'" in web,
      "both chat paths use it before 'No context documents found'")

# ── 6. the reranker (real model, when this machine has it) ───────────────────
cache = Path(os.getenv("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" / "models--BAAI--bge-reranker-v2-m3"
if not cache.exists():
    print("SKIP: bge-reranker-v2-m3 is not downloaded here — reranker scores not compared")
else:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    import torch                            # noqa: E402
    from sentence_transformers import CrossEncoder   # noqa: E402
    pairs = [["what is gad", "सामान्य प्रशासन विभाग (GAD) राज्य शासन का प्रमुख विभाग है।"],
             ["what is gad", "भाषा बदलें : हिंदी English || सेवाएं || समय सीमा सॉफ्टवेयर"],
             ["What is the maximum age for compassionate appointment?",
              "अनुकंपा नियुक्ति हेतु आवेदक की अधिकतम आयु 45 वर्ष होगी।"]]
    ours = rp.CrossEncoderReranker(rp.RERANK_MODEL, max_length=1024).compute_score(pairs, normalize=True)
    ref = CrossEncoder(rp.RERANK_MODEL, max_length=1024, activation_fn=torch.nn.Sigmoid()).predict(pairs).tolist()
    check(max(abs(a - b) for a, b in zip(ours, ref)) < 1e-4,
          f"reranker scores = sentence-transformers' cross-encoder ({[round(x, 4) for x in ours]})")
    check(ours[0] > 0.9 and ours[1] < 0.01, "the real description ranks far above the site menu")

print(f"\nALL {len(PASSED)} TRACE-FIX TESTS PASSED")
