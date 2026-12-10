#!/usr/bin/env python
"""Ingest the shipped corpus into the local vector DB (Qdrant).

The repo ships the *scraped input PDFs* and the *OCR text* (data/<bot>/stage2/
<hash>/structured.md) plus the registry (data/<bot>/documents.json). It does NOT
ship the vector store (data/<bot>/db) — that is what this script builds, so a
fresh clone can go straight to querying WITHOUT re-scraping or re-running OCR.

For every registered document that has a structured.md, this chunks the text,
embeds it with BAAI/bge-m3 (dense + sparse) and upserts into Qdrant, tagged with
doc_id — reusing core/doc_pipeline.index_document (the exact path the web UI uses
when an operator verifies a doc), so payloads match what the query flow expects.

Usage (from repo root, inside the venv):
    python scripts/ingest_corpus.py                 # all bots: chips, fg, fg2
    python scripts/ingest_corpus.py --bot fg        # one bot
    python scripts/ingest_corpus.py --bot all --force   # re-index everything
    python scripts/ingest_corpus.py --verified-only # only operator-verified docs

First run downloads the bge-m3 model (~2 GB) from Hugging Face; later runs are
offline. Safe to re-run: what to skip is decided by reading the vector DB back
(which doc_ids actually have vectors), NOT the registry's `indexed` flag — the
repo ships documents.json with indexed=true but does not ship the DB, so a fresh
clone must ignore the flag or it would build a half-empty store. --force re-indexes
everything regardless.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BOTS = ["chips", "fg", "fg2"]


def _report_device():
    """Print whether embedding will run on GPU (CUDA) or CPU, so it's obvious up
    front which you got. bge-m3 (via FlagEmbedding) auto-uses CUDA when torch sees
    it; the repo's pinned torch is CPU-only, so a GPU box needs a CUDA torch build
    (see the README 'GPU (CUDA) acceleration' section)."""
    try:
        import torch
        if torch.cuda.is_available():
            print(f"[GPU] CUDA available - embedding on GPU: {torch.cuda.get_device_name(0)} "
                  f"(torch {torch.__version__}, fp16 on)", flush=True)
        else:
            print(f"[CPU] No CUDA - embedding on CPU (torch {torch.__version__}). This is the "
                  f"slow path; for GPU install a CUDA torch build - see README "
                  f"'GPU (CUDA) acceleration'.", flush=True)
    except Exception as e:
        print(f"(device check skipped: {type(e).__name__}: {e})", flush=True)


def _db_doc_ids(collection: str) -> set:
    """The doc_ids that ACTUALLY have vectors in the local Qdrant store.

    This — not the registry's `indexed` flag — is the source of truth for
    "already indexed". The repo ships documents.json with `indexed: true` on
    many docs but does NOT ship the vector store (data/<bot>/db is regenerated).
    So on a fresh clone the flag is true while the DB is empty; trusting it would
    make ingest skip those docs and silently build a half-empty DB. Reading the
    DB back keeps ingest correct on a fresh clone and still resumable on re-runs.

    Uses the shared store handle, so this read and the upserts that follow share
    ONE client. (It used to open a second client and close it again before the
    embedding loop, hand-timing the file lock; that dance is what qdrant_store's
    per-process handle removes.)
    """
    import qdrant_store
    ids: set = set()
    client = qdrant_store.get_client(collection=collection)
    if not client.collection_exists(collection):
        return ids
    offset = None
    while True:
        points, offset = client.scroll(
            collection_name=collection, with_payload=["doc_id", "chunker"],
            with_vectors=False, limit=1000, offset=offset)
        for p in points:
            did = (p.payload or {}).get("doc_id")
            if did:
                ids.add(did)
                # points written before the chunker was recorded are the old one's
                _CHUNKERS.setdefault(did, set()).add((p.payload or {}).get("chunker") or "hybrid")
        if offset is None:
            break
    return ids


_CHUNKERS: dict = {}     # doc_id -> chunker versions its points were made with (filled by _db_doc_ids)


def _current(doc_id: str, version: str) -> bool:
    """Indexed with the chunker in use now. A document chunked another way is
    re-indexed by a plain re-run — after a chunker change, `gpu-vm.sh redo index`
    re-chunks exactly the documents that need it, no --force."""
    return _CHUNKERS.get(doc_id) == {version}


def _reconcile_registry(reg_path: Path, present: set) -> int:
    """Make documents.json agree with what's really in the DB, in one write.

    So the Documents panel never shows a doc as indexed when its vectors aren't
    there. Returns how many stale flags were corrected. index_document keeps the
    flag current as it indexes; this fixes the shipped-true-but-not-in-DB case
    (including docs with no structured.md that can never be re-indexed)."""
    if not reg_path.exists():
        return 0
    data = json.loads(reg_path.read_text(encoding="utf-8"))
    docs = data.get("documents", [])
    changed = 0
    for rec in docs:
        want = rec.get("id") in present
        if bool(rec.get("indexed")) != want:
            rec["indexed"] = want
            if not want:
                rec["chunk_count"] = 0
            changed += 1
    if changed:
        # Reuse the registry's replace-with-fallback (tolerates volumes that reject
        # the atomic rename, e.g. Windows WinError 6714 on D:/VM-shared/network FS).
        import doc_registry
        doc_registry._atomic_write(
            reg_path, json.dumps({"documents": docs}, indent=2, ensure_ascii=False))
    return changed


sys.path.insert(0, str(REPO / "core"))
from ocr_source import ocr_model_of, wanted_model   # noqa: E402  (no pipeline_config import)


def ingest_one_bot(bot: str, force: bool, verified_only: bool, ocr_model: str = "",
                   dry_run: bool = False) -> int:
    """Runs IN a subprocess with PIPELINE=<bot> so pipeline_config resolves the
    right data root. Returns the number of documents indexed.

    ocr_model: index OCR text only when THIS model read it. A document another OCR
    model read (the 8B before the 32B re-read it, or a re-read that kept its earlier
    text) is left out and its old vectors removed — it must not answer questions
    with the weaker reading. Web pages (no OCR) are not affected."""
    os.environ["PIPELINE"] = bot
    sys.path.insert(0, str(REPO / "core"))
    import pipeline_config as pc          # noqa: E402  (resolves paths from PIPELINE)
    import doc_registry as registry       # noqa: E402
    import doc_pipeline as dp             # noqa: E402
    ocr_model = ocr_model or wanted_model(bot)     # .env INDEX_OCR_MODEL_<BOT> (gpu-vm.sh)

    # Reconcile the shipped registry against the DB that's actually on disk before
    # deciding what to skip — the `indexed` flag ships true but the DB does not.
    import qdrant_store                   # noqa: E402
    # the collection as the store resolves it (an override, or the per-bot name on a
    # Qdrant server) — pc.COLLECTION alone named a different one in server mode
    present = _db_doc_ids(qdrant_store.config().collection)
    fixed = _reconcile_registry(pc.DATA_ROOT / "documents.json", present)
    if fixed:
        print(f"[{bot}] reconciled registry against DB: fixed {fixed} stale "
              f"indexed flag(s) (shipped true, not in DB)", flush=True)

    docs = registry.all()
    # the label a document's chunks must carry now (a web page's says its site template
    # was removed — so only those re-embed after that change)
    version_of = {r.get("id"): dp.chunker_version(r) for r in docs}
    version = dp.chunker_version()
    stale = sum(1 for d in present if not _current(d, version_of.get(d, version)))
    if stale:
        print(f"[{bot}] {stale} indexed document(s) were chunked another way — re-indexing "
              f"them with '{version}'"
              + (" (web pages: re-chunked — site template removed, tables kept as rows)" if any(v != version for v in version_of.values()) else ""),
              flush=True)
    todo, other = [], []
    for rec in docs:
        doc_id, doc_dir = rec.get("id"), rec.get("doc_dir")
        if not doc_id or not doc_dir:
            continue
        md = pc.paths.stage2 / doc_dir / "structured.md"
        if not md.exists():
            continue                       # no OCR text yet -> nothing to embed
        if verified_only and not rec.get("verified"):
            continue
        if ocr_model:
            by = ocr_model_of(md.parent)
            if by is not None and by != ocr_model:
                other.append((rec, by or "not recorded (before 2026-10-10: the 8B)"))
                continue
        if doc_id in present and _current(doc_id, version_of.get(doc_id, version)) and not force:
            continue                       # in the DB already, chunked the current way
        todo.append(rec)

    if other:
        import collections
        by_model = collections.Counter(b for _, b in other)
        print(f"[{bot}] {len(other)} document(s) LEFT OUT — their OCR text was read by another "
              f"model, not {ocr_model}: " + ", ".join(f"{n} by {m}" for m, n in by_model.items()), flush=True)
        for rec, b in other[:10]:
            print(f"    {rec['doc_dir']}  {rec.get('source_url') or ''}", flush=True)
        stale_vecs = [rec for rec, _ in other if rec["id"] in present]
        if stale_vecs and not dry_run:
            for rec in stale_vecs:
                dp.remove_document_vectors(rec["id"])
            print(f"[{bot}] removed the old vectors of {len(stale_vecs)} of them", flush=True)

    total = len(todo)
    print(f"[{bot}] {len(docs)} registered · {total} to index"
          f"{' (force re-index)' if force else ''}"
          f"{' (verified only)' if verified_only else ''}"
          f"{f' (OCR by {ocr_model} only)' if ocr_model else ''}", flush=True)
    if dry_run:
        print(f"[{bot}] dry run — nothing indexed or removed", flush=True)
        return 0
    if not total:
        return 0

    ok = fail = 0
    t0 = time.time()
    for i, rec in enumerate(todo, 1):
        try:
            dp.index_document(rec["id"])
            after = registry.get(rec["id"]) or {}
            if after.get("indexed"):
                ok += 1
                print(f"[{bot} {i}/{total}] OK {rec['doc_dir']} "
                      f"({after.get('chunk_count', '?')} chunks)", flush=True)
            else:
                fail += 1
                print(f"[{bot} {i}/{total}] FAIL {rec['doc_dir']}: "
                      f"{after.get('error', 'not indexed')}", flush=True)
        except Exception as e:
            fail += 1
            print(f"[{bot} {i}/{total}] ERROR {rec['doc_dir']}: {e}", flush=True)

    el = int(time.time() - t0)
    print(f"[{bot}] done in {el // 60}m{el % 60:02d}s — indexed {ok}, failed {fail}", flush=True)
    if fail > max(10, total // 5):
        # Many documents failing is a broken step, not bad luck: exit non-zero so the
        # caller (deploy/gpu-vm.sh) stops instead of serving a half-built index. The
        # indexed ones are kept; a re-run indexes only what is missing.
        print(f"[{bot}] {fail} of {total} documents failed to index — stopping", flush=True)
        sys.exit(3)
    return ok


def main():
    ap = argparse.ArgumentParser(description="Ingest shipped corpus into Qdrant.")
    ap.add_argument("--bot", default="all", choices=BOTS + ["all"],
                    help="which pipeline to ingest (default: all)")
    ap.add_argument("--force", action="store_true",
                    help="re-index documents already marked indexed")
    ap.add_argument("--verified-only", action="store_true",
                    help="only index operator-verified documents")
    ap.add_argument("--ocr-model", default="",
                    help="index OCR text only when this model read it (e.g. "
                         "Qwen/Qwen3-VL-32B-Instruct-FP8); others are left out and their "
                         "old vectors removed. Web pages are not affected. Default: "
                         "INDEX_OCR_MODEL_<BOT> from .env (written by deploy/gpu-vm.sh).")
    ap.add_argument("--dry-run", action="store_true",
                    help="show what would be indexed / left out; change nothing")
    ap.add_argument("--_single", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if not args._single:            # print once (not in each per-bot subprocess)
        _report_device()

    # Each bot needs its own PIPELINE-scoped process (pipeline_config caches paths
    # at import). The top-level call fans out to one subprocess per bot.
    if args.bot == "all" and not args._single:
        rc = 0
        for b in BOTS:
            cmd = [sys.executable, __file__, "--bot", b, "--_single"]
            if args.force:
                cmd.append("--force")
            if args.verified_only:
                cmd.append("--verified-only")
            if args.ocr_model:
                cmd += ["--ocr-model", args.ocr_model]
            if args.dry_run:
                cmd.append("--dry-run")
            print(f"\n===== ingesting {b} =====", flush=True)
            rc |= subprocess.call(cmd, cwd=str(REPO))
        sys.exit(rc)

    ingest_one_bot(args.bot, args.force, args.verified_only, args.ocr_model, args.dry_run)


if __name__ == "__main__":
    main()
