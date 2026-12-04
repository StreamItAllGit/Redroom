# @module: redroom.core.forensic_sandbox
# @purpose: Ephemeral Tier 4 forensic sandbox facade and backward-compatible symbol re-exports.
# @depends-on: importlib, os, shutil, threading, time, uuid, pathlib, redroom.core.config
# @exports: ForensicLoopbackBridge, ForensicSandboxSession, _PYTHON_SANDBOX_BOOTSTRAP_CODE
"""Isolated Tier 4 forensic sandbox facade and pathed media toolchain runner."""

import importlib
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from redroom.core.config import (
    RedroomConfig,
    register_active_scratch,
    unregister_active_scratch,
)

if TYPE_CHECKING:
    from redroom.features.ai.sandbox_bootstrap import (
        _CLI_TOOL_RUNNER_TEMPLATE as _CLI_TOOL_RUNNER_TEMPLATE,
        _PYTHON_SANDBOX_BOOTSTRAP_CODE as _PYTHON_SANDBOX_BOOTSTRAP_CODE,
    )
    from redroom.features.ai.sandbox_guards import (
        _DRIVE_OR_ROOT_IN_TOKEN_RE as _DRIVE_OR_ROOT_IN_TOKEN_RE,
        _MKVEXTRACT_COLON_SPEC_RE as _MKVEXTRACT_COLON_SPEC_RE,
        _WIN32_REPARSE_ATTR as _WIN32_REPARSE_ATTR,
    )
    from redroom.features.ai.sandbox_ipc import ForensicLoopbackBridge as ForensicLoopbackBridge

__all__ = [
    "_CLI_TOOL_RUNNER_TEMPLATE",
    "_DRIVE_OR_ROOT_IN_TOKEN_RE",
    "_MKVEXTRACT_COLON_SPEC_RE",
    "_PYTHON_SANDBOX_BOOTSTRAP_CODE",
    "_WIN32_REPARSE_ATTR",
    "ForensicLoopbackBridge",
    "ForensicSandboxSession",
]


class ForensicSandboxSession:
    """Manages an isolated Tier 4 forensic sandbox directory and pathed media execution."""

    def __init__(
        self,
        config: RedroomConfig,
        *,
        target_mkv: Path | None = None,
        sibling_mkvs: list[Path] | None = None,
        srt_files: list[Path] | None = None,
        folder_items: list[dict[str, Any]] | None = None,
        brief_snapshot: dict[str, Any] | None = None,
        vision_callback: Callable[[Path, str], str] | None = None,
        log_callback: Callable[[str], None] | None = None,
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
        self._cli_bridge: ForensicLoopbackBridge | None = None

        uid = uuid.uuid4().hex[:8]
        tid = threading.get_ident() % 100000
        ts_ms = int(time.time() * 1000) % 1000000
        base_scratch = Path(self.config.scratch_dir)
        self.sandbox_root: Path = base_scratch / f"ai_forensic_sandbox_p{os.getpid()}_t{tid}_{ts_ms}_{uid}"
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
        self._allowed_readonly_nc: set[str] = set()
        self._allowed_readonly_paths: dict[str, Path] = {}
        self._sibling_alias_map: dict[str, Path] = {}
        self._primary_readonly_mkv: Path | None = None

    def _log(self, msg: str) -> None:
        if self.log_callback and callable(self.log_callback):
            self.log_callback(msg)
        else:
            self.config.log_to_file(msg, level="INFO")

    def __enter__(self) -> "ForensicSandboxSession":
        return self.setup()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.cleanup()

    def _register_readonly_file(self, candidate: Path | None) -> None:
        from redroom.features.ai.sandbox_setup import register_readonly_file

        register_readonly_file(self, candidate)

    def setup(self) -> "ForensicSandboxSession":
        """Creates and seeds the isolated forensic sandbox BEFORE the Tier 4 model launches."""
        from redroom.features.ai.sandbox_setup import setup_sandbox_workspace

        setup_sandbox_workspace(self, register_active_scratch)
        return self

    def write_context_file(self, filename: str, content: str) -> Path:
        """Writes an untruncated UTF-8 context artifact into `context/`."""
        from redroom.features.ai.sandbox_setup import write_context_file

        return write_context_file(self, filename, content)

    def attach_cli_tool_bridge(
        self,
        tools: list[Callable[..., str]],
        *,
        tier: int = 4,
    ) -> "ForensicLoopbackBridge":
        """Starts the 127.0.0.1 loopback IPC tool server and seeds `run_forensic_tool.py`."""
        from redroom.features.ai.sandbox_setup import attach_cli_tool_bridge

        return attach_cli_tool_bridge(self, tools, tier=tier, bridge_cls=ForensicLoopbackBridge)

    def cleanup(self) -> None:
        """Stops any active loopback IPC server and tears down the ephemeral sandbox cleanly."""
        if self._cli_bridge is not None:
            try:
                self._cli_bridge.close()
            except Exception as exc:
                self._log(f"  [Forensic Sandbox] Loopback bridge close warning: {exc}")
            self._cli_bridge = None
        unregister_active_scratch(self.sandbox_root)
        if not self.retain_on_exit and self.sandbox_root.exists():
            shutil.rmtree(self.sandbox_root, ignore_errors=True)
        self._initialized = False

    def _has_symlink_or_reparse(self, candidate: Path) -> bool:
        from redroom.features.ai.sandbox_guards import has_symlink_or_reparse

        return has_symlink_or_reparse(self.sandbox_root, candidate)

    def _expand_sandbox_alias(self, raw_text: str) -> str:
        from redroom.features.ai.sandbox_guards import expand_sandbox_alias

        return expand_sandbox_alias(self, raw_text)

    def resolve_sandbox_path(
        self,
        raw_path: str,
        *,
        allow_root: bool = False,
        forbid_internal: bool = True,
        base_dir: Path | None = None,
    ) -> Path:
        """Resolves `raw_path` and fails closed with `PermissionError` if it escapes `sandbox_root`."""
        from redroom.features.ai.sandbox_guards import resolve_sandbox_path

        return resolve_sandbox_path(
            self,
            raw_path,
            allow_root=allow_root,
            forbid_internal=forbid_internal,
            base_dir=base_dir,
        )

    def is_allowed_readonly_input(self, raw_path: str) -> Path | None:
        """Returns the resolved read-only media `Path` if `raw_path` matches a registered input."""
        from redroom.features.ai.sandbox_guards import is_allowed_readonly_input

        return is_allowed_readonly_input(self, raw_path)

    def _expand_media_arg_token(self, token: str) -> str:
        from redroom.features.ai.sandbox_guards import expand_media_arg_token

        return expand_media_arg_token(self, token)

    @staticmethod
    def _parse_args_input(args_json: Any) -> list[str]:
        from redroom.features.ai.sandbox_guards import parse_args_input

        return parse_args_input(args_json)

    def _token_looks_like_external_path(self, tok: str) -> bool:
        from redroom.features.ai.sandbox_guards import token_looks_like_external_path

        return token_looks_like_external_path(tok)

    def _validate_and_sanitize_media_tool_args(self, tool_id: str, raw_args: list[str]) -> list[str]:
        from redroom.features.ai.sandbox_media_args import validate_and_sanitize_media_tool_args

        return validate_and_sanitize_media_tool_args(self, tool_id, raw_args)

    def sandbox_list_files(self, subdir: str = "") -> str:
        """Lists files and directories inside the Tier 4 forensic sandbox (`@SANDBOX`)."""
        from redroom.features.ai.sandbox_tools import sandbox_list_files

        return sandbox_list_files(self, subdir=subdir)

    def sandbox_read_file(self, path: str, offset_chars: int = 0, max_chars: int = 16000) -> str:
        """Reads a text, JSON, SRT, XML, CSV, or script file inside the Tier 4 forensic sandbox."""
        from redroom.features.ai.sandbox_tools import sandbox_read_file

        return sandbox_read_file(self, path=path, offset_chars=offset_chars, max_chars=max_chars)

    def sandbox_write_file(self, path: str, content: str, append: bool = False) -> str:
        """Creates, overwrites, or appends a file inside the Tier 4 forensic sandbox."""
        from redroom.features.ai.sandbox_tools import sandbox_write_file

        return sandbox_write_file(self, path=path, content=content, append=append)

    def sandbox_edit_file(self, path: str, target_text: str, replacement_text: str) -> str:
        """Modifies an existing text/script file inside the Tier 4 forensic sandbox."""
        from redroom.features.ai.sandbox_tools import sandbox_edit_file

        return sandbox_edit_file(self, path=path, target_text=target_text, replacement_text=replacement_text)

    def sandbox_delete_path(self, path: str) -> str:
        """Deletes a file or subdirectory inside the Tier 4 forensic sandbox."""
        from redroom.features.ai.sandbox_tools import sandbox_delete_path

        return sandbox_delete_path(self, path=path)

    def sandbox_inspect_image(self, path: str, prompt: str = "") -> str:
        """Visually reads or OCRs any image generated inside the forensic sandbox."""
        from redroom.features.ai.sandbox_exec import sandbox_inspect_image

        return sandbox_inspect_image(self, path=path, prompt=prompt)

    def create_ocr_temp_dir(self) -> Path:
        """Creates a temporary OCR working directory (`rr_ocr_*`) strictly inside `sandbox_root`."""
        from redroom.features.ai.sandbox_exec import create_ocr_temp_dir

        return create_ocr_temp_dir(self)

    def sandbox_run_python_script(
        self,
        script_path_or_code: str,
        args_json: str = "[]",
        timeout_seconds: int = 120,
    ) -> str:
        """Executes a Python forensic analysis script strictly confined inside the Tier 4 sandbox."""
        from redroom.features.ai.sandbox_exec import sandbox_run_python_script

        return sandbox_run_python_script(
            self,
            script_path_or_code=script_path_or_code,
            args_json=args_json,
            timeout_seconds=timeout_seconds,
        )

    def run_registered_media_tool(
        self,
        tool_name: str,
        args_json: str = "[]",
        timeout_seconds: int = 180,
    ) -> str:
        """Runs an allowlisted, pathed media or OCR binary with outputs confined to sandbox."""
        from redroom.features.ai.sandbox_exec import run_registered_media_tool

        return run_registered_media_tool(
            self,
            tool_name=tool_name,
            args_json=args_json,
            timeout_seconds=timeout_seconds,
        )

    def build_sandbox_tools(self) -> list[Callable[..., str]]:
        """Returns the 8 bound sandbox and pathed-media-tool functions for the Tier 4 agent."""
        from redroom.features.ai.sandbox_tools import build_sandbox_tools

        return build_sandbox_tools(self)

    def build_sdk_pre_tool_hook(self, agy_mod: Any) -> Any:
        """Builds a `@hooks.pre_tool_call_decide` guard confining SDK file tools to `sandbox_root`."""
        from redroom.features.ai.sandbox_guards import build_sdk_pre_tool_hook

        return build_sdk_pre_tool_hook(self, agy_mod)


def _bind_reexports() -> None:
    bootstrap_mod = importlib.import_module("redroom.features.ai.sandbox_bootstrap")
    guards_mod = importlib.import_module("redroom.features.ai.sandbox_guards")
    ipc_mod = importlib.import_module("redroom.features.ai.sandbox_ipc")
    globals().update(
        {
            "_PYTHON_SANDBOX_BOOTSTRAP_CODE": bootstrap_mod._PYTHON_SANDBOX_BOOTSTRAP_CODE,
            "_CLI_TOOL_RUNNER_TEMPLATE": bootstrap_mod._CLI_TOOL_RUNNER_TEMPLATE,
            "_WIN32_REPARSE_ATTR": guards_mod._WIN32_REPARSE_ATTR,
            "_DRIVE_OR_ROOT_IN_TOKEN_RE": guards_mod._DRIVE_OR_ROOT_IN_TOKEN_RE,
            "_MKVEXTRACT_COLON_SPEC_RE": guards_mod._MKVEXTRACT_COLON_SPEC_RE,
            "ForensicLoopbackBridge": ipc_mod.ForensicLoopbackBridge,
        }
    )


_bind_reexports()
