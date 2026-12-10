# Disaster chatbot architecture

The citizen UI calls Flask. The retrieval path normalizes Hindi and Romanized
queries, adds hazard aliases, runs approved-version dense, lexical and
identifier searches in PostgreSQL, and fuses results. The answer model selects
evidence, and a validator checks complete excerpts against stored source text
before release. Model-generated prose is currently excluded from public
answers. Approved source excerpts stay in their original language.

The upload API stages files privately. A separate worker claims jobs with
row locks, parses PDF, DOCX, TXT, XLSX or CSV, uses a configured Tesseract
adapter for suspect PDF pages, and embeds passages in batches. Publication
supersedes the previous approved version in one transaction. Failed and
unapproved versions are excluded from search, the catalog and public source
access. The bootstrap schema includes an audit log and coarse metrics.

IRS and official alerts have explicit typed interfaces in
`disaster_app/integrations.py`. They have no credentials, query execution
or public routes. Live integration requires authorized source contracts.
