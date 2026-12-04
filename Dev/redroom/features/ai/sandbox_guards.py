# @module: redroom.features.ai.sandbox_guards
# @purpose: Fail-closed sandbox path containment, alias expansion, and SDK pre-tool hook.
# @depends-on: json, os, re, shlex, stat, pathlib
# @exports: has_symlink_or_reparse, expand_sandbox_alias, resolve_sandbox_path, build_sdk_pre_tool_hook
"""Fail-closed sandbox path containment, alias expansion, and SDK pre-tool hook."""

import json
import os
import re
import shlex
import stat
from pathlib import Path
from typing import Any

_WIN32_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
_DRIVE_OR_ROOT_IN_TOKEN_RE = re.compile(r"(?:^|[=:])([A-Za-z]:[\\/]|\\\\|\.\.(?:[\\/]|$))")
_MKVEXTRACT_COLON_SPEC_RE = re.compile(r"^(\d+):(.+)$")


def has_symlink_or_reparse(sandbox_root: Path, candidate: Path) -> bool:
    """Checks `candidate` and ancestors up to `sandbox_root` for symlinks or junctions."""
    root_nc = os.path.normcase(str(sandbox_root))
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
            return True
        if os.path.normcase(str(cur)) == root_nc or cur.parent == cur:
            break
        cur = cur.parent
    return False


def expand_sandbox_alias(session: Any, raw_text: str) -> str:
    """Expands `@WORK`, `@OUT`, `@SCRIPTS`, `@CONTEXT`, and `@SANDBOX` prefixes."""
    s = str(raw_text or "")
    for alias, target_dir in (
        ("@WORK", session.work_dir),
        ("@OUT", session.out_dir),
        ("@SCRIPTS", session.scripts_dir),
        ("@CONTEXT", session.context_dir),
        ("@SANDBOX", session.sandbox_root),
    ):
        if s == alias:
            return str(target_dir)
        if s.startswith(alias + "/") or s.startswith(alias + "\\"):
            return str(target_dir / s[len(alias) + 1 :])
    return s


def resolve_sandbox_path(
    session: Any,
    raw_path: str,
    *,
    allow_root: bool = False,
    forbid_internal: bool = True,
    base_dir: Path | None = None,
) -> Path:
    """Resolves `raw_path` and fails closed with `PermissionError` if it escapes `sandbox_root`."""
    if not session._initialized:
        session.setup()

    if raw_path is None:
        raise PermissionError("Sandbox path cannot be None.")
    raw_s = str(raw_path).strip()
    if "\x00" in raw_s:
        raise PermissionError("Null bytes are forbidden in sandbox paths.")
    if not raw_s:
        if allow_root:
            return Path(session.sandbox_root)
        raise PermissionError("Empty path is not allowed for this sandbox operation.")

    expanded = expand_sandbox_alias(session, raw_s)
    anchor = Path(base_dir).resolve() if base_dir else session.sandbox_root
    p_in = Path(expanded)

    if p_in.is_absolute() or expanded.startswith(("/", "\\")):
        candidate = p_in
    else:
        candidate = anchor / p_in

    resolved = candidate.resolve()
    root_nc = os.path.normcase(str(session.sandbox_root))
    res_nc = os.path.normcase(str(resolved))

    if res_nc == root_nc:
        if not allow_root:
            raise PermissionError("Operation cannot target the sandbox root directory itself.")
    elif not res_nc.startswith(root_nc + os.sep):
        raise PermissionError(
            f"Sandbox containment violation: path '{raw_path}' resolves outside sandbox ({resolved})."
        )

    internal_nc = os.path.normcase(str(session._internal_dir))
    if forbid_internal and (res_nc == internal_nc or res_nc.startswith(internal_nc + os.sep)):
        raise PermissionError("Access to internal sandbox enforcement files is forbidden.")

    if has_symlink_or_reparse(session.sandbox_root, candidate) or has_symlink_or_reparse(
        session.sandbox_root, resolved
    ):
        raise PermissionError(f"Symlinks and NTFS reparse points are forbidden inside the sandbox: '{raw_path}'.")

    return resolved


def is_allowed_readonly_input(session: Any, raw_path: str) -> Path | None:
    """Returns resolved read-only media `Path` if `raw_path` matches a registered input."""
    s = str(raw_path or "").strip().strip('"')
    if not s:
        return None
    if s.upper() == "@TARGET_MKV":
        primary: Path | None = session._primary_readonly_mkv
        return primary
    if s.upper().startswith("@SIBLING:"):
        sib_name = os.path.basename(s.split(":", 1)[1].strip()).lower()
        sib_match: Path | None = session._sibling_alias_map.get(sib_name)
        return sib_match
    try:
        p = Path(s)
        if p.is_absolute() and p.exists() and p.is_file():
            rp = p.resolve()
            nc = os.path.normcase(str(rp))
            if nc in session._allowed_readonly_nc:
                matched: Path = session._allowed_readonly_paths[nc]
                return matched
    except OSError:
        return None
    return None


def expand_media_arg_token(session: Any, token: str) -> str:
    """Expands `@TARGET_MKV`, `@SIBLING:<name>`, and sandbox directory aliases in CLI tokens."""
    tok = str(token or "")
    if tok.upper() == "@TARGET_MKV":
        if session._primary_readonly_mkv is None:
            raise ValueError("@TARGET_MKV requested, but no primary target MKV is registered in this session.")
        return str(session._primary_readonly_mkv)
    if tok.upper().startswith("@SIBLING:"):
        sib_name = os.path.basename(tok.split(":", 1)[1].strip()).lower()
        sib_p = session._sibling_alias_map.get(sib_name)
        if sib_p is None:
            avail = ", ".join(sorted(session._sibling_alias_map.keys())) or "none"
            raise ValueError(f"Unknown @SIBLING '{sib_name}'. Available sibling MKVs: {avail}")
        return str(sib_p)

    m_mkv = _MKVEXTRACT_COLON_SPEC_RE.match(tok)
    if m_mkv:
        tid_num, rhs = m_mkv.group(1), m_mkv.group(2)
        return f"{tid_num}:{expand_sandbox_alias(session, rhs)}"
    if ":" in tok and tok.startswith("/"):
        k_part, v_part = tok.split(":", 1)
        return f"{k_part}:{expand_sandbox_alias(session, v_part)}"
    if "=" in tok and tok.startswith("-"):
        k_part, v_part = tok.split("=", 1)
        return f"{k_part}={expand_sandbox_alias(session, v_part)}"
    return expand_sandbox_alias(session, tok)


def parse_args_input(args_json: Any) -> list[str]:
    """Parses a JSON array of CLI arguments or string fallback into `list[str]`."""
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


def token_looks_like_external_path(tok: str) -> bool:
    """Detects rooted, drive-qualified, UNC, or `..`-traversing path tokens."""
    if not tok:
        return False
    if tok.startswith(("/", "\\")) and not re.match(r"^/[A-Za-z][A-Za-z0-9_-]*(?::|$)", tok):
        return True
    if re.match(r"^[A-Za-z]:[\\/]", tok):
        return True
    if _DRIVE_OR_ROOT_IN_TOKEN_RE.search(tok):
        return True
    parts = re.split(r"[\\/]", tok)
    return ".." in parts


def build_sdk_pre_tool_hook(session: Any, agy_mod: Any) -> Any:
    """Builds `@hooks.pre_tool_call_decide` guard confining SDK file tools to `sandbox_root`."""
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
        "Path",
        "TargetFile",
        "DirectoryPath",
        "SearchDirectory",
        "SearchPath",
        "path",
        "file_path",
        "target_file",
        "directory",
        "dir_path",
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
                    resolve_sandbox_path(
                        session,
                        str(canon_p),
                        allow_root=(not is_write_builtin),
                        forbid_internal=True,
                    )
                except PermissionError as exc:
                    return agy_mod.types.HookResult(allow=False, message=str(exc))

            for k in path_arg_keys:
                if k in args_dict and args_dict[k] is not None:
                    try:
                        safe_p = resolve_sandbox_path(
                            session,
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
