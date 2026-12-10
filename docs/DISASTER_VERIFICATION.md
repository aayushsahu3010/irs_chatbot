# Disaster chatbot verification

## Checkpoint and priorities

The previous branch started with nine passing tests, a bootstrap-only database
schema, and page-local chat history. Work in this checkpoint addressed schema
upgrades, session-scoped history, multilingual answer validation, citation
rechecks, admin review, and the uploaded corpus.

## Measured results

The later production-port checkpoint reuses `main`'s text-quality gate, adapts
its v2.1 chunking, and adds a Qdrant backend. A native PostgreSQL 18 and Qdrant
fixture completed migration, draft exclusion, approval, dense retrieval,
failed and successful reindexing, and withdrawal using synthetic embeddings.
It used disposable databases and did not connect to IRS.

With the official BGE-M3 tokenizer and the stricter quality gate, nine DOCX
training modules produced 724 passages, including 131 grouped table chunks.
Both snakebite PDFs triggered the OCR/review path. The earlier pass below
describes the older chunker and accepted text layers. Neither PDF has been
approved or published. The new local inventory is
`disaster-data/evaluation/review-candidates-v2.json`.

- 13 Python unit and Flask tests passed. These cover mixed-script queries,
  follow-up language changes, document parsing and mock OCR dispatch, numeric
  summary rejection, citation scope, session isolation, and sanitized provider
  failure responses.
- Both browser scripts passed Node's syntax check. Native database verification
  still requires pgvector and the chatbot database credential.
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
| Migrations, PostgreSQL retrieval, Qdrant indexing and publication | IMPLEMENTED AND VERIFIED with disposable native services and synthetic embeddings. Approved corpus indexing still requires the real chatbot database credentials and a protected, responding inference endpoint. |
| Browser-scoped conversation API and UI | IMPLEMENTED BUT NOT FULLY VERIFIED. Flask session tests and JavaScript syntax checks passed. Database and browser workflows still need end-to-end validation. |
| Admin management | IMPLEMENTED BUT NOT FULLY VERIFIED. Upload, review, approval/rejection, metadata, withdrawal, retry and aggregate metrics have routes and UI. Verifiable corrections, glossary/FAQ editing, individual operator identity and role attribution remain open. |
| OCR | IMPLEMENTED BUT NOT FULLY VERIFIED. Tesseract configuration and dispatch exist. Real Hindi/English scanned recognition was not evaluated, and RackRoom inline images remain blocked. |
| IRS and official alerts | BLOCKED BY EXTERNAL DEPENDENCY. Typed interfaces exist. An approved contract, role/scope rules, and source access are required. |
| Departmental sign-in and approved emergency guidance | BLOCKED BY EXTERNAL DEPENDENCY. An interim admin token and emergency route are present. |
| Production validation | NOT IMPLEMENTED as an acceptance result. Real DB/worker sequencing, translated answer quality, numerical and contradiction benchmarks, deployment, rate/concurrency limits, backup restore and departmental release approval remain open. |

Run `python -m unittest discover -s tests` for the local suite. The
[deployment guide](../DEPLOYMENT.md) has installation and startup commands,
and the [operator guide](DISASTER_ADMIN_USER.md) gives local audit and ingestion
commands. Bootstrap a separate chatbot database, start native Qdrant and
configure the approved inference route before indexing the uploaded corpus.
