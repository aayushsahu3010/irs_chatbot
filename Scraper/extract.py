"""
HTML -> plain text, link discovery, file-type classification.

THE SCRAPER DOES NOT READ DOCUMENT INTERIORS. There is deliberately no PDF text
extraction here: PyMuPDF on CG govt Hindi PDFs with broken font encodings returns
mojibake (measured on the live GAD corpus: 45 of 207 extracted files were junk
like "Effisrc $rFT gFIrq gvnff{"), and that garbage used to flow straight into the
vector store. PDFs are stored raw and their text comes from the real OCR pipeline
(core/01_preprocessing/ocr_scanned.py -> stage1 -> stage2), which is the only component that gets
to have an opinion about what is inside a PDF.

For HTML the single transformation is tag-stripping: remove the markup, keep the
text. Page chrome (script/style/noscript, header/footer/nav) is dropped because
otherwise a govt CMS repeats the same ~300-word nav block on every one of ~2000
pages and the retriever surfaces menus instead of content. That is a fixed,
auditable tag list — not a content-density model. Set KEEP_CHROME=True (or pass
--keep-chrome to run.py) to keep it.

LINK DISCOVERY IS DELIBERATELY AGGRESSIVE. A plain <a href> crawler loses
documents on govt CMSes in ways that leave no trace, so this module also reads
<iframe>/<embed>/<object>/<frame>/<area>, data-* URL attributes, onclick
window.open()/location.href handlers, <meta http-equiv=refresh>, and quoted
document paths inside inline <script> blocks. Each of those corresponds to a real
"the PDF is on the page but the crawler never saw it" case.

Raw bytes are always stored by the crawler, so extraction can be improved and
re-run later over corpus/raw/ without re-crawling.
"""

from __future__ import annotations

import base64
import gzip
import json
import re
import unicodedata
from urllib.parse import (parse_qsl, quote, unquote, urlencode, urljoin, urlsplit,
                          urlunsplit)

from bs4 import BeautifulSoup

# Tags whose *contents* are never page text. Always removed.
_NON_TEXT_TAGS = ["script", "style", "noscript", "template"]
# Site chrome — same on every page, so it drowns real content in the index.
_CHROME_TAGS = ["header", "footer", "nav"]

# Flipped by run.py --keep-chrome for the rare site whose content sits in a <nav>.
KEEP_CHROME = False

# Pure presentation/media assets. Never fetched — but every one is still ACCOUNTED
# FOR by the crawler (outcome skipped_asset) so "why isn't this in the corpus" always
# has an answer. Archives are deliberately NOT here: govt sites ship budget books and
# gazette bundles as .zip, so those are documents (below), stored raw.
SKIP_EXT = {".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".bmp", ".tif",
            ".tiff", ".css", ".js", ".mjs", ".map", ".exe", ".msi", ".dmg",
            ".mp3", ".mp4", ".avi", ".mkv", ".mov", ".wmv", ".flv", ".wav", ".ogg",
            ".woff", ".woff2", ".ttf", ".otf", ".eot", ".apk", ".swf"}

# Documents: fetched and stored RAW, never opened here.
DOC_EXT = {
    ".pdf": "pdf",
    ".doc": "doc", ".docx": "doc", ".rtf": "doc", ".odt": "doc",
    ".xls": "doc", ".xlsx": "doc", ".xlsm": "doc", ".ods": "doc", ".csv": "doc",
    ".ppt": "doc", ".pptx": "doc", ".odp": "doc",
    # NOT .txt — a plain-text file needs no extraction, so it is classified as
    # 'html' (tag-stripping is a no-op on it) and its text is stored directly.
    # Filing it as a document would store the bytes and never produce any text,
    # because nothing downstream of the scraper reads .txt documents.
    # Archives — CG budget documents and gazette bundles are published this way.
    # Stored raw; unpacking is the ingest's problem, not the scraper's.
    ".zip": "archive", ".rar": "archive", ".7z": "archive",
    ".tar": "archive", ".gz": "archive", ".tgz": "archive",
}

# URL shapes that serve a document WITHOUT a document extension — the single most
# common way a govt CMS hides a PDF from an extension-matching crawler
# (e.g. /writereaddata/Download.aspx?id=4471, /site/getfile?f=123).
# The separator class before the token allows `-`/`_` so `/file-download/<id>` and
# `/get_file/…` match as well as `/download/…` — CMS handlers are named both ways.
_DOC_URL_HINT = re.compile(
    r"(?:^|[/\-_])(?:download|downloads|getfile|get_file|viewfile|view_file|showfile|"
    r"show_file|fetchfile|openfile|attachment|attachments|filedownload|"
    r"downloadfile|docdownload|pdfview|viewpdf|readfile)"
    r"(?:[./?\-_]|$)", re.I)


def normalise_text(text: str) -> str:
    text = text.replace("\x00", "")
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def decode_html(body: bytes) -> str:
    """Decode a page body, honouring a declared charset before guessing.

    Govt CMSes still serve windows-1252 and ISO-8859-1 pages; decoding those as
    UTF-8 with errors='replace' silently shreds the text (and any Hindi in it).
    """
    head = body[:2048]
    for pat in (rb'charset=["\']?([\w\-]+)', rb'encoding=["\']([\w\-]+)["\']'):
        m = re.search(pat, head, re.I)
        if m:
            try:
                enc = m.group(1).decode("ascii", "ignore").strip().lower()
                if enc and enc not in ("utf-8", "utf8"):
                    return body.decode(enc)
            except (UnicodeDecodeError, LookupError):
                pass
            break
    for enc in ("utf-8", "cp1252"):
        try:
            return body.decode(enc)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace")


# A DATA table keeps its rows. Plain tag-stripping put every cell on its own line, so
# a row stopped being a row: on gad.cg.gov.in's officer list (S No. / name / post /
# email / mobile, mobile often empty) rows ran into each other — four lines for one
# row, five for the next — and a chunk could start mid-row, so the answer paired names
# with the wrong posts ("Gariaband collector?" answered with Raigarh's). Each data
# table becomes a Markdown table — one line per row, header first — which
# core/chunk_builder.py already chunks row by row with the header repeated.
# Layout tables (a CMS laying out the page) are left to plain text: a table that holds
# another table, is not a grid, or whose cells are page sections.
_MAX_TABLE_CELL_AVG = 200      # characters; above this the "cells" are page sections
_MAX_COLSPAN = 20


def _cell(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).replace("|", "/").strip()


def table_to_markdown(table) -> str | None:
    """The table as Markdown rows, or None when it is a layout table."""
    if table.find("table") is not None:
        return None
    rows = []
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells:
            continue
        row = []
        for c in cells:
            row.append(_cell(c))
            span = str(c.get("colspan") or "1").strip()
            row.extend([""] * (min(int(span), _MAX_COLSPAN) - 1 if span.isdigit() and int(span) > 1 else 0))
        if any(row):
            rows.append(row)
    if len(rows) < 2:
        return None
    width = max(len(r) for r in rows)
    if width < 2:
        return None
    n_cells = sum(len(r) for r in rows)
    if sum(len(v) for r in rows for v in r) / max(1, n_cells) > _MAX_TABLE_CELL_AVG:
        return None
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


def html_to_text(body: bytes) -> str:
    """Strip the markup, keep the text — data tables as Markdown rows (above). No
    main-content model, no summarising."""
    soup = BeautifulSoup(decode_html(body), "html.parser")
    drop = _NON_TEXT_TAGS if KEEP_CHROME else _NON_TEXT_TAGS + _CHROME_TAGS
    for tag in soup(drop):
        tag.decompose()
    # innermost first: a data table inside a layout table is converted, the layout
    # table around it then holds no table and is checked on its own
    for table in reversed(soup.find_all("table")):
        md = table_to_markdown(table)
        if md:
            table.replace_with(soup.new_string(f"\n\n{md}\n\n"))
    return normalise_text(soup.get_text("\n"))


def html_title(body: bytes) -> str:
    soup = BeautifulSoup(decode_html(body), "html.parser")
    return normalise_text(soup.title.get_text()) if soup.title else ""


# ── link discovery ───────────────────────────────────────────────────────────
# Elements that carry a URL. Every one of these has been observed carrying a
# document link on a .gov.in site.
_URL_ATTRS = [
    ("a", "href"), ("area", "href"), ("iframe", "src"), ("frame", "src"),
    ("embed", "src"), ("object", "data"), ("form", "action"),
    ("source", "src"), ("track", "src"),
]
# data-* attributes used by JS listing widgets to hold the real target.
_DATA_URL_ATTRS = ("data-href", "data-url", "data-link", "data-file", "data-src",
                   "data-pdf", "data-download", "data-doc", "data-path",
                   "data-target-url")
# onclick="window.open('…')" / onclick="location.href='…'" / "document.location=…"
_JS_NAV_RE = re.compile(
    r"(?:window\.open|location\.href\s*=|location\.replace|document\.location\s*=|"
    r"window\.location\s*=|window\.location\.href\s*=)\s*\(?\s*['\"]([^'\"]{2,600})['\"]",
    re.I)
# A quoted string anywhere in inline JS that names a document file. Restricted to
# document extensions on purpose: anything looser harvests template fragments.
_JS_DOC_RE = re.compile(
    r"['\"]([^'\"\s<>]{2,600}?\.(?:pdf|docx?|xlsx?|xlsm|pptx?|odt|ods|odp|rtf|csv|zip|rar|7z)"
    r"(?:\?[^'\"\s<>]{0,200})?)['\"]",
    re.I)
_META_REFRESH_RE = re.compile(r"url\s*=\s*['\"]?([^'\";]+)", re.I)
# AJAX endpoints declared in inline JS. On an AJAX-shell CMS the visible page is
# chrome only and EVERY listing — notifications, tenders, projects — arrives from
# one of these. chips.gov.in is exactly this: 51KB of HTML yielding 975 characters
# of text, with seven `$.ajax({url: …})` endpoints holding the actual content.
# Without harvesting these, such a site crawls to ~50 URLs and looks "small"
# rather than "unread".
_JS_AJAX_RE = re.compile(
    r"""(?:\burl\s*:\s*|\bfetch\(\s*|\baxios\s*\.\s*\w+\(\s*|"""
    r"""\$\s*\.\s*(?:get|post|getJSON)\(\s*|\.load\(\s*)"""
    r"""['\"]([^'\"\s]{2,400})['\"]""",
    re.I)

_BAD_SCHEME = ("mailto:", "tel:", "javascript:", "data:", "about:", "sms:",
               "whatsapp:", "ftp:", "file:", "#")


def _clean(base_url: str, href: str) -> str | None:
    href = (href or "").strip().replace("\n", "").replace("\t", "").replace("\r", "")
    if not href or href.lower().startswith(_BAD_SCHEME):
        return None
    try:
        absu = urljoin(base_url, href)
    except ValueError:
        return None
    if not absu.startswith(("http://", "https://")):
        return None
    return absu.split("#")[0]


def extract_links(body: bytes, base_url: str) -> list[str]:
    """Every URL this page points at, from anchors AND from the places govt CMSes
    hide document links (frames, data-* attributes, JS handlers, inline scripts,
    meta refresh). De-duplicated, order preserved.

    Order preserved matters: it keeps the crawl frontier in page order, so a
    listing page's documents are fetched in the order a human would read them.
    """
    html = decode_html(body)
    soup = BeautifulSoup(html, "html.parser")
    out: list[str] = []
    seen: set[str] = set()

    def add(href):
        u = _clean(base_url, href) if href else None
        if u and u not in seen:
            seen.add(u)
            out.append(u)

    for tag, attr in _URL_ATTRS:
        for el in soup.find_all(tag):
            val = el.get(attr)
            if val:
                add(val)

    # data-* URL carriers and inline JS navigation, on ANY element.
    for el in soup.find_all(True):
        attrs = el.attrs
        for attr in _DATA_URL_ATTRS:
            val = attrs.get(attr)
            if isinstance(val, str) and ("/" in val or "." in val):
                add(val)
        for attr in ("onclick", "onchange", "onmousedown"):
            handler = attrs.get(attr)
            if isinstance(handler, str) and handler:
                for m in _JS_NAV_RE.finditer(handler):
                    add(m.group(1))
                for m in _JS_DOC_RE.finditer(handler):
                    add(m.group(1))

    # <meta http-equiv="refresh" content="0;url=…">
    for meta in soup.find_all("meta"):
        if (meta.get("http-equiv") or "").lower() == "refresh":
            m = _META_REFRESH_RE.search(meta.get("content") or "")
            if m:
                add(m.group(1))

    # Inline <script>: document-looking strings, navigation calls, and AJAX
    # endpoints. Everything else in a script is ignored — anything looser harvests
    # template fragments (`${locale}/notification/${id}`) that are not URLs.
    for script in soup.find_all("script"):
        text = script.string or script.get_text() or ""
        if not text:
            continue
        for m in _JS_DOC_RE.finditer(text):
            add(m.group(1))
        for m in _JS_NAV_RE.finditer(text):
            add(m.group(1))
        for m in _JS_AJAX_RE.finditer(text):
            cand = m.group(1)
            # Only things that are actually addressable: absolute URLs or rooted
            # paths. Skips `url: "#"`, CSS values, and template placeholders.
            if (cand.startswith(("http://", "https://", "/", "./", "../"))
                    and "${" not in cand and "{{" not in cand):
                add(cand)

    return out


_ROW_JUNK = re.compile(r"^(?:download|view|open|click here|pdf|डाउनलोड|देखें|\d{1,4}\.?)$", re.I)


def _cell_text(el) -> str:
    return normalise_text(el.get_text(" ", strip=True))[:600]


def _header_for(tr):
    """The header cells of the table this row belongs to: the nearest earlier row of
    the same table made of <th> cells (or a first row of short labels)."""
    table = tr.find_parent("table")
    if table is None:
        return []
    rows = [r for r in table.find_all("tr") if r.find_parent("table") is table]
    for r in rows:
        if r is tr:
            break
        cells = r.find_all(["th", "td"], recursive=False) or r.find_all(["th", "td"])
        if r.find("th") and cells:
            return [_cell_text(c) for c in cells]
    return []


def extract_link_rows(body: bytes, base_url: str) -> list[dict]:
    """The listing context of every DOCUMENT link on a page — what the department
    itself wrote about that file: its subject line, order number, date, category.

    {"url", "anchor", "cells", "headers", "text"} per link. A link inside a table
    row gets that row's cells and the table's header cells (so a later reader can
    pick the "विषय"/"Subject" column); a link in a list item or paragraph gets that
    element's text. Order preserved; one entry per (url, row).
    """
    html = decode_html(body)
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        u = _clean(base_url, a.get("href"))
        if not u or not is_document_link(u):
            continue
        anchor = _cell_text(a)
        tr = a.find_parent("tr")
        if tr is not None:
            cells = [_cell_text(c) for c in (tr.find_all(["td", "th"], recursive=False)
                                             or tr.find_all(["td", "th"]))]
            headers = _header_for(tr)
            text = " | ".join(c for c in cells if c)
        else:
            box = a.find_parent(["li", "p", "div"]) or a.parent
            cells, headers = [], []
            text = _cell_text(box) if box is not None else anchor
        if not text and (not anchor or _ROW_JUNK.match(anchor)):
            continue
        key = (u, text)
        if key in seen:
            continue
        seen.add(key)
        rec = {"url": u, "anchor": anchor, "cells": cells, "headers": headers, "text": text[:1500]}
        if len(text) > 300 or (not headers and not _is_label(anchor)):
            # A layout table puts a whole page section in one "row", and a link that
            # reads "Hindi" / "Download" / a date says nothing by itself: keep the
            # text that names it too — its own list item, or the label just before it
            # ("2. अध्याय- 2  Hindi").
            rec["near"] = _near_text(a, anchor)
        out.append(rec)
    return out


_LABEL_JUNK = re.compile(r"^(?:hindi|english|हिंदी|हिन्दी|अंग्रेजी|download|view|open|pdf|click here|here|"
                         r"more|read more|new|डाउनलोड|देखें|[\d\s./()|:,-]+)$", re.I)


def _is_label(s: str) -> bool:
    return (len(s) >= 4 and len(re.findall(r"[A-Za-zऀ-ॿ]", s)) >= 3
            and not _LABEL_JUNK.match(s))


def _near_text(a, anchor: str) -> str:
    """What names this link inside a layout table: the link text when it says
    something ("Rules And Act"); its own small list item / cell when that adds to
    it; and when the link text says nothing ("Hindi", a date), the nearest real
    label before it ("2. अध्याय- 2", "2. कार्यकाल वृद्धि संशोधन")."""
    if _is_label(anchor):
        for el in a.parents:
            if el.name in ("li", "p", "td", "dd"):
                t = _cell_text(el)
                if len(anchor) + 3 < len(t) <= 200:
                    return t
                break
        return anchor
    for s in a.find_all_previous(string=True, limit=60):
        if s.parent is not None and s.parent.name in ("script", "style", "noscript"):
            continue
        s = normalise_text(str(s)).strip()
        if _is_label(s):
            return f"{s[-160:]} {anchor}".strip()
    return anchor


def url_ext(url: str) -> str:
    """Extension of the URL PATH (query stripped), lowercased, '' when absent."""
    path = urlsplit(url).path.lower()
    tail = unquote(path.rsplit("/", 1)[-1])
    return "." + tail.rsplit(".", 1)[-1] if "." in tail else ""


def is_skippable_asset(url: str) -> bool:
    """A presentation asset (image/css/js/font/media) — never fetched."""
    return url_ext(url) in SKIP_EXT


_DOC_EXT_IN_QUERY = re.compile(
    r"\.(?:pdf|docx?|xlsx?|xlsm|pptx?|odt|ods|odp|rtf|csv|zip|rar|7z)(?:[&=]|$)", re.I)


def is_document_link(url: str) -> bool:
    """A link to a downloadable document — a crawl LEAF. These are terminal (no
    onward links), so following one never grows the frontier, which is why the
    crawler follows them regardless of depth AND regardless of deny patterns.

    Matches three shapes, all seen live on CG sites:
      /budget/2024.pdf                       extension on the path
      /files/view?f=circular.pdf             extension inside the query string
      /writereaddata/Download.aspx?id=4471   a download handler with no extension
    """
    if is_strict_document_link(url):
        return True
    return bool(_DOC_URL_HINT.search(unquote(urlsplit(url).path)))


def is_strict_document_link(url: str) -> bool:
    """A link that NAMES a document file — extension on the path, or a document
    extension inside the query string. No handler-path guessing.

    The crawler uses this (not the looser is_document_link) to decide whether to
    fetch something OFF-DOMAIN. The `/download…` path heuristic is right often
    enough on the department's own host, where a wrong guess costs one fetch we
    would have made anyway — but off-domain it drags in unrelated sites: the
    accessibility footer on finance.cg.gov.in links screen-reader vendors at
    `.../Downloads/JAWS`, and a loose match pulled those into the corpus.
    """
    if url_ext(url) in DOC_EXT:
        return True
    parts = urlsplit(url)
    return bool(parts.query and _DOC_EXT_IN_QUERY.search(unquote(parts.query)))


def doc_kind_for_url(url: str) -> str:
    """'pdf' | 'doc' | 'archive' | '' from the URL alone (pre-fetch guess)."""
    return DOC_EXT.get(url_ext(url), "")


# ── ASP.NET WebForms postback machinery ──────────────────────────────────────
# Govt sites (e.g. gad.cg.gov.in circular archives, finance.cg.gov.in year filters)
# list documents in a GridView. Pages 2..N are NOT links — they are
# `__doPostBack('<grid>','Page$N')` calls driven by a form POST carrying the page's
# __VIEWSTATE, so a plain href-following crawler only ever sees page 1 of the
# CURRENT filter selection. These helpers let the crawler replay both the pager and
# the filter dropdowns itself.
_PAGER_RE = re.compile(r"__doPostBack\(\s*'([^']+)'\s*,\s*'(Page\$[^']+)'\s*\)")
_POSTBACK_RE = re.compile(r"__doPostBack\(\s*'([^']*)'\s*,\s*'([^']*)'\s*\)")


def find_aspx_pagers(body: bytes) -> dict[str, set[str]]:
    """Map each GridView postback target -> the set of Page$… arguments it exposes
    on THIS page (e.g. {'ctl00$…$GridView1': {'Page$2','Page$3',…}}). Empty when the
    page has no such pager. BeautifulSoup decodes the &#39; entities for us."""
    soup = BeautifulSoup(decode_html(body), "html.parser")
    pagers: dict[str, set[str]] = {}
    for a in soup.find_all("a", href=True):
        m = _PAGER_RE.search(a["href"])
        if m:
            pagers.setdefault(m.group(1), set()).add(m.group(2))
    return pagers


def find_autopostback_selects(body: bytes) -> dict[str, list[str]]:
    """Filter dropdowns that reload the listing on change (year / category / district):
    {select_name: [option values]}.

    These are why a listing page can look complete and still be mostly missing — the
    grid only ever renders ONE selection, and its pager only pages within that
    selection. The crawler replays every option (see crawler._walk_aspx_filters).
    """
    soup = BeautifulSoup(decode_html(body), "html.parser")
    out: dict[str, list[str]] = {}
    for sel in soup.find_all("select"):
        name = sel.get("name")
        if not name:
            continue
        onchange = sel.get("onchange") or ""
        if "__doPostBack" not in onchange and "submit" not in onchange.lower():
            continue
        values, seen = [], set()
        for opt in sel.find_all("option"):
            val = opt.get("value") if opt.has_attr("value") else opt.get_text(strip=True)
            val = (val or "").strip()
            # "-Select-" style placeholders carry no rows.
            if not val or val in seen or val in ("0", "-1"):
                continue
            seen.add(val)
            values.append(val)
        if len(values) > 1:
            out[name] = values
    return out


def aspx_form_state(body: bytes):
    """The hidden form state (__VIEWSTATE, __EVENTVALIDATION, …) plus every input's
    and select's current value, needed to POST a valid WebForms postback. Selects
    are included so a language/year dropdown keeps its current value across the
    postback instead of silently resetting. Returns None if this is not a WebForms
    page (no __VIEWSTATE)."""
    soup = BeautifulSoup(decode_html(body), "html.parser")
    if not soup.find("input", attrs={"name": "__VIEWSTATE"}):
        return None
    state: dict[str, str] = {}
    for inp in soup.find_all("input"):
        name = inp.get("name")
        if not name:
            continue
        itype = (inp.get("type") or "text").lower()
        if itype in ("checkbox", "radio") and inp.get("checked") is None:
            continue
        if itype in ("submit", "button", "image", "file"):
            continue
        state[name] = inp.get("value") or ""
    for sel in soup.find_all("select"):
        name = sel.get("name")
        if not name:
            continue
        opt = sel.find("option", selected=True) or sel.find("option")
        state[name] = (opt.get("value") if opt and opt.has_attr("value")
                       else (opt.get_text(strip=True) if opt else "")) or ""
    return state


# Specific phrases only — bare "अधिक"/"more" is far too common in body text and
# false-flags most Hindi pages.
_LOAD_MORE_RE = re.compile(r"load\s*more|show\s*more|view\s*more|और\s*देखें|और\s*पढ़ें", re.I)
# Frameworks whose content only exists after JS runs. A page with one of these and
# almost no text is not "empty" — it is UNSCRAPABLE BY THIS CRAWLER, and that
# distinction is the difference between a silent gap and an actionable log line.
_SPA_RE = re.compile(r"__NEXT_DATA__|ng-app|ng-version|data-reactroot|__NUXT__|"
                     r"window\.__INITIAL_STATE__|v-cloak|id=[\"']root[\"']", re.I)


def dynamic_signals(body: bytes, text: str = "") -> list[str]:
    """Signals that a page hides content behind mechanisms a plain crawler can't
    follow — recorded per page so coverage gaps are auditable AFTER a crawl:
      aspx_pager       GridView pagination (handled — informational)
      dropdown_filter  AutoPostBack <select> (year/category) (handled — informational)
      postback_nonpage other __doPostBack controls (tabs / other grids)
      load_more        AJAX 'load more' button (infinite scroll)
      iframe           embedded document/listing (followed, but worth knowing)
      js_rendered      SPA shell — real content needs a browser we do not have
      empty_text       fetched fine but yielded almost no text
    Cheap regex/DOM checks; read back with `inspect_corpus.py coverage`."""
    html = decode_html(body)
    soup = BeautifulSoup(html, "html.parser")
    sig: list[str] = []
    if find_aspx_pagers(body):
        sig.append("aspx_pager")
    for sel in soup.find_all("select"):
        if "__doPostBack" in (sel.get("onchange") or ""):
            sig.append("dropdown_filter")
            break
    posts = _POSTBACK_RE.findall(html)
    if any(arg and not arg.startswith("Page$") for _t, arg in posts):
        sig.append("postback_nonpage")
    if _LOAD_MORE_RE.search(soup.get_text(" ")):
        sig.append("load_more")
    if soup.find("iframe", src=True):
        sig.append("iframe")
    # "Fetched fine but unread" detection. An absolute character floor is not
    # enough: an AJAX-shell page carries its nav/footer chrome as real text, so it
    # clears any small threshold while containing none of its actual content.
    # The giveaway is the RATIO — chips.gov.in returns 51KB of HTML for 975
    # characters of text (1.9%) because the notices, tenders and projects all
    # arrive later over AJAX.
    body_text = (text or "").strip()
    ratio = len(body_text) / max(1, len(html))
    if len(body_text) < 200:
        sig.append("empty_text")
    if _SPA_RE.search(html) and len(body_text) < 200:
        sig.append("js_rendered")
    elif len(html) > 5000 and ratio < 0.05:
        # Lots of markup, almost no text. If it also declares AJAX endpoints, the
        # content is definitively elsewhere; otherwise flag it as thin for review.
        sig.append("ajax_shell" if _JS_AJAX_RE.search(html) else "thin_text")
    return sorted(set(sig))


# ── JSON (AJAX) payloads ─────────────────────────────────────────────────────
# An AJAX-shell CMS serves its real content as JSON. Those payloads are documents
# in their own right (a notice board, a tender list) AND a link source: they carry
# the ids and file paths the client-side templates turn into detail-page URLs and
# PDF downloads. Treating them as opaque blobs loses both.
_JSON_URLISH = re.compile(r"^(?:https?://|/|\./)\S+$|^\S+\.(?:pdf|docx?|xlsx?|pptx?|zip)$",
                          re.I)


def _walk_json(node, on_string):
    """Depth-first over a decoded JSON document, calling on_string for every string
    value (dict keys are structure, not content, so they are skipped)."""
    stack = [node]
    seen = 0
    while stack and seen < 200_000:
        cur = stack.pop()
        seen += 1
        if isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
        elif isinstance(cur, str):
            on_string(cur)


def decode_json(body: bytes):
    """Parsed JSON, or None when the body is not JSON."""
    try:
        return json.loads(decode_html(body))
    except (ValueError, TypeError):
        return None


def attachment_url(template: str, rel_path: str) -> str:
    """Build a download URL from a JSON attachment path using a source's template.

    Needed because a JSON payload's `attachment_url` is often a bare storage path
    (`Tenders/2026-08-03/file_….pdf`) that resolves against nothing — the site's
    JS builds the real URL. chips.gov.in renders
    `href="/file-download/${btoa(file)}"`, i.e. the path base64-encoded, and no
    amount of urljoin will ever produce that. Declaring the shape per source in
    sources.yaml keeps the rule with the site it describes.

    Placeholders: {base64} {path} {quoted}
    """
    return (template
            .replace("{base64}", base64.b64encode(rel_path.encode("utf-8")).decode("ascii"))
            .replace("{quoted}", quote(rel_path, safe="/"))
            .replace("{path}", rel_path))


def json_links(body: bytes, base_url: str, attachment_template: str = "") -> list:
    """Every addressable URL inside a JSON payload — absolute URLs, rooted paths,
    and bare document filenames. This is how a PDF referenced only from an AJAX
    response ever becomes reachable."""
    data = decode_json(body)
    if data is None:
        return []
    out, seen = [], set()

    def emit(u):
        if u and u not in seen:
            seen.add(u)
            out.append(u)

    def take(s: str):
        s = s.strip()
        if not s or len(s) > 600 or not _JSON_URLISH.match(s):
            return
        # A bare relative storage path with a document extension: resolve it with
        # the source's declared template, because urljoin against the AJAX
        # endpoint would invent a URL that 404s.
        if (attachment_template and not s.startswith(("http://", "https://", "/"))
                and url_ext(s) in DOC_EXT):
            emit(_clean(base_url, attachment_url(attachment_template, s)))
            return
        emit(_clean(base_url, s))

    _walk_json(data, take)
    for u in json_pagination_links(data, base_url):
        emit(u)
    # Embedded HTML fragments are common in these payloads ("description": "<p>…")
    # and carry their own links.
    frag = []
    _walk_json(data, lambda s: frag.append(s) if "<a " in s or "href=" in s else None)
    for html in frag[:200]:
        for u in extract_links(html.encode("utf-8", "replace"), base_url):
            if u not in seen:
                seen.add(u)
                out.append(u)
    return out


# Cap so a server reporting a nonsense last_page cannot generate URLs forever.
MAX_JSON_PAGES = 2000


def json_pagination_links(data, current_url: str) -> list:
    """Next-page URLs implied by a JSON payload's pagination metadata.

    This is the silent-truncation bug in JSON form: an AJAX archive returns page 1
    and says `last_page: 9`, and a crawler that only reads the rows it was handed
    stores a ninth of the archive while looking complete. Handles the two shapes
    govt/Laravel APIs actually use — an explicit `next_page_url`, and a
    `{current_page, last_page}` block (under any key) that is turned into
    ?page=N links.
    """
    out: list = []
    if not isinstance(data, (dict, list)):
        return out
    seen_pages: set = set()

    def consider(node):
        if not isinstance(node, dict):
            return
        nxt = node.get("next_page_url") or node.get("next")
        if isinstance(nxt, str) and nxt.startswith(("http://", "https://", "/")):
            out.append(nxt)
        try:
            cur = int(node.get("current_page"))
            last = int(node.get("last_page"))
        except (TypeError, ValueError):
            return
        if not (1 <= cur <= last):
            return
        parts = urlsplit(current_url)
        q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() != "page"]
        for p in range(cur + 1, min(last, cur + MAX_JSON_PAGES) + 1):
            if p in seen_pages:
                continue
            seen_pages.add(p)
            out.append(urlunsplit((parts.scheme, parts.netloc, parts.path,
                                   urlencode(q + [("page", str(p))]), "")))

    consider(data if isinstance(data, dict) else {})
    if isinstance(data, dict):
        for v in data.values():
            consider(v)
    return out


def json_to_text(body: bytes) -> str:
    """Readable text from a JSON payload: its string values, de-duplicated, in
    document order, with any embedded HTML tag-stripped. Storing the raw JSON
    instead would put escapes and field names into the retriever."""
    data = decode_json(body)
    if data is None:
        return ""
    parts, seen = [], set()

    def take(s: str):
        s = s.strip()
        if not s or s in seen or _JSON_URLISH.match(s):
            return
        seen.add(s)
        if "<" in s and ">" in s:
            s = BeautifulSoup(s, "html.parser").get_text(" ").strip()
        if s:
            parts.append(s)

    _walk_json(data, take)
    return normalise_text("\n".join(parts))


# ── sitemaps ─────────────────────────────────────────────────────────────────
_LOC_RE = re.compile(rb"<loc>\s*(.*?)\s*</loc>", re.I | re.S)


def parse_sitemap(body: bytes):
    """(urls, is_index) from a sitemap.xml / sitemap_index.xml body.

    Sitemaps are the cheapest way to find pages nothing links to — orphan PDF
    listings are a real pattern on govt CMSes. Gzip is transparently handled
    because many servers serve sitemap.xml.gz without a Content-Encoding header.
    Regex rather than an XML parser on purpose: govt sitemaps are frequently
    malformed, and a strict parser would drop the whole file over one bad byte.
    """
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except OSError:
            return [], False
    is_index = b"<sitemapindex" in body[:4000].lower()
    urls = []
    for m in _LOC_RE.finditer(body):
        try:
            u = m.group(1).decode("utf-8", "replace").strip()
        except Exception:  # noqa: BLE001
            continue
        u = u.replace("&amp;", "&")
        if u.startswith(("http://", "https://")):
            urls.append(u)
    return urls, is_index


def content_fingerprint(text: str) -> str:
    """Text reduced to what MATTERS for change detection.

    Govt pages carry per-request noise — observed live on chips.gov.in: a visitor
    counter whose value increments every hit. Hashing the full text would mark
    every page 'changed' on every run. So the change-detection hash skips
    numeric-only lines (counters) and obvious hit-counter labels; the stored
    .txt still keeps the full text. HTML only — PDFs key change detection off
    their raw bytes, since the scraper never looks inside them.
    """
    kept = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"[\d,.\s]+", s):          # bare number(s) -> counter
            continue
        if re.fullmatch(r"(visitors?|hits?|views?|आगंतुक|विज़िटर)\s*[:\-]?\s*[\d,]*",
                        s, re.I):
            continue
        kept.append(s)
    return "\n".join(kept)


def guess_lang(text: str) -> str:
    if not text:
        return ""
    sample = text[:4000]
    dev = sum(1 for ch in sample if "ऀ" <= ch <= "ॿ")
    letters = sum(1 for ch in sample if ch.isalpha())
    if not letters:
        return ""
    ratio = dev / letters
    if ratio > 0.6:
        return "hi"
    if ratio > 0.1:
        return "mixed"
    return "en"


# Magic-byte signatures, checked when headers and extension both lie (a govt
# download handler that returns Content-Type: text/html for a PDF is routine).
_MAGIC = [
    (b"%PDF-", "pdf"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "doc"),   # legacy OLE2 .doc/.xls/.ppt
    (b"{\\rtf", "doc"),
    (b"Rar!\x1a\x07", "archive"),
    (b"7z\xbc\xaf\x27\x1c", "archive"),
    (b"\x1f\x8b", "archive"),                       # gzip
]

_DISPOSITION_RE = re.compile(r"filename\*?=(?:UTF-8''|\"|')?([^\";']+)", re.I)


def classify(content_type: str, url: str, body: bytes, disposition: str = "") -> str:
    """'html' | 'pdf' | 'doc' | 'archive' | 'other' — from magic bytes, headers,
    Content-Disposition filename and extension, in that order of trust.

    Magic bytes come FIRST because govt download handlers routinely mislabel:
    a PDF served as text/html from /Download.aspx?id=99 used to be tag-stripped
    into garbage text and indexed as a web page. Header/extension are the
    fallbacks when the body has no signature.

    Note this never returns 'pdf_scanned': deciding whether a PDF needs OCR means
    reading it, which is the ingest's job (core/01_preprocessing/ocr_scanned.py), not the scraper's.
    """
    head = body[:16]
    for sig, kind in _MAGIC:
        if head.startswith(sig):
            return kind
    if head.startswith(b"PK\x03\x04"):
        # A ZIP signature is ambiguous — docx/xlsx/pptx are zips too.
        ext = url_ext(url)
        return DOC_EXT.get(ext, "archive")

    ct = (content_type or "").lower()
    if "pdf" in ct:
        return "pdf"
    if any(k in ct for k in ("msword", "officedocument", "ms-excel", "ms-powerpoint",
                             "opendocument", "rtf", "csv")):
        return "doc"
    if any(k in ct for k in ("zip", "x-rar", "x-7z", "x-tar", "gzip")):
        return "archive"

    # Content-Disposition names the real file when the URL does not.
    if disposition:
        m = _DISPOSITION_RE.search(disposition)
        if m:
            name = unquote(m.group(1)).lower()
            ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
            if ext in DOC_EXT:
                return DOC_EXT[ext]

    ext = url_ext(url)
    if ext in DOC_EXT:
        return DOC_EXT[ext]
    # JSON gets its own kind: on an AJAX-shell CMS these payloads ARE the content,
    # and they need JSON-aware text/link extraction rather than tag-stripping.
    if "json" in ct or ext == ".json":
        return "json"
    if "html" in ct or "xml" in ct or ct.startswith("text/"):
        return "html"
    if ext in ("", ".html", ".htm", ".php", ".aspx", ".asp", ".jsp", ".cfm", ".do"):
        return "html"
    return "other"


def disposition_filename(disposition: str) -> str:
    """The filename a server declares in Content-Disposition ('' when absent).
    Used as the stored title for download-handler URLs that carry no filename."""
    if not disposition:
        return ""
    m = _DISPOSITION_RE.search(disposition)
    return unquote(m.group(1)).strip()[:200] if m else ""
