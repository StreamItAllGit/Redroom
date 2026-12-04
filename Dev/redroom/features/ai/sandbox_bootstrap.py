# @module: redroom.features.ai.sandbox_bootstrap
# @purpose: Standalone audit-hook Python runner and loopback IPC CLI tool runner templates.
# @depends-on: none
# @exports: _PYTHON_SANDBOX_BOOTSTRAP_CODE, _CLI_TOOL_RUNNER_TEMPLATE
"""Embedded CPython audit-hook runner and loopback CLI tool runner templates."""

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
  python context/run_forensic_tool.py run_registered_media_tool --tool_name ffprobe \
      --args_json '["-v", "error", "-show_chapters", "-of", "json", "@TARGET_MKV"]'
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
    tool_count = len(res.get("tools", []))
    sys.stdout.write(f"Redroom Tier {res.get('tier', BRIDGE_TIER)} CLI Forensic Tools ({tool_count} available):\\n\\n")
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
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"[forensic_sandbox] stdio reconfigure skipped: {exc}\\n")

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
