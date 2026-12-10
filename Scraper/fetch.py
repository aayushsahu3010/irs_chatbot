"""
Polite HTTP fetcher tuned for Indian govt websites.

Learned the hard way (documented so nobody "fixes" these — each line traces to a
real failure on a live crawl):
  * Custom permissive TLS: not just verify=False — old govt servers need LEGACY
    renegotiation (higher_education failed with UNSAFE_LEGACY_RENEGOTIATION_
    DISABLED) and ancient ciphers/TLS versions (siccg.gov.in, cgdme.in,
    enviscecb.org all timed out during handshake).
  * https -> http fallback: when https can't even connect/handshake, port 80
    often still answers on these servers.
  * Streaming download with a very large document cap: annual reports, SORs and
    the Economic Survey (386MB!) are exactly the RTI-valuable documents, and a
    flat 30MB cap rejected ~25 of them. HTML keeps a smaller cap.
  * Generous connect/read timeouts — cgculture.in simply takes forever.
  * Some sites (cg.gov.in) refuse non-Indian/datacenter IPs — run from the SDC VM.
  * robots.txt respected by default; broken/missing robots = allow-all.
  * Conditional GET (If-None-Match / If-Modified-Since) so re-runs are cheap.
  * Per-host politeness delay; honours robots crawl-delay up to a 10s cap.

Added because they were losing documents silently:
  * Referer header. A large share of govt download handlers 403 a PDF that is
    requested without the listing page as its Referer. The crawler passes the
    parent page, so a document fetched from a listing looks like a browser click.
  * Browser User-Agent escalation. On 403/406/401 the request is retried once
    with a normal desktop UA before being declared a failure — WAFs on several
    .gov.in hosts block by UA string alone, and the corpus was missing whole
    sections because of it. The escalation is REMEMBERED per host.
  * Retry-After is honoured on 429/503 instead of a blind sleep.
  * Every failure carries a machine-readable `kind` (http_4xx/http_5xx/tls/
    timeout/connection/dns/too_large/redirect_loop/…) so the run report can group
    "why couldn't this be scraped" without re-parsing exception text.
"""

from __future__ import annotations

import ssl
import threading
import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

UA = "CG-RTI-Corpus-Bot/0.2 (Chhattisgarh SDC; RTI assistant corpus; respectful crawler)"
# Used only as an escalation after a host rejects the honest UA (403/406/401).
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

MAX_BYTES = 100 * 1024 * 1024        # HTML/other cap — HTML this big is a trap
DOC_MAX_BYTES = 2 * 1024 * 1024 * 1024   # documents: no realistic govt PDF exceeds 2GB

# Set by run.py on Ctrl-C so in-flight retry sleeps abandon promptly instead of
# making an interrupt take minutes to land.
STOP = threading.Event()


def _sleep(seconds: float):
    """Interruptible sleep — returns early when a stop has been requested."""
    STOP.wait(timeout=seconds)


def _permissive_ssl_context() -> ssl.SSLContext:
    """No verification + legacy-server compatibility for ancient govt TLS stacks."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    # OP_LEGACY_SERVER_CONNECT: OpenSSL 3 refuses unpatched renegotiation by
    # default, which is exactly what old .gov.in boxes still do.
    ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    try:
        ctx.set_ciphers("DEFAULT@SECLEVEL=0")   # allow weak DH/RSA keys
    except ssl.SSLError:
        pass
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1
    except (ValueError, AttributeError):
        pass
    return ctx


def error_kind(err: str, status) -> str:
    """Bucket a failure into an actionable cause. One vocabulary, used by the run
    report, inspect_corpus and the retry logic, so 'why did this fail' is never a
    free-text grep."""
    e = (err or "").lower()
    if isinstance(status, int) and status >= 400:
        if status in (401, 403, 406):
            return "blocked"
        if status in (404, 410):
            return "not_found"
        if status == 429:
            return "rate_limited"
        return "http_5xx" if status >= 500 else "http_4xx"
    if "too large" in e:
        return "too_large"
    if "redirect" in e:
        return "redirect_loop"
    if "ssl" in e or "handshake" in e or "certificate" in e or "tlsv1" in e:
        return "tls"
    if "timeout" in e or "timed out" in e:
        return "timeout"
    if "nameresolution" in e or "name or service not known" in e or "getaddrinfo" in e:
        return "dns"
    if "connect" in e or "refused" in e or "unreachable" in e or "reset" in e:
        return "connection"
    if not e:
        return "unknown"
    return e.split(":")[0][:24].strip() or "other"


# Causes worth another attempt later; a 404 or a robots block never is.
TRANSIENT_KINDS = {"timeout", "connection", "tls", "http_5xx", "rate_limited",
                   "dns", "unknown", "redirect_loop"}


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: int = 0
    content: bytes = b""
    content_type: str = ""
    etag: str = ""
    last_modified: str = ""
    not_modified: bool = False
    error: str = ""
    error_kind: str = ""
    bytes_seen: int = 0
    elapsed: float = 0.0
    headers: dict = field(default_factory=dict)

    @property
    def disposition(self) -> str:
        return self.headers.get("content-disposition", "") if self.headers else ""


class Fetcher:
    def __init__(self, delay: float = 1.5, respect_robots: bool = True,
                 timeout: float = 60.0, attempts: int = 4):
        self.delay = delay
        self.respect_robots = respect_robots
        self.attempts = max(1, attempts)
        self.client = httpx.Client(
            verify=_permissive_ssl_context(),
            timeout=httpx.Timeout(timeout, connect=30.0, pool=60.0),
            follow_redirects=True,
            max_redirects=20,
            headers={"User-Agent": UA, "Accept-Language": "hi,en;q=0.8",
                     "Accept": "*/*"},
        )
        self._last_hit: dict[str, float] = {}
        self._robots: dict[str, object] = {}
        # Hosts that rejected the honest UA — every later request to them starts
        # with the browser UA instead of paying the 403 round trip again.
        self._browser_ua_hosts: set[str] = set()
        self._lock = threading.Lock()

    def close(self):
        try:
            self.client.close()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------- robots
    def _robots_for(self, host: str):
        if host in self._robots:
            return self._robots[host]
        rp = urllib.robotparser.RobotFileParser()
        parsed = None
        for scheme in ("https", "http"):
            try:
                resp = self.client.get(f"{scheme}://{host}/robots.txt",
                                       timeout=httpx.Timeout(20.0))
                if resp.status_code == 200 and resp.text.strip():
                    rp.parse(resp.text.splitlines())
                    parsed = rp
                    break
            except Exception:  # noqa: BLE001
                continue
        self._robots[host] = parsed      # None -> missing/broken -> allow all
        return parsed

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        host = urlsplit(url).netloc
        rp = self._robots_for(host)
        if rp is None:
            return True
        try:
            return rp.can_fetch(UA, url)
        except Exception:  # noqa: BLE001 — a malformed robots must not block a crawl
            return True

    def sitemaps_for(self, url: str) -> list[str]:
        """Sitemap URLs a host advertises in robots.txt, plus the conventional
        locations. Sitemaps routinely list pages that nothing on the site links
        to, so this is pure coverage."""
        parts = urlsplit(url)
        host, scheme = parts.netloc, parts.scheme or "https"
        out: list[str] = []
        rp = self._robots_for(host)
        if rp is not None:
            try:
                for sm in (rp.site_maps() or []):
                    out.append(sm)
            except Exception:  # noqa: BLE001
                pass
        for path in ("/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml",
                     "/sitemap.xml.gz", "/sitemap.php"):
            out.append(urljoin(f"{scheme}://{host}", path))
        seen, uniq = set(), []
        for u in out:
            if u not in seen:
                seen.add(u)
                uniq.append(u)
        return uniq

    # ------------------------------------------------------------- politeness
    def _polite(self, host: str):
        delay = self.delay
        rp = self._robots.get(host)
        if rp is not None:
            try:
                cd = rp.crawl_delay(UA)
                if cd:
                    delay = min(max(delay, float(cd)), 10.0)
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            elapsed = time.time() - self._last_hit.get(host, 0.0)
            wait = delay - elapsed
            self._last_hit[host] = time.time() + max(0.0, wait)
        if wait > 0:
            _sleep(wait)

    # ------------------------------------------------------------- fetch
    @staticmethod
    def _size_cap(url: str, content_type: str) -> int:
        """Documents get the big cap — annual reports/SORs/surveys run 30-400MB and
        are exactly the RTI-valuable files; HTML that big is a trap, not content."""
        ct = (content_type or "").lower()
        if ("pdf" in ct or "officedocument" in ct or "msword" in ct
                or "zip" in ct or "octet-stream" in ct):
            return DOC_MAX_BYTES
        import extract as _ex   # local import: extract imports nothing from here
        if _ex.doc_kind_for_url(url) or _ex.is_document_link(url):
            return DOC_MAX_BYTES
        return MAX_BYTES

    @staticmethod
    def _retry_after(resp) -> float:
        try:
            return min(float(resp.headers.get("retry-after", "")), 120.0)
        except (TypeError, ValueError):
            return 30.0

    def _headers_for(self, host: str, etag: str, last_modified: str,
                     referer: str, force_browser: bool) -> dict:
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        if referer:
            headers["Referer"] = referer
        if force_browser or host in self._browser_ua_hosts:
            headers["User-Agent"] = BROWSER_UA
            headers["Accept"] = ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                                 "application/pdf,*/*;q=0.8")
        return headers

    def get(self, url: str, etag: str = "", last_modified: str = "",
            referer: str = "", _no_fallback: bool = False,
            _force_browser: bool = False) -> FetchResult:
        host = urlsplit(url).netloc
        started = time.time()
        last_err = ""
        last_status = 0
        blocked = None      # (status, final_url, headers) from a UA-block, retried below

        for attempt in range(self.attempts):
            if STOP.is_set():
                return FetchResult(url=url, error="interrupted", error_kind="interrupted",
                                   elapsed=time.time() - started)
            headers = self._headers_for(host, etag, last_modified, referer, _force_browser)
            self._polite(host)
            try:
                with self.client.stream("GET", url, headers=headers) as resp:
                    last_status = resp.status_code
                    if resp.status_code == 304:
                        return FetchResult(url=url, final_url=str(resp.url), status=304,
                                           not_modified=True, headers=dict(resp.headers),
                                           elapsed=time.time() - started)
                    if resp.status_code in (429, 503):
                        last_err = f"HTTP {resp.status_code}"
                        _sleep(self._retry_after(resp))
                        continue
                    if resp.status_code in (401, 403, 406) and not _force_browser:
                        # WAF/UA block — escalate once to a browser UA and remember
                        # it. Recorded here and retried AFTER this response context
                        # closes, so the escalated request never runs while the
                        # blocked one still holds a pooled connection.
                        blocked = (resp.status_code, str(resp.url), dict(resp.headers))
                        break
                    if resp.status_code >= 500:
                        last_err = f"HTTP {resp.status_code}"
                        _sleep(2.0 * (attempt + 1))
                        continue
                    if resp.status_code >= 400:
                        return FetchResult(url=url, final_url=str(resp.url),
                                           status=resp.status_code,
                                           error=f"HTTP {resp.status_code}",
                                           error_kind=error_kind("", resp.status_code),
                                           headers=dict(resp.headers),
                                           elapsed=time.time() - started)

                    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                    cap = self._size_cap(str(resp.url), ctype)
                    body = bytearray()
                    for chunk in resp.iter_bytes(1 << 16):
                        body.extend(chunk)
                        if len(body) > cap:
                            return FetchResult(
                                url=url, final_url=str(resp.url), status=resp.status_code,
                                content_type=ctype, bytes_seen=len(body),
                                error=f"body too large (>{cap} bytes)",
                                error_kind="too_large", headers=dict(resp.headers),
                                elapsed=time.time() - started)
                    return FetchResult(
                        url=url, final_url=str(resp.url), status=resp.status_code,
                        content=bytes(body), content_type=ctype,
                        etag=resp.headers.get("etag", ""),
                        last_modified=resp.headers.get("last-modified", ""),
                        bytes_seen=len(body), headers=dict(resp.headers),
                        elapsed=time.time() - started,
                    )
            except httpx.TooManyRedirects as e:
                return FetchResult(url=url, error=f"redirect loop: {e}",
                                   error_kind="redirect_loop",
                                   elapsed=time.time() - started)
            except Exception as e:  # noqa: BLE001 — record, retry, move on
                last_err = f"{type(e).__name__}: {e}"
                _sleep(2.0 * (attempt + 1))

        # A UA block: retry once with a browser User-Agent, now that the blocked
        # response is fully closed. Hosts that need this are remembered, so later
        # URLs on the same host skip the wasted 403 round trip.
        if blocked is not None:
            status, final_url, headers = blocked
            with self._lock:
                self._browser_ua_hosts.add(host)
            alt = self.get(url, etag=etag, last_modified=last_modified,
                           referer=referer, _no_fallback=_no_fallback,
                           _force_browser=True)
            if not alt.error:
                return alt
            return FetchResult(url=url, final_url=final_url, status=status,
                               error=f"HTTP {status} (browser-UA retry also failed)",
                               error_kind="blocked", headers=headers,
                               elapsed=time.time() - started)

        # https failed at the transport level -> try plain http once; old govt
        # servers often still answer on port 80 when their TLS is unusable.
        if (not _no_fallback and url.startswith("https://")
                and error_kind(last_err, 0) in ("tls", "timeout", "connection", "dns")):
            alt = self.get("http://" + url[len("https://"):], etag=etag,
                           last_modified=last_modified, referer=referer,
                           _no_fallback=True, _force_browser=_force_browser)
            if not alt.error:
                return alt
        err = last_err or "retries exhausted"
        return FetchResult(url=url, status=last_status, error=err,
                           error_kind=error_kind(err, last_status),
                           elapsed=time.time() - started)

    def post_form(self, url: str, data: dict, referer: str = "") -> FetchResult:
        """POST a form (application/x-www-form-urlencoded) and return the HTML body.

        Used to replay ASP.NET GridView pagination and filter-dropdown postbacks —
        same politeness, permissive TLS and retry policy as get(), but never streams
        (a paginated listing page is small HTML, well under the HTML cap)."""
        host = urlsplit(url).netloc
        started = time.time()
        last_err = ""
        for attempt in range(self.attempts):
            if STOP.is_set():
                return FetchResult(url=url, error="interrupted", error_kind="interrupted")
            self._polite(host)
            headers = self._headers_for(host, "", "", referer or url, False)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            try:
                resp = self.client.post(url, data=data, headers=headers)
                if resp.status_code in (429, 503):
                    last_err = f"HTTP {resp.status_code}"
                    _sleep(self._retry_after(resp))
                    continue
                if resp.status_code >= 500:
                    last_err = f"HTTP {resp.status_code}"
                    _sleep(2.0 * (attempt + 1))
                    continue
                if resp.status_code >= 400:
                    return FetchResult(url=url, final_url=str(resp.url),
                                       status=resp.status_code,
                                       error=f"HTTP {resp.status_code}",
                                       error_kind=error_kind("", resp.status_code))
                body = resp.content
                if len(body) > MAX_BYTES:
                    return FetchResult(url=url, error=f"body too large (>{MAX_BYTES} bytes)",
                                       error_kind="too_large")
                ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                return FetchResult(url=url, final_url=str(resp.url), status=resp.status_code,
                                   content=body, content_type=ctype, bytes_seen=len(body),
                                   headers=dict(resp.headers),
                                   elapsed=time.time() - started)
            except Exception as e:  # noqa: BLE001 — record, retry, move on
                last_err = f"{type(e).__name__}: {e}"
                _sleep(2.0 * (attempt + 1))
        err = last_err or "post retries exhausted"
        return FetchResult(url=url, error=err, error_kind=error_kind(err, 0))
