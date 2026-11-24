# @module: redroom.web.subpath_proxy
# @purpose: X-Forwarded-Prefix sanitization, reverse-proxy subpath URL construction, and scoped PWA manifest/SW helpers
# @depends-on: json, pathlib, re, typing, starlette.requests
# @exports: normalize_forwarded_prefix, resolve_proxy_origin_and_prefix, build_prefixed_api_url, resolve_service_worker_scope, build_scoped_manifest_bytes

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Optional, Tuple
from urllib.parse import urlsplit

from starlette.requests import Request

_SAFE_PREFIX_RE = re.compile(r"^/(?:[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*)$")
_SCHEME_RE = re.compile(r"^https?$", re.IGNORECASE)
_CONTROL_OR_SPACE_RE = re.compile(r"[\s\x00-\x1f\x7f]")


def normalize_forwarded_prefix(raw_header: Optional[str]) -> str:
    """Validates and normalizes `X-Forwarded-Prefix` to a safe subpath like `'/app/redroom'` or `''`."""
    if not raw_header:
        return ""
    first = str(raw_header).split(",", 1)[0].strip()
    if not first or first == "/":
        return ""
    if _CONTROL_OR_SPACE_RE.search(first):
        return ""
    if "\\" in first or ".." in first or "://" in first or "?" in first or "#" in first or ";" in first:
        return ""
    trimmed = first.rstrip("/")
    if not trimmed or not _SAFE_PREFIX_RE.match(trimmed):
        return ""
    return trimmed


def resolve_proxy_origin_and_prefix(
    request: Request,
    fallback_port: int = 5180,
) -> Tuple[str, str, str]:
    """Resolves `(scheme, origin, sanitized_prefix)` for direct and reverse-proxied requests."""
    fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    req_scheme = (getattr(request.url, "scheme", "") or "http").strip().lower()
    scheme = fwd_proto if _SCHEME_RE.match(fwd_proto) else (req_scheme if _SCHEME_RE.match(req_scheme) else "http")

    raw_host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or f"127.0.0.1:{fallback_port}"
    )
    host_hdr = raw_host.split(",", 1)[0].strip()
    if not host_hdr or _CONTROL_OR_SPACE_RE.search(host_hdr) or "/" in host_hdr or "\\" in host_hdr:
        host_hdr = f"127.0.0.1:{fallback_port}"

    raw_prefix = request.headers.get("x-forwarded-prefix") or str(request.scope.get("root_path") or "")
    prefix = normalize_forwarded_prefix(raw_prefix)

    has_fwd_host = bool((request.headers.get("x-forwarded-host") or "").strip())
    host_only = host_hdr.split(":", 1)[0].strip().lower()
    if prefix and not has_fwd_host and host_only in ("127.0.0.1", "localhost", "::1", "[::1]", ""):
        gw_raw = (os.environ.get("MOTHER_GATEWAY_URL") or "").strip()
        if gw_raw and not _CONTROL_OR_SPACE_RE.search(gw_raw):
            parsed = urlsplit(gw_raw)
            if parsed.scheme.lower() in ("http", "https") and parsed.netloc and not _CONTROL_OR_SPACE_RE.search(parsed.netloc):
                scheme = parsed.scheme.lower()
                host_hdr = parsed.netloc

    return scheme, f"{scheme}://{host_hdr}", prefix


def build_prefixed_api_url(
    origin: str,
    prefix: str,
    api_path: str,
    query_string: str = "",
) -> str:
    """Combines origin, validated reverse-proxy prefix, relative API path, and optional query string."""
    clean_path = api_path if api_path.startswith("/") else f"/{api_path}"
    clean_prefix = normalize_forwarded_prefix(prefix)
    if clean_prefix and (clean_path == clean_prefix or clean_path.startswith(f"{clean_prefix}/")):
        full_path = clean_path
    else:
        full_path = f"{clean_prefix}{clean_path}"
    base = f"{origin.rstrip('/')}{full_path}" if origin else full_path
    return f"{base}?{query_string}" if query_string else base


def resolve_service_worker_scope(request: Request) -> str:
    """Returns `'/app/redroom/'` when proxied via X-Forwarded-Prefix, or `'/'` on direct root origin."""
    prefix = normalize_forwarded_prefix(
        request.headers.get("x-forwarded-prefix") or str(request.scope.get("root_path") or "")
    )
    return f"{prefix}/" if prefix else "/"


def build_scoped_manifest_bytes(manifest_path: Path, prefix: str) -> bytes:
    """Returns manifest JSON bytes scoped to `prefix/` behind a subpath proxy, or raw bytes at root."""
    raw_text = manifest_path.read_text(encoding="utf-8")
    clean_prefix = normalize_forwarded_prefix(prefix)
    if not clean_prefix:
        return raw_text.encode("utf-8")
    try:
        data: Any = json.loads(raw_text)
        if not isinstance(data, dict):
            return raw_text.encode("utf-8")
        scope_root = f"{clean_prefix}/"
        data["id"] = scope_root
        data["start_url"] = scope_root
        data["scope"] = scope_root
        return (json.dumps(data, indent=2) + "\n").encode("utf-8")
    except (OSError, ValueError):
        return raw_text.encode("utf-8")
