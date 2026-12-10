# Disaster chatbot cleanup manifest

| Decision | Area | Scope |
|---|---|---|
| KEEP | RackRoom client and smoke checks | Used by Flask, the ingestion worker and the model diagnostics. |
| KEEP | Disaster runtime, tests and deployment | Flask app, PostgreSQL schema, worker, frontend, tests and native server proxy configuration. |
| REMOVE | Container deployment | Remove the image recipe, build ignore file and Compose stack. Use native PostgreSQL and Python processes. |
| MODIFY | Document parsing and retrieval | Bring back the original Hindi quality gate and adapt v2.1 token and table packing. Restore Qdrant cosine indexing behind a dedicated adapter. |
| REMOVE | Legacy runtime | Remove the multi-assistant launcher, Node/Flask services, legacy indexing orchestration, scraper, and supporting scripts. The disaster runtime has no imports from those directories. |
| REMOVE | Legacy support files | Remove the retired runtime's tests, configuration templates, package manifests, locks, deployment scripts, documentation and assets. |
| DEFER | Departmental identity, live IRS and alerts | Keep the implementation boundaries and document the outstanding access requirements. |

The legacy files remain in the original `main` branch. Cleanup removes tracked files
only. Local secrets, document uploads, existing databases and Graphify artifacts
remain outside the cleanup.
