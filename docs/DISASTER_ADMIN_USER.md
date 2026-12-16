# Disaster chatbot user and administrator guide

## Citizen guide

The chatbot uses a **centralized, preloaded departmental knowledge base**. Citizens never upload PDFs or documents to ask questions.

Open the standalone chatbot (`/`) or the embedded floating widget on an authorized portal, select a language (`Auto`, `English`, `हिन्दी`, or `Hinglish`), optionally choose a disaster topic shortcut, and ask a question. Open numbered citations to inspect the approved source excerpt and original document. Conversations are scoped to the browser session; starting or clearing a conversation never modifies the centralized knowledge base.

## Centralized document directories

```text
disaster-data/
  incoming/    Monitored drop folder for new or updated departmental files
  originals/   Immutable original file blobs keyed by version UUID
  processed/   Extracted passage & metadata artifacts
  quarantine/  Invalid or rejected incoming files
  archive/     Metadata snapshots of superseded or withdrawn versions
```

Authoritative document states (`draft`, `pending_review`, `approved`, `superseded`, `withdrawn`, `failed`) and ingestion job states (`queued`, `processing`, `extracting`, `needs_ocr`, `chunking`, `embedding`, `completed`, `failed`) are stored in PostgreSQL.

## Administrator dashboard

Open `/admin` and authenticate with your departmental bearer token to:

- Monitor knowledge base readiness, active/failed jobs, and indexed passage counts.
- Upload new documents or replace existing documents (automatically creates a new pending version while keeping the approved version live).
- Trigger an immediate scan of `incoming/` (**Scan Incoming Directory**).
- Retry failed jobs individually or in bulk.
- Inspect extracted passages, OCR flags, and edit metadata before approval.
- Test pending review drafts via the **Internal Reviewer Test Console** before approving them for citizens.
- Approve, reject, reindex, or withdraw document versions.

## Ingestion CLI commands

All commands use `python -m disaster_app`:

| Command | Purpose |
|---|---|
| `python -m disaster_app migrate` | Apply PostgreSQL schema migrations. |
| `python -m disaster_app ingest --path disaster-data/incoming --authority "Chhattisgarh SDMA"` | Initial or manual directory ingestion (checksum-deduplicated). |
| `python -m disaster_app reconcile` | Incremental directory reconciliation (detects new/modified files, skips unchanged checksums). |
| `python -m disaster_app watch --interval 30` | Continuously monitor `incoming/` with periodic reconciliation. |
| `python -m disaster_app worker --concurrency 2` | Recover interrupted jobs, reconcile `incoming/`, and process queued jobs with RackRoom BGE-M3. |
| `python -m disaster_app status` | Inspect job queue states, version states, and passage totals. |
| `python -m disaster_app retry --all` | Requeue failed ingestion jobs (`--version <uuid>` or `--all`). |
| `python -m disaster_app publish --version <uuid>` | Approve and publish a `pending_review` document version. |
| `python -m disaster_app withdraw --version <uuid>` | Withdraw an approved or pending version from retrieval and public access. |
| `python -m disaster_app start` | Launch the local ingestion worker (with automatic reconciliation), and Flask dev server. |
| `python -m disaster_app audit-corpus --path disaster-data/incoming --output disaster-data/evaluation/review-candidates.json` | Local corpus inventory and candidate question preparation. |
