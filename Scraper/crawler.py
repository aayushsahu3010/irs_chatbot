"""
Crawl one source (a department website or a JSON/AJAX API) into the corpus.

Source types (sources.yaml):
  crawl — BFS from seed URLs (+ every URL advertised in the site's sitemaps),
          staying on allow_domains. HTML pages are followed; PDFs/office docs
          are downloaded as leaf documents.
  api   — a paginated JSON endpoint (offset/limit), one text doc per record.

TWO RULES DRIVE THIS MODULE
---------------------------
1. CRAWL EVERYTHING. There are no default limits. `max_pages` and `max_depth`
   both default to 0 = unlimited; the crawl ends when the frontier is empty, not
   when a budget runs out. (The old defaults are exactly why the Finance corpus
   held precisely 2500 rows and the GAD corpus precisely 2000 — the caps, not the
   sites. Documents past the cut simply never existed as far as anyone could
   tell.) Limits still exist as opt-in flags for cheap trial crawls, and when one
   *is* set, everything it stopped is recorded as `deferred`.

2. EVERY URL GETS AN ANSWER. Anything the crawler sees and does not store is
   written to the manifest with an explicit outcome and reason:

     skipped_asset     image/css/js/font/media (reason = the extension)
     skipped_offsite   outside allow_domains (reason = the host)
     skipped_denied    matched a deny pattern (reason = the pattern)
     skipped_robots    robots.txt disallowed it
     skipped_trap      crawler-trap guard (reason = which guard)
     failed            fetch failed (error + machine-readable error_kind)
     deferred          an explicit --max-pages/--max-depth stopped us
     interrupted       Ctrl-C / crash left it in the frontier

   So "why is this PDF not in the corpus?" is always answerable:
   `python inspect_corpus.py why <url-substring>`.

THIS MODULE FETCHES AND STORES; IT DOES NOT PROCESS.
  * PDFs / office docs / archives -> raw bytes only. Nothing here opens them.
    Their text is produced downstream by core/01_preprocessing/ocr_scanned.py. This is deliberate:
    PyMuPDF on broken-font Hindi govt PDFs returned mojibake that used to be
    embedded into the RAG verbatim.
  * HTML -> tag-stripped plain text saved as txt/<domain>/<urlhash>.txt.

Coverage machinery that exists because documents were provably being lost:
  * sitemap seeding (orphan pages nothing links to)
  * ASP.NET GridView pagination replay (pages 2..N are postbacks, not links)
  * ASP.NET filter-dropdown replay (a year/category <select> hides every
    selection but the current one behind the same URL)
  * off-domain DOCUMENTS are fetched (a PDF on another host is still the
    department's document); off-domain HTML is not followed, but is recorded
  * documents bypass deny patterns and depth entirely — a leaf can never trap
    a crawler, so there is no reason to ever drop one
"""

from __future__ import annotations

import json
import time
import re
from collections import Counter, deque
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

import extract as ex
import storage
from fetch import STOP, TRANSIENT_KINDS, Fetcher

UNLIMITED = 0

# query params that create duplicate URLs without changing content
_DROP_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                "fbclid", "gclid", "sessionid", "phpsessid", "jsessionid", "_ga"}

# Genuine crawler traps: infinite calendars, session-killers, and CMS plumbing that
# generates unbounded URL space. Applied ONLY to HTML navigation — never to a
# document link, because a document is a leaf and cannot trap anything.
_DENY_DEFAULT = [r"/logout", r"/login", r"[?&](month|day|date)=", r"/search\?",
                 r"[?&]print=", r"/cdn-cgi/", r"/wp-json/oembed",
                 r"[?&]replytocom=", r"/wp-admin/", r"[?&]share=[^&]*$"]

# Structural trap guards. Needed precisely BECAUSE there is no depth limit any
# more: a self-referencing relative link would otherwise generate URLs forever.
MAX_URL_LEN = 2000
MAX_PATH_SEGMENTS = 40
MAX_SEGMENT_REPEATS = 4
MAX_QUERY_PARAMS = 20

# Safety caps so a malformed pager/filter can never spin forever. Generous: the GAD
# circular archive alone is ~176 pages (2817 rows / 16 per page).
ASPX_MAX_PAGES = 2000        # pages per grid
ASPX_MAX_OPTIONS = 300       # options walked per filter dropdown
ASPX_MAX_POSTBACKS = 5000    # total postbacks spent on any one listing page
API_MAX_PAGES = 100_000      # only to stop a broken has_more from looping forever


def normalize_url(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.lower()
    path = parts.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
         if k.lower() not in _DROP_PARAMS]
    q.sort()
    return urlunsplit((parts.scheme.lower(), host, path, urlencode(q), ""))


def _in_domains(url: str, domains: list) -> bool:
    """Suffix match on the HOSTNAME, so `finance.cg.gov.in` covers `www.…` too.

    The port is stripped unless the configured domain names one explicitly — a
    department site served on :8080 would otherwise match nothing and every one of
    its pages would be filed as off-domain.
    """
    parts = urlsplit(url)
    netloc = (parts.netloc or "").lower()
    try:
        host = (parts.hostname or netloc).lower()
    except ValueError:                       # malformed netloc
        host = netloc
    for d in domains:
        d = (d or "").lower().strip()
        if not d:
            continue
        cand = netloc if ":" in d else host
        if cand == d or cand.endswith("." + d):
            return True
    return False


def _denied(url: str, patterns: list):
    """The deny pattern that matched, or None. Returning WHICH pattern matched is
    the point — it lands in the manifest so a wrongly-excluded URL is diagnosable
    instead of being an unexplained absence."""
    for pat in patterns:
        try:
            if re.search(pat, url, re.I):
                return pat
        except re.error:
            continue
    return None


def _trap_reason(url: str):
    """Structural crawler-trap detection, or None. Replaces max_depth as the thing
    that keeps an unlimited crawl finite — but unlike a depth cap it only fires on
    URLs that are *pathological*, and it says which guard tripped."""
    if len(url) > MAX_URL_LEN:
        return "url_too_long"
    parts = urlsplit(url)
    segs = [s for s in parts.path.split("/") if s]
    if len(segs) > MAX_PATH_SEGMENTS:
        return "path_too_deep"
    if segs:
        # The same segment repeated many times is the signature of a self-referencing
        # relative link (/a/a/a/a/…), which generates URL space forever. Single-char
        # segments count too — those are the most common form of it.
        seg, n = Counter(segs).most_common(1)[0]
        if n > MAX_SEGMENT_REPEATS:
            return f"repeating_path_segment:{seg}"
    if parts.query and len(parse_qsl(parts.query, keep_blank_values=True)) > MAX_QUERY_PARAMS:
        return "too_many_query_params"
    return None


class Stats:
    def __init__(self):
        self.new = 0
        self.changed = 0
        self.unchanged = 0
        self.failed = 0
        self.skipped = 0
        # Discovered-but-not-fetched because an EXPLICIT limit stopped us, or the
        # run was interrupted. Zero on a normal unlimited crawl.
        self.deferred = 0
        self.interrupted = False
        self.deferred_reasons: Counter = Counter()
        self.skipped_reasons: Counter = Counter()
        self.failure_kinds: Counter = Counter()
        self.doc_kinds: Counter = Counter()
        self.failures: list = []        # (url, reason)
        self.unscrapable: list = []     # (url, signal) — fetched, but content is hidden
        self.sitemap_urls = 0
        self.pager_pages = 0
        self.filter_pages = 0
        self.offsite_docs = 0
        self.retried = 0
        self.recovered = 0
        self.bytes = 0

    @property
    def fetched(self):
        return self.new + self.changed + self.unchanged

    @property
    def total_seen(self):
        return self.fetched + self.failed + self.skipped + self.deferred


class _Site:
    """Per-source crawl configuration, resolved once."""

    def __init__(self, src: dict, follow_offsite_docs_default=True):
        self.src = src
        self.domains = [d.lower() for d in (src.get("allow_domains") or [])]
        deny = list(src.get("deny_patterns") or [])
        if src.get("deny_default", True):
            deny = _DENY_DEFAULT + deny
        self.deny = deny
        self.allow_patterns = src.get("allow_patterns") or []
        self.follow_offsite_docs = bool(
            src.get("follow_offsite_documents", follow_offsite_docs_default))
        self.use_sitemaps = bool(src.get("use_sitemaps", True))
        self.walk_pagers = bool(src.get("walk_pagers", True))
        self.walk_filters = bool(src.get("walk_filters", True))
        # Retry mode: fetch exactly the given seeds and follow nothing. (Depth can
        # no longer express this — max_depth 0 now means UNLIMITED.)
        self.no_follow = bool(src.get("no_follow"))
        # How a JSON attachment path becomes a real download URL (see
        # extract.attachment_url). Empty for sites that publish absolute URLs.
        self.json_attachment_url = src.get("json_attachment_url", "") or ""

    def force_allowed(self, url: str) -> bool:
        """An explicit allow_patterns entry beats every deny/trap rule — the escape
        hatch for a site whose real content lives behind a URL shape the defaults
        treat as a trap (e.g. a circular archive keyed by ?date=)."""
        return any(re.search(p, url, re.I) for p in self.allow_patterns)


# ------------------------------------------------------------------ crawl type
def crawl_site(src: dict, fetcher: Fetcher, corpus: storage.Corpus, run_id: str,
               max_pages: int = UNLIMITED, max_depth: int = UNLIMITED,
               refresh: bool = False, resume: bool = False,
               log=None, progress_every: int = 100,
               checkpoint_every: int = 200, retry_passes: int = 1) -> Stats:
    """BFS the whole site. max_pages/max_depth default to UNLIMITED (0)."""
    site = _Site(src)
    stats = Stats()
    sid = src["id"]
    log = log or (lambda _m: None)

    visited: set = set()
    queued: set = set()
    queue: deque = deque()
    # normalized_url -> {url, parent_url, depth, reason}: discovered but not reached
    # because an explicit limit stopped us. Empty on an unlimited crawl.
    deferred: dict = {}
    # URLs whose failure looked transient — retried in a second pass before the run
    # calls them broken, because a one-off timeout is not a coverage gap.
    retryable: dict = {}

    def push(url: str, depth: int, parent: str):
        nurl = normalize_url(url)
        if nurl in visited or nurl in queued:
            return
        queued.add(nurl)
        queue.append((url, depth, parent))

    # ── seeds ────────────────────────────────────────────────────────────────
    last_ckpt = time.time()
    resumed = False
    if resume:
        state = corpus.load_state(sid)
        if state and state.get("queue"):
            visited = set(state.get("visited") or [])
            for url, depth, parent in state["queue"]:
                push(url, depth, parent)
            resumed = True
            log(f"[{sid}] resumed: {len(queue)} queued, {len(visited)} already visited")
    if not resumed:
        for seed in (src.get("seeds") or []):
            push(seed, 0, "")
        if site.use_sitemaps and not site.no_follow:
            sm_urls = _sitemap_seed_urls(fetcher, src.get("seeds") or [], site)
            stats.sitemap_urls = len(sm_urls)
            for u in sm_urls:
                push(u, 1, "sitemap")
            if sm_urls:
                log(f"[{sid}] sitemap: +{len(sm_urls)} URL(s)")

    def gap(url: str, nurl: str, outcome: str, reason: str, depth: int, parent: str,
            **extra):
        """One 'not fetched, and here is why' manifest row."""
        wrote = corpus.record_gap({
            "run_id": run_id, "source_id": sid,
            "department_id": src.get("department_id", ""),
            "url": url, "normalized_url": nurl, "parent_url": parent, "depth": depth,
            "outcome": outcome, "reason": reason, **extra,
        })
        stats.skipped += 1
        stats.skipped_reasons[f"{outcome}:{reason}" if reason else outcome] += 1
        return wrote

    # ── main loop ────────────────────────────────────────────────────────────
    while queue:
        if STOP.is_set():
            stats.interrupted = True
            break
        if max_pages and stats.fetched + stats.failed >= max_pages:
            break

        url, depth, parent = queue.popleft()
        nurl = normalize_url(url)
        queued.discard(nurl)
        if nurl in visited:
            continue
        visited.add(nurl)

        is_doc = ex.is_document_link(nurl)
        forced = site.force_allowed(nurl)

        # 1. presentation assets — never content
        if not forced and ex.is_skippable_asset(nurl):
            gap(url, nurl, "skipped_asset", ex.url_ext(nurl), depth, parent)
            continue

        # 2. structural trap guard (documents are leaves, they cannot trap)
        if not forced and not is_doc:
            trap = _trap_reason(nurl)
            if trap:
                gap(url, nurl, "skipped_trap", trap, depth, parent)
                continue

        # 3. scope. Off-domain DOCUMENTS are still this department's documents and
        #    are fetched; off-domain HTML would crawl the internet, so it is only
        #    recorded (with the host, so an unexpectedly-external doc host shows up
        #    in `inspect_corpus.py gaps` and can be added to allow_domains).
        offsite = not _in_domains(nurl, site.domains)
        offsite_doc = site.follow_offsite_docs and ex.is_strict_document_link(nurl)
        if offsite and not offsite_doc and not forced:
            gap(url, nurl, "skipped_offsite", urlsplit(nurl).netloc.lower(),
                depth, parent)
            continue

        # 4. deny patterns — HTML only, never a document
        if not forced and not is_doc:
            pat = _denied(nurl, site.deny)
            if pat:
                gap(url, nurl, "skipped_denied", pat, depth, parent)
                continue

        base_rec = {
            "run_id": run_id, "source_id": sid,
            "department_id": src.get("department_id", ""),
            "url": url, "normalized_url": nurl, "parent_url": parent, "depth": depth,
        }
        if offsite:
            base_rec["offsite"] = True

        # 5. robots
        if not fetcher.allowed(nurl):
            corpus.record_gap({**base_rec, "outcome": "skipped_robots",
                               "reason": "robots.txt disallow"})
            stats.skipped += 1
            stats.skipped_reasons["skipped_robots"] += 1
            continue

        # One URL must never end a multi-hour crawl. Anything unforeseen here —
        # a transient file-write failure (seen on Windows when a scanner holds the
        # handle), a parser blowing up on malformed markup — is recorded against
        # THAT url and the frontier carries on. The raw bytes are already stored,
        # so a failure here is always re-derivable.
        try:
            prev = corpus.index.get(nurl)
            etag = prev.get("etag", "") if (prev and not refresh) else ""
            lastmod = prev.get("last_modified", "") if (prev and not refresh) else ""

            # The parent page as Referer: govt download handlers commonly 403 a PDF
            # requested "cold", and that 403 used to read as a broken link.
            res = fetcher.get(nurl, etag=etag, last_modified=lastmod, referer=parent or "")

            if res.error:
                kind = res.error_kind or "unknown"
                if kind == "interrupted":
                    stats.interrupted = True
                    visited.discard(nurl)
                    push(url, depth, parent)
                    break
                stats.failed += 1
                stats.failure_kinds[kind] += 1
                stats.failures.append((nurl, f"{res.error} [{kind}]"))
                corpus.record({**base_rec, "outcome": "failed",
                               "http_status": res.status, "error": res.error,
                               "error_kind": kind, "reason": kind,
                               "bytes_seen": res.bytes_seen,
                               "is_document": is_doc})
                if kind in TRANSIENT_KINDS and retry_passes > 0:
                    retryable[nurl] = (url, depth, parent)
                continue

            stats.bytes += res.bytes_seen
            domain = urlsplit(res.final_url or nurl).netloc.lower()
            uhash = storage.url_hash(nurl)

            # 304 -> reuse the stored raw body for link traversal
            if res.not_modified and prev:
                kind = prev.get("doc_kind", "html")
                corpus.record({**base_rec, "outcome": "not_modified", "http_status": 304,
                               "sha256": prev.get("sha256", ""), "doc_kind": kind,
                               "raw_path": prev.get("raw_path", ""),
                               "txt_path": prev.get("txt_path", ""),
                               "etag": etag, "last_modified": lastmod,
                               "title": prev.get("title", ""), "lang": prev.get("lang", "")})
                stats.unchanged += 1
                stats.doc_kinds[kind] += 1
                if kind == "html" and not site.no_follow:
                    body = corpus.read_raw(prev.get("raw_path", "")) or b""
                    if body:
                        _record_rows(corpus, body, res.final_url or nurl)
                        try:
                            for l in ex.extract_links(body, res.final_url or nurl):
                                _enqueue_one(l, depth, nurl, push, max_depth, deferred)
                        except Exception:  # noqa: BLE001 — traversal is best-effort
                            pass
                continue

            body = res.content
            kind = ex.classify(res.content_type, res.final_url or nurl, body, res.disposition)
            sha = storage.sha256(body)
            ext = {"html": "html", "pdf": "pdf", "doc": "bin",
                   "archive": "bin", "json": "json", "other": "bin"}.get(kind, "bin")

            # Strip HTML before the change decision: govt CMS pages embed per-request
            # tokens/timestamps, so raw bytes differ on every fetch — the meaningful
            # change signal for HTML is the TEXT hash. Raw is still saved (latest),
            # and the previous raw is archived only when the content truly changed.
            # Documents have no text here, so they fall back to the raw-bytes sha.
            title, text, txt_path, err = "", "", "", ""
            try:
                if kind == "html":
                    title = ex.html_title(body)
                    text = ex.html_to_text(body)
                elif kind == "json":
                    # An AJAX payload IS content on a shell CMS — store its readable
                    # strings, not the raw escapes and field names.
                    text = ex.json_to_text(body)
                    title = unquote(urlsplit(nurl).path.rsplit("/", 1)[-1])[:120] or "json"
                else:
                    # Documents are stored RAW and never opened here — their text comes
                    # from the OCR pipeline downstream. The title is taken from the
                    # server's declared filename (or the URL) purely for readability.
                    title = (ex.disposition_filename(res.disposition)
                             or unquote(urlsplit(nurl).path.rsplit("/", 1)[-1])[:120]
                             or nurl[-120:])
            except Exception as e:  # noqa: BLE001 — raw is saved; extraction is retryable
                err = f"extract: {type(e).__name__}: {e}"

            # hash a noise-damped fingerprint (visitor counters etc.), not the raw text
            text_sha = (storage.sha256(ex.content_fingerprint(text).encode("utf-8"))
                        if text else sha)

            # Some govt sites serve ALTERNATING page variants (A/B backends — observed
            # live on chips.gov.in), so comparing only against the immediately previous
            # fetch flip-flops "changed" forever. We keep the last few text hashes per
            # URL and call it unchanged if THIS variant was seen before.
            recent = []
            if prev:
                recent = list(prev.get("recent_text_shas") or [])
                for legacy in (prev.get("text_sha256"), prev.get("sha256")):
                    if legacy and legacy not in recent:
                        recent.append(legacy)

            if prev and text_sha in recent:
                outcome = "not_modified"
                stats.unchanged += 1
            elif prev:
                corpus.archive_raw(domain, uhash, ext, prev.get("sha256", "unknown"))
                outcome = "fetched_changed"
                stats.changed += 1
            else:
                outcome = "fetched_new"
                stats.new += 1
            recent_text_shas = (recent + [text_sha])[-8:] if text_sha not in recent else recent[-8:]

            raw_path = corpus.save_raw(domain, uhash, ext, body)
            lang = ex.guess_lang(text)          # "" for documents — we never read them
            if text:
                # The .txt is DERIVED — raw bytes are already stored above, so a
                # failure to write it is not a failed fetch. Record it on the row
                # and keep going; `inspect_corpus.py gaps --reason txt_write` finds
                # them, and re-running regenerates the file from the stored raw.
                try:
                    txt_path = corpus.save_txt(domain, uhash, text)
                except OSError as e:
                    err = (err + "; " if err else "") + f"txt_write: {e}"

            stats.doc_kinds[kind] += 1
            if kind != "html" and offsite:
                stats.offsite_docs += 1

            links, signals, pager_pages, filter_pages = [], [], 0, 0
            pager_error = ""
            if kind == "json" and body:
                # JSON payloads carry the ids and file paths the client-side templates
                # turn into detail pages and PDF links — follow them like any others.
                links = ex.json_links(body, res.final_url or nurl,
                                      site.json_attachment_url)
            if kind == "html" and body:
                links = ex.extract_links(body, res.final_url or nurl)
                _record_rows(corpus, body, res.final_url or nurl)
                signals = ex.dynamic_signals(body, text)
                if "js_rendered" in signals:
                    # Fetched fine, but the content only exists after JS runs. This is
                    # the honest "cannot be scraped by this crawler" case — it must be
                    # loud, not an empty .txt nobody notices.
                    stats.unscrapable.append((nurl, "js_rendered"))
                page_url = res.final_url or nurl
                # ASP.NET listings: pages 2..N and non-current filter selections are
                # postbacks, not links. Walk both, fold their links in. Best-effort by
                # design (page-1 links are already captured), but failures are RECORDED
                # rather than swallowed — an unwalked pager is a coverage gap.
                if site.walk_pagers or site.walk_filters:
                    is_listing = (bool(ex.find_aspx_pagers(body))
                                  or sum(1 for l in links if ex.is_document_link(l)) >= 3)
                    try:
                        extra, pager_pages, filter_pages, pager_errs = _walk_aspx(
                            fetcher, page_url, body, site, is_listing,
                            on_page=lambda b, u=page_url: _record_rows(corpus, b, u))
                        if pager_errs:
                            # A pager that refuses to advance is a coverage gap:
                            # name it instead of leaving "0 pages walked" to infer.
                            pager_error = "; ".join(pager_errs[:3])
                    except Exception as e:  # noqa: BLE001
                        extra, pager_error = [], f"{type(e).__name__}: {e}"
                    if pager_error:
                        corpus.record_gap({**base_rec,
                                           "outcome": "skipped_pagination",
                                           "reason": pager_error})
                        stats.skipped_reasons[f"skipped_pagination:{pager_error[:40]}"] += 1
                    if extra:
                        seen = set(links)
                        links += [l for l in extra if not (l in seen or seen.add(l))]
                stats.pager_pages += pager_pages
                stats.filter_pages += filter_pages

            corpus.record({**base_rec, "outcome": outcome,
                           "http_status": res.status, "content_type": res.content_type,
                           "doc_kind": kind, "sha256": sha, "text_sha256": text_sha,
                           "recent_text_shas": recent_text_shas,
                           "previous_sha256": prev.get("sha256", "") if prev else "",
                           "etag": res.etag, "last_modified": res.last_modified,
                           "raw_path": raw_path, "txt_path": txt_path,
                           "title": title, "lang": lang, "chars": len(text),
                           "bytes": res.bytes_seen, "final_url": res.final_url,
                           "internal_links": sum(1 for l in links if _in_domains(l, site.domains)),
                           "external_links": [l for l in links
                                              if not _in_domains(l, site.domains)][:30],
                           # Coverage audit: document links found here, how many extra
                           # pages/filter selections were walked, hidden-content signals.
                           "doc_links": sum(1 for l in links if ex.is_document_link(l)),
                           "aspx_pager_pages": pager_pages,
                           "aspx_filter_pages": filter_pages,
                           "dynamic_signals": signals,
                           "error": err})

            if kind in ("html", "json") and not site.no_follow:
                for l in links:
                    _enqueue_one(l, depth, nurl, push, max_depth, deferred)
        except Exception as e:  # noqa: BLE001 — per-URL isolation, by design
            import traceback
            stats.failed += 1
            stats.failure_kinds["crawler_error"] += 1
            stats.failures.append((nurl, f"{type(e).__name__}: {e}"))
            corpus.record({**base_rec, "outcome": "failed",
                           "error": f"{type(e).__name__}: {e}",
                           "error_kind": "crawler_error", "reason": "crawler_error",
                           "traceback": traceback.format_exc()[-1500:]})
            continue

        n = stats.fetched + stats.failed
        if progress_every and n % progress_every == 0:
            log(f"[{sid}] {n} fetched  queue={len(queue)}  "
                f"docs={sum(v for k, v in stats.doc_kinds.items() if k != 'html')}  "
                f"failed={stats.failed}  skipped={stats.skipped}")
        # Checkpoint on a page interval AND a time floor: `visited` grows into the
        # tens of thousands on a full crawl, so rewriting it every 200 fast pages
        # would spend more time on JSON than on HTTP.
        if (checkpoint_every and n % checkpoint_every == 0
                and time.time() - last_ckpt > 60):
            corpus.save_state(sid, {"run_id": run_id, "visited": sorted(visited),
                                    "queue": list(queue)})
            last_ckpt = time.time()

    # ── retry pass: a transient failure is not a coverage gap ────────────────
    if retryable and retry_passes > 0 and not STOP.is_set():
        log(f"[{sid}] retrying {len(retryable)} transient failure(s)")
        for nurl, (url, depth, parent) in list(retryable.items()):
            if STOP.is_set():
                break
            stats.retried += 1
            res = fetcher.get(nurl, referer=parent or "")
            if res.error:
                continue
            # Succeeded on retry: store it, and let a later run pick up its links.
            domain = urlsplit(res.final_url or nurl).netloc.lower()
            uhash = storage.url_hash(nurl)
            kind = ex.classify(res.content_type, res.final_url or nurl,
                               res.content, res.disposition)
            e2 = {"html": "html", "pdf": "pdf", "doc": "bin",
                  "archive": "bin", "json": "json", "other": "bin"}.get(kind, "bin")
            text = ex.html_to_text(res.content) if kind == "html" else ""
            raw_path = corpus.save_raw(domain, uhash, e2, res.content)
            txt_path = corpus.save_txt(domain, uhash, text) if text else ""
            corpus.record({
                "run_id": run_id, "source_id": sid,
                "department_id": src.get("department_id", ""),
                "url": url, "normalized_url": nurl, "parent_url": parent,
                "depth": depth, "outcome": "fetched_new", "http_status": res.status,
                "content_type": res.content_type, "doc_kind": kind,
                "sha256": storage.sha256(res.content), "raw_path": raw_path,
                "txt_path": txt_path, "chars": len(text),
                "title": (ex.html_title(res.content) if kind == "html"
                          else unquote(urlsplit(nurl).path.rsplit("/", 1)[-1])[:120]),
                "lang": ex.guess_lang(text), "bytes": res.bytes_seen,
                "final_url": res.final_url, "retry_of": "failed",
            })
            stats.new += 1
            stats.failed = max(0, stats.failed - 1)
            stats.recovered += 1
            stats.doc_kinds[kind] += 1
            stats.failures = [(u, r) for (u, r) in stats.failures if u != nurl]

    # ── record the leftover work instead of silently dropping it ─────────────
    # On an unlimited, uninterrupted crawl this is empty: the frontier drained.
    # Otherwise every URL still queued becomes a `deferred` (or `interrupted`) row —
    # the audit trail of exactly what a re-run would still pick up.
    leftover_reason = ("interrupted" if stats.interrupted
                       else ("max_pages" if max_pages else ""))
    for url, depth, parent in queue:
        deferred.setdefault(normalize_url(url),
                            {"url": url, "parent_url": parent, "depth": depth,
                             "reason": leftover_reason or "max_pages"})

    for nl, d in deferred.items():
        if nl in visited or nl in corpus.index:
            continue
        corpus.record_gap({
            "run_id": run_id, "source_id": sid,
            "department_id": src.get("department_id", ""),
            "url": d["url"], "normalized_url": nl,
            "parent_url": d["parent_url"], "depth": d["depth"],
            "outcome": "interrupted" if d["reason"] == "interrupted" else "deferred",
            "reason": d["reason"], "deferred_reason": d["reason"],
            "limit_max_pages": max_pages, "limit_max_depth": max_depth,
        })
        stats.deferred += 1
        stats.deferred_reasons[d["reason"]] += 1

    # Checkpoint: keep it only if there is unfinished work to resume into.
    if queue or stats.interrupted:
        corpus.save_state(sid, {"run_id": run_id, "visited": sorted(visited),
                                "queue": list(queue)})
    else:
        corpus.clear_state(sid)
    return stats


def harvest_listing_rows(src: dict, fetcher: Fetcher, corpus: storage.Corpus,
                         log=None) -> dict:
    """Re-read only the LISTING pages of an already-crawled source — every HTML page
    that links to a document — with their pagers and filters, and record what each
    row says about its documents (listing_rows.jsonl). No document is downloaded and
    the manifest is not touched, so it is cheap to run after a crawl made before
    rows were recorded (or to refresh them)."""
    site = _Site(src)
    sid = src["id"]
    log = log or (lambda _m: None)
    recs = [r for r in corpus.index.values() if r.get("source_id") == sid]
    parents = {r.get("parent_url") for r in recs
               if r.get("doc_kind") not in ("html", "json") and r.get("parent_url")}
    pages = [r for r in recs if r.get("doc_kind") == "html"
             and (r.get("normalized_url") in parents or (r.get("doc_links") or 0) > 0)]
    stats = {"pages": len(pages), "failed": 0, "postbacks": 0, "rows": 0}
    before = sum(1 for _ in open(corpus.root / "listing_rows.jsonl", encoding="utf-8")) \
        if (corpus.root / "listing_rows.jsonl").exists() else 0
    log(f"[{sid}] listing rows: {len(pages)} listing page(s) to read")
    for i, r in enumerate(pages, 1):
        if STOP.is_set():
            break
        url = r.get("final_url") or r.get("url") or r["normalized_url"]
        res = fetcher.get(url, referer=r.get("parent_url") or "")
        if res.error or not res.content:
            stats["failed"] += 1
            continue
        page_url = res.final_url or url
        _record_rows(corpus, res.content, page_url)
        if site.walk_pagers or site.walk_filters:
            links = ex.extract_links(res.content, page_url)
            is_listing = (bool(ex.find_aspx_pagers(res.content))
                          or sum(1 for l in links if ex.is_document_link(l)) >= 3)
            try:
                _, pp, fp, _errs = _walk_aspx(fetcher, page_url, res.content, site, is_listing,
                                              on_page=lambda b, u=page_url: _record_rows(corpus, b, u))
                stats["postbacks"] += pp + fp
            except Exception as e:  # noqa: BLE001
                log(f"[{sid}] {page_url}: pager walk failed ({type(e).__name__}: {e})")
        if i % 25 == 0:
            log(f"[{sid}] listing rows: {i}/{len(pages)} pages, {stats['postbacks']} postbacks")
    after = sum(1 for _ in open(corpus.root / "listing_rows.jsonl", encoding="utf-8")) \
        if (corpus.root / "listing_rows.jsonl").exists() else 0
    stats["rows"] = after - before
    return stats


def _record_rows(corpus, body: bytes, page_url: str) -> None:
    """Keep what the listing page says about each document link (best-effort: the
    rows are metadata for later, never a reason to fail a page)."""
    try:
        corpus.record_listing_rows(page_url, ex.extract_link_rows(body, page_url))
    except Exception:  # noqa: BLE001
        pass


def _enqueue_one(link: str, depth: int, parent: str, push, max_depth: int,
                 deferred: dict):
    """Depth limits HTML navigation (frontier growth), NOT leaf document downloads.
    A PDF/office doc is terminal — following one never expands the crawl — so it is
    enqueued regardless of depth; onward HTML is enqueued only within max_depth.
    Without this, a listing page that sits AT max_depth silently drops all its
    documents (measured on GAD: 24 circular-listing pages at the depth-3 boundary,
    each losing every PDF one hop deeper).

    With max_depth == UNLIMITED (the default) this never defers anything — the
    branch exists only for opt-in trial crawls, and even then the skipped link is
    remembered as a TODO rather than vanishing.
    """
    if max_depth == UNLIMITED or depth < max_depth or ex.is_document_link(link):
        push(link, depth + 1, parent)
    else:
        deferred.setdefault(normalize_url(link),
                            {"url": link, "parent_url": parent,
                             "depth": depth + 1, "reason": "max_depth"})


# ── sitemaps ─────────────────────────────────────────────────────────────────
def _sitemap_seed_urls(fetcher: Fetcher, seeds: list, site: _Site) -> list:
    """Every in-scope URL advertised by the site's sitemaps (robots.txt Sitemap:
    lines plus the conventional paths), following sitemap indexes.

    Worth the handful of requests: sitemaps routinely list document pages that no
    navigation links to, and those are invisible to a pure link crawl.
    """
    out: list = []
    seen: set = set()
    todo: list = []
    for seed in seeds[:5]:
        for sm in fetcher.sitemaps_for(seed):
            if sm not in seen:
                seen.add(sm)
                todo.append((sm, 0))
    while todo:
        sm, level = todo.pop(0)
        if level > 3 or len(seen) > 300 or STOP.is_set():
            break
        res = fetcher.get(sm)
        if res.error or not res.content:
            continue
        try:
            urls, is_index = ex.parse_sitemap(res.content)
        except Exception:  # noqa: BLE001 — a broken sitemap is not a crawl failure
            continue
        for u in urls:
            if is_index:
                if u not in seen:
                    seen.add(u)
                    todo.append((u, level + 1))
            elif _in_domains(u, site.domains) or ex.is_document_link(u):
                out.append(u)
    uniq, seen_u = [], set()
    for u in out:
        n = normalize_url(u)
        if n not in seen_u:
            seen_u.add(n)
            uniq.append(u)
    return uniq


# ── ASP.NET postback walking ─────────────────────────────────────────────────
# <select> controls that post back but never change which DOCUMENTS a page lists —
# language/font/theme switchers sit in the header of every page on a govt CMS, and
# replaying one on all 2000 pages costs a full extra crawl for nothing.
_SKIP_SELECT_RE = re.compile(r"lang|font|theme|skin|search|captcha", re.I)


def _walk_aspx(fetcher: Fetcher, url: str, first_html: bytes, site: _Site,
               is_listing: bool = True, on_page=None):
    """Harvest links from everything an ASP.NET listing page hides behind postbacks.

    Returns (links, pager_pages_walked, filter_pages_walked).

    Two separate mechanisms, both of which silently cost documents:
      pager   — pages 2..N of a GridView (`__doPostBack('grid','Page$N')`)
      filter  — a year/category/district <select> with AutoPostBack. The grid only
                ever renders the CURRENT selection, and the pager only pages within
                it, so every other selection is invisible to a link crawler even
                after the pager is walked.
    The listing pages themselves are NOT recorded as documents (they are variants of
    the same URL); only their document links are harvested, and those then fetch and
    record normally.
    """
    collected: list = []
    pager_pages = 0
    filter_pages = 0
    budget = [ASPX_MAX_POSTBACKS]
    errors: list = []

    if site.walk_pagers:
        links, walked = _walk_pager(fetcher, url, first_html, budget, errors, on_page)
        collected += links
        pager_pages += walked

    # Filters are replayed only on pages that actually LIST things — a page with a
    # pager, or with document links to lose. Without that gate a header language
    # dropdown triggers a filter walk on every page of the site.
    if site.walk_filters and is_listing:
        state0 = ex.aspx_form_state(first_html)
        selects = ex.find_autopostback_selects(first_html) if state0 else {}
        for name, values in selects.items():
            if _SKIP_SELECT_RE.search(name):
                continue
            current = state0.get(name, "")
            if len(values) > ASPX_MAX_OPTIONS:
                errors.append(f"{name}: {len(values)} filter options, only the first "
                              f"{ASPX_MAX_OPTIONS} walked (ASPX_MAX_OPTIONS) — raise the cap")
            skipped_for_budget = 0
            for value in values[:ASPX_MAX_OPTIONS]:
                if value != current and budget[0] <= 0 and not STOP.is_set():
                    skipped_for_budget += 1
                if value == current or budget[0] <= 0 or STOP.is_set():
                    continue
                budget[0] -= 1
                data = {**state0, name: value,
                        "__EVENTTARGET": name, "__EVENTARGUMENT": ""}
                res = fetcher.post_form(url, data, referer=url)
                if res.error or not res.content:
                    continue
                filter_pages += 1
                collected += ex.extract_links(res.content, url)
                if on_page is not None:
                    on_page(res.content)
                # Each selection has its OWN pager — walking it is the whole point.
                if site.walk_pagers:
                    links, walked = _walk_pager(fetcher, url, res.content, budget, errors, on_page)
                    collected += links
                    pager_pages += walked
            if skipped_for_budget:
                errors.append(f"{name}: {skipped_for_budget} filter option(s) not walked — "
                              f"ASPX_MAX_POSTBACKS={ASPX_MAX_POSTBACKS} spent on this page")

    uniq, seen = [], set()
    for l in collected:
        if l not in seen:
            seen.add(l)
            uniq.append(l)
    return uniq, pager_pages, filter_pages, errors


def _walk_pager(fetcher: Fetcher, url: str, html: bytes, budget: list,
                errors: list = None, on_page=None):
    """Replay one rendered page's GridView pagination; return (links, pages walked).
    From each rendered page, POST for Page$(n+1) — or Page$Next — using THAT page's
    fresh __VIEWSTATE, until no next-page control is offered.

    A postback that FAILS is appended to `errors` rather than swallowed. Observed
    live: gad.cg.gov.in's homepage notice grid returns HTTP 500 for Page$2 — the
    site's own pager is broken — and without this the only symptom was a page
    reporting "pager present, 0 pages walked" with no stated cause.
    """
    collected: list = []
    walked = 0
    errors = errors if errors is not None else []
    for target in ex.find_aspx_pagers(html):
        cur = html
        page = 1
        while page < ASPX_MAX_PAGES and budget[0] > 0 and not STOP.is_set():
            state = ex.aspx_form_state(cur)
            if state is None:
                break
            args = ex.find_aspx_pagers(cur).get(target, set())
            nextarg = next((c for c in (f"Page${page + 1}", "Page$Next") if c in args), None)
            if nextarg is None:
                break
            budget[0] -= 1
            res = fetcher.post_form(url, {**state, "__EVENTTARGET": target,
                                          "__EVENTARGUMENT": nextarg}, referer=url)
            if res.error:
                errors.append(f"{target} {nextarg}: {res.error}")
                break
            if not res.content or res.content == cur:
                break
            cur = res.content
            collected += ex.extract_links(cur, url)
            if on_page is not None:
                on_page(cur)
            walked += 1
            page += 1
        # A safety cap (not the end of the list) stopped us: say so. The caps exist
        # only to stop a pager that never ends; a real list cut short by one is a
        # coverage gap and must be recorded, never silent.
        if not STOP.is_set() and (page >= ASPX_MAX_PAGES or budget[0] <= 0):
            more = ex.find_aspx_pagers(cur).get(target, set())
            if any(c in more for c in (f"Page${page + 1}", "Page$Next")):
                which = (f"ASPX_MAX_PAGES={ASPX_MAX_PAGES}" if page >= ASPX_MAX_PAGES
                         else f"ASPX_MAX_POSTBACKS={ASPX_MAX_POSTBACKS}")
                errors.append(f"{target}: cap reached after page {page} ({which}) — "
                              f"more pages exist; raise the cap in Scraper/crawler.py")
    return collected, walked


# ------------------------------------------------------------------ api type
def crawl_api(src: dict, fetcher: Fetcher, corpus: storage.Corpus, run_id: str,
              max_pages: int = UNLIMITED, refresh: bool = False, log=None,
              **_ignored) -> Stats:
    """Page a JSON endpoint to exhaustion. max_pages defaults to UNLIMITED; the
    API_MAX_PAGES ceiling exists only so a server whose has_more is always true
    cannot loop forever (and it is RECORDED when it trips)."""
    stats = Stats()
    log = log or (lambda _m: None)
    paging = src.get("paging") or {}
    limit = int(paging.get("limit", 50))
    data_key = paging.get("data_key", "data")
    more_key = paging.get("more_key", "has_more")
    fields = src.get("fields") or {}
    base = src["url"]
    domain = urlsplit(base).netloc.lower()
    ceiling = max_pages or API_MAX_PAGES

    offset, page = 0, 0
    while page < ceiling:
        if STOP.is_set():
            stats.interrupted = True
            break
        page += 1
        page_url = f"{base}?offset={offset}&limit={limit}"
        res = fetcher.get(page_url)
        if res.error:
            stats.failed += 1
            stats.failure_kinds[res.error_kind or "unknown"] += 1
            stats.failures.append((page_url, f"{res.error} [{res.error_kind}]"))
            corpus.record({"run_id": run_id, "source_id": src["id"],
                           "department_id": src.get("department_id", ""),
                           "url": page_url, "normalized_url": normalize_url(page_url),
                           "outcome": "failed", "http_status": res.status,
                           "error": res.error, "error_kind": res.error_kind,
                           "reason": res.error_kind, "doc_kind": "api_page"})
            break
        try:
            payload = json.loads(res.content.decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            stats.failed += 1
            stats.failure_kinds["bad_json"] += 1
            stats.failures.append((page_url, f"bad json: {e}"))
            corpus.record({"run_id": run_id, "source_id": src["id"],
                           "department_id": src.get("department_id", ""),
                           "url": page_url, "normalized_url": normalize_url(page_url),
                           "outcome": "failed", "error": f"bad json: {e}",
                           "error_kind": "bad_json", "reason": "bad_json",
                           "doc_kind": "api_page"})
            break

        # keep the raw page payload too (no-regret)
        corpus.save_raw(domain, storage.url_hash(normalize_url(page_url)), "json",
                        res.content)

        rows = payload.get(data_key, []) if isinstance(payload, dict) else payload
        for row in rows:
            slug = str(row.get(fields.get("slug", "slug"), row.get("id", "")))
            doc_url = (src.get("doc_url_template") or page_url).format(slug=slug)
            nurl = normalize_url(doc_url)
            title = str(row.get(fields.get("title", "title"), "")).strip()
            parts = [title]
            for key in ("body", "body_hi", "title_hi"):
                fld = fields.get(key)
                if fld and row.get(fld):
                    val = BeautifulSoup(str(row[fld]), "html.parser").get_text(" ")
                    if val.strip() and val.strip() not in parts:
                        parts.append(val.strip())
            text = ex.normalise_text("\n\n".join(p for p in parts if p))
            if not text:
                corpus.record_gap({"run_id": run_id, "source_id": src["id"],
                                   "department_id": src.get("department_id", ""),
                                   "url": doc_url, "normalized_url": nurl,
                                   "parent_url": page_url, "outcome": "skipped_empty",
                                   "reason": "api record has no text fields"})
                stats.skipped += 1
                stats.skipped_reasons["skipped_empty"] += 1
                continue
            sha = storage.sha256(text.encode("utf-8"))
            prev = corpus.index.get(nurl)
            if prev and prev.get("sha256") == sha and not refresh:
                stats.unchanged += 1
                outcome = "not_modified"
            elif prev:
                stats.changed += 1
                outcome = "fetched_changed"
            else:
                stats.new += 1
                outcome = "fetched_new"
            uhash = storage.url_hash(nurl)
            txt_path = corpus.save_txt(domain, uhash, text)
            stats.doc_kinds["api_record"] += 1
            corpus.record({"run_id": run_id, "source_id": src["id"],
                           "department_id": src.get("department_id", ""),
                           "url": doc_url, "normalized_url": nurl, "parent_url": page_url,
                           "outcome": outcome, "http_status": res.status,
                           "doc_kind": "api_record", "sha256": sha,
                           "previous_sha256": prev.get("sha256", "") if prev else "",
                           "txt_path": txt_path, "title": title,
                           "lang": ex.guess_lang(text), "chars": len(text)})

        has_more = payload.get(more_key) if isinstance(payload, dict) else bool(rows)
        if not rows or not has_more:
            break
        offset += limit
        if page % 20 == 0:
            log(f"[{src['id']}] api page {page}, {stats.fetched} record(s)")

    if page >= ceiling:
        corpus.record_gap({"run_id": run_id, "source_id": src["id"],
                           "department_id": src.get("department_id", ""),
                           "url": base, "normalized_url": normalize_url(base),
                           "outcome": "deferred", "reason": "api_page_ceiling",
                           "deferred_reason": "api_page_ceiling",
                           "limit_max_pages": ceiling})
        stats.deferred += 1
        stats.deferred_reasons["api_page_ceiling"] += 1
    return stats
