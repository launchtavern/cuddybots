"""Per-computer model dropdown & Installed Models discovery for Cuddybots (v2.1.4).

The dropdown lists only what is genuinely on THIS computer:
  * local engines answering on loopback (Ollama, LM Studio, llama.cpp, Strata,
    Magnitude, vLLM, KoboldCpp), with each running model listed once;
  * installed GGUF files in the app's models folder, LOCAL_MODELS_DIR, common
    local AI folders (C:\\LocalAI\\models, LM Studio folders, configured extra
    folders), marked "(starts when picked)" when not yet running;
  * installed Ollama models read from ~/.ollama/models/manifests even when
    Ollama is stopped, marked "(starts when picked)";
  * cloud model entries that have an API key saved, plus user-added custom
    local aliases pointing at a live loopback server.

Saved rows in the models table are never deleted or renamed by this module.
Helper files (mmproj, dflash, draft, imatrix, vocab) are skipped.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import db

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

# Well-known loopback ports for local engines: port -> engine label.
ENGINE_PORTS = {
    11434: "Ollama",
    1234: "LM Studio",
    8080: "llama.cpp",
    8081: "llama.cpp",
    8090: "Strata",
    10100: "Magnitude",
    8000: "vLLM",
    5001: "KoboldCpp",
}

PC_PREFIX_RE = re.compile(
    r"^\s*(?:5080|6900|titan|laptop|desktop)\s*(?:[\u2014\u2013\-:]|\s)\s*", re.I
)
GENERIC_NAME_RE = re.compile(
    r"^(?:local llama-server|local server|strata \(local\)|magnitude local server|another computer)", re.I
)
HELPER_GGUF_RE = re.compile(
    r"(?:^|[\-_\.])(?:mmproj|dflash|draft|imatrix|vocab|tokenizer|projector)(?:$|[\-_\.])", re.I
)

_CACHE_LOCK = threading.Lock()
_CACHE: dict = {"at": 0.0, "val": None}
_CACHE_TTL = 5.0

_ONDEMAND_LOCK = threading.Lock()
_ONDEMAND_PROC = None
_ONDEMAND_INFO: dict = {}


def invalidate_cache():
    with _CACHE_LOCK:
        _CACHE["at"] = 0.0
        _CACHE["val"] = None


def strip_pc_prefix(name: str) -> str:
    n = (name or "").strip()
    prev = None
    while prev != n:
        prev = n
        n = PC_PREFIX_RE.sub("", n).strip()
    return n or (name or "").strip()


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _get_json(url: str, timeout: float = 0.8):
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= getattr(resp, "status", 200) < 300:
                return json.loads(resp.read(262144).decode("utf-8", errors="replace"))
    except Exception:
        return None
    return None


def _endpoint_parts(base_url: str):
    try:
        u = urlparse((base_url or "").strip())
        return (u.hostname or "").lower(), u.port
    except Exception:
        return "", None


def _norm_url(base_url: str) -> str:
    host, port = _endpoint_parts(base_url)
    if host in LOOPBACK_HOSTS:
        host = "127.0.0.1"
    path = urlparse((base_url or "").strip()).path.rstrip("/")
    return f"{host}:{port or ''}{path}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")[:48]


def _norm_model_key(name: str) -> str:
    s = (name or "").lower()
    s = re.sub(r"\.gguf$", "", s)
    s = re.sub(r"\(starts when picked\)", "", s)
    s = re.sub(r"^(?:ollama|lm studio):\s*", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def _pretty_loaded(model_id: str, engine: str, port: int) -> str:
    m = (model_id or "").replace("\\", "/").split("/")[-1]
    m = re.sub(r"\.gguf$", "", m, flags=re.I).strip()
    if not m or m == "local-model":
        return f"{engine} (localhost:{port})"
    return f"{m} ({engine})"


def _clean_gguf_label(path: Path) -> str:
    stem = strip_pc_prefix(path.stem)
    stem = re.sub(r"-\d{5}-of-\d{5}$", "", stem)
    return stem.strip() or path.stem


def _local_srv_port() -> int:
    try:
        import server  # noqa: WPS433
        return int(getattr(server, "LOCAL_SRV_PORT", 8080))
    except Exception:
        return 8080


def _hardware_budget_gb() -> tuple[float, float]:
    """Return (vram_gb, ram_gb) detected on this PC."""
    vram_gb = 0.0
    ram_gb = 0.0
    try:
        import server  # noqa: WPS433
        g = server.detect_gpu_info()
        r = server.detect_ram_info()
        if isinstance(g, dict) and g.get("available"):
            vram_gb = float(g.get("vram_total_gb") or 0.0)
        if isinstance(r, dict):
            ram_gb = float(r.get("ram_total_gb") or 0.0)
    except Exception:
        pass
    if ram_gb <= 0:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        ram_gb = round(int(line.split()[1]) / (1024.0 * 1024.0), 1)
                        break
        except Exception:
            ram_gb = 16.0
    return vram_gb, ram_gb


def _classify_fit(size_bytes: int, vram_gb: float, ram_gb: float) -> str:
    if size_bytes <= 0:
        return "gpu" if vram_gb > 0 else "hybrid"
    size_gb = size_bytes / (1024.0 ** 3)
    # Account for KV cache overhead (~15% + 0.5 GB)
    needed_gb = size_gb * 1.15 + 0.4
    if vram_gb > 0 and needed_gb <= vram_gb * 0.90:
        return "gpu"
    total_usable = (vram_gb * 0.85) + (ram_gb * 0.78)
    if total_usable <= 0 or needed_gb <= total_usable:
        return "hybrid"
    return "too_large"


def _configured_model_dirs() -> list[Path]:
    """Return deduplicated existing directories to scan for installed GGUF files."""
    candidates: list[str] = []
    # 1. Explicit env overrides
    for env_key in ("LOCAL_MODELS_DIR", "BOT_STUDIO_MODEL_DIRS"):
        raw = (os.environ.get(env_key) or "").strip()
        if raw:
            for part in raw.split(os.pathsep):
                if part.strip():
                    candidates.append(part.strip())

    # 2. Saved extra_model_dirs in DB settings
    try:
        extra = db.get_setting("extra_model_dirs", [])
        if isinstance(extra, list):
            for p in extra:
                if isinstance(p, str) and p.strip():
                    candidates.append(p.strip())
    except Exception:
        pass

    # 3. App's own models/ folder
    app_models = Path(__file__).resolve().parent / "models"
    candidates.append(str(app_models))

    # 4. Common local AI GGUF folders (skip default system scan if BOT_STUDIO_SKIP_DEFAULT_MODEL_DIRS=1 for isolated tests)
    if (os.environ.get("BOT_STUDIO_SKIP_DEFAULT_MODEL_DIRS") or "").strip() not in ("1", "true", "yes"):
        home = Path.home()
        if os.name == "nt":
            candidates.extend([
                r"C:\LocalAI\models",
                str(home / "LocalAI" / "models"),
                str(home / ".cache" / "lm-studio" / "models"),
                str(home / ".lmstudio" / "models"),
                str(home / "AppData" / "Local" / "LM-Studio" / "models"),
            ])
        else:
            candidates.extend([
                str(home / "LocalAI" / "models"),
                str(home / ".cache" / "lm-studio" / "models"),
                str(home / ".lmstudio" / "models"),
            ])

    out: list[Path] = []
    seen: set[str] = set()
    for c in candidates:
        try:
            p = Path(c).expanduser()
            if not p.is_dir():
                continue
            key = str(p.resolve()).lower()
            if key not in seen:
                seen.add(key)
                out.append(p)
        except Exception:
            continue
    return out


def _is_helper_gguf(filename: str) -> bool:
    low = (filename or "").lower()
    if low.endswith(".part") or low.endswith(".tmp"):
        return True
    if low.startswith("dflash") or low.startswith("mmproj"):
        return True
    return bool(HELPER_GGUF_RE.search(low))


def _scan_gguf_files() -> list[dict]:
    """Scan configured and common GGUF directories (recursive up to depth 3)."""
    results: list[dict] = []
    seen_paths: set[str] = set()
    seen_shards: set[str] = set()

    def _walk(base: Path, cur: Path, depth: int):
        if depth > 3:
            return
        try:
            entries = sorted(cur.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_dir():
                    if not entry.name.startswith(".") or entry.name in (".cache", ".lmstudio"):
                        _walk(base, entry, depth + 1)
                elif entry.is_file() and entry.name.lower().endswith(".gguf"):
                    if _is_helper_gguf(entry.name):
                        continue
                    # Multi-part shard GGUFs: only keep 00001-of-NNNNN
                    m_shard = re.search(r"-(\d{5})-of-(\d{5})\.gguf$", entry.name, re.I)
                    if m_shard:
                        shard_base = entry.name[: m_shard.start()].lower()
                        if m_shard.group(1) != "00001":
                            continue
                        if shard_base in seen_shards:
                            continue
                        seen_shards.add(shard_base)
                    rkey = str(entry.resolve()).lower()
                    if rkey in seen_paths:
                        continue
                    seen_paths.add(rkey)
                    st = entry.stat()
                    results.append({
                        "path": str(entry),
                        "filename": entry.name,
                        "label": _clean_gguf_label(entry),
                        "size_bytes": int(st.st_size),
                        "size_gb": round(st.st_size / (1024.0 ** 3), 2),
                    })
            except OSError:
                continue

    for d in _configured_model_dirs():
        _walk(d, d, 0)
    return results


def _ollama_manifests_dirs() -> list[Path]:
    cands: list[Path] = []
    env_dir = (os.environ.get("OLLAMA_MODELS") or "").strip()
    if env_dir:
        cands.append(Path(env_dir).expanduser() / "manifests")
    if (os.environ.get("BOT_STUDIO_SKIP_DEFAULT_MODEL_DIRS") or "").strip() not in ("1", "true", "yes"):
        home = Path.home()
        cands.append(home / ".ollama" / "models" / "manifests")
        if os.name == "nt":
            cands.append(home / "AppData" / "Local" / "Ollama" / "models" / "manifests")
        else:
            cands.append(Path("/usr/share/ollama/.ollama/models/manifests"))
    out: list[Path] = []
    seen: set[str] = set()
    for p in cands:
        try:
            if p.is_dir():
                k = str(p.resolve()).lower()
                if k not in seen:
                    seen.add(k)
                    out.append(p)
        except OSError:
            continue
    return out


def scan_ollama_manifests() -> list[dict]:
    """Read installed Ollama models from disk manifests even when Ollama is stopped."""
    found: list[dict] = []
    seen: set[str] = set()
    for mroot in _ollama_manifests_dirs():
        for reg_dir in sorted(mroot.iterdir()):
            if not reg_dir.is_dir():
                continue
            for ns_dir in sorted(reg_dir.iterdir()):
                if not ns_dir.is_dir():
                    continue
                for model_dir in sorted(ns_dir.iterdir()):
                    if not model_dir.is_dir():
                        continue
                    for tag_file in sorted(model_dir.iterdir()):
                        if not tag_file.is_file():
                            continue
                        tag = tag_file.name
                        if ns_dir.name == "library":
                            full_name = f"{model_dir.name}:{tag}"
                        else:
                            full_name = f"{ns_dir.name}/{model_dir.name}:{tag}"
                        key = full_name.lower()
                        if key in seen:
                            continue
                        seen.add(key)
                        size_bytes = 0
                        try:
                            mf = json.loads(tag_file.read_text(encoding="utf-8", errors="replace"))
                            for layer in mf.get("layers") or []:
                                if isinstance(layer, dict):
                                    size_bytes += int(layer.get("size") or 0)
                        except Exception:
                            pass
                        found.append({
                            "model_id": full_name,
                            "label": f"Ollama: {full_name}",
                            "size_bytes": size_bytes,
                            "size_gb": round(size_bytes / (1024.0 ** 3), 2),
                        })
    return found


def detect_local_models() -> list[dict]:
    """Detected running + installed local models on this computer."""
    found: list[dict] = []
    ports = dict(ENGINE_PORTS)
    ports.setdefault(_local_srv_port(), "llama.cpp")
    with _ONDEMAND_LOCK:
        od_port = _ONDEMAND_INFO.get("port")
        if od_port:
            ports.setdefault(int(od_port), "llama.cpp")

    saved_ports: dict[int, str] = {}
    try:
        conn = db.get_conn()
        try:
            for r in conn.execute("SELECT base_url FROM models WHERE is_local = 1").fetchall():
                host, port = _endpoint_parts(r["base_url"])
                if host in LOOPBACK_HOSTS and port:
                    saved_ports.setdefault(int(port), r["base_url"])
        finally:
            conn.close()
    except Exception:
        pass

    ollama_running = False
    for port in sorted(set(ports) | set(saved_ports)):
        if not _port_open(port):
            continue
        engine = ports.get(port, "Local server")
        if port == 11434:
            tags = _get_json("http://127.0.0.1:11434/api/tags")
            if isinstance(tags, dict):
                ollama_running = True
                for m in tags.get("models", []):
                    n = (m.get("name") or m.get("model")) if isinstance(m, dict) else None
                    if n:
                        sz = int(m.get("size") or 0)
                        found.append({
                            "engine": "Ollama",
                            "base_url": "http://127.0.0.1:11434/v1",
                            "model_id": n,
                            "label": f"Ollama: {n}",
                            "port": port,
                            "running": True,
                            "starts_on_demand": False,
                            "size_bytes": sz,
                            "size_gb": round(sz / (1024.0 ** 3), 2),
                        })
            continue
        base = saved_ports.get(port) or (
            "http://127.0.0.1:10100/inference/v1" if port == 10100 else f"http://127.0.0.1:{port}/v1"
        )
        data = _get_json(base.rstrip("/") + "/models")
        ids = []
        if isinstance(data, dict):
            ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
        if port == 1234:
            for n in ids:
                found.append({
                    "engine": "LM Studio", "base_url": base, "model_id": n,
                    "label": f"LM Studio: {n}", "port": port, "running": True, "starts_on_demand": False,
                })
            if not ids:
                found.append({
                    "engine": "LM Studio", "base_url": base, "model_id": None,
                    "label": "LM Studio (Local)", "port": port, "running": True, "starts_on_demand": False,
                })
            continue
        if data is None and port not in ports:
            continue
        loaded = ids[0] if ids else None
        found.append({
            "engine": engine, "base_url": base, "model_id": loaded,
            "label": _pretty_loaded(loaded or "", engine, port), "port": port,
            "running": True, "starts_on_demand": False,
        })

    # Installed Ollama models when Ollama is stopped
    if not ollama_running:
        for om in scan_ollama_manifests():
            found.append({
                "engine": "Ollama",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_id": om["model_id"],
                "label": f"Ollama: {om['model_id']} (starts when picked)",
                "port": 11434,
                "running": False,
                "starts_on_demand": True,
                "on_demand_kind": "ollama",
                "size_bytes": om["size_bytes"],
                "size_gb": om["size_gb"],
            })

    # Installed GGUF files across configured and common folders
    served_keys = {_norm_model_key(d.get("model_id") or d.get("label") or "") for d in found if d.get("running")}
    served_keys.discard("")
    ollama_keys = {_norm_model_key(d.get("model_id") or "") for d in found if d.get("engine") == "Ollama"}
    ollama_keys.discard("")
    srv_port = _local_srv_port()

    for g in _scan_gguf_files():
        gkey = _norm_model_key(g["label"])
        # Skip if already served by a running local server
        if gkey and any(sk and (sk == gkey or sk in gkey or gkey in sk) for sk in served_keys):
            continue
        # If same model exists in Ollama too, clearly label as GGUF
        lbl = g["label"]
        if gkey and gkey in ollama_keys:
            lbl = f"{lbl} (GGUF)"
        if g["size_gb"] >= 0.1:
            lbl = f"{lbl} ({g['size_gb']:.1f} GB, starts when picked)"
        else:
            lbl = f"{lbl} (starts when picked)"
        found.append({
            "engine": "GGUF",
            "base_url": f"http://127.0.0.1:{srv_port}/v1",
            "model_id": g["label"],
            "label": lbl,
            "port": srv_port,
            "gguf": g["filename"],
            "gguf_path": g["path"],
            "running": False,
            "starts_on_demand": True,
            "on_demand_kind": "gguf",
            "size_bytes": g["size_bytes"],
            "size_gb": g["size_gb"],
        })

    return found


def _detected_cached() -> list[dict]:
    now = time.time()
    with _CACHE_LOCK:
        if _CACHE["val"] is not None and now - _CACHE["at"] < _CACHE_TTL:
            return list(_CACHE["val"])
    val = detect_local_models()
    with _CACHE_LOCK:
        _CACHE["at"] = time.time()
        _CACHE["val"] = list(val)
    return val


def _same_endpoint(a: str, b: str) -> bool:
    if _norm_url(a) == _norm_url(b):
        return True
    h1, p1 = _endpoint_parts(a)
    h2, p2 = _endpoint_parts(b)
    return bool(h1 in LOOPBACK_HOSTS and h2 in LOOPBACK_HOSTS and p1 and p1 == p2)


def _row_matches(row, det) -> bool:
    if not _same_endpoint(row["base_url"] or "", det["base_url"]):
        return False
    if det["engine"] in ("Ollama", "LM Studio") and det.get("model_id"):
        return (row["model_id"] or "").strip().lower() == det["model_id"].strip().lower()
    return True


def _display_name(row, det) -> str:
    raw = (row["name"] or "").strip()
    name = strip_pc_prefix(raw)
    if not name or GENERIC_NAME_RE.match(name):
        return det["label"]
    port_hits = re.findall(r":(\d{4,5})\b", name)
    if port_hits and str(det["port"]) not in port_hits:
        name = re.sub(r"\s*\((?:https?://)?[^()]*:\d{4,5}[^()]*\)", "", name).strip()
        name = re.sub(r"\s*(?:https?://)?(?:localhost|127\.0\.0\.1):\d{4,5}\S*", "", name).strip()
        if not name or GENERIC_NAME_RE.match(name):
            return det["label"]
    if det.get("starts_on_demand") and "(starts when picked)" not in name.lower():
        return det["label"]
    if not det.get("starts_on_demand") and "(starts when picked)" in name.lower():
        return det["label"]
    return name


def build_dropdown_models(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM models ORDER BY is_local DESC, created_at ASC, id ASC").fetchall()
    ref_ids: set = set()
    for sql in ("SELECT model_id FROM chats WHERE model_id IS NOT NULL", "SELECT default_model_id FROM bots"):
        try:
            ref_ids.update(r[0] for r in conn.execute(sql).fetchall())
        except Exception:
            pass

    vram_gb, ram_gb = _hardware_budget_gb()
    detected = _detected_cached()
    out: list[dict] = []
    used_rows: set = set()
    seen: set = set()
    now = db.utc_now()

    for det in detected:
        if det["engine"] == "GGUF":
            gguf_path = det.get("gguf_path") or ""
            key = f"gguf:{_norm_model_key(det.get('model_id') or det.get('gguf') or '')}"
            if key in seen:
                continue
            seen.add(key)
            rid = "gguf-" + _slug(det.get("model_id") or det.get("gguf") or "model")
            existing = conn.execute("SELECT * FROM models WHERE id = ?", (rid,)).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT OR IGNORE INTO models (id, name, provider, base_url, model_id, api_key, is_local, notes,"
                    " created_at, updated_at) VALUES (?, ?, 'openai_compat', ?, ?, '', 1, ?, ?, ?)",
                    (rid, det["label"], det["base_url"], det.get("model_id") or "local-model",
                     f"Installed GGUF: {gguf_path}", now, now),
                )
                conn.commit()
                existing = conn.execute("SELECT * FROM models WHERE id = ?", (rid,)).fetchone()
            if existing is None:
                continue
            used_rows.add(existing["id"])
            e = db.serialize_model(existing)
            e["name"] = det["label"]
            e["running"] = False
            e["starts_on_demand"] = True
            e["on_demand_kind"] = "gguf"
            e["gguf_path"] = gguf_path
            e["size_bytes"] = det.get("size_bytes", 0)
            e["size_gb"] = det.get("size_gb", 0.0)
            e["fits"] = _classify_fit(e["size_bytes"], vram_gb, ram_gb)
            out.append(e)
            continue

        if det["engine"] in ("Ollama", "LM Studio") and det.get("model_id"):
            key = f"{det['engine']}:{det['model_id'].lower()}"
        else:
            key = f"server:{det['port']}"
        if key in seen:
            continue

        cands = [r for r in rows if r["is_local"] and r["id"] not in used_rows and _row_matches(r, det)]
        cands.sort(key=lambda r: (0 if r["id"] in ref_ids else 1, r["created_at"] or "", r["id"]))
        if cands:
            row = cands[0]
            used_rows.add(row["id"])
            e = db.serialize_model(row)
            e["name"] = _display_name(row, det)
        else:
            if det["engine"] == "Ollama":
                rid = "ollama-" + _slug(det["model_id"])
                provider, api_key = "ollama", "ollama"
            elif det["engine"] == "LM Studio":
                rid = "lmstudio-" + _slug(det.get("model_id") or "local")
                provider, api_key = "openai_compat", ""
            else:
                rid = f"local-{det['port']}"
                provider, api_key = "openai_compat", ""
            if conn.execute("SELECT 1 FROM models WHERE id = ?", (rid,)).fetchone():
                rid = f"{rid}-detected"
            model_id = det.get("model_id") or "local-model"
            conn.execute(
                "INSERT OR IGNORE INTO models (id, name, provider, base_url, model_id, api_key, is_local, notes,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
                (rid, det["label"], provider, det["base_url"], model_id, api_key,
                 f"Detected on this computer ({det['engine']}).", now, now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM models WHERE id = ?", (rid,)).fetchone()
            if row is None:
                continue
            used_rows.add(rid)
            e = db.serialize_model(row)
        e["running"] = bool(det.get("running", True))
        e["starts_on_demand"] = bool(det.get("starts_on_demand", False))
        if det.get("on_demand_kind"):
            e["on_demand_kind"] = det["on_demand_kind"]
        if det.get("size_bytes"):
            e["size_bytes"] = det["size_bytes"]
            e["size_gb"] = det.get("size_gb", 0.0)
            e["fits"] = _classify_fit(e["size_bytes"], vram_gb, ram_gb)
        seen.add(key)
        out.append(e)

    # Include user-added custom local aliases (id starting with "mod-") pointing at a live loopback port
    live_ports = {d["port"] for d in detected if d.get("running") and d.get("port")}
    for r in rows:
        if r["id"] in used_rows:
            continue
        if r["is_local"]:
            if not str(r["id"]).startswith(("model-", "mod-")):
                continue
            host, port = _endpoint_parts(r["base_url"] or "")
            if host in LOOPBACK_HOSTS and port and port in live_ports:
                e = db.serialize_model(r)
                e["name"] = strip_pc_prefix(e.get("name") or "")
                e["running"] = True
                e["starts_on_demand"] = False
                used_rows.add(r["id"])
                out.append(e)
            continue
        if not (r["api_key"] or "").strip():
            continue
        e = db.serialize_model(r)
        e["name"] = strip_pc_prefix(e.get("name") or "")
        e["running"] = True
        e["starts_on_demand"] = False
        out.append(e)

    # Mark "largest model that fits this PC" hint among installed models with known size
    fitting = [m for m in out if m.get("size_bytes", 0) > 0 and m.get("fits") in ("gpu", "hybrid")]
    if fitting:
        largest = max(fitting, key=lambda m: m.get("size_bytes", 0))
        largest["recommended_largest"] = True

    return out


# ---------------- On-demand model activation ----------------

def _find_llama_server_exe() -> Path | None:
    cands: list[Path] = []
    env_exe = (os.environ.get("LOCAL_LLAMA_EXE") or "").strip()
    if env_exe:
        cands.append(Path(env_exe).expanduser())
    exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"
    app_dir = Path(__file__).resolve().parent
    cands.append(app_dir / "runtime" / exe_name)
    w = shutil.which(exe_name) or shutil.which("llama-server")
    if w:
        cands.append(Path(w))
    if os.name == "nt":
        for root in (Path(r"C:\LocalAI"), Path.home() / "LocalAI"):
            if root.is_dir():
                cands.append(root / exe_name)
                for sub in sorted(root.glob("llama*")):
                    if sub.is_dir():
                        cands.append(sub / exe_name)
                        cands.append(sub / "build" / "bin" / exe_name)
    else:
        for root in (Path("/tmp/kbvideo/runtime"), Path.home() / "LocalAI", Path("/usr/local/bin")):
            if root.is_dir():
                cands.append(root / exe_name)
                for sub in sorted(root.glob("llama*")):
                    if sub.is_dir():
                        cands.append(sub / exe_name)
    for c in cands:
        try:
            if c.is_file():
                return c
        except OSError:
            continue
    return None


def _pick_free_port(preferred: int = 8080) -> int:
    for p in [preferred, 8082, 8083, 8084, 8085, 8086, 8087, 8088, 8089]:
        if not _port_open(p):
            return p
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def stop_ondemand_model():
    """Stop any previously started on-demand llama-server so two large models don't OOM."""
    global _ONDEMAND_PROC, _ONDEMAND_INFO
    with _ONDEMAND_LOCK:
        proc = _ONDEMAND_PROC
        _ONDEMAND_PROC = None
        _ONDEMAND_INFO = {}
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    invalidate_cache()


def ollama_runtime_env(vram_gb: float) -> dict:
    """Start Ollama with a bounded context while respecting explicit user settings."""
    env = os.environ.copy()
    ctx = 4096 if 0 < vram_gb < 7 else (8192 if vram_gb < 23 else 16384)
    env.setdefault("OLLAMA_CONTEXT_LENGTH", os.environ.get("LBS_OLLAMA_NUM_CTX") or str(ctx))
    env.setdefault("OLLAMA_FLASH_ATTENTION", "1")
    env.setdefault("OLLAMA_KV_CACHE_TYPE", "q8_0")
    env.setdefault("OLLAMA_NUM_PARALLEL", "1")
    return env


def activate_model(conn, model_id: str) -> dict:
    """Ensure an installed model (GGUF or stopped Ollama) is running and ready."""
    global _ONDEMAND_PROC, _ONDEMAND_INFO
    invalidate_cache()
    models = build_dropdown_models(conn)
    target = next((m for m in models if m["id"] == model_id), None)
    if not target:
        return {"ok": False, "error": f"Model '{model_id}' not found on this computer."}
    if target.get("running") and not target.get("starts_on_demand"):
        return {"ok": True, "already_running": True, "model": target}

    vram_gb, ram_gb = _hardware_budget_gb()
    if target.get("fits") == "too_large":
        sz = target.get("size_gb", 0.0)
        return {
            "ok": False,
            "error": (
                f"{target['name']} ({sz:.1f} GB) is too large for this PC "
                f"({vram_gb:.1f} GB VRAM, {ram_gb:.1f} GB RAM). Pick a smaller model."
            ),
        }

    kind = target.get("on_demand_kind")
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    if kind == "ollama":
        ollama_bin = shutil.which("ollama")
        if not ollama_bin:
            return {"ok": False, "error": "Ollama CLI was not found. Install Ollama from https://ollama.com/download and try again."}
        # Unload any previous on-demand llama-server before starting Ollama
        stop_ondemand_model()
        if not _port_open(11434):
            try:
                flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | no_win) if os.name == "nt" else 0
                subprocess.Popen(
                    [ollama_bin, "serve"],
                    env=ollama_runtime_env(vram_gb),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                )
            except Exception as e:
                return {"ok": False, "error": f"Could not start Ollama: {e}"}
            t0 = time.time()
            while time.time() - t0 < 20.0:
                if _get_json("http://127.0.0.1:11434/api/tags", timeout=1.0) is not None:
                    break
                time.sleep(0.4)
            else:
                return {"ok": False, "error": "Ollama did not start in time. Run 'ollama serve' and try again."}
        invalidate_cache()
        refreshed = build_dropdown_models(conn)
        live = next((m for m in refreshed if m["id"] == model_id), target)
        return {"ok": True, "model": live, "message": f"Started Ollama for {live['name']}"}

    if kind == "gguf":
        gguf_path = Path(target.get("gguf_path") or "")
        if not gguf_path.is_file():
            return {"ok": False, "error": f"GGUF file not found on disk: {gguf_path}"}
        exe = _find_llama_server_exe()
        if not exe:
            return {
                "ok": False,
                "error": (
                    "Could not find llama-server on this PC. Set LOCAL_LLAMA_EXE or place llama-server "
                    "in your PATH or C:\\LocalAI, then try again."
                ),
            }
        # Unload previous on-demand llama-server so two large models don't OOM
        stop_ondemand_model()
        port = _pick_free_port(_local_srv_port())
        size_gb = target.get("size_gb") or (gguf_path.stat().st_size / (1024.0 ** 3))
        if vram_gb <= 0:
            ngl = "0"
        elif size_gb * 1.15 <= vram_gb * 0.88:
            ngl = "99"
        else:
            frac = max(0.15, min(0.85, (vram_gb * 0.80) / max(0.5, size_gb)))
            ngl = str(max(1, int(round(40 * frac))))

        alias = target.get("model_id") or gguf_path.stem
        cmd = [
            str(exe),
            "-m", str(gguf_path),
            "--host", "127.0.0.1",
            "--port", str(port),
            "-c", "4096" if (0 < vram_gb < 7 or ngl == "0" and size_gb >= 3) else "8192",
            "--n-gpu-layers", ngl,
            "--alias", alias,
        ]
        flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | no_win) if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                cwd=str(exe.parent),
            )
        except Exception as e:
            return {"ok": False, "error": f"Could not launch llama-server: {e}"}

        with _ONDEMAND_LOCK:
            _ONDEMAND_PROC = proc
            _ONDEMAND_INFO = {"port": port, "gguf_path": str(gguf_path), "model_id": model_id}

        base_url = f"http://127.0.0.1:{port}/v1"
        t0 = time.time()
        ready = False
        while time.time() - t0 < 60.0:
            if proc.poll() is not None:
                stop_ondemand_model()
                return {
                    "ok": False,
                    "error": f"llama-server exited early while loading {gguf_path.name}. It may not fit in memory or the file may be corrupt.",
                }
            if _get_json(f"{base_url}/models", timeout=1.0) is not None:
                ready = True
                break
            time.sleep(0.5)

        if not ready:
            stop_ondemand_model()
            return {"ok": False, "error": f"Timed out waiting for {gguf_path.name} to load on port {port}."}

        conn.execute(
            "UPDATE models SET base_url = ?, updated_at = ? WHERE id = ?",
            (base_url, db.utc_now(), model_id),
        )
        conn.commit()
        invalidate_cache()
        refreshed = build_dropdown_models(conn)
        live = next((m for m in refreshed if m["base_url"] == base_url), target)
        return {"ok": True, "model": live, "port": port, "message": f"Loaded {alias} on port {port}"}

    return {"ok": False, "error": "Unsupported on-demand model type."}
