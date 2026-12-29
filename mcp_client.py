#!/usr/bin/env python3
"""
Cuddybots v2.1.0 - Lightweight JSON-RPC 2.0 MCP Client.
Supports:
  - stdio transport (NDJSON and Content-Length framing)
  - HTTP / Streamable HTTP & SSE transport
Pure Python 3 standard library (zero external dependencies).
"""
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
MCP_PROTOCOL_VERSION = "2024-11-05"
CLIENT_INFO = {"name": "Cuddybots", "version": "2.1.0"}

READ_ONLY_PREFIXES = (
    "get_", "list_", "read_", "search_", "fetch", "query", "find_",
    "describe_", "inspect_", "show_", "view_", "check_", "ping",
    "echo", "status", "browse", "open", "snapshot", "screenshot",
    "browser_snapshot", "browser_navigate", "resolve_", "lookup_",
)


class McpClientError(Exception):
    pass


def slugify_mcp_name(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "").strip().lower()).strip("_")
    if not s:
        s = "server"
    if s[0].isdigit():
        s = "mcp_" + s
    return s[:36]


def sanitize_tool_name(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip()).strip("_")
    return s or "tool"


def make_qualified_tool_name(slug: str, tool_name: str) -> str:
    return f"mcp__{slugify_mcp_name(slug)}__{sanitize_tool_name(tool_name)}"


def parse_qualified_tool_name(qualified: str) -> Tuple[Optional[str], Optional[str]]:
    if not qualified or not qualified.startswith("mcp__"):
        return None, None
    rest = qualified[5:]
    idx = rest.find("__")
    if idx <= 0:
        return None, None
    return rest[:idx], rest[idx + 2:]


MUTATING_TOOL_TOKENS = frozenset("""
send delete del remove rm drop write create update post put patch exec execute run deploy publish
forward reply draft pay buy purchase order book cancel transfer grant revoke modify edit set add
insert append kill reset wipe upload move rename trash archive spam mark submit checkout charge refund
""".split())

_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def tool_name_tokens(name: str) -> list:
    """Split a tool name on _, -, ., /, whitespace and camelCase boundaries, lowercased."""
    raw = str(name or "").strip()
    spaced = _CAMEL_BOUNDARY_RE.sub(" ", raw)
    return [t.lower() for t in re.split(r"[\s_\-./:]+", spaced) if t]


def is_read_only_tool(tool_meta: dict) -> bool:
    if not isinstance(tool_meta, dict):
        return False
    # Any mutating / side-effect verb in the tool name always requires approval,
    # regardless of annotations.readOnlyHint or read-only prefixes.
    if any(tok in MUTATING_TOOL_TOKENS for tok in tool_name_tokens(tool_meta.get("name") or "")):
        return False
    ann = tool_meta.get("annotations")
    if isinstance(ann, dict) and "readOnlyHint" in ann:
        return bool(ann.get("readOnlyHint"))
    name = str(tool_meta.get("name") or "").strip().lower()
    if any(name.startswith(p) for p in READ_ONLY_PREFIXES):
        return True
    return False


def _friendly_missing_cmd(command: str) -> str:
    base = os.path.basename(command or "").lower()
    if base in ("npx", "npx.cmd", "node", "node.exe"):
        return f"'{command}' was not found. Install Node.js (https://nodejs.org) and restart Cuddybots."
    if base in ("uvx", "uv", "uvx.exe"):
        return f"'{command}' was not found. Install uv (https://docs.astral.sh/uv/) or Python and restart."
    if base in ("python", "python3", "python.exe"):
        return f"'{command}' was not found on PATH."
    return f"Command '{command}' was not found on PATH."


class _StdioPump:
    """Background stdout reader + stderr drainer so timeouts work on Windows and noisy stderr never deadlocks."""

    def __init__(self, proc: subprocess.Popen, max_stderr_bytes: int = 8192):
        self.proc = proc
        self.messages: "queue.Queue[Optional[dict]]" = queue.Queue()
        self._stderr_chunks: List[bytes] = []
        self._stderr_size = 0
        self._max_stderr = max_stderr_bytes
        self._stderr_lock = threading.Lock()
        self._out_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._err_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._out_thread.start()
        self._err_thread.start()

    def _drain_stderr(self) -> None:
        stream = self.proc.stderr
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                with self._stderr_lock:
                    self._stderr_chunks.append(chunk)
                    self._stderr_size += len(chunk)
                    while self._stderr_size > self._max_stderr and self._stderr_chunks:
                        dropped = self._stderr_chunks.pop(0)
                        self._stderr_size -= len(dropped)
        except Exception:
            pass

    def _read_stdout(self) -> None:
        stream = self.proc.stdout
        if stream is None:
            self.messages.put(None)
            return
        try:
            while True:
                line_bytes = stream.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                if line.lower().startswith("content-length:"):
                    try:
                        length = int(line.split(":", 1)[1].strip())
                    except Exception:
                        continue
                    while True:
                        h = stream.readline()
                        if not h or h in (b"\r\n", b"\n"):
                            break
                    body = stream.read(length)
                    if not body:
                        break
                    try:
                        obj = json.loads(body.decode("utf-8", errors="replace"))
                        if isinstance(obj, dict):
                            self.messages.put(obj)
                    except Exception:
                        continue
                elif line.startswith("{"):
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            self.messages.put(obj)
                    except Exception:
                        continue
        except Exception:
            pass
        finally:
            self.messages.put(None)

    def get_stderr(self) -> str:
        with self._stderr_lock:
            raw = b"".join(self._stderr_chunks)
        return raw.decode("utf-8", errors="replace").strip()[:400]

    def read_message(self, deadline: float) -> Optional[dict]:
        while True:
            rem = deadline - time.time()
            if rem <= 0:
                return None
            try:
                return self.messages.get(timeout=max(0.05, min(rem, 0.5)))
            except queue.Empty:
                if self.proc.poll() is not None and self.messages.empty():
                    return None
                continue


def _send_stdio_message(proc: subprocess.Popen, payload: dict) -> None:
    assert proc.stdin is not None
    data = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
    proc.stdin.write(data)
    proc.stdin.flush()


def _wait_stdio_response(pump: _StdioPump, req_id: int, deadline: float) -> dict:
    while time.time() < deadline:
        msg = pump.read_message(deadline)
        if msg is None:
            break
        if isinstance(msg, dict) and msg.get("id") == req_id:
            return msg
    stderr_txt = pump.get_stderr()
    if stderr_txt:
        raise McpClientError(f"MCP server exited or timed out without replying. Details: {stderr_txt}")
    raise McpClientError("MCP server timed out without replying.")


def call_stdio_mcp(
    command: str,
    args: List[str],
    env_overrides: Optional[Dict[str, str]],
    method: str,
    params: Optional[dict] = None,
    timeout: int = 25,
) -> Tuple[dict, dict]:
    """Run a single MCP JSON-RPC request over stdio. Returns (result_dict, server_info)."""
    cmd = (command or "").strip()
    if not cmd:
        raise McpClientError("MCP stdio server is missing a command.")

    resolved = shutil.which(cmd)
    if not resolved and not os.path.isfile(cmd):
        if os.name == "nt" and shutil.which(cmd + ".cmd"):
            resolved = shutil.which(cmd + ".cmd")
        else:
            raise McpClientError(_friendly_missing_cmd(cmd))

    full_cmd = [resolved or cmd] + [str(a) for a in (args or [])]
    env = os.environ.copy()
    for k, v in (env_overrides or {}).items():
        if k and v is not None:
            env[str(k)] = str(v)

    try:
        proc = subprocess.Popen(
            full_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=NO_WINDOW_FLAGS,
        )
    except FileNotFoundError:
        raise McpClientError(_friendly_missing_cmd(cmd))
    except Exception as e:
        raise McpClientError(f"Failed to start MCP server '{cmd}': {e}")

    deadline = time.time() + max(1, int(timeout or 25))
    pump = _StdioPump(proc)
    try:
        _send_stdio_message(proc, {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            },
        })
        init_resp = _wait_stdio_response(pump, 1, deadline)
        if "error" in init_resp:
            err = init_resp["error"]
            raise McpClientError(f"MCP initialize error: {err.get('message') if isinstance(err, dict) else err}")
        server_info = (init_resp.get("result") or {}).get("serverInfo") or {}

        _send_stdio_message(proc, {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        })

        req_payload: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": method,
        }
        if params is not None:
            req_payload["params"] = params
        _send_stdio_message(proc, req_payload)
        resp = _wait_stdio_response(pump, 2, deadline)
        if "error" in resp:
            err = resp["error"]
            raise McpClientError(f"MCP {method} error: {err.get('message') if isinstance(err, dict) else err}")
        return resp.get("result") or {}, server_info
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _parse_http_jsonrpc_body(raw_bytes: bytes, content_type: str, target_id: Optional[int] = None) -> dict:
    text = (raw_bytes or b"").decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    if "text/event-stream" in (content_type or "").lower() or text.startswith("event:") or text.startswith("data:"):
        last_obj = {}
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if not chunk or chunk == "[DONE]":
                continue
            try:
                obj = json.loads(chunk)
                if isinstance(obj, dict):
                    if target_id is not None and obj.get("id") == target_id:
                        return obj
                    last_obj = obj
            except Exception:
                continue
        return last_obj
    try:
        return json.loads(text)
    except Exception as e:
        raise McpClientError(f"Invalid JSON from HTTP MCP server: {e}")


def _check_mcp_url_ssrf(url: str) -> Optional[str]:
    import ipaddress
    import socket
    try:
        parts = urllib.parse.urlsplit(url)
    except Exception:
        return "Blocked: invalid MCP URL."
    if parts.scheme not in ("http", "https"):
        return "Blocked: HTTP MCP server URL must start with http:// or https://."
    host = (parts.hostname or "").strip().lower()
    if not host:
        return "Blocked: MCP URL has no host."
    if host in ("169.254.169.254", "metadata.google.internal", "metadata"):
        return f"Blocked: cloud metadata address '{host}' is not allowed for MCP."
    allow_local = os.environ.get("BOT_STUDIO_ALLOW_LOCAL_MCP", "") == "1"
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except Exception:
        infos = []
    for info in infos:
        ip_str = info[4][0].split("%")[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            return f"Blocked: MCP host '{host}' resolves to a restricted address ({ip})."
        if not allow_local and (ip.is_private or ip.is_loopback or ip.is_reserved):
            return f"Blocked: MCP host '{host}' resolves to a local/private address ({ip})."
    return None


class _SafeMcpRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        reason = _check_mcp_url_ssrf(newurl)
        if reason:
            raise urllib.error.URLError(reason)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def call_http_mcp(
    url: str,
    headers_in: Optional[Dict[str, str]],
    method: str,
    params: Optional[dict] = None,
    timeout: int = 25,
) -> Tuple[dict, dict]:
    """Run a single MCP JSON-RPC request over Streamable HTTP / SSE."""
    target = (url or "").strip()
    if not target or not re.match(r"^https?://", target, re.I):
        raise McpClientError("HTTP MCP server URL must start with http:// or https://")
    ssrf_err = _check_mcp_url_ssrf(target)
    if ssrf_err:
        raise McpClientError(ssrf_err)

    base_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": "Cuddybots/2.1.0",
    }
    for k, v in (headers_in or {}).items():
        if k and v is not None:
            base_headers[str(k)] = str(v)

    def _post(payload: dict, session_id: Optional[str] = None) -> Tuple[dict, Optional[str]]:
        hdrs = dict(base_headers)
        if session_id:
            hdrs["Mcp-Session-Id"] = session_id
        req = urllib.request.Request(
            target,
            data=json.dumps(payload).encode("utf-8"),
            headers=hdrs,
            method="POST",
        )
        try:
            opener = urllib.request.build_opener(_SafeMcpRedirectHandler())
            with opener.open(req, timeout=max(5, int(timeout or 25))) as resp:
                sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id") or session_id
                ctype = resp.headers.get("Content-Type") or ""
                body = resp.read(2_000_000)
                return _parse_http_jsonrpc_body(body, ctype, payload.get("id")), sid
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read(500).decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            raise McpClientError(f"HTTP {e.code} from MCP server: {err_body or e.reason}")
        except Exception as e:
            raise McpClientError(f"HTTP MCP request failed: {e}")

    init_resp, sid = _post({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        },
    })
    if "error" in init_resp:
        err = init_resp["error"]
        raise McpClientError(f"MCP initialize error: {err.get('message') if isinstance(err, dict) else err}")
    server_info = (init_resp.get("result") or {}).get("serverInfo") or {}

    try:
        _post({"jsonrpc": "2.0", "method": "notifications/initialized"}, session_id=sid)
    except Exception:
        pass

    req_payload: Dict[str, Any] = {"jsonrpc": "2.0", "id": 2, "method": method}
    if params is not None:
        req_payload["params"] = params
    resp, _ = _post(req_payload, session_id=sid)
    if "error" in resp:
        err = resp["error"]
        raise McpClientError(f"MCP {method} error: {err.get('message') if isinstance(err, dict) else err}")
    return resp.get("result") or {}, server_info


def _load_json_dict(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            d = json.loads(raw)
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}
    return {}


def _load_json_list(raw) -> list:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            v = json.loads(raw)
            return v if isinstance(v, list) else []
        except Exception:
            return []
    return []


def discover_tools(server: dict, timeout: int = 25) -> dict:
    """Connect to an MCP server and run tools/list."""
    transport = (server.get("transport") or "stdio").strip().lower()
    try:
        if transport == "http":
            res, info = call_http_mcp(
                url=server.get("url") or "",
                headers_in=_load_json_dict(server.get("headers_json") or server.get("headers")),
                method="tools/list",
                params={},
                timeout=timeout,
            )
        else:
            res, info = call_stdio_mcp(
                command=server.get("command") or "",
                args=_load_json_list(server.get("args_json") or server.get("args")),
                env_overrides=_load_json_dict(server.get("env_json") or server.get("env")),
                method="tools/list",
                params={},
                timeout=timeout,
            )
        tools_raw = res.get("tools") or []
        tools = []
        for t in tools_raw:
            if not isinstance(t, dict) or not t.get("name"):
                continue
            tools.append({
                "name": str(t["name"]),
                "description": str(t.get("description") or "").strip(),
                "inputSchema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {"type": "object", "properties": {}},
                "annotations": t.get("annotations") if isinstance(t.get("annotations"), dict) else {},
            })
        return {"ok": True, "tools": tools, "server_info": info, "error": ""}
    except Exception as e:
        return {"ok": False, "tools": [], "server_info": {}, "error": str(e)}


def call_tool(server: dict, tool_name: str, arguments: Optional[dict] = None, timeout: int = 45) -> dict:
    """Invoke a single tool on an MCP server and return clean text output."""
    transport = (server.get("transport") or "stdio").strip().lower()
    params = {"name": tool_name, "arguments": arguments if isinstance(arguments, dict) else {}}
    try:
        if transport == "http":
            res, _ = call_http_mcp(
                url=server.get("url") or "",
                headers_in=_load_json_dict(server.get("headers_json") or server.get("headers")),
                method="tools/call",
                params=params,
                timeout=timeout,
            )
        else:
            res, _ = call_stdio_mcp(
                command=server.get("command") or "",
                args=_load_json_list(server.get("args_json") or server.get("args")),
                env_overrides=_load_json_dict(server.get("env_json") or server.get("env")),
                method="tools/call",
                params=params,
                timeout=timeout,
            )
        is_err = bool(res.get("isError"))
        parts = []
        for item in res.get("content") or []:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "text":
                parts.append(str(item.get("text") or ""))
            elif itype == "resource":
                rc = item.get("resource") or {}
                parts.append(str(rc.get("text") or rc.get("uri") or ""))
            elif itype == "image":
                parts.append(f"[image: {item.get('mimeType', 'image/png')}]")
            else:
                parts.append(json.dumps(item))
        text = "\n".join(p for p in parts if p).strip()
        if not text:
            text = json.dumps(res, ensure_ascii=False)
        if len(text) > 16000:
            text = text[:16000] + "\n... [truncated]"
        return {"ok": not is_err, "text": text, "raw": res, "error": text if is_err else ""}
    except Exception as e:
        return {"ok": False, "text": f"Error calling MCP tool {tool_name}: {e}", "raw": {}, "error": str(e)}


def parse_mcp_json_import(raw_text: str) -> List[dict]:
    """
    Parse Cursor / Claude Desktop MCP JSON config into a normalized list of server dicts.
    Accepts:
      - {"mcpServers": {"name": {"command": ..., "args": [...], "env": {...}}}}
      - {"mcpServers": {"name": {"url": ..., "headers": {...}}}}
      - {"servers": {...}}
      - Single server object {"name": "...", "command": ...} or {"name": "...", "url": ...}
    """
    try:
        data = json.loads((raw_text or "").strip())
    except Exception as e:
        raise McpClientError(f"Invalid JSON: {e}")

    if not isinstance(data, dict):
        raise McpClientError("MCP JSON must be a JSON object.")

    mapping = None
    if isinstance(data.get("mcpServers"), dict):
        mapping = data["mcpServers"]
    elif isinstance(data.get("servers"), dict):
        mapping = data["servers"]

    parsed: List[dict] = []
    if mapping is not None:
        for name, cfg in mapping.items():
            if not isinstance(cfg, dict):
                continue
            parsed.append(_normalize_import_entry(str(name), cfg))
    else:
        name = str(data.get("name") or data.get("slug") or "custom-mcp")
        parsed.append(_normalize_import_entry(name, data))

    if not parsed:
        raise McpClientError("No MCP servers found in the pasted JSON.")
    return parsed


def _normalize_import_entry(name: str, cfg: dict) -> dict:
    url = str(cfg.get("url") or cfg.get("serverUrl") or "").strip()
    command = str(cfg.get("command") or "").strip()
    if url and not command:
        transport = "http"
    elif command:
        transport = "stdio"
    else:
        raise McpClientError(f"Server '{name}' needs either a 'command' (stdio) or a 'url' (HTTP).")
    args = cfg.get("args") if isinstance(cfg.get("args"), list) else []
    env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
    headers = cfg.get("headers") if isinstance(cfg.get("headers"), dict) else {}
    return {
        "name": name.strip() or "Custom MCP",
        "slug": slugify_mcp_name(name),
        "transport": transport,
        "command": command,
        "args": [str(a) for a in args],
        "url": url,
        "headers": {str(k): str(v) for k, v in headers.items()},
        "env": {str(k): str(v) for k, v in env.items()},
        "enabled": True,
        "auto_approve_reads": True,
    }
