#!/usr/bin/env python
"""Retrieval eval on the real demo questions: does the evidence reach the answer model?

Questions + evidence: tests/eval/retrieval_questions.json. A question counts as
answered by retrieval when, in the evidence the answer prompt is actually built
from (answer_prompt.build_evidence, its token budget), every `all` pattern occurs
inside one passage window and/or a passage of a `doc`-matching document is there.

Two modes:
  --build old|new   a THROWAWAY index (temp dir) of a fixed sample — every document
                    that holds an answer plus --docs others (seeded) — chunked the
                    old way (Docling HybridChunker, as indexed today) or the new way
                    (core/chunk_builder.py). Same sample, same retrieval, so the two
                    chunkers are compared on equal footing. Nothing else is touched.
  --live            the bot's own index (on the GPU VM after the index phase).

    PIPELINE=fg  python scripts/eval_retrieval.py --build old --docs 150
    PIPELINE=fg  python scripts/eval_retrieval.py --build new --docs 150
    PIPELINE=fg2 python scripts/eval_retrieval.py --live

Results: one line per question, a summary, and logs/eval/<pipeline>-<mode>-<time>.json.
"""
from importlib import import_module
import argparse
import json
import os
import random
import re
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
QUESTIONS = REPO / "tests" / "eval" / "retrieval_questions.json"


def norm(t: str) -> str:
    dm = import_module("01_preprocessing.doc_metadata")
    t = dm.prep(t or "").replace("‍", "").replace("‌", "")
    return re.sub(r"\s+", " ", t)


def has_all(text: str, pats: list, window: int) -> bool:
    rx = [re.compile(p, re.I) for p in pats]
    for m in rx[0].finditer(text):
        seg = text[max(0, m.start() - window):m.end() + window]
        if all(r.search(seg) for r in rx[1:]):
            return True
    return False


def doc_matches(rec: dict, pat: str) -> bool:
    hay = " ".join(str(x or "") for x in (rec.get("source_url"), rec.get("title"),
                                          (rec.get("listing") or {}).get("title")))
    return bool(re.search(pat, norm(hay), re.I))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build", choices=["old", "new"])
    g.add_argument("--live", action="store_true")
    g.add_argument("--reuse", metavar="DIR",
                   help="evaluate a throwaway index kept by an earlier --build --keep (DIR printed then); "
                        "quick for comparing evidence settings (ANSWER_EVIDENCE_TOKENS, PASSAGE_MAX_TOKENS…)")
    ap.add_argument("--keep", action="store_true", help="--build: keep the throwaway index for --reuse")
    ap.add_argument("--docs", type=int, default=150, help="--build: documents besides the answer-holding ones")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--num-context", type=int, default=8)
    ap.add_argument("--max-chars", type=int, default=120000, help="--build: leave out bigger documents")
    ap.add_argument("--plan", action="store_true", help="--build: show the sample and stop")
    ap.add_argument("--gold-per-q", type=int, default=6,
                    help="--build: documents sampled per `doc` question (e.g. 22 civil lists -> 6)")
    args = ap.parse_args()

    pipeline = os.environ.get("PIPELINE") or sys.exit("set PIPELINE=fg|fg2|chips")
    tmp = None
    if args.build or args.reuse:
        # A throwaway index is a local directory, created and removed here. On a Qdrant
        # server (QDRANT_MODE=remote) it would be a collection on the shared server that
        # is never removed, and the next --build would add to it. --live uses the server.
        os.environ["QDRANT_MODE"] = "local"
    if args.build:
        # the throwaway store must be chosen BEFORE rag_pipeline is imported
        tmp = tempfile.mkdtemp(prefix=f"eval_{pipeline}_{args.build}_")
        os.environ["CHIPPY_QDRANT_LOCAL_PATH"] = tmp
        os.environ["CHIPPY_QDRANT_COLLECTION"] = f"eval_{args.build}"
    elif args.reuse:
        kept = json.loads((Path(args.reuse) / "eval_index.json").read_text(encoding="utf-8"))
        os.environ["CHIPPY_QDRANT_LOCAL_PATH"] = args.reuse
        os.environ["CHIPPY_QDRANT_COLLECTION"] = kept["collection"]
        args.variant_label = kept["variant"]
    sys.path.insert(0, str(REPO / "core"))
    sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))
    import pipeline_config as pc
    dm = import_module("01_preprocessing.doc_metadata")
    import rag_pipeline as rp
    import answer_prompt as ap_

    spec = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    window = spec.get("window", 400)
    qs = [q for q in spec["questions"] if q["pipeline"] == pipeline]
    meta = json.loads((pc.DATA_ROOT / "doc_metadata.json").read_text(encoding="utf-8"))["documents"]
    by_dir = {r["doc_dir"]: r for r in meta.values()}

    def md_of(r):
        p = pc.paths.stage2 / r["doc_dir"] / "structured.md"
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""

    if args.build:
        texts = {d: norm(md_of(r)) for d, r in by_dir.items()}
        gold = set()
        for q in qs:
            if q.get("all"):
                gold |= {d for d, t in texts.items() if t and has_all(t, q["all"], window)}
            if q.get("doc"):
                m = sorted(d for d, r in by_dir.items() if doc_matches(r, q["doc"]) and texts.get(d))
                gold |= set(random.Random(args.seed).sample(m, min(args.gold_per_q, len(m))))
        # Documents over --max-chars stay out of the sample (both variants alike): a
        # CPU embeds ~1 chunk/s, and the huge ones are mostly commission reports where
        # the figure means something else. The full-size check is --live on the VM.
        big = {d for d in by_dir if len(texts.get(d) or "") > args.max_chars}
        gold_in = sorted(gold - big)
        rest = sorted(d for d in by_dir if d not in gold and d not in big and texts.get(d))
        sample = gold_in + sorted(random.Random(args.seed).sample(rest, min(args.docs, len(rest))))
        chars = sum(len(texts[d]) for d in sample)
        print(f"[eval] {pipeline} --build {args.build}: {len(gold_in)} answer-holding "
              f"({len(gold & big)} over {args.max_chars} chars left out) + {len(sample) - len(gold_in)} "
              f"other documents, {chars:,} chars -> {tmp}", flush=True)
        for q in qs:
            if q.get("all") and not any(has_all(texts[d], q["all"], window) for d in gold_in):
                print(f"[eval]   {q['id']}: its evidence is only in left-out documents", flush=True)
        if args.plan:
            return
        build_index(sample, by_dir, md_of, args.build, rp, pc)

    out, t0 = [], time.time()
    for q in qs:
        results = rp.retrieve_context(q["q"], num_context=args.num_context) or []
        evidence, docs = ap_.build_evidence(results, budget=ap_.EVIDENCE_TOKENS, count=rp._count_tokens_fn(),
                                            clean=rp.clean_chunk_text, label=rp.source_label,
                                            terms=rp.query_terms(q["q"]))
        ev = norm(evidence)
        retrieved = norm("\n\n".join(rp.clean_chunk_text(r["point"].payload.get("text", "")) for r in results))
        rdocs = [r["point"].payload.get("source") for r in results]
        hit = hit_any = None
        if not q.get("absent"):
            checks, checks_any = [], []
            if q.get("all"):
                checks.append(has_all(ev, q["all"], window))
                checks_any.append(has_all(retrieved, q["all"], window))
            if q.get("doc"):
                checks.append(any(doc_matches(by_dir.get(d.source, {}), q["doc"]) for d in docs))
                checks_any.append(any(doc_matches(by_dir.get(s, {}), q["doc"]) for s in rdocs))
            hit, hit_any = all(checks), all(checks_any)
        row = {"id": q["id"], "q": q["q"], "hit": hit, "retrieved_hit": hit_any,
               "evidence_tokens": ap_.estimate_tokens(evidence), "passages": sum(len(d.passages) for d in docs),
               "docs": [by_dir.get(d.source, {}).get("title") or d.source for d in docs][:6],
               "chunk_types": sorted({r["point"].payload.get("chunk_type", "text") for r in results})}
        out.append(row)
        mark = "—" if hit is None else ("HIT " if hit else ("in-retrieval-not-budget" if hit_any else "MISS"))
        print(f"{q['id']:7s} {mark:24s} {row['evidence_tokens']:5d} tok  {q['q'][:60]}", flush=True)

    scored = [r for r in out if r["hit"] is not None]
    n = len(scored)
    mode = (f"build-{args.build}" if args.build else
            f"reuse-{args.variant_label}" if args.reuse else "live")
    settings = {k: os.getenv(k) for k in ("ANSWER_EVIDENCE_TOKENS", "PASSAGE_MAX_TOKENS", "RERANK_ENABLED")
                if os.getenv(k)}
    summary = {"pipeline": pipeline, "mode": mode + "".join(f"-{k.split('_')[0].lower()}{v}" for k, v in settings.items()),
               "settings": settings,
               "questions": n, "hits": sum(r["hit"] for r in scored),
               "retrieved_hits": sum(r["retrieved_hit"] for r in scored),
               "avg_evidence_tokens": round(sum(r["evidence_tokens"] for r in out) / max(1, len(out))),
               "seconds": round(time.time() - t0)}
    print(f"\n[eval] {summary['mode']}: {summary['hits']}/{n} answers reach the model "
          f"({summary['retrieved_hits']}/{n} anywhere in the retrieved chunks), "
          f"avg evidence {summary['avg_evidence_tokens']} tokens", flush=True)
    logdir = REPO / "logs" / "eval"
    logdir.mkdir(parents=True, exist_ok=True)
    path = logdir / f"{pipeline}-{summary['mode']}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps({"summary": summary, "results": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[eval] -> {path}")
    rp.close_qdrant_client()
    if tmp and args.keep:
        (Path(tmp) / "eval_index.json").write_text(json.dumps(
            {"collection": f"eval_{args.build}", "variant": args.build, "pipeline": pipeline}), encoding="utf-8")
        print(f"[eval] index kept: --reuse {tmp}")
    elif tmp:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def build_index(sample, by_dir, md_of, variant, rp, pc):
    """Chunk + embed + upsert the sample into the throwaway collection."""
    import uuid
    from qdrant_client.models import PointStruct, VectorParams, Distance
    rp.ensure_models_loaded()
    client = rp.ensure_qdrant_client()
    coll = rp.COLLECTION_NAME
    if not client.collection_exists(coll):
        client.create_collection(coll, vectors_config=VectorParams(size=1024, distance=Distance.COSINE))
    if variant == "new":
        import chunk_builder as cb
        tok = rp.model.tokenizer
        count = lambda s: len(tok.encode(s, add_special_tokens=False))      # noqa: E731
    else:
        sys.path.insert(0, str(REPO / "core" / "03_chunking"))
        import logging
        from chunk_stage2_output import Stage2Chunker
        logging.getLogger("chunk_stage2_output").setLevel(logging.WARNING)
        logging.getLogger("docling").setLevel(logging.WARNING)
        chunker = Stage2Chunker(model="BAAI/bge-m3", max_tokens=1024)
    t0, total = time.time(), 0
    for i, dd in enumerate(sample, 1):
        rec = by_dir[dd]
        md = md_of(rec)
        if variant == "new":
            chunks = cb.build_chunks(md, rec, count, pc.paths.stage2 / dd)
            embed = [c.body for c in chunks]
            payloads = [cb.payload(c, rec, doc_id=rec["doc_id"], doc_dir=dd, file=f"{dd}/{c.n}") for c in chunks]
        else:
            with tempfile.TemporaryDirectory() as td:
                chunker.chunk_document(pc.paths.stage2 / dd / "structured.md", Path(td), None, pdf_name=dd)
                files = sorted(Path(td).glob("*_chunk_*.txt"))
                embed = [f.read_text(encoding="utf-8").strip() for f in files]
            payloads = [{"text": t, "source": dd, "doc_id": rec["doc_id"], "chunk": str(k + 1),
                         "file": f"{dd}/{k + 1}"} for k, t in enumerate(embed)]
        if not embed:
            continue
        enc = rp.model.encode(embed, batch_size=8, max_length=1024)
        dense, sparse = enc["dense_vecs"], enc.get("lexical_weights") or [None] * len(embed)
        points = []
        for k, p in enumerate(payloads):
            if sparse[k] is not None:
                p["sparse_embedding"] = {str(a): float(b) for a, b in dict(sparse[k]).items()}
            points.append(PointStruct(id=str(uuid.uuid4()), vector=dense[k].tolist(), payload=p))
        for k in range(0, len(points), 256):          # a server refuses requests over 32 MB
            client.upsert(collection_name=coll, points=points[k:k + 256])
        total += len(points)
        if i % 25 == 0 or i == len(sample):
            print(f"[eval] indexed {i}/{len(sample)} documents, {total} chunks, {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
