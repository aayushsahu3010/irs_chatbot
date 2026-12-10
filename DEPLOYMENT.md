# Disaster chatbot deployment

## Windows development with local PostgreSQL

From the repository root, use the project interpreter or a separate virtual
environment. Install `disaster_requirements.txt`. Copy `.env.disaster.example`
to `.env.disaster` once, then configure an isolated **PostgreSQL database**,
a native Qdrant instance, the approved inference provider, and the admin token.
Development may use a
protected local HTTP tunnel or the previously verified HTTP test endpoint
with synthetic/public material. Set `DISASTER_DEVELOPMENT=true` for local Flask.
Use `127.0.0.1:5432/disaster_kb` for the local server unless PostgreSQL
listens on a different port. Set `DISASTER_QDRANT_URL=http://127.0.0.1:6333`
for a native instance listening on loopback. With this setting, the migrations
use PostgreSQL for metadata and Qdrant for vectors. Setting an empty Qdrant URL
selects the existing pgvector backend.

Download the [BGE-M3 tokenizer](https://huggingface.co/BAAI/bge-m3/blob/main/tokenizer.json)
and set `DISASTER_TOKENIZER_PATH` to the local JSON file. The tokenizer runs
locally without loading the embedding model. The ingestion worker requires
it outside development mode.

Place the [native Qdrant executable](https://github.com/qdrant/qdrant/releases)
at `disaster-data/tools/qdrant/qdrant.exe` or set
`DISASTER_QDRANT_EXECUTABLE` to its path. A local Qdrant process started by
the launcher uses `disaster-data/qdrant` for its persistent storage.

```powershell
cd D:\chatbot\CHiPS-RAG
..\.conda\envs\irs_chat\python.exe -m disaster_app start
```

The launcher checks the dedicated database login, starts local Qdrant if
needed, applies migrations, and starts Flask and the ingestion worker.
Press Ctrl+C in the launcher terminal to stop the processes it started.
Migrations create and validate a dedicated 1,024-dimensional cosine collection.
When switching an existing knowledge base to Qdrant, reindex its approved versions
from the admin dashboard. A failed reindex keeps the previous generation, which
remains usable on its original backend.

Open
`http://127.0.0.1:5050/` or `/admin`. An OCR command such as Tesseract needs
Hindi and English language data. No OCR job is sent to RackRoom.
The ingestion worker requires HTTPS or a loopback inference endpoint. Use
loopback only for an inference service on the same host or a protected tunnel.

## Linux native deployment

Install the Python dependencies in a virtual environment. Configure native
PostgreSQL with a dedicated chatbot database and a private Qdrant service. Set the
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

- Readiness 503: check the isolated DSN, migrations and Qdrant collection.
- Provider 503: check the base URL, TLS, bearer key and model availability.
- `ocr_unconfigured` or an unreliable page: configure and verify the OCR
  adapter or provide a reviewed replacement. Failed versions can be retried.
- `tokenizer_unconfigured`: set `DISASTER_TOKENIZER_PATH` to the approved local tokenizer file.
- No approved answers: run the worker and approve a successfully indexed
  version. Verify that the configured provider/model matches the index.
