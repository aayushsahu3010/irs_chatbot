# Disaster chatbot deployment

## Windows development with local PostgreSQL

From the repository root, use the project interpreter or a separate virtual
environment. Install `disaster_requirements.txt`. Copy `.env.disaster.example`
to `.env.disaster` once, then configure an isolated **PostgreSQL with pgvector**
database, the approved provider, and the admin token. Development may use a
protected local HTTP tunnel or the previously verified HTTP test endpoint
with synthetic/public material. Set `DISASTER_DEVELOPMENT=true` for local Flask.
Use `127.0.0.1:5432/disaster_kb` for the local server unless PostgreSQL
listens on a different port. Install pgvector for that server and have a
database administrator enable the `vector` extension in the chatbot database.

```powershell
python -m pip install -r disaster_requirements.txt
python -m disaster_app migrate
python -m disaster_app provider-check
python -m disaster_app worker
```

In another terminal run `python -m disaster_app serve`. Open
`http://127.0.0.1:5050/` or `/admin`. An OCR command such as Tesseract needs
Hindi and English language data. No OCR job is sent to RackRoom.
The ingestion worker requires HTTPS or a loopback inference endpoint. Use
loopback only for an inference service on the same host or a protected tunnel.

## Linux native deployment

Install the Python dependencies in a virtual environment. Configure a native
PostgreSQL server with pgvector and a dedicated chatbot database. Set the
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

- Readiness 503 or database errors: check the isolated DSN and migration state.
- Provider 503: check the base URL, TLS, bearer key and model availability.
- `ocr_unconfigured` or an unreliable page: configure and verify the OCR
  adapter or provide a reviewed replacement. Failed versions can be retried.
- No approved answers: run the worker and approve a successfully indexed
  version. Verify that the configured provider/model matches the index.
