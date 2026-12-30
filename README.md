# CG Disaster Sahayak

CG Disaster Sahayak is an embeddable disaster-information chatbot for approved
Chhattisgarh departmental documents. Citizens can ask in English, Hindi, or
Hinglish. Answers use retrieved passages and show their sources. The protected
admin page handles document upload, review, approval, and ingestion status.

## Run locally on Windows

From PowerShell, start the app with the project environment:

```powershell
cd D:\chatbot\CHiPS-RAG
& ..\.conda\envs\irs_chat\python.exe -m disaster_app start
```

Open <http://127.0.0.1:5050/> and keep the terminal open. The local startup
checks PostgreSQL, applies migrations, and starts the web app and ingestion
worker. Configure `.env.disaster` from `.env.disaster.example` before the first
run. Set the database URL, admin token, inference provider, and tokenizer path
for your machine. Keep `.env.disaster` private and out of Git.

The admin page is at <http://127.0.0.1:5050/admin>. Enter the configured admin
bearer token to manage documents. A document becomes available to citizens
after ingestion and approval.

## Architecture

- `frontend/` contains the React and TypeScript chatbot widget and its iframe
  integration.
- `disaster_app/` contains the Flask API, PostgreSQL retrieval, ingestion worker,
  emergency routing, admin routes, and database migrations.
- `rackroom_integration/` contains the OpenAI-compatible inference client and
  provider checks.
- PostgreSQL stores document versions, passage text, 1,024-dimensional BGE-M3
  embeddings, conversation history, audit events, and aggregate query metrics.
- RackRoom can provide chat and embeddings. Ollama can provide local inference
  and optional chat fallback when configured.

See [architecture](ARCHITECTURE.md), [deployment](DEPLOYMENT.md),
[security](SECURITY.md), [widget integration](docs/WIDGET_INTEGRATION.md),
[API reference](docs/DISASTER_API.md), and the
[administrator guide](docs/DISASTER_ADMIN_USER.md).

## Build the frontend

After changing frontend code, rebuild the assets from the frontend directory:

```powershell
cd D:\chatbot\CHiPS-RAG\frontend
npm ci
npm run build
```

## Run tests

From the repository root:

```powershell
cd D:\chatbot\CHiPS-RAG
& ..\.conda\envs\irs_chat\python.exe -m unittest discover -s tests
```

Build and run browser tests from `frontend/` with `npm run build` and
`npm run test:browser`.

## Production setup

Follow [DEPLOYMENT.md](DEPLOYMENT.md) for native PostgreSQL, inference, OCR,
reverse-proxy, backup, and recovery configuration. Production launch also
requires the department's approved identity integration, source approval
policy, emergency response text, privacy retention, and current-alert policy.
