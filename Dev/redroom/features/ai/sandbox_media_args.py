# @module: redroom.features.ai.sandbox_media_args
# @purpose: Per-tool CLI argument containment validators for pathed media and OCR binaries.
# @depends-on: pathlib, sandbox_guards
# @exports: validate_and_sanitize_media_tool_args
"""Per-tool CLI argument containment validators for pathed media and OCR binaries."""

from pathlib import Path
from typing import Any

from redroom.features.ai.sandbox_guards import (
    _MKVEXTRACT_COLON_SPEC_RE,
    expand_media_arg_token,
    is_allowed_readonly_input,
    resolve_sandbox_path,
    token_looks_like_external_path,
)

_FFMPEG_OUTPUT_FILE_OPTIONS = frozenset(
    {
        "-passlogfile",
        "-vstats_file",
        "-sdp_file",
        "-progress",
        "-dump_attachment:t",
    }
)

_FFMPEG_SCALAR_OPTS = frozenset(
    {
        "-ss",
        "-t",
        "-to",
        "-itsscale",
        "-itsoffset",
        "-map",
        "-vf",
        "-af",
        "-lavfi",
        "-filter_complex",
        "-filter:v",
        "-filter:a",
        "-c",
        "-codec",
        "-c:v",
        "-c:a",
        "-c:s",
        "-vcodec",
        "-acodec",
        "-scodec",
        "-ac",
        "-ar",
        "-ab",
        "-b:a",
        "-b:v",
        "-q:v",
        "-q:a",
        "-qscale:v",
        "-frames:v",
        "-vframes",
        "-aframes",
        "-dframes",
        "-r",
        "-s",
        "-f",
        "-pix_fmt",
        "-loglevel",
        "-v",
        "-threads",
        "-max_muxing_queue_size",
        "-avoid_negative_ts",
        "-copyts",
        "-disposition:s:0",
        "-metadata",
    }
)

_READONLY_INSPECT_TOOLS = frozenset({"ffprobe", "mkvinfo", "mediainfo", "chrome_lens_cli"})
_MKVEXTRACT_MODES = frozenset(
    {
        "tracks",
        "tags",
        "attachments",
        "chapters",
        "cuesheet",
        "timestamps_v2",
        "timecodes_v2",
        "cues",
    }
)
_GENERIC_OUTPUT_FLAGS = frozenset({"-o", "--out", "--output", "-out", "--logfile", "--log"})


def _validate_ffmpeg_args(session: Any, expanded: list[str]) -> list[str]:
    for i, tok in enumerate(expanded):
        prev = expanded[i - 1] if i > 0 else ""
        if prev == "-i":
            if is_allowed_readonly_input(session, tok) is None:
                resolve_sandbox_path(session, tok, base_dir=session.work_dir)
        elif prev in _FFMPEG_OUTPUT_FILE_OPTIONS:
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
        elif tok.startswith("-"):
            if token_looks_like_external_path(tok):
                if "=" in tok:
                    _, rhs = tok.split("=", 1)
                    resolve_sandbox_path(session, rhs, base_dir=session.work_dir)
                else:
                    raise PermissionError(f"Sandbox blocked external path in ffmpeg option '{tok}'.")
        elif prev in _FFMPEG_SCALAR_OPTS:
            if token_looks_like_external_path(tok):
                raise PermissionError(f"Sandbox blocked external path or '..' inside ffmpeg argument '{prev} {tok}'.")
        elif tok != "-":
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
    return expanded


def _validate_readonly_probe_args(session: Any, expanded: list[str]) -> list[str]:
    for i, tok in enumerate(expanded):
        prev = expanded[i - 1] if i > 0 else ""
        low_tok = tok.lower()
        if low_tok.startswith(("--logfile=", "--output-file=", "-r=")):
            _, rhs = tok.split("=", 1)
            resolve_sandbox_path(session, rhs, base_dir=session.work_dir)
        elif prev.lower() in ("-r", "--redirect-output", "-o", "--output"):
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
        elif not tok.startswith("-") and is_allowed_readonly_input(session, tok) is None:
            if token_looks_like_external_path(tok) or Path(session.work_dir / tok).exists():
                resolve_sandbox_path(session, tok, base_dir=session.work_dir)
    return expanded


def _validate_mkvmerge_args(session: Any, expanded: list[str]) -> list[str]:
    is_identify_only = any(a in ("-J", "-i", "--identify", "-F") for a in expanded)
    has_sandbox_output = False
    skip_prev = ("-F", "--identification-format", "--split", "--link-to-previous", "--link-to-next")
    for i, tok in enumerate(expanded):
        prev = expanded[i - 1] if i > 0 else ""
        if prev in ("-o", "--output"):
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
            has_sandbox_output = True
        elif tok.startswith("--output="):
            resolve_sandbox_path(session, tok.split("=", 1)[1], base_dir=session.work_dir)
            has_sandbox_output = True
        elif not tok.startswith("-") and prev not in skip_prev:
            if is_allowed_readonly_input(session, tok) is None and token_looks_like_external_path(tok):
                resolve_sandbox_path(session, tok, base_dir=session.work_dir)
    if not is_identify_only and not has_sandbox_output:
        raise PermissionError(
            "mkvmerge requires either '-J' (read-only JSON identify) or '-o <sandbox_path>' inside the sandbox."
        )
    return expanded


def _validate_mkvextract_args(session: Any, expanded: list[str]) -> list[str]:
    seen_source_input = False
    for i, tok in enumerate(expanded):
        prev = expanded[i - 1] if i > 0 else ""
        if prev in ("-r", "--redirect-output"):
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
            continue
        m_spec = _MKVEXTRACT_COLON_SPEC_RE.match(tok)
        if m_spec:
            resolve_sandbox_path(session, m_spec.group(2), base_dir=session.work_dir)
            continue
        if tok.startswith("-"):
            if token_looks_like_external_path(tok):
                raise PermissionError(f"Sandbox blocked external path in mkvextract option '{tok}'.")
            continue
        if tok.lower() in _MKVEXTRACT_MODES:
            continue
        if not seen_source_input and (
            is_allowed_readonly_input(session, tok) is not None or str(tok).lower().endswith(".mkv")
        ):
            if is_allowed_readonly_input(session, tok) is None:
                resolve_sandbox_path(session, tok, base_dir=session.work_dir)
            seen_source_input = True
        else:
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
    return expanded


def _validate_subtitle_edit_args(session: Any, expanded: list[str]) -> list[str]:
    has_output_folder = False
    sanitized_se: list[str] = []
    for tok in expanded:
        low_t = tok.lower()
        if low_t.startswith("/outputfolder:"):
            out_dir_raw = tok.split(":", 1)[1]
            safe_out_dir = resolve_sandbox_path(session, out_dir_raw, allow_root=True, base_dir=session.work_dir)
            sanitized_se.append(f"/outputfolder:{safe_out_dir}")
            has_output_folder = True
        elif low_t.startswith("/outputfilename:"):
            out_fn_raw = tok.split(":", 1)[1]
            if token_looks_like_external_path(out_fn_raw) or "/" in out_fn_raw or "\\" in out_fn_raw:
                safe_fn = resolve_sandbox_path(session, out_fn_raw, base_dir=session.work_dir)
                sanitized_se.append(f"/outputfilename:{safe_fn.name}")
            else:
                sanitized_se.append(tok)
        elif tok.startswith("/"):
            if token_looks_like_external_path(tok):
                raise PermissionError(f"Sandbox blocked external path in SubtitleEdit switch '{tok}'.")
            sanitized_se.append(tok)
        else:
            if (token_looks_like_external_path(tok) or "." in tok) and is_allowed_readonly_input(session, tok) is None:
                if Path(tok).suffix:
                    resolve_sandbox_path(session, tok, base_dir=session.work_dir)
            sanitized_se.append(tok)
    if not has_output_folder:
        sanitized_se.append(f"/outputfolder:{session.work_dir}")
    return sanitized_se


def _validate_tesseract_args(session: Any, expanded: list[str]) -> list[str]:
    positional_idx = 0
    val_flags = ("--psm", "--oem", "-l", "-c", "--dpi", "--tessdata-dir", "--user-words", "--user-patterns")
    for i, tok in enumerate(expanded):
        prev = expanded[i - 1] if i > 0 else ""
        if prev in val_flags:
            if prev in ("--user-words", "--user-patterns") and token_looks_like_external_path(tok):
                resolve_sandbox_path(session, tok, base_dir=session.work_dir)
            continue
        if tok.startswith("-"):
            continue
        positional_idx += 1
        if positional_idx == 1:
            if is_allowed_readonly_input(session, tok) is None:
                resolve_sandbox_path(session, tok, base_dir=session.work_dir)
        elif positional_idx == 2:
            if tok.lower() != "stdout":
                resolve_sandbox_path(session, tok, base_dir=session.work_dir)
        elif token_looks_like_external_path(tok):
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
    return expanded


def _validate_generic_tool_args(session: Any, expanded: list[str]) -> list[str]:
    for i, tok in enumerate(expanded):
        prev = expanded[i - 1] if i > 0 else ""
        if prev.lower() in _GENERIC_OUTPUT_FLAGS:
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
        elif "=" in tok and tok.split("=", 1)[0].lower() in _GENERIC_OUTPUT_FLAGS:
            resolve_sandbox_path(session, tok.split("=", 1)[1], base_dir=session.work_dir)
        elif token_looks_like_external_path(tok) and is_allowed_readonly_input(session, tok) is None:
            resolve_sandbox_path(session, tok, base_dir=session.work_dir)
    return expanded


def validate_and_sanitize_media_tool_args(session: Any, tool_id: str, raw_args: list[str]) -> list[str]:
    """Validates CLI args so read-only media files remain input-only and outputs stay sandboxed."""
    tid = tool_id.lower()
    expanded = [expand_media_arg_token(session, a) for a in raw_args]

    for tok in expanded:
        if "\x00" in tok:
            raise PermissionError("Null byte forbidden in tool arguments.")
        if tok.startswith("@") and len(tok) > 1:
            resolve_sandbox_path(session, tok[1:], base_dir=session.work_dir)

    if tid == "ffmpeg":
        return _validate_ffmpeg_args(session, expanded)
    if tid in _READONLY_INSPECT_TOOLS:
        return _validate_readonly_probe_args(session, expanded)
    if tid == "mkvmerge":
        return _validate_mkvmerge_args(session, expanded)
    if tid == "mkvextract":
        return _validate_mkvextract_args(session, expanded)
    if tid == "subtitle_edit":
        return _validate_subtitle_edit_args(session, expanded)
    if tid == "tesseract":
        return _validate_tesseract_args(session, expanded)
    return _validate_generic_tool_args(session, expanded)
