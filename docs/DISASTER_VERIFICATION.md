# Disaster branch verification

| Module | Status |
|---|---|
| Workspace and Git isolation | Verified. Dedicated branch, separate environment settings and source-data path, no remote push. |
| RackRoom transport and evidence selection | Verified with live BGE-M3 and Qwen3-VL on a synthetic passage supplied by a fixture store. No departmental material was sent. |
| TXT, CSV, PDF, DOCX, XLSX and OCR dispatch | Implemented. CSV, DOCX, XLSX and scanned PDF routing exercised with fixtures. The OCR engine call was mocked. |
| PostgreSQL/pgvector store and worker | Implemented. Live migration, concurrency, rollback, and retirement of source versions require a disposable pgvector instance. |
| Web API and UI | Implemented. Flask test client verified core routing, authorization and invalid input. Browser interactions and accessibility need validation. |
| Grounding | Exact source excerpt validation, citation resolution and selected-document coverage are tested. Semantic relevance, contradiction detection and natural multilingual answers need further work and evaluation. |
| Emergency routing | Basic patterns and a reviewed-text setting exist. Coverage and approved messaging need departmental review. |
| Identity, analytics and administration | Interim bearer-token access, version review, approvals, retry, withdrawal, feedback and aggregate latency are implemented. Departmental SSO, user roles/attribution, verified corrections, glossary/FAQ workflow and retention enforcement remain open. |
| IRS and official alerts | Interfaces exist. Live adapters are blocked by the absence of an approved schema/API and role contract. |
| Deployment | Dockerfile, Compose and reverse proxy example provided. The Docker engine was unavailable in this workspace. |
| Evaluation | Synthetic unit and Flask tests only. No departmental corpus, acceptance thresholds or performance measurements were available. |

Before any production release, complete end-to-end tests with an isolated
database, validate OCR on reviewed Hindi/English scans, establish the
department's protected model transport and identity, and measure the real corpus.
