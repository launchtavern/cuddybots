#!/usr/bin/env python3
"""
Cuddybots v2.1.2: Headless Browser (Edge/Chrome), HTML Table/Product Extractor,
and Pure-Python Rich File Extractors (.xlsx, .pdf, .csv/.tsv, images).
Pure Python 3 stdlib (zero external dependencies; uses optional pypdf/fitz if present).
Security invariants:
  - Read-only public http:// and https:// browsing only (enforces caller's SSRF check_public_url).
  - Ephemeral incognito temp profile cleaned up immediately (no saved logins/cookies).
  - No form submissions, no purchases, no captcha/Turnstile/bot-shield bypasses.
  - All Windows subprocesses use CREATE_NO_WINDOW (zero flashing console windows).
"""
import csv
import html
import io
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path

NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def find_browser_exe() -> str:
    """Locate preinstalled Edge or Chrome for headless DOM rendering."""
    env_browser = (os.environ.get("BOT_STUDIO_BROWSER_EXE") or "").strip()
    if env_browser and Path(env_browser).is_file():
        return env_browser
    if os.name == "nt":
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
        ]
        for c in candidates:
            if c and Path(c).is_file():
                return c
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "msedge", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return ""


class _RichHTMLParser(HTMLParser):
    """Extracts title, meta description, JSON-LD, headings, tables, links, and readable text."""

    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.skip_depth = 0
        self.in_title = False
        self.in_jsonld = False
        self.jsonld_buf = []
        self.jsonld_blobs = []
        self.title_parts = []
        self.meta_desc = ""
        self.text_parts = []
        self.links = []
        self._cur_href = None
        self._cur_link_text = []
        # Table extraction
        self.tables = []
        self._in_table = False
        self._cur_table = []
        self._cur_row = None
        self._cur_cell = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = dict(attrs)
        if t == "script":
            stype = (ad.get("type") or "").lower()
            if "ld+json" in stype:
                self.in_jsonld = True
                self.jsonld_buf = []
            else:
                self.skip_depth += 1
            return
        if t in ("style", "noscript", "svg", "template"):
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if t == "title":
            self.in_title = True
        elif t == "meta":
            name = (ad.get("name") or ad.get("property") or "").lower()
            if name in ("description", "og:description") and not self.meta_desc:
                self.meta_desc = (ad.get("content") or "").strip()
        elif t == "a":
            href = (ad.get("href") or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
                self._cur_href = urllib.parse.urljoin(self.base_url, href)
                self._cur_link_text = []
        elif t == "table":
            self._in_table = True
            self._cur_table = []
        elif t == "tr" and self._in_table:
            self._cur_row = []
        elif t in ("td", "th") and self._in_table and self._cur_row is not None:
            self._cur_cell = []
        if t in ("p", "div", "li", "h1", "h2", "h3", "h4", "br", "tr", "section", "article", "header", "footer"):
            self.text_parts.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "script":
            if self.in_jsonld:
                self.in_jsonld = False
                raw = "".join(self.jsonld_buf).strip()
                if raw:
                    try:
                        self.jsonld_blobs.append(json.loads(raw))
                    except Exception:
                        pass
            elif self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if t in ("style", "noscript", "svg", "template"):
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if t == "title":
            self.in_title = False
        elif t == "a" and self._cur_href:
            label = re.sub(r"\s+", " ", "".join(self._cur_link_text)).strip()
            if label and len(self.links) < 120:
                self.links.append((label[:100], self._cur_href))
            self._cur_href = None
            self._cur_link_text = []
        elif t in ("td", "th") and self._in_table and self._cur_cell is not None:
            cell_txt = re.sub(r"\s+", " ", "".join(self._cur_cell)).strip()
            if self._cur_row is not None:
                self._cur_row.append(cell_txt[:180])
            self._cur_cell = None
        elif t == "tr" and self._in_table and self._cur_row is not None:
            if any(c for c in self._cur_row):
                self._cur_table.append(self._cur_row)
            self._cur_row = None
        elif t == "table" and self._in_table:
            if self._cur_table and len(self.tables) < 15:
                self.tables.append(self._cur_table[:60])
            self._in_table = False
            self._cur_table = []
        if t in ("p", "h1", "h2", "h3", "h4", "li", "tr"):
            self.text_parts.append("\n")

    def handle_data(self, data):
        if self.in_jsonld:
            self.jsonld_buf.append(data)
            return
        if self.skip_depth:
            return
        if self.in_title:
            self.title_parts.append(data)
        if self._cur_href is not None:
            self._cur_link_text.append(data)
        if self._cur_cell is not None:
            self._cur_cell.append(data)
        self.text_parts.append(data)


def _extract_jsonld_products(blobs: list) -> list:
    items = []

    def walk(obj):
        if isinstance(obj, list):
            for x in obj:
                walk(x)
            return
        if not isinstance(obj, dict):
            return
        t = obj.get("@type")
        types = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
        if any(str(x).lower() in ("product", "productgroup") for x in types):
            name = (obj.get("name") or "").strip()
            sku = obj.get("sku") or obj.get("mpn") or ""
            brand = obj.get("brand")
            if isinstance(brand, dict):
                brand = brand.get("name") or ""
            offers = obj.get("offers")
            price_bits = []
            if isinstance(offers, dict):
                offers = [offers]
            if isinstance(offers, list):
                for o in offers[:6]:
                    if not isinstance(o, dict):
                        continue
                    cur = o.get("priceCurrency") or "USD"
                    p = o.get("price") or o.get("lowPrice")
                    hp = o.get("highPrice")
                    avail = str(o.get("availability") or "").rsplit("/", 1)[-1]
                    if p is not None and hp is not None and str(p) != str(hp):
                        price_bits.append(f"{cur} {p}-{hp}" + (f" ({avail})" if avail else ""))
                    elif p is not None:
                        price_bits.append(f"{cur} {p}" + (f" ({avail})" if avail else ""))
            url = obj.get("url") or ""
            if name:
                line = f"- {name}"
                if brand:
                    line += f" | Brand: {brand}"
                if sku:
                    line += f" | SKU: {sku}"
                if price_bits:
                    line += " | Price: " + "; ".join(price_bits)
                if url:
                    line += f" | URL: {url}"
                items.append(line)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                walk(v)

    walk(blobs)
    # Deduplicate preserving order
    seen = set()
    out = []
    for it in items:
        if it not in seen:
            seen.add(it)
            out.append(it)
    return out[:60]


def format_tables_markdown(tables: list, max_tables: int = 8) -> str:
    blocks = []
    for idx, tbl in enumerate(tables[:max_tables], 1):
        if not tbl:
            continue
        cols = max(len(r) for r in tbl)
        if cols == 0:
            continue
        norm = [r + [""] * (cols - len(r)) for r in tbl]
        header = norm[0]
        lines = [
            f"Table {idx}:",
            "| " + " | ".join(c.replace("|", "/") for c in header) + " |",
            "| " + " | ".join("---" for _ in header) + " |",
        ]
        for row in norm[1:40]:
            lines.append("| " + " | ".join(c.replace("|", "/") for c in row) + " |")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _clean_text_lines(parts: list) -> str:
    raw = "".join(parts)
    out = []
    last = ""
    for line in raw.splitlines():
        s = re.sub(r"[ \t]+", " ", line).strip()
        if not s:
            continue
        if s == last and len(s) < 80:
            continue
        out.append(s)
        last = s
    return "\n".join(out)


def extract_html_content(raw_html: str, base_url: str, mode: str = "text", max_chars: int = 24000) -> str:
    """Parse HTML into clean text, links, tables, or sanitized HTML snippet."""
    max_chars = max(2000, min(int(max_chars or 24000), 32000))
    mode = (mode or "text").strip().lower()
    if mode == "html":
        cleaned = re.sub(r"(?is)<script\b[^>]*>.*?</script>", "", raw_html)
        cleaned = re.sub(r"(?is)<style\b[^>]*>.*?</style>", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:max_chars] + ("\n... [truncated]" if len(cleaned) > max_chars else "")

    parser = _RichHTMLParser(base_url)
    try:
        parser.feed(raw_html)
    except Exception:
        pass

    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()
    products = _extract_jsonld_products(parser.jsonld_blobs)

    if mode == "links":
        seen = set()
        link_lines = []
        for label, href in parser.links:
            if href in seen:
                continue
            seen.add(href)
            link_lines.append(f"- {label}: {href}")
        header = f"URL: {base_url}\nTitle: {title}\nLinks found: {len(link_lines)}\n"
        out = header + ("\n".join(link_lines) if link_lines else "(No public links found)")
        return out[:max_chars] + ("\n... [truncated]" if len(out) > max_chars else "")

    if mode == "tables":
        tbl_md = format_tables_markdown(parser.tables, max_tables=12)
        header = f"URL: {base_url}\nTitle: {title}\nTables found: {len(parser.tables)}\n"
        out = header + (tbl_md if tbl_md else "(No HTML tables found on this page.)")
        return out[:max_chars] + ("\n... [truncated]" if len(out) > max_chars else "")

    # Default mode == "text"
    sections = [f"URL: {base_url}"]
    if title:
        sections.append(f"Title: {title}")
    if parser.meta_desc:
        sections.append(f"Description: {parser.meta_desc}")
    if products:
        sections.append("Structured Product Data (JSON-LD):\n" + "\n".join(products))
    if parser.tables:
        tbl_md = format_tables_markdown(parser.tables, max_tables=4)
        if tbl_md:
            sections.append("Tables:\n" + tbl_md)
    body_text = _clean_text_lines(parser.text_parts)
    if body_text:
        sections.append("Page Text:\n" + body_text)
    if parser.links:
        seen = set()
        top_links = []
        for label, href in parser.links:
            if href in seen:
                continue
            seen.add(href)
            top_links.append(f"- {label}: {href}")
            if len(top_links) >= 25:
                break
        if top_links:
            sections.append("Key Links:\n" + "\n".join(top_links))

    out = "\n\n".join(sections)
    if len(out) > max_chars:
        out = out[:max_chars] + "\n... [truncated]"
    return out


def browser_open(
    url: str,
    wait_ms: int = 3000,
    mode: str = "text",
    max_chars: int = 24000,
    check_public_url_fn=None,
    fallback_fetch_fn=None,
) -> str:
    """
    Open a public http(s) URL in a headless read-only Edge/Chrome browser,
    wait for JS rendering, and extract clean text, tables, links, or HTML.
    """
    url = (url or "").strip()
    if not url:
        return "Error: missing URL."
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    if check_public_url_fn:
        err = check_public_url_fn(url)
        if err:
            return err

    try:
        wait_ms = max(500, min(int(wait_ms or 3000), 12000))
    except Exception:
        wait_ms = 3000

    browser = find_browser_exe()
    if not browser:
        if fallback_fetch_fn:
            return "[Note: headless browser not found; using HTTP fetch]\n" + fallback_fetch_fn(url, max_chars=max_chars)
        return "Error: no Chrome or Edge browser executable found on this PC."

    tmp_profile = tempfile.mkdtemp(prefix="lbs_browser_")
    try:
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--disable-background-networking",
            "--incognito",
            "--window-size=1366,900",
            f"--user-data-dir={tmp_profile}",
            f"--virtual-time-budget={wait_ms}",
            "--dump-dom",
            url,
        ]
        timeout_s = max(15, int(wait_ms / 1000) + 18)
        res = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout_s,
            creationflags=NO_WINDOW_FLAGS,
        )
        raw_html = (res.stdout or b"").decode("utf-8", errors="replace").strip()
        if not raw_html or "<html" not in raw_html.lower():
            if fallback_fetch_fn:
                return "[Note: headless browser returned empty DOM; using HTTP fetch]\n" + fallback_fetch_fn(url, max_chars=max_chars)
            err_msg = (res.stderr or b"").decode("utf-8", errors="replace").strip()[:300]
            return f"Error: headless browser returned no HTML for {url}. {err_msg}"

        low_html = raw_html.lower()
        challenge_hit = (
            ("noindex" in low_html and len(raw_html) < 25000 and any(
                m in low_html for m in (
                    "just a moment", "checking your browser", "cf-browser-verification",
                    "challenge-platform", "turnstile", "hcaptcha", "verify you are human",
                    "bot protection", "one more step",
                )
            ))
            or ("<title>just a moment" in low_html)
            or ("cf-challenge" in low_html)
        )
        parsed = extract_html_content(raw_html, url, mode=mode, max_chars=max_chars)
        if challenge_hit:
            warn = (
                "[Warning: headless browser hit a bot-challenge interstitial page. "
                "Any noindex/meta tags below belong to the challenge page, not the real site. "
                "Use audit_url or web_fetch for clean SEO/meta checks.]\n"
            )
            return f"[Rendered via Headless Browser ({Path(browser).name})]\n" + warn + parsed
        return f"[Rendered via Headless Browser ({Path(browser).name})]\n" + parsed
    except subprocess.TimeoutExpired:
        if fallback_fetch_fn:
            return "[Note: headless browser timed out; using HTTP fetch]\n" + fallback_fetch_fn(url, max_chars=max_chars)
        return f"Error: headless browser timed out loading {url}."
    except Exception as e:
        if fallback_fetch_fn:
            return f"[Note: headless browser error ({e}); using HTTP fetch]\n" + fallback_fetch_fn(url, max_chars=max_chars)
        return f"Error running headless browser: {e}"
    finally:
        shutil.rmtree(tmp_profile, ignore_errors=True)


# ---------------- Pure-Python Rich File Extractors (.xlsx, .pdf, .csv, images) ----------------

def extract_xlsx_text(data: bytes, max_rows_per_sheet: int = 80, max_chars: int = 20000) -> str:
    """Pure Python stdlib .xlsx reader using zipfile + XML."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception as e:
        return f"Error reading .xlsx archive: {e}"

    with zf:
        # Shared strings
        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            try:
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in root.iter():
                    if si.tag.endswith("}si") or si.tag == "si":
                        texts = [t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"]
                        shared.append("".join(texts))
            except Exception:
                pass

        # Sheet names from workbook.xml
        sheet_names = []
        if "xl/workbook.xml" in zf.namelist():
            try:
                wb = ET.fromstring(zf.read("xl/workbook.xml"))
                for sh in wb.iter():
                    if sh.tag.endswith("}sheet") or sh.tag == "sheet":
                        sheet_names.append(sh.attrib.get("name") or f"Sheet{len(sheet_names)+1}")
            except Exception:
                pass

        sheet_files = sorted(
            [n for n in zf.namelist() if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)],
            key=lambda s: int(re.search(r"(\d+)", s).group(1)),
        )
        if not sheet_files:
            return "(No worksheets found in .xlsx file.)"

        def col_to_idx(ref: str) -> int:
            m = re.match(r"^([A-Za-z]+)", ref or "")
            if not m:
                return 0
            idx = 0
            for ch in m.group(1).upper():
                idx = idx * 26 + (ord(ch) - ord("A") + 1)
            return idx - 1

        sections = []
        for si_idx, sf in enumerate(sheet_files[:10]):
            sname = sheet_names[si_idx] if si_idx < len(sheet_names) else Path(sf).stem
            try:
                sroot = ET.fromstring(zf.read(sf))
            except Exception as e:
                sections.append(f"### Sheet: {sname}\n(Error parsing sheet: {e})")
                continue
            rows = []
            total_rows = 0
            for row_el in sroot.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                total_rows += 1
                if len(rows) >= max_rows_per_sheet:
                    continue
                row_vals = {}
                max_c = -1
                for c_el in row_el:
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    c_idx = col_to_idx(c_el.attrib.get("r", ""))
                    if c_idx > max_c:
                        max_c = c_idx
                    ctype = c_el.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        val = "".join(t.text or "" for t in c_el.iter() if t.tag.endswith("}t") or t.tag == "t")
                    else:
                        v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            if ctype == "s":
                                try:
                                    val = shared[int(v_el.text)]
                                except Exception:
                                    val = v_el.text
                            elif ctype == "b":
                                val = "TRUE" if v_el.text == "1" else "FALSE"
                            else:
                                val = v_el.text
                    row_vals[c_idx] = re.sub(r"\s+", " ", str(val)).strip()
                if max_c >= 0:
                    line = [row_vals.get(i, "") for i in range(min(max_c + 1, 30))]
                    if any(line):
                        rows.append(line)
            if not rows:
                sections.append(f"### Sheet: {sname} (0 rows)")
                continue
            cols = max(len(r) for r in rows)
            norm = [r + [""] * (cols - len(r)) for r in rows]
            lines = [
                f"### Sheet: {sname} ({total_rows} total rows, showing {len(norm)})",
                "| " + " | ".join(c.replace("|", "/") for c in norm[0]) + " |",
                "| " + " | ".join("---" for _ in norm[0]) + " |",
            ]
            for r in norm[1:]:
                lines.append("| " + " | ".join(c.replace("|", "/") for c in r) + " |")
            sections.append("\n".join(lines))

        out = "\n\n".join(sections)
        if len(out) > max_chars:
            out = out[:max_chars] + "\n... [truncated]"
        return out


def _pdf_unescape(s: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(s)
    while i < n:
        b = s[i]
        if b == 92 and i + 1 < n:  # backslash
            nxt = s[i + 1]
            mapping = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12, ord("("): 40, ord(")"): 41, ord("\\"): 92}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
            if 48 <= nxt <= 55:  # octal
                oct_digits = s[i + 1:i + 4]
                m = re.match(rb"[0-7]{1,3}", oct_digits)
                if m:
                    out.append(int(m.group(0), 8) & 0xFF)
                    i += 1 + len(m.group(0))
                    continue
        out.append(b)
        i += 1
    try:
        return out.decode("utf-8")
    except Exception:
        return out.decode("latin-1", errors="replace")


def extract_pdf_text(data: bytes, max_chars: int = 20000) -> str:
    """Extract text from PDF using pypdf/fitz if installed, else pure-Python FlateDecode text parser."""
    # Try pypdf first if available
    try:
        import pypdf  # type: ignore
        reader = pypdf.PdfReader(io.BytesIO(data))
        parts = []
        for i, page in enumerate(reader.pages[:60], 1):
            t = (page.extract_text() or "").strip()
            if t:
                parts.append(f"--- Page {i} ---\n{t}")
        out = "\n\n".join(parts)
        if out:
            return out[:max_chars] + ("\n... [truncated]" if len(out) > max_chars else "")
    except Exception:
        pass

    # Try PyMuPDF (fitz) if available
    try:
        import fitz  # type: ignore
        doc = fitz.open(stream=data, filetype="pdf")
        parts = []
        for i, page in enumerate(doc):
            if i >= 60:
                break
            t = (page.get_text("text") or "").strip()
            if t:
                parts.append(f"--- Page {i + 1} ---\n{t}")
        out = "\n\n".join(parts)
        if out:
            return out[:max_chars] + ("\n... [truncated]" if len(out) > max_chars else "")
    except Exception:
        pass

    # Pure-Python fallback: scan PDF streams, decompress FlateDecode, pull Tj / TJ text literals
    chunks = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw_stream = m.group(1)
        decoded = None
        try:
            decoded = zlib.decompress(raw_stream)
        except Exception:
            if b"BT" in raw_stream and (b"Tj" in raw_stream or b"TJ" in raw_stream):
                decoded = raw_stream
        if not decoded:
            continue
        if b"Tj" not in decoded and b"TJ" not in decoded:
            continue
        # Extract text inside parentheses in BT..ET blocks
        for bt in re.finditer(rb"BT(.*?)ET", decoded, re.S):
            blk = bt.group(1)
            line_bits = []
            for sm in re.finditer(rb"\((?:\\.|[^\\()])*\)", blk):
                txt = _pdf_unescape(sm.group(0)[1:-1])
                if txt:
                    line_bits.append(txt)
            if line_bits:
                joined = re.sub(r"[ \t]+", " ", "".join(line_bits)).strip()
                if joined:
                    chunks.append(joined)
        if sum(len(c) for c in chunks) > max_chars * 2:
            break

    out = "\n".join(chunks).strip()
    if not out:
        return "(PDF uploaded, but no selectable text could be extracted; it may be a scanned image PDF.)"
    if len(out) > max_chars:
        out = out[:max_chars] + "\n... [truncated]"
    return out


def inspect_image_bytes(data: bytes, ext: str) -> str:
    """Pure-Python image header dimension reader for PNG, JPEG, GIF, WEBP."""
    w = h = None
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            w, h = struct.unpack(">II", data[16:24])
        elif data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
            w, h = struct.unpack("<HH", data[6:10])
        elif data[:2] == b"\xff\xd8":
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    break
                if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                    i += 2
                else:
                    seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
                    i += 2 + seg_len
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
            chunk = data[12:16]
            if chunk == b"VP8X":
                w = 1 + int.from_bytes(data[24:27], "little")
                h = 1 + int.from_bytes(data[27:30], "little")
            elif chunk == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                w &= 0x3FFF
                h &= 0x3FFF
    except Exception:
        pass
    dims = f"{w}x{h}px" if (w and h) else "dimensions unknown"
    return f"[Image file ({ext.lstrip('.').upper()}), {dims}, {len(data):,} bytes]"


def extract_file_text(filename: str, data: bytes, max_chars: int = 20000) -> str:
    """Auto-extract readable text/tables from uploaded or workspace files."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".xlsx":
        return extract_xlsx_text(data, max_chars=max_chars)
    if ext == ".pdf":
        return extract_pdf_text(data, max_chars=max_chars)
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return inspect_image_bytes(data, ext)
    if ext in (".csv", ".tsv"):
        text = data.decode("utf-8", errors="replace")
        delim = "\t" if ext == ".tsv" else ","
        try:
            rows = []
            total_rows = 0
            for row in csv.reader(io.StringIO(text), delimiter=delim):
                total_rows += 1
                if len(rows) < 61:
                    rows.append([c[:500] for c in row[:25]] if row else [])
                    if len(rows) == 1:
                        header_columns = len(row)
            if rows:
                header = rows[0]
                lines = [
                    f"Spreadsheet ({ext.lstrip('.').upper()}): {max(0, total_rows-1)} data rows, {header_columns} columns",
                    "| " + " | ".join(c.replace("|", "/") for c in header[:25]) + " |",
                    "| " + " | ".join("---" for _ in header[:25]) + " |",
                ]
                for r in rows[1:61]:
                    padded = (r + [""] * len(header))[:25]
                    lines.append("| " + " | ".join(c.replace("|", "/") for c in padded) + " |")
                out = "\n".join(lines)
                return out[:max_chars] + ("\n... [truncated]" if len(out) > max_chars else "")
        except Exception:
            pass
    # Plain text / code / markdown / json / html / xml
    text = data.decode("utf-8", errors="replace")
    if len(text) > max_chars:
        return text[:max_chars] + f"\n... [truncated, total {len(text):,} chars]"
    return text


def _check_playwright_status() -> dict:
    """Check whether Python Playwright and its Chromium binary are installed."""
    import importlib.util
    pw_spec = importlib.util.find_spec("playwright")
    pw_installed = pw_spec is not None
    pw_chromium_path = ""
    if pw_installed:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                exe = p.chromium.executable_path
                if exe and Path(exe).is_file():
                    pw_chromium_path = str(exe)
        except Exception:
            pw_chromium_path = ""
    return {
        "playwright_installed": pw_installed,
        "playwright_chromium_installed": bool(pw_chromium_path),
        "playwright_chromium_path": pw_chromium_path,
    }


def get_browser_status(settings: dict = None) -> dict:
    """Return live browser readiness, system Chrome/Edge + Playwright Chromium status, and saved settings."""
    cfg = settings if isinstance(settings, dict) else {}
    enabled = bool(cfg.get("enabled", True))
    mode = str(cfg.get("mode") or "headless").strip().lower()
    if mode not in ("headless", "visible"):
        mode = "headless"

    sys_exe = find_browser_exe()
    pw = _check_playwright_status()
    ready = bool(pw["playwright_chromium_installed"] or sys_exe)
    if pw["playwright_chromium_installed"]:
        engine = "Playwright Chromium"
    elif sys_exe:
        engine = f"System Browser ({Path(sys_exe).name})"
    else:
        engine = "Not installed"

    if not enabled:
        msg = "Browser tools are paused in Settings. Toggle them on to let bots open live web pages."
    elif ready:
        msg = f"Ready ({engine}, {mode} mode)."
    else:
        msg = "No Chromium or Chrome/Edge browser found yet. Click Install / Repair Browser."

    return {
        "ready": ready,
        "enabled": enabled,
        "mode": mode,
        "engine": engine,
        "playwright_installed": pw["playwright_installed"],
        "playwright_chromium_installed": pw["playwright_chromium_installed"],
        "system_browser_exe": sys_exe,
        "system_browser_name": Path(sys_exe).name if sys_exe else "",
        "message": msg,
    }


def install_playwright_browser() -> dict:
    """Install or repair Playwright Chromium via 'python -m playwright install chromium'."""
    import importlib.util
    import sys

    logs = []
    if importlib.util.find_spec("playwright") is None:
        try:
            pip_res = subprocess.run(
                [sys.executable, "-m", "pip", "install", "playwright"],
                capture_output=True,
                text=True,
                timeout=180,
                creationflags=NO_WINDOW_FLAGS,
            )
            logs.append((pip_res.stdout or "")[-600:])
            if pip_res.returncode != 0:
                err = (pip_res.stderr or pip_res.stdout or "").strip()[-600:]
                return {
                    "ok": False,
                    "message": f"Could not install the playwright Python package: {err}",
                    "log": "\n".join(logs),
                    "status": get_browser_status(),
                }
        except Exception as e:
            return {
                "ok": False,
                "message": f"Failed to run pip install playwright: {e}",
                "log": "\n".join(logs),
                "status": get_browser_status(),
            }

    try:
        res = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            capture_output=True,
            text=True,
            timeout=300,
            creationflags=NO_WINDOW_FLAGS,
        )
        out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
        logs.append(out[-1200:])
        st = get_browser_status()
        if res.returncode == 0 and st["ready"]:
            return {
                "ok": True,
                "message": f"Browser installed and ready ({st['engine']}).",
                "log": "\n".join(logs).strip(),
                "status": st,
            }
        return {
            "ok": False,
            "message": f"Playwright install finished with exit code {res.returncode}.",
            "log": "\n".join(logs).strip(),
            "status": st,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "message": "Browser install timed out after 5 minutes. Try again on a faster connection.",
            "log": "\n".join(logs).strip(),
            "status": get_browser_status(),
        }
    except Exception as e:
        return {
            "ok": False,
            "message": f"Browser install error: {e}",
            "log": "\n".join(logs).strip(),
            "status": get_browser_status(),
        }


def test_browser_live(test_url: str, mode: str = "headless", check_public_url_fn=None) -> dict:
    """Open a test page in a real browser and confirm live DOM text extraction."""
    import time as _time
    t0 = _time.time()
    url = (test_url or "").strip()
    if not url:
        return {"ok": False, "error": "Missing test URL", "elapsed_ms": 0}
    if check_public_url_fn:
        err = check_public_url_fn(url)
        if err:
            return {"ok": False, "error": err, "elapsed_ms": 0}

    pw = _check_playwright_status()
    if pw["playwright_chromium_installed"]:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=(mode != "visible"))
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 800})
                    page.goto(url, wait_until="domcontentloaded", timeout=15000)
                    title = page.title() or ""
                    body_text = (page.inner_text("body") or "").strip()
                    elapsed_ms = int((_time.time() - t0) * 1000)
                    return {
                        "ok": True,
                        "engine": "Playwright Chromium",
                        "mode": mode,
                        "url": url,
                        "title": title,
                        "excerpt": body_text[:300],
                        "chars": len(body_text),
                        "elapsed_ms": elapsed_ms,
                    }
                finally:
                    browser.close()
        except Exception as e:
            # Fall through to system Chrome/Edge if Playwright launch fails
            pw_err = str(e)
    else:
        pw_err = ""

    out = browser_open(url, wait_ms=2000, mode="text", max_chars=2000, check_public_url_fn=None)
    elapsed_ms = int((_time.time() - t0) * 1000)
    if out.startswith("Error:"):
        return {
            "ok": False,
            "error": out + (f" (Playwright: {pw_err})" if pw_err else ""),
            "elapsed_ms": elapsed_ms,
        }
    return {
        "ok": True,
        "engine": f"System Browser ({Path(find_browser_exe()).name})" if find_browser_exe() else "Headless Browser",
        "mode": "headless",
        "url": url,
        "title": "Live Browser Test",
        "excerpt": out[:300],
        "chars": len(out),
        "elapsed_ms": elapsed_ms,
    }
