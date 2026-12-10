# CHiPS-RAG

## Disaster chatbot branch

The focused Flask application lives in `disaster_app/`. Start with
[deployment and local setup](DEPLOYMENT.md), then see the [architecture](ARCHITECTURE.md),
[security boundaries](SECURITY.md), [cleanup manifest](CLEANUP_MANIFEST.md),
[API reference](docs/DISASTER_API.md), and [user and administrator guide](docs/DISASTER_ADMIN_USER.md).
The original CHiPS-RAG instructions below describe the legacy services.

A multi-department **Retrieval-Augmented Generation (RAG)** system for government / organizational
documents in **Hindi and English**. It ingests scanned PDFs into a searchable vector store and answers
natural-language questions with citations back to the source documents.

One shared codebase (`core/`) serves three isolated department pipelines — **chips**, **fg**, **fg2** —
each with its own documents, vector database, and API key, so data stays segregated per department.

For a code-oriented explanation of the architecture, ingestion, retrieval,
models, UI, and operations, see the [Project Overview](docs/PROJECT_OVERVIEW.md).

---

## What it does

Two flows:

1. **Query flow** — a user (or a department backend) sends a question →
   the system retrieves the most relevant document chunks (hybrid dense + sparse search) →
   an LLM composes an answer grounded in those chunks, **with source references**.

2. **Ingest flow** — scanned PDFs are turned into retrievable knowledge through a 5-stage pipeline:
   image preprocessing → OCR (Hindi/English) → text cleanup → semantic chunking → embedding into a
   vector database.

### Tech stack

| Layer | Technology |
|---|---|
| Embeddings | `BAAI/bge-m3` (dense + sparse) + `bge-reranker-v2-m3` |
| Vector DB | Qdrant (local, embedded) |
| OCR / layout | Docling + EasyOCR (Hindi + English) |
| LLM | Sarvam AI (`sarvam-105b`, via REST) |
| Backend | Python 3.13 (Flask), managed with **uv** |
| Gateway / UI | Node.js + Express, orchestrated by PM2 |

Runs on CPU (no GPU required).

---

## Architecture

```
                 Browser
                    │
          ┌─────────▼─────────┐
          │  selection :3000  │   public launcher — pick a pipeline (Node/Express)
          └─────────┬─────────┘
        ┌───────────┼────────────┐
        ▼           ▼            ▼
   chips UI     fg UI        fg2 UI          (Node, :3001 / :3002 / :3003)
     :3001       :3002        :3003
        │           │            │           each proxies /api/* to its Flask
        ▼           ▼            ▼
   Flask :5001  Flask :5002  Flask :5003     (shared core/05_webui/app.py)
        │           │            │
        ▼           ▼            ▼
 data/chips/db  data/fg/db  data/fg2/db      (Qdrant vector stores)
```

The **selection gateway** on `:3000` authenticates the user and launches each pipeline's Node UI +
Flask backend on demand from the shared `core/` code. Which pipeline a process serves is chosen by the
`PIPELINE` environment variable; all per-pipeline settings come from `pipelines.json`.

---

## Repository structure

```
.
├── core/                          # single shared codebase for all pipelines
│   ├── 01_preprocessing/          #  GPU OCR: ocr_scanned.py + vlm_ocr.py (Qwen page images)
│   ├── 02_optimization/           #  OCR quality gate (text_gate.py), optional spell correction
│   ├── 03_chunking/               #  Stage 3: semantic chunking (Docling HybridChunker)
│   ├── 04_embeddings_and_kg/      #  Stage 4: embeddings + Qdrant; query pipeline
│   │   └── scripts/
│   │       ├── embeddings_production.py   # ingest chunks → Qdrant (incremental)
│   │       └── rag_pipeline.py            # retrieve_context + generate_answer (query flow)
│   ├── 05_webui/                  #  Stage 5: Flask API (app.py) + Node UI (nodejs/)
│   ├── pipeline_config.py         #  resolves PIPELINE → data paths, collection, API key
│   ├── qdrant_store.py            #  THE vector-store gateway: one client per process,
│   │                              #   one process per embedded store; `python core/qdrant_store.py`
│   │                              #   reports each store and its owner
│   ├── pipeline_master.py         #  legacy stages 3/4; GPU workflow: deploy/gpu-vm.sh
│   └── config_manager.py
├── selection/                     # :3000 gateway — login + pipeline picker + launcher
│   └── server/utils/pipelines.js  #   reads pipelines.json, spawns Flask + Node per pipeline
├── data/                          # per-pipeline data — SHIPPED: scrape_raw/*.pdf (input PDFs),
│   └── <chips|fg|fg2>/            #   stage2/<hash>/structured.md (OCR text), documents.json,
│                                  #   scrapped_data/<bot>/manifest.jsonl (scrape log).
│                                  #   NOT shipped (regenerated / intermediate): stage1, chunks,
│                                  #   db (Qdrant — build with scripts/ingest_corpus.py), structured.json
├── scripts/
│   └── ingest_corpus.py           # build the local Qdrant DB from the shipped OCR text
├── Scraper/                       # current web scraper (crawler/fetch/extract -> corpus/, uv project)
├── old_scrapped/                  # previous PDF-listing scraper (Selenium, gad.cg.gov.in)
├── pipelines.json                 # per-pipeline registry (ports, collection, dataRoot, key env)
├── ecosystem.config.js            # PM2 config (starts the selection gateway)
├── pyproject.toml / uv.lock       # Python dependencies (uv)
├── .env / .env.example            # Sarvam API keys (real .env is gitignored)
├── README.md
└── HOW_TO_RUN.md                  # detailed run / troubleshooting guide
```

**`pipelines.json`** is the single source of truth for per-pipeline configuration and is read by both
the Python code (`core/pipeline_config.py`) and the Node launcher.

---

## Quick start

Follow the OS-specific guide below — each is self-contained, from prerequisites through
running, ingesting and deploying:

- **[Operating on Windows](#operating-on-windows)**
- **[Operating on Linux](#operating-on-linux)**

Both install the same stack: `run.(sh|ps1) install` handles Python (uv) + Node deps, **pm2**,
the native system libraries, and a native-import check. The embedding + EasyOCR models download
on first use (~4.6 GB, cached; needs internet once). Then `run.(sh|ps1) start` launches the public
gateway on **http://localhost:3000**, which auto-launches all three pipelines — pick a bot and sign
in on its own login (default `admin` / `changeme123`, set `<BOT>_ADMIN_PASSWORD` to change), or go
straight to a pipeline UI: `:3001` (chips), `:3002` (fg), `:3003` (fg2).

<sub>Uploading your own PDFs instead of scraping: drop them in `data/<pipeline>/input_pdfs/` and run
`PIPELINE=chips uv run python core/pipeline_master.py` (stages 1→4). See
**[HOW_TO_RUN.md](HOW_TO_RUN.md)** for individual stages, CLI querying, and troubleshooting.</sub>

---

#  legacy stages 3/4; GPU workflow: deploy/gpu-vm.sh

This repo ships the **already-scraped input PDFs** and the **already-extracted OCR text**
(`data/<bot>/stage2/<hash>/structured.md`) for all three bots, plus the scrape logs
(`data/scrapped_data/<bot>/manifest.jsonl` — which URLs were fetched) and the per-bot
document registry (`data/<bot>/documents.json`). It does **not** ship the vector store
(`data/<bot>/db`) — that is regenerated locally. So you can skip the slow, multi-day
scrape + OCR stages entirely and go straight to embedding + querying.

```bash
# 1. Get the code + corpus
git clone https://github.com/CMITF/CHiPS-RAG.git
cd CHiPS-RAG

# 2. Install the stack (Python via uv, Node deps, pm2, native libs, models on first use)
./run.sh install          # Windows (PowerShell): .\run.ps1 install

# 3. Configure secrets — copy the template and fill in real values
cp .env.example .env                       # Windows PowerShell: Copy-Item .env.example .env
#   Minimum to query:  SARVAM_API_KEY_CHIPS/_FG/_FG2  and  JWT_SECRET
#   See PRODUCTIONIZATION.md for the full list (login / OTP / SMS / SMTP / TLS).

# 4. Build the vector DB from the shipped OCR text (bge-m3 downloads ~2 GB on first run)
#    Run with the app STOPPED — embedded Qdrant is one process per store, and a
#    running Flask backend owns it. (Starting it anyway fails in seconds naming the
#    holding PID.) Fine on a fresh clone; nothing is started yet.
uv run python scripts/ingest_corpus.py     # all three bots; --bot fg for one
#   re-run any time; already-indexed docs are skipped (use --force to rebuild)

# 5. Run — gateway on http://localhost:3000, pick a bot and sign in
./run.sh start            # Windows: .\run.ps1 start
```

`scripts/ingest_corpus.py` chunks each `structured.md`, embeds it with `bge-m3`
(dense + sparse) and upserts into Qdrant tagged by `doc_id`, reusing the exact
indexing path the web UI uses when an operator verifies a document — so the query
flow finds the right payloads. It **must be run before first query**; without a
built `db/` there is nothing to retrieve.

> **Clone size:** the repo includes ~4 GB of input PDFs (`data/<bot>/scrape_raw/`).
> These are needed only to **re-OCR**, not to run — ingestion uses the shipped OCR
> text — so the clone is large but you don't need the PDFs to query. (A blobless
> clone `git clone --filter=blob:none …` fetches them lazily if you want to skip them.)
>
> **Which docs are present:** every scraped document is listed in
> `data/scrapped_data/<bot>/manifest.jsonl` (with `outcome`/`http_status`), and
> `data/<bot>/skipped_large_pdfs.jsonl` lists PDFs skipped for size. Docs whose OCR
> failed carry a `data/<bot>/stage2/<hash>/OCR_FAILED` marker. One 376 MB PDF
> (`fg/scrape_raw/9ffca7f66186b222.pdf`) exceeds GitHub's file limit and is **not**
> shipped — fetch it from its source URL if needed.

**Productionizing?** See **[PRODUCTIONIZATION.md](PRODUCTIONIZATION.md)** for every key
you must set for login, password, email/SMS OTP, signup, TLS, and the local-LLM
(Ollama) backup — plus the go-live checklist and the **rotate-the-Sarvam-key** step.

### Optional: local LLM (Ollama)

Sarvam (`sarvam-105b`) is the default LLM and is all you need. A small **local**
model via [Ollama](https://ollama.com) is optional but recommended — it runs the
cheap structured steps (thinking-mode PLAN/ASSESS) and, more importantly, **keeps
the bot answering when Sarvam is unreachable or out of credits**. It is
auto-detected: no `.env` change is required if you run it on the default port.

```bash
# 1. Install Ollama — https://ollama.com/download  (Windows installer, or:)
winget install Ollama.Ollama          # Windows
# curl -fsSL https://ollama.com/install.sh | sh   # Linux

# 2. Pull the default model (~2.5 GB). Ollama serves on 127.0.0.1:11434.
ollama pull qwen3:4b-instruct
```

That's it — the app detects Ollama on the default endpoint at query time. Override
only if needed, in `.env`:

```
# OLLAMA_URL=http://127.0.0.1:11434     # default
# LOCAL_MODEL=qwen3:4b-instruct         # any model you've `ollama pull`ed
# LOCAL_NO_THINK=1                      # keep answers in `content` (fast)
```

Without Ollama the bot falls back to Sarvam for every step — fine as long as
Sarvam has credits.

### GPU (CUDA) acceleration — ~10× faster ingest

Building the vector DB (`ingest_corpus.py`) is dominated by **bge-m3 embedding**,
which runs ~10–15× faster on an NVIDIA GPU. A full ingest that takes hours on CPU
finishes in well under an hour on a modest GPU (e.g. an RTX 3060). **The repo pins
a CPU-only PyTorch** (`torch+cpu` in `uv.lock`), so a GPU box needs a CUDA build —
otherwise the GPU sits idle.

`ingest_corpus.py` prints which device it will use at startup:
```
[GPU] CUDA available - embedding on GPU: NVIDIA GeForce RTX 3060 (torch 2.x.x+cu121, fp16 on)
[CPU] No CUDA - embedding on CPU (torch 2.x.x+cpu). This is the slow path ...
```

**Prerequisites:** an NVIDIA GPU with a current driver — `nvidia-smi` must work
(its top-right "CUDA Version" is the *max* CUDA your driver supports). You do **not**
need a separate CUDA Toolkit; the PyTorch wheel bundles the CUDA runtime.

```bash
# 1. Install deps FIRST (this pins the CPU torch — that's expected)
./run.sh install                 # Windows: .\run.ps1 install   (or just: uv sync)

# 2. Swap in a CUDA torch build with the helper (matches your existing torch
#    version, so nothing else breaks). Default is cu124; pass cu121 / cu118 for
#    an older driver. Confirm the target with nvidia-smi's "CUDA Version" first.
./scripts/install-cuda-torch.sh              # Windows: .\scripts\install-cuda-torch.ps1
#   older driver, e.g.:  ./scripts/install-cuda-torch.sh cu121

# 3. The helper verifies for you; it should print "CUDA available: True" + your GPU.
#    (manual check:)
uv run python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"

# 4. Run the ingest — the startup line MUST say [GPU]
uv run python scripts/ingest_corpus.py --bot fg2 --force   # one bot, or omit --bot for all
```

**Gotchas (read these — they cause 90% of "GPU not used"):**
- **⚠ Do NOT run `uv sync` AFTER step 2** — it reinstalls the pinned **CPU** torch and
  silently undoes the GPU install (you'll then see `[CPU]` and "Torch not compiled with
  CUDA enabled"). If you did, just re-run the helper (step 2). Order is: `uv sync` →
  `install-cuda-torch` → ingest.
- FlagEmbedding auto-uses CUDA + fp16 when torch sees it — **no code change needed**.
- Still `CUDA available: False` after the helper? Pick a **lower** cuXXX matching
  `nvidia-smi`'s CUDA Version (`... cu121` / `... cu118`) and re-run. A *newer* driver
  (higher CUDA Version) runs any lower cuXXX fine — mismatch only bites when the cuXXX
  is higher than the driver supports.
- The GPU only speeds up **embedding**; chunking + Qdrant upsert stay on CPU (a small
  fixed floor), so beyond a mid-range GPU the returns flatten.

---

## Offline / pen-drive handoff (full `data/` folder, no ingest)

For an air-gapped machine, or to skip the build entirely, hand over the whole
`data/` folder on a USB drive alongside a normal `git clone` of the code. This
ships the **prebuilt vector DB** too, so there is **no ingest step** — but the
registry stores absolute paths from the authoring machine, so one relocate step
is mandatory.

```bash
# 1. Code from git, on the target machine. You're replacing data/ from USB anyway,
#    so skip the ~4 GB of committed PDFs/DB with a blobless clone:
git clone --filter=blob:none https://github.com/CMITF/CHiPS-RAG.git && cd CHiPS-RAG
./run.sh install                       # Windows: .\run.ps1 install

# 2. Copy the data folder off the USB drive into the repo (or anywhere)
#    Only these are needed to RUN:  <bot>/db, <bot>/stage2/*/structured.md,
#    <bot>/documents.json.  scrape_raw/ + stage1/ are only for re-OCR — skip to save space.
cp -r /media/usb/data ./data           # Windows: Copy-Item E:\data .\data -Recurse

# 3. Point the app at that data. Either leave RAG_DATA_ROOT UNSET (defaults to
#    <repo>/data) or set it to where you put the folder. They must agree with step 4.
cp .env.example .env                    # then COMMENT OUT the RAG_DATA_ROOT line, or set it
#   also set SARVAM_API_KEY_* and JWT_SECRET

# 4. MANDATORY: re-root the absolute paths baked into each documents.json
uv run python core/relocate_registry_paths.py     # idempotent; writes documents.json.bak

# 5. Clear any stale Qdrant locks that rode along on the copy
rm -f data/*/db/.lock data/*/db/.owner.lock data/*/db/.owner.json
#   Windows: Remove-Item data\*\db\.lock, data\*\db\.owner.* -Force
#   Then confirm every store reads "free":
uv run python core/qdrant_store.py

# 6. Run — no ingest needed, the DB is already populated
./run.sh start                          # Windows: .\run.ps1 start
```

**The `data/` you copy must contain a COMPLETE `db/`.** Only export it *after* the
authoring machine's ingest has finished — a half-built DB means the recipient is
missing documents. If you're unsure the DB is complete (or the copy was partial),
run the top-up before step 6 — it reads the DB and indexes only what's missing,
and is a fast no-op if the DB is already complete (run it with the app stopped —
Qdrant is single-writer):

```bash
uv run python scripts/ingest_corpus.py   # optional safety net; no-op if DB complete
```

**Why step 4 is non-negotiable:** `data/<bot>/documents.json` stores each doc's
`md_path` / `raw_path` / `pdf_path` as absolute, OS-specific paths (e.g.
`C:/Users/.../data/fg/stage2/<hash>/structured.md`). Copied to another machine
they point nowhere; `relocate_registry_paths.py` re-roots every path under this
host's DATA_ROOT (the same location `RAG_DATA_ROOT` / `<repo>/data` resolves to).

**Still required** (not in `data/`): the **bge-m3 model** downloads (~2 GB) on the
first query — needed to embed the question, so one-time internet is unavoidable —
and valid **Sarvam keys** for answers. The prebuilt DB loads cleanly across
Windows/Linux because `uv.lock` pins the same `qdrant-client` on both ends.

> If a doc still 404s after this, it's a path that didn't relocate — re-run
> `relocate_registry_paths.py --dry-run` to see what it would change.

---

## Configuration


- **`pipelines.json`** — ports, Qdrant collection, data root, and key env var for each pipeline.
- **`.env`** (root) — the single config file for Python and Node: `SARVAM_API_KEY_CHIPS/_FG/_FG2`
  (each pipeline uses its own key), `JWT_SECRET`/`SESSION_SECRET`, and the per-bot admin seeds
  `<BOT>_ADMIN_USER`/`<BOT>_ADMIN_PASSWORD` (`BOT` = `CHIPS`/`FG`/`FG2`).

The gateway has no login. Each bot logs in separately; accounts are created by that bot's admin
from its in-app **Accounts** panel and stored in `data/<pipeline>/auth/users.json`.

---

## Notes

- **CPU-only:** retrieval runs on CPU; a query takes ~15–25 s (model load + hybrid search + LLM).
- **Default bot credentials** `admin` / `changeme123` are for local/dev — set `<BOT>_ADMIN_PASSWORD` or change them in each bot's Accounts panel before any real deployment.
- The `chips` Sarvam key answers normally; if a pipeline's key is out of credits the LLM step returns
  `402 No credits` (retrieval still works) — update the key in `.env`.
- `data/` and all `.env` files are gitignored; the vector stores are regenerated by the ingest flow.

---

## Operating on Windows

Two shells are used. `.ps1` scripts run in **PowerShell**; the `deploy/*.sh` scripts run in
**Git Bash** (bundled with Git for Windows — right-click a folder → *Open Git Bash here*, or run
`bash` from PowerShell). Inside Git Bash use POSIX paths (`/c/Users/...`, forward slashes).

### Prerequisites

PowerShell as Administrator:

```powershell
winget install OpenJS.NodeJS.LTS
winget install astral-sh.uv
winget install Git.Git
winget install Microsoft.VCRedist.2015+.x64
```

The **Visual C++ Redistributable is required** — without it `cv2`/`easyocr` fail to import and
`install` aborts at its native-import check. Reopen PowerShell afterwards so PATH updates.

### Install and configure

```powershell
git clone https://github.com/CMITF/CHiPS-RAG.git
cd CHiPS-RAG
.\run.ps1 install
```

Create `.env` at the repo root — the minimum that boots:

```
JWT_SECRET=<random 64-hex string>
SARVAM_API_KEY_CHIPS=<key>
SARVAM_API_KEY_FG=<key>
SARVAM_API_KEY_FG2=<key>
CHIPS_ADMIN_PASSWORD=<password>
FG_ADMIN_PASSWORD=<password>
FG2_ADMIN_PASSWORD=<password>
```

`JWT_SECRET` is mandatory — the gateway refuses to start without it. Copy the Sarvam keys from a
working machine's `.env`; they are secrets and are never committed.

### Run

```powershell
.\run.ps1 start          # start the stack (gateway :3000 -> pipelines 3001-3003 / 5001-5003)
.\run.ps1 status         # what's running
.\run.ps1 logs           # tail the gateway log
.\run.ps1 restart        # restart, re-reading .env
.\run.ps1 stop           # stop everything
```

Open **http://localhost:3000**, pick a bot, sign in as `admin`. Restart after changing `.env`,
`pipelines.json`, or any Python/Node source — the app loads these once at boot.

<sub>The first query after a restart pays a **~13 s** model load (bge-m3, loaded lazily); later
ones are ~4 s. Ask one throwaway question to warm it before a demo. Budget ~2 GB RAM per bot in
use, ~6 GB for all three.</sub>

### Ingest documents

> **Using the shipped corpus? Skip this section _and_ "Index documents" below.** Scraping + OCR is
> only for adding **new** documents (days of CPU work). To query the documents that ship with the
> repo, just build the vector DB with `uv run python scripts/ingest_corpus.py` (see
> [Run locally from the shipped corpus](#run-locally-from-the-shipped-corpus-no-scraping--no-ocr)) —
> it chunks, embeds and indexes in one step.

Run in **Git Bash**. `deploy/ingest-all.sh` runs scrape → import → OCR for all three sites and is
resumable — re-run with `--resume` after any interruption.

```bash
# Small slice for a demo or smoke test (~an hour).
bash deploy/ingest-all.sh all --per-pipeline 5 --max-pages 20 --keep-stack --yes

# Everything (days of work on CPU). Run detached — Windows has no tmux, use nohup:
nohup bash deploy/ingest-all.sh all --per-pipeline 100000 --keep-stack --yes --resume \
      > logs/ingest.log 2>&1 &

# Read-only checks.
bash deploy/ingest-all.sh check      # environment + paths
bash deploy/ingest-all.sh report     # what landed
```

Watch a detached run from PowerShell: `Get-Content logs\ingest.log -Wait -Tail 30`.

<sub>`flock` is absent on Windows, so `ingest-all.sh` warns *"flock not found — cannot prevent
overlapping runs"* and continues. Nothing stops a second ingest starting, so don't.
`--per-pipeline` with a large number keeps OCR round-robining across all three sites, so an
interrupted run leaves them evenly populated rather than the first full and the last empty.</sub>

### Index documents

Only **verified** documents are embedded; the ingest run verifies and indexes them (on the GPU VM
`bash deploy/gpu-vm.sh index`). Elsewhere:

```bash
bash deploy/verify-all.sh            # verify + index every processed doc, all pipelines
bash deploy/verify-all.sh fg fg2     # a subset
bash deploy/verify-all.sh --status   # report only; changes nothing
```

Each bot's **Documents** panel is a view-only explorer: filter the documents (type, how the text
was read, in the bot or not), and see the source next to the text read from it.

### Deploying to another machine

The processed data is ~56 MB and copies in seconds; a fresh scrape + OCR is days. On a machine
that already has the data:

```powershell
Compress-Archive -Path data\chips,data\fg,data\fg2 -DestinationPath demo-data.zip
```

On the target machine, after Install and configure above:

```powershell
Expand-Archive demo-data.zip -DestinationPath data\ -Force
.\run.ps1 start
```

**Exclude `data\scrapped_data\`** (~3.7 GB of raw scraped PDFs) — needed only to re-OCR, not to run.

---

## Operating on Linux

`./run.sh` wraps the same pm2 stack; the `deploy/*.sh` scripts run directly.

### Prerequisites

Debian / Ubuntu:

```bash
sudo apt update && sudo apt install -y git curl build-essential tmux
curl -LsSf https://astral.sh/uv/install.sh | sh                              # uv (Python 3.13)
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash - && sudo apt install -y nodejs
```

The OpenCV system libraries pip cannot provide are installed by `./run.sh install`
(`bash deploy/install-system-deps.sh`) — without them OCR fails at import.

### Install and configure

```bash
git clone https://github.com/CMITF/CHiPS-RAG.git
cd CHiPS-RAG
./run.sh install
```

Create `.env` at the repo root — the minimum that boots:

```
JWT_SECRET=<random 64-hex string>
SARVAM_API_KEY_CHIPS=<key>
SARVAM_API_KEY_FG=<key>
SARVAM_API_KEY_FG2=<key>
CHIPS_ADMIN_PASSWORD=<password>
FG_ADMIN_PASSWORD=<password>
FG2_ADMIN_PASSWORD=<password>
```

`JWT_SECRET` is mandatory — the gateway refuses to start without it (`openssl rand -hex 32`). Copy
the Sarvam keys from a working machine's `.env`; they are secrets and are never committed.

### Run

```bash
./run.sh start           # start the stack (gateway :3000 -> pipelines 3001-3003 / 5001-5003)
./run.sh status          # what's running
./run.sh logs            # tail the gateway log
./run.sh restart         # restart, re-reading .env
./run.sh stop            # stop everything
```

On a managed GPU VM, `./run.sh restart` restores the local chat server and then
starts the app using the saved model settings. `./run.sh restart --gpu` explicitly
uses that GPU startup workflow. The SDC VM with a tunnel restarts the app normally.
Watch model startup with `tail -f logs/gpu-vm/chat.log`.

Open **http://localhost:3000**, pick a bot, sign in as `admin`. Restart after changing `.env`,
`pipelines.json`, or any Python/Node source — the app loads these once at boot.

<sub>The first query after a restart pays a **~13 s** model load (bge-m3, loaded lazily); later
ones are ~4 s. Ask one throwaway question to warm it before a demo. Budget ~2 GB RAM per bot in
use, ~6 GB for all three.</sub>

### Ingest documents

`deploy/ingest-all.sh` runs scrape → import → OCR for all three sites and is resumable — re-run
with `--resume` after any interruption.

```bash
# Small slice for a demo or smoke test (~an hour).
bash deploy/ingest-all.sh all --per-pipeline 5 --max-pages 20 --keep-stack --yes

# Everything (days of work on CPU). Run detached in tmux:
tmux new -s ingest
bash deploy/ingest-all.sh all --per-pipeline 100000 --keep-stack --yes --resume
#   detach: Ctrl-b d      reattach: tmux attach -t ingest

# Read-only checks.
bash deploy/ingest-all.sh check      # environment + paths
bash deploy/ingest-all.sh report     # what landed
```

<sub>`--per-pipeline` with a large number keeps OCR round-robining across all three sites, so an
interrupted run leaves them evenly populated rather than the first full and the last empty. A
single-run `flock` prevents overlapping ingests.</sub>

### Index documents

Only **verified** documents are embedded; the ingest run verifies and indexes them (on the GPU VM
`bash deploy/gpu-vm.sh index`). Elsewhere:

```bash
bash deploy/verify-all.sh            # verify + index every processed doc, all pipelines
bash deploy/verify-all.sh fg fg2     # a subset
bash deploy/verify-all.sh --status   # report only; changes nothing
```

Each bot's **Documents** panel is a view-only explorer: filter the documents (type, how the text
was read, in the bot or not), and see the source next to the text read from it.

### Deploying to another machine

The processed data is ~56 MB and copies in seconds; a fresh scrape + OCR is days. On a machine
that already has the data:

```bash
tar czf demo-data.tgz data/chips data/fg data/fg2
```

On the target machine, after Install and configure above:

```bash
tar xzf demo-data.tgz
./run.sh start
```

**Exclude `data/scrapped_data/`** (~3.7 GB of raw scraped PDFs) — needed only to re-OCR, not to run.

---

## Reviewing OCR quality

In each bot's **Documents** panel (browser, any OS), filter by how the text was produced —
**Sarvam OCR**, **Local OCR**, **Extracted text** — to triage the risky documents first.
**Check words** highlights words the OCR may have misread and offers ranked corrections on hover;
clicking one replaces it. Nothing is auto-corrected. If more than ~1 word in 8 is flagged, the
page was misread rather than mis-spelled — use **Re-process → Sarvam (all pages)** instead of
fixing words by hand.

<sub>Indexing runs at ~30–60 s per document on CPU, serialised (Qdrant is single-writer), so a few
thousand documents is many hours. OCR and chat quotas are separate — answers keep working even
when a pipeline's OCR credits run out.</sub>

## Making changes and pushing

`main` is the default branch. `data/`, `logs/` and every `.env` are gitignored — never commit
secrets or regenerated stores.

```bash
git checkout -b feature/my-change     # experimental work belongs on a branch
# ... edit ...
uv run python tests/test_retrieval.py      # keep the suites green
uv run python tests/test_text_gate.py
uv run python tests/test_spellcheck.py
node tests/test_signup_auth.js

git add <specific files>              # not `git add -A` — the repo root collects scratch files
git commit -m "Short imperative summary

Why the change was needed, not just what changed."
git push origin main                  # or: git push -u origin feature/my-change
```

**Restart the stack after pulling** (`./run.sh restart`) — Python and Node load their sources
once at boot, so a `git pull` alone changes nothing in the running app.

<sub>Tests are plain scripts, no pytest/jest needed. They use throwaway Qdrant collections and
user stores, so they never touch real data.</sub>
