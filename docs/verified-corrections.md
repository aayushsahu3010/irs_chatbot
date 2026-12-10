# Verified corrections

Administrators can publish dated, sourced corrections as additional RAG evidence.
The system does not retrain the LLM or return a saved answer merely because a
question looks similar. The answer model still reads evidence and cites sources.

## Admin workflow

For CHiPS, Finance or GAD:

1. Save an incorrect answer using its existing admin flag button.
2. Open **Evaluation → Review queue → Correct answer**.
3. Supply a topic, complete question, corrected answer, official source title/URL
   and the source excerpt supporting the correction. Optional alternative
   questions can include Hindi and English equivalents asking the same fact.
4. Set Effective from, optional Effective until, and Review by. The editor
   defaults the review date to 30 days from the server's current Indian date.
5. Check the source-verification declaration and **Approve and publish**.

After publication, the existing personal review item is marked reviewed. If that
separate file-store update fails, the UI explicitly says the correction was
published but the review queue could not be updated; it can be marked manually.

**Evaluation → Verified corrections** also supports creating facts without an
existing flagged question, search, active/expired/withdrawn views, editing and
re-verification, withdrawal, revision history and evaluation-case export.

Department administrators have **Verified corrections** in their own department
sidebar, using the same editor and their department session. This does not grant
access to pipeline administrators' Evaluation queues. Existing public-user flags
and Evaluation permissions remain unchanged: review/publishing surfaces require
an administrator.

## Scope and storage

- The existing PostgreSQL connection is reused (`DATABASE_URL` or `PG*`). Its
  pgvector extension must be available. If it is unavailable, the UI reports that
  corrections are unavailable; the existing document-based chatbot can continue.
- `verified_corrections` holds the currently approved/withdrawn record and
  revision. `verified_correction_questions` holds question/alias vectors.
- `verified_correction_history` stores immutable revision snapshots, administrator
  identity, event and time. `verified_correction_evals` stores each approved
  question/alias and expected answer/source/validity.
- Pipeline scopes are `chips`, `fg`, `fg2`. Department scopes include the parent
  pipeline and server-resolved ID, e.g. `chips:dept:42`. Every read/write/search
  includes that scope. Neither a browser body nor an account username chooses it.
- Publish/revise commits the record, embeddings, history and cases together.
  Revision checks prevent an administrator from overwriting someone else's edit.
  A failed embedding call leaves the previous published version intact.
- Existing PostgreSQL backup procedures should include these tables. Model
  weights, main Qdrant collections and historical chats are not modified.

## Retrieval and dates

The loaded **BAAI/bge-m3** encoder embeds canonical questions and up to eight
alternatives at publication. PostgreSQL/pgvector compares a new question against
these vectors using exact cosine distance. The highest-scoring variant represents
each correction; up to three records above `CORRECTION_MIN_SCORE` (default 0.84)
are returned. This threshold is a starting value, not a measured guarantee of
cross-language equivalence. Export cases and check matching/unrelated questions
before adjusting it.

Each lookup checks approval, scope, review date and effective dates in the live
database. Withdrawing a record or publishing a revised version affects subsequent
requests without waiting for a process cache or a document reindex. A request
already generating an answer retains the evidence it obtained when it searched.
Past-effective records can support a historical question inside their applicable
period if their verification is still current; they cannot support today's facts.

Normal chat, streaming, batch answers and Thinking mode retrieve correction
evidence with the original documents. Thinking mode also checks the original
question before relying on planner-generated subquestions. Department assistants
search their own corrections alongside their processed files, including when no
ordinary file is ready yet. An unavailable correction lookup falls back to the
existing document search, and appears in admin query-processing details.

The common answer prompt includes today's/yesterday's/tomorrow's date in
**Asia/Kolkata**. Correction applicability resolves English today/tomorrow/
yesterday, Hindi आज/aaj, explicit ISO dates and explicit whole years. A whole-year
question requires a correction applicable across that year. Unsupported or
ambiguous date expressions (such as Hindi कल, slash-form dates or textual month
dates) conservatively skip correction memory and use the existing corpus.
Multi-hop subquestions retain the original question's date applicability.

Corrections are provided as dated evidence, with the official excerpt and URL.
The prompt requires matching subject/position/period and checking for conflicting
newer official evidence. Similarity alone does not establish relevance or truth;
this feature cannot guarantee that every model will use evidence correctly.

## Current information and sources

There are **no automatic officer-directory or holiday feeds** configured. The user
has not supplied those endpoints. Current facts require an administrator to
verify them, choose their effective dates and review them again before expiration.
The clock does not prove a particular day is a holiday.

Source links currently accept official `gov.in`/`nic.in` HTTP(S) URLs without
embedded credentials or custom ports. The source excerpt is supplied and verified
by the administrator; the server does not fetch the URL or claim to have checked
that the page supports the answer. Offline-only sources need an official linked
reference before publication through this editor.

## Evaluation export

**Export evaluation cases** downloads JSON for the latest approved revisions.
Withdrawn/superseded revisions remain in database history but are excluded from
this export. Each case includes its source and validity; `enabled` is false for
expired or future-effective cases. Use enabled cases for current-answer checks,
and add unrelated questions to measure false matches. This feature creates the
dataset; it does not automatically run tests, train a model, or approve feedback.

## Configuration and rollout

`VERIFIED_CORRECTIONS=0` disables memory retrieval and publishing. The default is
enabled when PostgreSQL/pgvector is ready. Reuse the existing signing secrets and
database variables; no additional credentials or Python dependencies are needed.
Internal embedding routes use the existing signed Node-to-Flask service channel.
The main bots' memory lookup is loopback-only and requires the same internal key.

On the app/GPU VM:

```bash
cd ~/CHiPS-RAG
git pull --ff-only origin main
pm2 restart ecosystem.config.js --update-env
```

Then reload the admin page with Ctrl+F5. This restarts the gateway and its Node/
Flask children; it does not invoke the model-server switching scripts. Correction
tables are initialized at startup and retried if initially unavailable.

### Publication failure on Finance or GAD

The initial release (`5b108bb`) registered the internal correction-embedding route
only on the department-hosting bot (normally CHiPS). Finance/GAD publication
therefore received HTTP 404 from Flask and displayed the generic unavailable
message. The correction-embedding blueprint is now registered on every bot;
department file/answer routes remain restricted to the department-hosting bot.
Pull the fix and restart both Node and Flask via the PM2 command above, then retry
publication. The failed request did not save a correction.

If publication still fails, capture the actual Node error and matching Flask
request using:

```bash
bash deploy/report.sh 'for f in core/05_webui/nodejs/server-*.log core/05_webui/flask-*.log; do [ -f "$f" ] || continue; echo "=== $f ==="; tail -n 400 "$f" | grep -i -A 14 -B 3 -E "corrections|correction-embeddings|Traceback"; done'
```

Implementation: `nodejs/verified-corrections.js`, shared `corrections-ui.js`/
`corrections.css`, `scripts/verified_memory.py`, the shared answer prompt and
existing retrieval/department hooks. No seed officer names or holiday claims are
published by the code.

Reference: [pgvector: cosine similarity and exact search](https://github.com/pgvector/pgvector#querying).
