# @module: redroom.web.auth
# @purpose: Pure-ASGI tiered authentication, session cookies, and API token verification.
# @depends-on: hashlib, hmac, ipaddress, pathlib, secrets, time, starlette, redroom.core.config, redroom.web.network
# @exports: SESSION_COOKIE_NAME, SESSION_TTL_DAYS, RedroomAuthMiddleware, ensure_api_token, verify_pin_hash
"""Tiered pure-ASGI authentication and session verification for Redroom."""

import hashlib
import hmac
import ipaddress
import secrets
import time
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse

from redroom.core.config import RedroomConfig
from redroom.web.network import (
    detect_network_urls as detect_network_urls,
    disable_tailscale_https as disable_tailscale_https,
    enable_tailscale_https as enable_tailscale_https,
    get_tailscale_pwa_status as get_tailscale_pwa_status,
)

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


def is_loopback_host(host: str | None) -> bool:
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


def hash_pin(pin: str, salt_hex: str | None = None) -> str:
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


def verify_session_cookie(cookie_val: str | None, signing_secret: str) -> bool:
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
) -> dict[str, Any]:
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

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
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


def _mask_secret_hint(value: str) -> str:
    s = (value or "").strip()
    if not s:
        return ""
    return f"***{s[-4:]}" if len(s) >= 4 else "***"


def build_secret_status_payload(config: RedroomConfig, ai_rt: dict[str, Any] | None = None) -> dict[str, Any]:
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
