# Disaster chatbot cleanup manifest

| Decision | Area | Change |
|---|---|---|
| KEEP | RackRoom chat and embeddings | Reuse the verified HTTP client and configuration. Add a package-compatible import while preserving the direct smoke scripts. |
| MODIFY | Document ingestion and source anchors | The new reader/worker retain page and section provenance, normalized search text, and row-wise table evidence. Existing stage-specific paths stay outside the new runtime. |
| REPLACE | Active launcher and per-assistant web processes | The disaster deployment starts one Flask service and one ingestion worker. The old launcher, Node UI, and Flask endpoints remain in the checkout for compatibility and reference. |
| REPLACE | Active vector store | The new deployment uses one isolated PostgreSQL/pgvector database. It has no Qdrant dependency. |
| REMOVE | Legacy executables and dependencies from deployment image | The Docker build allowlists the Flask app, RackRoom adapter, and dedicated dependency manifest. No legacy source files are deleted. |
| DEFER | Old agents, GPU scripts, admin accounts and evaluation UI | They are outside the active runtime. Their references and tests remain intact until dependency-aware retirement is verified. |
| DEFER | Departmental identity, live weather/IRS adapters | The interfaces exist. Connection contracts and permissions are required before implementing the live adapters. |

All new runtime state lives under the isolated disaster database and private
source store. The existing production services and databases were untouched.
