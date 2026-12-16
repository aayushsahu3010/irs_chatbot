# Disaster chatbot architecture

The citizen UI calls Flask. Retrieval expands Hindi and Romanized queries with
hazard aliases. PostgreSQL ranks eligible passages using exact cosine similarity,
full-text search and identifier matching. The answer model selects evidence,
and a validator checks excerpts against the original text. Table values retain
their row context.

The upload API stages files privately. A separate worker claims jobs with
row locks, parses PDF, DOCX, TXT, XLSX or CSV, uses a configured Tesseract
adapter for suspect PDF pages, and embeds passages in batches. Publication
supersedes the previous approved version in one transaction. Failed and
unapproved versions are excluded from search, the catalog and public source
access. Versioned migrations add audit, aggregate metrics and browser-scoped
conversation storage. User turns can inform bounded follow-up retrieval.

The ingestion worker adapts section and table packing from the v2.1 chunker
and reuses its Hindi PDF quality gate. Passage rows include their BGE-M3
embeddings. Reindexing replaces the passage rows and embeddings in one
transaction. Search filters eligible versions before returning evidence.

IRS and official alerts have explicit typed interfaces in
`disaster_app/integrations.py`. They have no credentials, query execution
or public routes. Live integration requires authorized source contracts.
