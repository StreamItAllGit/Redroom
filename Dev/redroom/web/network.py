# @module: redroom.web.network
# @purpose: Network URL discovery and Tailscale Serve HTTPS PWA provisioning.
# @depends-on: ipaddress, json, os, pathlib, re, shutil, socket, subprocess, redroom.core.config
# @exports: detect_network_urls, get_tailscale_pwa_status, enable_tailscale_https, disable_tailscale_https
"""Network discovery and Tailscale Serve HTTPS PWA provisioning for Redroom."""

import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any

from redroom.core.config import CREATE_NO_WINDOW
from redroom.web import DEFAULT_WEB_PORT


def _find_tailscale_exe() -> str | None:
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


def detect_network_urls(port: int = DEFAULT_WEB_PORT) -> dict[str, Any]:
    """Discovers Localhost, LAN IPv4, Tailscale IPv4 (`100.64.0.0/10`), and Tailscale MagicDNS URLs."""
    localhost_url = f"http://127.0.0.1:{port}"
    lan_ips: list[str] = []
    tailscale_ips: list[str] = []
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
            if s not in lan_ips:
                lan_ips.append(s)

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
                _classify_ip(str(info[4][0]))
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


def get_tailscale_pwa_status(port: int = DEFAULT_WEB_PORT) -> dict[str, Any]:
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
    ts_ips: list[str] = []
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
                        https_url = (
                            f"https://{h_name}:{h_port}" if (h_port and h_port != "443") else f"https://{h_name}"
                        )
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


def enable_tailscale_https(port: int = DEFAULT_WEB_PORT) -> tuple[bool, str, dict[str, Any]]:
    """Enables Tailscale Serve HTTPS proxying (`tailscale serve --bg --https=8580`) for Redroom."""
    ts_exe = _find_tailscale_exe()
    if not ts_exe:
        return False, "Tailscale CLI is not installed on this machine.", get_tailscale_pwa_status(port)

    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        res = subprocess.run(
            [ts_exe, "serve", "--bg", "--https=8580", f"http://127.0.0.1:{port}"],
            capture_output=True,
            text=True,
            timeout=8.0,
            creationflags=flags,
        )
        if res.returncode != 0:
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


def disable_tailscale_https(port: int = DEFAULT_WEB_PORT) -> tuple[bool, str, dict[str, Any]]:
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
