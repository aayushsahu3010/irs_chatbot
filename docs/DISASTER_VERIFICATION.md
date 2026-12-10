# Disaster chatbot verification

## Checkpoint and priorities

The previous branch started with nine passing tests, a bootstrap-only database
schema, and page-local chat history. Work in this checkpoint addressed schema
upgrades, session-scoped history, multilingual answer validation, citation
rechecks, admin review, and the uploaded corpus.

## Measured results

- 13 Python unit and Flask tests passed. These cover mixed-script queries,
  follow-up language changes, document parsing and mock OCR dispatch, numeric
  summary rejection, citation scope, session isolation, and sanitized provider
  failure responses.
- Both browser scripts passed Node's syntax check. Compose configuration passed
  validation. The Docker engine was unavailable and WSL could not start.
- All 11 uploaded files parsed locally, yielding 3,159 passages, including
  713 table rows. Both snakebite PDFs had usable text layers in this check.
  The inventory generated 162 source-anchored candidates for manual review,
  54 in each output mode. These are candidates, not labeled gold answers or
  a completed multilingual evaluation.
- RackRoom returned two models and 1,024-dimensional embeddings via the
  existing test connection. On the repeat synthetic checks, text timed out,
  streaming returned 429, and vision returned 403. No uploaded documents
  were sent to the HTTP gateway.

## Module status

| Module | Result |
|---|---|
| Local corpus extraction | IMPLEMENTED AND VERIFIED for the supplied files. OCR recognition accuracy remains unverified. |
| Local evaluation preparation | IMPLEMENTED AND VERIFIED. The ignored output is `disaster-data/evaluation/review-candidates.json`. |
| RackRoom embeddings and discovery | IMPLEMENTED AND VERIFIED with synthetic input. |
| Localized answers, citations and abstention | IMPLEMENTED BUT NOT FULLY VERIFIED. Fixture checks passed. The optional summary uses model review and falls back to verbatim evidence. Natural-language correctness and relevance have not been measured on the corpus. |
| Migrations, PostgreSQL retrieval, indexing and publication | IMPLEMENTED BUT NOT FULLY VERIFIED. The isolated pgvector runtime and protected corpus inference endpoint are unavailable. No approved version was published. |
| Browser-scoped conversation API and UI | IMPLEMENTED BUT NOT FULLY VERIFIED. Flask session tests and JavaScript syntax checks passed. Database and browser workflows still need end-to-end validation. |
| Admin management | IMPLEMENTED BUT NOT FULLY VERIFIED. Upload, review, approval/rejection, metadata, withdrawal, retry and aggregate metrics have routes and UI. Verifiable corrections, glossary/FAQ editing, individual operator identity and role attribution remain open. |
| OCR | IMPLEMENTED BUT NOT FULLY VERIFIED. Tesseract configuration and dispatch exist. Real Hindi/English scanned recognition was not evaluated, and RackRoom inline images remain blocked. |
| IRS and official alerts | BLOCKED BY EXTERNAL DEPENDENCY. Typed interfaces exist. An approved contract, role/scope rules, and source access are required. |
| Departmental sign-in and approved emergency guidance | BLOCKED BY EXTERNAL DEPENDENCY. An interim admin token and emergency route are present. |
| Production validation | NOT IMPLEMENTED as an acceptance result. Real DB/worker sequencing, translated answer quality, numerical and contradiction benchmarks, deployment, rate/concurrency limits, backup restore and departmental release approval remain open. |

Run `python -m unittest discover -s tests` for the local suite. The
[deployment guide](../DEPLOYMENT.md) has installation and startup commands,
and the [operator guide](DISASTER_ADMIN_USER.md) gives local audit and ingestion
commands. Bootstrap a separate pgvector database and configure an approved
inference route before indexing the uploaded corpus.
