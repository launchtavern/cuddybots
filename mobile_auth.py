"""Cuddybots v2.1.2 - Mobile Control Auth, Rate Limiting & Pure-Python SVG QR Generator."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import db

# ---------------- Constants ----------------

MOBILE_COOKIE_NAME = "lbs_mobile_session"
PAIR_MAX_FAILURES = 5
PAIR_GLOBAL_MAX_FAILURES = 15
PAIR_WINDOW_SECONDS = 600  # 10 minutes
PAIR_PIN_TTL_SECONDS = 900  # 15 minutes
SESSION_TTL_SECONDS = 30 * 86400  # 30 days
LAST_SEEN_THROTTLE_SECONDS = 60

_rate_lock = threading.Lock()
_pair_lock = threading.Lock()
_failed_attempts: dict[str, list[float]] = {}  # ip -> list of failure monotonic timestamps
_global_pair_failures = 0
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
NET_CACHE_TTL_SECONDS = 45.0
_net_cache_lock = threading.Lock()
_net_cache_data: Optional[dict[str, Any]] = None
_net_cache_ts: float = 0.0


def invalidate_network_cache() -> None:
    """Clear the cached network address lookup so the next call re-probes immediately."""
    global _net_cache_data, _net_cache_ts
    with _net_cache_lock:
        _net_cache_data = None
        _net_cache_ts = 0.0


# ---------------- Pure-Python QR Code (Byte Mode, ECC Level M, Versions 1-10) ----------------

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, factor)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


# QR ECC Level M tables for Versions 1..10:
# version -> (total_codewords, ec_per_block, blocks_group1, data_cw_g1, blocks_group2, data_cw_g2, align_coords)
_QR_V_M: dict[int, tuple[int, int, int, int, int, int, list[int]]] = {
    1:  (26,  10, 1, 16, 0,  0, []),
    2:  (44,  16, 1, 28, 0,  0, [6, 18]),
    3:  (70,  26, 1, 44, 0,  0, [6, 22]),
    4:  (100, 18, 2, 32, 0,  0, [6, 26]),
    5:  (134, 24, 2, 43, 0,  0, [6, 30]),
    6:  (172, 16, 4, 27, 0,  0, [6, 34]),
    7:  (196, 18, 4, 31, 0,  0, [6, 22, 38]),
    8:  (242, 22, 2, 38, 2, 39, [6, 24, 42]),
    9:  (292, 22, 3, 36, 2, 37, [6, 26, 46]),
    10: (346, 26, 4, 43, 1, 44, [6, 28, 50]),
}

# Format info strings for ECC Level M (00) + mask 0..7 (15 bits, masked with 0x5412)
_QR_FORMAT_M = [
    0x5412, 0x5125, 0x5E7C, 0x5B4B, 0x45F9, 0x40CE, 0x4F97, 0x4AA0,
]

# Version info strings for Versions 7..10 (18 bits)
_QR_VERSION_INFO = {
    7:  0x07C94,
    8:  0x085BC,
    9:  0x09A99,
    10: 0x0A4D3,
}


def _choose_qr_version(byte_len: int) -> int:
    for v in range(1, 11):
        _, _, b1, d1, b2, d2, _ = _QR_V_M[v]
        total_data_cw = b1 * d1 + b2 * d2
        header_bits = 4 + (8 if v <= 9 else 16)
        if header_bits + byte_len * 8 <= total_data_cw * 8:
            return v
    return 10


def _encode_qr_matrix(text: str) -> list[list[bool]]:
    raw = text.encode("utf-8")
    v = _choose_qr_version(len(raw))
    _, ec_len, b1, d1, b2, d2, aligns = _QR_V_M[v]
    total_data_cw = b1 * d1 + b2 * d2
    max_bytes = total_data_cw - (2 if v <= 9 else 3)
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]

    # Build bit stream: mode 0100 (Byte) + char count + payload + terminator + pad
    bits: list[int] = []

    def append_bits(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    append_bits(0b0100, 4)
    append_bits(len(raw), 8 if v <= 9 else 16)
    for b in raw:
        append_bits(b, 8)
    cap_bits = total_data_cw * 8
    term = min(4, cap_bits - len(bits))
    append_bits(0, term)
    while len(bits) % 8 != 0:
        bits.append(0)
    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        byte_val = 0
        for bit in bits[i : i + 8]:
            byte_val = (byte_val << 1) | bit
        data_cw.append(byte_val)
    pad_bytes = (0xEC, 0x11)
    p_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_bytes[p_idx & 1])
        p_idx += 1

    # Split into blocks and compute Reed-Solomon EC codewords
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for count, size in ((b1, d1), (b2, d2)):
        for _ in range(count):
            blk = data_cw[offset : offset + size]
            offset += size
            data_blocks.append(blk)
            ec_blocks.append(_rs_encode(blk, ec_len))

    # Interleave codewords
    interleaved: list[int] = []
    max_d = max(len(b) for b in data_blocks)
    for i in range(max_d):
        for blk in data_blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_len):
        for blk in ec_blocks:
            interleaved.append(blk[i])

    # Build matrix
    size = 17 + 4 * v
    mat: list[list[Optional[bool]]] = [[None] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = val
            reserved[r][c] = True

    def draw_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    set_func(r, c, False)
                elif dr in (0, 6) or dc in (0, 6):
                    set_func(r, c, True)
                elif 2 <= dr <= 4 and 2 <= dc <= 4:
                    set_func(r, c, True)
                else:
                    set_func(r, c, False)

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Alignment patterns
    for r0 in aligns:
        for c0 in aligns:
            if reserved[r0][c0]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    set_func(r0 + dr, c0 + dc, val)

    # Dark module & reserve format info
    set_func(size - 8, 8, True)
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Version info for V7+
    if v >= 7:
        vbits = _QR_VERSION_INFO[v]
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            r = i // 3
            c = size - 11 + (i % 3)
            set_func(r, c, bit)
            set_func(c, r, bit)

    # Place data bits in upward/downward zigzag
    bit_stream: list[bool] = []
    for cw in interleaved:
        for s in range(7, -1, -1):
            bit_stream.append(bool((cw >> s) & 1))
    bi = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    mat[r][c] = bit_stream[bi] if bi < len(bit_stream) else False
                    bi += 1
        upward = not upward
        col -= 2

    # Apply mask 0..7 and pick lowest penalty
    def mask_cond(m: int, r: int, c: int) -> bool:
        if m == 0:
            return (r + c) % 2 == 0
        if m == 1:
            return r % 2 == 0
        if m == 2:
            return c % 3 == 0
        if m == 3:
            return (r + c) % 3 == 0
        if m == 4:
            return ((r // 2) + (c // 3)) % 2 == 0
        if m == 5:
            return ((r * c) % 2 + (r * c) % 3) == 0
        if m == 6:
            return (((r * c) % 2 + (r * c) % 3) % 2) == 0
        return (((r + c) % 2 + (r * c) % 3) % 2) == 0

    def apply_format(grid: list[list[bool]], mask_id: int) -> None:
        fb = _QR_FORMAT_M[mask_id]
        coords1 = [
            (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
            (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
        ]
        coords2 = [
            (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
            (size - 5, 8), (size - 6, 8), (size - 7, 8),
            (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
            (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
        ]
        for i in range(15):
            bit = bool((fb >> (14 - i)) & 1)
            r1, c1 = coords1[i]
            r2, c2 = coords2[i]
            grid[r1][c1] = bit
            grid[r2][c2] = bit

    def penalty(grid: list[list[bool]]) -> int:
        score = 0
        for r in range(size):
            run = 1
            for c in range(1, size):
                if grid[r][c] == grid[r][c - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run = 1
            if run >= 5:
                score += run - 2
        for c in range(size):
            run = 1
            for r in range(1, size):
                if grid[r][c] == grid[r - 1][c]:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run = 1
            if run >= 5:
                score += run - 2
        for r in range(size - 1):
            for c in range(size - 1):
                v0 = grid[r][c]
                if v0 == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                    score += 3
        dark = sum(1 for row in grid for cell in row if cell)
        pct = abs((dark * 100 // (size * size)) - 50)
        score += (pct // 5) * 10
        return score

    best_grid: list[list[bool]] = []
    best_score = 10**9
    for m_id in range(8):
        g = [
            [
                bool(mat[r][c]) if reserved[r][c] else (bool(mat[r][c]) ^ mask_cond(m_id, r, c))
                for c in range(size)
            ]
            for r in range(size)
        ]
        apply_format(g, m_id)
        sc = penalty(g)
        if sc < best_score:
            best_score = sc
            best_grid = g
    return best_grid


def generate_qr_svg(data: str, box_size: int = 6, border: int = 4) -> str:
    """Render a clean, scannable standalone SVG QR code locally with zero network calls."""
    matrix = _encode_qr_matrix(data)
    n = len(matrix)
    dim = (n + 2 * border) * box_size
    paths: list[str] = []
    for r, row in enumerate(matrix):
        c = 0
        while c < n:
            if row[c]:
                start = c
                while c < n and row[c]:
                    c += 1
                x = (start + border) * box_size
                y = (r + border) * box_size
                w = (c - start) * box_size
                paths.append(f"M{x},{y}h{w}v{box_size}h-{w}z")
            else:
                c += 1
    d_attr = "".join(paths)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" role="img" aria-label="Mobile pairing QR code">'
        f'<rect width="100%" height="100%" fill="#ffffff" rx="8"/>'
        f'<path d="{d_attr}" fill="#0f172a"/>'
        f"</svg>"
    )


# ---------------- Network Interface Detection (LAN + Tailscale) ----------------

def _is_tailscale_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
        return ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def _is_private_lan_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
        return (
            ip.version == 4
            and not ip.is_loopback
            and not ip.is_link_local
            and not _is_tailscale_ip(ip_str)
            and ip.is_private
        )
    except ValueError:
        return False


def detect_network_addresses(force_refresh: bool = False) -> dict[str, Any]:
    """Detect local Home Wi-Fi (LAN) IP and optional Tailscale IP locally (cached with TTL)."""
    global _net_cache_data, _net_cache_ts
    now_mono = time.monotonic()
    if not force_refresh:
        with _net_cache_lock:
            if _net_cache_data is not None and (now_mono - _net_cache_ts) < NET_CACHE_TTL_SECONDS:
                return dict(_net_cache_data)

    lan_ip = ""
    tailscale_ip = ""

    # 1. Primary LAN IP via UDP socket route lookup (no packets sent)
    for target in ("10.255.255.255", "192.168.1.1", "8.8.8.8"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.2)
            s.connect((target, 1))
            cand = s.getsockname()[0]
            s.close()
            if _is_private_lan_ip(cand):
                lan_ip = cand
                break
            if not tailscale_ip and _is_tailscale_ip(cand):
                tailscale_ip = cand
        except Exception:
            pass

    # 2. Check Tailscale CLI if available (never flash a console window on Windows)
    if not tailscale_ip:
        ts_cmds = [["tailscale", "ip", "-4"]]
        if os.name == "nt":
            win_ts = r"C:\Program Files\Tailscale\tailscale.exe"
            if os.path.isfile(win_ts):
                ts_cmds.append([win_ts, "ip", "-4"])
        for cmd in ts_cmds:
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=1.0,
                    creationflags=NO_WINDOW_FLAGS,
                )
                if proc.returncode == 0:
                    for line in (proc.stdout or "").splitlines():
                        cand = line.strip()
                        if _is_tailscale_ip(cand):
                            tailscale_ip = cand
                            break
                if tailscale_ip:
                    break
            except Exception:
                continue

    # 3. Fallback interface scan via hostname resolution
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            cand = info[4][0]
            if not lan_ip and _is_private_lan_ip(cand):
                lan_ip = cand
            elif not tailscale_ip and _is_tailscale_ip(cand):
                tailscale_ip = cand
    except Exception:
        pass

    result = {
        "lan_ip": lan_ip,
        "tailscale_ip": tailscale_ip,
        "tailscale_detected": bool(tailscale_ip),
        "hostname": socket.gethostname(),
    }
    with _net_cache_lock:
        _net_cache_data = dict(result)
        _net_cache_ts = time.monotonic()
    return result


# ---------------- Mobile Config & Pairing Credentials ----------------

def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def is_mobile_enabled() -> bool:
    return bool(db.get_setting("mobile_access_enabled", False))


def get_mobile_network_mode() -> str:
    mode = str(db.get_setting("mobile_network_mode", "lan") or "lan").lower()
    return mode if mode in ("lan", "tailscale") else "lan"


def _ensure_pairing_credentials(force_rotate: bool = False) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    secret_tok = db.get_setting("mobile_pairing_token", "")
    pin = db.get_setting("mobile_pairing_pin", "")
    exp_str = db.get_setting("mobile_pairing_expires", "")

    expired = True
    if exp_str and not force_rotate:
        try:
            exp_dt = datetime.fromisoformat(exp_str)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            expired = now >= exp_dt
        except Exception:
            expired = True

    if force_rotate or not secret_tok or not pin or expired:
        global _global_pair_failures
        secret_tok = secrets.token_urlsafe(24)
        pin = f"{secrets.randbelow(1000000):06d}"
        exp_dt = now + timedelta(seconds=PAIR_PIN_TTL_SECONDS)
        exp_str = exp_dt.isoformat()
        db.set_setting("mobile_pairing_token", secret_tok)
        db.set_setting("mobile_pairing_pin", pin)
        db.set_setting("mobile_pairing_expires", exp_str)
        _global_pair_failures = 0

    return {
        "pairing_token": secret_tok,
        "pairing_pin": pin,
        "pairing_expires": exp_str,
    }


def list_paired_devices() -> list[dict[str, Any]]:
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT id, label, paired_at, last_seen, ip_address, user_agent "
            "FROM mobile_devices WHERE revoked = 0 ORDER BY paired_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


_PAIRING_SECRET_FIELDS = ("pairing_pin", "pair_url", "qr_svg", "pairing_expires")


def strip_pairing_secrets(status: dict[str, Any]) -> dict[str, Any]:
    """Remove pairing secrets before a status payload is sent to a non-localhost caller."""
    clean = dict(status or {})
    for key in _PAIRING_SECRET_FIELDS:
        clean.pop(key, None)
    clean["pairing_secrets_local_only"] = True
    clean["is_localhost"] = False
    return clean


def get_mobile_status(port: int, current_bind_host: str, force_rotate: bool = False) -> dict[str, Any]:
    enabled = is_mobile_enabled()
    mode = get_mobile_network_mode()
    net = detect_network_addresses()
    creds = _ensure_pairing_credentials(force_rotate=force_rotate)

    selected_ip = ""
    if mode == "tailscale" and net["tailscale_ip"]:
        selected_ip = net["tailscale_ip"]
    elif net["lan_ip"]:
        selected_ip = net["lan_ip"]
    elif net["tailscale_ip"]:
        selected_ip = net["tailscale_ip"]

    display_host = selected_ip or "YOUR-PC-IP"
    base_url = f"http://{display_host}:{port}"
    pair_url = f"{base_url}/?pair={urllib.parse.quote(creds['pairing_token'], safe='')}"
    qr_svg = generate_qr_svg(pair_url) if enabled else ""

    return {
        "ok": True,
        "enabled": enabled,
        "network_mode": mode,
        "bind_host": current_bind_host,
        "restart_required": bool(enabled and current_bind_host in ("127.0.0.1", "localhost", "::1")),
        "port": port,
        "lan_ip": net["lan_ip"],
        "tailscale_ip": net["tailscale_ip"],
        "tailscale_detected": net["tailscale_detected"],
        "selected_ip": selected_ip,
        "base_url": base_url,
        "pair_url": pair_url,
        "pairing_pin": creds["pairing_pin"],
        "pairing_expires": creds["pairing_expires"],
        "qr_svg": qr_svg,
        "devices": list_paired_devices(),
    }


def set_mobile_config(enabled: Optional[bool] = None, network_mode: Optional[str] = None) -> None:
    invalidate_network_cache()
    if enabled is not None:
        db.set_setting("mobile_access_enabled", bool(enabled))
        if enabled:
            _ensure_pairing_credentials(force_rotate=False)
    if network_mode is not None:
        nm = str(network_mode).lower().strip()
        if nm in ("lan", "tailscale"):
            db.set_setting("mobile_network_mode", nm)


def revoke_device(device_id: str) -> bool:
    conn = db.get_conn()
    try:
        cur = conn.execute("UPDATE mobile_devices SET revoked = 1 WHERE id = ?", (device_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def revoke_all_devices() -> int:
    conn = db.get_conn()
    try:
        cur = conn.execute("UPDATE mobile_devices SET revoked = 1 WHERE revoked = 0")
        conn.commit()
        _ensure_pairing_credentials(force_rotate=True)
        return cur.rowcount
    finally:
        conn.close()


# ---------------- Rate Limiting & Pairing Verification ----------------

def _prune_attempts(ip: str, now_mono: float) -> list[float]:
    arr = _failed_attempts.get(ip, [])
    cutoff = now_mono - PAIR_WINDOW_SECONDS
    arr = [t for t in arr if t > cutoff]
    if arr:
        _failed_attempts[ip] = arr
    elif ip in _failed_attempts:
        del _failed_attempts[ip]
    return arr


def _check_rate_limit(ip: str) -> tuple[bool, int]:
    """Returns (allowed, retry_after_seconds)."""
    now_mono = time.monotonic()
    with _rate_lock:
        arr = _prune_attempts(ip, now_mono)
        if len(arr) >= PAIR_MAX_FAILURES:
            oldest = arr[0]
            retry_after = max(1, int(PAIR_WINDOW_SECONDS - (now_mono - oldest)))
            return False, retry_after
        return True, 0


def _record_failure(ip: str) -> int:
    now_mono = time.monotonic()
    with _rate_lock:
        arr = _prune_attempts(ip, now_mono)
        arr.append(now_mono)
        _failed_attempts[ip] = arr
        return len(arr)


def _clear_failures(ip: str) -> None:
    with _rate_lock:
        _failed_attempts.pop(ip, None)


def reset_rate_limits() -> None:
    """Test helper to clear in-memory rate-limit counters."""
    global _global_pair_failures
    with _rate_lock:
        _failed_attempts.clear()
        _global_pair_failures = 0


def _infer_device_label(user_agent: str, requested_label: str = "") -> str:
    clean = (requested_label or "").strip()[:60]
    if clean:
        return clean
    ua = (user_agent or "").lower()
    if "iphone" in ua:
        return "iPhone"
    if "ipad" in ua:
        return "iPad"
    if "android" in ua:
        return "Android Phone"
    if "macintosh" in ua or "mac os" in ua:
        return "Mac Browser"
    if "windows" in ua:
        return "Windows Browser"
    return "Paired Phone"


def attempt_pair(
    client_ip: str,
    pin: str = "",
    token: str = "",
    label: str = "",
    user_agent: str = "",
) -> tuple[dict[str, Any], int, Optional[str]]:
    """
    Validate a 6-digit PIN or QR pairing token with rate limiting and constant-time comparison.
    Returns (response_payload, http_status, issued_raw_session_token_or_None).
    """
    if not is_mobile_enabled():
        return {"ok": False, "error": "Mobile Access is currently turned OFF on this PC."}, 403, None

    allowed, retry_after = _check_rate_limit(client_ip)
    if not allowed:
        return {
            "ok": False,
            "error": f"Too many failed pairing attempts. Try again in {retry_after} seconds.",
            "retry_after": retry_after,
            "locked": True,
        }, 429, None

    with _pair_lock:
        return _attempt_pair_locked(client_ip, pin, token, label, user_agent)


def _attempt_pair_locked(
    client_ip: str,
    pin: str = "",
    token: str = "",
    label: str = "",
    user_agent: str = "",
) -> tuple[dict[str, Any], int, Optional[str]]:
    creds = _ensure_pairing_credentials(force_rotate=False)
    expected_pin = str(creds["pairing_pin"] or "")
    expected_tok = str(creds["pairing_token"] or "")

    supplied_pin = (pin or "").strip()
    supplied_tok = (token or "").strip()

    matched = False
    if supplied_tok and expected_tok:
        matched = hmac.compare_digest(supplied_tok, expected_tok)
    elif supplied_pin and expected_pin:
        matched = hmac.compare_digest(supplied_pin, expected_pin)

    if not matched:
        global _global_pair_failures
        fails = _record_failure(client_ip)
        _global_pair_failures += 1
        if _global_pair_failures >= PAIR_GLOBAL_MAX_FAILURES:
            # Defend against distributed / multi-IPv6 brute-force of the 6-digit PIN.
            _ensure_pairing_credentials(force_rotate=True)
        remaining = max(0, PAIR_MAX_FAILURES - fails)
        if remaining == 0:
            return {
                "ok": False,
                "error": "Too many failed pairing attempts. Locked out for 10 minutes.",
                "retry_after": PAIR_WINDOW_SECONDS,
                "locked": True,
            }, 429, None
        return {
            "ok": False,
            "error": f"Invalid pairing code. {remaining} attempt(s) remaining.",
            "attempts_remaining": remaining,
        }, 401, None

    _clear_failures(client_ip)
    # Single-use pairing: consume BOTH the QR token and the 6-digit PIN right away so the
    # same QR code or PIN can never pair a second device. The desktop shows the fresh code.
    _ensure_pairing_credentials(force_rotate=True)
    session_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(session_token)
    dev_id = db.new_id("mob")
    now_iso = db.utc_now()
    dev_label = _infer_device_label(user_agent, label)

    conn = db.get_conn()
    try:
        conn.execute(
            "INSERT INTO mobile_devices (id, label, token_hash, paired_at, last_seen, ip_address, user_agent, revoked) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
            (dev_id, dev_label, token_hash, now_iso, now_iso, client_ip[:64], (user_agent or "")[:200]),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "ok": True,
        "device": {
            "id": dev_id,
            "label": dev_label,
            "paired_at": now_iso,
            "last_seen": now_iso,
            "ip_address": client_ip,
        },
    }, 200, session_token


# ---------------- Strict Authentication Middleware ----------------

_LOOPBACK_IPS = {"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"}


def _is_loopback_ip(ip_str: str) -> bool:
    s = (ip_str or "").strip().lower()
    if not s:
        return False
    if s in _LOOPBACK_IPS:
        return True
    if "%" in s:
        s = s.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(s)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


_FORWARDING_HEADERS = ("X-Forwarded-For", "X-Real-IP", "Forwarded")
_FORWARDED_NON_LOCAL = "forwarded-remote"


def _header_present(headers: Any, name: str) -> tuple[bool, str]:
    if headers is None:
        return False, ""
    try:
        val = headers.get(name)
    except Exception:
        return False, ""
    if val is None:
        return False, ""
    return True, str(val).strip()


def _forwarded_hops(name: str, value: str) -> list[str]:
    hops: list[str] = []
    if name.lower() == "forwarded":
        # RFC 7239: Forwarded: for=192.0.3.60;proto=http, for=198.51.100.17
        for element in value.split(","):
            found = ""
            for param in element.split(";"):
                k, sep, v = param.strip().partition("=")
                if sep and k.strip().lower() == "for":
                    found = v.strip().strip('"').strip()
                    break
            hops.append(found or element.strip())
    else:
        hops = [h.strip() for h in value.split(",")]
    return hops


def get_effective_client_ip(remote_addr: str, headers: Any) -> str:
    """
    Determine effective client IP.
    If the raw socket is non-loopback, always use it.
    If ANY forwarding header (X-Forwarded-For, X-Real-IP, Forwarded) is present on a
    loopback socket, the request came through a proxy and is ALWAYS treated as non-local,
    even when every hop claims to be 127.0.0.1. The rightmost non-empty hop is returned
    for rate limiting (or a non-loopback marker when the hop is itself loopback).
    """
    raw_ip = (remote_addr or "").strip()
    if not _is_loopback_ip(raw_ip):
        return raw_ip or "unknown"
    hops: list[str] = []
    forwarded = False
    for name in _FORWARDING_HEADERS:
        present, value = _header_present(headers, name)
        if present:
            forwarded = True
            hops.extend(_forwarded_hops(name, value))
    if not forwarded:
        return raw_ip or "127.0.0.1"
    for hop in reversed(hops):
        hop = hop.strip()
        if not hop:
            continue
        # Strip optional port / brackets: "[::1]:1234", "203.0.113.9:5555"
        if hop.startswith("["):
            hop_ip = hop[1:].split("]", 1)[0]
        elif hop.count(":") == 1:
            hop_ip = hop.split(":", 1)[0]
        else:
            hop_ip = hop
        if _is_loopback_ip(hop_ip):
            return _FORWARDED_NON_LOCAL
        return hop_ip[:64]
    return _FORWARDED_NON_LOCAL


def is_loopback_request(remote_addr: str, headers: Any) -> bool:
    eff = get_effective_client_ip(remote_addr, headers)
    return _is_loopback_ip(eff)


def _extract_token_from_headers(headers: Any) -> str:
    if headers is None:
        return ""
    auth = (headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if tok:
            return tok
    cookie_hdr = (headers.get("Cookie") or "").strip()
    if cookie_hdr:
        for part in cookie_hdr.split(";"):
            k, sep, v = part.strip().partition("=")
            if sep and k.strip() == MOBILE_COOKIE_NAME:
                return v.strip()
    return ""


def verify_session_token(raw_token: str) -> Optional[dict[str, Any]]:
    if not raw_token or len(raw_token) < 16:
        return None
    if not is_mobile_enabled():
        return None
    cand_hash = _hash_token(raw_token)
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT id, label, token_hash, paired_at, last_seen, ip_address "
            "FROM mobile_devices WHERE revoked = 0"
        ).fetchall()
        now_dt = datetime.now(timezone.utc)
        for row in rows:
            if hmac.compare_digest(row["token_hash"], cand_hash):
                # Enforce server-side session expiration (30 days)
                try:
                    paired_dt = datetime.fromisoformat(str(row["paired_at"] or "").replace("Z", "+00:00"))
                    if paired_dt.tzinfo is None:
                        paired_dt = paired_dt.replace(tzinfo=timezone.utc)
                    if (now_dt - paired_dt).total_seconds() > SESSION_TTL_SECONDS:
                        try:
                            conn.execute("UPDATE mobile_devices SET revoked = 1 WHERE id = ?", (row["id"],))
                            conn.commit()
                        except Exception:
                            pass
                        return None
                except Exception:
                    return None
                # Throttle last_seen DB writes to avoid SQLite write contention on rapid polling
                last_seen_str = str(row["last_seen"] or "")
                should_update = True
                if last_seen_str:
                    try:
                        ls_dt = datetime.fromisoformat(last_seen_str.replace("Z", "+00:00"))
                        if ls_dt.tzinfo is None:
                            ls_dt = ls_dt.replace(tzinfo=timezone.utc)
                        if (now_dt - ls_dt).total_seconds() < LAST_SEEN_THROTTLE_SECONDS:
                            should_update = False
                    except Exception:
                        should_update = True
                out_seen = last_seen_str or db.utc_now()
                if should_update:
                    out_seen = db.utc_now()
                    try:
                        conn.execute("UPDATE mobile_devices SET last_seen = ? WHERE id = ?", (out_seen, row["id"]))
                        conn.commit()
                    except Exception:
                        pass
                return {
                    "id": row["id"],
                    "label": row["label"],
                    "paired_at": row["paired_at"],
                    "last_seen": out_seen,
                    "ip_address": row["ip_address"],
                }
        return None
    finally:
        conn.close()


def check_request_auth(remote_addr: str, headers: Any, path: str, method: str = "GET") -> dict[str, Any]:
    """
    Evaluate authentication for an incoming HTTP request.
    Returns:
      {
        "allowed": bool,
        "is_localhost": bool,
        "authenticated": bool,
        "device": dict | None,
        "minimal_health": bool,
      }
    """
    local = is_loopback_request(remote_addr, headers)
    if local:
        return {
            "allowed": True,
            "is_localhost": True,
            "authenticated": True,
            "device": None,
            "minimal_health": False,
        }

    # Non-localhost request
    token = _extract_token_from_headers(headers)
    device = verify_session_token(token) if token else None
    authed = device is not None

    # Public non-sensitive exemptions for remote clients
    if path == "/api/health" and method == "GET":
        return {
            "allowed": True,
            "is_localhost": False,
            "authenticated": authed,
            "device": device,
            "minimal_health": not authed,
        }
    if path == "/api/mobile/pair" and method == "POST":
        return {
            "allowed": True,
            "is_localhost": False,
            "authenticated": authed,
            "device": device,
            "minimal_health": False,
        }
    if path == "/api/mobile/auth-status" and method == "GET":
        return {
            "allowed": True,
            "is_localhost": False,
            "authenticated": authed,
            "device": device,
            "minimal_health": False,
        }

    # Static UI shell (HTML, CSS, JS, manifest, sw.js, icons) is served so the PWA can show the Pairing Screen
    if not path.startswith("/api/") and not path.startswith("/preview"):
        return {
            "allowed": True,
            "is_localhost": False,
            "authenticated": authed,
            "device": device,
            "minimal_health": False,
        }

    # Every other /api/* and /preview/* endpoint requires valid paired session
    return {
        "allowed": authed,
        "is_localhost": False,
        "authenticated": authed,
        "device": device,
        "minimal_health": False,
    }


def format_session_cookie(raw_token: str) -> str:
    return f"{MOBILE_COOKIE_NAME}={raw_token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000"
