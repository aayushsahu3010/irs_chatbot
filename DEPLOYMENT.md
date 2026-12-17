# Disaster chatbot deployment

## Windows development with local PostgreSQL

From the repository root, use the project interpreter or a separate virtual
environment. Install `disaster_requirements.txt`. Copy `.env.disaster.example`
to `.env.disaster` once, then configure an isolated **PostgreSQL database**,
the approved inference provider, and the admin token. Set
`DISASTER_DEVELOPMENT=true` for local Flask. Use
`127.0.0.1:5432/disaster_kb` unless PostgreSQL uses a different port.
PostgreSQL stores and searches 1,024-dimensional embeddings.

Download the [BGE-M3 tokenizer](https://huggingface.co/BAAI/bge-m3/blob/main/tokenizer.json)
and set `DISASTER_TOKENIZER_PATH` to the local JSON file. The tokenizer runs
locally without loading the embedding model. The ingestion worker requires
it outside development mode.

```powershell
cd D:\chatbot\CHiPS-RAG
..\.conda\envs\irs_chat\python.exe -m disaster_app start
```

The launcher checks the dedicated PostgreSQL login, applies migrations, and
starts Flask and the ingestion worker. Press Ctrl+C to stop those processes.

### Chat inference providers

Start Ollama separately and set `DISASTER_OLLAMA_URL=http://127.0.0.1:11434`
and `DISASTER_OLLAMA_CHAT_MODEL=qwen2.5:7b`. Select it with
`LLM_PROVIDER=ollama`. For RackRoom, select `LLM_PROVIDER=rackroom` and
set `RACKROOM_BASE_URL` to the administrator-provided HTTPS URL ending in
`/v1`, or an approved encrypted tunnel ending on loopback. Set
`RACKROOM_API_KEY` and `RACKROOM_MODEL` in the backend environment.
Run `python -m disaster_app provider-check` to check model discovery, a
synthetic chat request and embedding dimensions.

`LLM_FALLBACK_ENABLED` defaults to false. When enabled, RackRoom timeouts,
rate limits, access errors, missing models, server failures and empty chat
replies can use Ollama. Chat calls reserve time for the local attempt when
the overall budget permits it. Set `LLM_REQUEST_TIMEOUT` and
`CHAT_TOTAL_TIMEOUT` in seconds. The fallback uses the configured local
chat model and the same evidence validation.
Apply gateway data policy before routing real application requests remotely.
Set `LLM_STREAMING_ENABLED=true` to receive RackRoom SSE in the backend
and record first-token latency. The chat endpoint returns the validated
evidence as a complete response.

Keep the current embedding configuration for an existing index. For example,
an index built with Ollama's OpenAI-compatible `/v1` endpoint can continue
using that endpoint for embeddings while chat uses native Ollama. Switching
`DISASTER_EMBEDDING_BACKEND` changes the index identity and requires
reindexing approved documents. The app does not use chat failover to switch
embedding backends. Set both backends to `ollama` for a fresh fully local
installation without RackRoom credentials.
For databases with passages missing PostgreSQL embeddings, reindex the approved versions
from the admin dashboard. A failed reindex preserves the existing passage rows.

Open
`http://127.0.0.1:5050/` or `/admin`. An OCR command such as Tesseract needs
Hindi and English language data. No OCR job is sent to RackRoom.
The ingestion worker requires HTTPS or a loopback inference endpoint. Use
loopback only for an inference service on the same host or a protected tunnel.

## Linux native deployment

Install the Python dependencies in a virtual environment. Configure native
PostgreSQL with a dedicated chatbot database. Set the
provider URL to approved HTTPS and configure `DISASTER_STORAGE` as a private
directory writable by the application user. Set `DISASTER_OCR_COMMAND=tesseract`
if Tesseract and its language packs are installed.

```sh
python -m pip install -r disaster_requirements.txt
python -m disaster_app migrate
python -m dotenv -f .env.disaster run -- gunicorn --bind 127.0.0.1:5050 --workers 2 --threads 4 --timeout 90 'disaster_app.web:create_app()'
```

Run `python -m disaster_app worker` as a separate supervised process. Run migrations
before starting an updated web process. Readiness requires the current migration.

The web port binds to loopback. Adapt `deploy/disaster-nginx.conf.example`
for departmental TLS and access restrictions. Run readiness, authentication,
worker, OCR and browser checks before connecting a public network.
Separate database roles, provider quotas, retention and external log handling
must be configured for production.

## Backup and recovery

Pause ingestion and administrative publication or use coordinated snapshots.
Back up the knowledge database with `pg_dump -Fc` using authorized credentials,
and back up the private source directory and deployment secrets separately.
Test `pg_restore` against an isolated database, restore the matching source
directory, and verify active versions, sample citations and worker recovery.
Do not test restores against a running production database.

## Troubleshooting

- Readiness 503: check the isolated DSN, and migrations.
- Provider 503: check the base URL, TLS, bearer key and model availability.
- `ocr_unconfigured` or an unreliable page: configure and verify the OCR
  adapter or provide a reviewed replacement. Failed versions can be retried.
- `tokenizer_unconfigured`: set `DISASTER_TOKENIZER_PATH` to the approved local tokenizer file.
- No approved answers: run the worker and approve a successfully indexed
  version. Verify that the configured provider/model matches the index.
