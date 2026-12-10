# How to Run — CHiPS-RAG

A single shared codebase (`core/`) serves three department pipelines — **chips**, **fg**, **fg2** —
each with its own data under `data/<pipeline>/` and its own Sarvam key. A Node/Express gateway
each with its own data under `data/<pipeline>/` and its own API keys. A Node/Express gateway
(`selection/`) on port **3000** is a public launcher: it shows the pipeline selection and launches
each pipeline's Flask backend + Node UI. Each pipeline enforces its **own** login (admin/user).

```
Browser ──> selection :3000 (public — pick a pipeline)
                 └── chips → Node UI :3001 (own login) → Flask :5001 → data/chips/db
                 └── fg    → Node UI :3002 (own login) → Flask :5002 → data/fg/db
                 └── fg2   → Node UI :3003 (own login) → Flask :5003 → data/fg2/db
```

---

## 1. Prerequisites (one-time)

You need these on the machine **before** running the installer — everything else
is handled for you:

- **git**, to clone the repo.
- **Python** via [uv](https://docs.astral.sh/uv/) — install: `curl -LsSf https://astral.sh/uv/install.sh | sh` (Linux/macOS) or `winget install astral-sh.uv` (Windows).
- **Node.js** 18+ (tested on v24) — <https://nodejs.org>.

The installer (`run.sh`/`run.ps1 install`, or `deploy/setup.sh`) then handles the
rest automatically:

- **pm2** — installed globally (`npm install -g pm2`) if missing (process manager).
- **OS libraries for OpenCV** — on Linux, `import cv2` needs `libGL`/`glib` which
  pip can't provide; without them **OCR/ingest silently fails** while the query
  flow still works. `deploy/install-system-deps.sh` installs them (apt/dnf/yum/
  zypper/pacman). On Windows the opencv wheels are self-contained (you only need
  the Microsoft Visual C++ Redistributable, normally already present).
- **A native-import check** (`cv2`, `fitz`, `numpy`, `easyocr`) runs at the end of
  install and fails loudly with the fix, so a broken OCR setup is caught now
  rather than mid-ingest.
- **Embedding models** `BAAI/bge-m3` + `bge-reranker-v2-m3` and the EasyOCR models
  download on first use into the HuggingFace/EasyOCR caches (needs outbound
  internet on first run).
- No GPU required (runs on CPU; fp16 is auto-disabled without CUDA).
- No GPU required for basic retrieval (runs on CPU; fp16 is auto-disabled without CUDA).

> **Deploying to a Linux server?** See [DEPLOY.md](DEPLOY.md). Data location is
> controlled by `RAG_DATA_ROOT` (defaults to `<repo>/data`); set it to e.g.
> `/data/rag_data` to keep data on a separate volume from the code.

Install / sync dependencies (one-time):

**Windows (PowerShell):**
```powershell
.\run.ps1 install
```

**Linux / macOS:**
```bash
chmod +x run.sh        # first time only
./run.sh install
```

Either one runs `uv sync` (Python env → `.venv`) plus `npm install` in `selection/`
and `core/05_webui/nodejs/`, and installs pm2 globally if missing. To do it by hand:
```bash
uv sync
(cd selection && npm install) ; (cd core/05_webui/nodejs && npm install)
npm install -g pm2        # process manager (one-time; not an app dependency)
```

### Secrets — `.env` (repo root)
---

Per-pipeline Sarvam API keys live here (already present):
## 2. Secrets & LLM Configuration (`.env`)

```
Create or update `.env` in the repository root.

### Department API Keys
```dotenv
SARVAM_API_KEY_CHIPS=sk_...
SARVAM_API_KEY_FG=sk_...
SARVAM_API_KEY_FG2=sk_...
```

> All three keys return real answers (re-verified 2026-07-24). If a key runs out of credits the
> LLM step returns `402 No credits` while retrieval keeps working — point that pipeline's
> `SARVAM_API_KEY_*` at a funded key to fix.
### Chat LLM Provider Modes

### Chat LLM modes — current API or GPU VM
The root `.env` configures the chat provider for normal answers, reasoning, and Thinking mode calls.

The root `.env` selects the chat provider for normal answers and all Thinking
mode calls (planning, evidence assessment, answering and translation). Restart
the launcher and its Flask backends after changing the mode. The four chat settings
(`LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`) in root `.env` override
inherited terminal/PM2 values, including explicitly blank model/key values.
If a setting is absent from `.env`, its environment value still applies.
#### Option A: GPU / Remote vLLM Server Mode (Recommended for Dedicated Servers)
Supports OpenAI-compatible vLLM endpoints (e.g. Qwen2.5-32B-Instruct, Qwen2.5-VL):

**Current API mode (default):**

```dotenv
LLM_PROVIDER=sarvam
```

This uses the existing `SARVAM_API_KEY_CHIPS/_FG/_FG2` keys (or the existing
`SARVAM_API_KEY` override) and `SARVAM_MODEL` (default `sarvam-105b`). Existing Ollama offload and
fallback policies also remain active in this mode.

**GPU VM mode:**

```dotenv
LLM_PROVIDER=gpu
LLM_BASE_URL=http://127.0.0.1:8000/v1
# Remote GPU VM direct IP or SSH tunnel:
LLM_BASE_URL=http://103.51.8.88/v1
# Or via local tunnel: LLM_BASE_URL=http://127.0.0.1:8000/v1
LLM_MODEL=
LLM_API_KEY=
```

The production SDC VM already has the tunnel to the GPU VM. `127.0.0.1:8000`
must therefore be reachable **from the SDC VM running the Flask backend**; on a
Windows development machine it refers to Windows, not the SDC or GPU VM.
- **Endpoint**: Set `LLM_BASE_URL` to the base path ending in `/v1` (the app automatically accesses `/v1/chat/completions` and `/v1/models`).
- **Model Auto-Discovery**: If `LLM_MODEL` is left empty, the app automatically calls `GET <LLM_BASE_URL>/models` to discover and cache the active model ID.
- **Verification**:
  ```bash
  # Check reachable models from your shell
  curl -sS --fail http://103.51.8.88/v1/models
  ```

The GPU server must expose an OpenAI-compatible chat API. The app sends
`POST <LLM_BASE_URL>/chat/completions` with the same system/user messages,
temperature and token budget used by the current mode. Set `LLM_BASE_URL` to
the API base ending in `/v1`, not to `/v1/models`.

If `LLM_MODEL` is empty, the app discovers and caches the sole model ID from
`GET <LLM_BASE_URL>/models`. If multiple models are listed, set `LLM_MODEL` to
the exact `data[].id` you want. `LLM_API_KEY` is only needed if the GPU server
requires Bearer authentication; Sarvam keys are never sent to the GPU server.
An unavailable GPU reports an error rather than switching to the paid API.
If the GPU rejects the combined prompt/output token budget, the app retries with
a smaller output allowance (down to 256 tokens) while preserving the prompt.
This applies to normal and streaming calls and can result in a shorter answer.

Check the tunnel **on the SDC VM** before selecting GPU mode:

```bash
curl -sS --fail http://127.0.0.1:8000/v1/models
#### Option B: Sarvam Cloud API Mode (Default Fallback)
```dotenv
LLM_PROVIDER=sarvam
SARVAM_MODEL=sarvam-105b
```

If the server requires a key, add `-H "Authorization: Bearer <GPU_KEY>"`.
After saving the GPU settings in the root `.env`, restart the launcher:

```powershell
# Windows, only when a GPU endpoint/tunnel is reachable from Windows
.\run.ps1 restart
```

```bash
# Production SDC VM
pm2 restart ecosystem.config.js --env production --update-env
```

Watch new chatbot requests (provider/model and HTTP status, without keys or prompts):

```bash
tail -n 0 -F core/05_webui/flask-chips.log
```

GPU requests print `[llm-request] GPU LLM: POST chat/completions ...` before
connecting, followed by `[llm-response] GPU LLM: HTTP 200 ...` on success.

To return to the current API, set `LLM_PROVIDER=sarvam` and restart. This mode
switch affects chat generation; document retrieval and OCR retain their existing
configuration. OCR always uses the GPU VLM server.


---

## 2. Run the full stack (recommended)
## 3. Run the Full Stack

The selection gateway on **:3000** auto-launches all three pipelines
(Flask 5001–5003 + Node UI 3001–3003). First boot takes ~20–30s. Use the runner
script for your OS — both wrap the vendored PM2 (in `selection/node_modules`).
(Flask 5001–5003 + Node UI 3001–3003). First boot takes ~20–30s.

### Windows (PowerShell)

```powershell
.\run.ps1 start          # start (development mode)
.\run.ps1 status         # list processes
.\run.ps1 logs           # tail the gateway log
.\run.ps1 restart        # restart, re-reading .env
.\run.ps1 stop           # stop everything
```
*Add `-Prod` to start in production mode: `.\run.ps1 start -Prod`.*

Add `-Prod` to start in production mode: `.\run.ps1 start -Prod`.

> If PowerShell blocks the script with an execution-policy error, either run it once as
> `powershell -ExecutionPolicy Bypass -File .\run.ps1 start`, or allow local scripts for
> your user: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

### Linux / macOS

```bash
./run.sh start           # start (development mode; append --prod for production)
./run.sh status
./run.sh logs
./run.sh restart
./run.sh stop
./run.sh status          # list processes
./run.sh logs            # tail logs
./run.sh restart         # restart processes
./run.sh stop            # stop everything
```

On a GPU VM that previously started the local chat server, `./run.sh restart`
uses `deploy/gpu-vm.sh serve` to bring the model up before the app, preserving its
saved model settings. Use `./run.sh restart --gpu` explicitly for the first GPU
start. API clients and the SDC VM with an SSH tunnel keep the normal app restart.
Model startup logs are in `logs/gpu-vm/chat.log`.

### Either OS — raw PM2 (no script)

### Raw PM2 (Direct Control)
```bash
pm2 start ecosystem.config.js
pm2 list
pm2 logs selection
pm2 stop all
pm2 delete all
```

### Open it
---

1. Go to **http://localhost:3000** — the gateway is a **public launcher**, no login here.
2. Pick a pipeline → it opens that pipeline's UI and prompts for **that bot's own login**.
3. Sign in with the bot's admin (default `admin` / `changeme123`, or your `<BOT>_ADMIN_PASSWORD`).
## 4. Web UI & Evaluation Access

Or open a pipeline UI directly: **:3001** (chips), **:3002** (fg), **:3003** (fg2) — each redirects to its own login.
1. Navigate to **http://localhost:3000** (Public Gateway Launcher).
2. Choose a pipeline:
   - **CHiPS**: `http://localhost:3001`
   - **Finance (FG)**: `http://localhost:3002`
   - **General Administration (FG2 / GAD)**: `http://localhost:3003`
3. Sign in with the pipeline's admin account:
   - Default login: `admin` / `changeme123` (or configured `<BOT>_ADMIN_PASSWORD`).

### Every bot has its own login with roles
### Admin Sidebar Features
- **Chat**: Real-time Q&A with Thinking Mode, citation cards, and confidence scores.
- **Documents**: Inspect ingested documents, OCR statuses, and structured texts side-by-side.
- **Accounts**: Role-based access control (Admin / User), password resets, and OTP provisioning.
- **Evaluation Suite**:
  - **Corrections & Review Queue (`/evaluation.html#corrections`)**: Review questions flagged from the chatbot by admins, enter verified answers with official source URLs and effective dates (following the Re3 paper), and publish directly into PostgreSQL/pgvector to override outdated facts.
  - **End-to-end (Batch Test)**: Run test question batches in bulk and export answers to CSV/JSON.
  - **Component Evaluation (`/evaluation.html#components`)**: Deep-dive evaluation across **8 core pipeline components**:
    1. *Ingestion & OCR* (CER, WER, Table fidelity, Text Quality Gate F1)
    2. *Query Preprocessing* (Language detection, Intent classification, Bilingual expansion recall)
    3. *Hybrid Retrieval* (Recall@k, MRR, nDCG@10, Exact match hit rate, Dense vs Sparse vs Exact vs RRF ablation)
    4. *Second-Stage Reranking* (nDCG@k, MRR, Top-3 promotion rate, Score separation AUC)
    5. *Context Budgeting* (Needle retention rate, Truncation rate, Budget compliance)
    6. *Generation* (Faithfulness, Citation precision/recall, Latency TTFT)
    7. *Multi-Hop Loop* (Sub-query precision, Stop condition accuracy, Supersession detection)
    8. *Grounding Guardrails* (Unsupported number hallucination detection, Precision, Recall)
  - **Manual UI Testing with Curated Datasets**:
    - Pre-built test batches are available in `core/eval/samples/` and `test_data/eval/`:
      - `dummy_eval_hybrid_retrieval.xlsx` (15 queries across Hindi, English, Hinglish, exact order codes)
      - `dummy_eval_hybrid_retrieval.csv` (CSV equivalent)
      - `CHiPS_RAG_MultiComponent_Eval.xlsx` (Multi-sheet master workbook)
    - In `/evaluation.html#components`, select **Hybrid Retrieval**, drag-and-drop the `.xlsx` or `.csv` into the dropzone, and click **Run evaluation** to inspect live KPIs, ablations, slices, and failure breakdowns.
  - **Run History**: Filter past component runs, inspect KPI deltas, and review error rows.

Each bot (chips/fg/fg2) has a **standalone** sign-in with two roles, independent of the
gateway and of the other bots (separate accounts, separate session cookie):
---

- **admin** — full access, incl. the **Documents** explorer (view only: filter the documents and
  see each source next to the text read from it),
  an **Accounts** panel to provision more accounts, and **Batch test**: paste or load
  (.txt / .csv) many questions, the bot answers them one after another on the server
  (closing the page does not stop it), and the answers download as CSV (Excel) or JSON
  — for checking many answers at once. Runs are kept in `data/<pipeline>/batch_tests/`.
  On the GPU VM an admin can also switch the **Answer model** (Qwen3-32B / Sarvam-30B,
  `deploy/chat-models.conf`) in the chat sidebar: it serves every bot, and the switch
  restarts only the model server — a minute or two without answers.
- **user** — chatbot only (no Documents / Accounts / Batch test).
## 5. Development, Testing & Verification

Accounts are **admin-provisioned** (no public self-service signup) and stored,
bcrypt-hashed, in `data/<pipeline>/auth/users.json` (gitignored). On first run each bot
seeds one admin from its own `<BOT>_ADMIN_USER` / `<BOT>_ADMIN_PASSWORD` in the repo-root
`.env` — `BOT` = `CHIPS` / `FG` / `FG2` (fg2 also accepts the legacy `GAD_ADMIN_*`);
default `admin` / `changeme123` — **change it immediately** via the Accounts panel. An
admin creates the rest from **Accounts** in the sidebar.
### Running Automated Unit Tests
To verify all evaluation metrics, retrieval evaluators, and API endpoints:
```powershell
# Windows
uv run pytest tests/test_eval* -v

**Sign-in options** (every bot): password, **passwordless OTP**, and **password reset
via OTP** — the identifier can be a username, email, or mobile. If an account has an
email and/or mobile (set in the Accounts panel), it can receive a one-time code by
**email (SMTP)** or **SMS (CDAC MSDG gateway)**. Configure `SMTP_*` / `SMS_*` in
`.env` (see `.env.example`); when a channel is unconfigured it runs in **mock mode**
(the code is printed to the server log — fine for dev, not production).

### Stop everything

```powershell
.\run.ps1 stop           # Windows
# Linux / macOS
uv run pytest tests/test_eval* -v
```
```bash
./run.sh stop            # Linux / macOS
# or raw:
pm2 delete all
pm2 kill
```

> While running, the stack **owns** `data/*/db` — embedded Qdrant allows one process per
> store — so stop it before running the stage/query scripts below against the same DB.
> A script started anyway now fails in seconds with the holder's PID rather than hanging.
> To see who holds what at any time:
>
> ```bash
> uv run python core/qdrant_store.py          # all pipelines; add a name for just one
> ```
>
> If you need the backend and CLI tools running at the same time, switch to Qdrant
> server mode (`deploy/qdrant-server.yml`, `QDRANT_MODE=remote`) — see DEPLOY.md.
### Running Pipeline Scripts Individually

---

## 3. Run pieces individually (dev / debugging)

Everything is selected by the **`PIPELINE`** env var (`chips` | `fg` | `fg2`, default `chips`).
On PowerShell use `$env:PIPELINE="chips"` first; on bash prefix the command as shown.

### Query a pipeline (interactive CLI)

#### Interactive CLI Query
```bash
# Query the CHiPS collection directly
PIPELINE=chips uv run python core/04_embeddings_and_kg/scripts/embeddings_production.py --query
PIPELINE=chips uv run python core/04_embeddings_and_kg/scripts/embeddings_production.py --status
```

### One Flask backend only

#### Run Only Flask Backend
```bash
cd core/05_webui
PIPELINE=chips FLASK_PORT=5001 uv run --project ../.. python app.py
# then:  curl -X POST http://127.0.0.1:5001/api/query -H "Content-Type: application/json" \
#              -d '{"query":"What approval was given in the meeting?","num_results":3}'
```

### Ingest new documents (PDF → vector DB)
#### Check Qdrant Vector Store Lock Owners
Because embedded Qdrant enforces single-process access per data directory:
```bash
uv run python core/qdrant_store.py
```

On the GPU VM, scraped PDFs are processed through the local VLM OCR server:

#### Ingest New Documents (PDF → Vector Store)
```bash
bash deploy/gpu-vm.sh ocr       # Step 1: VLM OCR (scanned PDFs)
bash deploy/gpu-vm.sh metadata  # Step 2: Extract document metadata
bash deploy/gpu-vm.sh index     # Step 3: Structure-preserving chunking & BGE-M3 embedding
bash deploy/gpu-vm.sh serve     # Step 4: Start local chat model (Qwen3-32B) and chatbot services
```

#### Running a Single Department Bot Ahead (`bot <name>`)

To fast-track and serve a single department bot (e.g. `fg2` for GAD or `fg` for Finance) without waiting for all bots:
```bash
# Fast-track GAD bot (fg2) -> Port 3003
bash deploy/gpu-vm.sh bot fg2
bash deploy/gpu-vm.sh serve

# Fast-track Finance bot (fg) -> Port 3002
bash deploy/gpu-vm.sh bot fg
bash deploy/gpu-vm.sh serve
```

> [!IMPORTANT]
> **Department & Port Mapping**:
> - **`chips`**: CHiPS Document Assistant (`data/chips/`) on Port **3001** (Qdrant collection: `chips__db3`)
> - **`fg`**: CG Finance Intelligence AI (`data/fg/`) on Port **3002** (Qdrant collection: `fg__db3`)
> - **`fg2`**: GAD Governance Assistant (`data/fg2/`) on Port **3003** (Qdrant collection: `fg2__db3`)
> If you ingested documents into `data/fg2/`, you must open the **GAD bot on Port 3003**. Opening Port 3002 (`fg`) will show *"No documents have been indexed yet"* because `fg` has a separate vector collection.


#### Serving Vision-Language Models (VLM) on Port 8000 (`ocr-8b` / `ocr-32b`)

If you want the chatbot to answer questions using multimodal Vision-Language Models loaded on `:8000`:

- **Load Qwen3-VL-8B** (~17 GB BF16 weights):
  ```bash
  bash deploy/gpu-vm.sh ocr-8b
  ```

- **Load Qwen3-VL-32B-Instruct-FP8** (~33 GB FP8 weights):
  ```bash
  bash deploy/gpu-vm.sh ocr-32b
  ```

Both commands automatically:
1. Stop background search and OCR workers to maximize contiguous VRAM.
2. Unload any mismatched server on `:8000` (or preserve the instance if already running).
3. Start `vLLM` with `--host 127.0.0.1 --port 8000 --served-model-name ocr-32b` (or `ocr-8b`), with `gpu-memory-utilization 0.75` (reserving ~20 GB for BGE-M3 and reranker) and max context `65536` (64k tokens for 32B; 16k for 8B).
4. **Tool Calling Enabled by Default**: Configures `--enable-auto-tool-choice --tool-call-parser hermes` so agents and tools can invoke structured functions.
5. Point `.env` to `LLM_PROVIDER=gpu` and `LLM_BASE_URL=http://127.0.0.1:8000/v1`.
6. Start the web chatbot and all backend services on port `3000`.

**Runtime Overrides & Tool Calling Configuration:**
```bash
# Customize GPU memory utilization, model identifier, context length, or tool parser:
OCR_32B_GPU_UTIL=0.80 OCR_32B_MAX_MODEL_LEN=65536 OCR_32B_TOOL_PARSER=hermes bash deploy/gpu-vm.sh ocr-32b

# Force restart if port 8000 is already active:
FORCE_RESTART=1 bash deploy/gpu-vm.sh ocr-32b
```

##### How to Use & Test Tool Calling on Port 8000

When running multimodal or chat models with `deploy/gpu-vm.sh ocr-32b`, `ocr-8b`, or `chat-model qwen`, automatic function calling is active by default via `--enable-auto-tool-choice --tool-call-parser hermes`.

1. **Start the Model**:
   ```bash
   bash deploy/gpu-vm.sh ocr-32b
   ```

2. **Automated Verification Script**:
   Test the endpoint locally or over the network with the verification script:
   ```bash
   python scripts/test_tool_calling.py

   # Or against a remote VM IP / custom model:
   python scripts/test_tool_calling.py --endpoint http://<vm-ip>:8000/v1 --model ocr-32b
   ```

3. **Using in Python with the OpenAI SDK**:
   ```python
   from openai import OpenAI

   client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="none")

   tools = [
       {
           "type": "function",
           "function": {
               "name": "query_cg_budget_db",
               "description": "Query official Chhattisgarh state budget heads and allocations",
               "parameters": {
                   "type": "object",
                   "properties": {
                       "fiscal_year": {"type": "string", "description": "e.g. 2025-26"},
                       "department": {"type": "string", "description": "e.g. Finance, GAD, Health"}
                   },
                   "required": ["fiscal_year"]
               }
           }
       }
   ]

   response = client.chat.completions.create(
       model="ocr-32b",
       messages=[{"role": "user", "content": "Check the 2025-26 budget allocation for GAD."}],
       tools=tools,
       tool_choice="auto"
   )

   # When tool calling is active, the model emits tool_calls:
   tool_call = response.choices[0].message.tool_calls[0]
   print(f"Tool to invoke: {tool_call.function.name}")
   print(f"Arguments: {tool_call.function.arguments}")
   ```

4. **Testing via cURL**:
   ```bash
   curl -s http://127.0.0.1:8000/v1/chat/completions \
     -H "Content-Type: application/json" \
     -d '{
       "model": "ocr-32b",
       "messages": [{"role": "user", "content": "What is the weather in Raipur?"}],
       "tools": [{
         "type": "function",
         "function": {
           "name": "get_weather",
           "description": "Get current weather for a city",
           "parameters": {
             "type": "object",
             "properties": {"city": {"type": "string"}},
             "required": ["city"]
           }
         }
       }],
       "tool_choice": "auto"
     }'
   ```

#### IndiaAI GPU Capacity Demonstration & Synthetic Workload (Yotta)

To demonstrate GPU compute saturation and memory bandwidth under the IndiaAI Compute Programme (Yotta) before live end-user volume ramps up, the admin portal includes a one-click continuous synthetic workload generator:

##### 1. Accessing in the Admin Panel
1. Sign in to any department bot as `admin` (e.g. `http://<ip>:3003/login`).
2. Click **GPU Capacity (IndiaAI)** in the sidebar, or open `http://<ip>:3003/gpu.html` (also available directly within `gad-admin.html`).
3. **ONE Button to Start**: Click `▶ Start Workload (Keep GPU Busy)`.
   - Fires a continuous, parallel loop of synthetic administrative queries and high-resolution document images against the local model server on port `8000`.
   - Exercises the Vision Transformer (ViT) patch encoder and transformer attention layers, driving GPU compute utilization to 80–95% and saturating VRAM.
4. **ONE Button to Stop**: Click `⏹ Stop Workload Instantly`.
   - Immediately terminates all synthetic worker threads and returns the GPU to idle.

##### 2. Live Telemetry & Capacity Demonstrations
The dashboard displays real-time hardware telemetry queried from `nvidia-smi` every second:
- **GPU Compute Utilization (%)**: Live core compute saturation gauge.
- **VRAM Memory Allocation**: Real-time memory consumption (e.g., `56.2 GB / 80.0 GB`).
- **Thermals & Power Draw**: Operating temperature (°C) and active power consumption (Watts).
- **Generation Throughput**: Real-time tokens per second, total requests completed, and average latency (ms).
- **60-Second Rolling Graph**: Dynamic Canvas plotting compute %, memory %, and token rates over time.
- **Live Request Stream**: Live audit table showing every request dispatched to `:8000` with type (`TEXT` / `IMAGE`), latency, and tokens.

##### 3. Admin REST API Endpoints
All endpoints are protected under `requireGadAdmin`:
```bash
# Query live GPU telemetry and workload state:
curl -b "gad_session=<admin_cookie>" http://127.0.0.1:3003/api/admin/gpu/status

# Start continuous workload (optional parameters: concurrency, include_images):
curl -X POST -H "Content-Type: application/json" -d '{"concurrency": 2, "include_images": true}' \
  -b "gad_session=<admin_cookie>" http://127.0.0.1:3003/api/admin/gpu/start

# Stop continuous workload instantly:
curl -X POST -b "gad_session=<admin_cookie>" http://127.0.0.1:3003/api/admin/gpu/stop
```

#### Document Chunking, Metadata Extraction & Qdrant Indexing (`run_pipeline.py`)

The upgraded chunking pipeline produces deterministic chunks, extracts strict signing dates, tracks supersession references, and indexes metadata into Qdrant.

##### 1. Check Live Status (`--status`)
Inspect Qdrant connection, collections, live vector point counts, and on-disk chunk totals across all departments in one command:
```bash
uv run python run_pipeline.py --status
```
*(Also accessible via `python run_pipeline.py --status`; it automatically executes inside `.venv`).*

##### 2. Run Chunking & Ingestion
```bash
# General Administration Department (GAD / fg2):
uv run python run_pipeline.py --input data/fg2/stage2/ --output data/fg2/chunks/ --index-qdrant

# Finance Department (fg):
uv run python run_pipeline.py --input data/fg/stage2/ --output data/fg/chunks/ --index-qdrant

# CHiPS:
uv run python run_pipeline.py --input data/chips/stage2/ --output data/chips/chunks/ --index-qdrant
```

##### 3. Key CLI Options & Automatic Behaviors
- **Auto-Collection Detection**: The pipeline automatically identifies the target Qdrant collection based on the input path (e.g. `data/fg2/...` maps to `fg2__db3`, matching the bot's expected collection).
- **Custom Collection Override**: Pass `--collection <name>` if you wish to write to an alternate collection (e.g. `--collection chips_chunks`).
- **Auto-Collection Creation**: If the target collection does not exist in Qdrant, the pipeline automatically creates it (1024 vector dimensions, Cosine distance) before ensuring payload indexes, preventing 404 errors.
- **Offline / Pure Regex Mode (`--no-llm`)**:
  ```bash
  uv run python run_pipeline.py --input data/fg2/stage2/ --output data/fg2/chunks/ --index-qdrant --no-llm
  ```
  Runs 100% offline with zero network or model requests, using deterministic regex for dates and order numbers.
- **Auto-vEnv Delegation**: If invoked with global `python3 run_pipeline.py`, the script automatically detects the environment and re-executes inside `.venv/bin/python`.

##### 4. Useful Diagnostic & Inspection Commands
```bash
# Verify Qdrant collections list
curl -s http://127.0.0.1:6333/collections

# Check vector points count in a specific collection
curl -s http://127.0.0.1:6333/collections/fg2__db3

# Check generated chunk count on disk
wc -l data/fg2/chunks/chunks.jsonl
wc -l data/fg2/chunks/doc_cards.jsonl

# Review flagged documents needing date/number validation
head -n 25 data/fg2/chunks/needs_review.csv

# Review unresolved supersession references
head -n 25 data/fg2/chunks/unresolved_supersedes.csv
```

#### Website URL Hierarchy Organizer & Document Explorer Navigation

You can organize raw PDFs and OCR markdowns into a folder structure that mirrors the official GAD (`gad.cg.gov.in`) website structure, enabling operators to trace documents directly both on disk and in the Web UI.

##### 1. Build Website Hierarchy on Disk (`core/organize_by_url.py`)
```bash
# Organize GAD (fg2) documents using symlinks (zero disk space duplicate):
uv run python core/organize_by_url.py --pipeline fg2 --mode symlink

# Organize Finance Department (fg):
uv run python core/organize_by_url.py --pipeline fg --mode symlink

# Organize CHiPS:
uv run python core/organize_by_url.py --pipeline chips --mode symlink
```

*CLI Options:*
- `--pipeline <chips|fg|fg2>`: Target department pipeline (default: `fg2` / GAD).
- `--mode <symlink|hardlink|copy>`: File linkage mode (default: `symlink` creates fast lightweight links; use `copy` if you require fully standalone copies).
- `--output <dir>`: Optional custom destination folder (defaults to `data/<pipeline>/site_structure/`).

*Output Tree Example (`data/fg2/site_structure/`):*
```text
data/fg2/site_structure/
├── SITE_MAP.md                         # Hierarchical site map with OCR/Index status badges
└── gad.cg.gov.in/
    ├── circulars/
    │   └── 2024/
    │       ├── order_123.pdf           # Symlink to raw source PDF
    │       ├── order_123.md            # Symlink to OCR structured markdown
    │       └── order_123_meta.json     # Provenance card (source URL, status, hash id)
    ├── rti/
    │   └── rti_manual.pdf
    └── gazette/
```

##### 2. Web UI Document Explorer Navigation
In the top-left **Document Explorer** (`http://<ip>:3003/documents.html`):
- **Section Filter Dropdown**: Choose specific website categories (e.g., `📁 circulars/2024`, `📁 rti`, `📁 gazette`) to immediately see which documents from that website section have been processed.
- **Section Badges**: Every document in the list displays a `📁 <section>` pill and the original source URL.
- **Breadcrumb Inspector**: The header bar displays the hierarchical path `📁 gad.cg.gov.in > <section>` alongside the document's verification status, OCR engine, and chunk count.

The OCR client is `core/01_preprocessing/ocr_scanned.py`, the model client is
`core/01_preprocessing/vlm_ocr.py`, and page quality checks are in
`core/02_optimization/text_gate.py`. The old `run_stage1.py` / `run_stage2.py`
Docling OCR commands were removed. See [INGESTION.md](INGESTION.md) for details.
---

## 4. Layout reference
## 6. Directory Layout Reference

```
core/                         shared code (all pipelines)
  01_preprocessing/ … 05_webui/
  pipeline_config.py          resolves PIPELINE -> data paths, collection, key
  pipeline_master.py          ingest orchestrator
pipelines.json                per-pipeline registry (ports, collection, dataRoot, key env)
.env                          Sarvam keys (gitignored)
data/<pipeline>/              input_pdfs, downloads, stage1, stage2, used_files,
                              optimization, chunks, db (Qdrant), manifest.json
selection/                    :3000 gateway (login + pipeline picker + launcher)
core/                         Shared RAG codebase across all departments
  ├── 01_preprocessing/       VLM OCR (Qwen2.5-VL), image prep, metadata extractor
  ├── 02_optimization/        Aliases, text quality gate, Krutidev mojibake detectors
  ├── 03_chunking/            Chunking scripts
  ├── 04_embeddings_and_kg/   BGE-M3 embedding models, vector store connectors
  ├── 05_webui/               Flask REST API, evaluators, Node.js proxy & admin dashboards
  ├── eval/                   Component evaluation framework
  │   ├── normalizer.py       Devanagari digit & NFC normalization
  │   ├── metrics.py          Recall@k, MRR, nDCG, Lift, CER/WER, exact match math
  │   ├── registry.py         8-component schema, threshold targets, and formulas
  │   ├── storage.py          SQLite persistent run store (`eval_runs.db`)
  │   ├── validator.py        Batch schema validator (CSV/JSON/XLSX with UTF-8 Devanagari)
  │   ├── runner.py           Async job execution with progress tracking
  │   ├── components/         Isolated component evaluators
  │   └── samples/            Sample batch upload templates for all 8 components
  ├── chunk_builder.py        Structure-preserving chunker (text, tables, doc_card)
  └── pipeline_config.py      Per-pipeline paths, collections, and keys
data/<pipeline>/              Data directory per department instance (chips, fg, fg2)
  ├── chunks/                 Generated text chunks (<doc_dir>/structured_chunk_001.txt)
  ├── db/qdrant_local/        Local embedded Qdrant vector database storage
  ├── eval/eval_runs.db       Persistent component evaluation run history
  ├── input_pdfs/             Raw source PDFs
  └── stage2/                 OCR markdown and extracted 2D table structures
pipelines.json                Port assignments, collection names, and data mappings
selection/                    Port 3000 gateway launcher and pipeline switcher
```

Change ports/collection/data roots in **`pipelines.json`** (read by both Python and the Node launcher).

---

## 6. Troubleshooting & Diagnostics

### Diagnostic Commands

```bash
# 1. Inspect live Qdrant collections, vector point counts, and disk chunks
uv run python run_pipeline.py --status

# 2. Inspect store lock holders across all department bots
uv run python core/qdrant_store.py

# 3. Check health and diagnostic payload via curl
curl -s http://127.0.0.1:5001/api/health | jq .
curl -s http://127.0.0.1:5002/api/health | jq .
curl -s http://127.0.0.1:5003/api/health | jq .
```

### Common Issues & Solutions

| Symptom | Cause | Solution |
|---|---|---|
| **Send button inactive / *"No documents have been indexed yet"*** | **1. Bot/Port Mismatch**: You ingested documents for one bot (e.g. `fg2` on port 3003) but opened a different bot (e.g. `fg` on port 3002).<br>**2. Chunking vs Upserting**: `run_pipeline.py` creates `.jsonl` chunks but does not compute BGE-M3 vector embeddings. | **1.** Run `uv run python run_pipeline.py --status` to see which collection has points.<br>**2.** Embed and index into the target collection: `uv run python scripts/ingest_corpus.py --bot <bot> --force`<br>**3.** If on VM, switch to the correct bot: `bash deploy/gpu-vm.sh bot <bot>` and access its matching port (**3001** for `chips`, **3002** for `fg`, **3003** for `fg2`). |
| **`Flask backend failed to start`** | Missing virtual environment or uninstalled dependencies. | Ensure `.venv` exists and is synced (`uv sync`). The launcher automatically searches for `.venv\Scripts\python.exe` (Windows) or `.venv/bin/python` (Linux). |
| **`Vector store ... is in use by pid N`** | Embedded Qdrant is single-process per directory. | Stop the holder process with PID $N$ or run `uv run python core/qdrant_store.py` to identify it. On VM, use server mode (`QDRANT_MODE=remote`). |
| **Bot stuck on `Preparing…`** | Backend could not open its store due to a lock or connection failure. | `GET /api/health` returns a `store` block naming the holder; `uv run python core/qdrant_store.py` shows the same from the shell. |
| **Port already in use (`EADDRINUSE`)** | A previous instance is lingering. | Run `pm2 delete all` and stop orphan Node/Python processes on ports 3000–3003 and 5001–5003. |
| **LLM returns `HTTP 402 No credits`** | The Sarvam API key in `.env` has exhausted its quota. | Switch to `LLM_PROVIDER=gpu` with a local vLLM endpoint, or update the key in `.env`. |
| **`GPU LLM connection refused`** | GPU server or SSH tunnel is not running. | Verify local model server on port 8000: `curl -sS http://127.0.0.1:8000/v1/models` or restart with `bash deploy/gpu-vm.sh serve`. |
| **`Cannot use the existing model server on :8000` / `Connection refused`** | `LLM_MANAGE_SERVER=0` was saved in `.env` (e.g. from a previous `ocr-32b` or unmanaged run), but the server on port 8000 is not currently running (e.g., `bot <bot>` stopped port 8000 to free GPU memory for OCR/indexing). | **1.** Start the chat model explicitly: `bash deploy/gpu-vm.sh chat-model qwen` (sets `LLM_MANAGE_SERVER=1` and boots Qwen on `:8000`).<br>**2.** Or start the 32B VLM: `bash deploy/gpu-vm.sh ocr-32b`.<br>**3.** Verify port 8000: `curl -s http://127.0.0.1:8000/v1/models`.<br>**4.** Then launch the app: `bash deploy/gpu-vm.sh serve`. |
| **OCR fails on Linux (`import cv2`)** | Missing system OpenGL libraries (`libGL`, `glib`). | Run `bash deploy/install-system-deps.sh` to install system dependencies. |
| **Login fails for `admin`** | Password changed or account file corrupted. | Initial credentials are seeded on first launch (`admin` / `changeme123`). Delete `data/<pipeline>/auth/users.json` and restart the pipeline to re-seed from `<BOT>_ADMIN_PASSWORD`. |
| **Models re-downloading on startup** | Cache directory missing or running under another user. | Models cache in `~/.cache/huggingface/hub`; verify `HF_HOME` is preserved across sessions. |
