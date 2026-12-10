"""
CLI entry point.

    python run.py --all                     # crawl every enabled source, ENTIRELY
    python run.py --source finance_cg       # one source, entirely
    python run.py --source chips --refresh  # ignore etags, re-fetch everything
    python run.py --all --max-pages 50      # opt-in cheap trial crawl
    python run.py --resume                  # continue an interrupted crawl
    python run.py --retry-failed            # re-fetch only what failed
    python run.py --retry-gaps              # re-fetch everything not yet fetched
    python run.py --listing-rows --all      # re-read listing pages only (rows -> listing_rows.jsonl)
    python run.py --status                  # cumulative corpus view
    python run.py --list                    # show configured sources

THERE ARE NO CRAWL LIMITS BY DEFAULT. `--max-pages` and `--max-depth` are opt-in
(0 = unlimited, which is the default): a run ends when the frontier is empty. A
full crawl of a department site takes hours — run it under tmux, and if it dies,
`--resume` picks the frontier back up from the on-disk checkpoint.

Ctrl-C is clean: in-flight fetches abandon, whatever is still queued is written to
the manifest as `interrupted` rows, the checkpoint is saved, and the report is
still written. Nothing is lost and nothing is silently dropped.

Each run appends to corpus/manifest.jsonl and writes corpus/reports/run_<ts>.md
(plus .json). Re-runs are incremental: unchanged pages are 304/not-modified and
cost almost nothing; changed pages archive their previous raw version.
"""

from __future__ import annotations

import argparse
import io
import json
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

# Windows console safety; harmless on Linux
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import yaml

import crawler
import fetch as fetch_mod
import report as report_mod
import storage
from fetch import Fetcher

_print_lock = threading.Lock()

# Outcomes that mean "this URL is not in the corpus". `--retry-gaps` re-attempts
# all of them; `--retry-failed` only the first.
FAILED_OUTCOMES = {"failed"}
GAP_OUTCOMES = {"failed", "deferred", "interrupted", "skipped_pagination"}


def say(msg: str):
    with _print_lock:
        print(msg, flush=True)


def load_sources(path: str = "sources.yaml"):
    with open(path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return cfg.get("defaults", {}), cfg.get("sources", [])


def urls_by_source(corpus, outcomes: set):
    """URLs whose MOST RECENT manifest record has one of `outcomes`, by source id.

    The manifest is append-only, so a URL that failed once and succeeded later must
    NOT be retried — hence 'most recent record wins' rather than 'any failure'.
    """
    mpath = corpus.root / "manifest.jsonl"
    if not mpath.exists():
        return {}
    latest: dict = {}
    with open(mpath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = rec.get("normalized_url") or rec.get("url")
            if key:
                latest[key] = rec

    out: dict = {}
    for url, rec in latest.items():
        if rec.get("outcome") in outcomes:
            out.setdefault(rec.get("source_id") or "", []).append(url)
    return out


def main():
    ap = argparse.ArgumentParser(
        description="CG govt corpus scraper — crawls each site in full",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="crawl all enabled sources")
    ap.add_argument("--source", action="append", help="source id (repeatable)")
    ap.add_argument("--corpus", default=None, help="corpus dir (default ./corpus)")
    ap.add_argument("--max-pages", type=int, default=None,
                    help="OPT-IN page budget for a trial crawl. Default 0 = unlimited. "
                         "Whatever a budget stops is recorded as 'deferred'.")
    ap.add_argument("--max-depth", type=int, default=None,
                    help="OPT-IN link-depth limit. Default 0 = unlimited. Documents "
                         "are always followed regardless of depth.")
    ap.add_argument("--delay", type=float, default=None, help="seconds between hits per host")
    ap.add_argument("--timeout", type=float, default=None, help="per-request timeout seconds")
    ap.add_argument("--attempts", type=int, default=None,
                    help="HTTP attempts per URL before it counts as failed (default 4)")
    ap.add_argument("--retry-passes", type=int, default=1,
                    help="extra passes over transiently-failed URLs at the end of a "
                         "crawl (default 1; 0 disables)")
    ap.add_argument("--refresh", action="store_true", help="ignore etags/sha, refetch")
    ap.add_argument("--ignore-robots", action="store_true",
                    help="fetch URLs robots.txt disallows (they are otherwise recorded "
                         "as skipped_robots, never silently dropped)")
    ap.add_argument("--no-sitemaps", action="store_true",
                    help="skip sitemap seeding (on by default — it finds orphan pages)")
    ap.add_argument("--no-pagination", action="store_true",
                    help="skip ASP.NET pager/filter replay (on by default — without it "
                         "a GridView listing yields only page 1 of one filter value)")
    ap.add_argument("--keep-chrome", action="store_true",
                    help="keep <header>/<footer>/<nav> text in the extracted .txt. Off by "
                         "default because a govt CMS repeats the same nav block on every "
                         "page, which then dominates retrieval.")
    ap.add_argument("--workers", type=int, default=4,
                    help="sources crawled in parallel (each source = one host, "
                         "politeness stays per-host; default 4)")
    ap.add_argument("--resume", action="store_true",
                    help="continue from the on-disk frontier checkpoint instead of "
                         "restarting (use after a crash / Ctrl-C)")
    ap.add_argument("--fresh", action="store_true",
                    help="discard any checkpoint and start the crawl from the seeds")
    ap.add_argument("--listing-rows", action="store_true",
                    help="re-read only the listing pages (with their pagers/filters) of "
                         "already-crawled sources and record each document's row — "
                         "subject, order no., date, category — in listing_rows.jsonl; "
                         "downloads no documents")
    ap.add_argument("--status", action="store_true", help="print cumulative corpus status")
    ap.add_argument("--list", action="store_true", help="list configured sources")
    ap.add_argument("--verify", action="store_true",
                    help="probe each source's first seed (reachable? status?) WITHOUT "
                         "crawling — use this on the VM before a full run to weed out "
                         "stale URLs")
    ap.add_argument("--retry-failed", action="store_true",
                    help="re-fetch ONLY the URLs whose last attempt failed (read from "
                         "the manifest), without re-crawling the whole site. Inspect "
                         "them first with: python inspect_corpus.py failures")
    ap.add_argument("--retry-gaps", action="store_true",
                    help="re-fetch EVERYTHING the manifest says is not in the corpus: "
                         "failed + deferred + interrupted. Inspect first with: "
                         "python inspect_corpus.py gaps")
    args = ap.parse_args()

    defaults, sources = load_sources()
    corpus = storage.Corpus(args.corpus)

    # Module-level switch read by extract.html_to_text (set before any crawl starts).
    import extract as _ex
    _ex.KEEP_CHROME = args.keep_chrome

    if args.list:
        for s in sources:
            flag = "enabled " if s.get("enabled", True) else "DISABLED"
            ver = "verified" if s.get("verified") else "UNVERIFIED"
            print(f"  [{flag}] [{ver:10s}] {s['id']:26s} type={s.get('type','crawl'):5s} "
                  f"dept={s.get('department_id','-')}")
        return

    if args.status:
        print(report_mod.corpus_status(corpus))
        return

    if args.verify:
        wanted = set(args.source or [])
        targets = [s for s in sources if (not wanted) or s["id"] in wanted]

        def probe(src):
            seed = src.get("url") or (src.get("seeds") or [None])[0]
            if not seed:
                return src["id"], "NO-SEED", ""
            f = Fetcher(delay=0.0, respect_robots=not args.ignore_robots, timeout=25.0)
            try:
                res = f.get(seed)
                if res.error:
                    return src["id"], f"FAIL({res.status})", f"{res.error_kind}: {res.error[:50]}"
                return (src["id"], f"OK {res.status}",
                        f"{res.content_type or '?'} {len(res.content)}B -> {res.final_url[:60]}")
            finally:
                f.close()

        rows = {}
        with ThreadPoolExecutor(max_workers=min(args.workers * 2, len(targets) or 1)) as pool:
            for sid, status, info in pool.map(probe, targets):
                rows[sid] = (status, info)
        ok = sum(1 for s, _ in rows.values() if s.startswith("OK"))
        print(f"verify: {ok}/{len(rows)} reachable\n")
        for src in targets:
            status, info = rows[src["id"]]
            print(f"  {status:12s} {src['id']:20s} {info}")
        print("\nEnable the OK ones in sources.yaml; investigate FAILs "
              "(wrong URL / needs Indian IP / JS-only / blocked).")
        return

    wanted = set(args.source or [])
    retry_mode = args.retry_failed or args.retry_gaps
    # A retry flag on its own implies "every enabled source" (you're fixing up a
    # previous run, not choosing what to crawl).
    take_all = args.all or (retry_mode and not wanted) or (args.resume and not wanted)
    to_run = [s for s in sources
              if (take_all and s.get("enabled", True)) or s["id"] in wanted]
    if not to_run:
        ap.error("nothing to run — use --all, --source <id>, or --list")

    if args.listing_rows:
        delay = args.delay if args.delay is not None else float(defaults.get("delay_seconds", 1.5))
        timeout = args.timeout or float(defaults.get("timeout_seconds", 60))

        def rows_one(src):
            f = Fetcher(delay=delay, respect_robots=not args.ignore_robots, timeout=timeout,
                        attempts=args.attempts or int(defaults.get("attempts", 4)))
            try:
                return src["id"], crawler.harvest_listing_rows(src, f, corpus, log=say)
            finally:
                f.close()

        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(to_run)))) as pool:
            for sid, st in pool.map(rows_one, [s for s in to_run if s.get("type", "crawl") != "api"]):
                say(f"[rows] {sid:26s} pages={st['pages']} failed={st['failed']} "
                    f"postbacks={st['postbacks']} new rows={st['rows']}")
        return

    # ── Retry mode: replace each source's seeds with just the outstanding URLs.
    # no_follow means "fetch exactly these, follow nothing", so a retry is cheap and
    # never re-walks the whole site.
    if retry_mode:
        outcomes = GAP_OUTCOMES if args.retry_gaps else FAILED_OUTCOMES
        pending = urls_by_source(corpus, outcomes)
        retry_sources = []
        for src in to_run:
            urls = pending.get(src["id"], [])
            if not urls:
                continue
            retry_sources.append({**src, "seeds": urls, "no_follow": True,
                                  "use_sitemaps": False})
            print(f"[retry] {src['id']}: {len(urls)} URL(s) to re-fetch")
        if not retry_sources:
            print("Nothing to retry — every URL on record is already fetched. "
                  "(Check with: python inspect_corpus.py gaps)")
            return
        to_run = retry_sources

    if args.fresh:
        for src in to_run:
            corpus.clear_state(src["id"])

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    delay = args.delay if args.delay is not None else float(defaults.get("delay_seconds", 1.5))
    timeout = args.timeout or float(defaults.get("timeout_seconds", 60))
    attempts = args.attempts or int(defaults.get("attempts", 4))
    started = time.time()

    # Ctrl-C: ask every worker to stop at its next checkpoint rather than killing
    # the process. The frontier, the manifest and the report all still land.
    def _on_sigint(_sig, _frm):
        if fetch_mod.STOP.is_set():
            say("\n[interrupt] second Ctrl-C — exiting now.")
            raise KeyboardInterrupt
        fetch_mod.STOP.set()
        say("\n[interrupt] finishing in-flight work, writing checkpoint + report… "
            "(Ctrl-C again to force quit)")

    try:
        signal.signal(signal.SIGINT, _on_sigint)
    except (ValueError, OSError):     # not the main thread / unsupported platform
        pass

    def run_one(src: dict) -> dict:
        """Each source gets its OWN Fetcher (own connection pool + robots cache),
        so parallel sources never share per-host politeness state."""
        name = src.get("name", src["id"])
        fetcher = Fetcher(delay=delay, respect_robots=not args.ignore_robots,
                          timeout=timeout, attempts=attempts)
        # 0 = unlimited, and unlimited is the default. A source may still pin its own
        # budget in sources.yaml; the CLI flag overrides both.
        max_pages = (args.max_pages if args.max_pages is not None
                     else int(src.get("max_pages", defaults.get("max_pages", 0)) or 0))
        max_depth = (args.max_depth if args.max_depth is not None
                     else int(src.get("max_depth", defaults.get("max_depth", 0)) or 0))
        if args.no_sitemaps:
            src = {**src, "use_sitemaps": False}
        if args.no_pagination:
            src = {**src, "walk_pagers": False, "walk_filters": False}
        try:
            fn = crawler.crawl_api if src.get("type", "crawl") == "api" else crawler.crawl_site
            stats = fn(src, fetcher, corpus, run_id,
                       max_pages=max_pages, max_depth=max_depth,
                       refresh=args.refresh, resume=args.resume, log=say,
                       retry_passes=args.retry_passes)
            return {"stats": stats, "name": name}
        except Exception as e:  # noqa: BLE001 — one bad source must not kill the run
            import traceback
            return {"stats": None, "name": name,
                    "error": f"{type(e).__name__}: {e}",
                    "traceback": traceback.format_exc()[-2000:]}
        finally:
            fetcher.close()

    results = {}
    workers = max(1, min(args.workers, len(to_run)))
    limits = []
    if args.max_pages:
        limits.append(f"max_pages={args.max_pages}")
    if args.max_depth:
        limits.append(f"max_depth={args.max_depth}")
    say(f"run {run_id}: {len(to_run)} source(s), {workers} worker(s), "
        f"corpus={corpus.root}, limits={', '.join(limits) or 'NONE (crawl everything)'}")

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(run_one, src): src["id"] for src in to_run}
            for fut in as_completed(futures):
                sid = futures[fut]
                r = fut.result()
                results[sid] = r
                s = r["stats"]
                if s is None:
                    say(f"[done] {sid:26s} SOURCE ERROR: {r.get('error')}")
                    if r.get("traceback"):
                        say(r["traceback"])
                else:
                    extra = ""
                    if s.deferred:
                        extra += f" deferred={s.deferred}"
                    if s.interrupted:
                        extra += " INTERRUPTED"
                    say(f"[done] {sid:26s} new={s.new} changed={s.changed} "
                        f"unchanged={s.unchanged} failed={s.failed} "
                        f"skipped={s.skipped}{extra}")
    except KeyboardInterrupt:
        fetch_mod.STOP.set()
        say("[interrupt] forced exit — partial results are already in the manifest.")

    path = report_mod.write_report(corpus.root, run_id, results,
                                   elapsed=time.time() - started)
    report_mod.print_summary(results, path)
    if any(r.get("stats") and r["stats"].interrupted for r in results.values()):
        print("\nInterrupted. Continue where it stopped:  python run.py --resume")
        sys.exit(130)


if __name__ == "__main__":
    main()
