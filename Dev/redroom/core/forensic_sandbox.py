"""Ephemeral Tier 4 Forensic Sandbox & Pathed Media Toolchain Runner for Redroom.

Provides an isolated, pre-initialized per-investigation workspace (`ai_forensic_sandbox_*`)
inside `scratch_dir` where the Tier 4 Antigravity forensic model has full permission to
create, read, modify, delete files/directories, and execute custom Python analysis scripts,
while strictly blocking any filesystem write, modification, deletion, or unpathed command
execution outside `sandbox_root`.

External media/OCR utilities (`ffmpeg`, `ffprobe`, `mkvextract`, `mkvmerge`, `mkvinfo`,
`subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`, and any user-configured pathed
tools) are resolved exclusively from `RedroomConfig`'s allowlisted Forensic Tool Registry
with read-only input access to the target rip folder and all outputs strictly confined
inside `sandbox_root`.
"""
import hmac
import http.server
import inspect
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from redroom.core.config import (
    RedroomConfig,
    register_active_scratch,
    unregister_active_scratch,
)

_WIN32_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
_DRIVE_OR_ROOT_IN_TOKEN_RE = re.compile(r"(?:^|[=:])([A-Za-z]:[\\/]|\\\\|\.\.(?:[\\/]|$))")
_MKVEXTRACT_COLON_SPEC_RE = re.compile(r"^(\d+):(.+)$")

# Standalone CPython audit-hook bootstrap written into `.internal/_sandbox_runner.py` (read-only to model tools)
_PYTHON_SANDBOX_BOOTSTRAP_CODE = '''"""Redroom Tier 4 CPython Audit-Hook Sandbox Runner."""
import os
import pathlib
import runpy
import sys

def _main() -> None:
    if len(sys.argv) < 3:
        sys.stderr.write("Usage: _sandbox_runner.py <sandbox_root> <script_path> [args...]\\n")
        sys.exit(2)

    sandbox_root = pathlib.Path(sys.argv[1]).resolve()
    internal_dir = (sandbox_root / ".internal").resolve()
    script_path = pathlib.Path(sys.argv[2]).resolve()
    script_args = sys.argv[3:]

    root_nc = os.path.normcase(str(sandbox_root))
    internal_nc = os.path.normcase(str(internal_dir))
    reparse_flag = 0x0400

    def _has_reparse_or_symlink(target: pathlib.Path) -> bool:
        cur = target
        while True:
            try:
                if cur.exists() or cur.is_symlink():
                    if cur.is_symlink():
                        return True
                    st = os.lstat(cur)
                    if getattr(st, "st_file_attributes", 0) & reparse_flag:
                        return True
            except OSError:
                return True
            if os.path.normcase(str(cur)) == root_nc or cur.parent == cur:
                break
            cur = cur.parent
        return False

    def _is_writable_sandbox_target(raw_p) -> bool:
        if raw_p is None or isinstance(raw_p, int):
            return False
        try:
            p_obj = pathlib.Path(os.fsdecode(raw_p))
            if not p_obj.is_absolute():
                p_obj = pathlib.Path(os.getcwd()) / p_obj
            resolved = p_obj.resolve()
            res_nc = os.path.normcase(str(resolved))
            if not (res_nc == root_nc or res_nc.startswith(root_nc + os.sep)):
                return False
            if res_nc == internal_nc or res_nc.startswith(internal_nc + os.sep):
                return False
            if _has_reparse_or_symlink(p_obj):
                return False
            return True
        except Exception:
            return False

    write_flags_mask = (
        getattr(os, "O_WRONLY", 1)
        | getattr(os, "O_RDWR", 2)
        | getattr(os, "O_CREAT", 0x0100)
        | getattr(os, "O_TRUNC", 0x0200)
        | getattr(os, "O_APPEND", 0x0008)
    )

    def _audit_guard(event: str, args: tuple) -> None:
        if event == "open":
            path_arg, mode, flags = args[0], args[1], args[2]
            is_write = (
                isinstance(mode, str) and any(ch in mode for ch in ("w", "a", "x", "+"))
            ) or bool(int(flags or 0) & write_flags_mask)
            if is_write and not _is_writable_sandbox_target(path_arg):
                raise PermissionError(
                    f"Redroom Tier 4 Sandbox blocked file write outside sandbox_root: {path_arg}"
                )
        elif event in (
            "os.remove",
            "os.unlink",
            "os.rmdir",
            "os.mkdir",
            "os.chmod",
            "os.chown",
            "os.truncate",
            "os.utime",
        ):
            if not _is_writable_sandbox_target(args[0]):
                raise PermissionError(
                    f"Redroom Tier 4 Sandbox blocked {event} outside sandbox_root: {args[0]}"
                )
        elif event in ("os.rename", "os.replace", "os.link", "os.symlink"):
            if not (_is_writable_sandbox_target(args[0]) and _is_writable_sandbox_target(args[1])):
                raise PermissionError(
                    f"Redroom Tier 4 Sandbox blocked {event} outside sandbox_root: {args[:2]}"
                )
        elif event == "shutil.rmtree":
            if not _is_writable_sandbox_target(args[0]):
                raise PermissionError(
                    f"Redroom Tier 4 Sandbox blocked shutil.rmtree outside sandbox_root: {args[0]}"
                )
        elif event in (
            "subprocess.Popen",
            "os.system",
            "os.exec",
            "os.posix_spawn",
            "os.spawn",
        ):
            raise PermissionError(
                f"Redroom Tier 4 Sandbox blocked direct process spawn ({event}) inside Python script; "
                "invoke pathed tools via run_registered_media_tool instead."
            )
        elif event.startswith(("winreg.Create", "winreg.Set", "winreg.Delete", "winreg.Save")):
            raise PermissionError(f"Redroom Tier 4 Sandbox blocked registry mutation ({event}).")

    if not _is_writable_sandbox_target(script_path):
        sys.stderr.write(f"PermissionError: Script {script_path} is outside sandbox_root.\\n")
        sys.exit(3)

    sys.dont_write_bytecode = True
    sys.argv = [str(script_path), *script_args]
    sys.path.insert(0, str(script_path.parent))
    sys.addaudithook(_audit_guard)
    runpy.run_path(str(script_path), run_name="__main__")

if __name__ == "__main__":
    _main()
'''

_CLI_TOOL_RUNNER_TEMPLATE = '''"""Redroom Loopback Forensic Tool Runner for Standalone Antigravity CLI (`agy.EXE`).

Calls back into the live Redroom process over authenticated 127.0.0.1 loopback IPC so:
- `LocalASREngine` (Faster-Whisper) stays warm in GPU VRAM / RAM across tool calls.
- Live tool execution progress streams directly into the Redroom Global Engine Terminal Drawer.
- Tier 3 (read-only investigative tools) vs. Tier 4 (full sandbox + pathed media toolchain) separation is enforced.

Usage examples:
  python context/run_forensic_tool.py --list
  python context/run_forensic_tool.py inspect_container_and_chapters
  python context/run_forensic_tool.py inspect_disc_folder_topology
  python context/run_forensic_tool.py transcribe_audio_window --start_seconds 1520 --duration_seconds 60
  python context/run_forensic_tool.py transcribe_audio_window --json-args '{"start_seconds": 0, "duration_seconds": 75}'
  python context/run_forensic_tool.py extract_video_frames_for_vision --timestamps_csv "15,48,1580"
  python context/run_forensic_tool.py run_registered_media_tool --tool_name ffprobe --args_json '["-v", "error", "-show_chapters", "-of", "json", "@TARGET_MKV"]'
"""
import json
import pathlib
import sys
import urllib.error
import urllib.request

BRIDGE_URL = __BRIDGE_URL_LITERAL__
BRIDGE_TOKEN = __BRIDGE_TOKEN_LITERAL__
BRIDGE_TIER = __BRIDGE_TIER_LITERAL__


def _http_request(method: str, path: str, payload: dict | None = None) -> dict:
    data = None
    headers = {
        "X-Redroom-Forensic-Token": BRIDGE_TOKEN,
        "Accept": "application/json",
    }
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(f"{BRIDGE_URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=620) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as he:
        err_body = he.read().decode("utf-8", errors="replace")
        return {"ok": False, "error": f"HTTP {he.code}: {err_body}"}
    except Exception as exc:
        return {"ok": False, "error": f"Forensic IPC bridge connection error: {exc}"}


def _print_tool_catalog() -> int:
    res = _http_request("GET", "/tools")
    if not res.get("ok"):
        sys.stderr.write(f"Error: {res.get('error', 'Failed to list tools')}\\n")
        return 1
    sys.stdout.write(f"Redroom Tier {res.get('tier', BRIDGE_TIER)} CLI Forensic Tools ({len(res.get('tools', []))} available):\\n\\n")
    for t in res.get("tools", []):
        params_sig = ", ".join(
            f"{p['name']}: {p['type']}" + (f" = {repr(p['default'])}" if not p["required"] else "")
            for p in t.get("parameters", [])
        )
        sys.stdout.write(f"- {t['name']}({params_sig})\\n")
        if t.get("summary"):
            sys.stdout.write(f"    {t['summary']}\\n")
    return 0


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if not argv or argv[0] in ("-h", "--help", "--list", "list"):
        return _print_tool_catalog()

    tool_name = argv[0].strip()
    rest = argv[1:]
    kwargs: dict = {}
    positional: list = []

    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok in ("--json-args", "--call-json") and (i + 1) < len(rest):
            raw_j = rest[i + 1]
            parsed = json.loads(raw_j)
            if isinstance(parsed, dict):
                kwargs.update(parsed)
            elif isinstance(parsed, list):
                positional.extend(parsed)
            i += 2
            continue
        if tok.startswith(("--json-args=", "--call-json=")):
            raw_j = tok.split("=", 1)[1]
            parsed = json.loads(raw_j)
            if isinstance(parsed, dict):
                kwargs.update(parsed)
            elif isinstance(parsed, list):
                positional.extend(parsed)
            i += 1
            continue
        if tok == "--args-file" and (i + 1) < len(rest):
            raw_j = pathlib.Path(rest[i + 1]).read_text(encoding="utf-8")
            parsed = json.loads(raw_j)
            if isinstance(parsed, dict):
                kwargs.update(parsed)
            elif isinstance(parsed, list):
                positional.extend(parsed)
            i += 2
            continue
        if tok.startswith("--") and len(tok) > 2:
            if "=" in tok:
                k, v = tok[2:].split("=", 1)
                kwargs[k.replace("-", "_")] = v
                i += 1
            elif (i + 1) < len(rest) and not rest[i + 1].startswith("--"):
                kwargs[tok[2:].replace("-", "_")] = rest[i + 1]
                i += 2
            else:
                kwargs[tok[2:].replace("-", "_")] = True
                i += 1
            continue
        if "=" in tok and not tok.startswith(("-", "{", "[", "@", "/", "\\\\")):
            lhs, rhs = tok.split("=", 1)
            if lhs.replace("_", "").isalnum() and not (len(lhs) == 1 and rhs.startswith(("\\\\", "/"))):
                kwargs[lhs] = rhs
                i += 1
                continue
        positional.append(tok)
        i += 1

    res = _http_request("POST", "/call", {
        "tool": tool_name,
        "kwargs": kwargs,
        "positional": positional,
    })
    if not res.get("ok"):
        sys.stderr.write(f"Tool Error ({tool_name}): {res.get('error', 'Unknown error')}\\n")
        return 1
    out_text = str(res.get("result") or "")
    sys.stdout.write(out_text)
    if not out_text.endswith("\\n"):
        sys.stdout.write("\\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


class ForensicLoopbackBridge:
    """Ephemeral token-authenticated 127.0.0.1 HTTP IPC server exposing Redroom forensic tools to `agy.EXE`."""

    def __init__(
        self,
        tools: List[Callable[..., str]],
        *,
        tier: int = 4,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.tier = int(tier)
        self.log_callback = log_callback
        self.token = secrets.token_hex(32)
        self.tool_map: Dict[str, Callable[..., str]] = {}
        self.tool_sigs: Dict[str, inspect.Signature] = {}
        self.tool_schemas: List[Dict[str, Any]] = []
        self.call_count: int = 0
        self.used_tools: Set[str] = set()
        self.last_activity_monotonic: float = time.monotonic()
        self._lock = threading.Lock()
        self._closed = False

        for fn in tools:
            name = getattr(fn, "__name__", "").strip()
            if not name:
                continue
            self.tool_map[name] = fn
            sig = inspect.signature(fn)
            self.tool_sigs[name] = sig
            doc = inspect.getdoc(fn) or ""
            first_line = doc.splitlines()[0].strip() if doc else ""
            params_meta: List[Dict[str, Any]] = []
            for p_name, param in sig.parameters.items():
                if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                    continue
                ann = param.annotation
                t_name = "str"
                if ann in (int, "int") or (param.default is not inspect.Parameter.empty and isinstance(param.default, int) and not isinstance(param.default, bool)):
                    t_name = "int"
                elif ann in (float, "float") or (param.default is not inspect.Parameter.empty and isinstance(param.default, float)):
                    t_name = "float"
                elif ann in (bool, "bool") or (param.default is not inspect.Parameter.empty and isinstance(param.default, bool)):
                    t_name = "bool"
                req = param.default is inspect.Parameter.empty
                params_meta.append({
                    "name": p_name,
                    "type": t_name,
                    "required": req,
                    "default": None if req else param.default,
                })
            self.tool_schemas.append({
                "name": name,
                "summary": first_line,
                "doc": doc[:1200],
                "parameters": params_meta,
            })

        bridge_ref = self

        class _BridgeHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _check_auth(self) -> bool:
                supplied = str(self.headers.get("X-Redroom-Forensic-Token") or "")
                if not supplied or not hmac.compare_digest(supplied, bridge_ref.token):
                    self._send_json(403, {"ok": False, "error": "Invalid or missing X-Redroom-Forensic-Token."})
                    return False
                return True

            def do_GET(self) -> None:  # noqa: N802
                if not self._check_auth():
                    return
                bridge_ref.touch_activity()
                if self.path.rstrip("/") == "/tools":
                    self._send_json(200, {
                        "ok": True,
                        "tier": bridge_ref.tier,
                        "tools": bridge_ref.tool_schemas,
                    })
                    return
                self._send_json(404, {"ok": False, "error": f"Unknown endpoint {self.path}"})

            def do_POST(self) -> None:  # noqa: N802
                if not self._check_auth():
                    return
                bridge_ref.touch_activity()
                if self.path.rstrip("/") != "/call":
                    self._send_json(404, {"ok": False, "error": f"Unknown endpoint {self.path}"})
                    return
                try:
                    c_len = int(self.headers.get("Content-Length") or "0")
                    raw_body = self.rfile.read(max(0, c_len)).decode("utf-8", errors="replace")
                    payload = json.loads(raw_body) if raw_body.strip() else {}
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": f"Invalid JSON request body: {exc}"})
                    return
                result_obj = bridge_ref.dispatch_call(
                    tool_name=str(payload.get("tool") or "").strip(),
                    raw_kwargs=payload.get("kwargs") if isinstance(payload.get("kwargs"), dict) else {},
                    raw_positional=payload.get("positional") if isinstance(payload.get("positional"), list) else [],
                )
                self._send_json(200, result_obj)

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BridgeHandler)
        self._server.daemon_threads = True
        self.host = "127.0.0.1"
        self.port = int(self._server.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.1},
            daemon=True,
            name=f"rr-forensic-ipc-{self.port}",
        )
        self._thread.start()

    def touch_activity(self) -> None:
        with self._lock:
            self.last_activity_monotonic = time.monotonic()

    def get_last_activity_monotonic(self) -> float:
        with self._lock:
            return self.last_activity_monotonic

    @staticmethod
    def _coerce_param_value(val: Any, param: inspect.Parameter) -> Any:
        if val is None:
            return None
        ann = param.annotation
        default = param.default
        is_bool = (ann in (bool, "bool")) or (default is not inspect.Parameter.empty and isinstance(default, bool))
        is_int = (not is_bool) and ((ann in (int, "int")) or (default is not inspect.Parameter.empty and isinstance(default, int)))
        is_float = (ann in (float, "float")) or (default is not inspect.Parameter.empty and isinstance(default, float))
        is_str = (ann in (str, "str")) or (default is not inspect.Parameter.empty and isinstance(default, str))

        if is_bool:
            if isinstance(val, bool):
                return val
            s = str(val).strip().lower()
            if s in ("1", "true", "yes", "on"):
                return True
            if s in ("0", "false", "no", "off", ""):
                return False
            return bool(val)
        if is_int:
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return int(val)
            return int(float(str(val).strip()))
        if is_float:
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
            return float(str(val).strip())
        if is_str and isinstance(val, (list, dict)):
            return json.dumps(val)
        return val

    def dispatch_call(
        self,
        tool_name: str,
        raw_kwargs: Dict[str, Any],
        raw_positional: List[Any],
    ) -> Dict[str, Any]:
        self.touch_activity()
        fn = self.tool_map.get(tool_name)
        if fn is None:
            avail = ", ".join(sorted(self.tool_map.keys()))
            tier_note = (
                "Tier 3 exposes read-only investigative tools only (escalate to Tier 4 for write/script/media-binary sandbox tools)."
                if self.tier <= 3
                else "Check tool spelling via `--list`."
            )
            msg = f"Tool '{tool_name}' is not available in Tier {self.tier}. {tier_note} Available tools: {avail}"
            if self.log_callback and callable(self.log_callback):
                self.log_callback(f"  ⚠️ [AI Tool (CLI)] Blocked unavailable tool '{tool_name}' in Tier {self.tier}.")
            return {"ok": False, "error": msg}

        sig = self.tool_sigs[tool_name]
        ordered_params = [
            (p_name, p_obj)
            for p_name, p_obj in sig.parameters.items()
            if p_obj.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        ]
        param_lookup = {p_name.lower(): (p_name, p_obj) for p_name, p_obj in ordered_params}

        bound_kwargs: Dict[str, Any] = {}
        try:
            for idx_p, pos_val in enumerate(raw_positional):
                if idx_p < len(ordered_params):
                    p_name, p_obj = ordered_params[idx_p]
                    bound_kwargs[p_name] = self._coerce_param_value(pos_val, p_obj)

            param_aliases = {
                "code": "script_path_or_code",
                "script": "script_path_or_code",
                "rel_path": "path",
                "file_path": "path",
                "filepath": "path",
                "args": "args_json",
                "start_sec": "start_seconds",
                "start_seconds": "start_sec",
                "duration_sec": "duration_seconds",
                "timestamps": "timestamps_csv",
            }
            for k_raw, v_raw in (raw_kwargs or {}).items():
                k_norm = str(k_raw).strip().replace("-", "_").lower()
                if k_norm not in param_lookup and k_norm in param_aliases and param_aliases[k_norm] in param_lookup:
                    k_norm = param_aliases[k_norm]
                if k_norm in param_lookup:
                    real_name, p_obj = param_lookup[k_norm]
                    bound_kwargs[real_name] = self._coerce_param_value(v_raw, p_obj)
                else:
                    return {
                        "ok": False,
                        "error": (
                            f"Unknown parameter '{k_raw}' for {tool_name}. "
                            f"Valid parameters: {[n for n, _ in ordered_params]}"
                        ),
                    }

            arg_preview = ", ".join(f"{k}={repr(v)[:60]}" for k, v in bound_kwargs.items())[:160]
            if self.log_callback and callable(self.log_callback):
                self.log_callback(f"  🔧 [AI Tool (CLI)] Calling {tool_name}({arg_preview})...")

            out = fn(**bound_kwargs)
            with self._lock:
                self.call_count += 1
                self.used_tools.add(tool_name)
                self.last_activity_monotonic = time.monotonic()
            return {"ok": True, "tool": tool_name, "result": "" if out is None else str(out)}
        except Exception as exc:
            self.touch_activity()
            if self.log_callback and callable(self.log_callback):
                self.log_callback(f"  ⚠️ [AI Tool (CLI)] {tool_name} error: {exc}")
            return {"ok": False, "error": str(exc)}

    def render_runner_script(self) -> str:
        code = _CLI_TOOL_RUNNER_TEMPLATE
        code = code.replace("__BRIDGE_URL_LITERAL__", repr(self.url))
        code = code.replace("__BRIDGE_TOKEN_LITERAL__", repr(self.token))
        code = code.replace("__BRIDGE_TIER_LITERAL__", repr(self.tier))
        return code

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._server.shutdown()
        except Exception:
            pass
        try:
            self._server.server_close()
        except Exception:
            pass


class ForensicSandboxSession:
    """Manages an isolated Tier 4 forensic sandbox directory and pathed media tool execution."""

    def __init__(
        self,
        config: RedroomConfig,
        *,
        target_mkv: Optional[Path] = None,
        sibling_mkvs: Optional[List[Path]] = None,
        srt_files: Optional[List[Path]] = None,
        folder_items: Optional[List[Dict[str, Any]]] = None,
        brief_snapshot: Optional[Dict[str, Any]] = None,
        vision_callback: Optional[Callable[[Path, str], str]] = None,
        log_callback: Optional[Callable[[str], None]] = None,
        retain_on_exit: bool = False,
        sandbox_mode: str = "tier4_full",
    ) -> None:
        self.config = config
        self.target_mkv = Path(target_mkv) if target_mkv else None
        self.sibling_mkvs = [Path(p) for p in (sibling_mkvs or []) if p]
        self.srt_files = [Path(p) for p in (srt_files or []) if p]
        self.folder_items = list(folder_items or [])
        self.brief_snapshot = dict(brief_snapshot or {})
        self.vision_callback = vision_callback
        self.log_callback = log_callback
        self.retain_on_exit = bool(retain_on_exit)
        self.sandbox_mode = str(sandbox_mode or "tier4_full").strip().lower()
        self._cli_bridge: Optional[ForensicLoopbackBridge] = None

        uid = uuid.uuid4().hex[:8]
        tid = threading.get_ident() % 100000
        ts_ms = int(time.time() * 1000) % 1000000
        base_scratch = Path(self.config.scratch_dir)
        self.sandbox_root: Path = (
            base_scratch / f"ai_forensic_sandbox_p{os.getpid()}_t{tid}_{ts_ms}_{uid}"
        )
        self.work_dir: Path = self.sandbox_root / "work"
        self.scripts_dir: Path = self.sandbox_root / "scripts"
        self.out_dir: Path = self.sandbox_root / "out"
        self.context_dir: Path = self.sandbox_root / "context"
        self.context_srts_dir: Path = self.context_dir / "srts"
        self.agy_appdata_dir: Path = self.sandbox_root / ".agy_appdata"
        self.agy_sessions_dir: Path = self.sandbox_root / ".agy_sessions"
        self._internal_dir: Path = self.sandbox_root / ".internal"
        self._runner_script: Path = self._internal_dir / "_sandbox_runner.py"

        self._initialized: bool = False
        self._inline_script_seq: int = 0
        self._allowed_readonly_nc: Set[str] = set()
        self._allowed_readonly_paths: Dict[str, Path] = {}
        self._sibling_alias_map: Dict[str, Path] = {}
        self._primary_readonly_mkv: Optional[Path] = None

    def _log(self, msg: str) -> None:
        if self.log_callback and callable(self.log_callback):
            self.log_callback(msg)
        else:
            self.config.log_to_file(msg, level="INFO")

    def __enter__(self) -> "ForensicSandboxSession":
        return self.setup()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.cleanup()

    def _register_readonly_file(self, candidate: Optional[Path]) -> None:
        if not candidate:
            return
        try:
            p = Path(candidate)
            if p.exists() and p.is_file():
                rp = p.resolve()
                nc = os.path.normcase(str(rp))
                self._allowed_readonly_nc.add(nc)
                self._allowed_readonly_paths[nc] = rp
                if rp.suffix.lower() == ".mkv":
                    self._sibling_alias_map[rp.name.lower()] = rp
                    if self._primary_readonly_mkv is None:
                        self._primary_readonly_mkv = rp
        except OSError:
            pass

    def setup(self) -> "ForensicSandboxSession":
        """Creates and seeds the isolated forensic sandbox BEFORE the Tier 4 model launches."""
        if self._initialized and self.sandbox_root.exists():
            return self

        for d in (
            self.sandbox_root,
            self.work_dir,
            self.scripts_dir,
            self.out_dir,
            self.context_dir,
            self.context_srts_dir,
            self.agy_appdata_dir,
            self.agy_sessions_dir,
            self._internal_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

        self.sandbox_root = self.sandbox_root.resolve()
        self.work_dir = self.work_dir.resolve()
        self.scripts_dir = self.scripts_dir.resolve()
        self.out_dir = self.out_dir.resolve()
        self.context_dir = self.context_dir.resolve()
        self.context_srts_dir = self.context_srts_dir.resolve()
        self.agy_appdata_dir = self.agy_appdata_dir.resolve()
        self.agy_sessions_dir = self.agy_sessions_dir.resolve()
        self._internal_dir = self._internal_dir.resolve()
        self._runner_script = self._internal_dir / "_sandbox_runner.py"

        register_active_scratch(self.sandbox_root)
        self._runner_script.write_text(_PYTHON_SANDBOX_BOOTSTRAP_CODE, encoding="utf-8")

        # Register read-only media files for input-only tool access
        if self.target_mkv:
            self._register_readonly_file(self.target_mkv)
            if self._primary_readonly_mkv is None and self.target_mkv.exists():
                self._primary_readonly_mkv = self.target_mkv.resolve()
        for sib in self.sibling_mkvs:
            self._register_readonly_file(sib)
        for srt in self.srt_files:
            self._register_readonly_file(srt)
        for fi in self.folder_items:
            for k in ("staged_mkv", "source_path"):
                v = fi.get(k)
                if v:
                    self._register_readonly_file(Path(str(v)))
            sd = fi.get("staged_dir")
            if sd and Path(str(sd)).exists():
                try:
                    for sub_f in sorted(Path(str(sd)).glob("*.srt"))[:8]:
                        self._register_readonly_file(sub_f)
                except OSError:
                    pass

        # Copy available .srt sidecars into context/srts/ so sandbox scripts can parse/slice locally
        copied_srts: List[str] = []
        seen_srt_nc: Set[str] = set()
        all_srts_to_seed = list(self.srt_files)
        for nc_k, rp_val in list(self._allowed_readonly_paths.items()):
            if rp_val.suffix.lower() == ".srt" and nc_k not in seen_srt_nc:
                all_srts_to_seed.append(rp_val)
        for idx_s, srt_p in enumerate(all_srts_to_seed[:32]):
            try:
                if not srt_p.exists() or not srt_p.is_file():
                    continue
                nc_s = os.path.normcase(str(srt_p.resolve()))
                if nc_s in seen_srt_nc:
                    continue
                seen_srt_nc.add(nc_s)
                dest_name = srt_p.name
                dest_p = self.context_srts_dir / dest_name
                if dest_p.exists():
                    dest_p = self.context_srts_dir / f"{idx_s:02d}_{dest_name}"
                shutil.copyfile(srt_p, dest_p)
                copied_srts.append(str(dest_p.relative_to(self.sandbox_root)).replace("\\", "/"))
            except OSError:
                continue

        # Write TOOL_REGISTRY.json, FOLDER_MANIFEST.json, BRIEF_SNAPSHOT.json, and README_SANDBOX.md
        registry_rows = self.config.get_forensic_tool_registry()
        (self.context_dir / "TOOL_REGISTRY.json").write_text(
            json.dumps({"tools": registry_rows}, indent=2),
            encoding="utf-8",
        )

        sibling_manifest = []
        for base_low, rp_mkv in sorted(self._sibling_alias_map.items()):
            try:
                sz_mb = round(rp_mkv.stat().st_size / (1024 * 1024), 2)
            except OSError:
                sz_mb = 0.0
            sibling_manifest.append({
                "filename": rp_mkv.name,
                "alias": f"@SIBLING:{rp_mkv.name}",
                "readonly_path": str(rp_mkv),
                "size_mb": sz_mb,
            })

        folder_manifest = {
            "sandbox_root": str(self.sandbox_root),
            "work_dir": str(self.work_dir),
            "scripts_dir": str(self.scripts_dir),
            "out_dir": str(self.out_dir),
            "context_dir": str(self.context_dir),
            "target_mkv_alias": "@TARGET_MKV",
            "target_mkv_readonly_path": str(self._primary_readonly_mkv) if self._primary_readonly_mkv else "",
            "sibling_mkvs": sibling_manifest,
            "seeded_sandbox_srts": copied_srts,
        }
        (self.context_dir / "FOLDER_MANIFEST.json").write_text(
            json.dumps(folder_manifest, indent=2),
            encoding="utf-8",
        )
        if self.brief_snapshot:
            (self.context_dir / "BRIEF_SNAPSHOT.json").write_text(
                json.dumps(self.brief_snapshot, indent=2),
                encoding="utf-8",
            )

        ready_tool_ids = [r["id"] for r in registry_rows if r.get("ok")]
        is_t3_ro = self.sandbox_mode == "tier3_readonly"
        tier_heading = (
            "# Redroom Tier 3 Read-Only Investigative Workspace\n\n"
            if is_t3_ro
            else "# Redroom Tier 4 Isolated Forensic Sandbox\n\n"
        )
        rules_block = (
            "## Rules & Capabilities (Tier 3 Read-Only Research)\n"
            "1. Inspect full untruncated JSON context files inside `@CONTEXT` (`CONTAINER_CHAPTERS.json`, `DISC_FOLDER_TOPOLOGY.json`, `BRIEF_SNAPSHOT.json`, `srts/`).\n"
            "2. Execute live read-only investigative tools (audio window ASR, frame/contact-sheet vision OCR, embedded subtitle OCR, MakeMKV tags, TMDB/DVD ordering) via `run_forensic_tool.py`.\n"
            "3. Do NOT modify or delete host media files.\n"
            if is_t3_ro
            else "## Rules & Capabilities (Tier 4 Uncapped Forensic Sandbox)\n"
            "1. You have **full create, read, edit/modify, delete, and Python script execution freedom** inside `@SANDBOX`.\n"
            "2. All writes, edits, and deletions outside `@SANDBOX` are hard-blocked (`PermissionError`).\n"
            "3. Invoke forensic & pathed external media tools via `run_forensic_tool.py` (or `run_registered_media_tool(tool_name, args_json)`) using `@TARGET_MKV` "
            "(or `@SIBLING:<filename.mkv>`) as read-only inputs and relative paths (landing in `@WORK`) or `@OUT/...` for outputs.\n"
        )
        readme_text = (
            tier_heading
            + f"- **Sandbox Root (`@SANDBOX`)**: `{self.sandbox_root}`\n"
            + f"- **Default Working Dir (`@WORK`)**: `{self.work_dir}`\n"
            + f"- **Scripts Dir (`@SCRIPTS`)**: `{self.scripts_dir}`\n"
            + f"- **Outputs Dir (`@OUT`)**: `{self.out_dir}`\n"
            + f"- **Seeded Context (`@CONTEXT`)**: `{self.context_dir}` (`TOOL_REGISTRY.json`, `FOLDER_MANIFEST.json`, `srts/`)\n"
            + f"- **Primary Read-Only Target MKV (`@TARGET_MKV`)**: `{self._primary_readonly_mkv or 'See FOLDER_MANIFEST.json'}`\n"
            + f"- **Ready Pathed Media Tools**: `{', '.join(ready_tool_ids)}`\n\n"
            + rules_block
        )
        (self.sandbox_root / "README_SANDBOX.md").write_text(readme_text, encoding="utf-8")

        self._initialized = True
        mode_tag = "Tier 3 Workspace" if is_t3_ro else "Tier 4 Sandbox"
        self._log(
            f"  [{mode_tag}] Initialized isolated forensic workspace at {self.sandbox_root.name} "
            f"({len(ready_tool_ids)} pathed tools ready, {len(copied_srts)} SRT(s) seeded)."
        )
        return self

    def write_context_file(self, filename: str, content: str) -> Path:
        """Writes an untruncated UTF-8 context artifact (e.g. `CONTAINER_CHAPTERS.json`) into `context/`."""
        if not self._initialized:
            self.setup()
        safe_name = os.path.basename(str(filename or "context.json").strip()) or "context.json"
        dest = self.context_dir / safe_name
        dest.write_text(str(content or ""), encoding="utf-8")
        return dest

    def attach_cli_tool_bridge(
        self,
        tools: List[Callable[..., str]],
        *,
        tier: int = 4,
    ) -> ForensicLoopbackBridge:
        """Starts the 127.0.0.1 loopback IPC tool server and seeds `run_forensic_tool.py` in `context/` and `work/`."""
        if not self._initialized:
            self.setup()
        if self._cli_bridge is not None:
            self._cli_bridge.close()

        bridge = ForensicLoopbackBridge(
            tools=tools,
            tier=tier,
            log_callback=self._log,
        )
        self._cli_bridge = bridge
        runner_code = bridge.render_runner_script()
        ctx_runner = self.context_dir / "run_forensic_tool.py"
        work_runner = self.work_dir / "run_forensic_tool.py"
        ctx_runner.write_text(runner_code, encoding="utf-8")
        work_runner.write_text(runner_code, encoding="utf-8")

        py_exe = self.config.resolve_forensic_tool_binary("python") or Path(sys.executable)
        (self.context_dir / "AVAILABLE_CLI_TOOLS.json").write_text(
            json.dumps({
                "tier": tier,
                "python_executable": str(py_exe),
                "runner_script_context": str(ctx_runner),
                "runner_script_work": str(work_runner),
                "tools": bridge.tool_schemas,
            }, indent=2),
            encoding="utf-8",
        )
        with open(self.sandbox_root / "README_SANDBOX.md", "a", encoding="utf-8") as rf:
            rf.write(
                "\n## Live CLI Forensic Tool Runner (`run_forensic_tool.py`)\n"
                f"- **List available Tier {tier} tools**: `\"{py_exe}\" \"{ctx_runner}\" --list`\n"
                f"- **Invoke any tool**: `\"{py_exe}\" \"{ctx_runner}\" <tool_name> --<param> <value>` "
                f"(or `--json-args '{{\"param\": \"value\"}}'`)\n"
            )
        return bridge

    def cleanup(self) -> None:
        """Stops any active loopback IPC tool server and tears down the ephemeral forensic sandbox directory cleanly."""
        if self._cli_bridge is not None:
            try:
                self._cli_bridge.close()
            except Exception:
                pass
            self._cli_bridge = None
        unregister_active_scratch(self.sandbox_root)
        if not self.retain_on_exit and self.sandbox_root.exists():
            shutil.rmtree(self.sandbox_root, ignore_errors=True)
        self._initialized = False

    def _has_symlink_or_reparse(self, candidate: Path) -> bool:
        """Checks `candidate` and all ancestors up to `sandbox_root` for symlinks or Win32 junctions."""
        root_nc = os.path.normcase(str(self.sandbox_root))
        cur = candidate
        while True:
            try:
                if cur.exists() or cur.is_symlink():
                    if cur.is_symlink():
                        return True
                    st = os.lstat(cur)
                    if getattr(st, "st_file_attributes", 0) & _WIN32_REPARSE_ATTR:
                        return True
            except OSError:
                pass
            if os.path.normcase(str(cur)) == root_nc or cur.parent == cur:
                break
            cur = cur.parent
        return False

    def _expand_sandbox_alias(self, raw_text: str) -> str:
        s = str(raw_text or "")
        for alias, target_dir in (
            ("@WORK", self.work_dir),
            ("@OUT", self.out_dir),
            ("@SCRIPTS", self.scripts_dir),
            ("@CONTEXT", self.context_dir),
            ("@SANDBOX", self.sandbox_root),
        ):
            if s == alias:
                return str(target_dir)
            if s.startswith(alias + "/") or s.startswith(alias + "\\"):
                return str(target_dir / s[len(alias) + 1 :])
        return s

    def resolve_sandbox_path(
        self,
        raw_path: str,
        *,
        allow_root: bool = False,
        forbid_internal: bool = True,
        base_dir: Optional[Path] = None,
    ) -> Path:
        """Resolves `raw_path` and fails closed with `PermissionError` if it escapes `sandbox_root`."""
        if not self._initialized:
            self.setup()

        if raw_path is None:
            raise PermissionError("Sandbox path cannot be None.")
        raw_s = str(raw_path).strip()
        if "\x00" in raw_s:
            raise PermissionError("Null bytes are forbidden in sandbox paths.")
        if not raw_s:
            if allow_root:
                return self.sandbox_root
            raise PermissionError("Empty path is not allowed for this sandbox operation.")

        expanded = self._expand_sandbox_alias(raw_s)
        anchor = Path(base_dir).resolve() if base_dir else self.sandbox_root
        p_in = Path(expanded)

        # On Windows, "/foo" or "\foo" has root="\" without drive letter; treat any rooted or absolute path directly
        if p_in.is_absolute() or expanded.startswith(("/", "\\")):
            candidate = p_in
        else:
            candidate = anchor / p_in

        resolved = candidate.resolve()
        root_nc = os.path.normcase(str(self.sandbox_root))
        res_nc = os.path.normcase(str(resolved))

        if res_nc == root_nc:
            if not allow_root:
                raise PermissionError("Operation cannot target the sandbox root directory itself.")
        elif not res_nc.startswith(root_nc + os.sep):
            raise PermissionError(
                f"Sandbox containment violation: path '{raw_path}' resolves outside sandbox ({resolved})."
            )

        internal_nc = os.path.normcase(str(self._internal_dir))
        if forbid_internal and (res_nc == internal_nc or res_nc.startswith(internal_nc + os.sep)):
            raise PermissionError("Access to internal sandbox enforcement files is forbidden.")

        if self._has_symlink_or_reparse(candidate) or self._has_symlink_or_reparse(resolved):
            raise PermissionError(f"Symlinks and NTFS reparse points are forbidden inside the sandbox: '{raw_path}'.")

        return resolved

    def is_allowed_readonly_input(self, raw_path: str) -> Optional[Path]:
        """Returns the resolved read-only media `Path` if `raw_path` matches a registered target/sibling MKV or SRT."""
        s = str(raw_path or "").strip().strip('"')
        if not s:
            return None
        if s.upper() == "@TARGET_MKV":
            return self._primary_readonly_mkv
        if s.upper().startswith("@SIBLING:"):
            sib_name = os.path.basename(s.split(":", 1)[1].strip()).lower()
            return self._sibling_alias_map.get(sib_name)
        try:
            p = Path(s)
            if p.is_absolute() and p.exists() and p.is_file():
                rp = p.resolve()
                nc = os.path.normcase(str(rp))
                if nc in self._allowed_readonly_nc:
                    return self._allowed_readonly_paths[nc]
        except OSError:
            return None
        return None

    def _expand_media_arg_token(self, token: str) -> str:
        """Expands `@TARGET_MKV`, `@SIBLING:<name>`, and `@WORK`/`@OUT`/`@SANDBOX` placeholders inside CLI tokens."""
        tok = str(token or "")
        if tok.upper() == "@TARGET_MKV":
            if self._primary_readonly_mkv is None:
                raise ValueError("@TARGET_MKV requested, but no primary target MKV is registered in this session.")
            return str(self._primary_readonly_mkv)
        if tok.upper().startswith("@SIBLING:"):
            sib_name = os.path.basename(tok.split(":", 1)[1].strip()).lower()
            sib_p = self._sibling_alias_map.get(sib_name)
            if sib_p is None:
                avail = ", ".join(sorted(self._sibling_alias_map.keys())) or "none"
                raise ValueError(f"Unknown @SIBLING '{sib_name}'. Available sibling MKVs: {avail}")
            return str(sib_p)

        # Handle prefixed tokens like `/outputfolder:@WORK/subs` or `2:@OUT/track2.sup`
        m_mkv = _MKVEXTRACT_COLON_SPEC_RE.match(tok)
        if m_mkv:
            tid_num, rhs = m_mkv.group(1), m_mkv.group(2)
            return f"{tid_num}:{self._expand_sandbox_alias(rhs)}"
        if ":" in tok and tok.startswith("/"):
            k_part, v_part = tok.split(":", 1)
            return f"{k_part}:{self._expand_sandbox_alias(v_part)}"
        if "=" in tok and tok.startswith("-"):
            k_part, v_part = tok.split("=", 1)
            return f"{k_part}={self._expand_sandbox_alias(v_part)}"
        return self._expand_sandbox_alias(tok)

    @staticmethod
    def _parse_args_input(args_json: Any) -> List[str]:
        """Parses a JSON array of CLI arguments (or list/string fallback) into a clean `List[str]` (`shell=False`)."""
        if args_json is None:
            return []
        if isinstance(args_json, (list, tuple)):
            return [str(x) for x in args_json]
        raw = str(args_json).strip()
        if not raw:
            return []
        if raw.startswith("["):
            parsed = json.loads(raw)
            if not isinstance(parsed, list):
                raise ValueError("args_json must decode to a JSON array of strings.")
            return [str(x) for x in parsed]
        return shlex.split(raw, posix=(os.name != "nt"))

    def _token_looks_like_external_path(self, tok: str) -> bool:
        """Detects rooted, drive-qualified, UNC, or `..`-traversing path tokens."""
        if not tok:
            return False
        if tok.startswith(("/", "\\")) and not re.match(r"^/[A-Za-z][A-Za-z0-9_-]*(?::|$)", tok):
            # POSIX-style `/path` or UNC `\\server\share` (excluding Windows `/convert` or `/outputfolder:...` switches)
            return True
        if re.match(r"^[A-Za-z]:[\\/]", tok):
            return True
        if _DRIVE_OR_ROOT_IN_TOKEN_RE.search(tok):
            return True
        parts = re.split(r"[\\/]", tok)
        if ".." in parts:
            return True
        return False

    def _validate_and_sanitize_media_tool_args(self, tool_id: str, raw_args: List[str]) -> List[str]:
        """Validates every CLI argument so read-only media files are input-only and ALL outputs stay inside `sandbox_root`."""
        tid = tool_id.lower()
        expanded = [self._expand_media_arg_token(a) for a in raw_args]

        for idx, tok in enumerate(expanded):
            if "\x00" in tok:
                raise PermissionError("Null byte forbidden in tool arguments.")
            # Block `@response_file` option files outside sandbox_root (used by mkvmerge/mkvextract/ffmpeg)
            if tok.startswith("@") and len(tok) > 1:
                self.resolve_sandbox_path(tok[1:], base_dir=self.work_dir)

        if tid == "ffmpeg":
            # In ffmpeg, ONLY tokens immediately preceded by `-i` may reference allowed_readonly_files outside sandbox_root.
            output_file_options = {
                "-passlogfile", "-vstats_file", "-sdp_file", "-progress", "-dump_attachment:t",
            }
            scalar_opts = {
                "-ss", "-t", "-to", "-itsscale", "-itsoffset", "-map", "-vf", "-af", "-lavfi",
                "-filter_complex", "-filter:v", "-filter:a", "-c", "-codec", "-c:v", "-c:a", "-c:s",
                "-vcodec", "-acodec", "-scodec", "-ac", "-ar", "-ab", "-b:a", "-b:v", "-q:v", "-q:a",
                "-qscale:v", "-frames:v", "-vframes", "-aframes", "-dframes", "-r", "-s", "-f",
                "-pix_fmt", "-loglevel", "-v", "-threads", "-max_muxing_queue_size",
                "-avoid_negative_ts", "-copyts", "-disposition:s:0", "-metadata",
            }
            i = 0
            while i < len(expanded):
                tok = expanded[i]
                prev = expanded[i - 1] if i > 0 else ""
                if prev == "-i":
                    if self.is_allowed_readonly_input(tok) is None:
                        self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                elif prev in output_file_options:
                    self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                elif tok.startswith("-"):
                    if self._token_looks_like_external_path(tok):
                        # e.g. `-passlogfile=D:\...` or filter with external path
                        if "=" in tok:
                            _, rhs = tok.split("=", 1)
                            self.resolve_sandbox_path(rhs, base_dir=self.work_dir)
                        else:
                            raise PermissionError(f"Sandbox blocked external path in ffmpeg option '{tok}'.")
                elif prev in scalar_opts:
                    # Check filter chains (`-vf`, `-af`, `-lavfi`, `-filter_complex`) for embedded external paths
                    if self._token_looks_like_external_path(tok):
                        raise PermissionError(
                            f"Sandbox blocked external path or '..' inside ffmpeg argument '{prev} {tok}'."
                        )
                else:
                    # Positional output target in ffmpeg (allow `-` ONLY for null/pipe muxers, never NUL device bypass tricks outside sandbox)
                    if tok != "-":
                        self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                i += 1
            return expanded

        if tid in ("ffprobe", "mkvinfo", "mediainfo", "chrome_lens_cli"):
            # Read-only inspection tools: block output redirection flags targeting outside sandbox_root
            for i, tok in enumerate(expanded):
                prev = expanded[i - 1] if i > 0 else ""
                low_tok = tok.lower()
                if low_tok.startswith(("--logfile=", "--output-file=", "-r=")):
                    _, rhs = tok.split("=", 1)
                    self.resolve_sandbox_path(rhs, base_dir=self.work_dir)
                elif prev.lower() in ("-r", "--redirect-output", "-o", "--output"):
                    self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                elif not tok.startswith("-"):
                    if self.is_allowed_readonly_input(tok) is None:
                        # If it looks like a path or exists, verify it resolves inside sandbox_root
                        if self._token_looks_like_external_path(tok) or Path(self.work_dir / tok).exists():
                            self.resolve_sandbox_path(tok, base_dir=self.work_dir)
            return expanded

        if tid == "mkvmerge":
            is_identify_only = any(a in ("-J", "-i", "--identify", "-F") for a in expanded)
            has_sandbox_output = False
            for i, tok in enumerate(expanded):
                prev = expanded[i - 1] if i > 0 else ""
                if prev in ("-o", "--output"):
                    self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                    has_sandbox_output = True
                elif tok.startswith("--output="):
                    self.resolve_sandbox_path(tok.split("=", 1)[1], base_dir=self.work_dir)
                    has_sandbox_output = True
                elif not tok.startswith("-"):
                    if prev not in ("-F", "--identification-format", "--split", "--link-to-previous", "--link-to-next"):
                        if self.is_allowed_readonly_input(tok) is None:
                            if self._token_looks_like_external_path(tok):
                                self.resolve_sandbox_path(tok, base_dir=self.work_dir)
            if not is_identify_only and not has_sandbox_output:
                raise PermissionError(
                    "mkvmerge requires either '-J' (read-only JSON identify) or '-o <sandbox_path>' inside the sandbox."
                )
            return expanded

        if tid == "mkvextract":
            # Modes: `mkvextract <source-filename> <mode> [options] <extraction-spec>` OR `mkvextract <mode> <source-filename> ...`
            seen_source_input = False
            for i, tok in enumerate(expanded):
                prev = expanded[i - 1] if i > 0 else ""
                if prev in ("-r", "--redirect-output"):
                    self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                    continue
                m_spec = _MKVEXTRACT_COLON_SPEC_RE.match(tok)
                if m_spec:
                    self.resolve_sandbox_path(m_spec.group(2), base_dir=self.work_dir)
                    continue
                if tok.startswith("-"):
                    if self._token_looks_like_external_path(tok):
                        raise PermissionError(f"Sandbox blocked external path in mkvextract option '{tok}'.")
                    continue
                if tok.lower() in (
                    "tracks", "tags", "attachments", "chapters", "cuesheet", "timestamps_v2", "timecodes_v2", "cues",
                ):
                    continue
                if not seen_source_input and (
                    self.is_allowed_readonly_input(tok) is not None
                    or str(tok).lower().endswith(".mkv")
                ):
                    if self.is_allowed_readonly_input(tok) is None:
                        self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                    seen_source_input = True
                else:
                    # Any subsequent positional file in mkvextract is an output file
                    self.resolve_sandbox_path(tok, base_dir=self.work_dir)
            return expanded

        if tid == "subtitle_edit":
            has_output_folder = False
            sanitized_se: List[str] = []
            for tok in expanded:
                low_t = tok.lower()
                if low_t.startswith("/outputfolder:"):
                    out_dir_raw = tok.split(":", 1)[1]
                    safe_out_dir = self.resolve_sandbox_path(out_dir_raw, allow_root=True, base_dir=self.work_dir)
                    sanitized_se.append(f"/outputfolder:{safe_out_dir}")
                    has_output_folder = True
                elif low_t.startswith("/outputfilename:"):
                    out_fn_raw = tok.split(":", 1)[1]
                    if self._token_looks_like_external_path(out_fn_raw) or "/" in out_fn_raw or "\\" in out_fn_raw:
                        safe_fn = self.resolve_sandbox_path(out_fn_raw, base_dir=self.work_dir)
                        sanitized_se.append(f"/outputfilename:{safe_fn.name}")
                    else:
                        sanitized_se.append(tok)
                elif tok.startswith("/"):
                    if self._token_looks_like_external_path(tok):
                        raise PermissionError(f"Sandbox blocked external path in SubtitleEdit switch '{tok}'.")
                    sanitized_se.append(tok)
                else:
                    # Input subtitle file or format name (e.g. `SubRip`)
                    if self._token_looks_like_external_path(tok) or "." in tok:
                        if self.is_allowed_readonly_input(tok) is None and Path(tok).suffix:
                            self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                    sanitized_se.append(tok)
            # CRITICAL: Always enforce `/outputfolder:<work_dir>` so SubtitleEdit never drops `.srt` next to a read-only input!
            if not has_output_folder:
                sanitized_se.append(f"/outputfolder:{self.work_dir}")
            return sanitized_se

        if tid == "tesseract":
            # `tesseract <imagename> <outputbase> [options...]`
            positional_idx = 0
            for i, tok in enumerate(expanded):
                prev = expanded[i - 1] if i > 0 else ""
                if prev in ("--psm", "--oem", "-l", "-c", "--dpi", "--tessdata-dir", "--user-words", "--user-patterns"):
                    if prev in ("--tessdata-dir", "--user-words", "--user-patterns") and self._token_looks_like_external_path(tok):
                        if prev != "--tessdata-dir":
                            self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                    continue
                if tok.startswith("-"):
                    continue
                positional_idx += 1
                if positional_idx == 1:
                    if self.is_allowed_readonly_input(tok) is None:
                        self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                elif positional_idx == 2:
                    if tok.lower() != "stdout":
                        self.resolve_sandbox_path(tok, base_dir=self.work_dir)
                else:
                    if self._token_looks_like_external_path(tok):
                        self.resolve_sandbox_path(tok, base_dir=self.work_dir)
            return expanded

        # Generic rule for user-added custom pathed forensic tools
        output_flags = {"-o", "--out", "--output", "-out", "--logfile", "--log"}
        for i, tok in enumerate(expanded):
            prev = expanded[i - 1] if i > 0 else ""
            if prev.lower() in output_flags:
                self.resolve_sandbox_path(tok, base_dir=self.work_dir)
            elif "=" in tok and tok.split("=", 1)[0].lower() in output_flags:
                self.resolve_sandbox_path(tok.split("=", 1)[1], base_dir=self.work_dir)
            elif self._token_looks_like_external_path(tok):
                if self.is_allowed_readonly_input(tok) is None:
                    self.resolve_sandbox_path(tok, base_dir=self.work_dir)
        return expanded

    # =========================================================================
    # Model-Callable Sandboxed Workspace & Pathed Media Toolchain Functions
    # =========================================================================

    def sandbox_list_files(self, subdir: str = "") -> str:
        """Lists files and directories inside the Tier 4 forensic sandbox (`@SANDBOX`).

        Args:
            subdir: Optional relative subdirectory inside the sandbox (e.g. 'work', 'context', 'scripts', 'out'); leave empty to list the whole sandbox.
        """
        target = self.resolve_sandbox_path(subdir, allow_root=True)
        if not target.exists():
            return f"Sandbox path '{subdir}' does not exist."
        entries: List[Dict[str, Any]] = []
        hidden_prefixes = (".internal", ".agy_appdata", ".agy_sessions")
        for p in sorted(target.rglob("*")):
            try:
                rel = str(p.relative_to(self.sandbox_root)).replace("\\", "/")
                if any(rel == hp or rel.startswith(hp + "/") for hp in hidden_prefixes):
                    continue
                entries.append({
                    "path": rel,
                    "type": "dir" if p.is_dir() else "file",
                    "size_bytes": p.stat().st_size if p.is_file() else 0,
                })
            except OSError:
                continue
        return json.dumps({
            "sandbox_root": str(self.sandbox_root),
            "listed_dir": str(target.relative_to(self.sandbox_root)).replace("\\", "/") if target != self.sandbox_root else ".",
            "count": len(entries),
            "entries": entries[:300],
        })

    def sandbox_read_file(self, path: str, offset_chars: int = 0, max_chars: int = 16000) -> str:
        """Reads a text, JSON, SRT, XML, CSV, or script file inside the Tier 4 forensic sandbox.

        Args:
            path: Relative path inside the sandbox (e.g. 'context/TOOL_REGISTRY.json', 'work/probe.json', 'scripts/analyze.py').
            offset_chars: Character offset to start reading from (default 0).
            max_chars: Maximum characters to return (clamped 256..40000, default 16000).
        """
        target = self.resolve_sandbox_path(path, allow_root=False)
        if not target.exists() or not target.is_file():
            return f"Sandbox file '{path}' does not exist."
        raw = target.read_text(encoding="utf-8", errors="replace")
        off = max(0, int(offset_chars or 0))
        lim = max(256, min(40000, int(max_chars or 16000)))
        sliced = raw[off : off + lim]
        rel = str(target.relative_to(self.sandbox_root)).replace("\\", "/")
        header = f"[{rel} • chars {off}..{min(len(raw), off + lim)} of {len(raw)}]\n"
        return header + sliced

    def sandbox_write_file(self, path: str, content: str, append: bool = False) -> str:
        """Creates, overwrites, or appends a file inside the Tier 4 forensic sandbox (forbidden outside sandbox).

        Args:
            path: Relative path inside the sandbox (e.g. 'scripts/find_splits.py', 'work/notes.json').
            content: Text content to write.
            append: Set True to append to an existing sandbox file; False (default) creates or overwrites.
        """
        target = self.resolve_sandbox_path(path, allow_root=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-verify parent after creation in case of race
        self.resolve_sandbox_path(str(target), allow_root=False)
        mode = "a" if append else "w"
        with open(target, mode, encoding="utf-8") as f:
            f.write(str(content or ""))
        rel = str(target.relative_to(self.sandbox_root)).replace("\\", "/")
        return json.dumps({
            "ok": True,
            "action": "appended" if append else "written",
            "path": rel,
            "size_bytes": target.stat().st_size,
        })

    def sandbox_edit_file(self, path: str, target_text: str, replacement_text: str) -> str:
        """Modifies an existing text/script file inside the Tier 4 forensic sandbox by replacing `target_text`.

        Args:
            path: Relative path inside the sandbox (e.g. 'scripts/find_splits.py').
            target_text: Exact substring to replace.
            replacement_text: Replacement text.
        """
        target = self.resolve_sandbox_path(path, allow_root=False)
        if not target.exists() or not target.is_file():
            return json.dumps({"ok": False, "error": f"Sandbox file '{path}' does not exist."})
        current = target.read_text(encoding="utf-8", errors="replace")
        needle = str(target_text or "")
        if not needle or needle not in current:
            return json.dumps({"ok": False, "error": "target_text was not found in the specified sandbox file."})
        count = current.count(needle)
        updated = current.replace(needle, str(replacement_text or ""))
        target.write_text(updated, encoding="utf-8")
        rel = str(target.relative_to(self.sandbox_root)).replace("\\", "/")
        return json.dumps({
            "ok": True,
            "path": rel,
            "replacements": count,
            "size_bytes": target.stat().st_size,
        })

    def sandbox_delete_path(self, path: str) -> str:
        """Deletes a file or subdirectory inside the Tier 4 forensic sandbox (never affects files outside sandbox).

        Args:
            path: Relative path to a file or subfolder inside the sandbox (e.g. 'work/temp.wav', 'work/tiles').
        """
        target = self.resolve_sandbox_path(path, allow_root=False)
        # Prevent deleting top-level structural folders directly? Allow deleting inside or recreating if deleted
        rel = str(target.relative_to(self.sandbox_root)).replace("\\", "/")
        if not target.exists():
            return json.dumps({"ok": False, "error": f"Sandbox path '{rel}' does not exist."})
        if target.is_dir():
            shutil.rmtree(target)
            # If model cleared `work`, `scripts`, or `out` directory itself, recreate empty dir so cwd stays valid
            if target in (self.work_dir, self.scripts_dir, self.out_dir):
                target.mkdir(parents=True, exist_ok=True)
            return json.dumps({"ok": True, "deleted_type": "dir", "path": rel})
        target.unlink()
        return json.dumps({"ok": True, "deleted_type": "file", "path": rel})

    def sandbox_inspect_image(self, path: str, prompt: str = "") -> str:
        """Visually reads/OCRs any image (`.jpg`, `.png`, `.webp`, `.bmp`) generated inside the forensic sandbox!

        Ideal after running `run_registered_media_tool('ffmpeg', ...)` to extract custom high-res cropped title cards,
        lower-thirds, credit slates, waveform plots, or custom frame grids into `work/`!

        Args:
            path: Relative path to the image inside the sandbox (e.g. 'work/title_crop.png').
            prompt: Optional specific visual question (e.g. 'Transcribe the episode title and writer credit').
        """
        img_p = self.resolve_sandbox_path(path, allow_root=False)
        if not img_p.exists() or not img_p.is_file():
            # Also check relative to work_dir if model passed bare filename like `crop.png`
            alt_p = self.resolve_sandbox_path(path, allow_root=False, base_dir=self.work_dir)
            if alt_p.exists() and alt_p.is_file():
                img_p = alt_p
            else:
                return f"Sandbox image '{path}' does not exist."

        q = str(prompt or "").strip() or (
            "Transcribe ALL visible on-screen text verbatim (title cards, credits, episode codes, lower-thirds, copyright years) "
            "and describe key visual cues."
        )
        if self.vision_callback and callable(self.vision_callback):
            try:
                v_out = self.vision_callback(img_p, q)
                if v_out:
                    return v_out[:8000]
            except Exception as exc:
                self._log(f"[Warning] Sandbox multimodal image inspection fallback ({exc})")

        # Local pathed OCR fallback (`chrome_lens_cli` -> `tesseract`) with temp dirs strictly inside sandbox_root
        ocr_tmp_dir = self.create_ocr_temp_dir()
        ocr_env = os.environ.copy()
        ocr_env["TMP"] = str(ocr_tmp_dir)
        ocr_env["TEMP"] = str(ocr_tmp_dir)
        ocr_env["TMPDIR"] = str(ocr_tmp_dir)
        try:
            lens_bin = self.config.resolve_forensic_tool_binary("chrome_lens_cli")
            if lens_bin is not None:
                try:
                    res = self.config.run_cmd(
                        [str(lens_bin), str(img_p)],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=30,
                        cwd=str(self.work_dir),
                        env=ocr_env,
                    )
                    if res.returncode == 0 and (res.stdout or "").strip():
                        return f"[chrome_lens_cli OCR • {img_p.name}]\n{(res.stdout or '').strip()[:4000]}"
                except Exception:
                    pass

            tess_bin = self.config.resolve_forensic_tool_binary("tesseract")
            if tess_bin is not None:
                try:
                    out_base = ocr_tmp_dir / f"_tess_ocr_{int(time.time() * 1000) % 100000}"
                    out_txt = Path(f"{out_base}.txt")
                    res_t = self.config.run_cmd(
                        [str(tess_bin), str(img_p), str(out_base)],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=30,
                        cwd=str(self.work_dir),
                        env=ocr_env,
                    )
                    raw_tess = ""
                    if out_txt.exists():
                        raw_tess = out_txt.read_text(encoding="utf-8", errors="replace")
                        out_txt.unlink(missing_ok=True)
                    elif res_t.returncode == 0 and (res_t.stdout or "").strip():
                        raw_tess = res_t.stdout
                    if raw_tess.strip():
                        return f"[tesseract OCR • {img_p.name}]\n{raw_tess.strip()[:4000]}"
                except Exception:
                    pass
        finally:
            shutil.rmtree(ocr_tmp_dir, ignore_errors=True)

        return json.dumps({
            "ok": True,
            "image": str(img_p.relative_to(self.sandbox_root)).replace("\\", "/"),
            "size_bytes": img_p.stat().st_size,
            "note": "Image exists in sandbox (no live vision/OCR output returned).",
        })

    def create_ocr_temp_dir(self) -> Path:
        """Creates a temporary OCR working directory (`rr_ocr_*`) strictly inside `self.sandbox_root`."""
        self.sandbox_root.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="rr_ocr_", dir=str(self.sandbox_root)))

    def sandbox_run_python_script(
        self,
        script_path_or_code: str,
        args_json: str = "[]",
        timeout_seconds: int = 120,
    ) -> str:
        """Executes a Python forensic analysis script strictly confined inside the Tier 4 sandbox!

        You may pass EITHER the relative path to a `.py` file you created in the sandbox (e.g. `'scripts/analyze.py'`)
        OR inline Python source code directly (auto-saved into `scripts/`). Runs with `cwd` set to `work/`,
        `REDROOM_SANDBOX_DIR` and `REDROOM_TARGET_MKV` in environment variables, and a CPython audit hook blocking
        any file writes or deletions outside the sandbox.

        Args:
            script_path_or_code: Relative `.py` path inside sandbox OR raw multi-line Python script code.
            args_json: Optional JSON array of string arguments passed to `sys.argv[1:]` (e.g. `'["--window", "1200"]'`).
            timeout_seconds: Max execution time in seconds (clamped 5..600, default 120).
        """
        if not self._initialized:
            self.setup()

        py_bin = self.config.resolve_forensic_tool_binary("python")
        if py_bin is None:
            return json.dumps({"ok": False, "error": "Python interpreter not available in Forensic Tool Registry."})

        raw_spec = str(script_path_or_code or "").strip()
        if not raw_spec:
            return json.dumps({"ok": False, "error": "script_path_or_code cannot be empty."})

        looks_like_path = (
            "\n" not in raw_spec
            and "\r" not in raw_spec
            and len(raw_spec) <= 260
            and raw_spec.lower().endswith(".py")
        )
        if looks_like_path:
            script_file = self.resolve_sandbox_path(raw_spec, allow_root=False)
            if not script_file.exists() or not script_file.is_file():
                alt_sf = self.resolve_sandbox_path(raw_spec, allow_root=False, base_dir=self.scripts_dir)
                if alt_sf.exists() and alt_sf.is_file():
                    script_file = alt_sf
                else:
                    return json.dumps({"ok": False, "error": f"Sandbox Python script '{raw_spec}' does not exist."})
        else:
            self._inline_script_seq += 1
            script_file = self.scripts_dir / f"forensic_inline_{self._inline_script_seq:03d}.py"
            script_file.write_text(raw_spec, encoding="utf-8")

        raw_args = self._parse_args_input(args_json)
        expanded_args = [self._expand_media_arg_token(a) for a in raw_args]
        timeout_clamped = max(5, min(600, int(timeout_seconds or 120)))

        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUTF8"] = "1"
        env["REDROOM_SANDBOX_DIR"] = str(self.sandbox_root)
        env["REDROOM_SANDBOX_WORK"] = str(self.work_dir)
        env["REDROOM_SANDBOX_OUT"] = str(self.out_dir)
        env["REDROOM_SANDBOX_CONTEXT"] = str(self.context_dir)
        env["REDROOM_TARGET_MKV"] = str(self._primary_readonly_mkv or "")
        env["TMP"] = str(self.work_dir)
        env["TEMP"] = str(self.work_dir)
        env["TMPDIR"] = str(self.work_dir)

        cmd = [
            str(py_bin),
            "-B",
            str(self._runner_script),
            str(self.sandbox_root),
            str(script_file),
            *expanded_args,
        ]
        res = self.config.run_cmd(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_clamped,
            cwd=str(self.work_dir),
            env=env,
        )
        return json.dumps({
            "ok": res.returncode == 0,
            "returncode": res.returncode,
            "script": str(script_file.relative_to(self.sandbox_root)).replace("\\", "/"),
            "stdout": (res.stdout or "")[:12000],
            "stderr": (res.stderr or "")[:4000],
        })

    def run_registered_media_tool(
        self,
        tool_name: str,
        args_json: str = "[]",
        timeout_seconds: int = 180,
    ) -> str:
        """Runs an allowlisted, pathed media/forensic binary (`ffmpeg`, `ffprobe`, `mkvextract`, `mkvmerge`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`) with outputs strictly confined to the sandbox!

        Read-only media inputs: pass `'@TARGET_MKV'` for the current MKV rip, `'@SIBLING:<filename.mkv>'` for any sibling MKV
        in the folder, or any file inside the sandbox.
        Sandbox outputs: working directory is `@WORK` (`work/`), so any relative output filename (e.g. `'clip.wav'`,
        `'crop_title.png'`, `'2:track2.sup'`, `'chapters.xml'`) lands safely inside `work/`!

        Args:
            tool_name: Registered tool ID from `context/TOOL_REGISTRY.json` (e.g. 'ffmpeg', 'ffprobe', 'mkvextract', 'mkvmerge', 'mkvinfo', 'subtitle_edit', 'chrome_lens_cli', 'tesseract', 'mediainfo').
            args_json: JSON array of CLI argument strings (e.g. `'["-ss", "45", "-i", "@TARGET_MKV", "-frames:v", "1", "slate.png"]'`).
            timeout_seconds: Max execution time in seconds (clamped 5..600, default 180).
        """
        if not self._initialized:
            self.setup()

        tid = str(tool_name or "").strip().lower()
        if tid == "google_lens":
            tid = "chrome_lens_cli"

        if tid == "python":
            parsed_py_args = self._parse_args_input(args_json)
            if not parsed_py_args or parsed_py_args[0].startswith("-"):
                return json.dumps({
                    "ok": False,
                    "error": "Use sandbox_run_python_script(script_path_or_code, args_json) to run Python inside the sandbox.",
                })
            return self.sandbox_run_python_script(
                parsed_py_args[0],
                json.dumps(parsed_py_args[1:]),
                timeout_seconds=timeout_seconds,
            )

        exe_path = self.config.resolve_forensic_tool_binary(tid)
        if exe_path is None:
            avail = [
                f"{r['id']} ({'ready' if r['ok'] else 'missing'})"
                for r in self.config.get_forensic_tool_registry()
            ]
            return json.dumps({
                "ok": False,
                "error": (
                    f"Tool '{tool_name}' is not in Redroom's pathed Forensic Tool Registry or is not installed on this host. "
                    f"Registered tools: {', '.join(avail)}"
                ),
            })

        raw_args = self._parse_args_input(args_json)
        validated_args = self._validate_and_sanitize_media_tool_args(tid, raw_args)
        timeout_clamped = max(5, min(600, int(timeout_seconds or 180)))

        before_files: Dict[str, Tuple[int, float]] = {}
        for p in self.work_dir.rglob("*"):
            if p.is_file():
                try:
                    st = p.stat()
                    before_files[str(p.relative_to(self.sandbox_root)).replace("\\", "/")] = (st.st_size, st.st_mtime)
                except OSError:
                    pass

        env = os.environ.copy()
        env["TMP"] = str(self.work_dir)
        env["TEMP"] = str(self.work_dir)

        cmd = [str(exe_path), *validated_args]
        res = self.config.run_cmd(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_clamped,
            cwd=str(self.work_dir),
            env=env,
        )

        produced_files: List[Dict[str, Any]] = []
        for scan_dir in (self.work_dir, self.out_dir):
            for p in sorted(scan_dir.rglob("*")):
                if p.is_file():
                    try:
                        rel = str(p.relative_to(self.sandbox_root)).replace("\\", "/")
                        st = p.stat()
                        prev = before_files.get(rel)
                        if prev is None or prev != (st.st_size, st.st_mtime):
                            produced_files.append({"path": rel, "size_bytes": st.st_size})
                    except OSError:
                        pass

        allowed_rc = (0, 1) if tid in ("mkvmerge", "mkvextract") else (0,)
        return json.dumps({
            "ok": res.returncode in allowed_rc,
            "tool": tid,
            "returncode": res.returncode,
            "stdout": (res.stdout or "")[:12000],
            "stderr": (res.stderr or "")[:5000],
            "sandbox_outputs": produced_files[:60],
        })

    def build_sandbox_tools(self) -> List[Callable[..., str]]:
        """Returns the 8 bound sandbox & pathed-media-tool functions for the Tier 4 Antigravity agent."""
        def sandbox_list_files(subdir: str = "") -> str:
            """Lists files and directories inside your isolated Tier 4 forensic sandbox (`@SANDBOX`).

            Args:
                subdir: Optional relative folder ('work', 'scripts', 'out', 'context'); leave empty for entire sandbox.
            """
            try:
                return self.sandbox_list_files(subdir=subdir)
            except Exception as exc:
                return json.dumps({"ok": False, "error": str(exc)})

        def sandbox_read_file(path: str, offset_chars: int = 0, max_chars: int = 16000) -> str:
            """Reads a text, JSON, SRT, XML, CSV, or script file inside your Tier 4 forensic sandbox.

            Args:
                path: Relative path inside the sandbox (e.g. 'context/TOOL_REGISTRY.json', 'work/chapters.xml').
                offset_chars: Character offset to start reading from (default 0).
                max_chars: Max characters to read (256..40000, default 16000).
            """
            try:
                return self.sandbox_read_file(path=path, offset_chars=offset_chars, max_chars=max_chars)
            except Exception as exc:
                return json.dumps({"ok": False, "error": str(exc)})

        def sandbox_write_file(path: str, content: str, append: bool = False) -> str:
            """Creates, overwrites, or appends a file inside your Tier 4 forensic sandbox (hard-blocked outside sandbox).

            Args:
                path: Relative path inside sandbox (e.g. 'scripts/analyze_cadence.py', 'work/notes.json').
                content: Text content to write.
                append: True to append; False (default) to create or overwrite.
            """
            try:
                return self.sandbox_write_file(path=path, content=content, append=append)
            except Exception as exc:
                return json.dumps({"ok": False, "error": str(exc)})

        def sandbox_edit_file(path: str, target_text: str, replacement_text: str) -> str:
            """Modifies an existing file inside your Tier 4 forensic sandbox by replacing `target_text`.

            Args:
                path: Relative path inside sandbox (e.g. 'scripts/analyze_cadence.py').
                target_text: Exact text to find.
                replacement_text: New text to substitute.
            """
            try:
                return self.sandbox_edit_file(path=path, target_text=target_text, replacement_text=replacement_text)
            except Exception as exc:
                return json.dumps({"ok": False, "error": str(exc)})

        def sandbox_delete_path(path: str) -> str:
            """Deletes a temporary file or subfolder inside your Tier 4 forensic sandbox (never affects host files).

            Args:
                path: Relative path inside sandbox (e.g. 'work/temp.wav', 'work/frames').
            """
            try:
                return self.sandbox_delete_path(path=path)
            except Exception as exc:
                return json.dumps({"ok": False, "error": str(exc)})

        def sandbox_inspect_image(path: str, prompt: str = "") -> str:
            """Visually inspects & OCRs any `.jpg`/`.png`/`.webp` image or crop generated inside the sandbox!

            Args:
                path: Relative path inside sandbox (e.g. 'work/title_crop.png').
                prompt: Optional specific visual question (e.g. 'Read the burned-in episode title and production code').
            """
            try:
                return self.sandbox_inspect_image(path=path, prompt=prompt)
            except Exception as exc:
                return json.dumps({"ok": False, "error": str(exc)})

        def sandbox_run_python_script(
            script_path_or_code: str,
            args_json: str = "[]",
            timeout_seconds: int = 120,
        ) -> str:
            """Runs a custom Python forensic script inside the Tier 4 sandbox (`cwd=work/`, writes confined to sandbox).

            Pass either a sandbox `.py` path (e.g. `'scripts/analyze.py'`) or raw Python code directly!
            Environment variables `REDROOM_SANDBOX_DIR`, `REDROOM_SANDBOX_WORK`, `REDROOM_SANDBOX_CONTEXT`, and
            `REDROOM_TARGET_MKV` are pre-set for convenience.

            Args:
                script_path_or_code: Sandbox `.py` file path OR raw Python source code.
                args_json: Optional JSON array of CLI args for `sys.argv[1:]` (e.g. `'["--track", "1"]'`).
                timeout_seconds: Max runtime in seconds (5..600, default 120).
            """
            try:
                return self.sandbox_run_python_script(
                    script_path_or_code=script_path_or_code,
                    args_json=args_json,
                    timeout_seconds=timeout_seconds,
                )
            except Exception as exc:
                return json.dumps({"ok": False, "error": str(exc)})

        def run_registered_media_tool(
            tool_name: str,
            args_json: str = "[]",
            timeout_seconds: int = 180,
        ) -> str:
            """Executes an allowlisted, pathed media/forensic tool (`ffmpeg`, `ffprobe`, `mkvextract`, `mkvmerge`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`) with outputs strictly confined to the sandbox!

            Use `'@TARGET_MKV'` for the current read-only MKV rip (or `'@SIBLING:<filename.mkv>'` for any sibling MKV),
            and write outputs to relative filenames (placed in `work/`) or `'@OUT/<file>'`.

            Examples:
            - `tool_name='ffmpeg'`, `args_json='["-ss", "42", "-t", "30", "-i", "@TARGET_MKV", "-af", "silencedetect=n=-42dB:d=0.6", "-f", "null", "-"]'`
            - `tool_name='ffmpeg'`, `args_json='["-ss", "68.5", "-i", "@TARGET_MKV", "-vf", "crop=iw*0.8:ih*0.35:iw*0.1:ih*0.3", "-frames:v", "1", "crop_card.png"]'` -> then `sandbox_inspect_image('work/crop_card.png')`
            - `tool_name='mkvextract'`, `args_json='["chapters", "@TARGET_MKV", "chapters.xml"]'` -> then `sandbox_read_file('work/chapters.xml')`
            - `tool_name='mkvmerge'`, `args_json='["-J", "@TARGET_MKV"]'`
            - `tool_name='mkvinfo'`, `args_json='["@TARGET_MKV"]'`

            Args:
                tool_name: Registered tool ID from `context/TOOL_REGISTRY.json`.
                args_json: JSON array of CLI arguments (`shell=False`).
                timeout_seconds: Max runtime in seconds (5..600, default 180).
            """
            try:
                return self.run_registered_media_tool(
                    tool_name=tool_name,
                    args_json=args_json,
                    timeout_seconds=timeout_seconds,
                )
            except Exception as exc:
                return json.dumps({"ok": False, "error": str(exc)})

        return [
            sandbox_list_files,
            sandbox_read_file,
            sandbox_write_file,
            sandbox_edit_file,
            sandbox_delete_path,
            sandbox_inspect_image,
            sandbox_run_python_script,
            run_registered_media_tool,
        ]

    def build_sdk_pre_tool_hook(self, agy_mod: Any) -> Any:
        """Builds a `@hooks.pre_tool_call_decide` guard confining SDK built-in file tools strictly to `sandbox_root`."""
        from google.antigravity.hooks import hooks

        builtin_file_tools = {
            "create_file",
            "edit_file",
            "view_file",
            "list_directory",
            "find_file",
            "search_directory",
        }
        path_arg_keys = (
            "Path", "TargetFile", "DirectoryPath", "SearchDirectory", "SearchPath",
            "path", "file_path", "target_file", "directory", "dir_path",
        )

        @hooks.pre_tool_call_decide
        async def _sandbox_pre_tool_guard(data: Any) -> Any:
            raw_name = getattr(data, "name", "")
            tool_name = str(getattr(raw_name, "value", raw_name) or "").strip()

            if tool_name == "run_command":
                return agy_mod.types.HookResult(
                    allow=False,
                    message=(
                        "Direct shell run_command is disabled by Redroom sandbox security policy. "
                        "Use sandbox_run_python_script or run_registered_media_tool instead."
                    ),
                )

            if tool_name in builtin_file_tools:
                args_dict = dict(getattr(data, "args", {}) or {})
                modified = False
                is_write_builtin = tool_name in ("create_file", "edit_file")

                canon_p = getattr(data, "canonical_path", None)
                if canon_p:
                    try:
                        self.resolve_sandbox_path(
                            str(canon_p),
                            allow_root=(not is_write_builtin),
                            forbid_internal=True,
                        )
                    except PermissionError as exc:
                        return agy_mod.types.HookResult(allow=False, message=str(exc))

                for k in path_arg_keys:
                    if k in args_dict and args_dict[k] is not None:
                        try:
                            safe_p = self.resolve_sandbox_path(
                                str(args_dict[k]),
                                allow_root=(not is_write_builtin),
                                forbid_internal=True,
                            )
                            if is_write_builtin:
                                safe_p.parent.mkdir(parents=True, exist_ok=True)
                            if str(safe_p) != str(args_dict[k]):
                                args_dict[k] = str(safe_p)
                                modified = True
                        except PermissionError as exc:
                            return agy_mod.types.HookResult(allow=False, message=str(exc))

                if modified:
                    return agy_mod.types.HookResult(allow=True, modified_args=args_dict)

            return agy_mod.types.HookResult(allow=True)

        return _sandbox_pre_tool_guard
