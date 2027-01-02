#!/usr/bin/env python3
"""
Cuddybots - Staging, optional Hostinger Staging MCP, WordPress Staging & SEO/AEO Auditor.
Pure Python 3.12 stdlib. Zero external dependencies.
Security invariants:
  - Staging-only: hard-blocks live production domains, deletes, and WordPress Replace.
  - All Windows subprocesses use CREATE_NO_WINDOW (zero flashing console windows).
  - Never logs or returns passwords/API tokens.
  - All workspace/staging file operations are strictly scoped with path-traversal blocks.
"""
import base64
import csv
import glob
import html
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import browser_tools

NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

BASE_DIR = Path(__file__).resolve().parent
# When BOT_STUDIO_DATA_DIR points elsewhere, keep staging/ and workspace/ inside that data folder
# instead of creating them next to the app.
_DATA_DIR_ENV = (os.environ.get("BOT_STUDIO_DATA_DIR") or "").strip()
_DIRS_ROOT = Path(_DATA_DIR_ENV) if _DATA_DIR_ENV else BASE_DIR
STAGING_DIR = Path(os.environ.get("BOT_STUDIO_STAGING_DIR") or (_DIRS_ROOT / "staging"))
WORKSPACE_DIR = Path(os.environ.get("BOT_STUDIO_WORKSPACE_DIR") or (_DIRS_ROOT / "workspace"))

DEFAULT_HOSTINGER_WRAPPER = ""  # opt-in: set HOSTINGER_MCP_WRAPPER
DEFAULT_HOSTINGER_ALLOWLIST = ""  # opt-in: set HOSTINGER_ALLOWLIST_FILE
DEFAULT_HOSTINGER_TOKEN_ENV = ""  # opt-in: set HOSTINGER_TOKEN_ENV_FILE or HOSTINGER_API_TOKEN

DEFAULT_STAGING_PATTERNS = ["staging.*", "*.staging.*", "dev.*", "preview.*", "previews.*"]
WPSTAGING_EXTRA_PATTERNS = ["*.stackstaging.com", "*.temp-dns.com", "*-staging.*"]

PROJECT_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
SENSITIVE_NAME_FRAGMENTS = (
    ".env", "wp-config.php", ".htaccess", "id_rsa", "id_ed25519", "id_ecdsa",
    ".ssh", "credentials", "secrets", ".mail-secrets", "bot_studio.db", "audit.jsonl",
    ".netrc", ".npmrc", ".pypirc",
)
SENSITIVE_EXTENSIONS = (".pem", ".key", ".p12", ".pfx", ".jks", ".sqlite", ".sqlite3", ".db")
DOUBLE_EXT_EXEC_RE = re.compile(
    r"\.(?:php[0-9]?|phtml|phar|pht|shtml|asp|aspx|jsp|cgi|pl|sh|bash|bat|cmd|exe|dll|vbs|ps1)\.[a-z0-9]{1,8}$",
    re.I,
)
WP_UPLOADS_EXEC_EXTS = {
    ".php", ".php3", ".php4", ".php5", ".php7", ".phtml", ".phar", ".pht",
    ".sh", ".bash", ".py", ".pl", ".cgi", ".exe", ".bat", ".cmd", ".ps1", ".htaccess",
}
DANGEROUS_PHP_RE = re.compile(
    r"<\?(?:php|=)?[\s\S]{0,4000}?(?:\b(?:eval|system|shell_exec|passthru|exec|popen|proc_open|assert|create_function|base64_decode)\s*\(|\$_(?:POST|GET|REQUEST|COOKIE|SERVER)\b)",
    re.I,
)
RAW_PHP_TAG_RE = re.compile(r"<\?(?:php\b|=)", re.I)
BUNDLE_EXCLUDED_DIRS = {"__pycache__", "node_modules", ".git", "venv", ".venv"}
BUNDLE_EXCLUDED_EXTS = {".bak", ".old", ".orig", ".swp", ".key", ".pem", ".p12", ".pfx", ".db", ".sqlite", ".sqlite3", ".zip"}
BUNDLE_EXCLUDED_NAMES = {"wp-config.php", "wp-config-sample.php", ".htaccess", "bot_studio.db", "audit.jsonl"}
HOSTINGER_BLOCKED_OPS = (
    "delete", "destroy", "remove", "cancel", "uninstall", "unlink",
    "drop", "wipe", "reset", "replace", "dns", "ssl", "cert",
    "database", "db_", "mysql", "sql", "admin", "user_create",
    "plugin_install", "live",
)
PHP_ERROR_PATTERNS = (
    re.compile(r"fatal\s+error\s*:", re.I),
    re.compile(r"parse\s+error\s*:", re.I),
    re.compile(r"uncaught\s+(?:error|exception)\s*:", re.I),
    re.compile(r"there\s+has\s+been\s+a\s+critical\s+error\s+on\s+this\s+website", re.I),
    re.compile(r"error\s+establishing\s+a\s+database\s+connection", re.I),
)

AI_CLICHE_PATTERNS = [
    r"\bdelve(?:s|d|ing)?\b",
    r"\btapestry\b",
    r"\btestament to\b",
    r"\bin today['’]s fast-paced world\b",
    r"\bunlock the power\b",
    r"\belevate your\b",
    r"\bgame[- ]changer\b",
    r"\bseamless(?:ly)?\b",
    r"\bembark on a journey\b",
    r"\bleverage the power\b",
    r"\brealm of\b",
    r"\blandscape of\b",
    r"\bnavigating the\b",
    r"\bcutting[- ]edge\b",
    r"\brevolutionize\b",
    r"\bit['’]s important to note\b",
    r"\bfoster a sense of\b",
]

HOSTINGER_FORBIDDEN_WORDS = (
    "delete", "destroy", "remove", "cancel", "uninstall", "unlink",
    "drop", "wipe", "reset", "replace",
)

_hostinger_last_test = {"ok": None, "at": None, "summary": ""}


def init_staging_dirs() -> None:
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)


def validate_project_slug(project: str):
    p = (project or "").strip()
    if not p:
        return None, "Error: project name is required."
    if not PROJECT_SLUG_RE.match(p):
        return None, "Blocked: project name must use only letters, numbers, hyphens, or underscores (1-64 chars)."
    return p, None


def _is_sensitive_filename(path_str: str) -> bool:
    low = (path_str or "").lower().replace("\\", "/")
    for frag in SENSITIVE_NAME_FRAGMENTS:
        if frag in low:
            return True
    name = low.rsplit("/", 1)[-1]
    for ext in SENSITIVE_EXTENSIONS:
        if name.endswith(ext):
            return True
    return False


def _is_bundle_excluded(rel: Path) -> bool:
    parts = rel.parts
    if any(p.startswith(".") or p.lower() in BUNDLE_EXCLUDED_DIRS for p in parts):
        return True
    name_low = rel.name.lower()
    if name_low in BUNDLE_EXCLUDED_NAMES:
        return True
    if ".local." in name_low or name_low.endswith(".local"):
        return True
    if rel.suffix.lower() in BUNDLE_EXCLUDED_EXTS:
        return True
    if _is_sensitive_filename(rel.as_posix()):
        return True
    return False


def _check_upload_or_write_safety(rel_path: str, content: str = "") -> str:
    norm = (rel_path or "").strip().replace("\\", "/").lower()
    name = norm.rsplit("/", 1)[-1]
    if _is_sensitive_filename(norm):
        return "Blocked: sensitive or protected WordPress/config filenames are not allowed."
    if DOUBLE_EXT_EXEC_RE.search(name):
        return f"Blocked: double-extension executable filename '{name}' is not allowed."
    if "wp-content/uploads/" in norm or norm.startswith("uploads/"):
        ext = Path(name).suffix.lower()
        if ext in WP_UPLOADS_EXEC_EXTS or name.startswith("."):
            return f"Blocked: executable or hidden file '{name}' is not allowed inside wp-content/uploads/."
    if content and DANGEROUS_PHP_RE.search(str(content)):
        return "Blocked: raw PHP code execution / injection payload is not allowed."
    if content and RAW_PHP_TAG_RE.search(str(content)):
        return "Blocked: raw PHP code (<?php or <?= tags) is not allowed in staged, workspace, or uploaded files."
    return ""


def _safe_resolve(root: Path, rel_path: str):
    raw = (rel_path or "").strip()
    if not raw:
        return None, "Error: rel_path is required."
    if "\x00" in raw:
        return None, "Blocked: invalid path."
    norm = raw.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[a-zA-Z]:", norm):
        return None, "Blocked: absolute paths are not allowed; use a relative path."
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None, "Blocked: path traversal ('..') is not allowed."
    if _is_sensitive_filename(norm):
        return None, "Blocked: sensitive filenames are not allowed."
    root_res = root.resolve()
    raw_target = root_res / Path(*parts)
    if raw_target.is_symlink():
        try:
            resolved_link = raw_target.resolve()
        except Exception:
            return None, "Blocked: invalid symlink."
        if _is_sensitive_filename(str(resolved_link)):
            return None, "Blocked: symlink points to a sensitive file."
    target = raw_target.resolve()
    if _is_sensitive_filename(str(target)):
        return None, "Blocked: resolved path targets a sensitive file."
    try:
        target.relative_to(root_res)
    except ValueError:
        return None, "Blocked: path escapes allowed root directory."
    return target, None


# ---------------- Scoped Staging & Workspace Tools ----------------

def write_staging_file(project: str, rel_path: str, content: str, host: str = "localhost", port: int = 8765) -> str:
    if str(rel_path or "").lower().endswith((".html", ".htm")):
        import reliable_tasks
        problem = reliable_tasks.html_problem(str(content if content is not None else ""))
        if problem:
            return f"Error: Nothing was saved because {problem}. Provide the complete HTML document, including all content and code."
    init_staging_dirs()
    slug, err = validate_project_slug(project)
    if err:
        return err
    proj_dir = STAGING_DIR / slug
    proj_dir.mkdir(parents=True, exist_ok=True)
    target, err = _safe_resolve(proj_dir, rel_path)
    if err:
        return err
    text = str(content if content is not None else "")
    safety_err = _check_upload_or_write_safety(rel_path, text)
    if safety_err:
        return safety_err
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        rel_clean = target.relative_to(proj_dir.resolve()).as_posix()
        preview_root = f"http://{host}:{port}/preview/{slug}/"
        preview_file = f"http://{host}:{port}/preview/{slug}/{rel_clean}"
        actual = ""
        if target.suffix.lower() in (".html", ".htm"):
            actual = "\nSaved page controls: " + inventory_text(inspect_staging_page(target))
        actual += (
            "\nTo verify this page, use read_workspace_file on staging/" + slug + "/" + rel_clean +
            " or web_fetch on its local preview URL, which reads the saved file internally."
            " Describe only the controls actually present in the saved file."
        )
        return (
            f"Wrote {len(text)} chars to staging/{slug}/{rel_clean}\n"
            f"Local Preview: {preview_root}\n"
            f"File URL: {preview_file}" + actual
        )
    except Exception as e:
        return f"Error writing staging file: {e}"


class _LinkAndTextScanner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = []
        self.text_parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip += 1
        ad = dict(attrs)
        for attr in ("href", "src"):
            val = (ad.get(attr) or "").strip()
            if val:
                self.refs.append((attr, val))

    def handle_endtag(self, tag):
        if tag.lower() in ("script", "style", "noscript", "svg") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data):
        if self._skip == 0 and data:
            self.text_parts.append(data)


def _check_staging_qa(proj_dir: Path) -> dict:
    broken_links = []
    ai_cliches = []
    proj_res = proj_dir.resolve()
    html_files = sorted([p for p in proj_res.rglob("*") if p.is_file() and p.suffix.lower() in (".html", ".htm")])
    for hf in html_files:
        rel_html = hf.relative_to(proj_res).as_posix()
        try:
            raw = hf.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        scanner = _LinkAndTextScanner()
        try:
            scanner.feed(raw)
        except Exception:
            pass
        # Check relative links
        for attr, val in scanner.refs:
            low = val.lower()
            if low.startswith(("http://", "https://", "//", "mailto:", "tel:", "javascript:", "data:", "#")):
                continue
            clean = val.split("#", 1)[0].split("?", 1)[0].strip()
            if not clean:
                continue
            if clean.startswith("/preview/"):
                continue
            if clean.startswith("/"):
                cand = (proj_res / clean.lstrip("/")).resolve()
            else:
                cand = (hf.parent / clean).resolve()
            try:
                cand.relative_to(proj_res)
            except ValueError:
                broken_links.append({"file": rel_html, "attr": attr, "target": val, "reason": "escapes project folder"})
                continue
            if cand.is_dir():
                if not (cand / "index.html").is_file():
                    broken_links.append({"file": rel_html, "attr": attr, "target": val, "reason": "missing index.html"})
            elif not cand.is_file():
                broken_links.append({"file": rel_html, "attr": attr, "target": val, "reason": "file not found"})
        # Check AI clichés in visible text
        visible = re.sub(r"\s+", " ", " ".join(scanner.text_parts)).strip()
        hits = []
        for pat in AI_CLICHE_PATTERNS:
            m = re.search(pat, visible, re.I)
            if m:
                hits.append(m.group(0))
        if hits:
            ai_cliches.append({"file": rel_html, "matches": sorted(set(hits))})
    return {
        "html_files_checked": len(html_files),
        "broken_links": broken_links[:50],
        "ai_cliches": ai_cliches[:50],
        "qa_passed": len(broken_links) == 0 and len(ai_cliches) == 0,
    }


def package_staging_zip(project: str, host: str = "localhost", port: int = 8765) -> str:
    init_staging_dirs()
    slug, err = validate_project_slug(project)
    if err:
        return err
    proj_dir = (STAGING_DIR / slug).resolve()
    if not proj_dir.exists() or not proj_dir.is_dir():
        return f"Error: staging project not found: staging/{slug}"
    qa = _check_staging_qa(proj_dir)
    zip_path = (STAGING_DIR / f"{slug}.zip").resolve()
    files_added = 0
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in sorted(proj_dir.rglob("*")):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(proj_dir)
                if _is_bundle_excluded(rel):
                    continue
                if _check_upload_or_write_safety(rel.as_posix()):
                    continue
                zf.write(fp, arcname=rel.as_posix())
                files_added += 1
        result = {
            "ok": True,
            "project": slug,
            "zip_path": str(zip_path),
            "files_packaged": files_added,
            "zip_bytes": zip_path.stat().st_size if zip_path.exists() else 0,
            "preview_url": f"http://{host}:{port}/preview/{slug}/",
            "qa": qa,
        }
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error packaging staging ZIP: {e}"


def list_staging_projects(host: str = "localhost", port: int = 8765) -> list:
    init_staging_dirs()
    out = []
    for entry in sorted(STAGING_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or not PROJECT_SLUG_RE.match(entry.name):
            continue
        files = [p for p in entry.rglob("*") if p.is_file()]
        zip_path = STAGING_DIR / f"{entry.name}.zip"
        out.append({
            "project": entry.name,
            "file_count": len(files),
            "has_index": (entry / "index.html").is_file(),
            "has_zip": zip_path.is_file(),
            "preview_url": f"http://{host}:{port}/preview/{entry.name}/",
        })
    return out


def _resolve_workspace_or_staging(rel_path: str, allow_staging_read: bool = False):
    init_staging_dirs()
    norm = (rel_path or "").strip().replace("\\", "/")
    if allow_staging_read and norm.lower().startswith("staging/"):
        return _safe_resolve(STAGING_DIR, norm[len("staging/"):])
    if norm.lower().startswith("workspace/"):
        norm = norm[len("workspace/"):]
    return _safe_resolve(WORKSPACE_DIR, norm)


def read_workspace_file(rel_path: str) -> str:
    init_staging_dirs()
    target, err = _resolve_workspace_or_staging(rel_path, allow_staging_read=True)
    if err:
        return err
    if not target.exists() or not target.is_file():
        return f"Error: file not found: {rel_path}"
    try:
        ext = target.suffix.lower()
        if ext in (".xlsx", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif"):
            raw = target.read_bytes()
            return browser_tools.extract_file_text(target.name, raw, max_chars=20000)
        text = target.read_text(encoding="utf-8", errors="replace")
        if len(text) > 20000:
            text = text[:20000] + f"\n... [truncated, total {len(text)} chars]"
        return text
    except Exception as e:
        return f"Error reading workspace file: {e}"


def list_workspace_files_json() -> list:
    """Return structured metadata for all files inside workspace/ for the UI Files drawer."""
    init_staging_dirs()
    root = WORKSPACE_DIR.resolve()
    items = []
    for p in sorted(root.rglob("*"), key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        low = rel.lower()
        if any(frag in low for frag in SENSITIVE_NAME_FRAGMENTS):
            continue
        st = p.stat()
        items.append({
            "relative_path": rel,
            "name": p.name,
            "ext": p.suffix.lower(),
            "size_bytes": st.st_size,
            "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        })
        if len(items) >= 300:
            break
    return items


def list_workspace_files(subdir: str = "") -> str:
    init_staging_dirs()
    sub = (subdir or "").strip().strip("/\\")
    if sub:
        target, err = _safe_resolve(WORKSPACE_DIR, sub)
        if err:
            return err
        if not target.exists() or not target.is_dir():
            return f"Error: workspace subfolder not found: {sub}"
        base = target
    else:
        base = WORKSPACE_DIR.resolve()
    root = WORKSPACE_DIR.resolve()
    lines = []
    for p in sorted(base.rglob("*"), key=lambda x: (not x.is_dir(), x.as_posix().lower())):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(frag in rel.lower() for frag in SENSITIVE_NAME_FRAGMENTS):
            continue
        lines.append(f"- {rel} ({p.stat().st_size:,} bytes)")
        if len(lines) >= 150:
            lines.append("... [showing first 150 files]")
            break
    if not lines:
        return "Workspace is currently empty (no files yet)."
    return f"Workspace files ({len(lines)}):\n" + "\n".join(lines)


def append_workspace_file(rel_path: str, content: str) -> str:
    init_staging_dirs()
    target, err = _safe_resolve(WORKSPACE_DIR, rel_path)
    if err:
        return err
    safety_err = _check_upload_or_write_safety(rel_path, str(content or ""))
    if safety_err:
        return safety_err
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(content or "")
        rel_app = target.relative_to(WORKSPACE_DIR.resolve()).as_posix()
        result = f"Appended {len(content or '')} characters to workspace/{rel_app} (total {target.stat().st_size:,} bytes)"
        if target.suffix.lower() == ".csv":
            result += ". " + csv_facts_text(rel_app, csv_file_facts(target))
        return result
    except Exception as e:
        return f"Error appending workspace file: {e}"


def csv_file_facts(target: Path) -> dict:
    """Read the actual CSV dimensions from disk. Row counts exclude the header."""
    raw = target.read_text(encoding="utf-8-sig", errors="replace")
    parsed = [r for r in csv.reader(io.StringIO(raw, newline="")) if r]
    headers = parsed[0] if parsed else []
    return {
        "rows": max(0, len(parsed) - 1),
        "columns": max((len(r) for r in parsed), default=0),
        "headers": headers,
        "bytes": target.stat().st_size,
        "empty": not raw.strip(),
    }


def csv_facts_text(rel: str, facts: dict) -> str:
    rows, cols = facts["rows"], facts["columns"]
    names = ", ".join(str(h) for h in facts["headers"][:30])
    if len(facts["headers"]) > 30:
        names += ", ..."
    state = "The file is empty." if facts["empty"] else "The file is not empty."
    return (f"Verified from disk: workspace/{rel} contains {rows} data row{'s' if rows != 1 else ''} "
            f"and {cols} column{'s' if cols != 1 else ''}"
            + (f" ({names})" if names else "")
            + f", {facts['bytes']:,} bytes. Data rows exclude the header row. {state}")


def create_csv(rel_path: str, headers, rows) -> str:
    """Create a clean RFC 4180 CSV inside workspace/."""
    init_staging_dirs()
    rp = (rel_path or "").strip()
    if rp and not rp.lower().endswith(".csv"):
        rp += ".csv"
    target, err = _safe_resolve(WORKSPACE_DIR, rp)
    if err:
        return err
    if not isinstance(rows, list):
        return "Error: 'rows' must be a list of lists or list of objects."
    hdr = list(headers) if isinstance(headers, list) and headers else []
    if not hdr and rows and isinstance(rows[0], dict):
        seen = []
        for r in rows:
            if isinstance(r, dict):
                for k in r.keys():
                    if k not in seen:
                        seen.append(k)
        hdr = seen
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        writer = csv.writer(buf)
        if hdr:
            writer.writerow([str(h) for h in hdr])
        row_count = 0
        for r in rows:
            if isinstance(r, dict):
                writer.writerow(["" if r.get(h) is None else str(r.get(h)) for h in hdr])
                row_count += 1
            elif isinstance(r, (list, tuple)):
                writer.writerow(["" if v is None else str(v) for v in r])
                row_count += 1
        target.write_text(buf.getvalue(), encoding="utf-8", newline="")
        rel = target.relative_to(WORKSPACE_DIR.resolve()).as_posix()
        facts = csv_file_facts(target)
        return (f"Created CSV workspace/{rel} ({facts['rows']} rows, {facts['columns']} columns, {facts['bytes']:,} bytes). "
                + csv_facts_text(rel, facts) + " Use these verified counts in your answer.")
    except Exception as e:
        return f"Error creating CSV: {e}"


def create_zip(rel_path: str, source_paths) -> str:
    """Package one or more workspace files/folders into a .zip inside workspace/."""
    init_staging_dirs()
    rp = (rel_path or "").strip()
    if rp and not rp.lower().endswith(".zip"):
        rp += ".zip"
    target, err = _safe_resolve(WORKSPACE_DIR, rp)
    if err:
        return err
    if isinstance(source_paths, str):
        source_paths = [source_paths]
    if not isinstance(source_paths, list) or not source_paths:
        return "Error: 'source_paths' must be a non-empty list of relative workspace paths."
    root = WORKSPACE_DIR.resolve()
    files_to_add = []
    for sp in source_paths:
        p, perr = _safe_resolve(WORKSPACE_DIR, str(sp))
        if perr:
            return perr
        if not p.exists():
            return f"Error: source path not found in workspace: {sp}"
        if p.is_file():
            files_to_add.append(p)
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.resolve() != target.resolve():
                    files_to_add.append(child)
    if not files_to_add:
        return "Error: no files matched source_paths."
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        added = 0
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            seen_arc = set()
            for f in files_to_add:
                if f.resolve() == target.resolve():
                    continue
                rel_p = f.relative_to(root)
                if _is_bundle_excluded(rel_p):
                    continue
                arc = rel_p.as_posix()
                if arc in seen_arc:
                    continue
                seen_arc.add(arc)
                zf.write(f, arcname=arc)
                added += 1
        rel = target.relative_to(root).as_posix()
        return f"Created ZIP workspace/{rel} ({added} file(s), {target.stat().st_size:,} bytes)."
    except Exception as e:
        return f"Error creating ZIP: {e}"


def copy_workspace_to_desktop(rel_path: str, desktop_path: Path, source: str = "") -> tuple:
    """Safely copy a workspace file into Desktop/LocalBot-Exports/ without overwriting existing files."""
    init_staging_dirs()
    if source == "staging" and rel_path.startswith("staging/"):
        target, err = _safe_resolve(STAGING_DIR, rel_path[len("staging/"):])
    elif source == "staging":
        target, err = None, "Error: invalid staged file path."
    else:
        target, err = _safe_resolve(WORKSPACE_DIR, rel_path)
    if err:
        return False, err, None
    if not target.exists() or not target.is_file():
        return False, f"Error: workspace file not found: {rel_path}", None
    export_dir = (desktop_path / "LocalBot-Exports").resolve()
    try:
        export_dir.mkdir(parents=True, exist_ok=True)
        dest = export_dir / target.name
        if dest.exists():
            stem = target.stem
            suf = target.suffix
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            dest = export_dir / f"{stem}-{stamp}{suf}"
            idx = 2
            while dest.exists():
                dest = export_dir / f"{stem}-{stamp}-{idx}{suf}"
                idx += 1
        if dest.resolve().parent != export_dir:
            return False, "Blocked: destination escapes Desktop/LocalBot-Exports.", None
        shutil.copy2(target, dest)
        return True, f"Copied to Desktop\\LocalBot-Exports\\{dest.name}", str(dest)
    except Exception as e:
        return False, f"Error copying to Desktop: {e}", None
def write_workspace_file(rel_path: str, content: str) -> str:
    target, err = _resolve_workspace_or_staging(rel_path, allow_staging_read=False)
    if err:
        return err
    text = str(content if content is not None else "")
    safety_err = _check_upload_or_write_safety(rel_path, text)
    if safety_err:
        return safety_err
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        rel_clean = target.relative_to(WORKSPACE_DIR.resolve()).as_posix()
        result = f"Wrote {len(text)} chars to workspace/{rel_clean}"
        if target.suffix.lower() == ".csv":
            result += ". " + csv_facts_text(rel_clean, csv_file_facts(target))
        return result
    except Exception as e:
        return f"Error writing workspace file: {e}"


def _list_available_csvs(limit: int = 25) -> list:
    out = []
    try:
        if WORKSPACE_DIR.exists():
            for p in sorted(WORKSPACE_DIR.rglob("*.csv")):
                if p.is_file():
                    out.append(str(p.relative_to(WORKSPACE_DIR)).replace("\\", "/"))
                    if len(out) >= limit:
                        break
    except Exception:
        pass
    return out


def _parse_csv_number(val: str):
    s = (val or "").strip()
    if not s:
        return None
    # Strip optional leading currency symbols, thousands commas, and trailing percent sign only.
    cleaned = re.sub(r"^([+-]?)[\$\u20ac\u00a3\u00a5]\s*", r"\1", s)
    cleaned = re.sub(r"^[\$\u20ac\u00a3\u00a5]\s*([+-]?)", r"\1", cleaned)
    cleaned = cleaned.replace(",", "").strip()
    if cleaned.endswith("%"):
        cleaned = cleaned[:-1].strip()
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", cleaned):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def csv_summary(rel_path: str) -> str:
    rel_clean = (rel_path or "").strip()
    if not rel_clean:
        avail = _list_available_csvs()
        return json.dumps({
            "error": "Missing rel_path for csv_summary.",
            "available_csvs": avail,
            "hint": "Pass one of available_csvs as rel_path.",
        }, indent=2)
    target, err = _resolve_workspace_or_staging(rel_clean, allow_staging_read=True)
    if err:
        return err
    if not target.exists() or not target.is_file():
        avail = _list_available_csvs()
        return json.dumps({
            "error": f"CSV file not found: {rel_clean}",
            "available_csvs": avail,
            "hint": "Pass one of available_csvs as rel_path.",
        }, indent=2)
    try:
        raw = target.read_text(encoding="utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(raw))
        cols = [c for c in (reader.fieldnames or []) if c is not None]
        rows = []
        non_empty = {c: 0 for c in cols}
        num_vals = {c: [] for c in cols}
        total_rows = 0
        all_parsed_rows = []
        for i, r in enumerate(reader):
            total_rows += 1
            row_dict = {c: r.get(c, "") for c in cols}
            if i < 15:
                rows.append(row_dict)
            if total_rows <= 5000:
                all_parsed_rows.append(row_dict)
            for c in cols:
                v = (r.get(c) or "").strip()
                if v != "":
                    non_empty[c] += 1
                    num = _parse_csv_number(v)
                    if num is not None:
                        num_vals[c].append(num)
        col_stats = {}
        for c in cols:
            st = {
                "non_empty": non_empty[c],
                "blank_or_missing": max(0, total_rows - non_empty[c]),
            }
            vals = num_vals[c]
            if vals and len(vals) >= max(1, int(non_empty[c] * 0.6)):
                pos = [v for v in vals if v > 0]
                zeros = sum(1 for v in vals if v == 0)
                st["min"] = round(min(vals), 4)
                st["max"] = round(max(vals), 4)
                st["avg"] = round(sum(vals) / len(vals), 4)
                st["sum"] = round(sum(vals), 4)
                st["zero_count"] = zeros
                if pos:
                    st["min_positive"] = round(min(pos), 4)
            col_stats[c] = st
        # Compute derived revenue summary when quantity + unit_price columns exist
        qty_col = next((c for c in cols if c.lower().strip() in ("units", "qty", "quantity", "units_sold")), None)
        price_col = next((c for c in cols if c.lower().strip() in ("unit_price", "price", "price_usd", "unit_cost")), None)
        prod_col = next((c for c in cols if c.lower().strip() in ("product", "item", "product_name", "name", "sku")), None)
        computed_revenue = None
        if qty_col and price_col and all_parsed_rows:
            total_rev = 0.0
            by_prod = {}
            for r in all_parsed_rows:
                q_num = _parse_csv_number(r.get(qty_col, ""))
                p_num = _parse_csv_number(r.get(price_col, ""))
                if q_num is not None and p_num is not None:
                    rev = q_num * p_num
                    total_rev += rev
                    if prod_col:
                        pk = (r.get(prod_col) or "Unknown").strip()
                        by_prod[pk] = round(by_prod.get(pk, 0.0) + rev, 2)
            computed_revenue = {
                "formula": f"{qty_col} * {price_col}",
                "total_revenue": round(total_rev, 2),
                "by_product": sorted(by_prod.items(), key=lambda kv: kv[1], reverse=True)[:10] if by_prod else [],
            }
        payload = {
            "file": rel_clean,
            "row_count": total_rows,
            "columns": cols,
            "column_stats": col_stats,
            "sample_rows": rows,
            "tip": "Use csv_query to filter, sort, or get top-N rows from large CSVs, and create_csv to export a summary CSV.",
        }
        if computed_revenue:
            payload["computed_revenue"] = computed_revenue
        return json.dumps(payload, indent=2)
    except Exception as e:
        return f"Error summarizing CSV: {e}"


def csv_query(
    rel_path: str,
    filter_column: str = "",
    filter_value: str = "",
    filter_contains: str = "",
    sort_by: str = "",
    sort_dir: str = "asc",
    limit: int = 20,
    columns=None,
) -> str:
    """Filter, sort, and inspect top-N rows from a workspace CSV with numeric-aware stats."""
    rel_clean = (rel_path or "").strip()
    if not rel_clean:
        avail = _list_available_csvs()
        return json.dumps({
            "error": "Missing required parameter: rel_path.",
            "available_csvs": avail,
            "hint": "Call csv_query again with rel_path set to one of available_csvs.",
        }, indent=2)

    target, err = _resolve_workspace_or_staging(rel_clean, allow_staging_read=True)
    if err:
        return err
    if not target.exists() or not target.is_file():
        avail = _list_available_csvs()
        return json.dumps({
            "error": f"CSV file not found: {rel_clean}",
            "available_csvs": avail,
            "hint": "Call csv_query again with rel_path set to one of available_csvs.",
        }, indent=2)

    try:
        lim = int(limit if limit not in (None, "") else 20)
    except Exception:
        lim = 20
    lim = max(1, min(100, lim))

    sdir_raw = str(sort_dir or "asc").strip().lower()
    desc = sdir_raw in ("desc", "descending", "high", "top", "reverse")

    try:
        raw = target.read_text(encoding="utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(raw))
        all_cols = [c for c in (reader.fieldnames or []) if c is not None]
        if not all_cols:
            return json.dumps({"file": rel_clean, "total_rows": 0, "matched_rows": 0, "columns": [], "rows": []}, indent=2)

        col_lookup = {c.strip().lower(): c for c in all_cols}

        def _resolve_col(name: str):
            n = (name or "").strip()
            if not n:
                return None, None
            if n in all_cols:
                return n, None
            low = n.lower()
            if low in col_lookup:
                return col_lookup[low], None
            # Common aliases (e.g. stock_status -> in_stock, name -> title)
            aliases = {
                "stock_status": ["in_stock", "stock", "availability"],
                "stock": ["in_stock", "stock_status", "availability"],
                "name": ["title", "product_name", "product"],
                "product": ["title", "name"],
            }
            for cand in aliases.get(low, []):
                if cand in col_lookup:
                    return col_lookup[cand], None
            return None, f"Column '{n}' not found. Available columns: {all_cols}"

        fcol, ferr = _resolve_col(filter_column)
        if ferr:
            return json.dumps({"error": ferr, "available_columns": all_cols}, indent=2)
        scol, serr = _resolve_col(sort_by)
        if serr:
            return json.dumps({"error": serr, "available_columns": all_cols}, indent=2)

        selected_cols = list(all_cols)
        explicit_cols = False
        auto_compacted = False
        if columns:
            if isinstance(columns, str):
                req_cols = [x.strip() for x in columns.split(",") if x.strip()]
            elif isinstance(columns, list):
                req_cols = [str(x).strip() for x in columns if str(x).strip()]
            else:
                req_cols = []
            resolved_sel = []
            for rc in req_cols:
                c_hit, _ = _resolve_col(rc)
                if c_hit and c_hit not in resolved_sel:
                    resolved_sel.append(c_hit)
            if resolved_sel:
                selected_cols = resolved_sel
                explicit_cols = True
        elif len(all_cols) > 6:
            # Auto-select a compact default column set so wide CSVs (long descriptions/URLs)
            # do not overflow tool output or force repeated retry steps.
            priority_names = (
                "title", "name", "product_name", "product", "sku", "id",
                "price", "sale_price", "regular_price",
                "in_stock", "stock_status", "stock", "availability", "status",
                "category", "categories", "brand", "url", "product_url", "link",
            )
            verbose_names = {
                "description", "short_description", "long_description", "body", "body_html",
                "html", "specs", "specifications", "images", "image_urls", "gallery",
                "tags", "notes", "raw", "content", "excerpt", "summary_html",
            }
            picked = []
            for must in (scol, fcol):
                if must and must not in picked:
                    picked.append(must)
            for pname in priority_names:
                c_hit = col_lookup.get(pname)
                if c_hit and c_hit not in picked:
                    picked.append(c_hit)
                    if len(picked) >= 7:
                        break
            if len(picked) < 6:
                for c in all_cols:
                    cl = c.strip().lower()
                    if c not in picked and cl not in verbose_names:
                        picked.append(c)
                        if len(picked) >= 6:
                            break
            if picked:
                selected_cols = picked
                auto_compacted = len(selected_cols) < len(all_cols)

        fval_clean = str(filter_value or "").strip()
        fcont_clean = str(filter_contains or "").strip()
        fval_low = fval_clean.lower()
        fcont_low = fcont_clean.lower()

        # Normalize common stock filter synonyms when filtering in_stock (Yes/No)
        stock_synonyms = {
            "out_of_stock": {"no", "out_of_stock", "out of stock", "false", "0"},
            "out of stock": {"no", "out_of_stock", "out of stock", "false", "0"},
            "in_stock": {"yes", "in_stock", "in stock", "true", "1"},
            "in stock": {"yes", "in_stock", "in stock", "true", "1"},
        }

        # Direct numeric comparison support in filter_value: >=500, <=100, >50, <20, !=0, ==42, =42
        num_filter_op = None
        num_filter_target = None
        if fval_clean:
            op_m = re.match(r"^\s*(>=|<=|!=|==|>|<|=)\s*(.+?)\s*$", fval_clean)
            if op_m:
                cand_num = _parse_csv_number(op_m.group(2))
                if cand_num is not None:
                    num_filter_op = "==" if op_m.group(1) == "=" else op_m.group(1)
                    num_filter_target = cand_num

        all_rows = []
        matched = []
        for r in reader:
            row_dict = {c: (r.get(c) if r.get(c) is not None else "") for c in all_cols}
            all_rows.append(row_dict)
            if fcol:
                cell = str(row_dict.get(fcol) or "").strip()
                cell_low = cell.lower()
                if fval_clean:
                    if num_filter_op is not None:
                        cell_num = _parse_csv_number(cell)
                        if cell_num is None:
                            continue
                        if num_filter_op == ">=" and not (cell_num >= num_filter_target):
                            continue
                        elif num_filter_op == "<=" and not (cell_num <= num_filter_target):
                            continue
                        elif num_filter_op == ">" and not (cell_num > num_filter_target):
                            continue
                        elif num_filter_op == "<" and not (cell_num < num_filter_target):
                            continue
                        elif num_filter_op == "!=" and not (cell_num != num_filter_target):
                            continue
                        elif num_filter_op == "==" and not (cell_num == num_filter_target):
                            continue
                    elif fval_low in stock_synonyms:
                        if cell_low not in stock_synonyms[fval_low]:
                            continue
                    elif cell_low != fval_low:
                        continue
                if fcont_clean:
                    if fcont_low not in cell_low:
                        continue
            matched.append(row_dict)

        # Numeric-aware sorting
        sort_mode = None
        if scol:
            non_empty_vals = [str(r.get(scol) or "").strip() for r in matched if str(r.get(scol) or "").strip() != ""]
            parsed_nums = [_parse_csv_number(v) for v in non_empty_vals]
            numeric_hits = sum(1 for x in parsed_nums if x is not None)
            use_numeric = bool(non_empty_vals) and (numeric_hits >= max(1, int(len(non_empty_vals) * 0.5)))
            sort_mode = "numeric" if use_numeric else "string"

            if use_numeric:
                present = []
                missing = []
                for r in matched:
                    num = _parse_csv_number(str(r.get(scol) or ""))
                    if num is None:
                        missing.append(r)
                    else:
                        present.append((num, r))
                present.sort(key=lambda pair: pair[0], reverse=desc)
                matched = [pair[1] for pair in present] + missing
            else:
                present = []
                missing = []
                for r in matched:
                    s = str(r.get(scol) or "").strip()
                    if s == "":
                        missing.append(r)
                    else:
                        present.append((s.lower(), r))
                present.sort(key=lambda pair: pair[0], reverse=desc)
                matched = [pair[1] for pair in present] + missing

        # Build numeric summary stats on sort_by (if numeric) and/or price column
        stat_cols = []
        if scol:
            stat_cols.append(scol)
        if "price" in col_lookup and col_lookup["price"] not in stat_cols:
            stat_cols.append(col_lookup["price"])
        numeric_summary = {}
        for sc in stat_cols:
            vals = []
            zeros = 0
            blanks = 0
            non_numeric = 0
            for r in matched:
                raw_v = str(r.get(sc) or "").strip()
                if raw_v == "":
                    blanks += 1
                    continue
                n = _parse_csv_number(raw_v)
                if n is None:
                    non_numeric += 1
                else:
                    vals.append(n)
                    if n == 0:
                        zeros += 1
            if vals:
                pos = [v for v in vals if v > 0]
                info = {
                    "numeric_count": len(vals),
                    "positive_count": len(pos),
                    "zero_priced_count": zeros,
                    "blank_or_missing_count": blanks,
                    "non_numeric_count": non_numeric,
                    "min": round(min(vals), 4),
                    "max": round(max(vals), 4),
                    "avg": round(sum(vals) / len(vals), 4),
                }
                if pos:
                    info["min_positive"] = round(min(pos), 4)
                    info["avg_positive"] = round(sum(pos) / len(pos), 4)
                numeric_summary[sc] = info

        max_cell_len = 400 if explicit_cols else 140
        cells_truncated = False
        out_rows = []
        for r in matched[:lim]:
            row_out = {}
            for c in selected_cols:
                val = str(r.get(c, "") if r.get(c, "") is not None else "")
                if "\n" in val or "\r" in val:
                    val = re.sub(r"\s+", " ", val).strip()
                if len(val) > max_cell_len:
                    val = val[:max_cell_len - 3].rstrip() + "..."
                    cells_truncated = True
                row_out[c] = val
            out_rows.append(row_out)
        result = {
            "file": rel_clean,
            "total_rows": len(all_rows),
            "matched_rows": len(matched),
            "returned_rows": len(out_rows),
            "columns": selected_cols,
            "columns_shown": selected_cols,
            "all_columns": all_cols,
            "filter": {
                "column": fcol or "",
                "value": fval_clean,
                "contains": fcont_clean,
            },
            "sort": {
                "by": scol or "",
                "dir": "desc" if desc else "asc",
                "mode": sort_mode or "none",
            },
            "numeric_summary": numeric_summary,
            "rows": out_rows,
        }
        if auto_compacted:
            result["columns_note"] = "Auto-selected compact default columns. Pass columns=[...] to inspect any other column in all_columns."
        if cells_truncated:
            result["cells_truncated"] = True
        return json.dumps(result, indent=2, ensure_ascii=False)
    except Exception as e:
        return f"Error querying CSV: {e}"


# ---------------- Hostinger Staging MCP Wrapper ----------------

def _hostinger_wrapper_path() -> Path:
    return Path(os.environ.get("HOSTINGER_MCP_WRAPPER", DEFAULT_HOSTINGER_WRAPPER))


def _hostinger_allowlist_path() -> Path:
    p = os.environ.get("HOSTINGER_ALLOWLIST_FILE")
    if p:
        return Path(p)
    w = _hostinger_wrapper_path()
    cand = w.parent / "staging-allowlist.json"
    if cand.exists():
        return cand
    return Path(DEFAULT_HOSTINGER_ALLOWLIST)


def _hostinger_token_env_path() -> Path:
    return Path(os.environ.get("HOSTINGER_TOKEN_ENV_FILE", DEFAULT_HOSTINGER_TOKEN_ENV))


def find_node_exe() -> str:
    env_node = (os.environ.get("HOSTINGER_NODE_EXE") or "").strip()
    if env_node and Path(env_node).is_file():
        return env_node
    found = shutil.which("node")
    if found:
        return found
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        node_candidates = sorted(
            ([os.path.join(local_app, "Programs", "nodejs", "node.exe")] if local_app else []),
            reverse=True,
        )
        for cand in node_candidates:
            if Path(cand).is_file():
                return cand
        for cand in (
            r"C:\Program Files\nodejs\node.exe",
            r"C:\Program Files (x86)\nodejs\node.exe",
        ):
            if Path(cand).is_file():
                return cand
    return ""


def _norm_host(h: str) -> str:
    if not isinstance(h, str):
        return ""
    s = h.strip().lower()
    s = re.sub(r"^[a-z]+://", "", s).split("/", 1)[0].split(":", 1)[0].rstrip(".")
    return s


def _glob_to_re(pattern: str) -> re.Pattern:
    esc = re.escape(pattern.lower()).replace(r"\*", "[a-z0-9.-]+")
    return re.compile("^" + esc + "$")


def load_hostinger_allowlist() -> dict:
    ap = _hostinger_allowlist_path()
    try:
        if ap.is_file():
            data = json.loads(ap.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "patterns": list(data.get("patterns") or DEFAULT_STAGING_PATTERNS),
                    "domains": list(data.get("domains") or []),
                }
    except Exception:
        pass
    return {"patterns": list(DEFAULT_STAGING_PATTERNS), "domains": []}


def is_hostinger_staging_domain(domain: str) -> bool:
    h = _norm_host(domain)
    if not h or "." not in h or " " in h:
        return False
    al = load_hostinger_allowlist()
    if h in [_norm_host(d) for d in al.get("domains", [])]:
        return True
    return any(_glob_to_re(p).match(h) for p in al.get("patterns", []))


def validate_hostinger_upload_args(args: dict):
    if not isinstance(args, dict):
        return False, "Blocked: invalid upload arguments."
    project = str(args.get("project") or "").strip()
    domain = _norm_host(str(args.get("domain") or ""))
    remote_path = str(args.get("remote_path") or "").strip()
    # Hard-block any destructive, live, DNS, SSL, DB, or admin operation in args
    op_low = str(args.get("operation") or "").strip().lower()
    if op_low:
        for word in HOSTINGER_BLOCKED_OPS:
            if word in op_low:
                return False, f"Blocked by staging-only policy: operation '{op_low}' ({word}) is hard-blocked without explicit HITL."
    rp_low = remote_path.lower().replace("\\", "/")
    if ".." in rp_low or "public_html" in rp_low or "wp-config" in rp_low or ".htaccess" in rp_low or "wp-admin" in rp_low:
        return False, f"Blocked by staging-only policy: remote_path '{remote_path}' targets a protected or live production path."
    if any(w in rp_low for w in HOSTINGER_FORBIDDEN_WORDS):
        return False, "Blocked by staging-only policy: destructive path/action is hard-blocked."
    if args.get("plugin_url") or args.get("install_plugin"):
        return False, "Blocked by staging-only policy: unverified plugin URL installation is hard-blocked."
    slug, err = validate_project_slug(project)
    if err:
        return False, err
    proj_dir = (STAGING_DIR / slug).resolve()
    if not proj_dir.exists() or not proj_dir.is_dir():
        return False, f"Error: staging project folder not found: staging/{slug}"
    if not domain:
        return False, "Blocked: target staging domain is required (e.g., staging.example.com)."
    if not is_hostinger_staging_domain(domain):
        al = load_hostinger_allowlist()
        return False, (
            f"Blocked by staging-only policy: '{domain}' is NOT an allowlisted staging domain "
            f"(allowed patterns: {', '.join(al['patterns'])}). Live production domains are hard-blocked."
        )
    return True, {
        "project": slug,
        "local_folder": str(proj_dir),
        "domain": domain,
        "username": str(args.get("username") or "").strip(),
        "remote_path": remote_path or "/",
    }


def get_hostinger_status() -> dict:
    wp = _hostinger_wrapper_path()
    node = find_node_exe()
    env_file = _hostinger_token_env_path()
    has_env_token = bool(os.environ.get("HOSTINGER_API_TOKEN", "").strip()) or env_file.is_file()
    al = load_hostinger_allowlist()
    ready = wp.is_file() and bool(node) and has_env_token
    status = "not_configured"
    if ready:
        status = "connected" if _hostinger_last_test.get("ok") is True else "ready"
    return {
        "status": status,
        "wrapper_path": str(wp) if os.environ.get("HOSTINGER_MCP_WRAPPER") else "",
        "wrapper_exists": wp.is_file(),
        "node_found": bool(node),
        "node_path": node,
        "token_configured": has_env_token,
        "allowlist_patterns": al["patterns"],
        "allowlist_domains": al["domains"],
        "last_test_ok": _hostinger_last_test.get("ok"),
        "last_test_at": _hostinger_last_test.get("at"),
        "last_test_summary": _hostinger_last_test.get("summary") or "",
    }


def _call_hostinger_mcp(mcp_tool: str, arguments: dict, timeout: int = 35):
    st = get_hostinger_status()
    if not st["wrapper_exists"]:
        return False, f"Hostinger staging wrapper not found at {st['wrapper_path']}"
    if not st["node_found"]:
        return False, "Node.js binary not found for Hostinger staging wrapper."
    if not st["token_configured"]:
        return False, "Hostinger API token env file not configured."

    env = os.environ.copy()
    if not env.get("HOSTINGER_API_TOKEN"):
        env["HOSTINGER_TOKEN_ENV_FILE"] = str(_hostinger_token_env_path())
    env["DEBUG"] = "false"

    proc = None
    try:
        proc = subprocess.Popen(
            [st["node_path"], st["wrapper_path"]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=NO_WINDOW_FLAGS,
        )

        def send(msg):
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()

        def read_resp(expected_id):
            deadline = datetime.now(timezone.utc).timestamp() + timeout
            while datetime.now(timezone.utc).timestamp() < deadline:
                line = proc.stdout.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("id") == expected_id:
                    return obj
            return None

        send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "cuddybots", "version": "2.1.2"},
            },
        })
        init_r = read_resp(1)
        if not init_r or "error" in init_r:
            err_msg = (init_r or {}).get("error", {}).get("message", "wrapper initialize failed")
            return False, f"Hostinger MCP init failed: {err_msg}"

        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": mcp_tool, "arguments": arguments},
        })
        call_r = read_resp(2)
        if not call_r:
            return False, "Hostinger MCP timed out waiting for response."
        if "error" in call_r:
            return False, str(call_r["error"].get("message") or call_r["error"])
        content = (call_r.get("result") or {}).get("content") or []
        texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        combined = "\n".join(texts).strip()
        if (call_r.get("result") or {}).get("isError"):
            return False, combined or "Hostinger MCP returned an error."
        return True, combined or json.dumps(call_r.get("result") or {})
    except Exception as e:
        return False, f"Hostinger MCP error: {e}"
    finally:
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass


def _parse_websites_payload(raw_text: str) -> list:
    try:
        obj = json.loads(raw_text)
        if isinstance(obj, dict) and isinstance(obj.get("data"), list):
            return obj["data"]
        if isinstance(obj, list):
            return obj
    except Exception:
        pass
    return []


def hostinger_list_staging() -> str:
    ok, raw = _call_hostinger_mcp(
        "execute-read",
        {"operation": "hosting_websites_list", "params": {"per_page": 100}},
    )
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not ok:
        _hostinger_last_test.update({"ok": False, "at": now_iso, "summary": raw[:200]})
        return f"Error: {raw}"

    sites = _parse_websites_payload(raw)
    al = load_hostinger_allowlist()
    staging_sites = []
    live_sites = []
    for s in sites:
        if not isinstance(s, dict):
            continue
        dom = _norm_host(str(s.get("domain") or ""))
        if not dom:
            continue
        item = {
            "domain": dom,
            "username": s.get("username") or "",
            "website_type": s.get("website_type") or "",
            "is_enabled": bool(s.get("is_enabled", True)),
        }
        if is_hostinger_staging_domain(dom):
            staging_sites.append(item)
        else:
            live_sites.append(dom)

    summary = f"{len(staging_sites)} staging host(s), {len(live_sites)} live host(s) locked"
    _hostinger_last_test.update({"ok": True, "at": now_iso, "summary": summary})
    return json.dumps({
        "ok": True,
        "allowlist_patterns": al["patterns"],
        "staging_sites": staging_sites,
        "live_sites_locked_count": len(live_sites),
        "note": "Uploads are ONLY permitted to allowlisted staging_sites and require the user's Approve click. Live sites and deletes are hard-blocked.",
    }, indent=2)


def hostinger_upload_staging(args: dict):
    ok_val, info = validate_hostinger_upload_args(args)
    if not ok_val:
        return False, info

    project = info["project"]
    domain = info["domain"]
    username = info["username"]

    # Package clean ZIP first
    pkg_raw = package_staging_zip(project)
    try:
        pkg = json.loads(pkg_raw)
    except Exception:
        return False, f"Failed to package staging ZIP before upload: {pkg_raw}"
    if not pkg.get("ok") or not pkg.get("zip_path"):
        return False, f"Failed to package staging ZIP: {pkg_raw}"

    zip_path = pkg["zip_path"]

    # If username wasn't provided, try resolving it from hosting_websites_list
    if not username:
        ok_l, raw_l = _call_hostinger_mcp(
            "execute-read",
            {"operation": "hosting_websites_list", "params": {"domain": domain, "per_page": 25}},
        )
        if ok_l:
            for s in _parse_websites_payload(raw_l):
                if _norm_host(str(s.get("domain") or "")) == domain and s.get("username"):
                    username = str(s["username"])
                    break

    if username:
        ok_u, res = _call_hostinger_mcp(
            "execute-destructive",
            {
                "operation": "hosting_websites_deploy-static-site-archive",
                "params": {
                    "username": username,
                    "domain": domain,
                    "archive_path": zip_path,
                },
            },
            timeout=90,
        )
    else:
        ok_u, res = _call_hostinger_mcp(
            "execute-destructive",
            {
                "operation": "hosting_deploy",
                "params": {
                    "domain": domain,
                    "path": info["local_folder"],
                },
            },
            timeout=90,
        )
    if not ok_u:
        return False, f"Hostinger staging upload failed: {res}"
    return True, f"Uploaded staging/{project} ({pkg.get('files_packaged', 0)} files) to {domain}.\n{res[:1500]}"


def verify_staging_url(url: str, check_public_url_fn=None, allow_local: bool = False, timeout: int = 12) -> dict:
    """Post-deploy verification: checks HTTP status and scans body for PHP/WordPress fatal errors."""
    target = (url or "").strip()
    if not target or not re.match(r"^https?://", target, re.I):
        return {"ok": False, "url": target, "error": "Invalid staging URL."}
    if not allow_local and check_public_url_fn is not None:
        pub_err = check_public_url_fn(target)
        if pub_err:
            return {"ok": False, "url": target, "error": pub_err}
    req = urllib.request.Request(
        target,
        headers={"User-Agent": "Cuddybots-Verifier/2.1.2", "Accept": "text/html,*/*;q=0.8"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=max(3, int(timeout or 12))) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read(200_000).decode("utf-8", errors="replace")
            if status >= 400:
                return {"ok": False, "status": status, "url": target, "error": f"HTTP {status} error on staging URL."}
            if len((body or "").strip()) < 20:
                return {
                    "ok": False,
                    "status": status,
                    "url": target,
                    "error": f"WSOD detected: staging URL returned HTTP {status} with a blank or nearly empty body ({len((body or '').strip())} bytes).",
                }
            for pat in PHP_ERROR_PATTERNS:
                m = pat.search(body)
                if m:
                    start = max(0, m.start() - 40)
                    excerpt = re.sub(r"<[^>]+>", " ", body[start:m.end() + 160])
                    excerpt = re.sub(r"\s+", " ", excerpt).strip()[:220]
                    return {
                        "ok": False,
                        "status": status,
                        "url": target,
                        "error": f"PHP/WordPress runtime error detected: {excerpt}",
                    }
            return {"ok": True, "status": status, "url": target}
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "url": target, "error": f"HTTP {e.code} {e.reason}"}
    except Exception as e:
        return {"ok": False, "status": 0, "url": target, "error": f"Verification request failed: {e}"}


# ---------------- WordPress Staging Safety & Config ----------------

def is_wpstaging_staging_url(url: str):
    raw = (url or "").strip()
    if not raw:
        return False, "Staging URL is required."
    try:
        parts = urllib.parse.urlsplit(raw)
    except Exception:
        return False, "Invalid staging URL."
    if parts.scheme not in ("http", "https"):
        return False, "Staging URL must start with http:// or https://."
    host = _norm_host(parts.hostname or "")
    if not host or "." not in host:
        return False, "Staging URL must include a valid staging hostname."
    low_path = (parts.path or "").lower()
    if any(w in low_path for w in ("replace", "delete", "destroy", "wipe", "reset")):
        return False, "Blocked: WordPress Replace and destructive endpoints are hard-blocked."
    patterns = list(DEFAULT_STAGING_PATTERNS) + list(WPSTAGING_EXTRA_PATTERNS)
    if not any(_glob_to_re(p).match(host) for p in patterns):
        return False, (
            f"Blocked by staging-only policy: '{host}' does not match a staging hostname pattern "
            f"(e.g. staging.*, *.staging.*, dev.*, preview.*, *.stackstaging.com, *.temp-dns.com). "
            "Live production WordPress URLs are hard-blocked."
        )
    return True, f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "") + (parts.path.rstrip("/") if parts.path and parts.path != "/" else "")


def test_wpstaging_staging(cfg: dict, check_public_url_fn) -> dict:
    url = (cfg.get("staging_url") or "").strip()
    ok_u, norm_or_err = is_wpstaging_staging_url(url)
    if not ok_u:
        return {"ok": False, "error": norm_or_err}
    pub_err = check_public_url_fn(norm_or_err)
    if pub_err:
        return {"ok": False, "error": pub_err}
    user = (cfg.get("username") or "").strip()
    pwd = (cfg.get("app_password") or "").strip()
    endpoint = norm_or_err + ("/wp-json/wp/v2/" + "users" + "/me" if (user and pwd) else "/wp-json/")
    headers = {"User-Agent": "Cuddybots/2.1.2", "Accept": "application/json"}
    if user and pwd:
        tok = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {tok}"
    req = urllib.request.Request(endpoint, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read(100_000).decode("utf-8", errors="replace"))
            name = data.get("name") or data.get("slug") or norm_or_err
            return {"ok": True, "status": resp.status, "site_or_user": str(name), "endpoint": endpoint}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code} {e.reason}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------- Built-In Read-Only SEO/AEO & WooCommerce Auditor ----------------

class _AuditHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta_description = ""
        self.meta_robots = ""
        self.canonical = ""
        self.open_graph = {}
        self.h1 = []
        self.h2 = []
        self.json_ld_raw = []
        self.img_total = 0
        self.img_with_alt = 0
        self.woo_detected = False
        self.woo_dom_prices = []
        self._in_title = False
        self._in_h1 = False
        self._in_h2 = False
        self._in_jsonld = False
        self._in_price = False
        self._skip = 0
        self._buf = []
        self._price_buf = []
        self._body_text = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        cls = ad.get("class", "").lower()
        if "woocommerce" in cls or "wc-block" in cls or "add_to_cart" in cls:
            self.woo_detected = True
        if "woocommerce-price-amount" in cls:
            self.woo_detected = True
            self._in_price = True
            self._price_buf = []
        if t == "title":
            self._in_title = True
            self._buf = []
        elif t == "h1":
            self._in_h1 = True
            self._buf = []
        elif t == "h2":
            self._in_h2 = True
            self._buf = []
        elif t == "meta":
            nm = ad.get("name", "").strip().lower()
            prop = ad.get("property", "").strip().lower()
            content_val = ad.get("content", "").strip()
            if nm == "description" and not self.meta_description:
                self.meta_description = content_val
            elif nm == "robots":
                if content_val:
                    self.meta_robots = (self.meta_robots + ", " + content_val).strip(", ")
            elif nm == "generator" and "woocommerce" in content_val.lower():
                self.woo_detected = True
            if prop in ("og:title", "og:description", "og:image", "og:url", "og:type") and content_val:
                self.open_graph.setdefault(prop, content_val[:300])
        elif t == "link":
            rel = ad.get("rel", "").lower().split()
            if "canonical" in rel and ad.get("href"):
                self.canonical = ad.get("href", "").strip()
            if "woocommerce" in ad.get("href", "").lower():
                self.woo_detected = True
        elif t == "script":
            self._skip += 1
            if "ld+json" in ad.get("type", "").lower():
                self._in_jsonld = True
                self._buf = []
        elif t in ("style", "noscript", "svg"):
            self._skip += 1
        elif t == "img":
            self.img_total += 1
            if ad.get("alt", "").strip():
                self.img_with_alt += 1

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title" and self._in_title:
            self.title = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            self._in_title = False
        elif t == "h1" and self._in_h1:
            txt = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if txt:
                self.h1.append(txt[:160])
            self._in_h1 = False
        elif t == "h2" and self._in_h2:
            txt = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if txt and len(self.h2) < 25:
                self.h2.append(txt[:160])
            self._in_h2 = False
        elif t == "script":
            if self._in_jsonld:
                self.json_ld_raw.append("".join(self._buf).strip())
                self._in_jsonld = False
            if self._skip > 0:
                self._skip -= 1
        elif t in ("style", "noscript", "svg"):
            if self._skip > 0:
                self._skip -= 1
        elif self._in_price and t in ("span", "bdi", "p", "div"):
            p = re.sub(r"\s+", " ", "".join(self._price_buf)).strip()
            if p and len(self.woo_dom_prices) < 20:
                self.woo_dom_prices.append(p)
            self._in_price = False

    def handle_data(self, data):
        if self._in_title or self._in_h1 or self._in_h2 or self._in_jsonld:
            self._buf.append(data)
        if self._in_price:
            self._price_buf.append(data)
        if self._skip == 0 and data:
            self._body_text.append(data)


def _extract_jsonld_info(raw_blobs: list):
    types = []
    products = []

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        t = node.get("@type")
        if isinstance(t, str):
            types.append(t)
        elif isinstance(t, list):
            for x in t:
                if isinstance(x, str):
                    types.append(x)
        t_list = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
        if any(str(x).lower() == "product" for x in t_list):
            offers = node.get("offers")
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            if not isinstance(offers, dict):
                offers = {}
            price = offers.get("price") or offers.get("lowPrice") or ""
            curr = offers.get("priceCurrency") or ""
            avail = str(offers.get("availability") or "").split("/")[-1]
            products.append({
                "name": str(node.get("name") or "")[:120],
                "price": f"{curr} {price}".strip() if price != "" else "",
                "availability": avail,
            })
        for v in node.values():
            if isinstance(v, (dict, list)):
                walk(v)

    errors = []
    for idx, blob in enumerate(raw_blobs):
        if not blob:
            continue
        try:
            walk(json.loads(blob))
        except Exception as e:
            errors.append(f"JSON-LD block #{idx + 1}: {e}")
    return sorted(set(types)), products[:15], errors


def audit_url(url: str, check_public_url_fn, safe_redirect_cls, user_agent: str) -> str:
    url = (url or "").strip()
    if not url:
        return "Error: missing url."
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    reason = check_public_url_fn(url)
    if reason:
        return reason

    redirect_chain = []

    class _TrackingRedirectHandler(safe_redirect_cls):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            redirect_chain.append({"status": code, "from": req.full_url, "to": newurl})
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(_TrackingRedirectHandler())
    req = urllib.request.Request(url, headers={
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }, method="GET")

    status = 0
    final_url = url
    ctype = ""
    x_robots = ""
    body = ""
    try:
        with opener.open(req, timeout=15) as resp:
            status = getattr(resp, "status", 200)
            final_url = resp.geturl()
            r2 = check_public_url_fn(final_url)
            if r2:
                return r2
            ctype = resp.headers.get("Content-Type", "") or ""
            x_robots = resp.headers.get("X-Robots-Tag", "") or ""
            raw = resp.read(2_500_000)
            charset = "utf-8"
            m = re.search(r"charset=([\w-]+)", ctype, re.I)
            if m:
                charset = m.group(1)
            body = raw.decode(charset, errors="replace")
    except urllib.error.HTTPError as e:
        status = e.code
        ctype = e.headers.get("Content-Type", "") if e.headers else ""
        x_robots = e.headers.get("X-Robots-Tag", "") if e.headers else ""
        try:
            body = e.read(500_000).decode("utf-8", errors="replace")
        except Exception:
            body = ""
    except Exception as e:
        return f"Error auditing {url}: {getattr(e, 'reason', e)}"

    parser = _AuditHTMLParser()
    try:
        parser.feed(body)
    except Exception:
        pass

    json_ld_types, ld_products, json_ld_errors = _extract_jsonld_info(parser.json_ld_raw)
    body_text_joined = " ".join(parser._body_text)
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'’-]*", body_text_joined)
    word_count = len(words)

    robots_combined = ", ".join(x for x in (parser.meta_robots, x_robots) if x).strip()
    raw_noindex = "noindex" in robots_combined.lower()

    # Detect WAF / bot-challenge interstitials so we never falsely report a live page as noindex
    body_low = body.lower()
    title_low = (parser.title or "").lower()
    challenge_markers = (
        "just a moment",
        "checking your browser",
        "cf-browser-verification",
        "challenge-platform",
        "hcaptcha",
        "turnstile",
        "verify you are human",
        "bot protection",
        "litespeed",
        "one more step",
    )
    bot_challenge = (
        (status in (403, 429, 503) and any(m in body_low or m in title_low for m in challenge_markers))
        or (raw_noindex and word_count < 80 and any(m in body_low or m in title_low for m in challenge_markers))
    )
    noindex = raw_noindex and not bot_challenge

    missing_alt = max(0, parser.img_total - parser.img_with_alt)
    alt_pct = round((parser.img_with_alt / parser.img_total) * 100, 1) if parser.img_total else 100.0

    issues = []
    if bot_challenge:
        issues.append("Bot-challenge interstitial detected (meta tags on this challenge page do not reflect the live page)")
    if status >= 400:
        issues.append(f"HTTP error status {status}")
    if not parser.title:
        issues.append("Missing <title> tag")
    elif len(parser.title) < 25 or len(parser.title) > 65:
        issues.append(f"Title length is {len(parser.title)} chars (target 30-60)")
    if not parser.meta_description:
        issues.append("Missing meta description")
    elif len(parser.meta_description) < 70 or len(parser.meta_description) > 165:
        issues.append(f"Meta description length is {len(parser.meta_description)} chars (target 120-160)")
    if not parser.canonical:
        issues.append("Missing canonical link tag")
    if noindex:
        issues.append("Page is marked noindex")
    if len(parser.h1) == 0:
        issues.append("Missing H1 heading")
    elif len(parser.h1) > 1:
        issues.append(f"Multiple H1 headings ({len(parser.h1)})")
    if not json_ld_types:
        issues.append("No JSON-LD structured data found")
    if json_ld_errors:
        issues.append(f"{len(json_ld_errors)} JSON-LD parse error(s)")
    if missing_alt > 0:
        issues.append(f"{missing_alt} of {parser.img_total} image(s) missing alt text")

    woo_detected = parser.woo_detected or bool(ld_products)
    woo_summary = {
        "detected": woo_detected,
        "jsonld_products_count": len(ld_products),
        "sample_products": ld_products[:10],
        "dom_prices_found": parser.woo_dom_prices[:12],
    }

    report = {
        "url": url,
        "final_url": final_url,
        "redirect_chain": redirect_chain,
        "http_status": status,
        "content_type": ctype,
        "title": parser.title,
        "title_length": len(parser.title),
        "meta_description": parser.meta_description,
        "meta_description_length": len(parser.meta_description),
        "canonical": parser.canonical,
        "robots": robots_combined or "index, follow (default)",
        "x_robots_tag": x_robots,
        "noindex": noindex,
        "bot_challenge_detected": bot_challenge,
        "h1_count": len(parser.h1),
        "h1": parser.h1[:5],
        "h2_count": len(parser.h2),
        "h2": parser.h2[:15],
        "json_ld_types": json_ld_types,
        "json_ld_errors": json_ld_errors,
        "open_graph": parser.open_graph,
        "word_count": word_count,
        "images": {
            "total": parser.img_total,
            "with_alt": parser.img_with_alt,
            "missing_alt": missing_alt,
            "alt_coverage_pct": alt_pct,
        },
        "woocommerce": woo_summary,
        "issues": issues,
    }
    return json.dumps(report, indent=2)

# ---------------- Staged page inventory and verification ----------------
class _PageInventory(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.buttons = []
        self.fields = []
        self.scripts = []
        self._button = None
        self._script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self._script = True
        if tag == "button" or a.get("role") == "button":
            self._button = {"tag": tag, "text": [], "aria": a.get("aria-label") or a.get("title") or ""}
        kind = (a.get("type") or "text").lower() if tag == "input" else tag
        if tag == "input" and kind in ("button", "submit", "reset"):
            self.buttons.append(a.get("value") or kind.title())
        elif tag in ("input", "select", "textarea") and kind != "hidden":
            name = a.get("aria-label") or a.get("placeholder") or a.get("name") or a.get("id") or kind
            self.fields.append(str(name) + " (" + kind + ")")

    def handle_endtag(self, tag):
        if tag == "script":
            self._script = False
        if self._button is not None and tag == self._button["tag"]:
            label = " ".join(" ".join(self._button["text"]).split()) or self._button["aria"]
            if label:
                self.buttons.append(label)
            self._button = None

    def handle_data(self, data):
        if self._script:
            self.scripts.append(data)
        elif self._button is not None:
            self._button["text"].append(data)


def staging_page_files(project: str) -> list:
    slug, err = validate_project_slug(project)
    if err:
        return []
    root = (STAGING_DIR / slug).resolve()
    if not root.is_dir() or not root.is_relative_to(STAGING_DIR.resolve()):
        return []
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink() and not _is_bundle_excluded(p.relative_to(root)) and p.resolve().is_relative_to(root):
            out.append(p)
            if len(out) >= 300:
                break
    return out


def list_ui_files_json() -> list:
    items = list_workspace_files_json()
    if not STAGING_DIR.is_dir():
        return items
    staged = []
    for project in sorted(STAGING_DIR.iterdir()):
        if not project.is_dir() or not PROJECT_SLUG_RE.match(project.name):
            continue
        for p in staging_page_files(project.name):
            rel = p.relative_to((STAGING_DIR / project.name).resolve()).as_posix()
            st = p.stat()
            entry = {
                "relative_path": "staging/" + project.name + "/" + rel,
                "name": p.name,
                "ext": p.suffix.lower(),
                "size_bytes": st.st_size,
                "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                "source": "staging",
            }
            if p.suffix.lower() in (".html", ".htm"):
                suffix = "" if rel == "index.html" else urllib.parse.quote(rel, safe="/")
                entry["preview_path"] = "/preview-view/" + project.name + "/" + suffix
            staged.append(entry)
    staged.sort(key=lambda x: x["modified_at"], reverse=True)
    return sorted(items + staged[:300], key=lambda x: x["modified_at"], reverse=True)


def inspect_staging_page(target: Path) -> dict:
    text = target.read_text(encoding="utf-8", errors="replace")
    parser = _PageInventory()
    parser.feed(text)
    raw = text
    try:
        project = target.resolve().relative_to(STAGING_DIR.resolve()).parts[0]
    except (ValueError, IndexError):
        project = ""
    assets = list(dict.fromkeys(staging_page_files(project))) if project else []
    for p in assets:
        if p.suffix.lower() in (".js", ".css") and p.stat().st_size < 2000000:
            extra = p.read_text(encoding="utf-8", errors="replace")
            raw += "\n" + extra
            if p.suffix.lower() == ".js":
                parser.scripts.append(extra)
    scripts = "\n".join(parser.scripts)
    dynamic = []
    if re.search(r"createElement\s*\(|<button\b|\b(?:innerHTML|insertAdjacentHTML)\b", scripts, re.I):
        for m in re.finditer(r"<button\b[^>]*>(.*?)</button>", scripts, re.I | re.S):
            label = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            if label and "$" not in label:
                dynamic.append(html.unescape(label))
        dynamic.extend(m.group(2).strip() for m in re.finditer(
            r"""\.(?:textContent|innerText|innerHTML)\s*=\s*(['"])([^'"]{1,80})\1""", scripts))
        for m in re.finditer(r"\[([^\[\]\n]{1,300})\]", scripts):
            values = [v.strip().strip("'\"") for v in m.group(1).split(",")]
            if all(re.fullmatch(r"-?\d+(?:\.\d+)?%?", v) for v in values):
                dynamic.extend(values)
    return {
        "buttons": list(dict.fromkeys(parser.buttons)),
        "dynamic": list(dict.fromkeys(dynamic)),
        "fields": list(dict.fromkeys(parser.fields)),
        "raw": raw,
    }


def inventory_text(info: dict, include_dynamic: bool = True) -> str:
    parts = ["Buttons: " + (", ".join(info["buttons"][:30]) if info["buttons"] else "none declared in HTML")]
    if include_dynamic:
        dyn = [v for v in info["dynamic"] if v not in info["buttons"]]
        if dyn:
            parts.append("Possible script-generated values: " + ", ".join(dyn[:30]))
    if info["fields"]:
        parts.append("Input fields: " + ", ".join(info["fields"][:20]))
    return ". ".join(parts) + "."


def read_internal_preview(url: str, port: int = 8765):
    """Read this app's own staged preview from disk. Other URLs return None."""
    value = str(url or "").strip().strip("<>\"'")
    try:
        parts = urllib.parse.urlsplit(value)
        requested_port = parts.port
    except ValueError:
        return None
    if parts.scheme:
        if parts.scheme not in ("http", "https"):
            return None
        if (parts.hostname or "").lower() not in ("localhost", "127.0.0.1", "::1"):
            return None
        if parts.username or parts.password:
            return None
        effective = requested_port or (443 if parts.scheme == "https" else 80)
        # Built-in instructions mention the default port. This only reads a staged file.
        if effective not in (int(port), 8765):
            return None
    elif parts.netloc or not value.startswith(("/preview/", "/preview-view/")):
        return None
    m = re.match(r"^/(?:preview|preview-view)/([^/]+)(?:/(.*))?$", parts.path)
    if not m:
        return None
    slug, err = validate_project_slug(urllib.parse.unquote(m.group(1)))
    if err:
        return err
    sub = urllib.parse.unquote(m.group(2) or "")
    if not sub or sub.endswith("/"):
        sub += "index.html"
    project = (STAGING_DIR / slug).resolve()
    if not project.is_relative_to(STAGING_DIR.resolve()):
        return "Blocked: preview path escapes staging."
    target, err = _safe_resolve(project, sub)
    if err:
        return err
    if target.is_dir():
        target = target / "index.html"
    if not target.is_file():
        return "Error: preview file not found: staging/" + slug + "/" + sub
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
        rel = target.relative_to(project).as_posix()
        result = "Verified local preview from saved file staging/" + slug + "/" + rel + " (" + str(target.stat().st_size) + " bytes)."
        if target.suffix.lower() in (".html", ".htm"):
            import reliable_tasks
            problem = reliable_tasks.html_problem(text)
            result += "\nHTML check: " + (str(problem) if problem else "complete document.")
            result += "\n" + inventory_text(inspect_staging_page(target))
        return result + "\n\n" + (text if len(text) <= 12000 else text[:12000] + "\n... [truncated]")
    except OSError as e:
        return "Error reading preview: " + str(e)


def _norm_label(value: str) -> str:
    return re.sub(r"[^\w%+]+", " ", str(value or "").lower()).strip()


def verify_page_reply(reply: str, written_files: list) -> str:
    """Replace inaccurate descriptions of a saved page with controls read from disk."""
    pages = []
    for f in dict.fromkeys(written_files or []):
        f = str(f).replace("\\", "/")
        if f.startswith("staging/") and f.lower().endswith((".html", ".htm")):
            target, err = _safe_resolve(STAGING_DIR, f[len("staging/"):])
            if not err and target and target.is_file():
                try:
                    pages.append((f, inspect_staging_page(target)))
                except OSError:
                    pass
    if not pages or not reply:
        return reply
    buttons = [b for _, inf in pages for b in inf["buttons"] + inf["dynamic"]]
    button_norm = {_norm_label(b) for b in buttons}
    numeric = set()
    raw = "\n".join(inf["raw"] for _, inf in pages).lower()
    for b in buttons:
        for n in re.findall(r"\d+(?:\.\d+)?%?", b):
            numeric.update((n, n.rstrip("%")))

    features = [
        (r"\bdark[ -]mode\b|\bdark theme\b", r"dark|theme"),
        (r"\breset button\b|\bbutton (?:to|for) reset\b", r"reset|clear|start over"),
        (r"\bprint(?:ing)? button\b|\bbutton (?:to|for) print\b", r"print"),
        (r"\b(?:download|export) (?:button|option|feature)\b|\bbutton (?:to|for) (?:download|export)\b", r"download|export|\.csv"),
        (r"\bcopy button\b|\bbutton (?:to|for) copy\b", r"copy|clipboard"),
        (r"\bundo button\b|\bbutton (?:to|for) undo\b", r"undo"),
        (r"\bcustom (?:number|split|people|percentage|percent|tip) (?:input|field)\b", r"<input\b|<select\b|<textarea\b|createelement"),
        (r"\bsearch (?:bar|box|input)\b", r"search|filter|<input\b"),
        (r"\bdropdown\b", r"<select\b|dropdown|details|menu"),
    ]
    num = r"\d+(?:\.\d+)?%?"
    sep = r"\s*(?:,\s*(?:and\s+|or\s+)?|and\s+|or\s+|/\s*)"
    q = re.escape("\"“”‘’" + chr(96))

    def missing(values):
        return any(v not in numeric and v.rstrip("%") not in numeric for v in values)

    def inaccurate(sentence):
        if re.search(r"\b(?:I can|I could|would you like|want me to|if you want|you can ask|could add|can add)\b", sentence, re.I):
            return False
        if re.search(r"\b(?:no|not|without|doesn't|don't|isn't|instead of)\b", sentence, re.I):
            return False
        if re.search(r"\bbuttons?\b|\bpresets?\b", sentence, re.I):
            pattern = r"\b(?:buttons?|presets?)\b(?:\s+(?:for|of|with|labelled|labeled|showing))?\s*[:(]?\s*(" + num + "(?:" + sep + num + ")*)"
            for m in re.finditer(pattern, sentence, re.I):
                listed = re.findall(num, m.group(1))
                tail = sentence[m.end():]
                range_m = re.match(r"\s*(?:-|to|through)\s*(\d+)", tail, re.I)
                if range_m and len(listed) == 1 and listed[0].isdigit():
                    start, end = int(listed[0]), int(range_m.group(1))
                    if 0 <= end - start <= 100:
                        listed = [str(i) for i in range(start, end + 1)]
                if missing(listed):
                    return True
            for m in re.finditer("(" + num + "(?:" + sep + num + ")+)" + r"\s+(?:quick\s+)?buttons\b", sentence, re.I):
                if missing(re.findall(num, m.group(1))):
                    return True
            quoted = []
            for pat in (
                "[" + q + "]([^" + q + r"\n]{1,60})[" + q + r"]\s+button\b",
                r"\bbuttons?\s+(?:(?:named|called|labelled|labeled)\s+)?[" + q + "]([^" + q + r"\n]{1,60})[" + q + "]",
            ):
                quoted.extend(m.group(1) for m in re.finditer(pat, sentence, re.I))
            for label in quoted:
                n = _norm_label(label)
                if n and not any(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", b) for b in button_norm):
                    return True
        return any(re.search(p, sentence, re.I) and not re.search(e, raw, re.I) for p, e in features)

    changed = False
    result = []
    in_code = False
    fence = chr(96) * 3
    for line in reply.split("\n"):
        if line.lstrip().startswith(fence):
            in_code = not in_code
            result.append(line)
            continue
        if in_code or not line.strip():
            result.append(line)
            continue
        kept = []
        for piece in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line):
            if inaccurate(piece):
                changed = True
                urls = re.findall(r"https?://[^\s)<>]+", piece)
                if urls:
                    kept.append("**Live Preview:** " + urls[0])
            else:
                kept.append(piece)
        if kept:
            result.append(" ".join(kept))
    if not changed:
        return reply
    factual = ["Checked saved file **" + name + "**. " + inventory_text(info, include_dynamic=False) for name, info in pages]
    return ("\n".join(result).strip() + "\n\n" + "\n\n".join(factual)).strip()
