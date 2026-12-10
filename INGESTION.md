# Ingestion & Provenance — how content enters the RAG

**Invariant:** every chunk in the vector store traces back to a concrete, openable
source. No markdown is embedded without (a) a stored source file you can view and
(b) a link that says where it came from. If a document cannot state its origin, it
does not enter the RAG.

This is enforced by making one thing the **provenance authority** for scraped
content — the scraper's `manifest.jsonl` — and by routing *every* ingest through a
single registrar that refuses to register a doc without a resolvable source.

---

## The two — and only two — origins

| Origin | Source of truth | Stored source (viewable) | Link |
|---|---|---|---|
| **Uploaded PDF** | the file the user provided | `used_files/<doc_dir>.pdf` | filename |
| **Scraped web page** | scraper manifest entry (by `urlhash`) | `scrape_raw/<doc_dir>.html` | `source_url` |
| **Scraped PDF** | scraper manifest entry (by `urlhash`) | `used_files/<doc_dir>.pdf` | `source_url` |

There is no third path. The old "register whatever `.md` is sitting in `stage2/`"
shortcut (`register_unverified.py`) is retired precisely because it produced docs
with no source.

---

## The provenance record (every document carries this)

`data/<pipeline>/documents.json` — one record per doc. The source-bearing fields
are mandatory and always populated:

```jsonc
{
  "source":      "upload" | "scrape",   // how it entered
  "source_type": "pdf" | "web",         // the medium
  "source_url":  "https://…" | null,    // the link (required for scrape)
  "pdf_path":    "…/used_files/x.pdf" | null,   // viewable source, for PDFs
  "raw_path":    "…/scrape_raw/x.html"  | null,  // viewable raw, for scrapes
  "raw_ext":     "html" | "pdf" | "json" | null,
  "text_source": "extract" | "ocr",     // how the md text was produced
  "doc_kind":    "html" | "pdf" | "api_record",
  "department":  "…", "title": "…", "fetched_at": "…"
  // …plus lifecycle: status / verified / indexed / md_path / md_hash
}
```

A record is **rejectable at registration** if it has neither a `pdf_path`/`raw_path`
nor a `source_url`. That is the guard that makes the invariant true.

---

## The flow (one front door: the scraper)

```
   Scrape ─┬─ PDF  ─► raw/  ─► OCR* ─► stage2/<dir>/structured.md
           │                                       │
           │                                       ▼
           └─ HTML ─► txt/  ─────────────► REGISTER (provenance required)
                                                   │ ─► human verify ─► embed
              manifest(url, kind, raw_path,        │    (chunks tagged doc_id
                       txt_path, …)                     → back to source)

   * or its embedded text layer, when that is verified clean — see below.
```

The admin panel reviews, edits, verifies and discards; it does not upload or OCR.
OCR runs only in the ingest run, never next to the answering model.

Everything converges on **one** shape: `stage2/<doc_dir>/structured.md`. Whether the
text came from OCR, from a clean PDF text layer, or from a stripped web page, every
downstream stage (chunk → embed → cite) sees exactly the same thing.

**Text — how each origin produces it:**
- **HTML** → the scraper strips the tags and writes `txt/<domain>/<urlhash>.txt`.
  Page chrome (`script/style/noscript`, `header/footer/nav`) is dropped so a site's
  nav menu isn't repeated across thousands of pages. That is the *only* processing
  the scraper does.
- **PDF** → the scraper stores raw bytes and **never opens the file**.
  `core/01_preprocessing/ocr_scanned.py` sends rendered page images to the local GPU VLM. Embedded text is used only with the explicit `--trust-text-layer` option.

**Why PDFs are no longer trusted to self-report:** many CG govt Hindi PDFs embed
non-Unicode fonts, so their text layer decodes to mojibake. Measured on the live GAD
corpus, **45 of 207** extractions were junk like `Effisrc $rFT gFIrq gvnff{` — and
the old "is it scanned?" test only counted *how much* text a PDF had, never whether
it was readable, so that garbage sailed through into the vector store.

**The gate** (`core/02_optimization/text_gate.py`) checks and safely repairs OCR output before indexing. Every PDF is OCR'd by default. `--gate-report` previews embedded-text quality without OCR; `--trust-text-layer` explicitly enables embedded-text reuse.

---

## Roles

**Scraper (`Scraper/`) — fetch and store, nothing else.**
- Crawls web + linked docs; for every fetch writes `raw/<domain>/<urlhash>.<ext>`
  and a `manifest.jsonl` record keyed by `urlhash = sha1(normalized_url)[:16]`.
  **`manifest.jsonl` is the provenance authority** — the stored text carries no
  front-matter, so nothing else needs to be parsed to know where a doc came from.
- HTML also gets a tag-stripped `txt/<domain>/<urlhash>.txt`.
- It does **not** read PDFs, classify their interiors, or decide what needs OCR.

**Text producer (`core/01_preprocessing/ocr_scanned.py`) — the only thing that opens a PDF.**
- GPU VLM OCR reads page images; output lands at `stage2/<urlhash>/structured.md`.

**Registrar (`core/scrape_import.py`) — the single ingest.**
- Routes on the source type: a **PDF with no text yet is counted `pending_ocr` and
  NOT registered** (run `ocr_scanned.py`, then re-run the import); a `.txt` is
  copied into `stage2/<urlhash>/structured.md`. Writes a fully-sourced registry
  record. Idempotent by `source_url` *and* `doc_dir`.

**Verify workspace.**
- Always shows the source: the web page / PDF in the left pane, the `source_url` as
  a link, `doc_kind`, and how the text was produced. Verify → embed; each vector
  is tagged with `doc_id`, so a chat citation resolves back to the exact source.

---

## Run it end-to-end (fresh)

One corpus PER PIPELINE — `scrape_import` imports a whole corpus into `$PIPELINE`
without filtering by department, so sharing one would cross-contaminate the RAGs.

```bash
# 1. Fetch (raw/ + txt/ + manifest). No text is extracted from PDFs here.
cd Scraper && CG_CORPUS=~/CHiPS-RAG/data/scrapped_data/fg2 uv run python run.py --source gad

# 2. See what the OCR bill will be BEFORE paying it (dry run, changes nothing)
PIPELINE=fg2 uv run python core/01_preprocessing/ocr_scanned.py \
    --corpus ~/CHiPS-RAG/data/scrapped_data/fg2 --gate-report

# 3. Produce PDF text: OCR, or keep a verified-clean text layer
PIPELINE=fg2 uv run python core/01_preprocessing/ocr_scanned.py --corpus ~/CHiPS-RAG/data/scrapped_data/fg2

# 4. Register everything with provenance (must run AFTER step 3 —
#    PDFs without text are reported as pending_ocr and skipped)
PIPELINE=fg2 uv run python -c "import sys; sys.path.insert(0,'core'); \
  import scrape_import as s; print(s.import_corpus('~/CHiPS-RAG/data/scrapped_data/fg2'))"

# 5. Review in the GAD Documents panel, then verify → embeds into the RAG
```

Or run all of it with `bash deploy/ingest-all.sh all`, which sequences the stages
per pipeline and logs each one.

Every document that reaches step 4 has a source and a link. That is the whole point.

---

## OCR on the GPU, no cloud (`STAGE2_ENGINE=vlm`)

For a machine with an NVIDIA GPU (built for one H100) and **no Sarvam document
API**. Every page is read by a vision-language model served locally by vLLM:

```
page image -> primary model (Qwen3-VL-8B) -> garbage gate -> ok ............ kept
                                                  | suspect / reject
                                                  v
              fallback model (Qwen3-VL-32B, higher resolution) -> gate -> better of the two;
                                                  still rejected -> page DROPPED, reason logged
```

- **Garbage gate** (`core/02_optimization/text_gate.py`) repairs what is safely repairable and
  judges the rest: it cuts foreign-script drift, back-to-back loops, legacy-font
  (Krutidev) junk and OCR speckle, fixes the danda misread, and rejects pages that
  are still unreadable. Rejected pages never reach `structured.md`; every one is
  listed with its reason in `<data_root>/ocr_quality.jsonl`. Calibrated on ~13,800
  real fg/fg2 pages: `uv run python scripts/calibrate_text_gate.py`.
- **Tables are captured as structure** in `stage2/<doc>/tables.json`: caption, unit
  (`crore`/`lakh`/`thousand`/`rupees`, with the printed evidence), header rows,
  one flattened label per column, body rows with merged cells repeated, and
  `continues` links for tables that run over pages (header/caption/unit inherited).
  `structured.md` carries the same tables as Markdown, with the inherited header on
  continuation pages — what chunking needs to put header + unit on every row chunk.
- **Engine failures are not document failures**: if the model server stops, no
  document is marked `OCR_FAILED`; the run stops after 3 documents in a row and the
  same command resumes it.

### On the VM — one command

```bash
git clone https://github.com/CMITF/CHiPS-RAG.git && cd CHiPS-RAG
bash deploy/gpu-vm.sh all
```

`deploy/gpu-vm.sh` does everything below in order — tools, in-folder storage,
`.env` (secrets generated), scrape, the 20-document OCR trial (it stops if the trial
looks wrong), pass 1, pass 2, the search index, the chat model and the app — inside
a tmux session (`tmux attach -t rag`). Re-run the same command after any
interruption; finished phases are skipped. `bash deploy/gpu-vm.sh status` shows
progress, `stop` stops everything.

When it is serving, the one H100 holds the chat model (Qwen3-32B-FP8, :8000, 0.75 of
the GPU) and the three bots' search models, with the reranker switched on
(`RERANK_ENABLED=1`). OCR never runs while the bots answer: it runs only in the `ocr`
phase, with the app and the chat model stopped, and the admin panel has no upload
or re-OCR — new documents come in through the next scrape + OCR + index run. `serve`
ends with `bash deploy/gpu-vm.sh check`, which asks each bot a real question (search,
reranker, answer, streaming) plus one thinking-mode question and prints a ✓ or ! per
part; run it again any time. The manual steps it automates:

```bash
# (small home disk? keep model weights, caches and the vLLM venv inside the clone —
#  deploy/storage-env.sh; data/ is already inside it unless RAG_DATA_ROOT is set)
mkdir .storage
echo "source $PWD/deploy/storage-env.sh" >> ~/.bashrc && source ~/.bashrc
sed -i 's|^RAG_DATA_ROOT=|# RAG_DATA_ROOT=|' .env

# 0. one-time: vLLM in its own venv (it pins its own torch/CUDA)
bash deploy/ocr-server.sh install

# 1. .env
#   STAGE2_ENGINE=vlm
#   OCR_VLM_URL=http://127.0.0.1:8001/v1
#   (no OCR_VLM_FALLBACK_URL in pass 1)

# 2. PASS 1 server: the primary alone, with most of the GPU (fast)
tmux new -s ocr
OCR_PRIMARY_GPU_UTIL=0.85 bash deploy/ocr-server.sh    # first start downloads ~17 GB
#   Ctrl-b d to detach;  bash deploy/ocr-server.sh status

# 3. scrape everything (no OCR yet), then look at real output before GPU-days
bash deploy/ingest-all.sh wipe scrape --yes
bash deploy/ocr-server.sh smoke data/scrapped_data/fg2/raw/<some>.pdf 1
PIPELINE=fg2 uv run python core/01_preprocessing/ocr_scanned.py --corpus data/scrapped_data/fg2 --limit 20
uv run python scripts/calibrate_text_gate.py --pipelines fg2 --dump logs/gate_vlm.md
#   read logs/gate_vlm.md and data/fg2/ocr_quality.jsonl; open a few
#   data/fg2/stage2/<hash>/structured.md + tables.json next to their PDFs

# 4. PASS 1: OCR everything, then register it (resumable: re-run the same line).
#    --no-restart: keep the app down while the GPU is busy with OCR.
tmux new -s ingest
bash deploy/ingest-all.sh ocr --yes --no-restart
bash deploy/ingest-all.sh import --yes --no-restart

# 5. PASS 2: stop the primary (Ctrl-C), start both servers with the defaults,
#    point .env at the fallback, re-read only the dropped/doubtful PAGES of the
#    flagged documents (patched into their outputs; failed documents are read whole)
bash deploy/ocr-server.sh             # primary  :8001 (0.35)
bash deploy/ocr-server.sh fallback    # fallback :8002 (0.55, first start ~35 GB)
#   .env:  OCR_VLM_FALLBACK_URL=http://127.0.0.1:8002/v1
for p in chips fg fg2; do
  PIPELINE=$p uv run python core/01_preprocessing/ocr_scanned.py --corpus data/scrapped_data/$p --retry-flagged
done
bash deploy/ingest-all.sh import --yes --no-restart

# 6. INDEX: stop both OCR servers (Ctrl-C) so the GPU is free, give the app a
#    CUDA torch (embedding is ~10x faster on GPU), start it, embed everything
./scripts/install-cuda-torch.sh        # after uv sync; never run uv sync after this
./run.sh start
bash deploy/verify-all.sh              # verify + index every processed document
```

When OCR is finished, stop the model servers (Ctrl-C) before loading anything
else on the GPU — together they hold ~90% of it (split tunable in
`deploy/ocr-server.sh`). Re-processing runs through the same GPU OCR client while the chatbot stack is stopped; the Documents panel reviews output.
