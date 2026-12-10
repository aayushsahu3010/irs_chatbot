"""
Corpus storage + the append-only manifest.

Layout (default ./corpus, override with --corpus or CG_CORPUS env):

  corpus/
    raw/<domain>/<urlhash>.<ext>       ALWAYS-kept original bytes (html/pdf/json).
                                       This is the no-regret insurance: extraction
                                       can be redone later without re-crawling.
    txt/<domain>/<urlhash>.txt         HTML pages only, tag-stripped to plain text.
                                       PDFs get NO text here — they are stored raw
                                       and text comes from the OCR pipeline later.
    archive/<domain>/<urlhash>.<sha8>.<ext>   previous raw version when a page changed
    manifest.jsonl                     append-only log: one record PER FETCH *and*
                                       per NOT-fetched URL (history is never
                                       rewritten — audit trail). THE provenance
                                       authority: url, doc_kind, raw_path, txt_path,
                                       sha, run_id, outcome, and for anything not
                                       fetched, WHY.
    state/<source_id>.json             crawl checkpoint (frontier + visited) so an
                                       interrupted unlimited crawl resumes instead
                                       of restarting.
    reports/run_<ts>.md / .json        human- and machine-readable per-run report

THE CENTRAL RULE: every URL the crawler ever sees gets a manifest row. Fetched or
not, there is always an answer to "why isn't this document in the corpus". Rows for
URLs that were NOT fetched carry outcome `skipped_*` / `failed` / `deferred` /
`interrupted` plus a `reason`, and are de-duplicated by (url, outcome, reason) so
repeat runs do not grow the manifest without adding information.

The in-memory `index` maps normalized_url -> latest successful record, used for
conditional refetch (ETag/Last-Modified) and change detection.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import threading
from datetime import datetime, timezone
from pathlib import Path

OK_OUTCOMES = ("fetched_new", "fetched_changed", "not_modified")


def url_hash(normalized_url: str) -> str:
    return hashlib.sha1(normalized_url.encode("utf-8")).hexdigest()[:16]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Corpus:
    def __init__(self, root: str | None = None):
        self.root = Path(root or os.environ.get("CG_CORPUS", "corpus")).resolve()
        for sub in ("raw", "txt", "archive", "reports", "state", "logs"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.root / "manifest.jsonl"
        self.index: dict[str, dict] = {}
        # (normalized_url, outcome, reason) already on record — keeps the manifest
        # from re-logging the same "not fetched, and here's why" line every run.
        self.gap_keys: set[tuple] = set()
        self._lock = threading.Lock()   # sources crawl in parallel threads
        self._load_index()

    # -------------------------------------------------------------- manifest
    def _load_index(self):
        if not self.manifest_path.exists():
            return
        with open(self.manifest_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                outcome = rec.get("outcome")
                nurl = rec.get("normalized_url") or rec.get("url") or ""
                if not nurl:
                    continue
                if outcome in OK_OUTCOMES:
                    self.index[nurl] = rec
                    self.gap_keys.discard((nurl, outcome, rec.get("reason", "")))
                elif outcome:
                    self.gap_keys.add((nurl, outcome, rec.get("reason", "")))

    def record(self, rec: dict) -> dict:
        """Append one record to the manifest (and index it if successful).
        Thread-safe: parallel source crawls share this corpus."""
        rec.setdefault("fetched_at", now_iso())
        with self._lock:
            with open(self.manifest_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if rec.get("outcome") in OK_OUTCOMES:
                self.index[rec["normalized_url"]] = rec
        return rec

    def record_gap(self, rec: dict) -> bool:
        """Record a URL that was NOT fetched, with the reason. Returns True if it
        was newly written, False if this exact (url, outcome, reason) was already on
        record from an earlier run — so an unchanged site does not append thousands
        of identical rows on every crawl."""
        key = (rec.get("normalized_url") or rec.get("url") or "",
               rec.get("outcome", ""), rec.get("reason", ""))
        with self._lock:
            if key in self.gap_keys:
                return False
            self.gap_keys.add(key)
        self.record(rec)
        return True

    # -------------------------------------------------------------- listing rows
    def record_listing_rows(self, listing_url: str, rows: list) -> int:
        """Append what a listing page says about each document it links to (its row:
        order number, date, subject, category) to listing_rows.jsonl. One line per
        (document, listing, row text) ever seen — a re-crawl adds only rows that
        changed. Returns the number of new lines."""
        if not rows:
            return 0
        path = self.root / "listing_rows.jsonl"
        with self._lock:
            if not hasattr(self, "_row_keys"):
                self._row_keys = set()
                if path.exists():
                    with open(path, "r", encoding="utf-8") as f:
                        for line in f:
                            try:
                                r = json.loads(line)
                            except json.JSONDecodeError:
                                continue
                            self._row_keys.add((r.get("url"), r.get("listing_url"), r.get("text")))
            fresh = []
            for r in rows:
                key = (r.get("url"), listing_url, r.get("text"))
                if key in self._row_keys:
                    continue
                self._row_keys.add(key)
                fresh.append({**r, "listing_url": listing_url, "seen_at": now_iso()})
            if fresh:
                with open(path, "a", encoding="utf-8") as f:
                    for r in fresh:
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return len(fresh)

    # -------------------------------------------------------------- files
    @staticmethod
    def safe_domain(domain: str) -> str:
        """A domain is used as a directory name; keep it filesystem-safe (a port in
        the netloc, e.g. "host:8080", is an illegal path character on Windows)."""
        return "".join(c if c.isalnum() or c in ".-_" else "_"
                       for c in (domain or "")) or "unknown"

    def _bucket(self, domain: str, kind: str) -> Path:
        p = self.root / kind / self.safe_domain(domain)
        p.mkdir(parents=True, exist_ok=True)
        return p

    # A single file write must never end a crawl. Windows in particular fails a
    # write transiently while an antivirus scanner holds the handle (observed as
    # OSError EINVAL mid-crawl, which aborted a whole source). Retry briefly, then
    # give up on THAT file and let the caller record it — the manifest keeps the
    # provenance either way, and raw bytes can be re-fetched.
    @staticmethod
    def _write_retry(fn, attempts: int = 6):
        last = None
        for i in range(attempts):
            try:
                return fn()
            except OSError as e:
                last = e
                time.sleep(0.4 * (i + 1))   # ~8s total: long enough for a scanner
        raise last

    def save_raw(self, domain: str, uhash: str, ext: str, data: bytes) -> str:
        path = self._bucket(domain, "raw") / f"{uhash}.{ext}"
        self._write_retry(lambda: path.write_bytes(data))
        return str(path.relative_to(self.root))

    def archive_raw(self, domain: str, uhash: str, ext: str, old_sha: str):
        """Move the current raw file aside before overwriting a changed page."""
        cur = self.root / "raw" / self.safe_domain(domain) / f"{uhash}.{ext}"
        if not cur.exists():
            return None
        dst = self._bucket(domain, "archive") / f"{uhash}.{old_sha[:8]}.{ext}"
        shutil.move(str(cur), str(dst))
        return str(dst.relative_to(self.root))

    def read_raw(self, rel_path: str):
        if not rel_path:
            return None
        p = self.root / rel_path
        return p.read_bytes() if p.exists() else None

    def save_txt(self, domain: str, uhash: str, text: str) -> str:
        """Plain UTF-8 text for one page — nothing else.

        Deliberately NO front-matter: the scraper stores, it does not annotate.
        Provenance lives in manifest.jsonl (the single authority), which records
        this file's path alongside the url, doc_kind, sha and fetch time.
        """
        path = self._bucket(domain, "txt") / f"{uhash}.txt"
        # errors="replace": a lone surrogate decoded out of a malformed JSON/HTML
        # payload would otherwise raise on encode and lose the whole document.
        self._write_retry(lambda: path.write_text(
            text.strip() + "\n", encoding="utf-8", errors="replace"))
        return str(path.relative_to(self.root))

    # -------------------------------------------------------------- checkpoint
    # An unlimited crawl of a big govt site runs for hours. If it dies (VM reboot,
    # dropped tmux, Ctrl-C) the frontier is the expensive part to rebuild, so it is
    # written to disk periodically and can be resumed with `run.py --resume`.
    def state_path(self, source_id: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in source_id)
        return self.root / "state" / f"{safe}.json"

    def save_state(self, source_id: str, state: dict):
        path = self.state_path(source_id)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def load_state(self, source_id: str):
        path = self.state_path(source_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def clear_state(self, source_id: str):
        path = self.state_path(source_id)
        if path.exists():
            path.unlink()
