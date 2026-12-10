# CG govt corpus scraper

Crawls CG government (+ selected central govt) websites into a **raw corpus with
full provenance**, an **append-only manifest** (audit log of every URL), and
**per-run reports** so you always know what succeeded and what failed.

**Two rules:**

1. **It crawls the whole site.** There are no page or depth budgets by default —
   a crawl ends when the frontier is empty. (`--max-pages` / `--max-depth` still
   exist as opt-in flags for cheap trial crawls.)
2. **Nothing is dropped silently.** Every URL the crawler sees gets a manifest
   row: fetched, or *not fetched with an explicit reason*. "Why isn't this PDF in
   the corpus?" always has an answer — `python inspect_corpus.py why <url>`.

Why rule 1 exists: the Finance corpus held exactly **2500** rows and GAD exactly
**2000**, because those were their `max_pages` values. The crawls stopped
mid-frontier and nothing recorded what got cut, so missing documents looked like
they had never existed. Rule 2 exists so that can't recur for *any* reason —
scope, robots, a deny pattern, a WAF, or a JS-only page.

**This scraper fetches and stores; it does not process.** PDFs are saved as raw
bytes and never opened here — their text is produced downstream by
`core/01_preprocessing/ocr_scanned.py` (OCR, or a verified-clean embedded text layer). The only
transformation is HTML → tag-stripped `.txt`, one file per page.

Why: PyMuPDF on broken-font Hindi govt PDFs returns mojibake (45 of 207 GAD
extractions were junk), and the scraper is the wrong place to be deciding what a
document says.

Designed for a **terminal-only VM** (State Data Center): no browser, no GUI —
plain HTTP + static extraction + backing JSON APIs. Runs on Python 3.10+.

## Deployment (Rocky Linux box, 24c/64GB, 2T at /data)

```bash
# 1. copy this folder to the box
mkdir -p ~/project/scrape && cd ~/project/scrape     # (files go here)

# 2. install deps (httpx + pyyaml + beautifulsoup4 — no PDF/ML libraries)
uv sync

# 3. point the corpus at the 2T mount (or pass --corpus each time)
mkdir -p /data/scrapped_data/logs
export CG_CORPUS=/data/scrapped_data
echo 'export CG_CORPUS=/data/scrapped_data' >> ~/.bashrc

# 4. run inside tmux so a dropped PuTTY session doesn't kill the crawl
tmux new -s scrape
uv run python run.py --all 2>&1 | tee -a /data/scrapped_data/logs/run_$(date +%F_%H%M).log
# detach: Ctrl-b d   |   reattach later: tmux attach -t scrape

# 5. watch progress from a second tmux window (Ctrl-b c)
uv run python run.py --status
tail -f /data/scrapped_data/logs/run_*.log
```

Sources crawl **in parallel** (`--workers`, default 4; politeness stays per-host —
each source is its own host with its own delay). With ~20 sources on this box
`--workers 8` is safe; the bottleneck is the polite delay, not CPU/RAM.

Notes for this box:
* Disk: raw + txt + archive for the three sites will be a few GB — 2T is ample.
* If `/data` is root-owned: `sudo chown $USER /data/scrapped_data` first.
* The corpus dir is created automatically; everything (raw/txt/manifest/reports)
  lives under `$CG_CORPUS`, so backing up that one dir backs up everything.

## Commands

```bash
python run.py --list                      # show configured sources (+ verified state)
python run.py --verify                    # probe EVERY source's URL (reachable? status?)
python run.py --verify --source <id>      # probe just one
python run.py --source finance_cg         # crawl ONE site, ENTIRELY (no limits)
python run.py --all                       # crawl every enabled source, entirely
python run.py --source <id> --max-pages 3 # opt-in cheap trial crawl
python run.py --all --refresh             # ignore caches, refetch everything
python run.py --resume                    # continue an interrupted crawl
python run.py --retry-failed              # re-fetch ONLY what failed (follows nothing)
python run.py --retry-gaps                # re-fetch EVERYTHING not stored yet
python run.py --status                    # cumulative corpus view per department
```

A full crawl of a department site runs for hours. Run it under `tmux`. **Ctrl-C is
clean**: in-flight fetches abandon, whatever is still queued is written to the
manifest as `interrupted` rows, the frontier checkpoint is saved, and the report is
still written — then `python run.py --resume` picks up exactly where it stopped.

Other flags worth knowing: `--delay` (per-host politeness, default 1.5s),
`--workers` (sources in parallel), `--attempts` (HTTP tries per URL, default 4),
`--timeout`, `--ignore-robots`, `--no-sitemaps`, `--no-pagination`, `--fresh`
(discard a checkpoint), `--keep-chrome`.

## "Why isn't this document in the corpus?"

**Every URL is recorded** — fetched or not — in `corpus/manifest.jsonl`
(append-only, never rewritten). A URL that is not in the corpus carries an
`outcome` and a `reason`:

| outcome | meaning | fix |
|---|---|---|
| `skipped_asset` | image/css/js/font/media (reason = the extension) | nothing — it isn't content |
| `skipped_offsite` | outside `allow_domains` (reason = **the host**) | add the host to `allow_domains` if it holds department content |
| `skipped_denied` | matched a deny pattern (reason = **the pattern**) | add an `allow_patterns` entry, or `deny_default: false` |
| `skipped_robots` | robots.txt disallows it | `--ignore-robots` (a policy call) |
| `skipped_trap` | crawler-trap guard (reason = which guard) | `allow_patterns` if it's genuinely content |
| `failed` | the fetch failed (`error_kind`: `not_found`, `blocked`, `tls`, `timeout`, `connection`, `dns`, `too_large`, `http_5xx`, `redirect_loop`…) | `--retry-failed` |
| `deferred` | an **opt-in** `--max-pages`/`--max-depth` stopped the crawl | re-run without limits, or `--retry-gaps` |
| `interrupted` | Ctrl-C/crash left it queued | `--resume` |

`inspect_corpus.py` reads all of it so you don't have to write `jq`. Read-only:

```bash
python inspect_corpus.py why <url-part>   # ← THE one to reach for. Is it in the
                                          #   corpus? If not, why, and how to fix it.
python inspect_corpus.py gaps             # every URL seen but NOT stored, by reason
python inspect_corpus.py gaps --reason offsite --limit 40
python inspect_corpus.py summary          # per-source new/changed/failed/skipped/left
python inspect_corpus.py failures         # every STILL-failing URL, grouped by cause
python inspect_corpus.py todo             # deferred/interrupted — outstanding work
python inspect_corpus.py coverage         # JS-only pages, unwalked pagers, hidden content
python inspect_corpus.py docs             # documents stored, largest first
python inspect_corpus.py url budget       # full history of URLs matching a substring
python inspect_corpus.py hosts            # per-host ok/failed
python inspect_corpus.py kinds            # doc kinds + how many PDFs await OCR
python inspect_corpus.py runs             # every run and its totals
python inspect_corpus.py retry-list       # bare list of failing URLs (--gaps for all)
python inspect_corpus.py doc <urlhash>    # full manifest record for one document
```

`failures` reports a URL only if its **most recent** attempt failed — one that failed
once and later succeeded is not noise you have to re-triage. Each entry shows the
error, the HTTP status, and the **page it was linked from** (`found on:`). Then fix
the cause and re-run just those:

```bash
python run.py --retry-failed --source gad
```

If `why` says *"the crawler never saw this URL"*, nothing on the site links to it
**and** it isn't in the sitemap — that is a link-discovery gap, not a scope one, and
worth reporting.

Per-run artefacts: `corpus/reports/run_<ts>.md` (counts, failures by cause,
JS-only pages, skips by rule, leftover work) and `run_<ts>.json` (the same, machine
readable).

## Coverage machinery (why documents used to go missing)

Each of these exists because it was provably losing documents. All are on by
default.

| mechanism | the failure it fixes |
|---|---|
| **No page/depth budget** | a cap cut the crawl mid-frontier, unrecorded |
| **Sitemap seeding** | pages nothing links to (`robots.txt` `Sitemap:` + `/sitemap.xml`) |
| **Rich link discovery** | PDFs reachable only via `<iframe>`, `<embed>`, `<object>`, `data-href`, `onclick="window.open(…)"`, `<meta refresh>`, or a quoted path inside inline `<script>` |
| **GridView pagination replay** | pages 2..N of an ASP.NET listing are `__doPostBack` calls, not links — a plain crawler sees only page 1 (GAD returned ~219 of 2817 circulars) |
| **Filter-dropdown replay** | a year/category `<select>` with AutoPostBack: the grid renders only the *current* selection, and its pager only pages within it, so every other year is invisible even after the pager is walked |
| **Off-domain documents** | a department PDF hosted on another host is still its document. Off-domain *HTML* is never followed, only recorded, and the offsite test requires a real document extension so an unrelated vendor link isn't dragged in |
| **Documents bypass deny/depth/traps** | a leaf can't trap a crawler, so there is never a reason to drop one |
| **Magic-byte classification** | `/Download.aspx?id=99` serving a PDF as `text/html` used to be tag-stripped into garbage and indexed as a web page |
| **Browser-UA escalation** | WAFs on several `.gov.in` hosts 403 by User-Agent alone; a 401/403/406 is retried once with a desktop UA (remembered per host) |
| **Referer header** | govt download handlers 403 a PDF requested without its listing page as Referer |
| **Archives are documents** | `.zip`/`.rar`/`.7z` are how CG ships budget books and gazette bundles — they used to be skipped as assets |
| **End-of-run retry pass** | a one-off timeout is not a coverage gap |
| **Declared-charset decoding** | cp1252/ISO-8859-1 pages were being shredded by forced UTF-8 |

Verify all of it: `python ../tests/test_scraper_coverage.py` spins up a fake
govt site reproducing every one of these failure modes and asserts both that each
document lands in the corpus and that each skip has a reason.

## Scope: three sites, one corpus per pipeline

`sources.yaml` is scoped to the three department sites in production:

| source id | site | pipeline |
|---|---|---|
| `chips` | https://www.chips.gov.in/en | chips |
| `finance_cg` | https://finance.cg.gov.in/ | fg |
| `gad` | https://gad.cg.gov.in/ | fg2 |

**Crawl each into its OWN corpus.** `core/scrape_import.py` imports *everything* in a
corpus into whatever `$PIPELINE` is set to — it does **not** filter by
`department_id`. Sharing one corpus would put CHiPS and Finance pages inside GAD:

```bash
cd Scraper
CG_CORPUS=~/CHiPS-RAG/data/scrapped_data/chips python run.py --source chips
CG_CORPUS=~/CHiPS-RAG/data/scrapped_data/fg    python run.py --source finance_cg
CG_CORPUS=~/CHiPS-RAG/data/scrapped_data/fg2   python run.py --source gad
```

The earlier 49-department registry is recoverable: `git show 1e8fe43:Scraper/sources.yaml`.

## First-run workflow (originally written for the 49-dept registry)

`sources.yaml` is populated from `../data/cgsites.md` — the CIC, CG SIC, RTI
gateways, and all 49 department sites (deduped by domain). All but 4 are marked
`UNVERIFIED` because those URLs came from a compiled report and some may be stale
or block/redirect. So on the VM:

```bash
python run.py --verify | tee verify.txt        # 1) which URLs actually work?
#   FAIL  -> wrong URL / blocked / JS-only; fix or disable in sources.yaml
#   tiny body (e.g. 612B) -> redirect/JS landing page; find real path or backing API
python run.py --source <id> --max-pages 3      # 2) trial-crawl a couple that looked OK
python run.py --all --workers 8 \
  2>&1 | tee -a /data/scrapped_data/logs/run_$(date +%F_%H%M).log   # 3) full crawl
python run.py --status                          # 4) inventory per department
```

Then produce PDF text and register everything (see ../INGESTION.md):
```bash
PIPELINE=fg2 uv run python core/01_preprocessing/ocr_scanned.py --corpus <corpus> --gate-report  # preview
PIPELINE=fg2 uv run python core/01_preprocessing/ocr_scanned.py --corpus <corpus>                # do it
```

## What gets stored (the no-regret design)

```
corpus/
  raw/<domain>/<urlhash>.<ext>    ORIGINAL bytes of every page/PDF/API payload.
                                  Kept forever -> extraction/chunking can be
                                  redone later with better tools, WITHOUT re-crawling.
  txt/<domain>/<urlhash>.txt      HTML pages only, tag-stripped to plain text.
                                  No front-matter — provenance lives in the manifest.
                                  PDFs have NO file here until the OCR stage runs.
  archive/<domain>/<urlhash>.<oldsha8>.<ext>   previous version when a page changed
  manifest.jsonl                  append-only log, one JSON record per URL —
                                  FETCHED *and* NOT-FETCHED:
                                  url, final_url, parent_url, depth, department,
                                  HTTP status/etag/last-modified, sha256,
                                  previous_sha256, raw/txt paths, title, lang, chars,
                                  external links seen, doc_links, dynamic_signals,
                                  aspx_pager_pages, aspx_filter_pages, offsite,
                                  outcome, reason, error, error_kind, run_id, fetched_at
  state/<source_id>.json          crawl checkpoint (frontier + visited) for --resume
  reports/run_<ts>.md / .json     per-run report: counts, failures by cause,
                                  JS-only pages, skips by rule, leftover work
```

Not-fetched rows are de-duplicated by `(url, outcome, reason)`, so re-running an
unchanged site does not append thousands of identical skip rows.

**Provenance:** `manifest.jsonl` is the authority — it carries `url` + `fetched_at`
(+ sha) for every fetch, so any answer produced by the RAG can be traced to where
and when it was scraped. The stored `.txt` deliberately holds text only.

**Updates later:** re-running is incremental by design — conditional GET
(ETag/If-Modified-Since), sha256 change detection, previous versions archived,
manifest history never rewritten. `--refresh` forces a full refetch.

## Visibility

* Console prints a progress line every 100 pages (`fetched / queue / docs /
  failed / skipped`) and a per-source summary at the end, including failure causes
  and a warning count for pages that need JavaScript.
* `corpus/reports/run_<ts>.md` (+ `.json`) — the run's table, failures grouped by
  cause, pages that fetched but can't be scraped, skips by rule, leftover work.
* `python run.py --status` — cumulative per-department corpus inventory.
* `corpus/manifest.jsonl` — grep-able ground truth of every URL ever *seen*.

## Adding a NEW site later (and running only that one)

1. Add a block to `sources.yaml` (copy an existing one); set `department_id` from
   `../data/departments2.json`.
2. `python run.py --verify --source <id>` then `python run.py --source <id>` —
   only that source runs; everything already in the corpus is untouched.
3. Run `core/01_preprocessing/ocr_scanned.py` then `core/scrape_import.py` for that corpus — both
   are idempotent, so already-ingested docs are skipped.
4. If a site shows "Loading…"/near-empty (JS-rendered), find its backing AJAX/JSON
   endpoint (DevTools → Network → Fetch/XHR) and add it as a `type: api` source —
   see `chips_projects_api`. API sources are faster and survive HTML redesigns.
5. `data.gov.in`: don't crawl it — register for its free API key and add API sources.

Shared-domain departments (tribal 25/41/42, agriportal agri+AH+fisheries+horti,
comtax GST+registration, industries commerce+rural, pwd PWD+enterprises) are one
source each, tagged with the primary `department_id`. If the classification pilot
shows a sub-portal needs its own tag, split it into a path-scoped source.

## Hard-won gotchas (do not "fix" these)

* fetch.py uses a **permissive TLS context** (no verify + legacy renegotiation +
  SECLEVEL=0 + TLSv1) and falls back **https→http** on transport failures — the
  2026-07-05 run showed higher_education (UNSAFE_LEGACY_RENEGOTIATION), cgdme.in
  and enviscecb.org (handshake timeouts) all need this. Broken chains everywhere
  (finance.cg.gov.in).
* **Document downloads stream with a 2GB cap** (HTML stays 100MB): annual reports,
  SORs and the 386MB Economic Survey are exactly the RTI-valuable documents a flat
  30MB cap was rejecting. A body that still exceeds the cap fails as
  `error_kind: too_large` — visible, not silent.
* **`max_pages`/`max_depth` default to 0 = UNLIMITED.** Do not "restore sensible
  defaults" here: those defaults are what truncated the Finance and GAD corpora,
  and the truncation was invisible. What keeps an unlimited crawl finite instead is
  the structural trap guard in `crawler._trap_reason()` (URL length, path depth,
  repeated path segments, query-param explosion) — which, unlike a page budget,
  only fires on pathological URLs and *says which guard tripped*.
* Run from an **Indian IP** — cg.gov.in refuses foreign/datacenter IPs.
* **The scraper never opens a PDF.** Embedded text layers in CG govt Hindi PDFs
  are frequently broken-font mojibake, and "how much text is in it" cannot tell
  good text from junk. `core/01_preprocessing/ocr_scanned.py` owns that decision (and MuPDF's zlib
  warnings on damaged PDFs are silenced there).
* **Change detection hashes a noise-damped text fingerprint, not raw bytes.**
  Observed live on chips.gov.in: a visitor counter increments every request, and
  the server can return alternating page variants — raw-byte hashing marked every
  page "changed" on every run. `extract.content_fingerprint()` drops counter-style
  lines, and the manifest keeps the last 8 fingerprints per URL so a previously
  seen variant counts as unchanged. Full text is still stored; only the change
  signal is damped. HTML only — PDFs key change detection off their raw bytes,
  since nothing here reads them.
* robots.txt respected by default; missing/broken robots = allow-all (govt sites).
* JS-rendered pages need their backing API (preferred) or a browser tool
  (crawl4ai — needs lxml wheels, so Python ≤3.12 and a heavier install; last resort).

## Downstream

The corpus is consumed by the RAG ingest, not by this folder:

1. `core/01_preprocessing/ocr_scanned.py` — produces `stage2/<urlhash>/structured.md` for every PDF
   (OCR, or a verified-clean text layer).
2. `core/scrape_import.py` — registers every doc with its `source_url` into the
   pipeline's `documents.json` for human verification.
3. Verifying a doc in the UI is what chunks and embeds it (bge-m3 → Qdrant).

See `../INGESTION.md` for the full contract, or run `bash ../deploy/ingest-all.sh all`.
