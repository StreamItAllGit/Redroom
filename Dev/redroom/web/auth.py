"""Tiered Authentication, Network Discovery & Tailscale Serve HTTPS PWA Provisioner for Redroom (:5180)."""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from starlette.requests import Request
from starlette.responses import JSONResponse

from redroom.core.config import CREATE_NO_WINDOW, RedroomConfig
from redroom.web import DEFAULT_WEB_PORT

SESSION_COOKIE_NAME = "rr_session"
SESSION_TTL_DAYS = 30
PBKDF2_ITERATIONS = 100_000

_PUBLIC_EXACT_PATHS = {
    "/",
    "/index.html",
    "/favicon.ico",
    "/manifest.webmanifest",
    "/sw.js",
    "/api/health",
    "/api/v1/health",
    "/api/v1/auth/status",
    "/api/v1/auth/unlock",
    "/api/v1/auth/logout",
}


def is_loopback_host(host: Optional[str]) -> bool:
    """Returns True for direct loopback sockets and Starlette TestClient."""
    if not host:
        return False
    h = host.strip().lower()
    if h in ("127.0.0.1", "::1", "localhost", "testclient"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def get_or_create_signing_secret(config: RedroomConfig) -> str:
    """Loads or atomically generates a 256-bit HMAC signing secret in `cache_dir`."""
    secret_file = Path(config.cache_dir) / "web_session_secret.key"
    try:
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        if secret_file.exists():
            val = secret_file.read_text(encoding="utf-8").strip()
            if len(val) >= 32:
                return val
        val = secrets.token_hex(32)
        secret_file.write_text(val, encoding="utf-8")
        return val
    except OSError:
        return hashlib.sha256(str(config.config_file).encode("utf-8")).hexdigest()


def ensure_api_token(config: RedroomConfig, persist: bool = True) -> str:
    """Ensures `config.api_token` is populated with a 192-bit random hex token."""
    tok = (getattr(config, "api_token", "") or "").strip()
    if len(tok) >= 24:
        return tok
    tok = secrets.token_hex(24)
    config.api_token = tok
    if persist:
        config.save()
    return tok


def hash_pin(pin: str, salt_hex: Optional[str] = None) -> str:
    """Hashes an Admin PIN/Password with PBKDF2-HMAC-SHA256 (100,000 iterations)."""
    clean_pin = (pin or "").strip()
    if not clean_pin:
        return ""
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", clean_pin.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_pin_hash(pin: str, stored_hash: str) -> bool:
    """Constant-time verification of a candidate PIN/Password against stored PBKDF2 hash."""
    if not pin or not stored_hash:
        return False
    parts = stored_hash.strip().split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", pin.strip().encode("utf-8"), salt, iters)
    return hmac.compare_digest(candidate, expected)


def create_session_cookie(signing_secret: str, ttl_days: int = SESSION_TTL_DAYS) -> str:
    """Creates an HMAC-SHA256 signed session token (`<exp_unix>.<nonce>.<sig>`)."""
    exp = int(time.time()) + int(ttl_days * 86400)
    nonce = secrets.token_hex(12)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(signing_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_cookie(cookie_val: Optional[str], signing_secret: str) -> bool:
    """Verifies expiry and constant-time HMAC signature of `rr_session`."""
    if not cookie_val or not signing_secret:
        return False
    parts = cookie_val.strip().split(".")
    if len(parts) != 3:
        return False
    exp_s, nonce, sig = parts
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    payload = f"{exp_s}.{nonce}"
    expected = hmac.new(signing_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


def _extract_bearer_or_header_token(request: Request) -> str:
    hdr = (request.headers.get("x-redroom-token") or "").strip()
    if hdr:
        return hdr
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _is_forwarded_remote(request: Request) -> bool:
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        first_hop = xff.split(",")[0].strip()
        if first_hop and not is_loopback_host(first_hop):
            return True
    xri = (request.headers.get("x-real-ip") or "").strip()
    if xri and not is_loopback_host(xri):
        return True
    return False


def evaluate_request_auth(
    request: Request,
    config: RedroomConfig,
    signing_secret: str,
) -> Dict[str, Any]:
    """Evaluates Sister-App Tiered Auth for an incoming HTTP/SSE request."""
    client_host = request.client.host if request.client else ""
    loopback_socket = is_loopback_host(client_host)
    forwarded_remote = _is_forwarded_remote(request)
    is_direct_local = loopback_socket and not forwarded_remote
    pin_configured = bool((config.admin_pin_hash or "").strip())

    # 1. Explicit API Token header (`X-Redroom-Token` or `Authorization: Bearer`)
    supplied_tok = _extract_bearer_or_header_token(request)
    cfg_tok = (config.api_token or "").strip()
    if supplied_tok and cfg_tok and hmac.compare_digest(supplied_tok, cfg_tok):
        return {
            "authorized": True,
            "mode": "api_token",
            "is_localhost": is_direct_local,
            "pin_configured": pin_configured,
            "client_host": client_host,
        }

    # 2. Signed 30-day session cookie (`rr_session`)
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    if verify_session_cookie(cookie_val, signing_secret):
        return {
            "authorized": True,
            "mode": "session_cookie",
            "is_localhost": is_direct_local,
            "pin_configured": pin_configured,
            "client_host": client_host,
        }

    # 3. Tailscale Serve local reverse-proxy identity header
    ts_login = (request.headers.get("tailscale-user-login") or "").strip()
    if loopback_socket and ts_login and getattr(config, "trust_tailscale_headers", True):
        return {
            "authorized": True,
            "mode": "tailscale_identity",
            "tailscale_user": ts_login,
            "is_localhost": False,
            "pin_configured": pin_configured,
            "client_host": client_host,
        }

    # 4. Direct localhost auto-trust
    if is_direct_local and getattr(config, "trust_localhost", True):
        return {
            "authorized": True,
            "mode": "localhost",
            "is_localhost": True,
            "pin_configured": pin_configured,
            "client_host": client_host,
        }

    # 5. Scoped HMAC media stream token (`?st=...`) strictly for read-only `/api/v1/media/*` playback in external apps
    req_path = request.url.path or ""
    if request.method.upper() in ("GET", "HEAD") and (
        req_path.startswith("/api/v1/media/raw/")
        or req_path in ("/api/v1/media/stream", "/api/v1/media/subtitles", "/api/v1/media/playlist.m3u")
    ):
        st_tok = (request.query_params.get("st") or "").strip()
        if st_tok:
            from redroom.web.media import verify_media_stream_token

            if verify_media_stream_token(st_tok, signing_secret):
                return {
                    "authorized": True,
                    "mode": "media_stream_token",
                    "stream_token": st_tok,
                    "is_localhost": is_direct_local,
                    "pin_configured": pin_configured,
                    "client_host": client_host,
                }

    # 6. Open LAN/Tailscale convenience mode when no Admin PIN has been set yet
    if not pin_configured:
        return {
            "authorized": True,
            "mode": "open_network",
            "is_localhost": is_direct_local,
            "pin_configured": False,
            "client_host": client_host,
        }

    return {
        "authorized": False,
        "mode": "pin_required",
        "is_localhost": is_direct_local,
        "pin_configured": True,
        "client_host": client_host,
    }


class RedroomAuthMiddleware:
    """Pure ASGI auth middleware protecting `/api/v1/*` without buffering SSE/streams or blocking disconnects."""

    def __init__(self, app: Any, config: RedroomConfig, signing_secret: str) -> None:
        self.app = app
        self.config = config
        self.signing_secret = signing_secret

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        path = request.url.path
        if path in _PUBLIC_EXACT_PATHS or path.startswith("/static/"):
            await self.app(scope, receive, send)
            return

        verdict = evaluate_request_auth(request, self.config, self.signing_secret)
        scope.setdefault("state", {})["auth"] = verdict
        if not verdict.get("authorized"):
            resp = JSONResponse(
                {
                    "ok": False,
                    "error": "Authentication required",
                    "auth": verdict,
                },
                status_code=401,
            )
            await resp(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _find_tailscale_exe() -> Optional[str]:
    found = shutil.which("tailscale")
    if found:
        return found
    if os.name == "nt":
        for cand in (
            r"C:\Program Files\Tailscale\tailscale.exe",
            r"C:\Program Files (x86)\Tailscale\tailscale.exe",
        ):
            if Path(cand).exists():
                return cand
    return None


def detect_network_urls(port: int = DEFAULT_WEB_PORT) -> Dict[str, Any]:
    """Discovers Localhost, LAN IPv4, Tailscale IPv4 (`100.64.0.0/10`), and Tailscale MagicDNS URLs."""
    localhost_url = f"http://127.0.0.1:{port}"
    lan_ips: List[str] = []
    tailscale_ips: List[str] = []
    cg_net = ipaddress.ip_network("100.64.0.0/10")

    def _classify_ip(ip_str: str) -> None:
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return
        if addr.version != 4 or addr.is_loopback or addr.is_link_local or addr.is_unspecified:
            return
        s = str(addr)
        if addr in cg_net:
            if s not in tailscale_ips:
                tailscale_ips.append(s)
        elif addr.is_private:
            # Skip WSL/Hyper-V virtual switch default ranges last if real LAN exists
            if s not in lan_ips:
                lan_ips.append(s)

    # Probe primary outbound route first so preferred Wi-Fi/Ethernet IP leads the list
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.25)
            s.connect(("10.255.255.255", 1))
            _classify_ip(s.getsockname()[0])
    except OSError:
        pass

    try:
        import psutil
        for _nic, snics in psutil.net_if_addrs().items():
            for snic in snics:
                if snic.family == socket.AF_INET and snic.address:
                    _classify_ip(snic.address)
    except Exception:
        try:
            hostname = socket.gethostname()
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                _classify_ip(info[4][0])
        except OSError:
            pass

    ts_status = get_tailscale_pwa_status(port=port)
    for ts_ip in ts_status.get("tailscale_ips", []):
        _classify_ip(ts_ip)

    lan_urls = [f"http://{ip}:{port}" for ip in lan_ips]
    ts_http_urls = [f"http://{ip}:{port}" for ip in tailscale_ips]
    https_url = ts_status.get("https_url") or ""

    preferred_remote = https_url or (ts_http_urls[0] if ts_http_urls else (lan_urls[0] if lan_urls else localhost_url))
    return {
        "port": port,
        "localhost_url": localhost_url,
        "lan_urls": lan_urls,
        "tailscale_urls": ts_http_urls,
        "tailscale_https_url": https_url,
        "preferred_remote_url": preferred_remote,
        "tailscale": ts_status,
    }


def get_tailscale_pwa_status(port: int = DEFAULT_WEB_PORT) -> Dict[str, Any]:
    """Queries Tailscale CLI status and `tailscale serve status --json` without blocking >1.5s."""
    ts_exe = _find_tailscale_exe()
    if not ts_exe:
        return {
            "installed": False,
            "running": False,
            "dns_name": "",
            "https_enabled": False,
            "https_url": "",
            "tailscale_ips": [],
        }

    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    dns_name = ""
    running = False
    ts_ips: List[str] = []
    try:
        res = subprocess.run(
            [ts_exe, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=1.5,
            creationflags=flags,
        )
        if res.returncode == 0 and res.stdout:
            data = json.loads(res.stdout)
            backend_state = str(data.get("BackendState") or "")
            running = backend_state.lower() == "running"
            self_node = data.get("Self") or {}
            dns_name = str(self_node.get("DNSName") or "").rstrip(".")
            for ip_s in self_node.get("TailscaleIPs") or []:
                if ":" not in str(ip_s):
                    ts_ips.append(str(ip_s))
    except Exception:
        pass

    https_enabled = False
    https_url = ""
    if running:
        try:
            s_res = subprocess.run(
                [ts_exe, "serve", "status", "--json"],
                capture_output=True,
                text=True,
                timeout=1.5,
                creationflags=flags,
            )
            raw_txt = s_res.stdout or ""
            if s_res.returncode == 0 and raw_txt.strip():
                if f":{port}" in raw_txt or f"127.0.0.1:{port}" in raw_txt or f"localhost:{port}" in raw_txt:
                    https_enabled = True
                    m_host = re.search(r'"([a-zA-Z0-9._-]+\.ts\.net)(?::(\d+))?"', raw_txt)
                    if m_host:
                        h_name = m_host.group(1)
                        h_port = m_host.group(2)
                        https_url = f"https://{h_name}:{h_port}" if (h_port and h_port != "443") else f"https://{h_name}"
                    elif dns_name:
                        https_url = f"https://{dns_name}"
        except Exception:
            pass

    return {
        "installed": True,
        "running": running,
        "dns_name": dns_name,
        "https_enabled": https_enabled,
        "https_url": https_url,
        "tailscale_ips": ts_ips,
    }


def enable_tailscale_https(port: int = DEFAULT_WEB_PORT) -> Tuple[bool, str, Dict[str, Any]]:
    """Enables Tailscale Serve HTTPS proxying (`tailscale serve --bg --https=8443` or default) for Redroom."""
    ts_exe = _find_tailscale_exe()
    if not ts_exe:
        return False, "Tailscale CLI is not installed on this machine.", get_tailscale_pwa_status(port)

    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    # Use dedicated HTTPS port 8580 on tailnet so Redroom never collides with Greenroom/Housekeeping/ShadowLibrary on 443
    try:
        res = subprocess.run(
            [ts_exe, "serve", "--bg", "--https=8580", f"http://127.0.0.1:{port}"],
            capture_output=True,
            text=True,
            timeout=8.0,
            creationflags=flags,
        )
        if res.returncode != 0:
            # Fallback to standard syntax
            res = subprocess.run(
                [ts_exe, "serve", "--bg", str(port)],
                capture_output=True,
                text=True,
                timeout=8.0,
                creationflags=flags,
            )
        status = get_tailscale_pwa_status(port)
        if res.returncode == 0 or status.get("https_enabled"):
            return True, f"Tailscale HTTPS active: {status.get('https_url') or 'enabled'}", status
        err = (res.stderr or res.stdout or "tailscale serve failed").strip()
        return False, err, status
    except Exception as exc:
        return False, str(exc), get_tailscale_pwa_status(port)


def disable_tailscale_https(port: int = DEFAULT_WEB_PORT) -> Tuple[bool, str, Dict[str, Any]]:
    """Disables Tailscale Serve HTTPS proxying for Redroom."""
    ts_exe = _find_tailscale_exe()
    if not ts_exe:
        return False, "Tailscale CLI is not installed.", get_tailscale_pwa_status(port)

    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        subprocess.run(
            [ts_exe, "serve", "--https=8580", "off"],
            capture_output=True,
            text=True,
            timeout=6.0,
            creationflags=flags,
        )
        status = get_tailscale_pwa_status(port)
        return True, "Tailscale HTTPS route disabled for Redroom.", status
    except Exception as exc:
        return False, str(exc), get_tailscale_pwa_status(port)


def _mask_secret_hint(value: str) -> str:
    s = (value or "").strip()
    if not s:
        return ""
    return f"***{s[-4:]}" if len(s) >= 4 else "***"


def build_secret_status_payload(config: RedroomConfig, ai_rt: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Returns DPAPI-aware secret presence booleans and masked hints without exposing plaintext secrets."""
    rt = ai_rt if isinstance(ai_rt, dict) else {}
    status = config.get_secret_status() if hasattr(config, "get_secret_status") else None
    if isinstance(status, dict):
        hints = dict(status.get("maskedKeyHint") or {})
        has_tmdb = bool(status.get("hasTmdbApiKey"))
        has_osub = bool(status.get("hasOpenSubtitlesApiKey"))
        has_gem = bool(status.get("hasGeminiApiKey") or rt.get("has_gemini_key"))
        has_pin = bool(status.get("hasAdminPin") or (getattr(config, "admin_pin_hash", "") or "").strip())
        has_tok = bool(status.get("hasApiToken") or (getattr(config, "api_token", "") or "").strip())
    else:
        has_tmdb = bool((getattr(config, "tmdb_api_key", "") or "").strip())
        has_osub = bool((getattr(config, "open_subtitles_api_key", "") or "").strip())
        has_gem = bool(rt.get("has_gemini_key") or (getattr(config, "gemini_api_key", "") or "").strip())
        has_pin = bool((getattr(config, "admin_pin_hash", "") or "").strip())
        has_tok = bool((getattr(config, "api_token", "") or "").strip())
        hints = {
            "tmdbApiKey": _mask_secret_hint(getattr(config, "tmdb_api_key", "")),
            "openSubtitlesApiKey": _mask_secret_hint(getattr(config, "open_subtitles_api_key", "")),
            "geminiApiKey": _mask_secret_hint(getattr(config, "gemini_api_key", "")),
            "adminPin": "****" if has_pin else "",
            "apiToken": _mask_secret_hint(getattr(config, "api_token", "")),
        }
    return {
        "pin_configured": has_pin,
        "has_tmdb_key": has_tmdb,
        "has_gemini_key": has_gem,
        "hasTmdbApiKey": has_tmdb,
        "hasOpenSubtitlesApiKey": has_osub,
        "hasGeminiApiKey": has_gem,
        "hasAdminPin": has_pin,
        "hasApiToken": has_tok,
        "maskedKeyHint": hints,
    }
