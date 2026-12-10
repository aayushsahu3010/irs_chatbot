"""
Debug/inspection CLI over the corpus manifest — "what happened, and why?"

Every URL the crawler ever saw is in `corpus/manifest.jsonl`: the ones it fetched,
and the ones it did NOT, each with an explicit outcome and reason. That file is the
ground truth; this tool just makes it readable instead of you writing `jq` by hand.

    python inspect_corpus.py summary            # per-source outcome counts (+ last run)
    python inspect_corpus.py why <substring>    # WHY is this URL not in the corpus?
    python inspect_corpus.py gaps               # every URL not stored, grouped by reason
    python inspect_corpus.py failures           # every still-failing URL, grouped by cause
    python inspect_corpus.py todo               # deferred/interrupted — outstanding work
    python inspect_corpus.py docs               # documents stored (pdf/office/archive)
    python inspect_corpus.py url gazette        # full fetch history of matching URLs
    python inspect_corpus.py hosts              # per-host success/failure
    python inspect_corpus.py kinds              # doc kinds + how many PDFs await OCR
    python inspect_corpus.py coverage           # paginated listings + hidden-content gaps
    python inspect_corpus.py runs               # runs recorded in this corpus
    python inspect_corpus.py retry-list         # bare failed URLs (one per line)
    python inspect_corpus.py doc <urlhash>      # everything known about one document

Corpus is chosen exactly like the crawler: --corpus, else $CG_CORPUS, else ./corpus.
All commands are READ-ONLY.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Windows console safety; harmless on Linux.
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

OK_OUTCOMES = {"fetched_new", "fetched_changed", "not_modified"}

# Plain-English explanation + the fix, per non-fetched outcome. This mapping is the
# whole point of the tool: an outcome nobody can act on is barely better than a
# silent drop.
GAP_HELP = {
    "failed": ("the fetch itself failed",
               "python run.py --retry-failed  (check the cause first)"),
    "deferred": ("discovered, but a --max-pages/--max-depth budget stopped the crawl",
                 "re-run without limits (they are unlimited by default), or "
                 "python run.py --retry-gaps"),
    "interrupted": ("the crawl was stopped (Ctrl-C / crash) with this still queued",
                    "python run.py --resume"),
    "skipped_robots": ("robots.txt disallows it",
                       "python run.py --ignore-robots --source <id>  (policy call)"),
    "skipped_asset": ("a presentation asset — image/css/js/font/media, never content",
                      "nothing to do; add the extension to DOC_EXT if it is content"),
    "skipped_offsite": ("outside this source's allow_domains (its host is the reason)",
                        "add the host to allow_domains in sources.yaml if it holds "
                        "department content"),
    "skipped_denied": ("matched a deny pattern (the pattern is the reason)",
                       "add an allow_patterns entry for it, or set deny_default: false"),
    "skipped_trap": ("tripped a crawler-trap guard (pathological URL shape)",
                     "add an allow_patterns entry if the URL is genuinely content"),
    "skipped_pagination": ("the page's ASP.NET pager/filter replay errored",
                           "re-crawl the page; if it repeats, the grid needs a "
                           "site-specific rule"),
    "skipped_empty": ("fetched, but there was no text to store",
                      "check the source's field mapping in sources.yaml"),
}


def corpus_root(arg) -> Path:
    return Path(arg or os.environ.get("CG_CORPUS", "corpus")).resolve()


def load_records(root: Path) -> list:
    """Every manifest line, oldest first. Bad lines are skipped, not fatal."""
    path = root / "manifest.jsonl"
    if not path.exists():
        sys.exit(f"No manifest at {path}\n"
                 f"(Set --corpus or CG_CORPUS to the corpus you crawled into.)")
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def latest_per_url(records: list) -> dict:
    """Current state of each URL = its most recent record (manifest is append-only)."""
    latest: dict = {}
    for r in records:
        key = r.get("normalized_url") or r.get("url") or ""
        if key:
            latest[key] = r
    return latest


def cause_of(rec: dict) -> str:
    """One actionable bucket for a record that is not in the corpus."""
    outcome = rec.get("outcome") or "?"
    if outcome == "failed":
        kind = rec.get("error_kind")
        if kind:
            return f"failed:{kind}"
        status = rec.get("http_status")
        if isinstance(status, int) and status >= 400:
            return f"failed:HTTP {status}"
        err = (rec.get("error") or "").lower()
        for needle, label in (("ssl", "tls"), ("timeout", "timeout"),
                              ("connect", "connection"), ("too large", "too_large"),
                              ("redirect", "redirect_loop")):
            if needle in err:
                return f"failed:{label}"
        return "failed:unknown"
    reason = rec.get("reason") or rec.get("deferred_reason") or ""
    return f"{outcome}:{reason}" if reason else outcome


def short(s, n=78):
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


# ─────────────────────────────────────────────────────────────── commands
def cmd_summary(records, args):
    per_src: dict = defaultdict(Counter)
    for r in records:
        per_src[r.get("source_id") or "(none)"][r.get("outcome") or "?"] += 1

    print(f"{'source':22s} {'new':>6} {'changed':>8} {'same':>6} {'FAILED':>7} "
          f"{'skipped':>8} {'left':>6}")
    print("-" * 70)
    tot = Counter()
    for sid in sorted(per_src):
        c = per_src[sid]
        skipped = sum(v for k, v in c.items() if k.startswith("skipped"))
        left = c["deferred"] + c["interrupted"]
        row = (c["fetched_new"], c["fetched_changed"], c["not_modified"],
               c["failed"], skipped, left)
        for key, val in zip("ncufsl", row):
            tot[key] += val
        print(f"{sid:22s} {row[0]:>6} {row[1]:>8} {row[2]:>6} {row[3]:>7} "
              f"{row[4]:>8} {row[5]:>6}")
    print("-" * 70)
    print(f"{'TOTAL':22s} {tot['n']:>6} {tot['c']:>8} {tot['u']:>6} {tot['f']:>7} "
          f"{tot['s']:>8} {tot['l']:>6}")

    live = latest_per_url(records)
    in_corpus = sum(1 for r in live.values() if r.get("outcome") in OK_OUTCOMES)
    gaps = len(live) - in_corpus
    print(f"\nunique URLs seen: {len(live)}   in corpus: {in_corpus}   not stored: {gaps}")
    if gaps:
        buckets = Counter(cause_of(r) for r in live.values()
                          if r.get("outcome") not in OK_OUTCOMES)
        top = ", ".join(f"{k}={n}" for k, n in buckets.most_common(6))
        print(f"  top reasons: {top}")
        print("  full breakdown: python inspect_corpus.py gaps")
    runs = sorted({r.get("run_id") for r in records if r.get("run_id")})
    if runs:
        print(f"runs: {len(runs)}   latest: {runs[-1]}")


def cmd_gaps(records, args):
    """EVERY URL that is not in the corpus, grouped by why. This is the answer to
    'a document is missing and nobody can tell me why'."""
    live = latest_per_url(records)
    gaps = [r for r in live.values() if r.get("outcome") not in OK_OUTCOMES]
    if args.source:
        gaps = [r for r in gaps if r.get("source_id") == args.source]
    if args.reason:
        gaps = [r for r in gaps if args.reason.lower() in cause_of(r).lower()]
    if not args.assets:
        gaps = [r for r in gaps if r.get("outcome") != "skipped_asset"]
    if not gaps:
        print("Nothing outstanding — every URL on record is in the corpus. 🎉"
              + ("" if args.assets else "\n(Assets hidden; add --assets to include them.)"))
        return

    buckets: dict = defaultdict(list)
    for r in gaps:
        buckets[cause_of(r)].append(r)

    print(f"{len(gaps)} URL(s) seen but NOT stored"
          + ("" if args.assets else " (assets hidden — add --assets)") + ":\n")
    for cause in sorted(buckets, key=lambda k: -len(buckets[k])):
        rows = buckets[cause]
        outcome = cause.split(":")[0]
        what, fix = GAP_HELP.get(outcome, ("", ""))
        print(f"── {cause}  ({len(rows)}) " + "─" * max(0, 46 - len(cause)))
        if what:
            print(f"   what: {what}")
            print(f"   fix : {fix}")
        per_src = Counter(r.get("source_id") or "?" for r in rows)
        print("   by source: " + ", ".join(f"{s}={n}" for s, n in per_src.most_common()))
        for r in rows[: args.limit]:
            print(f"   {short(r.get('normalized_url') or r.get('url'))}")
            if r.get("parent_url"):
                print(f"      found on: {short(r['parent_url'], 66)}")
        if len(rows) > args.limit:
            print(f"   … and {len(rows) - args.limit} more (raise --limit)")
        print()


def cmd_why(records, args):
    """Why is THIS url not in the corpus (or when did it get in)? The definitive
    per-URL answer, with the full history underneath."""
    needle = args.needle.lower()
    hits = [r for r in records
            if needle in str(r.get("normalized_url") or r.get("url") or "").lower()]
    if not hits:
        print(f"No manifest entry matches {args.needle!r}.\n"
              "The crawler never saw this URL. Either nothing on the site links to it "
              "(try a re-crawl — sitemap seeding and pager/filter replay find orphans), "
              "or it lives on a host outside allow_domains.")
        return

    by_url: dict = defaultdict(list)
    for r in hits:
        by_url[r.get("normalized_url") or r.get("url")].append(r)

    for url, rows in list(by_url.items())[: args.limit]:
        cur = rows[-1]
        outcome = cur.get("outcome") or "?"
        print(f"\n{url}")
        if outcome in OK_OUTCOMES:
            print(f"  ✅ IN THE CORPUS  ({outcome}, {cur.get('doc_kind','?')}, "
                  f"{cur.get('chars', 0)} chars)")
            if cur.get("raw_path"):
                print(f"     raw: {cur['raw_path']}")
            if cur.get("txt_path"):
                print(f"     txt: {cur['txt_path']}")
            elif cur.get("doc_kind") in ("pdf", "doc", "archive"):
                print("     txt: none yet — documents get their text from the OCR "
                      "pipeline (core/01_preprocessing/ocr_scanned.py), not the scraper.")
        else:
            what, fix = GAP_HELP.get(outcome, ("", ""))
            reason = cur.get("reason") or cur.get("deferred_reason") or ""
            print(f"  ❌ NOT STORED — {outcome}" + (f" ({reason})" if reason else ""))
            if cur.get("error"):
                print(f"     error: {cur['error']}")
            if what:
                print(f"     what : {what}")
                print(f"     fix  : {fix}")
            if cur.get("parent_url"):
                print(f"     found on: {cur['parent_url']}")
        print("  history:")
        for r in rows:
            print(f"    {r.get('run_id','?'):17s} {str(r.get('outcome','?')):18s}"
                  f" status={str(r.get('http_status','-')):>4}"
                  f" {short(r.get('reason') or r.get('error') or '', 40)}")
    if len(by_url) > args.limit:
        print(f"\n… {len(by_url) - args.limit} more URLs match (raise --limit)")


def cmd_failures(records, args):
    """Only URLs whose LATEST attempt failed — i.e. actually still broken."""
    live = latest_per_url(records)
    fails = [r for r in live.values() if r.get("outcome") == "failed"]
    if args.source:
        fails = [r for r in fails if r.get("source_id") == args.source]
    if not fails:
        print("No outstanding failures. 🎉")
        return

    buckets: dict = defaultdict(list)
    for r in fails:
        buckets[cause_of(r).split(":", 1)[-1]].append(r)

    print(f"{len(fails)} URL(s) failed on their most recent attempt, by cause:\n")
    for cause in sorted(buckets, key=lambda k: -len(buckets[k])):
        rows = buckets[cause]
        print(f"── {cause}  ({len(rows)}) " + "─" * max(0, 50 - len(cause)))
        for r in rows[: args.limit]:
            print(f"   {short(r.get('normalized_url') or r.get('url'))}")
            print(f"      source={r.get('source_id','?')}  status={r.get('http_status','-')}"
                  f"  depth={r.get('depth','-')}"
                  + ("  [document]" if r.get("is_document") else ""))
            if r.get("error"):
                print(f"      error: {short(r['error'], 70)}")
            if r.get("parent_url"):
                print(f"      found on: {short(r['parent_url'], 66)}")
        if len(rows) > args.limit:
            print(f"   … and {len(rows) - args.limit} more (raise --limit)")
        print()
    print("Re-try just these:  python run.py --retry-failed"
          + (f" --source {args.source}" if args.source else ""))


def cmd_todo(records, args):
    """Outstanding work: URLs the crawler DISCOVERED but did not fetch because a
    limit or an interrupt stopped it. On a default (unlimited) crawl this is empty —
    if it is not, the run did not finish."""
    live = latest_per_url(records)
    todo = [r for r in live.values() if r.get("outcome") in ("deferred", "interrupted")]
    if args.source:
        todo = [r for r in todo if r.get("source_id") == args.source]
    if not todo:
        print("Nothing outstanding — the crawl reached everything it discovered. 🎉\n"
              "(Rules-based skips are separate: python inspect_corpus.py gaps)")
        return

    buckets: dict = defaultdict(list)
    for r in todo:
        buckets[r.get("reason") or r.get("deferred_reason") or "?"].append(r)

    hint = {"max_pages": "a page budget ran out — re-run WITHOUT --max-pages "
                         "(unlimited is the default)",
            "max_depth": "past an explicit depth limit — re-run WITHOUT --max-depth",
            "interrupted": "the run was stopped — python run.py --resume",
            "api_page_ceiling": "the API paging ceiling tripped — check the endpoint's "
                                "has_more field"}
    print(f"{len(todo)} URL(s) discovered but NOT fetched — outstanding work:\n")
    for reason in sorted(buckets, key=lambda k: -len(buckets[k])):
        rows = buckets[reason]
        lim = rows[0].get("limit_max_pages" if reason == "max_pages" else "limit_max_depth")
        limtxt = f" (was {reason}={lim})" if lim else ""
        print(f"── {reason}  ({len(rows)}){limtxt} — {hint.get(reason, reason)}")
        per_src = Counter(r.get("source_id") or "?" for r in rows)
        print("   by source: " + ", ".join(f"{s}={n}" for s, n in per_src.most_common()))
        for r in sorted(rows, key=lambda x: (x.get("source_id") or "",
                                             x.get("depth") or 0))[: args.limit]:
            print(f"   d{r.get('depth','-')}  {short(r.get('normalized_url') or r.get('url'))}")
            if r.get("parent_url"):
                print(f"        found on: {short(r['parent_url'], 66)}")
        if len(rows) > args.limit:
            print(f"   … and {len(rows) - args.limit} more (raise --limit)")
        print()
    print("Pick them up:  python run.py --resume        (interrupted runs)")
    print("               python run.py --retry-gaps   (everything not stored)")


def cmd_docs(records, args):
    """The documents actually stored — what the OCR stage will be handed."""
    live = latest_per_url(records)
    docs = [r for r in live.values()
            if r.get("outcome") in OK_OUTCOMES
            and r.get("doc_kind") in ("pdf", "doc", "archive")]
    if args.source:
        docs = [r for r in docs if r.get("source_id") == args.source]
    kinds = Counter(r.get("doc_kind") for r in docs)
    offsite = sum(1 for r in docs if r.get("offsite"))
    print(f"{len(docs)} document(s): "
          + ", ".join(f"{k}={n}" for k, n in kinds.most_common())
          + (f"   ({offsite} from off-domain hosts)" if offsite else ""))
    for r in sorted(docs, key=lambda x: -(x.get("bytes") or 0))[: args.limit]:
        size = r.get("bytes") or 0
        print(f"  {size/1048576:8.2f}MB  {short(r.get('title') or '', 38):38s} "
              f"{short(r.get('normalized_url'), 60)}")
    if len(docs) > args.limit:
        print(f"  … and {len(docs) - args.limit} more (raise --limit)")


def cmd_url(records, args):
    """Full history of every URL matching a substring — did it ever succeed?"""
    needle = args.needle.lower()
    hits = [r for r in records
            if needle in str(r.get("normalized_url") or r.get("url") or "").lower()]
    if not hits:
        print(f"No manifest entry matches {args.needle!r}.")
        return
    by_url: dict = defaultdict(list)
    for r in hits:
        by_url[r.get("normalized_url") or r.get("url")].append(r)

    for url, rows in list(by_url.items())[: args.limit]:
        print(f"\n{url}")
        for r in rows:
            print(f"  {r.get('run_id','?'):17s} {str(r.get('outcome','?')):18s}"
                  f" status={str(r.get('http_status','-')):>4}"
                  f" kind={str(r.get('doc_kind','-')):9s} chars={r.get('chars','-')}")
            if r.get("reason"):
                print(f"       reason: {short(r['reason'], 66)}")
            if r.get("error"):
                print(f"       error: {short(r['error'], 68)}")
            if r.get("txt_path"):
                print(f"       txt: {r['txt_path']}")
            if r.get("raw_path"):
                print(f"       raw: {r['raw_path']}")
    if len(by_url) > args.limit:
        print(f"\n… {len(by_url) - args.limit} more URLs match (raise --limit)")


def cmd_hosts(records, args):
    live = latest_per_url(records)
    per_host: dict = defaultdict(Counter)
    for url, r in live.items():
        host = url.split("//")[-1].split("/")[0] if "//" in url else "?"
        outcome = r.get("outcome")
        per_host[host]["ok" if outcome in OK_OUTCOMES else
                       ("failed" if outcome == "failed" else "other")] += 1
    print(f"{'host':38s} {'ok':>7} {'failed':>7} {'other':>7}")
    print("-" * 62)
    for host in sorted(per_host, key=lambda h: -sum(per_host[h].values())):
        c = per_host[host]
        print(f"{short(host,38):38s} {c['ok']:>7} {c['failed']:>7} {c['other']:>7}")


def cmd_kinds(records, args):
    """What the corpus holds, and how much of it is still awaiting OCR."""
    live = latest_per_url(records)
    ok = [r for r in live.values() if r.get("outcome") in OK_OUTCOMES]
    kinds = Counter(r.get("doc_kind") or "?" for r in ok)
    print("document kinds currently in the corpus:")
    for k, n in kinds.most_common():
        print(f"  {k:14s} {n:>6}")

    with_txt = sum(1 for r in ok if r.get("txt_path"))
    pdfs = sum(1 for r in ok if r.get("doc_kind") == "pdf")
    print(f"\n  text ready (.txt) : {with_txt}")
    print(f"  PDFs awaiting OCR : {pdfs}")
    if pdfs:
        print("\nThe scraper never extracts PDF text — run the OCR stage to produce it:")
        print("  PIPELINE=<p> uv run python core/01_preprocessing/ocr_scanned.py --corpus <this corpus>")
        print("  (add --gate-report first to preview which PDFs actually need OCR)")


def cmd_runs(records, args):
    per_run: dict = defaultdict(Counter)
    for r in records:
        per_run[r.get("run_id") or "?"][r.get("outcome") or "?"] += 1
    print(f"{'run_id':20s} {'fetched':>8} {'failed':>7} {'skipped':>8} {'total':>7}")
    print("-" * 56)
    for run in sorted(per_run):
        c = per_run[run]
        fetched = c["fetched_new"] + c["fetched_changed"] + c["not_modified"]
        skipped = sum(v for k, v in c.items() if k.startswith("skipped"))
        print(f"{run:20s} {fetched:>8} {c['failed']:>7} {skipped:>8} {sum(c.values()):>7}")


def cmd_retry_list(records, args):
    live = latest_per_url(records)
    wanted = ({"failed", "deferred", "interrupted"} if args.gaps else {"failed"})
    for url, r in sorted(live.items()):
        if r.get("outcome") in wanted and (not args.source
                                           or r.get("source_id") == args.source):
            print(url)


def cmd_coverage(records, args):
    """Where might documents be MISSING? Surfaces paginated listings we walked (and
    how many pages), pagers we FAILED to walk, JS-only pages a plain crawler cannot
    read, and pages flagged with hidden-content signals — so coverage gaps are
    auditable and fixable after a crawl."""
    live = latest_per_url(records)
    html = [r for r in live.values() if r.get("doc_kind") == "html"]
    docs = [r for r in live.values()
            if r.get("doc_kind") in ("pdf", "doc", "archive")
            and r.get("outcome") in OK_OUTCOMES]
    npdf = sum(1 for r in docs if r.get("doc_kind") == "pdf")
    print(f"documents in corpus: {len(docs)}   (pdf={npdf}, other={len(docs) - npdf})")

    pagers = [r for r in html if r.get("aspx_pager_pages") or r.get("aspx_filter_pages")]
    if pagers:
        tp = sum(r.get("aspx_pager_pages", 0) or 0 for r in pagers)
        tf = sum(r.get("aspx_filter_pages", 0) or 0 for r in pagers)
        print(f"\nASP.NET listings walked ({len(pagers)}): "
              f"{tp} extra grid page(s), {tf} filter selection(s):")
        for r in sorted(pagers, key=lambda x: -((x.get("aspx_pager_pages") or 0)
                                                + (x.get("aspx_filter_pages") or 0)))[: args.limit]:
            print(f"  +{r.get('aspx_pager_pages') or 0:>4}p "
                  f"+{r.get('aspx_filter_pages') or 0:>3}f  "
                  f"{short(r.get('normalized_url'), 58)}")

    unwalked = [r for r in html
                if "aspx_pager" in (r.get("dynamic_signals") or [])
                and not r.get("aspx_pager_pages")]
    if unwalked:
        print(f"\n⚠ pager present but 0 pages walked ({len(unwalked)}) — investigate:")
        for r in unwalked[: args.limit]:
            print(f"   {short(r.get('normalized_url'), 70)}")

    js = [r for r in html if "js_rendered" in (r.get("dynamic_signals") or [])]
    if js:
        print(f"\n⚠ JS-rendered pages ({len(js)}) — fetched 200 OK but their content "
              "only exists after JavaScript runs.")
        print("   A plain HTTP crawler cannot read these. Options: add the site's "
              "backing JSON API to sources.yaml as a `type: api` source, or render "
              "them with a headless browser.")
        for r in js[: args.limit]:
            print(f"   {short(r.get('normalized_url'), 70)}")

    flagged: dict = defaultdict(list)
    for r in html:
        for s in (r.get("dynamic_signals") or []):
            if s in ("postback_nonpage", "load_more"):
                flagged[s].append(r)
    if flagged:
        print("\nHidden-content signals (mechanisms not followed automatically):")
        for s in sorted(flagged, key=lambda k: -len(flagged[k])):
            print(f"── {s}  ({len(flagged[s])}) " + "─" * max(0, 40 - len(s)))
            for r in flagged[s][: args.limit]:
                print(f"   {short(r.get('normalized_url'), 70)}")
    elif not js and not unwalked:
        print("\nNo unhandled hidden-content signals flagged. 🎉")


def cmd_doc(records, args):
    """Everything known about one document, by urlhash or URL substring."""
    needle = args.needle.lower()
    for r in reversed(records):
        hay = (f"{r.get('normalized_url','')} {r.get('txt_path','')} "
               f"{r.get('raw_path','')}").lower()
        if needle in hay:
            print(json.dumps(r, indent=2, ensure_ascii=False))
            return
    print(f"Nothing in the manifest matches {args.needle!r}.")


def main():
    ap = argparse.ArgumentParser(
        description="Read-only debugging over the scraper's corpus manifest.")
    ap.add_argument("--corpus", default=None, help="corpus dir (default $CG_CORPUS or ./corpus)")
    sub = ap.add_subparsers(dest="cmd")

    def add(name, fn, help_):
        p = sub.add_parser(name, help=help_)
        p.set_defaults(fn=fn)
        return p

    add("summary", cmd_summary, "per-source outcome counts")
    p = add("why", cmd_why, "WHY is this URL not in the corpus?")
    p.add_argument("needle"); p.add_argument("--limit", type=int, default=10)
    p = add("gaps", cmd_gaps, "every URL seen but not stored, grouped by reason")
    p.add_argument("--source"); p.add_argument("--reason")
    p.add_argument("--limit", type=int, default=15)
    p.add_argument("--assets", action="store_true", help="include skipped image/css/js")
    p = add("failures", cmd_failures, "URLs whose latest attempt failed, grouped by cause")
    p.add_argument("--source"); p.add_argument("--limit", type=int, default=20)
    p = add("todo", cmd_todo, "deferred/interrupted URLs — outstanding work")
    p.add_argument("--source"); p.add_argument("--limit", type=int, default=25)
    p = add("docs", cmd_docs, "documents stored (pdf/office/archive), largest first")
    p.add_argument("--source"); p.add_argument("--limit", type=int, default=30)
    p = add("url", cmd_url, "full fetch history of URLs matching a substring")
    p.add_argument("needle"); p.add_argument("--limit", type=int, default=10)
    add("hosts", cmd_hosts, "per-host ok/failed counts")
    add("kinds", cmd_kinds, "doc_kind breakdown (how much needs OCR)")
    p = add("coverage", cmd_coverage, "paginated listings + hidden-content signals")
    p.add_argument("--limit", type=int, default=25)
    add("runs", cmd_runs, "runs recorded in this corpus")
    p = add("retry-list", cmd_retry_list, "bare list of still-failing URLs")
    p.add_argument("--source")
    p.add_argument("--gaps", action="store_true", help="include deferred/interrupted")
    p = add("doc", cmd_doc, "dump the full manifest record for one document")
    p.add_argument("needle")

    args = ap.parse_args()
    if not getattr(args, "fn", None):
        ap.print_help()
        return
    root = corpus_root(args.corpus)
    print(f"corpus: {root}\n")
    args.fn(load_records(root), args)


if __name__ == "__main__":
    main()
