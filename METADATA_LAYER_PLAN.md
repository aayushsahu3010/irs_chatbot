# Per-Document & Per-Chunk Metadata Layer — Plan (v2)

Status: proposed, v2 (2026-10-09). Supersedes v1 (2026-08-29), which covered units,
fiscal years and document type for budget tables only. Owner: dhyan-singh.

v2 is driven by the 75 real demo questions in `logs/demo_{fg,fg2,chips}.txt`: every
field below exists because one of those question types needs it, and §8 walks
through them. It also assumes the new OCR outputs: page-level quality from
`core/02_optimization/text_gate.py` and structured tables in `stage2/<doc>/tables.json`
(`core/01_preprocessing/vlm_ocr.py`).

---

## 1. Why

Answers are only as good as what each chunk *carries*. Today a chunk's Qdrant
payload is `{text, source, chunk, file, doc_id, sparse_embedding}` — a hash and some
text. Failures that trace straight back to that:

1. **Units.** A budget row reads `पूंजी व्यय … = 26500.00`; the unit "(राशि करोड़ में)"
   lives in a caption that chunking separated from the row. A demo answer gave
   "₹27,90,00,000,000 (हजारों में 2790000)" — a thousand-rupee table read as crore.
2. **Which year / which version.** Transfer policies exist for 2023, 2024 and 2025;
   reservation percentages changed over time. Nothing tells retrieval which order is
   current, so an outdated rule can be quoted.
3. **Context-free chunks.** "15 दिनों के भीतर आपत्ति प्रस्तुत करें" means nothing
   without knowing which order, which date, which subject.
4. **Questions about the collection.** "GAD ke published reports kaun se hain?" and
   "CHiPS latest notifications kya hain?" were *not found* in the demos — no passage
   answers them; a list of documents by type and date does.
5. **Names across scripts.** "E&IT department", "Krishak Unnati Yojana", "Ramesh Sahu"
   typed in Latin script must find "इलेक्ट्रॉनिकी एवं सूचना प्रौद्योगिकी विभाग",
   "कृषक उन्नति योजना", "रमेश साहू".
6. **Citations.** Answers cite `202600323_001.pdf`; a reader needs
   "आदेश क्र. … दिनांक 15.08.2026 — स्वतंत्रता दिवस समारोह …".

**Goal:** compute a reliable record once per document at ingest, copy the useful
part into every chunk, and use it at query time to filter, boost, route, assemble
and cite.

---

## 2. Where each field comes from

Cheapest and most reliable source first. A model is used only for what the others
cannot give, and its factual output is checked against the text (§5).

| Source | Gives | Cost |
|---|---|---|
| **Scraper manifest** (`data/scrapped_data/<p>/manifest.jsonl`) | URL, listing page (`parent_url`), fetch time, server `Last-Modified`, file hash | free, exists |
| **Listing row** on the parent page | the department's own subject line, number and date for that PDF — a **hint, never the truth**: sites are not standardised (Finance labels Hindi PDFs in English; layout tables mix whole page sections into one "row"). Used for the title only when the document's own words agree (≥ 60 %), for date / number only when the text has none; always kept as evidence for the model step | free; the scraper records every row incl. paged lists (`listing_rows.jsonl`, `run.py --listing-rows`) |
| **OCR sidecar** (`<hash>.pdf_confidence.json`) | pages, pages dropped by the gate, legacy-font pages, engine | free, exists |
| **`tables.json`** | per table: caption, unit, columns, rows, multi-page links | free, exists (vlm engine) |
| **Rules** (`core/01_preprocessing/doc_metadata.py`, new) | order number, dates, "विषय:" subject, "संदर्भ:" references, replace/amend phrases, units, fiscal years, districts (fixed list of 33), designations, doc type from headings/filename | milliseconds/doc |
| **Name lists** (`core/02_optimization/aliases.py`, new) | schemes, departments, posts in Hindi / English / Hinglish, built from the ~155-term English→Hindi glossary already in `rag_pipeline.py` + scheme/department names found in the corpus + transliteration | one-time build |
| **Model** (one call per document) | clean title when rules fail, doc type when ambiguous, topics (fixed list), summary, people + posts, scope (own vs central), deadline | ~1–3 GPU-hours for ~19k docs on the H100 |

---

## 3. The document record

One JSON object per document, keyed by `doc_id`, stored in a sibling file
`data/<pipeline>/doc_metadata.json` (keeps `documents.json` lean; regenerable).

```jsonc
{
  "doc_id": "…", "schema_version": 2,

  // provenance (exists today)
  "source_url": "…", "listing_url": "…", "fetched_at": "…", "last_modified": "…", "sha256": "…",

  // identity
  "title": "दिनांक 15 अगस्त, 2026 को स्वतंत्रता दिवस समारोह आयोजन के संबंध में निर्देश",
  "title_source": "listing" ,            // listing | subject_line | model
  "title_en": "…",                       // generated, for English questions
  "doc_type": "circular",                // circular | order | notification | memo | letter |
                                         // list | vacancy_notice | application_form | budget_summary |
                                         // budget_table | budget_speech | act_rule | policy |
                                         // annual_report | press_note | tender | web_page | other
  "order_number": "एफ 1-2/2026/1-3",
  "issue_date": "2026-08-14",
  "issuing_office": "सामान्य प्रशासन विभाग", "section": "…",
  "signatory": {"name": "…", "post": "…"},

  // links to other orders (evidence = the exact phrase in the text)
  "references":  [{"order_number": "…", "date": "…"}],
  "supersedes":  [{"order_number": "…", "date": "…", "evidence": "…अधिक्रमण…"}],
  "amends":      [{"order_number": "…", "date": "…", "evidence": "…आंशिक संशोधन…"}],
  "continues":   [{"order_number": "…", "date": "…", "evidence": "…क्रम में…"}],

  // computed across the corpus
  "status": "current",                   // current | superseded | duplicate
  "superseded_by": null, "duplicate_of": null,

  // scope and validity
  "scope": "state",                      // state (CG's own) | central (GoI circular forwarded)
  "applies_from": null, "last_date": "2026-09-30",   // deadlines: vacancies, tenders, applications

  // what it is about
  "topics": ["deputation"],              // fixed list (§3.1)
  "fiscal_years": ["2026-2027"], "primary_year": "2026-2027",
  "unit": "crore", "unit_evidence": "(राशि करोड़ में)", "unit_confidence": "high",
  "entities": {
    "districts": ["रायपुर"], "posts": ["अवर सचिव"],
    "schemes": [{"name": "कृषक उन्नति योजना", "alias_id": "scheme:krishak_unnati"}],
    "departments": [{"name": "…", "alias_id": "dept:eit"}],
    "people": [{"name": "…", "post": "…", "as_of": "2026-08-14"}]
  },
  "site_section": null,                  // web pages: about | structure | rti | contact | tenders | …

  // summary card (generated — used to FIND and DISPLAY, never to answer; §5)
  "summary_hi": "…", "summary_en": "…",
  "key_facts": {"applies_to": "…", "effective": "…", "deadline": "…"},
  "section_summaries": [{"heading": "…", "pages": [3, 9], "summary_hi": "…"}],   // long docs only

  // quality (from OCR)
  "pages": 6, "pages_dropped": 0, "legacy_font_pages": [], "has_tables": true, "n_tables": 2,

  "generated_by": {"rules": "doc_metadata v2", "model": "…"}, "generated_at": "…"
}
```

### 3.1 Fixed topic list (GAD-led; extend per department)

स्थानांतरण (transfer) · पदोन्नति (promotion) · वरिष्ठता (seniority) · प्रतिनियुक्ति
(deputation) · अनुकंपा नियुक्ति (compassionate appointment) · आरक्षण / रोस्टर
(reservation/roster) · भर्ती नियम (recruitment rules) · अवकाश (leave/holidays) ·
वेतन / भत्ते (pay/allowances) · अनुशासन (discipline) · प्रशिक्षण (training) ·
पुरस्कार / अनुदान (awards/grants) · RTI · संगठन / संरचना (organisation) · बजट (budget) ·
योजना (scheme) · समारोह / आयोजन (events) · other. The model must pick from the list.

---

## 4. The chunk payload

Each chunk inherits the filterable part of its document and adds its own place.

```jsonc
{
  "text": "…", "doc_id": "…", "source": "…", "chunk": 7, "sparse_embedding": {…},   // as today

  // inherited (denormalized from the document record)
  "title": "…", "doc_type": "circular", "order_number": "…", "issue_date": "2026-08-14",
  "issuing_office": "…", "scope": "state", "status": "current",
  "topics": ["deputation"], "primary_year": "2026-2027", "unit": "crore",

  // its own place
  "chunk_type": "text",                  // text | table_rows | table_whole | doc_card | form
  "pages": [3, 4], "section_path": ["3. पात्रता", "3.2"],

  // table chunks only (from tables.json)
  "table_id": "p3-t1", "table_group": "p2-t1", "row_range": [41, 60],
  "columns": ["मद", "2025-26 / बजट अनुमान", "2025-26 / पुनरीक्षित अनुमान"],
  "estimate_types": ["", "BE", "RE"], "caption": "…",

  // what is in it
  "names_latin": ["Ramesh Kumar Sahu"],  // transliteration of Devanagari names in the chunk
  "districts": ["दुर्ग"], "amounts": [{"value": 26500.0, "unit": "crore"}],

  // quality
  "page_flags": [],                      // e.g. ["suspect"] from the OCR gate
  "context_line": "[परिपत्र · सामान्य प्रशासन विभाग · क्र. … · 14.08.2026] विषय: … › 3. पात्रता"
}
```

**The context line** is prepended to the chunk text for embedding and reranking, and
shown to the answer model. It is what turns "15 दिनों के भीतर…" into a passage that
knows its order, date and subject.

**Chunk types:**
- `text` — prose, as today.
- `table_rows` — 10–20 rows of one table with the header repeated, every row written
  as "column: value" pairs, unit and caption attached. Rows of a multi-page table share
  `table_group` and the first page's header.
- `table_whole` — small tables (≤ ~30 rows) also get one whole-table chunk.
- `doc_card` — one per document: title, type, order number, date, office, summary,
  key facts. Lets broad questions find the right document when no passage matches.
- `form` — blank application forms; kept but ranked down.

---

## 5. Model-written fields: guardrails

- **Facts must be in the text.** Every order number, date, office, name and amount
  the model returns must appear in the document (after numeral/whitespace
  normalisation), or the field is discarded and logged.
- **Summaries find and display; they never answer.** `doc_card` chunks can bring a
  document into the candidate set and are shown under sources, but the answer model
  is given the document's own chunks. Numbers and dates inside a summary must also
  pass the evidence check, or the summary is regenerated once, then dropped.
- **Fixed lists where possible** (doc type, topics, site section) — no free-form labels.
- **Everything generated is marked** (`*_source`, `generated_by`).
- **Dates are sanity-checked**: 1990 ≤ year ≤ fetch year (+1 for fiscal years);
  OCR-garbled dates (seen: 2027/2071) are dropped rather than trusted.

---

## 6. Additions found by checking the real questions

1. **Name variants** (`aliases.py`) for schemes, departments and posts —
   "E&IT" ↔ "इलेक्ट्रॉनिकी एवं सूचना प्रौद्योगिकी विभाग", "Krishak Unnati Yojana" ↔
   "कृषक उन्नति योजना". Built from the glossary in `rag_pipeline.py` + transliteration; used both
   when tagging documents and when reading the question.
2. **Estimate type** on budget columns — BE (बजट अनुमान) / RE (पुनरीक्षित अनुमान) /
   Actuals (वास्तविक) — with the fiscal year, from table column labels.
3. **Website section** for web pages (about / structure / RTI / contact / tenders /
   …) from URL path and the page's menu — "GAD का मुख्य कार्य?", "RTI ke tahat kya
   jaankari?" are answered by those pages.
4. **The document list as a database** — `doc_metadata.json` queried directly for
   "which / latest / how many documents" questions.
5. **People with dates** — signatory, minister presenting a budget, listed
   officeholders — always with `as_of`, since officeholders change.

---

## 7. Query time: how the metadata is used

```
question
  │ 1. read it: years/dates, names (via aliases), intent, language
  ▼
  2. route ── catalogue ──► query doc_metadata.json (type, date, status) ──► list
           ── table ──────► table_rows chunks (lookup) / SQL over tables.json (count, total)
           ── passages ───► hybrid search
  │ 3. filter only on what the question STATES (retry without if empty);
  │    boost: current status, matching type/topic/entities; rank down superseded
  ▼ 4. rerank with the context line in front of each chunk
  ▼ 5. assemble: group by document, drop duplicates, attach units, add
  │    "replaced by order X", order by date
  ▼ 6. answer + cite: title · order no · date · page; "as of <date>" for changeable facts
```

**Intents:** `number`, `rule`, `latest`, `catalogue`, `lookup` (a person/row),
`count` (aggregate over a table), `definition`, `site_info`. Rules handle most;
a short model call resolves the rest.

**Filters are never silent dead-ends.** A hard filter is applied only when the
question names the value (a year, a document type, a district). If it returns
nothing, the search re-runs without it and the answer says so, rather than
"not found".

### 7.1 Prompts and token budget for the GPU model

The answer model is now **Qwen3-32B (FP8) served by vLLM, 32k context** — not
sarvam-105b. The prompts were written for Sarvam (long, repetitive language rules,
anti-hedging walls) and for a big window; they are rewritten for Qwen.

**Decision (2026-10-09): no reference note.** `REFERENCE_NOTE.md` /
`CG_EIT_AI_Budget_Reference.md` are no longer put into every prompt. Answers come
from retrieved chunks only; the facts the note was covering (AI Mission figures,
officeholders) are what the metadata routes, table rows and filters must find.

**Measured cost today** (Qwen tokenizer ratios on this corpus: 4.67 tokens per Hindi
word, ~1.9 per English/number word in documents, ~1.35 in plain English prose):

| Part | Tokens |
|---|---|
| answer rules (system prompt) | ~1,400 |
| reference note | ~1,000 (removed) |
| 8 Hindi chunks | ~9,100 (~1,140 each — 2.2× Sarvam's tokenizer) |
| normal answer: prompt + 4,096 output budget | ~15,700, plus Qwen's thinking |
| thinking mode: 16 Hindi chunks + rules | ~18,000+ before output |

This is why the VM saw HTTP 400 "prompt too long" rejections.

**Budget (32k window), enforced by code, not by a fixed chunk count:**

| Part | Budget |
|---|---|
| rules | ≤ 600 |
| evidence | ≤ 10,000 — filled in rerank order until the budget is reached |
| question + plan notes | ≤ 300 |
| answer | ≤ 1,500 (normal) / ≤ 2,500 (thinking mode) |
| Qwen thinking | off in normal mode; ≤ 3,000 in thinking mode |
| **total** | **≤ ~16,000** — half the window, so long Hindi evidence never overflows |

Counting uses vLLM's `/tokenize` endpoint (exact for the served model), with the
ratio estimate as a fallback. If the server still rejects a request for length,
the retry drops the lowest-ranked evidence first — not the answer budget.

**Shrinking evidence before it reaches the model (code):**
- table rows instead of whole pages; the header and unit once per table group;
- long text chunks trimmed to the passage around the matched terms (± a sentence or
  two), with the context line kept;
- duplicates and reposts removed; superseded orders kept only as a one-line
  "replaced by …" note unless the question is about history.

**The new answer prompt (shape):**

```
SYSTEM (≤ 600 tokens)
You answer questions for Chhattisgarh government officials from the passages given.
1. Answer first, in {Hindi|English|Hinglish}, the language of the question.
2. Every number, amount, date, order number and name must come from a passage;
   mark it with the passage number, e.g. [2]. Never calculate or guess a figure.
3. Explain general concepts (what a supplementary budget is) from your own
   knowledge, briefly, without a marker — kept separate from the facts.
4. Give every figure its unit; the unit is in the passage header.
5. Passages are labelled CURRENT or REPLACED; answer from CURRENT ones and mention
   a replaced rule only to say it changed.
6. A proposal is not a decision; say which it is.
7. If the passages do not answer the question, say so in one sentence.

USER
[1] परिपत्र · सामान्य प्रशासन विभाग · क्र. … · 14.08.2026 · CURRENT · p. 2
    <text>
[2] बजट सारांश · वित्त विभाग · 2026-27 · ₹ करोड़ · table: मद | 2025-26 RE | 2026-27 BE
    पूंजीगत व्यय | 16,300 | 26,500
…
Question: …
```

- **Passage markers `[n]` replace "never mention documents".** Code turns them into
  the Sources list, strips them from the displayed text if wanted, and uses them for
  the check after the answer: every number in a sentence must appear in the passage
  that sentence cites.
- **Language:** one line. Qwen follows it; the triple-repeated Sarvam workaround and
  the translate-retry step are removed for the GPU path (the output-language check
  stays, cheap).
- **Thinking control:** internal steps (question plan, thinking-mode PLAN/ASSESS)
  run with thinking off (`chat_template_kwargs: {"enable_thinking": false}`) and
  vLLM structured output (JSON schema), so they are fast and always valid JSON.
  Normal answers: thinking off. Thinking mode: on, with its budget. The UI's
  "Thought process" panel keeps working whenever thinking is on.
- **Thinking mode synthesis:** same rules, same evidence format and budget; its
  timeline comes from the metadata links (supersedes / amends), not regex alone.

---

## 8. Worked examples (real demo questions)

| Question | Read as | Route + metadata used | Answer shape |
|---|---|---|---|
| 2026-27 का कुल बजट कितने रुपये का है? | number, FY 2026-27 | table rows, filter `primary_year`, `unit`, `estimate_types` | "₹1,72,000 करोड़ (बजट अनुमान 2026-27)" + doc, page — the unit field prevents the demo's thousand/crore mix-up |
| E&IT department ka budget 2025-26 me kitna hai? | number, FY 2025-26, dept alias | table rows of that department's demand; BE and RE columns | both figures, each labelled BE / RE |
| स्थानांतरण पर प्रतिबंध की अवधि क्या है? | rule, topic transfer | passages, boost `status=current`, `doc_type=policy` | period under the 2025 policy + "(2024 policy: … — replaced)" if it changed |
| अनुकंपा नियुक्ति के लिए पात्रता क्या है? *(not found)* | rule, topic compassionate appt. | `doc_card` hits the base rules + amending circulars; `amends` links → timeline | current eligibility, what changed when, each part cited |
| दिव्यांगजनों के लिए आरक्षण कितना प्रतिशत है? | number, topic reservation | passages, `status=current`, latest `issue_date` first | the current % with order + date, "as of" |
| GAD ke published reports kaun se hain? *(not found)* | catalogue | `doc_metadata` where `doc_type=annual_report`, sorted by date | list of titles, dates, links |
| CHiPS latest notifications kya hain? *(not found)* | catalogue, latest | `doc_metadata` sorted by `issue_date` desc, top 10 | dated list with links |
| Who is the finance minister of Chhattisgarh? *(not found)* | lookup person/post | `people` on the latest `budget_speech` | "<name>, who presented the 2026-27 budget (date)" |
| Ramesh Kumar Sahu ki posting kahan hai? | lookup, Latin name | `table_rows` via `names_latin`; latest list first | his row + "as per List of Secretariat Officers 2025, p. 4" |
| Durg domicile ke kitne Section Officers hain? | count | SQL over that table in `tables.json` | the count + the rows counted |
| GAD का मुख्य कार्य क्या है? | site_info | web pages with `site_section=about` | from the department's own page |
| civil list kya hoti hai? | definition | model knowledge, confirmed against matching documents | explanation + any document that shows one |

**What metadata alone does not fix:** rules spread across amendments still need
thinking mode's timeline step (metadata supplies the links); definitions still
lean on the answer model's knowledge; facts in no document still need
`REFERENCE_NOTE.md` or an honest "not in the documents".

---

## 9. Pipeline placement and storage

On the VM: **OCR (2 passes) → metadata → chunking + indexing → app**.

- `core/01_preprocessing/doc_metadata.py` builds `data/<pipeline>/doc_metadata.json` (rules, then the
  model for gaps; resumable, per pipeline).
- A corpus pass computes `status` / `superseded_by` / `duplicate_of` by matching
  order numbers and hashes across documents.
- Chunking emits the chunk types of §4 with the context line; indexing writes the
  payload. On the VM this is a fresh index, so no in-place backfill is needed; for an
  existing store, payload-only fields can still be updated with `set_payload`, but
  the context line and table chunks change the embedded text and need a re-index.
- `aliases.py` is built once from the `rag_pipeline.py` glossary plus names mined from
  the corpus, and reviewed by hand.

---

## 10. Build order

**Status (2026-10-09):** step 4a done (prompts). Step 1 built: `core/01_preprocessing/doc_metadata.py`
(rules, `--report` for coverage + a review sample), `core/02_optimization/aliases.py` (33 districts,
posts, departments), listing rows in the scraper, and the `metadata` phase of
`deploy/gpu-vm.sh` (CPU, after OCR, before index). Measured on the local fg/fg2
copies (old Sarvam/docling OCR): GAD — order no. 93 %, issue date 97 %, office 96 %,
title 97 % (subject line 1,164 · listing-confirmed 617); Finance — titles mostly from
the document's own headings, issue date only where trustworthy (25 %: budget books
carry no dated letterhead). Re-check the report after the VM's OCR (different text
format). Nothing consumes the records yet — step 2 (chunking) does.

**Status (2026-10-10): steps 2–5 built, all in `deploy/gpu-vm.sh all`.**

| Step | Built | Measured / guard |
|---|---|---|
| 2 chunks | `core/chunk_builder.py`: heading-aware ~400-token text chunks, table rows under their column names (plain rows when the header is poor), doc cards, a context line on every chunk; `CHUNKER=hybrid` rolls back; `ingest_corpus` re-chunks documents made with another chunker | retrieval eval (`scripts/eval_retrieval.py`, 33 real demo questions, same sample both ways): old 27/33 → new 30/33 |
| 3 model pass | `core/02_optimization/doc_model_meta.py` (Qwen3-32B, JSON schema): Hindi+English title, topics, summaries, key facts, people | numbers, dates, names checked against the text (summary regenerated once, then dropped); a model title is display-only — never in the embedded context line |
| 4 query side | `core/query_plan.py` (years, types, topics, districts, intent), ranking factors in `retrieve_context`, `core/catalogue.py`, citations by title · number · date, one header per document in the evidence | ranking only, nothing excluded; superseded ×0.7; the document list is EVIDENCE for "which documents" questions (a misread question gets an extra passage, not a list); `QUERY_BOOSTS=0` |
| 5 table counts | `core/table_query.py`: SQLite over the table behind the best table chunks, the model writes one SELECT | SELECT on `t` only, row cap, time limit, the counted rows shown with neutral wording; `TABLE_COUNT=0` |

Review rule (2026-10-10): every feature must help answering more than it adds a new
way to fail — each has an off switch and stays on only while the eval shows it helps.

| Step | What | Where it runs | Effort |
|---|---|---|---|
| 1 | Rules extractor + listing-row titles + aliases; accuracy report | code + tests here; run on the ~4.3k existing fg/fg2 docs on this laptop (CPU, minutes) | 2 days |
| 2 | Table row chunks + `doc_card` + context line + payload fields | code here; small sample indexed locally (CPU embedding is slow, so hundreds of docs, not all) | 2 days |
| 3 | Model pass (title gaps, topics, summary, people, scope) + evidence check | code here; prompt tried on ~20–30 docs with the local model; full run on the VM's GPU | 1–2 days |
| 4 | Query side: intent + routes (catalogue, table lookup), filters/boosts, assembly, citations | code here; checked against the demo questions on the local sample | 2–3 days |
| 4a | Prompts for Qwen (§7.1): compact rules, `[n]` citations + number check, token budgeter, thinking control, structured JSON for internal steps, no reference note | code here; tried with the local Qwen model; tuned on the VM's Qwen3-32B | 2 days |
| 5 | Table counts/totals via SQL over `tables.json` | code here | ~1 week, after 1–4 |

The full-scale run of steps 1–3 happens on the VM after OCR; step 4 ships with the app.

---

## 11. Decisions to lock

- **Unknown unit:** leave `null` and say "unit not stated" (no CG-convention guess) —
  recommended; a wrong unit is worse than none.
- **Storage:** sibling `doc_metadata.json` (recommended) vs. extending `documents.json`.
- **Summary language:** Hindi + English for every document (recommended) vs. the
  document's own language only.
- **Hard filters:** only on values the question states (recommended) vs. also on
  inferred values.

## 12. Out of scope (tracked separately)

- Krutidev→Unicode conversion for pages flagged `legacy_font` (would recover text the
  gate currently drops).
- ~~Re-processing from the Documents panel~~ — dropped (2026-10-09): OCR never runs beside the
  answering model; the panel has no upload / re-OCR.
