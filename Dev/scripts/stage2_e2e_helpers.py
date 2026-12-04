# @module: scripts.stage2_e2e_helpers
# @purpose: Sandbox environment, HTTP/SSE, payload server, and tool discovery helpers for Stage 2 E2E.
# @depends-on: contextlib, http.server, json, os, pathlib, shutil, socket, subprocess, threading, time, urllib
# @exports: build_sandbox_env, find_browser, find_ffmpeg, free_port, http_json, http_raw, wait_http_ok
"""Core sandbox environment, HTTP/SSE, process, and payload server helpers for Stage 2 E2E."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stage2_e2e_clients import (
        AutomationClient as AutomationClient,
        CdpClient as CdpClient,
        attach_automation as attach_automation,
        detach_automation as detach_automation,
        emit_hub_event as emit_hub_event,
        find_node as find_node,
        iter_nodes as iter_nodes,
        validate_png as validate_png,
    )

_WINDOWS_SYSTEM_ENV_KEYS = (
    "SystemDrive",
    "ProgramData",
    "ProgramFiles",
    "ProgramFiles(x86)",
    "CommonProgramFiles",
    "CommonProgramFiles(x86)",
    "ALLUSERSPROFILE",
    "PUBLIC",
    "WINDIR",
    "SystemRoot",
)

_CLIENT_EXPORTS = {
    "AutomationClient",
    "CdpClient",
    "attach_automation",
    "detach_automation",
    "emit_hub_event",
    "find_node",
    "iter_nodes",
    "validate_png",
}


def __getattr__(name: str) -> Any:
    if name in _CLIENT_EXPORTS:
        import stage2_e2e_clients as _clients

        return getattr(_clients, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def sandbox_d_root(cfg: dict[str, Any]) -> Path:
    """Resolve the active sandbox D: drive root or backing directory."""
    d_drive = str(cfg.get("drives", {}).get("SANDBOX_D_DRIVE") or "").strip()
    return Path(f"{d_drive}\\") if d_drive else Path(str(cfg["dBackingDir"]))


def free_port() -> int:
    """Allocate an ephemeral loopback TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_http_ok(url: str, *, headers: dict[str, str] | None = None, timeout: float = 15.0) -> None:
    """Poll url until an HTTP 2xx response is returned or timeout expires."""
    deadline = time.monotonic() + timeout
    last_err = ""
    while time.monotonic() < deadline:
        try:
            req = urllib.request.Request(url, headers=headers or {}, method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if 200 <= int(resp.status) < 300:
                    return
        except (OSError, urllib.error.URLError, TimeoutError, ValueError) as exc:
            last_err = str(exc)
            time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for 2xx from '{url}': {last_err}")


def http_raw(
    method: str,
    url: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], bytes]:
    """Execute an HTTP request and return (status, lowercased_headers, raw_bytes)."""
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return int(resp.status), hdrs, resp.read()
    except urllib.error.HTTPError as exc:
        hdrs = {k.lower(): v for k, v in exc.headers.items()}
        return int(exc.code), hdrs, exc.read()


def http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], Any]:
    """Execute a JSON HTTP request and decode the response body when valid JSON."""
    hdrs = dict(headers or {})
    body = None
    if payload is not None:
        hdrs.setdefault("Content-Type", "application/json")
        body = json.dumps(payload).encode("utf-8")
    status, resp_hdrs, raw = http_raw(method, url, body=body, headers=hdrs, timeout=timeout)
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, resp_hdrs, json.loads(text)
    except json.JSONDecodeError:
        return status, resp_hdrs, text


def read_sse_first_event(url: str, *, timeout: float = 10.0) -> tuple[int, dict[str, str], str]:
    """Open an SSE stream and read through the first data: line."""
    req = urllib.request.Request(url, headers={"Accept": "text/event-stream"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        chunks: list[str] = []
        for _ in range(30):
            line = resp.readline().decode("utf-8", errors="replace")
            if not line:
                break
            chunks.append(line)
            if line.startswith("data:"):
                break
        return int(resp.status), hdrs, "".join(chunks)


def stop_proc(proc: subprocess.Popen[Any] | None, *, timeout: float = 6.0) -> None:
    """Terminate a child process gracefully, falling back to forced tree kill."""
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], check=False, capture_output=True)
        else:
            proc.kill()


def build_sandbox_env(
    cfg: dict[str, Any],
    *,
    extra: dict[str, str] | None = None,
    offline_no_proxy: bool = False,
    strip_python_from_path: bool = False,
) -> dict[str, str]:
    """Construct an isolated process environment mapped to the 4-drive sandbox directories."""
    env = dict(os.environ)
    env.pop("APP_ISOLATED_TEST", None)
    for key in _WINDOWS_SYSTEM_ENV_KEYS:
        if key in os.environ:
            env[key] = os.environ[key]

    profile = Path(cfg["sandboxProfileDir"])
    local_app = profile / "AppData" / "Local"
    roaming_app = profile / "AppData" / "Roaming"
    temp_dir = Path(cfg["sandboxRoot"]) / "temp"
    for folder in (profile, local_app, roaming_app, temp_dir):
        folder.mkdir(parents=True, exist_ok=True)

    env["FOUNDATION_SANDBOX_ROOT"] = str(cfg["sandboxRoot"])
    env["FOUNDATION_SANDBOX_PROFILE_DIR"] = str(profile)
    for drive_key in ("SANDBOX_C_DRIVE", "SANDBOX_D_DRIVE", "SANDBOX_REMOVABLE_DRIVE", "SANDBOX_DISC_DRIVE"):
        val = cfg.get("drives", {}).get(drive_key, "")
        if val:
            env[drive_key] = val
    env["USERPROFILE"] = str(profile)
    env["LOCALAPPDATA"] = str(local_app)
    env["APPDATA"] = str(roaming_app)
    env["TEMP"] = str(temp_dir)
    env["TMP"] = str(temp_dir)
    env["FOUNDATION_SUPPRESS_MODALS"] = "1"
    env["REDROOM_SUPPRESS_BROWSER"] = "1"
    if offline_no_proxy:
        env["NO_PROXY"] = "*"
        env["HTTP_PROXY"] = "http://127.0.0.1:9"
        env["HTTPS_PROXY"] = "http://127.0.0.1:9"
    if strip_python_from_path:
        parts = [
            p
            for p in env.get("PATH", "").split(os.pathsep)
            if p and "python" not in p.lower() and ".venv" not in p.lower()
        ]
        env["PATH"] = os.pathsep.join(parts)
    if extra:
        env.update(extra)
    return env


def find_browser() -> Path:
    """Locate Microsoft Edge or Google Chrome executable for CDP checks."""
    for root in (
        os.environ.get("ProgramFiles(x86)", ""),
        os.environ.get("ProgramFiles", ""),
        os.environ.get("LOCALAPPDATA", ""),
    ):
        for rel in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            if root and (p := Path(root) / rel).is_file():
                return p
    raise FileNotFoundError("Microsoft Edge or Google Chrome executable not found for CDP browser verification.")


def find_ffmpeg() -> str:
    """Locate ffmpeg executable on PATH or WinGet packages."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for cand in Path(os.environ.get("LOCALAPPDATA", "")).glob(
        "Microsoft/WinGet/Packages/Gyan.FFmpeg*/*/bin/ffmpeg.exe"
    ):
        if cand.is_file():
            return str(cand)
    raise FileNotFoundError("ffmpeg executable not found on PATH or WinGet packages.")


class _LocalPayloadHandler(BaseHTTPRequestHandler):
    def do_HEAD(self) -> None:
        self._serve(head_only=True)

    def do_GET(self) -> None:
        self._serve(head_only=False)

    def _serve(self, *, head_only: bool) -> None:
        srv: Any = self.server
        path = self.path.split("?", 1)[0].lstrip("/")
        if path == "missing.zip":
            srv.missing_hits += 1
        data = (
            srv.tampered_bytes
            if path == "tampered.zip"
            else (srv.portable_bytes if path == srv.portable_name else None)
        )
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            s_str, _, e_str = rng[6:].partition("-")
            s_idx = int(s_str or 0)
            e_idx = int(e_str) if e_str else len(data) - 1
            chunk = data[s_idx : e_idx + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {s_idx}-{s_idx + len(chunk) - 1}/{len(data)}")
        else:
            chunk = data
            self.send_response(200)
        for k, v in (
            ("Accept-Ranges", "bytes"),
            ("Content-Length", str(len(chunk))),
            ("Content-Type", "application/zip"),
        ):
            self.send_header(k, v)
        self.end_headers()
        if not head_only:
            self.wfile.write(chunk)

    def log_message(self, fmt: str, *args: Any) -> None:
        return


def start_payload_server(portable_zip: Path) -> Any:
    """Start a local HTTP payload server serving portable_zip, tampered.zip, and 404 tracking."""
    p_bytes = portable_zip.read_bytes()
    srv: Any = ThreadingHTTPServer(("127.0.0.1", 0), _LocalPayloadHandler)
    srv.portable_name = portable_zip.name
    srv.portable_bytes = p_bytes
    srv.tampered_bytes = p_bytes[:-16] + b"TAMPERED_BYTES!!"
    srv.missing_hits = 0
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
