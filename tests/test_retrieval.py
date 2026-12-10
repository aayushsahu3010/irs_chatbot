"""Retrieval-path tests that run against a real (throwaway) Qdrant collection.

Run:  uv run python tests/test_retrieval.py

No project data is touched: the module is pointed at a temp DB + collection through
the env vars rag_pipeline already honours (CHIPPY_QDRANT_LOCAL_PATH /
CHIPPY_QDRANT_COLLECTION), and the directory is deleted at the end.

Covers the parts of retrieve_context that are easy to break silently and expensive
to debug in production:
  * expand_with_neighbors — one batched OR-filter scroll must return exactly the
    adjacent chunks, score them as supporting context, and tolerate a missing
    neighbour (last chunk of a document) or an empty result set.
  * query_batch_points — the batched dense-search call must come back one response
    per request, with payloads attached (payload carries source/chunk/text, so a
    silent with_payload regression would empty every answer).
  * hybrid_search — RRF fusion must stay monotonically ranked.

Deliberately does NOT load bge-m3: these are the wiring bugs, and keeping the suite
model-free means it runs in seconds and in CI.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

TMP = tempfile.mkdtemp(prefix="ragtest_")
os.environ["CHIPPY_QDRANT_LOCAL_PATH"] = TMP
os.environ["CHIPPY_QDRANT_COLLECTION"] = "testcol"
os.environ.setdefault("PIPELINE", "chips")

sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))
import rag_pipeline as rp                                    # noqa: E402
from qdrant_client.http import models as qm                  # noqa: E402

DIM = 8
PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


def seed(client):
    """Two documents, three chunks each; chunk N's neighbour is chunk N+1."""
    client.create_collection(
        "testcol", vectors_config=qm.VectorParams(size=DIM, distance=qm.Distance.COSINE))
    pts, pid = [], 0
    for src in ("docA", "docB"):
        for c in (1, 2, 3):
            pid += 1
            pts.append(qm.PointStruct(
                id=pid,
                vector=[float((pid + i) % 5) / 5.0 for i in range(DIM)],
                payload={"source": src, "chunk": str(c), "text": f"{src} chunk {c} text",
                         "file": f"{src}_{c}.txt", "sparse_embedding": {"kw": 1.0}}))
    client.upsert("testcol", points=pts)
    return pts


def main():
    # Go through the production accessor, not a bare QdrantClient: that way the suite
    # also exercises the "one client per process, ownership claimed first" path, and a
    # regression that reintroduces a second opener shows up here rather than in prod.
    client = rp.ensure_qdrant_client()
    rp.COLLECTION_NAME = "testcol"
    pts = seed(client)

    # ── expand_with_neighbors: one batched lookup, exact neighbours ──────────
    results = []
    for p in pts:
        if p.payload["chunk"] == "1":
            pt = client.retrieve("testcol", ids=[p.id], with_payload=True)[0]
            results.append({"point": pt, "score": 1.0, "rank": len(results) + 1})

    out = rp.expand_with_neighbors(client, results)
    extras = [r for r in out if "neighbor_of" in r]
    got = sorted((r["point"].payload["source"], r["point"].payload["chunk"]) for r in extras)
    check(got == [("docA", "2"), ("docB", "2")], f"neighbour expansion returns exactly {got}")
    check(all(abs(r["score"] - 0.5) < 1e-9 for r in extras),
          "neighbour scored as supporting context (half of parent)")

    # docA#3 is the last chunk: #2 exists, #4 does not. Expansion is bidirectional,
    # so the correct result is parent + #2 — the absent #4 must simply contribute
    # nothing rather than raising. (This assertion used to expect parent-only, from
    # when expansion looked forward only; the function gained the backward direction
    # to recover a figure stated BEFORE the list it introduces.)
    last = client.retrieve("testcol", ids=[3], with_payload=True)[0]
    grew = rp.expand_with_neighbors(client, [{"point": last, "score": 1.0, "rank": 1}])
    added = [r["point"].payload["chunk"] for r in grew if "neighbor_of" in r]
    check(len(grew) == 2 and added == ["2"],
          "missing neighbour adds nothing and does not raise")
    check(rp.expand_with_neighbors(client, []) == [], "empty result set handled")

    # ── batched dense search returns one response per request, with payload ──
    resps = client.query_batch_points(collection_name="testcol", requests=[
        qm.QueryRequest(query=[0.2] * DIM, limit=3, with_payload=True),
        qm.QueryRequest(query=[0.6] * DIM, limit=3, with_payload=True)])
    check(len(resps) == 2, "query_batch_points returns one response per request")
    check(all(getattr(r, "points", None) and r.points[0].payload.get("source") for r in resps),
          "batched responses carry payloads")

    # ── RRF fusion stays ranked ──────────────────────────────────────────────
    hs = rp.hybrid_search([(1, 0.9), (2, 0.8), (4, 0.7)], [(2, 0.5), (4, 0.4)], alpha=0.6)
    check(len(hs) == 3 and hs[0][1] >= hs[-1][1], "hybrid_search fuses and ranks")

    # ── answer language follows the QUESTION, not the documents ─────────────
    # Roman-script Hindi ("mujhe chutti ke niyam batao") used to count as English
    # because detection was a Devanagari-vs-Latin character count, so Hinglish
    # questions came back as formal English. It is now recognised — and answered in
    # Devanagari "hi", not Roman "hinglish": a romanized question is still a Hindi
    # question, and the government audience wants a clean register rather than a
    # mixed one (see the note in detect_query_language, which is where that choice
    # is made and where to flip it back).
    lang_cases = [
        ("What are the leave rules for deputation officers?", "en"),
        ("Which notice supersedes the 2019 circular?", "en"),
        ("Show me the budget allocation and revised estimates", "en"),
        ("अवकाश के नियम क्या हैं?", "hi"),
        ("निर्णय क्या लिया गया", "hi"),
        ("mujhe chutti ke niyam batao", "hi"),
        ("kya is order ke according leave milega?", "hi"),
        ("kaun sa notice apply hoga is case mein", "hi"),
    ]
    wrong = [(q, rp.detect_query_language(q), want) for q, want in lang_cases
             if rp.detect_query_language(q) != want]
    check(not wrong, f"language detection: all {len(lang_cases)} cases (hi/hinglish/en)")

    for _q, want in lang_cases:
        lang, rule, closing, label = rp.language_directive(_q)
        assert lang == want and rule and closing and label, f"directive broken for {want}"
    check(True, "language_directive returns a rule, closing line and label for every language")

    # ── reranker: re-orders the hybrid candidates, the rest of the path still applies ──
    class FakeReranker:
        def __init__(self, scores, fail=False):
            self.scores, self.fail, self.pairs = scores, fail, []

        def compute_score(self, pairs, normalize=True):
            if self.fail:
                raise RuntimeError("CUDA out of memory")
            self.pairs = pairs
            return [next((v for k, v in self.scores.items() if k in t), 0.001) for _, t in pairs]

    all_pts = client.retrieve("testcol", ids=[p.id for p in pts], with_payload=True)
    hybrid_order = [(p.id, 1.0 - i * 0.01) for i, p in enumerate(all_pts)]   # docA#1 first
    scores = {"docB chunk 3": 0.9, "docA chunk 2": 0.6, "docB chunk 1": 0.3}
    saved = (rp.RERANK_ENABLED, rp.reranker, rp.multi_query_retrieval, rp.LEXICAL_ARM_ENABLED)
    try:
        rp.RERANK_ENABLED, rp.reranker = True, FakeReranker(scores)
        got = rp.rerank_candidates("q", all_pts, min_score=0.5, min_k=3)
        check([s for _, s in got] == [0.9, 0.6, 0.3],
              "rerank_candidates: best first; below the floor dropped, but at least min_k kept")
        check(rp.reranker.pairs[0][0] == "q" and all(t for _, t in rp.reranker.pairs),
              "the reranker reads (question, chunk text) pairs")

        rp.multi_query_retrieval = lambda q: (type("M", (), {"points": all_pts})(), hybrid_order, None)
        rp.LEXICAL_ARM_ENABLED = False
        res = rp.retrieve_context("q", num_context=2)
        top = [(r["point"].payload["source"], r["point"].payload["chunk"]) for r in res
               if "neighbor_of" not in r]
        check(top == [("docB", "3"), ("docA", "2")],
              f"retrieve_context follows the reranked order, not the hybrid one: {top}")
        check(any("neighbor_of" in r for r in res), "neighbour expansion still runs after reranking")

        rp.reranker = FakeReranker(scores, fail=True)
        res = rp.retrieve_context("q", num_context=2)
        check(res and res[0]["point"].payload["chunk"] == "1" and res[0]["point"].payload["source"] == "docA",
              "a reranker failure falls back to the hybrid order instead of failing the query")
    finally:
        rp.RERANK_ENABLED, rp.reranker, rp.multi_query_retrieval, rp.LEXICAL_ARM_ENABLED = saved

    # ── doc cards only bring a document in; they never take a real chunk's slot ──
    client.upsert("testcol", points=[
        qm.PointStruct(id=101, vector=[0.3] * DIM, payload={"source": "docA", "chunk": "card",
                       "chunk_type": "doc_card", "text": "docA card", "file": "docA_card"}),
        qm.PointStruct(id=102, vector=[0.4] * DIM, payload={"source": "docC", "chunk": "card",
                       "chunk_type": "doc_card", "text": "docC card", "file": "docC_card"})])
    pts2 = client.retrieve("testcol", ids=[101, 102] + [p.id for p in pts], with_payload=True)
    order = [(p.id, 1.0 - i * 0.01) for i, p in enumerate(pts2)]          # both cards rank first
    saved = (rp.multi_query_retrieval, rp.LEXICAL_ARM_ENABLED, rp.RERANK_ENABLED)
    try:
        rp.multi_query_retrieval = lambda q: (type("M", (), {"points": pts2})(), order, None)
        rp.LEXICAL_ARM_ENABLED, rp.RERANK_ENABLED = False, False
        res = rp.retrieve_context("q", num_context=4)
        cards = [r["point"].payload["source"] for r in res if r["point"].payload.get("chunk_type") == "doc_card"]
        check(cards == ["docC"], f"docA's card gives way to docA's own chunk; docC's card stays -> {cards}")
        check(sum(1 for r in res if "neighbor_of" not in r) == 4, "the freed slot is refilled")
    finally:
        rp.multi_query_retrieval, rp.LEXICAL_ARM_ENABLED, rp.RERANK_ENABLED = saved

    # ── the document list is EVIDENCE for "which documents" questions, not the answer ──
    import json
    from types import SimpleNamespace
    meta_dir = Path(tempfile.mkdtemp(prefix="ragmeta_"))
    (meta_dir / "doc_metadata.json").write_text(json.dumps({"documents": {
        "x1": {"doc_id": "x1", "doc_dir": "docA", "doc_type": "circular", "title": "अवकाश संबंधी परिपत्र",
               "issue_date": "2026-08-01", "order_number": "F-9/2026", "status": "current",
               "source_url": "https://x/a.pdf"}}}), encoding="utf-8")
    saved_pc = rp.pc
    # The prompt is sized against the answer model's window; a stand-in, so this test
    # does not need a model server running.
    saved_llm = (rp.llm_client.client, rp._count_tokens_fn)
    stub_llm = SimpleNamespace(evidence_budget=lambda *a, **k: 6000, count_tokens=lambda text=None, messages=None: len(text or "") // 4)
    try:
        rp.llm_client.client = lambda: stub_llm
        rp._count_tokens_fn = lambda: (lambda t: max(1, len(t) // 4))
        rp.pc = SimpleNamespace(DATA_ROOT=meta_dir, paths=saved_pc.paths)
        some = [{"point": client.retrieve("testcol", ids=[1], with_payload=True)[0], "score": 0.5, "rank": 1}]
        got = rp.with_catalogue("नवीनतम परिपत्र कौन से हैं?", some)
        check(len(got) == 2 and got[0]["point"].payload["source"] == rp.CATALOGUE_SOURCE and got[1] is some[0],
              "a catalogue question: the document list goes IN FRONT of the passages, which stay")
        check(rp.with_catalogue("अवकाश के नियम क्या हैं?", some) is some,
              "a question that is not a catalogue question is left alone")
        system, user, sources, lang = rp.build_answer_messages("नवीनतम परिपत्र कौन से हैं?", some)
        check("विभाग के दस्तावेज़ों की सूची" in user and "क्र. F-9/2026" in user and user.index("[1]") < user.index("[2]"),
              "the list reaches the answer prompt as passage [1], with the documents' numbers and dates")
        check(rp.source_label("docA")[0].startswith("अवकाश संबंधी परिपत्र · क्र. F-9/2026 · 01.08.2026"),
              "sources are named by title · number · date, not a file name")
    finally:
        rp.pc = saved_pc
        rp.llm_client.client, rp._count_tokens_fn = saved_llm
        shutil.rmtree(meta_dir, ignore_errors=True)

    client.close()
    print(f"\nALL {len(PASSED)} RETRIEVAL TESTS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        # Release the store before deleting it: Windows will not remove a directory
        # whose lock file is still open.
        rp.close_qdrant_client()
        shutil.rmtree(TMP, ignore_errors=True)
