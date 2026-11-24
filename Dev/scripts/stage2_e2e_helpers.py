# @module stage2_e2e_helpers.py
# @purpose Modular HTTP/SSE, payload server, Foundation automation, Chromium CDP, PNG validation, and sandbox env helpers for Redroom Stage 2 E2E.
# @inputs Sandbox config dictionary, Portable ZIP bytes, Chromium executable, and loopback automation/CDP endpoints (@depends-on socket, struct, urllib, json, threading, base64, subprocess)
# @outputs Reusable helper classes and functions for stage2_e2e_runner.py (@exports build_sandbox_env, find_browser, validate_png, wait_http_ok, http_json, http_raw, read_sse_first_event, stop_proc, free_port, start_payload_server, AutomationClient, find_node, CdpClient, attach_automation, detach_automation, emit_hub_event)
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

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


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def validate_png(path: Path, *, min_bytes: int = 2048) -> Path:
    data = path.read_bytes()
    if len(data) < min_bytes or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError(f"Invalid or undersized PNG at '{path}' ({len(data)} bytes).")
    if len(data) >= 24 and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        if w <= 0 or h <= 0:
            raise AssertionError(f"PNG '{path}' has zero dimensions ({w}x{h}).")
    return path


def wait_http_ok(url: str, *, headers: dict[str, str] | None = None, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    last_err = ""
    while time.monotonic() < deadline:
        try:
            req = urllib.request.Request(url, headers=headers or {}, method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if 200 <= int(resp.status) < 300:
                    return
        except Exception as exc:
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
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=timeout)
    except Exception:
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
        parts = [p for p in env.get("PATH", "").split(os.pathsep) if p and "python" not in p.lower() and ".venv" not in p.lower()]
        env["PATH"] = os.pathsep.join(parts)
    if extra:
        env.update(extra)
    return env


def find_browser() -> Path:
    for root in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "")):
        for rel in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            if root and (p := Path(root) / rel).is_file():
                return p
    raise FileNotFoundError("Microsoft Edge or Google Chrome executable not found for CDP browser verification.")


def find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for cand in Path(os.environ.get("LOCALAPPDATA", "")).glob("Microsoft/WinGet/Packages/Gyan.FFmpeg*/*/bin/ffmpeg.exe"):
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
        data = srv.tampered_bytes if path == "tampered.zip" else (srv.portable_bytes if path == srv.portable_name else None)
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
        for k, v in (("Accept-Ranges", "bytes"), ("Content-Length", str(len(chunk))), ("Content-Type", "application/zip")):
            self.send_header(k, v)
        self.end_headers()
        if not head_only:
            self.wfile.write(chunk)

    def log_message(self, fmt: str, *args: Any) -> None:
        return


def start_payload_server(portable_zip: Path) -> Any:
    p_bytes = portable_zip.read_bytes()
    srv: Any = ThreadingHTTPServer(("127.0.0.1", 0), _LocalPayloadHandler)
    srv.portable_name = portable_zip.name
    srv.portable_bytes = p_bytes
    srv.tampered_bytes = p_bytes[:-16] + b"TAMPERED_BYTES!!"
    srv.missing_hits = 0
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class AutomationClient:
    def __init__(self, port: int, token: str, snap_dir: Path) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        self.snap_dir = snap_dir

    def wait_ready(self) -> None:
        wait_http_ok(f"{self.base}/v1/health", headers=self.headers, timeout=20.0)

    def tree(self) -> dict[str, Any]:
        st, _h, body = http_json("GET", f"{self.base}/v1/tree", headers=self.headers)
        if st != 200 or not isinstance(body, dict):
            raise RuntimeError(f"GET /v1/tree failed ({st}): {body}")
        return dict(body.get("data") or {})

    def click(self, target_id: str) -> None:
        st, _h, body = http_json("POST", f"{self.base}/v1/pointer", {"action": "click", "targetId": target_id}, headers=self.headers)
        if st != 200 or not isinstance(body, dict) or not body.get("isPassed"):
            raise RuntimeError(f"Click '{target_id}' failed ({st}): {body}")

    def snapshot(self, out_png: Path) -> Path:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        st, _h, raw = http_raw("GET", f"{self.base}/v1/snapshot.png", headers=self.headers)
        if st == 200 and raw.startswith(b"\x89PNG"):
            out_png.write_bytes(raw)
        else:
            staged = self.snap_dir / f"snap_{uuid.uuid4().hex[:8]}.png"
            staged.parent.mkdir(parents=True, exist_ok=True)
            st2, _h2, body2 = http_json("POST", f"{self.base}/v1/snapshot", {"filePath": str(staged), "snapshotFormat": "png"}, headers=self.headers)
            if st2 != 200 or not staged.is_file():
                raise RuntimeError(f"POST /v1/snapshot failed ({st2}): {body2}")
            out_png.write_bytes(staged.read_bytes())
        return validate_png(out_png)


def iter_nodes(node: dict[str, Any]):
    yield node
    for child in node.get("children") or []:
        yield from iter_nodes(child)


def find_node(
    node: dict[str, Any],
    node_id: str = "",
    *,
    control_type: str = "",
    text_contains: str = "",
) -> dict[str, Any] | None:
    for item in iter_nodes(node):
        if node_id and item.get("id") == node_id:
            return item
        if control_type and control_type.lower() not in str(item.get("controlType", "")).lower():
            continue
        if text_contains and text_contains.lower() in str(item.get("text", "")).lower():
            return item
    return None


class CdpClient:
    def __init__(self, cdp_port: int, url_fragment: str = "127.0.0.1") -> None:
        deadline = time.monotonic() + 25.0
        ws_url = ""
        while time.monotonic() < deadline and not ws_url:
            try:
                _s, _h, pages = http_json("GET", f"http://127.0.0.1:{cdp_port}/json/list")
                if isinstance(pages, list):
                    ws_url = next((p.get("webSocketDebuggerUrl", "") for p in pages if p.get("type") == "page" and url_fragment in p.get("url", "")), "")
            except Exception:
                time.sleep(0.25)
        if not ws_url:
            raise TimeoutError(f"Timed out finding CDP page containing '{url_fragment}'.")
        host_port, _, path = ws_url.removeprefix("ws://").partition("/")
        host, _, port_s = host_port.partition(":")
        self.sock = socket.create_connection((host, int(port_s)), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        self.sock.sendall(
            f"GET /{path} HTTP/1.1\r\nHost: {host_port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode("ascii")
        )
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(1024)
        self._id = 0
        self.console_errors: list[str] = []

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        mid = self._id
        raw = json.dumps({"id": mid, "method": method, "params": params or {}}).encode("utf-8")
        mask = os.urandom(4)
        ln = len(raw)
        hdr = bytearray([0x81])
        hdr.extend([0x80 | ln] if ln < 126 else ([0x80 | 126, *struct.pack("!H", ln)] if ln < 65536 else [0x80 | 127, *struct.pack("!Q", ln)]))
        self.sock.sendall(bytes(hdr) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(raw)))
        while True:
            b1, b2 = self.sock.recv(2)
            rlen = b2 & 0x7F
            if rlen == 126:
                rlen = struct.unpack("!H", self.sock.recv(2))[0]
            elif rlen == 127:
                rlen = struct.unpack("!Q", self.sock.recv(8))[0]
            data = bytearray()
            while len(data) < rlen:
                data.extend(self.sock.recv(rlen - len(data)))
            opcode = b1 & 0x0F
            if opcode == 0x8:
                raise EOFError("CDP WebSocket closed.")
            if opcode in (0x1, 0x2):
                obj = json.loads(data.decode("utf-8", errors="replace"))
                if obj.get("method") == "Runtime.exceptionThrown":
                    self.console_errors.append(json.dumps(obj.get("params", {})))
                if obj.get("id") == mid:
                    if "error" in obj:
                        raise RuntimeError(f"CDP {method} failed: {obj['error']}")
                    return dict(obj.get("result") or {})

    def eval_js(self, expr: str) -> Any:
        res = self.call("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True})
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def screenshot(self, out_png: Path) -> Path:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        res = self.call("Page.captureScreenshot", {"format": "png"})
        out_png.write_bytes(base64.b64decode(res.get("data", "")))
        return validate_png(out_png)


def attach_automation(ctl_port: int, auto_port: int, token: str, pid: int, label: str, snap_dir: Path) -> None:
    if ctl_port <= 0:
        return
    try:
        http_json("POST", f"http://127.0.0.1:{ctl_port}/attach", {"automationPort": auto_port, "automationToken": token, "targetPid": pid, "label": label, "snapshotDir": str(snap_dir)}, timeout=2.0)
    except Exception:
        pass


def detach_automation(ctl_port: int, auto_port: int, pid: int) -> None:
    if ctl_port <= 0:
        return
    try:
        http_json("POST", f"http://127.0.0.1:{ctl_port}/detach", {"automationPort": auto_port, "targetPid": pid}, timeout=2.0)
    except Exception:
        pass


def emit_hub_event(hub_url: str, session_id: str, step_id: str, title: str, status: str, message: str) -> None:
    if not hub_url:
        return
    try:
        http_json("POST", f"{hub_url.rstrip('/')}/api/v1/event", {"type": "step", "sessionId": session_id, "project": "Redroom v0.2.0", "stepId": step_id, "stepTitle": title, "status": status, "message": message}, timeout=1.5)
    except Exception:
        pass
