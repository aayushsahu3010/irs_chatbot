# CHiPS-RAG Project Guide

## 1. Purpose

CHiPS-RAG is a bilingual (Hindi and English) document assistant platform for
government departments. It turns department documents into searchable passages,
retrieves passages relevant to a question, and asks a language model to produce
an answer grounded in that evidence. Answers can include references to the
documents used.

The repository contains a shared application and retrieval engine, three
department-specific assistant instances, a department workspace, and scripts
for local, server, and GPU operations.

## 2. Product areas

### Department assistants

The same application code serves three pipelines. Each pipeline has its own
document corpus, vector-store location, login and session scope, and configured
department API key.

| Pipeline ID | Assistant | Purpose | UI port | Flask API port | Data directory |
|---|---|---|---:|---:|---|
| `chips` | CHiPS Document Assistant | Chhattisgarh Infotech Promotion Society documents | 3001 | 5001 | `data/chips/` |
| `fg` | CG Finance Intelligence AI | Finance Department documents | 3002 | 5002 | `data/fg/` |
| `fg2` | GAD Governance Assistant | General Administration Department documents | 3003 | 5003 | `data/fg2/` |

`pipelines.json` is the shared registry for pipeline IDs, ports, labels, data
names, Qdrant collection names, and per-pipeline Sarvam key variable names.
Python resolves the active pipeline through `core/pipeline_config.py`; the Node
launcher reads the same registry. Set `PIPELINE=chips`, `PIPELINE=fg`, or
`PIPELINE=fg2` when running a pipeline-specific command.

### Department workspace

The CHiPS administration area also has a department workspace for managing
department accounts and files. It stores department data separately from the
three assistant corpora and uses PostgreSQL/pgvector for its department tables,
file processing and retrieval features. This workspace is distinct from the
main assistant Qdrant indexing flow.

## 3. High-level architecture

```text
Browser
  |
  v
Nginx (optional public reverse proxy, commonly port 80/443)
  |
  v
Selection gateway: Node.js / Express, port 3000
  | launches department services from pipelines.json
  +--> CHiPS UI :3001 --> Flask API :5001 --> data/chips + Qdrant
  +--> Finance UI :3002 --> Flask API :5002 --> data/fg    + Qdrant
  +--> GAD UI :3003 --> Flask API :5003 --> data/fg2   + Qdrant

GPU services (when configured):
  Flask RAG backend --> OpenAI-compatible chat API (usually port 8000)
  OCR runner       --> OpenAI-compatible vision API (usually ports 8001/8002)
```

The selection gateway is a launcher. Each assistant provides its own sign-in
and role checks. The Node service serves the web interface, handles user-facing
routes and proxies API calls to that pipeline's Flask service. Flask performs
retrieval, model calls, document operations, and other Python-side work.

The GPU services are independent of the application UI. Chat generation and
visual OCR use separate model endpoints and settings. The exact URL must be
reachable from the machine running the Flask worker. For a direct SDC-to-GPU
network route, the GPU Nginx reverse proxy can expose port 80 and forward API
requests to the GPU-local model server on `127.0.0.1:8000`; the model port can
remain loopback-only. Deployment-specific firewall and Nginx configuration
must match the actual network.

## 4. Main code map

| Path | Responsibility |
|---|---|
| `selection/` | Public launcher, pipeline selection, startup orchestration, and gateway login/session code. |
| `core/pipeline_config.py` | Resolves the active pipeline and its data paths/configuration. |
| `core/qdrant_store.py` | Central owner for Qdrant client creation, store ownership/locking, and local or remote store selection. |
| `core/01_preprocessing/` | GPU VLM OCR runner and supporting page/document metadata modules. |
| `core/02_optimization/` | OCR text quality gate, document/model metadata helpers, aliases, and spelling utilities. |
| `core/03_chunking/` | Chunk generation for OCR output; the current v2 builder is `core/chunk_builder.py`. |
| `core/04_embeddings_and_kg/scripts/` | Embedding/indexing, query retrieval, answer generation, LLM clients, prompts, trace/debug, and verified-memory retrieval. |
| `core/05_webui/app.py` | Flask API for chat, health/init, document review, indexing, and administrative operations. |
| `core/05_webui/nodejs/` | Per-assistant Node web UI/server, authentication, chat history, evaluation, and department workspace endpoints. |
| `Scraper/` | Current source crawler/fetcher/extractor and crawl configuration. |
| `scripts/ingest_corpus.py` | Builds or updates the vector index from prepared document outputs. |
| `deploy/` | GPU, OCR, setup, Nginx, storage, reporting, and maintenance scripts. |
| `tests/` | Automated unit and integration-oriented checks and evaluation question sets. |

## 5. Document ingestion and indexing

Ingestion converts source files into indexed passages. A typical sequence is:

1. **Acquire documents.** The scraper uses `Scraper/sources.yaml` and the
   crawler/fetch/extract modules to collect pages and linked files. Documents
   may also be supplied directly in the relevant pipeline's input area.
2. **Read PDF pages.** For scanned PDFs, `core/01_preprocessing/ocr_scanned.py`
   selects documents and resumes/records runs. `vlm_ocr.py` renders each PDF
   page as an image using PyMuPDF and sends that image to the configured local
   vision-language model endpoint. The model reads the page; PyMuPDF is used to
   render the page, not as the OCR engine. The active OCR setting is
   `STAGE2_ENGINE=vlm`.
3. **Check OCR quality.** `core/02_optimization/text_gate.py` assesses and
   cleans OCR text. Suspect or rejected pages are tracked for review or a second
   read according to the OCR runner and configured fallback. Page orientation
   is noted for review; the current OCR flow does not rotate pages before
   reading them.
4. **Add metadata and structure.** `doc_metadata.py` and related helpers attach
   document facts such as title, type, order/reference number, date, and
   department where those facts can be established from source text/rules.
5. **Build chunks.** The current chunk builder is `core/chunk_builder.py` and
   is selected through the chunking configuration (commonly `CHUNKER=v2`). It
   preserves headings and page references, represents tables as row-oriented
   passages, and can produce metadata document cards. The old Docling
   `HybridChunker` code remains in `core/03_chunking/` as a legacy/optional
   path; it is not the current v2 indexing builder.
6. **Embed and index.** `scripts/ingest_corpus.py` and
   `embeddings_production.py` use `BAAI/bge-m3` to create dense and lexical
   (sparse) representations and upsert chunk payloads into Qdrant. The indexer
   tracks processed chunks so repeat runs can skip unchanged work; use the
   documented force/rebuild options when intentionally rebuilding.

The main assistant corpus and department workspace have different ingest
routes. The departments workspace file-processing routes use the department
service and its PostgreSQL/pgvector records; they do not automatically invoke
the complete GPU OCR pipeline for scanned files.

### Data layout

The repository's runtime data root is controlled by `RAG_DATA_ROOT`; when
unset, it defaults to the repository's `data/` directory. Each pipeline gets
its own subdirectory. Common artifacts include:

| Artifact | Purpose |
|---|---|
| `scrape_raw/` or input PDFs | Source documents available for processing. |
| `stage2/` | OCR results, including `structured.md` and OCR sidecar data. |
| `documents.json` / registry files | Document identity, source, processing, and review metadata. |
| `chunks/` | Generated chunk files used by embedding/indexing. |
| `db/` | Embedded Qdrant vector store when local mode is used. |
| `auth/` | Per-pipeline account store when file-backed authentication is configured. |
| `batch_tests/`, evaluation and trace files | Administrative test runs and review/debug artifacts. |

Some deployments move all these directories to a mounted data volume with
`RAG_DATA_ROOT`. Data and secrets are operational state: they should be
backed up separately from source code and should not be assumed to be recreated
by `git pull`.

## 6. Question answering and retrieval

For a normal document question, the request travels through the active
assistant's Node UI/API proxy to Flask. The Python RAG pipeline then:

1. Handles the request mode and checks whether it is a simple greeting or
   another fast path that does not need document retrieval.
2. Looks up applicable, admin-verified correction records as additional
   evidence. These records are scoped to the active assistant and have
   effective/review dates; they supplement document search rather than serving
   as an unconditional cached answer.
3. Expands the query with bilingual glossary terms when applicable and embeds
   the query using `BAAI/bge-m3`.
4. Searches Qdrant for dense-vector candidates. BGE-M3 lexical weights provide
   a sparse retrieval arm; the code combines dense and sparse rankings with
   Reciprocal Rank Fusion (RRF). A separate Qdrant full-text arm can add
   distinctive exact terms such as an order number or reference code.
5. Optionally reranks candidates with `BAAI/bge-reranker-v2-m3` when
   `RERANK_ENABLED` is enabled. GPU serving configuration can enable this; a
   reranker failure falls back to the hybrid order.
6. Applies query-aware metadata ranking, duplicate filtering, per-document
   limits, and nearby-chunk expansion. The selected passages are bounded by
   the answer model's available context window.
7. Builds a grounded prompt and calls the configured chat model. The answer
   prompt asks for source markers that map to the retrieved evidence; the UI
   displays the answer and source references.

The optional Thinking mode uses the query-planning/multi-step path and provides
an inspectable search trace. It may perform additional retrieval rounds and
model calls, so it is slower than a direct answer. Admin query-processing
details expose trace records such as query expansion, candidate passages,
ranking, model selection, and answer-generation stages.

### Model roles and configuration

| Work | Typical component/model | Configuration family |
|---|---|---|
| Text embeddings and sparse weights | `BAAI/bge-m3` | Embedding code and model cache. |
| Candidate reranking | `BAAI/bge-reranker-v2-m3` | `RERANK_ENABLED`, candidate/threshold settings. |
| Answer generation | Sarvam API or an OpenAI-compatible GPU vLLM server | `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` and per-pipeline Sarvam keys. |
| Scanned-page OCR | Qwen vision-language model through an OpenAI-compatible vLLM server | `STAGE2_ENGINE`, `OCR_VLM_*`, `OCR_PRIMARY_MODEL` and fallback settings. |

The chat LLM setting does not choose the OCR model. Chat generation commonly
uses port 8000; OCR VLM endpoints commonly use ports 8001/8002 on the GPU VM.
Confirm the actual values in the deployment's private `.env` and service
commands. Never paste real `.env` credentials into tickets, logs, or Git.

## 7. Web interface and backend capabilities

### Assistant UI

The per-assistant UI includes:

- Hindi/English question entry and streamed or standard answers.
- Source references and retrieved-document details.
- Persistent per-user chat history, with pin/delete actions where enabled.
- Thinking mode and optional model selection on deployments that expose it.
- Admin-only document explorer, account management, batch testing, evaluation
  queue, verified corrections, and query-processing diagnostics.

### Flask API

The Flask app provides health and initialization endpoints, query and streaming
query endpoints, database status, document listing and review/indexing routes,
and administrative debugging endpoints. Representative endpoints include:

| Endpoint | Use |
|---|---|
| `GET /api/health` | Process/RAG health information. |
| `POST /api/init` | Initialize the RAG components and store for the active pipeline. |
| `GET /api/db-status` | Report vector-store and collection state. |
| `POST /api/query` | Run one normal question/answer request. |
| `POST /api/query/stream` | Stream the answer and progress events. |
| `GET /api/admin/query-debug/<trace_id>` | Return saved admin trace details when available. |
| `/api/documents...` | List documents and perform supported review/indexing actions. |

The UI-facing API is generally proxied by the pipeline's Node service; direct
Flask access is mainly for local diagnostics and internal service calls.

### Accounts and corrections

Each assistant has separate roles and sessions. Administrators provision
assistant accounts through the Accounts area. Depending on deployment
configuration, accounts are stored in per-pipeline JSON files or in PostgreSQL
with a pipeline identifier. OTP/password reset and self-registration depend on
the relevant SMTP/SMS and signup configuration.

The Evaluation area stores user-flagged answers for review. Admins can turn a
reviewed fact into a verified correction by supplying its official source,
excerpt, effective dates, and review date. Corrections are separate for each
assistant; they are evidence records and do not fine-tune the LLM.

## 8. Runtime and deployment

### Prerequisites

- Python 3.13 managed through `uv`.
- Node.js 18 or later and npm.
- PM2 for the selection gateway and process lifecycle.
- Linux system libraries needed by OpenCV/PDF processing for OCR/ingest.
- Network access to model endpoints and model repositories when required.
- GPU drivers and model-serving dependencies only on GPU deployments.

### Local development

From the repository root:

```bash
./run.sh install
cp .env.example .env
# Edit .env locally: set unique secrets and the required model/provider settings.
./run.sh start
./run.sh status
./run.sh logs
```

On Windows PowerShell, use the corresponding `run.ps1` commands. See
`HOW_TO_RUN.md` for OS-specific prerequisites and details. The launcher is
usually available at `http://localhost:3000`; pipeline UIs use ports 3001–3003.

### GPU VM operations

The GPU helper is `deploy/gpu-vm.sh`. Its commands are operation-specific; for
example:

```bash
bash deploy/gpu-vm.sh status
bash deploy/gpu-vm.sh all
bash deploy/gpu-vm.sh serve
bash deploy/gpu-vm.sh serve-existing
bash deploy/gpu-vm.sh ocr
bash deploy/gpu-vm.sh chat-model qwen
bash deploy/gpu-vm.sh sarvam-105
bash deploy/gpu-vm.sh ocr-8b
bash deploy/gpu-vm.sh ocr-32b
bash deploy/gpu-vm.sh check
bash deploy/gpu-vm.sh stop
```

Other supported operations include `scrape`, `metadata`, `index`,
`redo <phase> [bot]`, `skip <phase>`, and `bot <name>`. `chat-model <key>`
switches the answer model according to `deploy/chat-models.conf`; `sarvam-105`,
`ocr-8b`, and `ocr-32b` are convenience commands for specific model workflows. `serve`
starts/configures chat model serving for the app; `ocr` runs the GPU OCR
workflow; `check` performs configured health checks. The script is resumable
and records phase state under `.storage/state/gpu-vm/`. Its comment header is
the command reference for the checked-out version. The OCR and answer serving
phases use the same GPU and are intentionally scheduled separately by the GPU
workflow. `run.sh restart` on a GPU deployment may call the helper so the chat
model comes up before the app. Read the script and deployment `.env` for the
exact model names, ports, storage paths, and restart behavior on a particular
VM.

### Configuration files

- `.env.example`: documented environment-variable template.
- `.env`: private local/deployment secrets and overrides; do not commit it.
- `pipelines.json`: pipeline names, ports, labels and registry-level defaults.
- `deploy/storage-env.sh`: GPU VM storage environment setup.
- `ecosystem.config.js`: PM2 definition for the selection gateway.
- Nginx examples and setup scripts under `deploy/`.

Settings that are absent from `.env` may inherit from the process environment;
where a variable is explicitly set to an empty value, the application may treat
that as an intentional override. Restart the relevant workers after changing
environment values so they read the new configuration.

## 9. Operations and troubleshooting

| Symptom | First checks |
|---|---|
| UI remains on “Preparing…” | Check Flask logs, `/api/health`, `/api/db-status`, and Qdrant ownership diagnostics. A local Qdrant store has a single-process ownership lock. |
| Answer has no useful source | Check the assistant's indexed corpus, OCR quality, collection name, retrieved chunks, and admin query trace. |
| GPU chat mode fails | From the Flask host, request `<LLM_BASE_URL>/models`; verify the served model ID matches `LLM_MODEL` and the full prompt fits the server's context limit. |
| GPU OCR fails | Check the GPU OCR server endpoint/model, `OCR_VLM_*` settings, OCR run log and `<data_root>/ocr_quality.jsonl`. |
| Nginx returns 502 | Check the upstream's local health first, then `sudo tail -40 /var/log/nginx/error.log`, `sudo nginx -T`, and listening ports. Confirm only the intended server block handles the requested host/path. |
| User cannot sign in | Check the correct pipeline's account store and seed variables, session secret/cookie settings, and whether the account is enabled. OTP delivery requires correctly configured SMTP/SMS. |
| Ingest and queries contend for Qdrant | Stop or schedule work so one process owns an embedded store, or configure the documented remote Qdrant mode. |

Log locations vary by runner and deployment. Common locations include
`logs/`, `logs/gpu-vm/`, `core/05_webui/`, and PM2 logs. Avoid uploading logs
without reviewing them for secrets and personal data.

## 10. Security and data handling

- Keep `.env`, model credentials, database passwords, and user data out of Git.
- Use unique strong JWT/session secrets and administrator passwords per deployment.
- Keep model ports private; expose only the reverse-proxy/API paths required by
  the architecture. Restrict GPU VM port 80 at both host and cloud firewalls to
  authorized client networks where feasible.
- Use HTTPS for public browser access and secure cookies in production.
- Keep department datasets and account stores isolated by pipeline.
- Back up `RAG_DATA_ROOT` and PostgreSQL independently of source code.
- Treat retrieved documents and model answers as operationally sensitive; verify
  official sources before relying on an answer for a decision.

## 11. Useful references

- [README](../README.md) — repository entry point and quick-start material.
- [How to Run](../HOW_TO_RUN.md) — installation, local runtime, configuration,
  and troubleshooting.
- [Deployment Guide](../DEPLOY.md) — Linux server deployment.
- [Ingestion Guide](../INGESTION.md) — ingestion workflow and operations.
- [Verified Corrections](verified-corrections.md) — correction workflow.
- [Query Processing Details](query-processing-details.md) — admin trace stages.
- [GPU OCR README](../core/01_preprocessing/README.md) — GPU OCR commands and
  outputs.

---

This guide describes the code and configuration patterns currently present in
the repository. Server addresses, enabled model endpoints, credentials, corpus
contents, and firewall policy are deployment-specific; confirm them on the
target VM before applying operational commands.
