# Chhattisgarh Disaster Information Assistant

The application uses Flask, PostgreSQL for metadata and lexical search, Qdrant
for vectors, a separate ingestion worker, and RackRoom for embeddings and
evidence selection. The pgvector backend remains configurable.

| Path | Purpose |
|---|---|
| `disaster_app/` | Chat API, citizen and admin pages, ingestion, retrieval and database schema |
| `rackroom_integration/` | Inference client and optional live model checks |
| `tests/` | Disaster chatbot tests |
| `deploy/` | Reverse proxy example |
| `docs/` | API reference, operator guide and verification results |

Start with the [deployment guide](DEPLOYMENT.md). See the [architecture](ARCHITECTURE.md),
[security boundaries](SECURITY.md), and [cleanup manifest](CLEANUP_MANIFEST.md).

Other references include the [API](docs/DISASTER_API.md),
[user and administrator guide](docs/DISASTER_ADMIN_USER.md), and
[verification report](docs/DISASTER_VERIFICATION.md).

Run the local tests from the repository root:

```powershell
python -m pip install -r disaster_requirements.txt
python -m unittest discover -s tests
```
