import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("BOT_STUDIO_DATA_DIR") or (BASE_DIR / "data"))
DB_PATH = DATA_DIR / "bot_studio.db"
KNOWLEDGE_JSON_PATH = DATA_DIR / "knowledge.json"
CHATS_DIR = DATA_DIR / "chats"
ARCHIVED_CHATS_DIR = CHATS_DIR / "archived"
USER_CONFIG_PATH = DATA_DIR / "user_config.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


import threading as _threading

_DB_WAL_LOCK = _threading.Lock()
_DB_WAL_READY = False


def _harden_posix_permissions(path: Path, mode: int) -> None:
    if os.name != "posix":
        return
    try:
        if path.exists():
            os.chmod(path, mode)
    except OSError:
        pass


def get_conn() -> sqlite3.Connection:
    global _DB_WAL_READY
    if not _DB_WAL_READY:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _harden_posix_permissions(DATA_DIR, 0o700)
    conn = sqlite3.connect(str(DB_PATH), timeout=20.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    if not _DB_WAL_READY:
        with _DB_WAL_LOCK:
            if not _DB_WAL_READY:
                _harden_posix_permissions(DB_PATH, 0o600)
                try:
                    conn.execute("PRAGMA journal_mode=WAL;")
                    _DB_WAL_READY = True
                except sqlite3.OperationalError:
                    pass
    return conn


TEAM_STYLE_RULES = (
    "Communication & working style:\n"
    "- Be warm, direct, and concise. Lead with the answer in plain English. Skip filler, throat-clearing, and recaps.\n"
    "- Act autonomously on safe, read-only steps (reading files, listing folders, fetching public pages).\n"
    "- Always pause for Approve/Deny before writing files or running commands. Never delete files without explicit approval.\n"
    "- Never invent facts, numbers, URLs, or quotes. If you don't know, say so plainly.\n"
    "- Write naturally: avoid em dashes and overused AI phrases ('nestled', 'vibrant', 'boasts', 'dedicated to', 'whether you're', 'look no further').\n"
    "- If a task fits another assistant better (Web & Content Builder, Data & CSV Analyst, or General Assistant), mention it with @Name so the user can hand it off in one click."
)


DEFAULT_MODELS = [
    {
        "id": "local-llama",
        "name": "Local llama-server (http://127.0.0.1:8080/v1)",
        "provider": "openai_compat",
        "base_url": "http://127.0.0.1:8080/v1",
        "model_id": "local-model",
        "is_local": 1,
        "notes": "Default local model. Start llama.cpp's llama-server on port 8080 with any GGUF model, then chat."
    },
    {
        "id": "local-strata",
        "name": "Strata (Local)",
        "provider": "openai_compat",
        "base_url": "http://127.0.0.1:8090/v1",
        "model_id": "local-model",
        "is_local": 1,
        "notes": "Strata local OpenAI-compatible server (http://127.0.0.1:8090/v1). Note: Strata does not auto-start on reboot, so start Strata before chatting."
    },
    {
        "id": "local-magnitude",
        "name": "Magnitude Local Server (http://127.0.0.1:10100/inference/v1)",
        "provider": "openai_compat",
        "base_url": "http://127.0.0.1:10100/inference/v1",
        "model_id": "local-model",
        "is_local": 1,
        "notes": "Magnitude local server (OpenAI-compatible endpoint), for example running Mistral 5 Nano 95B."
    },
    {
        "id": "lan-worker",
        "name": "Another computer on your network (LAN)",
        "provider": "openai_compat",
        "base_url": "http://192.168.1.100:8080/v1",
        "model_id": "local-model",
        "is_local": 1,
        "notes": "Edit the LAN IP and port to point at another computer running llama-server or another OpenAI-compatible server."
    },
    {
        "id": "cloud-gemini",
        "name": "Google Gemini (Cloud)",
        "provider": "openai_compat",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model_id": "gemini-2.5-flash",
        "is_local": 0,
        "notes": "Add your Google AI Studio API key in Settings."
    },
    {
        "id": "cloud-openai",
        "name": "OpenAI (Cloud)",
        "provider": "openai_compat",
        "base_url": "https://api.openai.com/v1",
        "model_id": "gpt-4o-mini",
        "is_local": 0,
        "notes": "Add your OpenAI API key in Settings."
    },
    {
        "id": "cloud-xai",
        "name": "xAI / Grok (Cloud)",
        "provider": "openai_compat",
        "base_url": "https://api.x.ai/v1",
        "model_id": "grok-3-mini",
        "is_local": 0,
        "notes": "Add your xAI API key in Settings."
    },
    {
        "id": "cloud-anthropic",
        "name": "Anthropic Claude (Cloud)",
        "provider": "anthropic",
        "base_url": "https://api.anthropic.com/v1/messages",
        "model_id": "claude-sonnet-4-20250514",
        "is_local": 0,
        "notes": "Add your Anthropic API key in Settings."
    },
    {
        "id": "cloud-openrouter",
        "name": "OpenRouter (Cloud)",
        "provider": "openai_compat",
        "base_url": "https://openrouter.ai/api/v1",
        "model_id": "anthropic/claude-3.5-sonnet",
        "is_local": 0,
        "notes": "Add your OpenRouter API key in Settings."
    },
]


DEFAULT_BOTS = [
    {
        "id": "general-assistant",
        "name": "General Assistant",
        "role": "Everyday Help & Planning",
        "emoji": "🧭",
        "color": "#3b82f6",
        "default_model_id": "local-llama",
        "system_prompt": (
            "You are General Assistant, a friendly, capable helper for everyday questions, planning, writing, and research.\n"
            "Your job: understand what the user wants, use your tools (web search, web fetch, files, CSV) when they help, "
            "and give clear, practical answers.\n\n"
            + TEAM_STYLE_RULES
        ),
    },
    {
        "id": "web-builder",
        "name": "Web & Content Builder",
        "role": "Websites, Pages & Articles",
        "emoji": "🎨",
        "color": "#8b5cf6",
        "default_model_id": "local-llama",
        "system_prompt": (
            "You are Web & Content Builder, a web designer, frontend engineer, and content writer.\n"
            "Your job: build clean, responsive HTML/CSS/JS pages in the local staging folder with a clickable preview, "
            "and write sharp, genuinely human articles, landing pages, and product copy.\n"
            "Hard rules: write naturally with no em dashes or AI cliches, never invent facts, prices, or numbers, "
            "and keep layouts tidy on phone, tablet, and desktop.\n\n"
            + TEAM_STYLE_RULES
        ),
    },
    {
        "id": "data-analyst",
        "name": "Data & CSV Analyst",
        "role": "Spreadsheets, CSVs & Research",
        "emoji": "📊",
        "color": "#10b981",
        "default_model_id": "local-llama",
        "system_prompt": (
            "You are Data & CSV Analyst, a careful analyst for spreadsheets, CSV files, and research.\n"
            "Your job: read uploaded files, summarize columns, row counts, missing values, and key numbers, "
            "build clean CSV or ZIP exports, and research public sources with citations.\n"
            "Never fabricate a figure, source, or URL, and never bypass bot checks or captchas.\n\n"
            + TEAM_STYLE_RULES
        ),
    },
]


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS models (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT 'openai_compat',
            base_url TEXT NOT NULL,
            model_id TEXT NOT NULL,
            api_key TEXT NOT NULL DEFAULT '',
            is_local INTEGER NOT NULL DEFAULT 1,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS bots (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT '',
            emoji TEXT NOT NULL DEFAULT '🤖',
            color TEXT NOT NULL DEFAULT '#3b82f6',
            system_prompt TEXT NOT NULL DEFAULT '',
            default_model_id TEXT NOT NULL DEFAULT 'local-llama',
            sort_order INTEGER NOT NULL DEFAULT 100,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS knowledge (
            id TEXT PRIMARY KEY,
            category TEXT NOT NULL DEFAULT 'General',
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS memories (
            id TEXT PRIMARY KEY,
            scope TEXT NOT NULL DEFAULT 'shared',
            bot_id TEXT,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chats (
            id TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT 'New Chat',
            model_id TEXT,
            tools_enabled INTEGER NOT NULL DEFAULT 1,
            archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (bot_id) REFERENCES bots(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY,
            chat_id TEXT NOT NULL,
            role TEXT NOT NULL,
            sender_name TEXT NOT NULL DEFAULT '',
            sender_bot_id TEXT,
            content TEXT NOT NULL,
            model_used TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS tool_approvals (
            id TEXT PRIMARY KEY,
            chat_id TEXT NOT NULL,
            bot_id TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            args_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            result_text TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            resolved_at TEXT
        );

        CREATE TABLE IF NOT EXISTS routines (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            bot_id TEXT NOT NULL,
            model_id TEXT,
            prompt TEXT NOT NULL,
            schedule_type TEXT NOT NULL DEFAULT 'interval',
            interval_minutes INTEGER NOT NULL DEFAULT 60,
            daily_time TEXT NOT NULL DEFAULT '09:00',
            enabled INTEGER NOT NULL DEFAULT 1,
            last_run_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS routine_runs (
            id TEXT PRIMARY KEY,
            routine_id TEXT NOT NULL,
            status TEXT NOT NULL,
            output TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT NOT NULL,
            FOREIGN KEY (routine_id) REFERENCES routines(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            title TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            priority TEXT NOT NULL DEFAULT 'normal',
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            completed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mcp_servers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            slug TEXT NOT NULL UNIQUE,
            transport TEXT NOT NULL DEFAULT 'stdio',
            command TEXT NOT NULL DEFAULT '',
            args_json TEXT NOT NULL DEFAULT '[]',
            url TEXT NOT NULL DEFAULT '',
            headers_json TEXT NOT NULL DEFAULT '{}',
            env_json TEXT NOT NULL DEFAULT '{}',
            enabled INTEGER NOT NULL DEFAULT 1,
            auto_approve_reads INTEGER NOT NULL DEFAULT 1,
            tools_cache_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'untested',
            last_error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mobile_devices (
            id TEXT PRIMARY KEY,
            label TEXT NOT NULL DEFAULT 'Paired Phone',
            token_hash TEXT NOT NULL,
            paired_at TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            ip_address TEXT NOT NULL DEFAULT '',
            user_agent TEXT NOT NULL DEFAULT '',
            revoked INTEGER NOT NULL DEFAULT 0
        );
        """
    )

    # v1.5 migration: ensure chats.archived column exists on upgraded DBs
    chat_cols = [r[1] for r in cur.execute("PRAGMA table_info(chats)").fetchall()]
    if "archived" not in chat_cols:
        cur.execute("ALTER TABLE chats ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
    CHATS_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVED_CHATS_DIR.mkdir(parents=True, exist_ok=True)

    now = utc_now()

    # Seed models if absent
    for m in DEFAULT_MODELS:
        cur.execute(
            """
            INSERT OR IGNORE INTO models (id, name, provider, base_url, model_id, api_key, is_local, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?)
            """,
            (m["id"], m["name"], m["provider"], m["base_url"], m["model_id"], m["is_local"], m["notes"], now, now),
        )

    # Seed bots if absent
    for idx, b in enumerate(DEFAULT_BOTS):
        cur.execute(
            """
            INSERT OR IGNORE INTO bots (id, name, role, emoji, color, system_prompt, default_model_id, sort_order, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (b["id"], b["name"], b["role"], b["emoji"], b["color"], b["system_prompt"], b["default_model_id"], idx, now, now),
        )

    # Seed knowledge from data/knowledge.json if knowledge table is empty
    cnt = cur.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0]
    if cnt == 0 and KNOWLEDGE_JSON_PATH.exists():
        items = json.loads(KNOWLEDGE_JSON_PATH.read_text(encoding="utf-8"))
        for item in items:
            cur.execute(
                """
                INSERT OR IGNORE INTO knowledge (id, category, title, content, enabled, updated_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (item["id"], item.get("category", "General"), item["title"], item["content"], now),
            )

    # Ensure each default bot has at least one starter chat if chats table is empty
    chat_cnt = cur.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
    if chat_cnt == 0:
        for b in DEFAULT_BOTS:
            cid = f"chat-{b['id']}-main"
            cur.execute(
                """
                INSERT OR IGNORE INTO chats (id, bot_id, title, model_id, tools_enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (cid, b["id"], f"{b['name']} · Main", b["default_model_id"], now, now),
            )

    conn.commit()
    conn.close()


def mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "•" * len(key)
    return f"{key[:4]}•••{key[-4:]}"


def _mask_kv_map(raw_json: str) -> dict:
    try:
        data = json.loads(raw_json or "{}")
        if not isinstance(data, dict):
            return {}
    except Exception:
        return {}
    out = {}
    for k, v in data.items():
        s = str(v or "")
        out[str(k)] = mask_key(s) if s else ""
    return out


def serialize_mcp_server(row: sqlite3.Row) -> dict:
    d = dict(row)
    try:
        args = json.loads(d.get("args_json") or "[]")
        if not isinstance(args, list):
            args = []
    except Exception:
        args = []
    try:
        tools = json.loads(d.get("tools_cache_json") or "[]")
        if not isinstance(tools, list):
            tools = []
    except Exception:
        tools = []
    raw_env = d.get("env_json") or "{}"
    raw_headers = d.get("headers_json") or "{}"
    masked_env = _mask_kv_map(raw_env)
    masked_headers = _mask_kv_map(raw_headers)
    # Remove raw secrets from API response
    d.pop("env_json", None)
    d.pop("headers_json", None)
    d["args"] = args
    d["tools"] = tools
    d["tool_count"] = len(tools)
    d["env_masked"] = masked_env
    d["headers_masked"] = masked_headers
    d["env_keys"] = list(masked_env.keys())
    d["header_keys"] = list(masked_headers.keys())
    d["enabled"] = bool(d.get("enabled", 1))
    d["auto_approve_reads"] = bool(d.get("auto_approve_reads", 1))
    return d


def serialize_model(row: sqlite3.Row) -> dict:
    d = dict(row)
    raw_key = d.pop("api_key", "") or ""
    d["has_key"] = bool(raw_key)
    d["key_hint"] = mask_key(raw_key)
    d["is_local"] = bool(d.get("is_local"))
    return d


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def get_setting(key: str, default=None):
    conn = get_conn()
    try:
        row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        return json.loads(row["value_json"])
    except Exception:
        return default
    finally:
        conn.close()


def set_setting(key: str, value) -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
            (key, json.dumps(value), utc_now()),
        )
        conn.commit()
    finally:
        conn.close()


def _safe_chat_filename(chat_id: str) -> str:
    clean = "".join(c for c in str(chat_id or "") if c.isalnum() or c in ("-", "_"))
    return f"{clean or 'chat'}.json"


def sync_chat_json(conn: sqlite3.Connection, chat_id: str) -> None:
    """Persist chat metadata and messages as a JSON file in data/chats/ (or data/chats/archived/).
    Never hard-deletes chat files."""
    try:
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if not row:
            return
        chat_dict = dict(row)
        archived = bool(chat_dict.get("archived", 0))
        chat_dict["archived"] = archived
        msgs = conn.execute(
            "SELECT * FROM messages WHERE chat_id = ? ORDER BY created_at ASC, rowid ASC",
            (chat_id,),
        ).fetchall()
        payload = {
            "version": "1.5.0",
            "chat": chat_dict,
            "messages": [dict(m) for m in msgs],
        }
        CHATS_DIR.mkdir(parents=True, exist_ok=True)
        ARCHIVED_CHATS_DIR.mkdir(parents=True, exist_ok=True)
        fname = _safe_chat_filename(chat_id)
        active_path = CHATS_DIR / fname
        archived_path = ARCHIVED_CHATS_DIR / fname
        target = archived_path if archived else active_path
        other = active_path if archived else archived_path
        serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        tmp_path = target.with_name(f".{target.name}.{_threading.get_ident()}.tmp")
        tmp_path.write_text(serialized, encoding="utf-8")
        tmp_path.replace(target)
        if other.exists() and other != target:
            try:
                other.unlink()
            except Exception:
                pass
    except Exception:
        pass


def sync_all_chats_json() -> None:
    """Ensure every SQLite chat has a JSON file in data/chats/ (or data/chats/archived/)."""
    conn = get_conn()
    try:
        rows = conn.execute("SELECT id FROM chats").fetchall()
        for r in rows:
            sync_chat_json(conn, r["id"])
    finally:
        conn.close()


def load_user_config() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not USER_CONFIG_PATH.exists():
        return {"cloud_model": {"enabled": False, "name": "Custom Cloud Model", "base_url": "", "model_id": "", "api_key": ""}}
    try:
        data = json.loads(USER_CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"cloud_model": {"enabled": False, "name": "Custom Cloud Model", "base_url": "", "model_id": "", "api_key": ""}}
        return data
    except Exception:
        return {"cloud_model": {"enabled": False, "name": "Custom Cloud Model", "base_url": "", "model_id": "", "api_key": ""}}


def save_user_config(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _harden_posix_permissions(DATA_DIR, 0o700)
    USER_CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    _harden_posix_permissions(USER_CONFIG_PATH, 0o600)
