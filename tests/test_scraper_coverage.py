"""
End-to-end coverage test for Scraper/.

Spins up a fake CG-govt-style site on localhost that reproduces every way this
crawler has been observed to LOSE a document, then asserts two things:

  1. every document on the site ends up in the corpus, and
  2. every URL that does NOT end up in the corpus has an explicit manifest row
     saying why.

(2) is the point. The Finance corpus held exactly 2500 rows because of a
`max_pages: 2500` cap, and nothing anywhere recorded what the cap cut off — the
missing PDFs simply had no explanation. A crawl that skips something is fine; a
crawl that skips something silently is not.

Run:  Scraper/.venv/Scripts/python.exe tests/test_scraper_coverage.py
      (or `pytest tests/test_scraper_coverage.py`)
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Scraper"))

import crawler          # noqa: E402
import storage          # noqa: E402
from fetch import Fetcher   # noqa: E402

PDF = b"%PDF-1.4\n%fake pdf body for tests\n"

# Requests the server has served, so the test can assert on crawler behaviour
# (e.g. "the PDF was requested with a Referer").
SEEN: list = []
FLAKY_HITS = {"n": 0}


def _page(body: str) -> bytes:
    return (f"<html><head><title>t</title></head><body>{body}</body></html>").encode()


def _aspx(rows: list, year: str, page: int, has_next: bool) -> bytes:
    """A WebForms listing page: hidden state, a year filter with AutoPostBack, and
    a GridView pager whose page links are __doPostBack calls, not hrefs."""
    links = "".join(f'<tr><td><a href="{r}">{r}</a></td></tr>' for r in rows)
    pager = ""
    if has_next:
        pager = (f'<a href="javascript:__doPostBack(&#39;grid&#39;,&#39;Page${page+1}&#39;)">'
                 f'{page+1}</a>')
    return _page(
        '<form method="post">'
        '<input type="hidden" name="__VIEWSTATE" value="vs" />'
        '<input type="hidden" name="__EVENTTARGET" value="" />'
        '<input type="hidden" name="__EVENTARGUMENT" value="" />'
        '<select name="ddlYear" onchange="__doPostBack(&#39;ddlYear&#39;,&#39;&#39;)">'
        f'<option value="2024"{" selected" if year == "2024" else ""}>2024</option>'
        f'<option value="2023"{" selected" if year == "2023" else ""}>2023</option>'
        '</select>'
        f'<table>{links}</table>{pager}</form>')


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):        # silence the test output
        pass

    # ---------------------------------------------------------------- helpers
    def _send(self, code: int, body: bytes, ctype="text/html; charset=utf-8",
              extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    @property
    def _origin(self):
        return f"http://{self.headers.get('Host')}"

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        path = urlsplit(self.path).path
        query = parse_qs(urlsplit(self.path).query)
        ua = self.headers.get("User-Agent", "")
        SEEN.append((self.path, dict(self.headers)))

        if path == "/robots.txt":
            return self._send(200, (f"User-agent: *\nDisallow: /private/\n"
                                    f"Sitemap: {self._origin}/sitemap.xml\n").encode(),
                              "text/plain")

        if path == "/sitemap.xml":
            # /orphan.html is linked from NOWHERE — only the sitemap knows it.
            return self._send(200, (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                f'<url><loc>{self._origin}/orphan.html</loc></url>'
                '</urlset>').encode(), "application/xml")

        if path == "/":
            return self._send(200, _page(f"""
              <a href="/circulars.aspx">Circulars</a>
              <iframe src="/embedded.html"></iframe>
              <a href="/docs/direct.pdf">Direct PDF</a>
              <span onclick="window.open('/docs/onclick.pdf')">JS PDF</span>
              <div data-href="/docs/dataattr.pdf">data-attr PDF</div>
              <script>var f = "/docs/inscript.pdf"; </script>
              <a href="/download.aspx?id=7">Download handler (no extension)</a>
              <a href="{OFFSITE}/docs/offsite.pdf">Off-domain PDF</a>
              <a href="{OFFSITE}/page.html">Off-domain page</a>
              <a href="/gallery/logo.png">logo</a>
              <a href="/events?date=2024-01-01">Calendar</a>
              <a href="/private/secret.html">Private</a>
              <a href="/a/a/a/a/a/a/a/trap.html">Trap</a>
              <a href="/blocked.html">WAF-blocked</a>
              <a href="/flaky.html">Flaky</a>
              <a href="/gone.html">Dead link</a>
              <a href="/deep1.html">Deep chain</a>
              <a href="/budget.zip">Budget bundle</a>
              <a href="/portal.html">AJAX portal</a>
            """))

        # ── AJAX-shell CMS (the chips.gov.in shape) ──────────────────────────
        # Chrome-only HTML whose real content arrives from endpoints named in
        # inline JS, with attachments as bare storage paths that resolve only
        # through a base64 download handler.
        if path == "/portal.html":
            return self._send(200, _page(
                '<div id="app"></div>'
                '<script>$.ajax({url: "/api/notices", success: render});</script>'
                + "<p>chrome</p>" * 400))

        if path == "/api/notices":
            return self._send(200, json.dumps([
                {"id": "1", "title_en": "Tender for e-Sign services",
                 "attachment_url": "Tenders/2026-08-03/notice1.pdf"},
                {"id": "2", "title_en": "Recruitment notice",
                 "attachment_url": "Tenders/2026-08-04/notice2.pdf"},
            ]).encode(), "application/json")

        if path.startswith("/file-download/"):
            import base64 as _b64
            try:
                rel = _b64.b64decode(path.split("/file-download/", 1)[1]).decode()
            except Exception:
                return self._send(400, b"bad", "text/plain")
            if rel.endswith(".pdf") and rel.startswith("Tenders/"):
                return self._send(200, PDF, "application/pdf",
                                  {"Content-Disposition":
                                   f'attachment; filename="{rel.rsplit("/", 1)[-1]}"'})
            return self._send(404, b"no", "text/plain")

        if path == "/embedded.html":
            return self._send(200, _page('<a href="/docs/iframe.pdf">iframe PDF</a>'))

        if path == "/orphan.html":
            return self._send(200, _page('<a href="/docs/orphan.pdf">orphan PDF</a>'))

        # A 6-hop chain ending in a PDF: proves there is no depth limit any more.
        if path.startswith("/deep") and path.endswith(".html"):
            n = int(path[len("/deep"):-len(".html")])
            nxt = (f'<a href="/deep{n+1}.html">next</a>' if n < 5
                   else '<a href="/docs/deep.pdf">deep PDF</a>')
            return self._send(200, _page(nxt))

        if path == "/blocked.html":
            # A WAF that rejects the honest crawler UA but serves a browser one.
            if "CG-RTI-Corpus-Bot" in ua:
                return self._send(403, b"forbidden", "text/plain")
            return self._send(200, _page('<a href="/docs/behind-waf.pdf">WAF PDF</a>'))

        if path == "/flaky.html":
            FLAKY_HITS["n"] += 1
            if FLAKY_HITS["n"] <= 2:
                return self._send(500, b"boom", "text/plain")
            return self._send(200, _page('<a href="/docs/flaky.pdf">flaky PDF</a>'))

        if path == "/download.aspx":
            # Mislabelled on purpose: a PDF served as text/html with no extension
            # in the URL. Only magic-byte sniffing gets this right.
            return self._send(200, PDF, "text/html",
                              {"Content-Disposition": 'attachment; filename="tender.pdf"'})

        if path == "/circulars.aspx":
            return self._send(200, _aspx([f"/docs/c-2024-p1.pdf"], "2024", 1, True))

        if path == "/budget.zip":
            return self._send(200, b"PK\x03\x04fakezip", "application/zip")

        if path.startswith("/docs/") and path.endswith(".pdf"):
            return self._send(200, PDF, "application/pdf")

        if path == "/gallery/logo.png":
            return self._send(200, b"\x89PNG fake", "image/png")

        if path in ("/events", "/private/secret.html") or path.startswith("/a/a/"):
            return self._send(200, _page("should never be crawled"))

        return self._send(404, b"not found", "text/plain")

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        SEEN.append((self.path + " [POST]", form))
        target = (form.get("__EVENTTARGET") or [""])[0]
        arg = (form.get("__EVENTARGUMENT") or [""])[0]
        year = (form.get("ddlYear") or ["2024"])[0]

        if target == "ddlYear":
            # Switching the filter shows that year's page 1 (with its own pager).
            return self._send(200, _aspx([f"/docs/c-{year}-p1.pdf"], year, 1, True))
        if target == "grid" and arg.startswith("Page$"):
            page = 2 if arg == "Page$Next" else int(arg.split("$")[1])
            return self._send(200, _aspx([f"/docs/c-{year}-p{page}.pdf"], year, page,
                                         has_next=False))
        return self._send(200, _aspx([f"/docs/c-{year}-p1.pdf"], year, 1, True))


class QuietServer(ThreadingHTTPServer):
    """Keep-alive sockets get reset when the crawler's pool closes; that is normal
    and its traceback would drown the test output."""
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def _serve():
    srv = QuietServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


OFFSITE = ""     # set in main(), once the second server has a port


def run_crawl():
    global OFFSITE
    main_srv, base = _serve()
    off_srv, off = _serve()
    OFFSITE = off

    tmp = Path(tempfile.mkdtemp(prefix="scraper-test-"))
    corpus = storage.Corpus(str(tmp))
    fetcher = Fetcher(delay=0.0, respect_robots=True, timeout=10.0, attempts=4)
    src = {
        "id": "testsite", "department_id": "test", "type": "crawl",
        "seeds": [base + "/"],
        "allow_domains": [urlsplit(base).netloc],   # includes the :port
        "json_attachment_url": base + "/file-download/{base64}",
    }
    try:
        stats = crawler.crawl_site(src, fetcher, corpus, "testrun",
                                   log=lambda m: None, progress_every=0,
                                   checkpoint_every=0)
    finally:
        fetcher.close()
        main_srv.shutdown()
        off_srv.shutdown()

    records = [json.loads(l) for l in
               (tmp / "manifest.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    return stats, records, base, off, tmp


def main():
    stats, records, base, off, tmp = run_crawl()
    by_url = {r.get("normalized_url"): r for r in records}
    ok = {"fetched_new", "fetched_changed", "not_modified"}
    stored = {u for u, r in by_url.items() if r.get("outcome") in ok}
    failures = []

    def check(cond, label):
        print(("  PASS  " if cond else "  FAIL  ") + label)
        if not cond:
            failures.append(label)

    print("\n=== 1. every document on the site is in the corpus ===")
    wanted = {
        "/docs/direct.pdf": "plain <a href> PDF",
        "/docs/iframe.pdf": "PDF behind an <iframe>",
        "/docs/onclick.pdf": "PDF in an onclick window.open()",
        "/docs/dataattr.pdf": "PDF in a data-href attribute",
        "/docs/inscript.pdf": "PDF named only inside inline <script>",
        "/docs/offsite.pdf": "PDF hosted on ANOTHER domain",
        "/docs/behind-waf.pdf": "PDF behind a UA-blocking WAF",
        "/docs/flaky.pdf": "PDF behind a flapping 500",
        "/docs/deep.pdf": "PDF 6 hops deep (no depth limit)",
        "/docs/orphan.pdf": "PDF only reachable via sitemap.xml",
        "/docs/c-2024-p1.pdf": "GridView page 1, current filter",
        "/docs/c-2024-p2.pdf": "GridView page 2 (pagination postback)",
        "/docs/c-2023-p1.pdf": "GridView page 1 of the OTHER filter value",
        "/docs/c-2023-p2.pdf": "GridView page 2 of the OTHER filter value",
        "/budget.zip": "archive document (.zip is content, not an asset)",
        "/file-download/VGVuZGVycy8yMDI2LTA4LTAzL25vdGljZTEucGRm": "PDF named ONLY in an AJAX JSON payload (base64 download handler)",
        "/file-download/VGVuZGVycy8yMDI2LTA4LTA0L25vdGljZTIucGRm": "second AJAX-only PDF",
    }
    for path, label in wanted.items():
        host = off if "offsite" in path else base
        check(host + path in stored, f"{label}  [{path}]")

    dl = base + "/download.aspx?id=7"
    rec = by_url.get(dl)
    check(bool(rec) and rec.get("outcome") in ok and rec.get("doc_kind") == "pdf",
          f"extensionless download handler stored AS A PDF  [{dl}] "
          f"-> {rec and rec.get('doc_kind')}")

    print("\n=== 2. nothing is skipped silently — every gap has a reason ===")
    def gap(path, outcome, reason_part=""):
        r = by_url.get(path)
        if not r:
            return False, "no manifest row at all"
        if r.get("outcome") != outcome:
            return False, f"outcome={r.get('outcome')} (wanted {outcome})"
        if reason_part and reason_part not in str(r.get("reason", "")):
            return False, f"reason={r.get('reason')!r} (wanted ~{reason_part!r})"
        return True, f"{r.get('outcome')} / {r.get('reason')}"

    for path, outcome, reason in [
        (base + "/gallery/logo.png", "skipped_asset", ".png"),
        (base + "/private/secret.html", "skipped_robots", ""),
        (base + "/events?date=2024-01-01", "skipped_denied", "date"),
        (base + "/a/a/a/a/a/a/a/trap.html", "skipped_trap", "repeating"),
        (off + "/page.html", "skipped_offsite", "127.0.0.1"),
        (base + "/gone.html", "failed", "not_found"),
    ]:
        good, detail = gap(path, outcome, reason)
        check(good, f"{outcome:16s} recorded for {path.replace(base,'').replace(off,'OFFSITE')}"
                    f"  -> {detail}")

    print("\n=== 3. the crawl finished — nothing left unexplained ===")
    check(stats.deferred == 0, f"deferred == 0 (frontier drained)  -> {stats.deferred}")
    check(not stats.interrupted, "not interrupted")
    check(stats.failed == 1, f"exactly 1 real failure (the 404)  -> {stats.failed}")
    check(stats.recovered == 0,
          f"no transient failure needed the end-of-run retry  -> {stats.recovered}")
    check(stats.sitemap_urls >= 1, f"sitemap seeded URLs  -> {stats.sitemap_urls}")
    check(stats.pager_pages >= 2, f"GridView pages walked  -> {stats.pager_pages}")
    check(stats.filter_pages >= 1, f"filter selections walked  -> {stats.filter_pages}")
    check(stats.offsite_docs == 1, f"off-domain documents fetched  -> {stats.offsite_docs}")

    every_url_accounted = all(r.get("outcome") for r in records)
    check(every_url_accounted, "every manifest row carries an outcome")
    gaps_with_reason = [r for r in records
                        if r.get("outcome") not in ok and r.get("outcome") != "failed"]
    check(all(r.get("reason") for r in gaps_with_reason),
          f"every non-fetched, non-failed row carries a reason  "
          f"-> {len(gaps_with_reason)} rows")

    print("\n=== 4. Referer is sent (govt download handlers 403 without it) ===")
    ref = next((h.get("Referer") for (p, h) in SEEN
                if isinstance(h, dict) and p.startswith("/docs/direct.pdf")), None)
    check(bool(ref), f"document fetched with a Referer  -> {ref}")

    print("\n=== 4b. what each listing row says about its document is kept ===")
    rows_path = tmp / "listing_rows.jsonl"
    rows = ([json.loads(l) for l in rows_path.read_text(encoding="utf-8").splitlines() if l.strip()]
            if rows_path.exists() else [])
    got = {r["url"].replace(base, "") for r in rows if r.get("listing_url", "").endswith("/circulars.aspx")}
    want = {"/docs/c-2024-p1.pdf", "/docs/c-2024-p2.pdf", "/docs/c-2023-p1.pdf", "/docs/c-2023-p2.pdf"}
    check(want <= got, f"rows from page 1, pager page 2 and the other filter selection  -> {sorted(got)}")
    check(all(r.get("cells") and r.get("text") for r in rows if r["url"].endswith("p2.pdf")),
          "a pager-page row carries its table cells")
    corpus2 = storage.Corpus(str(tmp))
    check(corpus2.record_listing_rows(rows[0]["listing_url"],
                                      [{k: v for k, v in rows[0].items() if k not in ("listing_url", "seen_at")}]) == 0
          if rows else False, "a row already on record is not written again")

    import extract as _ex
    html = ('<table><tr><th>क्रमांक</th><th>सर्कुलर नंबर</th><th>विषय</th><th>दिनांक</th>'
            '<th>फाइल</th></tr><tr><td>1</td><td>F 1-2/2026/1-3</td><td>अवकाश नियम</td>'
            '<td>14/08/2026</td><td><a href="a.pdf">Download</a></td></tr></table>'
            '<ul><li><a href="b.pdf">वार्षिक प्रतिवेदन 2025</a></li></ul>').encode()
    lr = _ex.extract_link_rows(html, "https://x.test/list.aspx")
    check(len(lr) == 2 and lr[0]["headers"][2] == "विषय" and lr[0]["cells"][2] == "अवकाश नियम"
          and lr[1]["text"] == "वार्षिक प्रतिवेदन 2025",
          "extract_link_rows: table row with its header cells; list item with its text")

    print("\n=== 5. a list cut short by a safety cap is RECORDED, never silent ===")
    check(not any("cap reached" in (r.get("reason") or "") for r in records),
          "a normal crawl reports no pager-cap gaps (no false alarms)")
    saved = crawler.ASPX_MAX_PAGES
    crawler.ASPX_MAX_PAGES = 1          # the fake grid has 2 pages
    try:
        _, capped, _, _, tmp2 = run_crawl()
    finally:
        crawler.ASPX_MAX_PAGES = saved
    cap_gaps = [r for r in capped if r.get("outcome") == "skipped_pagination"
                and "cap reached" in (r.get("reason") or "")]
    check(bool(cap_gaps),
          f"a pager stopped by ASPX_MAX_PAGES is recorded as a gap  -> {len(cap_gaps)}")
    shutil.rmtree(tmp2, ignore_errors=True)

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'ALL CHECKS PASSED' if not failures else str(len(failures)) + ' CHECK(S) FAILED'}")
    for f in failures:
        print(f"  - {f}")
    return 1 if failures else 0


# pytest entry point
def test_scraper_coverage():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
