# @module: redroom.features.ai.sandbox_exec
# @purpose: Sandboxed OCR image inspection, audit-hooked Python execution, and media binary runner.
# @depends-on: json, os, shutil, subprocess, tempfile, time, pathlib, sandbox_guards, sandbox_media_args
# @exports: create_ocr_temp_dir, sandbox_inspect_image, sandbox_run_python_script, run_registered_media_tool
"""Sandboxed OCR image inspection, audit-hooked Python execution, and media binary runner."""

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from redroom.features.ai.sandbox_guards import (
    expand_media_arg_token,
    parse_args_input,
    resolve_sandbox_path,
)
from redroom.features.ai.sandbox_media_args import validate_and_sanitize_media_tool_args


def create_ocr_temp_dir(session: Any) -> Path:
    """Creates a temporary OCR working directory (`rr_ocr_*`) strictly inside `sandbox_root`."""
    session.sandbox_root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="rr_ocr_", dir=str(session.sandbox_root)))


def _run_chrome_lens_ocr(session: Any, img_p: Path, ocr_env: dict[str, str]) -> str | None:
    lens_bin = session.config.resolve_forensic_tool_binary("chrome_lens_cli")
    if lens_bin is None:
        return None
    try:
        res = session.config.run_cmd(
            [str(lens_bin), str(img_p)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            cwd=str(session.work_dir),
            env=ocr_env,
        )
        if res.returncode == 0 and (res.stdout or "").strip():
            return f"[chrome_lens_cli OCR • {img_p.name}]\n{(res.stdout or '').strip()[:4000]}"
    except Exception as exc:
        session._log(f"[Warning] chrome_lens_cli OCR fallback failed ({exc})")
    return None


def _run_tesseract_ocr(
    session: Any,
    img_p: Path,
    ocr_tmp_dir: Path,
    ocr_env: dict[str, str],
) -> str | None:
    tess_bin = session.config.resolve_forensic_tool_binary("tesseract")
    if tess_bin is None:
        return None
    try:
        out_base = ocr_tmp_dir / f"_tess_ocr_{int(time.time() * 1000) % 100000}"
        out_txt = Path(f"{out_base}.txt")
        res_t = session.config.run_cmd(
            [str(tess_bin), str(img_p), str(out_base)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            cwd=str(session.work_dir),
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
    except Exception as exc:
        session._log(f"[Warning] tesseract OCR fallback failed ({exc})")
    return None


def sandbox_inspect_image(session: Any, path: str, prompt: str = "") -> str:
    """Visually reads or OCRs an image generated inside the forensic sandbox."""
    img_p = resolve_sandbox_path(session, path, allow_root=False)
    if not img_p.exists() or not img_p.is_file():
        alt_p = resolve_sandbox_path(session, path, allow_root=False, base_dir=session.work_dir)
        if alt_p.exists() and alt_p.is_file():
            img_p = alt_p
        else:
            return f"Sandbox image '{path}' does not exist."

    q = str(prompt or "").strip() or (
        "Transcribe ALL visible on-screen text verbatim (title cards, credits, episode codes, lower-thirds, "
        "copyright years) and describe key visual cues."
    )
    if session.vision_callback and callable(session.vision_callback):
        try:
            v_out = session.vision_callback(img_p, q)
            if v_out:
                return str(v_out)[:8000]
        except Exception as exc:
            session._log(f"[Warning] Sandbox multimodal image inspection fallback ({exc})")

    ocr_tmp_dir = create_ocr_temp_dir(session)
    ocr_env = os.environ.copy()
    ocr_env["TMP"] = str(ocr_tmp_dir)
    ocr_env["TEMP"] = str(ocr_tmp_dir)
    ocr_env["TMPDIR"] = str(ocr_tmp_dir)
    try:
        lens_out = _run_chrome_lens_ocr(session, img_p, ocr_env)
        if lens_out:
            return lens_out
        tess_out = _run_tesseract_ocr(session, img_p, ocr_tmp_dir, ocr_env)
        if tess_out:
            return tess_out
    finally:
        shutil.rmtree(ocr_tmp_dir, ignore_errors=True)

    return json.dumps(
        {
            "ok": True,
            "image": str(img_p.relative_to(session.sandbox_root)).replace("\\", "/"),
            "size_bytes": img_p.stat().st_size,
            "note": "Image exists in sandbox (no live vision/OCR output returned).",
        }
    )


def _resolve_sandbox_script_file(session: Any, raw_spec: str) -> Path | None:
    looks_like_path = (
        "\n" not in raw_spec and "\r" not in raw_spec and len(raw_spec) <= 260 and raw_spec.lower().endswith(".py")
    )
    if not looks_like_path:
        session._inline_script_seq += 1
        script_file = session.scripts_dir / f"forensic_inline_{session._inline_script_seq:03d}.py"
        script_file.write_text(raw_spec, encoding="utf-8")
        return Path(script_file)

    script_file = resolve_sandbox_path(session, raw_spec, allow_root=False)
    if script_file.exists() and script_file.is_file():
        return script_file
    alt_sf = resolve_sandbox_path(session, raw_spec, allow_root=False, base_dir=session.scripts_dir)
    if alt_sf.exists() and alt_sf.is_file():
        return alt_sf
    return None


def _build_python_sandbox_env(session: Any) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["REDROOM_SANDBOX_DIR"] = str(session.sandbox_root)
    env["REDROOM_SANDBOX_WORK"] = str(session.work_dir)
    env["REDROOM_SANDBOX_OUT"] = str(session.out_dir)
    env["REDROOM_SANDBOX_CONTEXT"] = str(session.context_dir)
    env["REDROOM_TARGET_MKV"] = str(session._primary_readonly_mkv or "")
    env["TMP"] = str(session.work_dir)
    env["TEMP"] = str(session.work_dir)
    env["TMPDIR"] = str(session.work_dir)
    return env


def sandbox_run_python_script(
    session: Any,
    script_path_or_code: str,
    args_json: str = "[]",
    timeout_seconds: int = 120,
) -> str:
    """Executes a Python forensic analysis script strictly confined inside the Tier 4 sandbox."""
    if not session._initialized:
        session.setup()

    py_bin = session.config.resolve_forensic_tool_binary("python")
    if py_bin is None:
        return json.dumps({"ok": False, "error": "Python interpreter not available in Forensic Tool Registry."})

    raw_spec = str(script_path_or_code or "").strip()
    if not raw_spec:
        return json.dumps({"ok": False, "error": "script_path_or_code cannot be empty."})

    script_file = _resolve_sandbox_script_file(session, raw_spec)
    if script_file is None:
        return json.dumps({"ok": False, "error": f"Sandbox Python script '{raw_spec}' does not exist."})

    raw_args = parse_args_input(args_json)
    expanded_args = [expand_media_arg_token(session, a) for a in raw_args]
    timeout_clamped = max(5, min(600, int(timeout_seconds or 120)))
    env = _build_python_sandbox_env(session)

    cmd = [
        str(py_bin),
        "-B",
        str(session._runner_script),
        str(session.sandbox_root),
        str(script_file),
        *expanded_args,
    ]
    res = session.config.run_cmd(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout_clamped,
        cwd=str(session.work_dir),
        env=env,
    )
    return json.dumps(
        {
            "ok": res.returncode == 0,
            "returncode": res.returncode,
            "script": str(script_file.relative_to(session.sandbox_root)).replace("\\", "/"),
            "stdout": (res.stdout or "")[:12000],
            "stderr": (res.stderr or "")[:4000],
        }
    )


def _snapshot_work_files(session: Any) -> dict[str, tuple[int, float]]:
    before_files: dict[str, tuple[int, float]] = {}
    for p in session.work_dir.rglob("*"):
        if p.is_file():
            try:
                st = p.stat()
                rel = str(p.relative_to(session.sandbox_root)).replace("\\", "/")
                before_files[rel] = (st.st_size, st.st_mtime)
            except OSError:
                continue
    return before_files


def _collect_produced_files(
    session: Any,
    before_files: dict[str, tuple[int, float]],
) -> list[dict[str, Any]]:
    produced_files: list[dict[str, Any]] = []
    for scan_dir in (session.work_dir, session.out_dir):
        for p in sorted(scan_dir.rglob("*")):
            if p.is_file():
                try:
                    rel = str(p.relative_to(session.sandbox_root)).replace("\\", "/")
                    st = p.stat()
                    prev = before_files.get(rel)
                    if prev is None or prev != (st.st_size, st.st_mtime):
                        produced_files.append({"path": rel, "size_bytes": st.st_size})
                except OSError:
                    continue
    return produced_files


def run_registered_media_tool(
    session: Any,
    tool_name: str,
    args_json: str = "[]",
    timeout_seconds: int = 180,
) -> str:
    """Runs an allowlisted pathed media or OCR binary with outputs strictly confined to sandbox."""
    if not session._initialized:
        session.setup()

    tid = str(tool_name or "").strip().lower()
    if tid == "google_lens":
        tid = "chrome_lens_cli"

    if tid == "python":
        parsed_py_args = parse_args_input(args_json)
        if not parsed_py_args or parsed_py_args[0].startswith("-"):
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        "Use sandbox_run_python_script(script_path_or_code, args_json) to run Python inside "
                        "the sandbox."
                    ),
                }
            )
        return sandbox_run_python_script(
            session,
            parsed_py_args[0],
            json.dumps(parsed_py_args[1:]),
            timeout_seconds=timeout_seconds,
        )

    exe_path = session.config.resolve_forensic_tool_binary(tid)
    if exe_path is None:
        avail = [
            f"{r['id']} ({'ready' if r['ok'] else 'missing'})" for r in session.config.get_forensic_tool_registry()
        ]
        return json.dumps(
            {
                "ok": False,
                "error": (
                    f"Tool '{tool_name}' is not in Redroom's pathed Forensic Tool Registry or is not "
                    f"installed on this host. Registered tools: {', '.join(avail)}"
                ),
            }
        )

    raw_args = parse_args_input(args_json)
    validated_args = validate_and_sanitize_media_tool_args(session, tid, raw_args)
    timeout_clamped = max(5, min(600, int(timeout_seconds or 180)))
    before_files = _snapshot_work_files(session)

    env = os.environ.copy()
    env["TMP"] = str(session.work_dir)
    env["TEMP"] = str(session.work_dir)

    res = session.config.run_cmd(
        [str(exe_path), *validated_args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout_clamped,
        cwd=str(session.work_dir),
        env=env,
    )

    produced_files = _collect_produced_files(session, before_files)
    allowed_rc = (0, 1) if tid in ("mkvmerge", "mkvextract") else (0,)
    return json.dumps(
        {
            "ok": res.returncode in allowed_rc,
            "tool": tid,
            "returncode": res.returncode,
            "stdout": (res.stdout or "")[:12000],
            "stderr": (res.stderr or "")[:5000],
            "sandbox_outputs": produced_files[:60],
        }
    )
