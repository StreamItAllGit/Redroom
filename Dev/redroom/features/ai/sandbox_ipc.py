# @module: redroom.features.ai.sandbox_ipc
# @purpose: Ephemeral token-authenticated 127.0.0.1 HTTP IPC bridge for CLI forensic tools.
# @depends-on: hmac, http.server, inspect, json, secrets, threading, time, sandbox_bootstrap
# @exports: ForensicLoopbackBridge
"""Ephemeral 127.0.0.1 HTTP IPC server exposing forensic tools to standalone CLI."""

import hmac
import http.server
import inspect
import json
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any

from redroom.features.ai.sandbox_bootstrap import _CLI_TOOL_RUNNER_TEMPLATE

_PARAM_ALIASES: dict[str, str] = {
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


def _infer_param_type(param: inspect.Parameter) -> str:
    """Infers a schema primitive type name from an annotation or default value."""
    ann = param.annotation
    default = param.default
    if ann in (int, "int") or (
        default is not inspect.Parameter.empty and isinstance(default, int) and not isinstance(default, bool)
    ):
        return "int"
    if ann in (float, "float") or (default is not inspect.Parameter.empty and isinstance(default, float)):
        return "float"
    if ann in (bool, "bool") or (default is not inspect.Parameter.empty and isinstance(default, bool)):
        return "bool"
    return "str"


def _build_tool_catalog(
    tools: list[Callable[..., str]],
) -> tuple[dict[str, Callable[..., str]], dict[str, inspect.Signature], list[dict[str, Any]]]:
    """Extracts callable lookup maps, signatures, and JSON schemas for exposed tools."""
    tool_map: dict[str, Callable[..., str]] = {}
    tool_sigs: dict[str, inspect.Signature] = {}
    tool_schemas: list[dict[str, Any]] = []
    for fn in tools:
        name = getattr(fn, "__name__", "").strip()
        if not name:
            continue
        tool_map[name] = fn
        sig = inspect.signature(fn)
        tool_sigs[name] = sig
        doc = inspect.getdoc(fn) or ""
        first_line = doc.splitlines()[0].strip() if doc else ""
        params_meta: list[dict[str, Any]] = []
        for p_name, param in sig.parameters.items():
            if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue
            req = param.default is inspect.Parameter.empty
            params_meta.append(
                {
                    "name": p_name,
                    "type": _infer_param_type(param),
                    "required": req,
                    "default": None if req else param.default,
                }
            )
        tool_schemas.append(
            {
                "name": name,
                "summary": first_line,
                "doc": doc[:1200],
                "parameters": params_meta,
            }
        )
    return tool_map, tool_sigs, tool_schemas


def _make_bridge_handler(bridge_ref: "ForensicLoopbackBridge") -> type[http.server.BaseHTTPRequestHandler]:
    """Creates an authenticated HTTP handler bound to the given loopback bridge."""

    class _BridgeHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, obj: dict[str, Any]) -> None:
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

        def do_GET(self) -> None:
            if not self._check_auth():
                return
            bridge_ref.touch_activity()
            if self.path.rstrip("/") == "/tools":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "tier": bridge_ref.tier,
                        "tools": bridge_ref.tool_schemas,
                    },
                )
                return
            self._send_json(404, {"ok": False, "error": f"Unknown endpoint {self.path}"})

        def do_POST(self) -> None:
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
            raw_kwargs_val = payload.get("kwargs")
            raw_kwargs: dict[str, Any] = raw_kwargs_val if isinstance(raw_kwargs_val, dict) else {}
            raw_pos_val = payload.get("positional")
            raw_positional: list[Any] = raw_pos_val if isinstance(raw_pos_val, list) else []
            result_obj = bridge_ref.dispatch_call(
                tool_name=str(payload.get("tool") or "").strip(),
                raw_kwargs=raw_kwargs,
                raw_positional=raw_positional,
            )
            self._send_json(200, result_obj)

    return _BridgeHandler


class ForensicLoopbackBridge:
    """Ephemeral token-authenticated 127.0.0.1 HTTP IPC server for `agy.EXE` tools."""

    def __init__(
        self,
        tools: list[Callable[..., str]],
        *,
        tier: int = 4,
        log_callback: Callable[[str], None] | None = None,
    ) -> None:
        self.tier = int(tier)
        self.log_callback = log_callback
        self.token = secrets.token_hex(32)
        self.call_count: int = 0
        self.used_tools: set[str] = set()
        self.last_activity_monotonic: float = time.monotonic()
        self._lock = threading.Lock()
        self._closed = False

        self.tool_map, self.tool_sigs, self.tool_schemas = _build_tool_catalog(tools)
        handler_cls = _make_bridge_handler(self)
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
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
        """Updates the last-activity monotonic timestamp."""
        with self._lock:
            self.last_activity_monotonic = time.monotonic()

    def get_last_activity_monotonic(self) -> float:
        """Returns the last-activity monotonic timestamp."""
        with self._lock:
            return self.last_activity_monotonic

    @staticmethod
    def _coerce_param_value(val: Any, param: inspect.Parameter) -> Any:
        if val is None:
            return None
        ann = param.annotation
        default = param.default
        is_bool = (ann in (bool, "bool")) or (default is not inspect.Parameter.empty and isinstance(default, bool))
        is_int = (not is_bool) and (
            (ann in (int, "int")) or (default is not inspect.Parameter.empty and isinstance(default, int))
        )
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

    def _bind_call_arguments(
        self,
        tool_name: str,
        sig: inspect.Signature,
        raw_kwargs: dict[str, Any],
        raw_positional: list[Any],
    ) -> dict[str, Any]:
        ordered_params = [
            (p_name, p_obj)
            for p_name, p_obj in sig.parameters.items()
            if p_obj.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        ]
        param_lookup = {p_name.lower(): (p_name, p_obj) for p_name, p_obj in ordered_params}
        bound_kwargs: dict[str, Any] = {}
        for idx_p, pos_val in enumerate(raw_positional):
            if idx_p < len(ordered_params):
                p_name, p_obj = ordered_params[idx_p]
                bound_kwargs[p_name] = self._coerce_param_value(pos_val, p_obj)

        for k_raw, v_raw in (raw_kwargs or {}).items():
            k_norm = str(k_raw).strip().replace("-", "_").lower()
            if k_norm not in param_lookup and k_norm in _PARAM_ALIASES and _PARAM_ALIASES[k_norm] in param_lookup:
                k_norm = _PARAM_ALIASES[k_norm]
            if k_norm not in param_lookup:
                valid_names = [n for n, _ in ordered_params]
                raise KeyError(f"Unknown parameter '{k_raw}' for {tool_name}. Valid parameters: {valid_names}")
            real_name, p_obj = param_lookup[k_norm]
            bound_kwargs[real_name] = self._coerce_param_value(v_raw, p_obj)
        return bound_kwargs

    def dispatch_call(
        self,
        tool_name: str,
        raw_kwargs: dict[str, Any],
        raw_positional: list[Any],
    ) -> dict[str, Any]:
        """Validates, coerces, and executes a registered tool call over loopback IPC."""
        self.touch_activity()
        fn = self.tool_map.get(tool_name)
        if fn is None:
            avail = ", ".join(sorted(self.tool_map.keys()))
            tier_note = (
                "Tier 3 exposes read-only investigative tools only (escalate to Tier 4 for "
                "write/script/media-binary sandbox tools)."
                if self.tier <= 3
                else "Check tool spelling via `--list`."
            )
            msg = f"Tool '{tool_name}' is not available in Tier {self.tier}. {tier_note} Available tools: {avail}"
            if self.log_callback and callable(self.log_callback):
                self.log_callback(f"  ⚠️ [AI Tool (CLI)] Blocked unavailable tool '{tool_name}' in Tier {self.tier}.")
            return {"ok": False, "error": msg}

        try:
            bound_kwargs = self._bind_call_arguments(
                tool_name,
                self.tool_sigs[tool_name],
                raw_kwargs,
                raw_positional,
            )
            arg_preview = ", ".join(f"{k}={repr(v)[:60]}" for k, v in bound_kwargs.items())[:160]
            if self.log_callback and callable(self.log_callback):
                self.log_callback(f"  🔧 [AI Tool (CLI)] Calling {tool_name}({arg_preview})...")

            out = fn(**bound_kwargs)
            with self._lock:
                self.call_count += 1
                self.used_tools.add(tool_name)
                self.last_activity_monotonic = time.monotonic()
            return {"ok": True, "tool": tool_name, "result": "" if out is None else str(out)}
        except KeyError as exc:
            self.touch_activity()
            return {"ok": False, "error": exc.args[0]}
        except Exception as exc:
            self.touch_activity()
            if self.log_callback and callable(self.log_callback):
                self.log_callback(f"  ⚠️ [AI Tool (CLI)] {tool_name} error: {exc}")
            return {"ok": False, "error": str(exc)}

    def render_runner_script(self) -> str:
        """Renders `run_forensic_tool.py` with this bridge's URL, token, and tier."""
        code = _CLI_TOOL_RUNNER_TEMPLATE
        code = code.replace("__BRIDGE_URL_LITERAL__", repr(self.url))
        code = code.replace("__BRIDGE_TOKEN_LITERAL__", repr(self.token))
        code = code.replace("__BRIDGE_TIER_LITERAL__", repr(self.tier))
        return code

    def close(self) -> None:
        """Stops the loopback HTTP server and closes its listening socket."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        for op_name, op_fn in (("shutdown", self._server.shutdown), ("server_close", self._server.server_close)):
            try:
                op_fn()
            except Exception as exc:
                if self.log_callback and callable(self.log_callback):
                    self.log_callback(f"  [AI Tool (CLI)] Loopback bridge {op_name} warning: {exc}")
