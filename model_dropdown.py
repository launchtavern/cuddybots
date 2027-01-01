"""Per-computer model dropdown for Cuddybots.

The dropdown lists only what is available on THIS computer:
  * local engines answering on loopback (Ollama, LM Studio, llama.cpp, Strata,
    Magnitude, vLLM, KoboldCpp), with each installed Ollama / LM Studio model
    listed once, by name;
  * GGUF files in the local models folder (LOCAL_MODELS_DIR), when that is set;
  * cloud model entries that have an API key saved.

Saved rows in the models table are never deleted or renamed by this module.
Rows that point at an engine that is not running, a model that is not
installed, another computer on the network, or a cloud provider without a key
are left out of the list, so existing bots and chats that reference them still
resolve. Detected models that have no saved row yet are saved the first time
they are listed, so picking one in a chat works.
"""
from __future__ import annotations

import json
import os
import re
import socket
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

_CACHE_LOCK = threading.Lock()
_CACHE: dict = {"at": 0.0, "val": None}
_CACHE_TTL = 5.0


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


def _pretty_loaded(model_id: str, engine: str, port: int) -> str:
    m = (model_id or "").replace("\\", "/").split("/")[-1]
    m = re.sub(r"\.gguf$", "", m, flags=re.I).strip()
    if not m or m == "local-model":
        return f"{engine} (localhost:{port})"
    return f"{m} ({engine})"


def _local_srv_port() -> int:
    try:
        import server  # noqa: WPS433 (runtime import avoids a circular import at load)
        return int(getattr(server, "LOCAL_SRV_PORT", 8080))
    except Exception:
        return 8080


def detect_local_models() -> list[dict]:
    """Detected local models on this computer.

    Each item: engine, base_url, model_id (None = whatever the server loaded),
    label, port.
    """
    found: list[dict] = []
    ports = dict(ENGINE_PORTS)
    ports.setdefault(_local_srv_port(), "llama.cpp")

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

    for port in sorted(set(ports) | set(saved_ports)):
        if not _port_open(port):
            continue
        engine = ports.get(port, "Local server")
        if port == 11434:
            tags = _get_json("http://127.0.0.1:11434/api/tags")
            if isinstance(tags, dict):
                for m in tags.get("models", []):
                    n = (m.get("name") or m.get("model")) if isinstance(m, dict) else None
                    if n:
                        found.append({"engine": "Ollama", "base_url": "http://127.0.0.1:11434/v1",
                                      "model_id": n, "label": f"Ollama: {n}", "port": port})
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
                found.append({"engine": "LM Studio", "base_url": base, "model_id": n,
                              "label": f"LM Studio: {n}", "port": port})
            if not ids:
                found.append({"engine": "LM Studio", "base_url": base, "model_id": None,
                              "label": "LM Studio (Local)", "port": port})
            continue
        if data is None and port not in ports:
            continue  # open port that does not speak the OpenAI API
        loaded = ids[0] if ids else None
        found.append({"engine": engine, "base_url": base, "model_id": loaded,
                      "label": _pretty_loaded(loaded or "", engine, port), "port": port})

    models_dir = (os.environ.get("LOCAL_MODELS_DIR") or "").strip()
    if models_dir and Path(models_dir).is_dir():
        srv_port = _local_srv_port()
        served = [
            (d.get("model_id") or "").lower()
            for d in found if d["port"] == srv_port and d["engine"] != "GGUF"
        ]
        for p in sorted(Path(models_dir).glob("*.gguf")):
            low = p.name.lower()
            if low.startswith("dflash-") or low.startswith("mmproj"):
                continue
            stem = p.stem.lower()
            if any(s and (s in stem or stem in s) for s in served):
                continue  # already listed as the running server's loaded model
            found.append({"engine": "GGUF", "base_url": f"http://127.0.0.1:{srv_port}/v1",
                          "model_id": None, "label": p.stem, "port": srv_port, "gguf": p.name})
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
    # Drop endpoint text that names a different port than the one actually serving.
    port_hits = re.findall(r":(\d{4,5})\b", name)
    if port_hits and str(det["port"]) not in port_hits:
        name = re.sub(r"\s*\((?:https?://)?[^()]*:\d{4,5}[^()]*\)", "", name).strip()
        name = re.sub(r"\s*(?:https?://)?(?:localhost|127\.0\.0\.1):\d{4,5}\S*", "", name).strip()
        if not name or GENERIC_NAME_RE.match(name):
            return det["label"]
    if det["engine"] in ("Ollama",) and det.get("model_id") and name.lower() in (
        f"ollama: {det['model_id']}".lower(), det["model_id"].lower()
    ):
        return name
    return name


def build_dropdown_models(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM models ORDER BY is_local DESC, created_at ASC, id ASC").fetchall()
    ref_ids: set = set()
    for sql in ("SELECT model_id FROM chats WHERE model_id IS NOT NULL", "SELECT default_model_id FROM bots"):
        try:
            ref_ids.update(r[0] for r in conn.execute(sql).fetchall())
        except Exception:
            pass

    detected = _detected_cached()
    # The header GGUF switcher binds chats to the "local-llama" row. Keep that row
    # present whenever local GGUF files are found and a local server is detected,
    # so those chats always resolve to a saved model.
    if any(x["engine"] == "GGUF" for x in detected) or (
        (os.environ.get("LOCAL_MODELS_DIR") or "").strip()
        and Path(os.environ["LOCAL_MODELS_DIR"]).is_dir()
        and any(Path(os.environ["LOCAL_MODELS_DIR"]).glob("*.gguf"))
    ):
        if not any(r["id"] == "local-llama" for r in rows):
            srv = [x for x in detected if x["engine"] not in ("GGUF", "Ollama", "LM Studio")]
            if srv:
                now0 = db.utc_now()
                conn.execute(
                    "INSERT OR IGNORE INTO models (id, name, provider, base_url, model_id, api_key, is_local, notes,"
                    " created_at, updated_at) VALUES ('local-llama', ?, 'openai_compat', ?, 'local-model', '', 1, ?, ?, ?)",
                    (srv[0]["label"], srv[0]["base_url"], "Local llama-server used by the GGUF model switcher.", now0, now0),
                )
                conn.commit()
                rows = conn.execute("SELECT * FROM models ORDER BY is_local DESC, created_at ASC, id ASC").fetchall()
    out: list[dict] = []
    used_rows: set = set()
    seen: set = set()
    now = db.utc_now()

    for det in detected:
        if det["engine"] == "GGUF":
            # Local GGUF files are offered by the header GGUF switcher, which binds
            # the chat to the saved "local-llama" row. List that row once here.
            key = "gguf-switcher"
            if key in seen:
                continue
            row = next((r for r in rows if r["id"] == "local-llama"), None)
            if row is None:
                continue
            seen.add(key)
            if row["id"] in used_rows:
                continue  # already listed as the detected running server
            host, port = _endpoint_parts(row["base_url"] or "")
            running = [x for x in detected if x["engine"] not in ("GGUF", "Ollama", "LM Studio")]
            if host in LOOPBACK_HOSTS and port and not any(x["port"] == port for x in running):
                # Saved local-llama points at a port where nothing is running. Point the
                # GGUF switcher's row at the running local server on this computer.
                if len(running) == 1:
                    conn.execute(
                        "UPDATE models SET base_url = ?, updated_at = ? WHERE id = 'local-llama'",
                        (running[0]["base_url"], db.utc_now()),
                    )
                    conn.commit()
                    row = conn.execute("SELECT * FROM models WHERE id = 'local-llama'").fetchone()
                else:
                    continue
            # If the running server on that port is already listed under another row, skip.
            if any(
                o.get("is_local") and _same_endpoint(o.get("base_url") or "", row["base_url"] or "")
                for o in out
            ):
                continue
            used_rows.add(row["id"])
            e = db.serialize_model(row)
            name = strip_pc_prefix(e.get("name") or "")
            match = next((x for x in running if x["port"] == _endpoint_parts(row["base_url"] or "")[1]), None)
            if match and (not name or GENERIC_NAME_RE.match(name)):
                name = match["label"]
            e["name"] = name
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
        seen.add(key)
        out.append(e)

    for r in rows:
        if r["is_local"] or not (r["api_key"] or "").strip():
            continue
        key = "cloud:" + (r["base_url"] or "").rstrip("/").lower() + "|" + (r["model_id"] or "").lower()
        if key in seen:
            continue
        seen.add(key)
        e = db.serialize_model(r)
        e["name"] = strip_pc_prefix(e.get("name") or "")
        out.append(e)

    return out
