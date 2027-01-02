"""Cuddybots v2.1.2 - 1-Click Ollama Model Downloader & VRAM Fit Badges."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

import db

# Strict validation: letters, numbers, dot, underscore, colon, slash, hyphen only.
MODEL_TAG_RE = re.compile(r"^[a-zA-Z0-9._:/-]+$")

# Curated catalog of popular local models with approximate VRAM requirements (Q4_K_M / default Ollama tag)
CURATED_OLLAMA_CATALOG: list[dict[str, Any]] = [
    {
        "tag": "qwen2.5:3b",
        "name": "Qwen 2.5 3B",
        "category": "General",
        "params": "3B",
        "vram_gb": 2.2,
        "size_label": "~1.9 GB",
        "description": "Fast everyday assistant for laptops and CPU-only PCs.",
    },
    {
        "tag": "llama3.2:3b",
        "name": "Llama 3.2 3B",
        "category": "General",
        "params": "3B",
        "vram_gb": 2.3,
        "size_label": "~2.0 GB",
        "description": "Crisp writing, summaries, and quick Q&A on modest hardware.",
    },
    {
        "tag": "phi3.5:3.8b",
        "name": "Phi-3.5 Mini 3.8B",
        "category": "Reasoning",
        "params": "3.8B",
        "vram_gb": 2.6,
        "size_label": "~2.2 GB",
        "description": "Compact reasoning and lightweight coding model.",
    },
    {
        "tag": "gemma3:4b",
        "name": "Gemma 3 4B",
        "category": "General",
        "params": "4B",
        "vram_gb": 3.4,
        "size_label": "~3.3 GB",
        "description": "High-speed Google Gemma 3 model for 4-6 GB GPUs.",
    },
    {
        "tag": "qwen2.5:7b",
        "name": "Qwen 2.5 7B",
        "category": "General",
        "params": "7B",
        "vram_gb": 4.9,
        "size_label": "~4.7 GB",
        "description": "Strong all-around assistant with reliable tool calling.",
    },
    {
        "tag": "qwen2.5-coder:7b",
        "name": "Qwen 2.5 Coder 7B",
        "category": "Coding",
        "params": "7B",
        "vram_gb": 4.9,
        "size_label": "~4.7 GB",
        "description": "Purpose-built coding assistant for 6-8 GB GPUs.",
    },
    {
        "tag": "mistral:7b",
        "name": "Mistral 7B",
        "category": "General",
        "params": "7B",
        "vram_gb": 4.8,
        "size_label": "~4.1 GB",
        "description": "Fast, clean prose and instruction following.",
    },
    {
        "tag": "deepseek-r1:7b",
        "name": "DeepSeek R1 7B",
        "category": "Reasoning",
        "params": "7B",
        "vram_gb": 5.0,
        "size_label": "~4.7 GB",
        "description": "Step-by-step local reasoning model for 8 GB GPUs.",
    },
    {
        "tag": "llama3.1:8b",
        "name": "Llama 3.1 8B",
        "category": "General",
        "params": "8B",
        "vram_gb": 5.6,
        "size_label": "~4.9 GB",
        "description": "Popular 8B workhorse for chat, writing, and tools.",
    },
    {
        "tag": "llava:7b",
        "name": "LLaVA 7B Vision",
        "category": "Vision",
        "params": "7B",
        "vram_gb": 5.5,
        "size_label": "~4.7 GB",
        "description": "Analyze screenshots, photos, and diagrams locally.",
    },
    {
        "tag": "llama3.2-vision:11b",
        "name": "Llama 3.2 Vision 11B",
        "category": "Vision",
        "params": "11B",
        "vram_gb": 8.4,
        "size_label": "~7.9 GB",
        "description": "High-accuracy multimodal vision model for 12-16 GB GPUs.",
    },
    {
        "tag": "gemma3:12b",
        "name": "Gemma 3 12B",
        "category": "General",
        "params": "12B",
        "vram_gb": 8.6,
        "size_label": "~8.1 GB",
        "description": "Balanced 12B writing and analysis model for 12-16 GB GPUs.",
    },
    {
        "tag": "qwen2.5:14b",
        "name": "Qwen 2.5 14B",
        "category": "General",
        "params": "14B",
        "vram_gb": 9.8,
        "size_label": "~9.0 GB",
        "description": "Sharp 14B general & tool-calling model for 12-16 GB GPUs.",
    },
    {
        "tag": "qwen2.5-coder:14b",
        "name": "Qwen 2.5 Coder 14B",
        "category": "Coding",
        "params": "14B",
        "vram_gb": 9.8,
        "size_label": "~9.0 GB",
        "description": "Senior-level local coding model for 12-16 GB GPUs.",
    },
    {
        "tag": "deepseek-r1:14b",
        "name": "DeepSeek R1 14B",
        "category": "Reasoning",
        "params": "14B",
        "vram_gb": 9.9,
        "size_label": "~9.0 GB",
        "description": "Deep multi-step reasoning for 16 GB GPUs.",
    },
    {
        "tag": "phi4:14b",
        "name": "Phi-4 14B",
        "category": "Reasoning",
        "params": "14B",
        "vram_gb": 9.8,
        "size_label": "~9.1 GB",
        "description": "Strong math, logic, and technical analysis in 14B.",
    },
    {
        "tag": "gemma3:27b",
        "name": "Gemma 3 27B",
        "category": "General",
        "params": "27B",
        "vram_gb": 18.2,
        "size_label": "~17 GB",
        "description": "Flagship 27B quality for 24 GB GPUs.",
    },
    {
        "tag": "qwen2.5-coder:32b",
        "name": "Qwen 2.5 Coder 32B",
        "category": "Coding",
        "params": "32B",
        "vram_gb": 21.0,
        "size_label": "~19 GB",
        "description": "Top-tier local coding powerhouse for 24-48 GB GPUs.",
    },
    {
        "tag": "deepseek-r1:32b",
        "name": "DeepSeek R1 32B",
        "category": "Reasoning",
        "params": "32B",
        "vram_gb": 21.0,
        "size_label": "~19 GB",
        "description": "Heavyweight reasoning model for 24-48 GB GPUs.",
    },
    {
        "tag": "llama3.3:70b",
        "name": "Llama 3.3 70B",
        "category": "General",
        "params": "70B",
        "vram_gb": 42.0,
        "size_label": "~42 GB",
        "description": "Workstation 70B model for 48 GB+ GPUs or high-RAM Macs.",
    },
]


# ---------------- Tag Validation & Safe Local Base URL ----------------

def validate_model_tag(tag: str) -> tuple[Optional[str], Optional[str]]:
    """Strictly validate an Ollama model tag to prevent path traversal and URL/SSRF injection."""
    clean = (tag or "").strip()
    if not clean:
        return None, "Model tag cannot be empty."
    if len(clean) > 128:
        return None, "Model tag is too long (max 128 characters)."
    if not MODEL_TAG_RE.match(clean):
        return None, "Invalid model tag. Use only letters, numbers, '.', '_', ':', '/', and '-'."
    if ".." in clean or "://" in clean or clean.startswith("/") or clean.startswith("-") or clean.startswith(":"):
        return None, "Invalid model tag format."
    if clean.count(":") > 2 or clean.count("/") > 2:
        return None, "Invalid model tag format."
    return clean, None


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse every HTTP redirect so a loopback Ollama call can never be sent off loopback."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, "Redirects are blocked for local Ollama requests", headers, fp
        )

    def http_error_308(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(
            req.full_url, code, "Redirects are blocked for local Ollama requests", headers, fp
        )


_OLLAMA_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def ollama_urlopen(req, timeout):
    """Open a loopback Ollama request without following 301/302/303/307/308 redirects."""
    return _OLLAMA_OPENER.open(req, timeout=timeout)


def get_ollama_base_url() -> str:
    """Resolve local Ollama root URL (loopback-only to prevent SSRF)."""
    default_url = "http://127.0.0.1:11434"
    try:
        conn = db.get_conn()
        row = conn.execute(
            "SELECT base_url FROM models WHERE id = 'ollama' OR LOWER(name) LIKE '%ollama%' LIMIT 1"
        ).fetchone()
        conn.close()
        raw = (row["base_url"] if row else "") or default_url
    except Exception:
        raw = default_url

    raw = raw.strip().rstrip("/")
    if raw.endswith("/v1"):
        raw = raw[:-3].rstrip("/")
    parsed = urllib.parse.urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in ("127.0.0.1", "localhost", "::1"):
        return default_url
    port = parsed.port or 11434
    return f"{parsed.scheme}://{host}:{port}"


# ---------------- VRAM Fit Badge Math ----------------

def compute_vram_fit(
    model_vram_gb: float,
    gpu_vram_gb: float = 0.0,
    system_ram_gb: float = 0.0,
) -> dict[str, Any]:
    """
    Compute live VRAM Fit Badge:
      - 'fits_great' -> 'Fits Great'
      - 'tight_fit'  -> 'Tight Fit'
      - 'too_large'  -> 'Too Large'
    Uses GPU VRAM when available, falling back to system RAM for CPU-only PCs.
    """
    req = max(0.5, float(model_vram_gb or 0.0))
    vram = max(0.0, float(gpu_vram_gb or 0.0))
    ram = max(0.0, float(system_ram_gb or 0.0))

    if vram > 0:
        if req <= vram * 0.80:
            return {
                "tier": "fits_great",
                "label": "Fits Great",
                "basis": "gpu",
                "reason": f"Needs ~{req:.1f} GB of your {vram:.1f} GB VRAM.",
            }
        if req <= vram * 0.98:
            return {
                "tier": "tight_fit",
                "label": "Tight Fit",
                "basis": "gpu",
                "reason": f"Needs ~{req:.1f} GB of your {vram:.1f} GB VRAM (shorter context).",
            }
        return {
            "tier": "too_large",
            "label": "Too Large",
            "basis": "gpu",
            "reason": f"Needs ~{req:.1f} GB VRAM; your GPU has {vram:.1f} GB.",
        }

    # CPU-only fallback (0 GB GPU VRAM): match "What Fits My GPU?" so 7B+ models
    # are never mislabeled green "Fits Great" on CPU-only machines.
    eff_ram = ram if ram > 0 else 8.0
    if req <= 3.0 and req <= eff_ram * 0.40:
        return {
            "tier": "fits_great",
            "label": "CPU Friendly",
            "basis": "ram",
            "reason": f"CPU-only (0 GB VRAM): compact ~{req:.1f} GB model runs well in {eff_ram:.0f} GB RAM.",
        }
    if req <= 6.5 and req <= eff_ram * 0.60:
        return {
            "tier": "tight_fit",
            "label": "CPU Only (Slow)",
            "basis": "ram",
            "reason": f"CPU-only (0 GB VRAM): ~{req:.1f} GB model will run slowly on CPU ({eff_ram:.0f} GB RAM).",
        }
    return {
        "tier": "too_large",
        "label": "Too Large (Needs GPU)",
        "basis": "ram",
        "reason": f"CPU-only (0 GB VRAM): ~{req:.1f} GB model needs a dedicated GPU or more RAM.",
    }


def _fmt_bytes(n: int) -> str:
    if not n or n <= 0:
        return "0 MB"
    gb = n / (1024 ** 3)
    if gb >= 1.0:
        return f"{gb:.2f} GB"
    mb = n / (1024 ** 2)
    return f"{mb:.1f} MB"


# ---------------- Pull State & Streaming Worker ----------------

_pull_lock = threading.Lock()
_pull_state: dict[str, Any] = {
    "active": False,
    "model": "",
    "status": "idle",
    "percent": 0,
    "completed_bytes": 0,
    "total_bytes": 0,
    "completed_label": "0 MB",
    "total_label": "0 MB",
    "done": False,
    "cancelled": False,
    "error": "",
}
_pull_cancel_event = threading.Event()
_pull_active_resp: Any = None


def get_pull_status() -> dict[str, Any]:
    with _pull_lock:
        return dict(_pull_state)


def cancel_pull() -> dict[str, Any]:
    global _pull_active_resp
    _pull_cancel_event.set()
    with _pull_lock:
        resp = _pull_active_resp
        if _pull_state["active"]:
            _pull_state["cancelled"] = True
            _pull_state["status"] = "Cancelling download..."
    if resp is not None:
        try:
            resp.close()
        except Exception:
            pass
    return get_pull_status()


def _pull_worker(base_url: str, model_tag: str) -> None:
    global _pull_active_resp
    url = f"{base_url}/api/pull"
    payload = json.dumps({"name": model_tag, "stream": True}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        resp = ollama_urlopen(req, timeout=120)
        with _pull_lock:
            _pull_active_resp = resp
        while True:
            if _pull_cancel_event.is_set():
                try:
                    resp.close()
                except Exception:
                    pass
                with _pull_lock:
                    _pull_state["active"] = False
                    _pull_state["cancelled"] = True
                    _pull_state["done"] = False
                    _pull_state["status"] = "Cancelled"
                return
            line = resp.readline()
            if not line:
                break
            try:
                chunk = json.loads(line.decode("utf-8", errors="replace"))
            except Exception:
                continue
            if chunk.get("error"):
                with _pull_lock:
                    _pull_state["active"] = False
                    _pull_state["error"] = str(chunk["error"])
                    _pull_state["status"] = "Error"
                return
            st = str(chunk.get("status") or "Downloading...")
            comp = int(chunk.get("completed") or 0)
            tot = int(chunk.get("total") or 0)
            pct = int(round((comp / tot) * 100)) if tot > 0 else (_pull_state["percent"] if st != "success" else 100)
            if st == "success":
                pct = 100
            with _pull_lock:
                _pull_state["status"] = st
                if tot > 0:
                    _pull_state["completed_bytes"] = comp
                    _pull_state["total_bytes"] = tot
                    _pull_state["completed_label"] = _fmt_bytes(comp)
                    _pull_state["total_label"] = _fmt_bytes(tot)
                _pull_state["percent"] = max(0, min(100, pct))
        with _pull_lock:
            if not _pull_state["cancelled"] and not _pull_state["error"]:
                _pull_state["active"] = False
                _pull_state["done"] = True
                _pull_state["percent"] = 100
                _pull_state["status"] = "Download complete"
    except Exception as e:
        with _pull_lock:
            if _pull_cancel_event.is_set():
                _pull_state["active"] = False
                _pull_state["cancelled"] = True
                _pull_state["status"] = "Cancelled"
            else:
                _pull_state["active"] = False
                _pull_state["error"] = f"Ollama pull failed: {e}"
                _pull_state["status"] = "Error"
    finally:
        with _pull_lock:
            _pull_active_resp = None


# ---------------- Public Ollama Operations ----------------

def list_ollama_models(gpu_vram_gb: float = 0.0, system_ram_gb: float = 0.0) -> dict[str, Any]:
    base_url = get_ollama_base_url()
    installed: list[dict[str, Any]] = []
    online = False
    error_msg = ""

    try:
        req = urllib.request.Request(f"{base_url}/api/tags", method="GET")
        with ollama_urlopen(req, timeout=2.5) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            online = True
            for m in data.get("models") or []:
                details = m.get("details") or {}
                size_bytes = int(m.get("size") or 0)
                est_vram = round(max(1.0, (size_bytes / (1024 ** 3)) * 1.15), 1) if size_bytes > 0 else 4.0
                installed.append({
                    "name": m.get("name") or "",
                    "size_bytes": size_bytes,
                    "size_label": _fmt_bytes(size_bytes),
                    "quant": details.get("quantization_level") or "",
                    "family": details.get("family") or "",
                    "parameter_size": details.get("parameter_size") or "",
                    "modified_at": m.get("modified_at") or "",
                    "fit": compute_vram_fit(est_vram, gpu_vram_gb, system_ram_gb),
                })
    except Exception:
        online = False
        error_msg = "Ollama is not running locally. Start Ollama (ollama serve) to pull or manage models with 1 click."

    installed_names = {m["name"].lower() for m in installed}
    catalog: list[dict[str, Any]] = []
    for item in CURATED_OLLAMA_CATALOG:
        tag = item["tag"]
        entry = dict(item)
        entry["installed"] = tag.lower() in installed_names or f"{tag.lower()}:latest" in installed_names
        entry["fit"] = compute_vram_fit(item["vram_gb"], gpu_vram_gb, system_ram_gb)
        catalog.append(entry)

    return {
        "ok": True,
        "ollama_online": online,
        "ollama_url": base_url,
        "error": error_msg,
        "gpu_vram_gb": round(float(gpu_vram_gb or 0.0), 1),
        "system_ram_gb": round(float(system_ram_gb or 0.0), 1),
        "installed": installed,
        "catalog": catalog,
        "active_pull": get_pull_status(),
    }


def start_ollama_pull(model_tag: str) -> tuple[dict[str, Any], int]:
    clean_tag, err = validate_model_tag(model_tag)
    if err:
        return {"ok": False, "error": err}, 400

    base_url = get_ollama_base_url()
    # Quick connectivity check so offline Ollama gives a clear message immediately
    try:
        req = urllib.request.Request(f"{base_url}/api/tags", method="GET")
        with ollama_urlopen(req, timeout=2.0):
            pass
    except Exception:
        return {
            "ok": False,
            "ollama_online": False,
            "error": "Ollama is not running locally. Start Ollama first, then click Pull again.",
        }, 200

    with _pull_lock:
        if _pull_state["active"]:
            return {
                "ok": False,
                "error": f"Already downloading {_pull_state['model']}. Cancel it or wait for it to finish.",
                "active_pull": dict(_pull_state),
            }, 409
        _pull_cancel_event.clear()
        _pull_state.update({
            "active": True,
            "model": clean_tag,
            "status": "Starting download...",
            "percent": 0,
            "completed_bytes": 0,
            "total_bytes": 0,
            "completed_label": "0 MB",
            "total_label": "0 MB",
            "done": False,
            "cancelled": False,
            "error": "",
        })

    t = threading.Thread(target=_pull_worker, args=(base_url, clean_tag), daemon=True)
    t.start()
    return {"ok": True, "ollama_online": True, "active_pull": get_pull_status()}, 200


def delete_ollama_model(model_tag: str) -> tuple[dict[str, Any], int]:
    clean_tag, err = validate_model_tag(model_tag)
    if err:
        return {"ok": False, "error": err}, 400

    base_url = get_ollama_base_url()
    payload = json.dumps({"name": clean_tag}).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/api/delete",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="DELETE",
    )
    try:
        with ollama_urlopen(req, timeout=10) as resp:
            if 200 <= resp.status < 300:
                return {"ok": True, "deleted": clean_tag}, 200
            return {"ok": False, "error": f"Ollama returned HTTP {resp.status}."}, 200
    except urllib.error.HTTPError as he:
        return {"ok": False, "error": f"Could not delete '{clean_tag}': HTTP {he.code}."}, 200
    except Exception:
        return {
            "ok": False,
            "ollama_online": False,
            "error": "Ollama is not running locally. Start Ollama to delete installed models.",
        }, 200


def activate_ollama_model(model_tag: str, chat_id: str = "") -> tuple[dict[str, Any], int]:
    """Ensure an Ollama model entry exists in db.models and optionally bind it to chat_id.

    Uses the real models schema from db.py:
      id, name, provider, base_url, model_id, api_key, is_local, notes, created_at, updated_at
    """
    clean_tag, err = validate_model_tag(model_tag)
    if err:
        return {"ok": False, "error": err}, 400

    base_url = get_ollama_base_url() + "/v1"
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", clean_tag.lower()).strip("-")[:48]
    row_id = f"ollama-{slug}" if slug else "ollama-model"
    display_name = f"Ollama: {clean_tag}"
    notes = "Added from the Ollama Model Downloader (Use in Chat)."

    conn = db.get_conn()
    try:
        now = db.utc_now()
        conn.execute(
            """
            INSERT INTO models (id, name, provider, base_url, model_id, api_key, is_local, notes, created_at, updated_at)
            VALUES (?, ?, 'ollama', ?, ?, 'ollama', 1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                provider = 'ollama',
                base_url = excluded.base_url,
                model_id = excluded.model_id,
                is_local = 1,
                updated_at = excluded.updated_at
            """,
            (row_id, display_name, base_url, clean_tag, notes, now, now),
        )
        chat_bound = False
        if chat_id:
            cur = conn.execute(
                "UPDATE chats SET model_id = ?, updated_at = ? WHERE id = ?",
                (row_id, now, chat_id),
            )
            chat_bound = bool(cur.rowcount and cur.rowcount > 0)
        conn.commit()
        row = conn.execute("SELECT * FROM models WHERE id = ?", (row_id,)).fetchone()
        return {
            "ok": True,
            "model_id": row_id,
            "model": db.serialize_model(row),
            "chat_id": chat_id or "",
            "chat_bound": chat_bound,
        }, 200
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"ok": False, "error": f"Could not activate Ollama model '{clean_tag}': {e}"}, 500
    finally:
        conn.close()
