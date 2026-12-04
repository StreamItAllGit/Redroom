# @module: scripts.stage2_e2e_clients
# @purpose: Automation UI client, CDP WebSocket client, PNG check, and hub telemetry helpers.
# @depends-on: base64, contextlib, json, os, pathlib, socket, struct, time, urllib, uuid, stage2_e2e_helpers
# @exports: validate_png, AutomationClient, find_node, CdpClient, attach_automation, detach_automation, emit_hub_event
"""UI automation, CDP WebSocket, PNG validation, and hub telemetry clients for Stage 2 E2E."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import socket
import struct
import time
import urllib.error
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from stage2_e2e_helpers import http_json, http_raw, wait_http_ok


def validate_png(path: Path, *, min_bytes: int = 2048) -> Path:
    """Assert path is a non-empty valid PNG with non-zero dimensions."""
    data = path.read_bytes()
    if len(data) < min_bytes or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError(f"Invalid or undersized PNG at '{path}' ({len(data)} bytes).")
    if len(data) >= 24 and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        if w <= 0 or h <= 0:
            raise AssertionError(f"PNG '{path}' has zero dimensions ({w}x{h}).")
    return path


class AutomationClient:
    """HTTP client for Foundation StandardInstallerHost UI automation endpoints."""

    def __init__(self, port: int, token: str, snap_dir: Path) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        self.snap_dir = snap_dir

    def wait_ready(self) -> None:
        """Wait until the automation endpoint reports healthy."""
        wait_http_ok(f"{self.base}/v1/health", headers=self.headers, timeout=20.0)

    def tree(self) -> dict[str, Any]:
        """Fetch the active UI accessibility/control tree."""
        st, _h, body = http_json("GET", f"{self.base}/v1/tree", headers=self.headers)
        if st != 200 or not isinstance(body, dict):
            raise RuntimeError(f"GET /v1/tree failed ({st}): {body}")
        return dict(body.get("data") or {})

    def click(self, target_id: str) -> None:
        """Invoke a pointer click on target_id."""
        st, _h, body = http_json(
            "POST", f"{self.base}/v1/pointer", {"action": "click", "targetId": target_id}, headers=self.headers
        )
        if st != 200 or not isinstance(body, dict) or not body.get("isPassed"):
            raise RuntimeError(f"Click '{target_id}' failed ({st}): {body}")

    def snapshot(self, out_png: Path) -> Path:
        """Capture and validate a PNG snapshot of the automated window."""
        out_png.parent.mkdir(parents=True, exist_ok=True)
        st, _h, raw = http_raw("GET", f"{self.base}/v1/snapshot.png", headers=self.headers)
        if st == 200 and raw.startswith(b"\x89PNG"):
            out_png.write_bytes(raw)
        else:
            staged = self.snap_dir / f"snap_{uuid.uuid4().hex[:8]}.png"
            staged.parent.mkdir(parents=True, exist_ok=True)
            st2, _h2, body2 = http_json(
                "POST",
                f"{self.base}/v1/snapshot",
                {"filePath": str(staged), "snapshotFormat": "png"},
                headers=self.headers,
            )
            if st2 != 200 or not staged.is_file():
                raise RuntimeError(f"POST /v1/snapshot failed ({st2}): {body2}")
            out_png.write_bytes(staged.read_bytes())
        return validate_png(out_png)


def iter_nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Depth-first iterator over UI automation tree nodes."""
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
    """Find the first UI tree node matching id, control_type, or substring text."""
    for item in iter_nodes(node):
        if node_id and item.get("id") == node_id:
            return item
        if control_type and control_type.lower() not in str(item.get("controlType", "")).lower():
            continue
        if text_contains and text_contains.lower() in str(item.get("text", "")).lower():
            return item
    return None


class CdpClient:
    """Minimal Chrome DevTools Protocol WebSocket client for UI verification."""

    def __init__(self, cdp_port: int, url_fragment: str = "127.0.0.1") -> None:
        deadline = time.monotonic() + 25.0
        ws_url = ""
        while time.monotonic() < deadline and not ws_url:
            try:
                _s, _h, pages = http_json("GET", f"http://127.0.0.1:{cdp_port}/json/list")
                if isinstance(pages, list):
                    ws_url = next(
                        (
                            p.get("webSocketDebuggerUrl", "")
                            for p in pages
                            if p.get("type") == "page" and url_fragment in p.get("url", "")
                        ),
                        "",
                    )
            except (OSError, urllib.error.URLError, TimeoutError, ValueError):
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
        """Send a CDP command frame and wait for its matching response."""
        self._id += 1
        mid = self._id
        raw = json.dumps({"id": mid, "method": method, "params": params or {}}).encode("utf-8")
        mask = os.urandom(4)
        ln = len(raw)
        hdr = bytearray([0x81])
        hdr.extend(
            [0x80 | ln]
            if ln < 126
            else ([0x80 | 126, *struct.pack("!H", ln)] if ln < 65536 else [0x80 | 127, *struct.pack("!Q", ln)])
        )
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
        """Evaluate JavaScript in the inspected browser page."""
        res = self.call("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True})
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def screenshot(self, out_png: Path) -> Path:
        """Capture and validate a browser page screenshot."""
        out_png.parent.mkdir(parents=True, exist_ok=True)
        res = self.call("Page.captureScreenshot", {"format": "png"})
        out_png.write_bytes(base64.b64decode(res.get("data", "")))
        return validate_png(out_png)


def attach_automation(ctl_port: int, auto_port: int, token: str, pid: int, label: str, snap_dir: Path) -> None:
    """Register an active automated wizard window with the exebox stream controller."""
    if ctl_port <= 0:
        return
    with contextlib.suppress(OSError, urllib.error.URLError, TimeoutError, ValueError, RuntimeError):
        http_json(
            "POST",
            f"http://127.0.0.1:{ctl_port}/attach",
            {
                "automationPort": auto_port,
                "automationToken": token,
                "targetPid": pid,
                "label": label,
                "snapshotDir": str(snap_dir),
            },
            timeout=2.0,
        )


def detach_automation(ctl_port: int, auto_port: int, pid: int) -> None:
    """Unregister an automated wizard window from the exebox stream controller."""
    if ctl_port <= 0:
        return
    with contextlib.suppress(OSError, urllib.error.URLError, TimeoutError, ValueError, RuntimeError):
        http_json(
            "POST", f"http://127.0.0.1:{ctl_port}/detach", {"automationPort": auto_port, "targetPid": pid}, timeout=2.0
        )


def emit_hub_event(hub_url: str, session_id: str, step_id: str, title: str, status: str, message: str) -> None:
    """Best-effort Stage 2 step telemetry post to the local exebox viewer hub."""
    if not hub_url:
        return
    with contextlib.suppress(OSError, urllib.error.URLError, TimeoutError, ValueError, RuntimeError):
        http_json(
            "POST",
            f"{hub_url.rstrip('/')}/api/v1/event",
            {
                "type": "step",
                "sessionId": session_id,
                "project": "Redroom v0.2.0",
                "stepId": step_id,
                "stepTitle": title,
                "status": status,
                "message": message,
            },
            timeout=1.5,
        )
