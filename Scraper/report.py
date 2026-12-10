"""Per-run visibility: console summary + a markdown report and a JSON sidecar in
corpus/reports/.

The report answers three questions, in this order:
  1. What did we get?            (per-source counts + document kinds)
  2. What failed, and why?       (grouped by machine-readable cause)
  3. What is NOT in the corpus, and why not?
     — pages that fetched fine but hide their content behind JavaScript
     — URLs skipped by a rule (asset / offsite / deny pattern / robots / trap)
     — URLs left over because a limit or an interrupt stopped the crawl

(3) is the section that did not exist before, and its absence is exactly why a
missing Finance PDF had no explanation. Nothing the crawler declines to store is
allowed to be invisible.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


def _fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}TB"


def _fmt_secs(s: float) -> str:
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{(s % 3600) // 60:02d}m"


def write_report(corpus_root: Path, run_id: str, results: dict,
                 elapsed: float = 0.0) -> Path:
    """results: {source_id: {"stats": Stats, "name": str, "error": str|None}}"""
    lines = [f"# Crawl report — run {run_id}", ""]
    if elapsed:
        lines.append(f"Wall time: **{_fmt_secs(elapsed)}**")
        lines.append("")

    lines.append("| source | new | changed | unchanged | failed | skipped | deferred | docs |")
    lines.append("|--------|----:|--------:|----------:|-------:|--------:|---------:|-----:|")
    tot = dict(new=0, changed=0, unchanged=0, failed=0, skipped=0, deferred=0)
    docs_total = 0
    for sid, r in results.items():
        s = r["stats"]
        if s is None:
            lines.append(f"| {sid} | — | — | — | — | — | — | source error: "
                         f"{r.get('error','?')} |")
            continue
        docs = sum(v for k, v in s.doc_kinds.items() if k not in ("html",))
        docs_total += docs
        flag = " ⛔" if s.interrupted else ""
        lines.append(f"| {sid}{flag} | {s.new} | {s.changed} | {s.unchanged} | {s.failed} "
                     f"| {s.skipped} | {s.deferred} | {docs} |")
        for k in tot:
            tot[k] += getattr(s, k)
    lines.append(f"| **total** | **{tot['new']}** | **{tot['changed']}** | "
                 f"**{tot['unchanged']}** | **{tot['failed']}** | **{tot['skipped']}** "
                 f"| **{tot['deferred']}** | **{docs_total}** |")

    # ── what we actually stored ──────────────────────────────────────────────
    kinds = Counter()
    dl_bytes = 0
    for r in results.values():
        if r["stats"]:
            kinds.update(r["stats"].doc_kinds)
            dl_bytes += r["stats"].bytes
    if kinds:
        lines += ["", "## Stored", "",
                  "  " + ", ".join(f"{k}={n}" for k, n in kinds.most_common())
                  + f"  ({_fmt_bytes(dl_bytes)} downloaded)"]

    coverage = []
    for sid, r in results.items():
        s = r["stats"]
        if not s:
            continue
        bits = []
        if s.sitemap_urls:
            bits.append(f"sitemap seeded {s.sitemap_urls}")
        if s.pager_pages:
            bits.append(f"{s.pager_pages} GridView page(s) walked")
        if s.filter_pages:
            bits.append(f"{s.filter_pages} filter selection(s) walked")
        if s.offsite_docs:
            bits.append(f"{s.offsite_docs} off-domain document(s) fetched")
        if s.recovered:
            bits.append(f"{s.recovered} recovered on retry")
        if bits:
            coverage.append(f"- `{sid}` " + "; ".join(bits))
    if coverage:
        lines += ["", "## Coverage machinery", ""] + coverage

    # ── failures ─────────────────────────────────────────────────────────────
    kind_totals = Counter()
    for r in results.values():
        if r["stats"]:
            kind_totals.update(r["stats"].failure_kinds)
    failures = [(sid, u, why) for sid, r in results.items() if r["stats"]
                for (u, why) in r["stats"].failures]
    if failures:
        lines += ["", "## Failures", "",
                  "By cause: " + ", ".join(f"`{k}`={n}" for k, n in kind_totals.most_common()),
                  ""]
        for sid, url, why in failures[:300]:
            lines.append(f"- `{sid}` {url} — {why}")
        if len(failures) > 300:
            lines.append(f"- … and {len(failures) - 300} more "
                         "(`python inspect_corpus.py failures`)")
        lines += ["", "Re-fetch just these: `python run.py --retry-failed`"]

    # ── fetched, but not scrapable ───────────────────────────────────────────
    # A 200 OK with no readable content is the most dangerous kind of gap: nothing
    # looks broken. Name it explicitly.
    unscrapable = [(sid, u, sig) for sid, r in results.items() if r["stats"]
                   for (u, sig) in r["stats"].unscrapable]
    if unscrapable:
        lines += ["", "## Fetched but NOT scrapable", "",
                  "These pages returned 200 OK but their content only exists after "
                  "JavaScript runs — a plain HTTP crawler cannot see it. They need a "
                  "headless browser, or the site's backing JSON API added to "
                  "`sources.yaml` as a `type: api` source.", ""]
        for sid, url, sig in unscrapable[:100]:
            lines.append(f"- `{sid}` [{sig}] {url}")
        if len(unscrapable) > 100:
            lines.append(f"- … and {len(unscrapable) - 100} more "
                         "(`python inspect_corpus.py coverage`)")

    # ── skipped by rule ──────────────────────────────────────────────────────
    skip_totals = Counter()
    for r in results.values():
        if r["stats"]:
            skip_totals.update(r["stats"].skipped_reasons)
    if skip_totals:
        interesting = {k: v for k, v in skip_totals.items()
                       if not k.startswith("skipped_asset")}
        assets = sum(v for k, v in skip_totals.items() if k.startswith("skipped_asset"))
        lines += ["", "## Skipped by rule (recorded, not lost)", ""]
        if assets:
            lines.append(f"- `skipped_asset` {assets} — images/css/js/fonts/media")
        for k, n in sorted(interesting.items(), key=lambda kv: -kv[1])[:60]:
            lines.append(f"- `{k}` {n}")
        lines += ["", "Every one of these is a manifest row with its reason: "
                  "`python inspect_corpus.py gaps` (or `why <url>` for one URL)."]

    # ── leftover work ────────────────────────────────────────────────────────
    deferred = [(sid, r["stats"]) for sid, r in results.items()
                if r["stats"] and r["stats"].deferred]
    if deferred:
        lines += ["", "## Remaining (a limit or an interrupt stopped the crawl)", ""]
        for sid, s in deferred:
            why = ", ".join(f"{reason}={n}" for reason, n in s.deferred_reasons.most_common())
            lines.append(f"- `{sid}` {s.deferred} URL(s) not fetched — {why}")
        lines += ["", "Pick them up with `python run.py --resume` (interrupted) or "
                  "`python run.py --retry-gaps`; list them with "
                  "`python inspect_corpus.py todo`."]
    elif not any(r["stats"] and r["stats"].interrupted for r in results.values()):
        lines += ["", "## Remaining", "",
                  "None — every crawl drained its frontier. Anything not in the corpus "
                  "has an explicit `skipped_*` / `failed` row above."]

    errors = [(sid, r) for sid, r in results.items() if r["stats"] is None]
    if errors:
        lines += ["", "## Source errors (the crawl itself crashed)", ""]
        for sid, r in errors:
            lines.append(f"### `{sid}` — {r.get('error')}")
            if r.get("traceback"):
                lines += ["", "```", r["traceback"].rstrip(), "```"]

    path = corpus_root / "reports" / f"run_{run_id}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Machine-readable sidecar, for dashboards / diffing runs.
    payload = {"run_id": run_id, "elapsed_seconds": round(elapsed, 1), "sources": {}}
    for sid, r in results.items():
        s = r["stats"]
        if s is None:
            payload["sources"][sid] = {"error": r.get("error")}
            continue
        payload["sources"][sid] = {
            "new": s.new, "changed": s.changed, "unchanged": s.unchanged,
            "failed": s.failed, "skipped": s.skipped, "deferred": s.deferred,
            "interrupted": s.interrupted, "bytes": s.bytes,
            "doc_kinds": dict(s.doc_kinds), "failure_kinds": dict(s.failure_kinds),
            "skipped_reasons": dict(s.skipped_reasons),
            "deferred_reasons": dict(s.deferred_reasons),
            "sitemap_urls": s.sitemap_urls, "pager_pages": s.pager_pages,
            "filter_pages": s.filter_pages, "offsite_docs": s.offsite_docs,
            "recovered_on_retry": s.recovered,
            "unscrapable": [{"url": u, "signal": sig} for u, sig in s.unscrapable[:500]],
        }
    (corpus_root / "reports" / f"run_{run_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def print_summary(results: dict, report_path: Path):
    print("\n================ crawl summary ================")
    for sid, r in results.items():
        s = r["stats"]
        if s is None:
            print(f"  {sid:28s} SOURCE ERROR: {r.get('error')}")
            continue
        docs = sum(v for k, v in s.doc_kinds.items() if k != "html")
        extra = ""
        if s.deferred:
            extra += f" deferred={s.deferred}"
        if s.interrupted:
            extra += "  ⛔INTERRUPTED"
        print(f"  {sid:28s} new={s.new:<5} changed={s.changed:<4} "
              f"unchanged={s.unchanged:<5} docs={docs:<5} failed={s.failed:<4} "
              f"skipped={s.skipped}{extra}")
        if s.failure_kinds:
            print(f"  {'':28s}   failures: "
                  + ", ".join(f"{k}={n}" for k, n in s.failure_kinds.most_common(6)))
        if s.unscrapable:
            print(f"  {'':28s}   ⚠ {len(s.unscrapable)} page(s) need JS — see report")

    if any(r["stats"] and r["stats"].deferred for r in results.values()):
        print("\nSome URLs were discovered but not fetched.")
        print("  what's left:  python inspect_corpus.py todo")
        print("  pick them up: python run.py --retry-gaps   (or --resume)")
    print("\nWhy is a document missing?  python inspect_corpus.py why <url-substring>")
    print(f"report: {report_path}")


def corpus_status(corpus) -> str:
    """Cumulative view over the manifest index (for --status)."""
    by_dept: dict = {}
    for rec in corpus.index.values():
        d = rec.get("department_id") or "(none)"
        row = by_dept.setdefault(d, {"docs": 0, "txt": 0, "pdf": 0, "html": 0,
                                     "office": 0, "api": 0, "chars": 0})
        row["docs"] += 1
        if rec.get("txt_path"):
            row["txt"] += 1
        kind = rec.get("doc_kind", "")
        if kind == "pdf":
            row["pdf"] += 1
        elif kind == "html":
            row["html"] += 1
        elif kind in ("doc", "archive"):
            row["office"] += 1
        elif kind == "api_record":
            row["api"] += 1
        row["chars"] += rec.get("chars", 0) or 0

    # 'needs_ocr' == the pdf column: the scraper stores PDFs raw and never extracts
    # their text, so every one of them is waiting on core/01_preprocessing/ocr_scanned.py.
    lines = [f"{'department':24s} {'docs':>5} {'with_txt':>9} {'html':>5} "
             f"{'pdf(->OCR)':>11} {'office':>7} {'api':>5} {'chars':>12}"]
    for d in sorted(by_dept):
        r = by_dept[d]
        lines.append(f"{d:24s} {r['docs']:>5} {r['txt']:>9} {r['html']:>5} "
                     f"{r['pdf']:>11} {r['office']:>7} {r['api']:>5} {r['chars']:>12,}")
    lines.append("")
    lines.append("Gaps (URLs seen but NOT stored) are in the manifest too — "
                 "`python inspect_corpus.py gaps`.")
    return "\n".join(lines)
