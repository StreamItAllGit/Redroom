# @module: redroom.features.ai.sandbox_tools
# @purpose: Sandboxed file CRUD operations and Tier 4 agent callable tool factories.
# @depends-on: json, shutil, collections.abc, sandbox_guards
# @exports: sandbox_list_files, sandbox_read_file, sandbox_write_file, sandbox_edit_file, build_sandbox_tools
"""Sandboxed file CRUD operations and Tier 4 agent callable tool factories."""

import json
import shutil
from collections.abc import Callable
from typing import Any

from redroom.features.ai.sandbox_guards import resolve_sandbox_path


def sandbox_list_files(session: Any, subdir: str = "") -> str:
    """Lists files and directories inside the Tier 4 forensic sandbox (`@SANDBOX`)."""
    target = resolve_sandbox_path(session, subdir, allow_root=True)
    if not target.exists():
        return f"Sandbox path '{subdir}' does not exist."
    entries: list[dict[str, Any]] = []
    hidden_prefixes = (".internal", ".agy_appdata", ".agy_sessions")
    for p in sorted(target.rglob("*")):
        try:
            rel = str(p.relative_to(session.sandbox_root)).replace("\\", "/")
            if any(rel == hp or rel.startswith(hp + "/") for hp in hidden_prefixes):
                continue
            entries.append(
                {
                    "path": rel,
                    "type": "dir" if p.is_dir() else "file",
                    "size_bytes": p.stat().st_size if p.is_file() else 0,
                }
            )
        except OSError:
            continue
    return json.dumps(
        {
            "sandbox_root": str(session.sandbox_root),
            "listed_dir": str(target.relative_to(session.sandbox_root)).replace("\\", "/")
            if target != session.sandbox_root
            else ".",
            "count": len(entries),
            "entries": entries[:300],
        }
    )


def sandbox_read_file(session: Any, path: str, offset_chars: int = 0, max_chars: int = 16000) -> str:
    """Reads a text, JSON, SRT, XML, CSV, or script file inside the Tier 4 forensic sandbox."""
    target = resolve_sandbox_path(session, path, allow_root=False)
    if not target.exists() or not target.is_file():
        return f"Sandbox file '{path}' does not exist."
    raw = target.read_text(encoding="utf-8", errors="replace")
    off = max(0, int(offset_chars or 0))
    lim = max(256, min(40000, int(max_chars or 16000)))
    sliced = raw[off : off + lim]
    rel = str(target.relative_to(session.sandbox_root)).replace("\\", "/")
    header = f"[{rel} • chars {off}..{min(len(raw), off + lim)} of {len(raw)}]\n"
    return header + sliced


def sandbox_write_file(session: Any, path: str, content: str, append: bool = False) -> str:
    """Creates, overwrites, or appends a file inside the Tier 4 forensic sandbox."""
    target = resolve_sandbox_path(session, path, allow_root=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    resolve_sandbox_path(session, str(target), allow_root=False)
    mode = "a" if append else "w"
    with open(target, mode, encoding="utf-8") as f:
        f.write(str(content or ""))
    rel = str(target.relative_to(session.sandbox_root)).replace("\\", "/")
    return json.dumps(
        {
            "ok": True,
            "action": "appended" if append else "written",
            "path": rel,
            "size_bytes": target.stat().st_size,
        }
    )


def sandbox_edit_file(session: Any, path: str, target_text: str, replacement_text: str) -> str:
    """Modifies an existing text/script file inside the Tier 4 forensic sandbox."""
    target = resolve_sandbox_path(session, path, allow_root=False)
    if not target.exists() or not target.is_file():
        return json.dumps({"ok": False, "error": f"Sandbox file '{path}' does not exist."})
    current = target.read_text(encoding="utf-8", errors="replace")
    needle = str(target_text or "")
    if not needle or needle not in current:
        return json.dumps({"ok": False, "error": "target_text was not found in the specified sandbox file."})
    count = current.count(needle)
    updated = current.replace(needle, str(replacement_text or ""))
    target.write_text(updated, encoding="utf-8")
    rel = str(target.relative_to(session.sandbox_root)).replace("\\", "/")
    return json.dumps(
        {
            "ok": True,
            "path": rel,
            "replacements": count,
            "size_bytes": target.stat().st_size,
        }
    )


def sandbox_delete_path(session: Any, path: str) -> str:
    """Deletes a file or subdirectory inside the Tier 4 forensic sandbox."""
    target = resolve_sandbox_path(session, path, allow_root=False)
    rel = str(target.relative_to(session.sandbox_root)).replace("\\", "/")
    if not target.exists():
        return json.dumps({"ok": False, "error": f"Sandbox path '{rel}' does not exist."})
    if target.is_dir():
        shutil.rmtree(target)
        if target in (session.work_dir, session.scripts_dir, session.out_dir):
            target.mkdir(parents=True, exist_ok=True)
        return json.dumps({"ok": True, "deleted_type": "dir", "path": rel})
    target.unlink()
    return json.dumps({"ok": True, "deleted_type": "file", "path": rel})


def _build_file_crud_tools(session: Any) -> list[Callable[..., str]]:
    def sandbox_list_files(subdir: str = "") -> str:
        """Lists files and directories inside your isolated Tier 4 forensic sandbox (`@SANDBOX`).

        Args:
            subdir: Optional relative folder ('work', 'scripts', 'out', 'context'); leave empty for entire sandbox.
        """
        try:
            return str(session.sandbox_list_files(subdir=subdir))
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
            return str(session.sandbox_read_file(path=path, offset_chars=offset_chars, max_chars=max_chars))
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
            return str(session.sandbox_write_file(path=path, content=content, append=append))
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
            return str(session.sandbox_edit_file(path=path, target_text=target_text, replacement_text=replacement_text))
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    def sandbox_delete_path(path: str) -> str:
        """Deletes a temporary file or subfolder inside your Tier 4 forensic sandbox (never affects host files).

        Args:
            path: Relative path inside sandbox (e.g. 'work/temp.wav', 'work/frames').
        """
        try:
            return str(session.sandbox_delete_path(path=path))
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    return [
        sandbox_list_files,
        sandbox_read_file,
        sandbox_write_file,
        sandbox_edit_file,
        sandbox_delete_path,
    ]


def _build_execution_tools(session: Any) -> list[Callable[..., str]]:
    def sandbox_inspect_image(path: str, prompt: str = "") -> str:
        """Visually inspects & OCRs any `.jpg`/`.png`/`.webp` image or crop generated inside the sandbox!

        Args:
            path: Relative path inside sandbox (e.g. 'work/title_crop.png').
            prompt: Optional specific visual question (e.g. 'Read the burned-in episode title and production code').
        """
        try:
            return str(session.sandbox_inspect_image(path=path, prompt=prompt))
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
            return str(
                session.sandbox_run_python_script(
                    script_path_or_code=script_path_or_code,
                    args_json=args_json,
                    timeout_seconds=timeout_seconds,
                )
            )
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    def run_registered_media_tool(
        tool_name: str,
        args_json: str = "[]",
        timeout_seconds: int = 180,
    ) -> str:
        """Executes an allowlisted, pathed media/forensic tool (`ffmpeg`, `ffprobe`, `mkvextract`, `mkvmerge`,
        `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`) with outputs strictly
        confined to the sandbox!

        Use `'@TARGET_MKV'` for the current read-only MKV rip (or `'@SIBLING:<filename.mkv>'` for any sibling MKV),
        and write outputs to relative filenames (placed in `work/`) or `'@OUT/<file>'`.

        Examples:
        - `tool_name='ffmpeg'`, `args_json='["-ss", "42", "-t", "30", "-i", "@TARGET_MKV", "-af",
        "silencedetect=n=-42dB:d=0.6", "-f", "null", "-"]'`
        - `tool_name='ffmpeg'`, `args_json='["-ss", "68.5", "-i", "@TARGET_MKV", "-vf",
        "crop=iw*0.8:ih*0.35:iw*0.1:ih*0.3", "-frames:v", "1", "crop_card.png"]'` -> then
        `sandbox_inspect_image('work/crop_card.png')`
        - `tool_name='mkvextract'`, `args_json='["chapters", "@TARGET_MKV", "chapters.xml"]'` -> then
        `sandbox_read_file('work/chapters.xml')`
        - `tool_name='mkvmerge'`, `args_json='["-J", "@TARGET_MKV"]'`
        - `tool_name='mkvinfo'`, `args_json='["@TARGET_MKV"]'`

        Args:
            tool_name: Registered tool ID from `context/TOOL_REGISTRY.json`.
            args_json: JSON array of CLI arguments (`shell=False`).
            timeout_seconds: Max runtime in seconds (5..600, default 180).
        """
        try:
            return str(
                session.run_registered_media_tool(
                    tool_name=tool_name,
                    args_json=args_json,
                    timeout_seconds=timeout_seconds,
                )
            )
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    return [
        sandbox_inspect_image,
        sandbox_run_python_script,
        run_registered_media_tool,
    ]


def build_sandbox_tools(session: Any) -> list[Callable[..., str]]:
    """Returns the 8 bound sandbox and pathed-media-tool functions for the Tier 4 agent."""
    return [*_build_file_crud_tools(session), *_build_execution_tools(session)]
