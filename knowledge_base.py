"""Local Knowledge Base for Cuddybots (v2.1.1).

Zero-Docker document search: PDFs, TXT, Markdown, CSV, JSON, HTML and more are
extracted, chunked, and indexed in SQLite FTS5 (BM25). Optional local embeddings
(/v1/embeddings on Ollama, LM Studio, or llama-server) add a hybrid cosine boost.
"""
from __future__ import annotations

import base64
import csv
import html
import io
import json
import math
import re
import sqlite3
import urllib.request
import uuid
import zlib
from datetime import datetime, timezone
from pathlib import Path

import db

SUPPORTED_EXTS = {".pdf", ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".py", ".js", ".html", ".htm", ".xml"}
MAX_FILE_BYTES = 60 * 1024 * 1024
CHUNK_SIZE = 900
CHUNK_OVERLAP = 150
PYPDF_MISSING_ERROR = ("Could not read compressed text from this PDF without pypdf. "
                      "Run 'pip install pypdf' (or re-run install.bat / install.sh) and upload again.")
PYPDF_HINT = PYPDF_MISSING_ERROR

_SENSITIVE = (
    "\\.ssh\\", "/.ssh/", "id_rsa", "id_ed25519", "id_ecdsa", ".env",
    "wp-config.php", ".htaccess", "credentials", "secret", "password", "wallet",
    "\\windows\\system32", "/etc/shadow", "/etc/passwd", "cookies", "login data",
    "bot_studio.db", "audit.jsonl", ".netrc", ".npmrc", ".pypirc",
)
_SENSITIVE_EXTS = (".pem", ".key", ".p12", ".pfx", ".jks", ".sqlite", ".sqlite3", ".db")
_KB_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk-canary-[A-Za-z0-9_-]{8,}|sk-proj-[A-Za-z0-9_-]{12,}|sk_(?:live|test)_[A-Za-z0-9_-]{12,}|pk_(?:live|test)_[A-Za-z0-9_-]{12,}|rk_(?:live|test)_[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]{16,}"),
    re.compile(r'''(?i)((?:AWS_SECRET_ACCESS_KEY|CANARY_SECRET_KEY|STRIPE_SECRET_KEY|API_KEY|API_TOKEN|SECRET_KEY|ACCESS_TOKEN|DB_PASSWORD|AUTH_KEY)\s*[:=]\s*)[^\s'"&;]{6,}'''),
    re.compile(r'''(?i)(define\s*\(\s*['"](?:DB_PASSWORD|AUTH_KEY|SECURE_AUTH_KEY|LOGGED_IN_KEY|NONCE_KEY)['"]\s*,\s*['"])[^'"]+(['"]\s*\))'''),
)


def _redact_kb_secrets(text: str) -> str:
    if not text:
        return text
    out = _KB_SECRET_PATTERNS[0].sub("[REDACTED_PRIVATE_KEY]", text)
    out = _KB_SECRET_PATTERNS[1].sub("[REDACTED_SECRET]", out)
    out = _KB_SECRET_PATTERNS[2].sub(r"\1[REDACTED_TOKEN]", out)
    out = _KB_SECRET_PATTERNS[3].sub(r"\1[REDACTED_SECRET]", out)
    out = _KB_SECRET_PATTERNS[4].sub(r"\1[REDACTED_SECRET]\2", out)
    return out


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _path_str_is_sensitive(path_str: str) -> bool:
    low = (path_str or "").lower().replace("/", "\\")
    if any(f.replace("/", "\\") in low for f in _SENSITIVE):
        return True
    name = low.rsplit("\\", 1)[-1]
    return any(name.endswith(ext) for ext in _SENSITIVE_EXTS)


def is_sensitive(path_str: str) -> bool:
    if _path_str_is_sensitive(path_str):
        return True
    try:
        p = Path(path_str)
        if p.exists() or p.is_symlink():
            if _path_str_is_sensitive(str(p.resolve())):
                return True
    except Exception:
        pass
    return False


def init_kb_tables(conn: sqlite3.Connection) -> bool:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS kb_documents (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            source_path TEXT NOT NULL DEFAULT '',
            file_type TEXT NOT NULL DEFAULT '',
            page_count INTEGER NOT NULL DEFAULT 0,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            char_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS kb_chunks (
            id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            page_num INTEGER NOT NULL DEFAULT 1,
            content TEXT NOT NULL,
            embedding_json TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc ON kb_chunks(doc_id);
        """
    )
    fts_ok = True
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts USING fts5(content, chunk_id UNINDEXED, doc_id UNINDEXED, tokenize='porter unicode61')")
    except sqlite3.OperationalError:
        fts_ok = False
    conn.commit()
    return fts_ok


def fts_available(conn) -> bool:
    row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='kb_chunks_fts'").fetchone()
    return bool(row)


# ---------------- Extraction ----------------

def _decode_pdf_literal(s: bytes) -> str:
    out = bytearray()
    i = 0
    while i < len(s):
        c = s[i]
        if c == 0x5C and i + 1 < len(s):  # backslash
            n = s[i + 1]
            mapping = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12, 0x28: 40, 0x29: 41, 0x5C: 92}
            if n in mapping:
                out.append(mapping[n]); i += 2; continue
            if 0x30 <= n <= 0x37:
                j = i + 1
                octs = b""
                while j < len(s) and len(octs) < 3 and 0x30 <= s[j] <= 0x37:
                    octs += bytes([s[j]]); j += 1
                out.append(int(octs, 8) & 0xFF); i = j; continue
            if n in (10, 13):
                i += 2
                if n == 13 and i < len(s) and s[i] == 10:
                    i += 1
                continue
            out.append(n); i += 2; continue
        out.append(c); i += 1
    raw = bytes(out)
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    return raw.decode("latin-1", errors="replace")


def _extract_text_ops(stream: bytes) -> str:
    """Pull text from PDF content stream operators Tj, TJ, ' and \"."""
    pieces = []
    token_re = re.compile(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>|\[(?:[^\[\]\\]|\\.|\((?:\\.|[^\\()])*\))*\]|\bT\*|\bTd\b|\bTD\b|\bET\b|'", re.S)
    line = []
    for m in token_re.finditer(stream):
        tok = m.group(0)
        if tok in (b"T*", b"Td", b"TD", b"ET", b"'"):
            if line:
                pieces.append("".join(line)); line = []
            continue
        if tok.startswith(b"("):
            line.append(_decode_pdf_literal(tok[1:-1]))
        elif tok.startswith(b"<") and not tok.startswith(b"<<"):
            hexs = re.sub(rb"\s", b"", tok[1:-1])
            try:
                raw = bytes.fromhex(hexs.decode())
                if raw.startswith(b"\xfe\xff"):
                    line.append(raw[2:].decode("utf-16-be", errors="replace"))
                else:
                    line.append(raw.decode("latin-1", errors="replace"))
            except Exception:
                pass
        elif tok.startswith(b"["):
            parts = []
            for sm in re.finditer(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>|-?\d+(?:\.\d+)?", tok[1:-1], re.S):
                st = sm.group(0)
                if st.startswith(b"("):
                    parts.append(_decode_pdf_literal(st[1:-1]))
                elif st.startswith(b"<"):
                    try:
                        raw = bytes.fromhex(re.sub(rb"\s", b"", st[1:-1]).decode())
                        parts.append(raw[2:].decode("utf-16-be", errors="replace") if raw.startswith(b"\xfe\xff") else raw.decode("latin-1", errors="replace"))
                    except Exception:
                        pass
                else:
                    try:
                        if float(st) < -180:
                            parts.append(" ")
                    except Exception:
                        pass
            line.append("".join(parts))
    if line:
        pieces.append("".join(line))
    return "\n".join(p for p in pieces if p.strip())


def _fallback_pdf_pages(data: bytes) -> list:
    """Pure-Python PDF text extraction for simple PDFs (uncompressed or FlateDecode streams)."""
    pages = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = m.group(1)
        header = data[max(0, m.start() - 400):m.start()]
        content = raw
        if b"FlateDecode" in header:
            try:
                content = zlib.decompress(raw)
            except Exception:
                try:
                    content = zlib.decompressobj().decompress(raw)
                except Exception:
                    continue
        elif b"/Filter" in header:
            continue
        if b"BT" not in content:
            continue
        txt = _extract_text_ops(content)
        if txt.strip():
            pages.append(txt)
    return pages


def _clean_pdf_text(text: str) -> str:
    """Strip null bytes and normalize whitespace while keeping line breaks."""
    text = (text or "").replace("\x00", "").replace("\ufffd", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t\f\v]+", " ", ln).strip() for ln in text.split("\n")]
    return "\n".join(lines).strip()


def pdf_text_looks_garbled(text: str) -> bool:
    """True when fallback-extracted PDF text is empty or looks like binary, UTF-16, or font glyph bytes."""
    t = text or ""
    if not t.strip():
        return True
    n = len(t)
    bad = sum(1 for ch in t if (ord(ch) < 32 and ch not in "\n\r\t") or ch == "\ufffd" or 0x7F <= ord(ch) <= 0x9F)
    if bad / n > 0.05:
        return True
    readable = sum(1 for ch in t if ch.isascii() and (ch.isalnum() or ch.isspace() or ch in ".,;:!?'\"()-/&%$+#@"))
    if readable / n < 0.6:
        return True
    words = re.findall(r"[A-Za-z]{3,}", t)
    if not words:
        return True
    # Real prose has vowels in most words; glyph-shifted bytes usually do not form words at all.
    letters = sum(1 for ch in t if ch.isalpha())
    if letters and sum(len(w) for w in words) / max(1, letters) < 0.5:
        return True
    return False


def extract_pdf(data: bytes):
    """Return (pages, note). Uses pypdf when installed, otherwise the pure-Python fallback."""
    have_pypdf = False
    try:
        import pypdf  # type: ignore
        have_pypdf = True
    except ImportError:
        pypdf = None
    if have_pypdf:
        try:
            reader = pypdf.PdfReader(io.BytesIO(data))
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    pass
            pages = []
            for pg in reader.pages:
                try:
                    pages.append(_clean_pdf_text(pg.extract_text() or ""))
                except Exception:
                    pages.append("")
            if any(p.strip() for p in pages):
                return pages, ""
        except Exception:
            pass
        fb = [_clean_pdf_text(p) for p in _fallback_pdf_pages(data)]
        if fb and not pdf_text_looks_garbled("\n".join(fb)):
            return fb, ""
        return [], "No selectable text found. Scanned PDFs need OCR before indexing."
    pages = [_clean_pdf_text(p) for p in _fallback_pdf_pages(data)]
    if pages and not pdf_text_looks_garbled("\n".join(pages)):
        return pages, ""
    return [], PYPDF_MISSING_ERROR


def _strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>|</tr>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def extract_pages(filename: str, data: bytes):
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return extract_pdf(data)
    text = data.decode("utf-8", errors="replace")
    if ext in (".html", ".htm"):
        text = _strip_html(text)
    elif ext == ".xml":
        text = _strip_html(text)
    elif ext == ".json":
        try:
            text = json.dumps(json.loads(text), indent=1, ensure_ascii=False)
        except Exception:
            pass
    elif ext in (".csv", ".tsv"):
        try:
            delim = "\t" if ext == ".tsv" else ","
            rows = list(csv.reader(io.StringIO(text), delimiter=delim))
            if rows:
                header = rows[0]
                lines = []
                for r in rows[1:]:
                    lines.append("; ".join(f"{header[i] if i < len(header) else 'col' + str(i + 1)}: {v}" for i, v in enumerate(r)))
                text = ", ".join(header) + "\n" + "\n".join(lines)
        except Exception:
            pass
    return [text], ""


# ---------------- Chunking ----------------

def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list:
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    if not text:
        return []
    chunks = []
    start = 0
    n = len(text)
    while start < n:
        end = min(n, start + size)
        if end < n:
            window = text[start:end]
            cut = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("\n"))
            if cut > size * 0.5:
                end = start + cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


# ---------------- Embeddings (optional) ----------------

def embeddings_enabled() -> bool:
    try:
        return bool(db.get_setting("kb_embeddings_enabled", False))
    except Exception:
        return False


def _embedding_endpoint():
    try:
        conn = db.get_conn()
        row = conn.execute("SELECT base_url FROM models WHERE id = 'local-llama'").fetchone()
        conn.close()
        base = (row["base_url"] if row else "http://127.0.0.1:11434/v1").rstrip("/")
    except Exception:
        base = "http://127.0.0.1:11434/v1"
    model = "nomic-embed-text"
    try:
        model = db.get_setting("kb_embedding_model", model) or model
    except Exception:
        pass
    return base + "/embeddings", model


def embed_texts(texts: list, timeout: float = 20.0):
    if not texts:
        return []
    url, model = _embedding_endpoint()
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out = [item.get("embedding") for item in sorted(data.get("data") or [], key=lambda x: x.get("index", 0))]
        return out if len(out) == len(texts) else None
    except Exception:
        return None


def _cosine(a, b) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# ---------------- Indexing ----------------

def index_bytes(filename: str, data: bytes, source_path: str = "") -> dict:
    filename = Path(filename or "document").name
    if is_sensitive(filename) or (source_path and is_sensitive(source_path)):
        return {"ok": False, "filename": filename, "error": "Blocked: indexing sensitive or credential files is not allowed."}
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTS:
        return {"ok": False, "filename": filename, "error": f"Unsupported file type: {ext or '(none)'}"}
    if len(data) > MAX_FILE_BYTES:
        return {"ok": False, "filename": filename, "error": "File is larger than the 60 MB limit."}
    pages, note = extract_pages(filename, data)
    chunks = []
    for pnum, ptext in enumerate(pages, start=1):
        clean_page = _redact_kb_secrets(ptext)
        for c in chunk_text(clean_page):
            chunks.append((pnum, c))
    if not chunks:
        return {"ok": False, "filename": filename, "error": note or "No readable text found in this file."}
    embeddings = None
    if embeddings_enabled():
        embeddings = embed_texts([c for _, c in chunks], timeout=120)
    conn = db.get_conn()
    try:
        init_kb_tables(conn)
        # Replace an earlier copy of the same file (same name + source) so re-indexing stays clean.
        old = conn.execute("SELECT id FROM kb_documents WHERE filename = ? AND source_path = ?", (filename, source_path or "")).fetchall()
        for r in old:
            _delete_doc(conn, r["id"])
        doc_id = _new_id("kbdoc")
        has_fts = fts_available(conn)
        for idx, (pnum, content) in enumerate(chunks):
            cid = _new_id("kbchunk")
            emb = json.dumps(embeddings[idx]) if embeddings and idx < len(embeddings) and embeddings[idx] else None
            conn.execute("INSERT INTO kb_chunks (id, doc_id, chunk_index, page_num, content, embedding_json) VALUES (?, ?, ?, ?, ?, ?)", (cid, doc_id, idx, pnum, content, emb))
            if has_fts:
                conn.execute("INSERT INTO kb_chunks_fts (content, chunk_id, doc_id) VALUES (?, ?, ?)", (content, cid, doc_id))
        conn.execute(
            "INSERT INTO kb_documents (id, filename, source_path, file_type, page_count, chunk_count, char_count, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (doc_id, filename, source_path or "", ext.lstrip("."), len(pages), len(chunks), sum(len(p) for p in pages), _now()),
        )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "filename": filename, "id": doc_id, "pages": len(pages), "chunks": len(chunks), "embedded": bool(embeddings)}


def index_folder(folder: str, recursive: bool = True) -> dict:
    folder = (folder or "").strip().strip('"')
    if not folder:
        return {"ok": False, "error": "Enter a folder path."}
    root = Path(folder).expanduser()
    if not root.exists() or not root.is_dir():
        return {"ok": False, "error": f"Folder not found: {folder}"}
    if is_sensitive(str(root)):
        return {"ok": False, "error": "Indexing sensitive or system folders is not allowed."}
    indexed, skipped, errors = [], [], []
    it = root.rglob("*") if recursive else root.glob("*")
    count = 0
    for p in sorted(it):
        if not p.is_file() or p.suffix.lower() not in SUPPORTED_EXTS:
            continue
        if is_sensitive(str(p)):
            skipped.append(p.name); continue
        if count >= 5000:
            break
        count += 1
        try:
            if p.stat().st_size > MAX_FILE_BYTES:
                res = {"ok": False, "filename": p.name, "error": "File is larger than the 60 MB limit."}
            else:
                res = index_bytes(p.name, p.read_bytes(), source_path=str(p))
        except Exception as e:
            res = {"ok": False, "filename": p.name, "error": str(e)}
        (indexed if res.get("ok") else errors).append(res)
    return {"ok": True, "folder": str(root), "indexed": len(indexed), "failed": len(errors), "skipped_sensitive": len(skipped),
            "documents": indexed[:200], "errors": errors[:50]}


def _delete_doc(conn, doc_id: str) -> None:
    if fts_available(conn):
        conn.execute("DELETE FROM kb_chunks_fts WHERE doc_id = ?", (doc_id,))
    conn.execute("DELETE FROM kb_chunks WHERE doc_id = ?", (doc_id,))
    conn.execute("DELETE FROM kb_documents WHERE id = ?", (doc_id,))


def delete_document(doc_id: str) -> dict:
    conn = db.get_conn()
    try:
        init_kb_tables(conn)
        row = conn.execute("SELECT id FROM kb_documents WHERE id = ?", (doc_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "Document not found."}
        _delete_doc(conn, doc_id)
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "deleted": doc_id}


def list_documents() -> dict:
    conn = db.get_conn()
    try:
        init_kb_tables(conn)
        docs = [dict(r) for r in conn.execute("SELECT * FROM kb_documents ORDER BY created_at DESC, filename ASC").fetchall()]
        total_chunks = conn.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0]
        total_pages = conn.execute("SELECT COALESCE(SUM(page_count), 0) FROM kb_documents").fetchone()[0]
        fts = fts_available(conn)
    finally:
        conn.close()
    try:
        import pypdf  # noqa
        has_pypdf = True
    except Exception:
        has_pypdf = False
    return {"ok": True, "documents": docs, "total_documents": len(docs), "total_chunks": total_chunks, "total_pages": total_pages,
            "fts5": fts, "pypdf": has_pypdf, "embeddings_enabled": embeddings_enabled(), "supported": sorted(SUPPORTED_EXTS)}


# ---------------- Search ----------------

_WORD_RE = re.compile(r"[\w]+", re.UNICODE)
_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "was", "what", "which", "who", "how", "does", "do", "did", "with", "about", "from", "by", "at", "be", "it", "this", "that", "my", "our", "your", "me", "please", "tell", "find"}


def _query_terms(q: str) -> list:
    terms = [t.lower() for t in _WORD_RE.findall(q or "")]
    kept = [t for t in terms if t not in _STOP and len(t) > 1]
    return kept or terms


def _snippet(content: str, terms: list, width: int = 320) -> str:
    low = content.lower()
    pos = -1
    for t in terms:
        pos = low.find(t)
        if pos >= 0:
            break
    if pos < 0:
        pos = 0
    start = max(0, pos - width // 3)
    end = min(len(content), start + width)
    snip = content[start:end].strip()
    return ("..." if start > 0 else "") + snip + ("..." if end < len(content) else "")


def search(query: str, limit: int = 6) -> dict:
    query = (query or "").strip()
    limit = max(1, min(int(limit or 6), 25))
    if not query:
        return {"ok": False, "error": "Enter a search query.", "results": []}
    conn = db.get_conn()
    try:
        init_kb_tables(conn)
        terms = _query_terms(query)
        scored = {}
        mode = "fts5"
        if fts_available(conn) and terms:
            match = " OR ".join('"' + t.replace('"', '') + '"' for t in terms)
            try:
                rows = conn.execute(
                    "SELECT chunk_id, bm25(kb_chunks_fts) AS rank FROM kb_chunks_fts WHERE kb_chunks_fts MATCH ? ORDER BY rank LIMIT 200",
                    (match,),
                ).fetchall()
                for r in rows:
                    # bm25() is negative (lower is better); expose a clean positive relevance score.
                    scored[r["chunk_id"]] = max(abs(float(r["rank"])), 1e-6)
            except sqlite3.OperationalError:
                scored = {}
        if not scored:
            mode = "like"
            like_rows = conn.execute("SELECT id, content FROM kb_chunks").fetchall()
            for r in like_rows:
                low = r["content"].lower()
                hits = sum(low.count(t) for t in terms)
                if hits:
                    scored[r["id"]] = float(hits)
        hybrid = False
        if embeddings_enabled():
            qv = embed_texts([query])
            if qv and qv[0]:
                hybrid = True
                emb_rows = conn.execute("SELECT id, embedding_json FROM kb_chunks WHERE embedding_json IS NOT NULL").fetchall()
                sims = {}
                for r in emb_rows:
                    try:
                        sims[r["id"]] = _cosine(qv[0], json.loads(r["embedding_json"]))
                    except Exception:
                        pass
                if sims:
                    mx = max(scored.values()) if scored else 1.0
                    mn = min(scored.values()) if scored else 0.0
                    span = (mx - mn) or 1.0
                    combined = {}
                    for cid in set(scored) | {k for k, v in sims.items() if v > 0.3}:
                        bm = ((scored[cid] - mn) / span) if cid in scored else 0.0
                        combined[cid] = 0.6 * bm + 0.4 * max(0.0, sims.get(cid, 0.0))
                    scored = combined
                    mode = "hybrid"
        results = []
        if scored:
            top = sorted(scored.items(), key=lambda kv: kv[1], reverse=True)[:limit]
            for cid, score in top:
                row = conn.execute(
                    "SELECT c.id, c.doc_id, c.page_num, c.chunk_index, c.content, d.filename, d.file_type FROM kb_chunks c JOIN kb_documents d ON d.id = c.doc_id WHERE c.id = ?",
                    (cid,),
                ).fetchone()
                if not row:
                    continue
                results.append({
                    "chunk_id": row["id"], "doc_id": row["doc_id"], "filename": row["filename"], "file_type": row["file_type"],
                    "page_num": row["page_num"], "chunk_index": row["chunk_index"],
                    "snippet": _snippet(row["content"], terms), "content": row["content"],
                    "score": max(round(float(score), 3), 0.001),
                    "citation": f"[{row['filename']}, p. {row['page_num']}]",
                })
    finally:
        conn.close()
    return {"ok": True, "query": query, "mode": mode, "hybrid": hybrid, "results": results}


def search_tool(query: str, limit: int = 5) -> str:
    res = search(query, limit)
    if not res.get("ok"):
        return "Error: " + res.get("error", "search failed")
    if not res["results"]:
        return f"No matching passages found in the Local Knowledge Base for: {query}"
    out = []
    for r in res["results"]:
        text = r["content"]
        if len(text) > 900:
            text = text[:900] + "..."
        out.append(f"{r['citation']}\n{text}")
    return "\n\n".join(out)


def decode_upload_item(item: dict):
    name = str(item.get("filename") or item.get("name") or "document")
    b64 = item.get("content_base64") or item.get("data_base64") or item.get("data") or ""
    if isinstance(b64, str) and b64.startswith("data:") and "," in b64:
        b64 = b64.split(",", 1)[1]
    return name, base64.b64decode(b64 or "")
