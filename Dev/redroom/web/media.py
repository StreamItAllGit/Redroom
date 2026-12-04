# @module: redroom.web.media
# @purpose: Built-in web media viewer (fMP4 + WebVTT), HTTP 206 streaming, and mobile playlists.
# @depends-on: asyncio, collections, hashlib, hmac, pathlib, subprocess, starlette, redroom.core.config
# @exports: create_media_stream_token, verify_media_stream_token, discover_sidecar_subtitles, srt_to_webvtt
"""Built-in web media viewer, HTTP 206 streamer, and signed playlist endpoints."""

import asyncio
import hashlib
import hmac
import os
import re
import shutil
import subprocess
import time
import urllib.parse
from collections import OrderedDict
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from redroom.core.config import CREATE_NO_WINDOW, RedroomConfig
from redroom.core.prober import MediaProbeResult, Prober
from redroom.web.subpath_proxy import build_prefixed_api_url, resolve_proxy_origin_and_prefix

_SRT_TIMECODE_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})(.*)$"
)

_SUBTITLE_ROLE_ORDER: dict[str, tuple[int, str, str]] = {
    "master.srt": (0, "Master.srt (Verified SDH)", "en"),
    "regular.srt": (1, "Regular.srt (Dialogue)", "en"),
    "auto.srt": (2, "Auto.srt (Embedded / ASR)", "en"),
    "translation.srt": (3, "Translation.srt (English)", "en"),
    "forced.srt": (4, "Forced.srt (Foreign Parts)", "en"),
    "commentary.srt": (5, "Commentary.srt", "en"),
    "jpn.srt": (6, "JPN.srt (Japanese)", "ja"),
    "extra.srt": (7, "Extra.srt", "en"),
}

_PROBE_CACHE: OrderedDict[tuple[str, int, int], MediaProbeResult] = OrderedDict()
_MAX_PROBE_CACHE_ENTRIES = 128
_NVENC_WORKING: bool | None = None


def _folder_scope_hash(folder_path: Path) -> str:
    try:
        resolved = folder_path.resolve()
    except OSError:
        resolved = folder_path
    norm = os.path.normcase(os.path.normpath(str(resolved)))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def create_media_stream_token(
    signing_secret: str,
    folder_path: Path,
    ttl_seconds: int = 21600,
) -> str:
    """Creates a 6-hour HMAC-SHA256 stream token scoped strictly to `folder_path` for external media apps."""
    exp = int(time.time()) + max(60, int(ttl_seconds))
    scope = _folder_scope_hash(folder_path)
    payload = f"{exp}.{scope}"
    sig = hmac.new(signing_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_media_stream_token(
    token: str | None,
    signing_secret: str,
    folder_path: Path | None = None,
) -> bool:
    """Verifies HMAC signature, expiration, and optional exact folder scope of a media stream token."""
    if not token or not signing_secret:
        return False
    parts = token.strip().split(".")
    if len(parts) != 3:
        return False
    exp_s, scope, sig = parts
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    payload = f"{exp_s}.{scope}"
    expected = hmac.new(signing_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    if folder_path is not None:
        expected_scope = _folder_scope_hash(folder_path)
        if not hmac.compare_digest(scope, expected_scope):
            return False
    return True


def is_path_within_allowed_roots(target: Path, config: RedroomConfig) -> bool:
    """Strictly enforces that `target` resides inside one of Redroom's configured media directories."""
    try:
        res_target = target.resolve()
    except OSError:
        return False

    roots = [
        config.source_dir,
        config.staging_dir,
        config.processed_dir,
        config.scratch_dir,
        *config.get_effective_media_libraries(),
    ]
    for r in roots:
        if not r:
            continue
        try:
            res_root = Path(r).resolve()
            if res_target == res_root or res_root in res_target.parents:
                return True
        except OSError:
            continue
    return False


def discover_sidecar_subtitles(mkv_path: Path) -> list[dict[str, Any]]:
    """Discovers and prioritizes all `.srt` sidecar files in `mkv_path.parent`."""
    folder = mkv_path.parent
    if not folder.exists():
        return []

    found: list[tuple[int, str, Path, str, str]] = []
    try:
        for p in folder.iterdir():
            if not p.is_file() or p.suffix.lower() != ".srt":
                continue
            try:
                if p.stat().st_size == 0:
                    continue
            except OSError:
                continue
            lower_name = p.name.lower()
            if lower_name in _SUBTITLE_ROLE_ORDER:
                prio, label, lang = _SUBTITLE_ROLE_ORDER[lower_name]
            else:
                prio = 20
                label = p.name
                lang = "ja" if ("jpn" in lower_name or ".ja." in lower_name) else "en"
            found.append((prio, lower_name, p, label, lang))
    except OSError:
        return []

    found.sort(key=lambda t: (t[0], t[1]))
    results: list[dict[str, Any]] = []
    for idx, (_prio, _lname, path_obj, label, lang) in enumerate(found):
        results.append(
            {
                "index": idx,
                "filename": path_obj.name,
                "path": path_obj,
                "label": label,
                "srclang": lang,
                "default": idx == 0,
            }
        )
    return results


def _parse_tc_to_ms(h: str, m: str, s: str, ms: str) -> int:
    ms_clean = (ms + "000")[:3]
    return ((int(h) * 3600 + int(m) * 60 + int(s)) * 1000) + int(ms_clean)


def _format_vtt_ms(total_ms: int) -> str:
    clamped = max(0, int(total_ms))
    ms = clamped % 1000
    tot_s = clamped // 1000
    s = tot_s % 60
    tot_m = tot_s // 60
    m = tot_m % 60
    h = tot_m // 60
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def srt_to_webvtt(srt_text: str, offset_seconds: float = 0.0) -> str:
    """Converts SubRip (`.srt`) text to W3C `WEBVTT` and shifts timestamps by `-offset_seconds` for synced seeking."""
    cleaned = (srt_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    offset_ms = max(0, round(float(offset_seconds or 0.0) * 1000.0))
    blocks = re.split(r"\n\s*\n", cleaned.strip())
    out_blocks: list[str] = ["WEBVTT", ""]

    for blk in blocks:
        lines = [ln for ln in blk.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        tc_idx = -1
        m_tc = None
        for i, ln in enumerate(lines[:3]):
            m = _SRT_TIMECODE_RE.match(ln)
            if m:
                tc_idx = i
                m_tc = m
                break
        if m_tc is None:
            continue

        start_ms = _parse_tc_to_ms(m_tc.group(1), m_tc.group(2), m_tc.group(3), m_tc.group(4)) - offset_ms
        end_ms = _parse_tc_to_ms(m_tc.group(5), m_tc.group(6), m_tc.group(7), m_tc.group(8)) - offset_ms
        if end_ms <= 0:
            continue
        if start_ms < 0:
            start_ms = 0
        if end_ms <= start_ms:
            end_ms = start_ms + 250

        payload_lines = lines[tc_idx + 1 :]
        if not payload_lines:
            continue
        out_blocks.append(f"{_format_vtt_ms(start_ms)} --> {_format_vtt_ms(end_ms)}")
        out_blocks.extend(payload_lines)
        out_blocks.append("")

    return "\n".join(out_blocks).rstrip() + "\n"


def read_srt_text_resilient(srt_path: Path) -> str:
    """Reads an `.srt` file cleanly across UTF-8, UTF-8-SIG, UTF-16, and Windows-1252 encodings."""
    raw = srt_path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def resolve_media_target(
    orchestrator: Any,
    config: RedroomConfig,
    item_id: str = "",
    variant: str = "0",
    history_rel: str = "",
) -> tuple[Path, str, list[dict[str, Any]]]:
    """Resolves `(target_mkv_path, display_title, variants_list)` safely within allowed media directories."""
    variants: list[dict[str, Any]] = []

    if history_rel:
        allowed_roots = [r for r in [config.processed_dir, *config.get_effective_media_libraries()] if r]
        if not allowed_roots:
            raise ValueError("Processed library directory is not configured.")
        raw_p = Path(history_rel)
        if raw_p.is_absolute():
            cand = raw_p.resolve()
            if not is_path_within_allowed_roots(cand, config):
                raise PermissionError("Requested library path is outside configured media directories.")
        else:
            proc_root = Path(config.processed_dir or allowed_roots[0]).resolve()
            cand = (proc_root / history_rel).resolve()
            try:
                cand.relative_to(proc_root)
            except ValueError as exc:
                raise PermissionError("Requested history path is outside Processed directory.") from exc
        if not cand.exists() or not cand.is_file() or cand.suffix.lower() != ".mkv":
            raise FileNotFoundError(f"Library MKV not found: {history_rel}")
        variants.append({"key": "0", "label": f"Media Library • {cand.stem}", "filename": cand.name, "path": cand})
        return cand, cand.stem, variants

    if not item_id:
        raise ValueError("Either 'item_id' or 'history_rel' must be specified.")

    entry = orchestrator._find_entry_by_id(item_id)
    if entry is None:
        raise FileNotFoundError(f"Queue item '{item_id}' not found.")

    st_item = entry.staged_item
    if st_item is not None:
        if st_item.staged_mkv and st_item.staged_mkv.exists():
            variants.append(
                {
                    "key": "0",
                    "label": f"Staged • {st_item.canonical_stem}",
                    "filename": st_item.staged_mkv.name,
                    "path": st_item.staged_mkv,
                }
            )
        sec_idx = 1
        for sec_dir in st_item.secondary_staged_dirs or []:
            if sec_dir and sec_dir.exists():
                for sec_mkv in sorted(sec_dir.glob("*.mkv")):
                    variants.append(
                        {
                            "key": str(sec_idx),
                            "label": f"Segment #{sec_idx} • {sec_mkv.stem}",
                            "filename": sec_mkv.name,
                            "path": sec_mkv,
                        }
                    )
                    sec_idx += 1

    if entry.source_path and entry.source_path.exists():
        variants.append(
            {
                "key": "source",
                "label": f"Raw Source Rip • {entry.source_path.name}",
                "filename": entry.source_path.name,
                "path": entry.source_path,
            }
        )

    if not variants:
        raise FileNotFoundError(f"No readable MKV files exist on disk for '{entry.source_path.name}'.")

    req_var = (variant or "0").strip()
    chosen = next((v for v in variants if v["key"] == req_var), variants[0])
    target_mkv: Path = chosen["path"]

    if not is_path_within_allowed_roots(target_mkv, config):
        raise PermissionError("Target MKV resides outside configured Redroom media roots.")

    disp_title = st_item.canonical_stem if (st_item is not None and chosen["key"] != "source") else target_mkv.stem
    return target_mkv, disp_title, variants


def probe_cached(config: RedroomConfig, mkv_path: Path) -> MediaProbeResult:
    """Probes `mkv_path` with in-memory `(path, mtime_ns, size)` caching for instant viewer metadata & seeks."""
    st = mkv_path.stat()
    cache_key = (os.path.normcase(str(mkv_path)), int(st.st_mtime_ns), int(st.st_size))
    cached = _PROBE_CACHE.get(cache_key)
    if cached is not None:
        _PROBE_CACHE.move_to_end(cache_key)
        return cached
    try:
        res = Prober(config).probe(mkv_path)
    except Exception:
        return MediaProbeResult(path=mkv_path, filename=mkv_path.name, size_bytes=int(st.st_size), duration_seconds=0.0)
    _PROBE_CACHE[cache_key] = res
    while len(_PROBE_CACHE) > _MAX_PROBE_CACHE_ENTRIES:
        _PROBE_CACHE.popitem(last=False)
    return res


def detect_local_media_player() -> dict[str, Any]:
    """Detects the best installed desktop media player on the Windows host (VLC, mpv, PotPlayer, MPC-HC/BE)."""
    env_override = (os.environ.get("REDROOM_PLAYER_EXE") or "").strip()
    if env_override and Path(env_override).exists():
        low_name = Path(env_override).stem.lower()
        kind = (
            "vlc"
            if "vlc" in low_name
            else (
                "mpv"
                if "mpv" in low_name
                else ("potplayer" if "pot" in low_name else ("mpc" if "mpc" in low_name else "custom"))
            )
        )
        return {"found": True, "name": Path(env_override).stem, "kind": kind, "exe": env_override}

    local_programs = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "Programs"
    candidates = [
        (
            "VLC Media Player",
            "vlc",
            [
                r"C:\Program Files\VideoLAN\VLC\vlc.exe",
                r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe",
                str(local_programs / "VideoLAN" / "VLC" / "vlc.exe"),
            ],
        ),
        (
            "mpv",
            "mpv",
            [
                r"C:\Program Files\mpv\mpv.exe",
                str(local_programs / "mpv" / "mpv.exe"),
            ],
        ),
        (
            "PotPlayer",
            "potplayer",
            [
                r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
                r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
            ],
        ),
        (
            "MPC-HC",
            "mpc",
            [
                r"C:\Program Files\MPC-HC\mpc-hc64.exe",
                r"C:\Program Files (x86)\MPC-HC\mpc-hc.exe",
            ],
        ),
        (
            "MPC-BE",
            "mpc",
            [
                r"C:\Program Files\MPC-BE x64\mpc-be64.exe",
            ],
        ),
    ]
    for friendly, kind, paths in candidates:
        for p in paths:
            if Path(p).exists():
                return {"found": True, "name": friendly, "kind": kind, "exe": p}
        which_hit = shutil.which(kind)
        if which_hit:
            return {"found": True, "name": friendly, "kind": kind, "exe": which_hit}

    return {"found": os.name == "nt", "name": "Windows Default Media Player", "kind": "shell", "exe": ""}


def launch_local_media_player(
    mkv_path: Path,
    subtitles: list[dict[str, Any]],
    active_sub_name: str = "",
    start_seconds: float = 0.0,
) -> dict[str, Any]:
    """Launches `mkv_path` in the workstation's local media player with all sidecar `.srt` files auto-imported."""
    player = detect_local_media_player()
    sub_paths: list[Path] = [s["path"] for s in subtitles if isinstance(s.get("path"), Path) and s["path"].exists()]
    primary_sub: Path | None = None
    if active_sub_name and active_sub_name.lower() != "off":
        primary_sub = next((p for p in sub_paths if p.name.lower() == active_sub_name.lower()), None)
    if primary_sub is None and sub_paths and active_sub_name.lower() != "off":
        primary_sub = sub_paths[0]

    extra_subs = [p for p in sub_paths if primary_sub is not None and p != primary_sub]
    kind = player["kind"]
    exe = player["exe"]
    start_int = max(0, int(float(start_seconds or 0.0)))

    if kind == "vlc" and exe:
        cmd = [exe, str(mkv_path)]
        if primary_sub is not None:
            cmd.append(f"--sub-file={primary_sub}")
        if extra_subs:
            slaves = "#".join(p.resolve().as_uri() for p in extra_subs)
            cmd.append(f"--input-slave={slaves}")
        if start_int > 1:
            cmd.append(f"--start-time={start_int}")
        subprocess.Popen(cmd, close_fds=True)
        return {
            "ok": True,
            "player": player["name"],
            "subtitles_loaded": [p.name for p in ([primary_sub] if primary_sub else []) + extra_subs],
        }

    if kind == "mpv" and exe:
        cmd = [exe, str(mkv_path)]
        ordered_subs = ([primary_sub] if primary_sub else []) + extra_subs
        if ordered_subs:
            sep = ";" if os.name == "nt" else ":"
            cmd.append(f"--sub-files={sep.join(str(p) for p in ordered_subs)}")
        if start_int > 1:
            cmd.append(f"--start={start_int}")
        subprocess.Popen(cmd, close_fds=True)
        return {
            "ok": True,
            "player": player["name"],
            "subtitles_loaded": [p.name for p in ordered_subs],
        }

    if kind in ("potplayer", "mpc") and exe:
        cmd = [exe, str(mkv_path)]
        if primary_sub is not None:
            cmd.extend(["/sub", str(primary_sub)])
        subprocess.Popen(cmd, close_fds=True)
        return {
            "ok": True,
            "player": player["name"],
            "subtitles_loaded": [primary_sub.name] if primary_sub else [],
        }

    if os.name == "nt":
        os.startfile(str(mkv_path))  # type: ignore[attr-defined]
        return {"ok": True, "player": player["name"], "subtitles_loaded": []}

    return {"ok": False, "error": "No local desktop media player detected on host."}


def build_media_info_payload(
    request: Request,
    orchestrator: Any,
    config: RedroomConfig,
    signing_secret: str,
    item_id: str = "",
    variant: str = "0",
    history_rel: str = "",
) -> dict[str, Any]:
    """Builds complete metadata, auto-discovered sidecar subtitles, and device launch URLs for the viewer."""
    target_mkv, disp_title, variants = resolve_media_target(
        orchestrator=orchestrator,
        config=config,
        item_id=item_id,
        variant=variant,
        history_rel=history_rel,
    )
    probe = probe_cached(config, target_mkv)
    subs = discover_sidecar_subtitles(target_mkv)
    st_tok = create_media_stream_token(signing_secret, target_mkv.parent)

    # Construct base origin + sanitized reverse-proxy prefix (localhost, LAN IP, Tailscale HTTPS, or /app/redroom)
    scheme, origin, proxy_prefix = resolve_proxy_origin_and_prefix(request, fallback_port=config.web_port)

    chosen_variant = next((v["key"] for v in variants if v["path"] == target_mkv), variant or "0")
    q_target: dict[str, str] = {}
    if history_rel:
        q_target["history_rel"] = history_rel
    else:
        q_target["item_id"] = item_id
        q_target["variant"] = chosen_variant

    base_qs = urllib.parse.urlencode({**q_target, "st": st_tok})
    safe_fn = urllib.parse.quote(target_mkv.name)
    raw_url = build_prefixed_api_url(origin, proxy_prefix, f"/api/v1/media/raw/{safe_fn}", base_qs)
    stream_base_url = build_prefixed_api_url(origin, proxy_prefix, "/api/v1/media/stream", base_qs)
    playlist_m3u_url = build_prefixed_api_url(origin, proxy_prefix, "/api/v1/media/playlist.m3u", base_qs)

    sub_entries: list[dict[str, Any]] = []
    for s in subs:
        sub_qs_vtt = urllib.parse.urlencode({**q_target, "name": s["filename"], "format": "vtt", "st": st_tok})
        sub_qs_srt = urllib.parse.urlencode({**q_target, "name": s["filename"], "format": "srt", "st": st_tok})
        sub_entries.append(
            {
                "index": s["index"],
                "filename": s["filename"],
                "label": s["label"],
                "srclang": s["srclang"],
                "default": s["default"],
                "vtt_base_url": build_prefixed_api_url(origin, proxy_prefix, "/api/v1/media/subtitles", sub_qs_vtt),
                "srt_url": build_prefixed_api_url(origin, proxy_prefix, "/api/v1/media/subtitles", sub_qs_srt),
            }
        )

    primary_srt_url = sub_entries[0]["srt_url"] if sub_entries else ""
    vlc_ios_params = {"url": raw_url}
    if primary_srt_url:
        vlc_ios_params["sub"] = primary_srt_url
    vlc_ios_url = "vlc-x-callback://x-callback-url/stream?" + urllib.parse.urlencode(vlc_ios_params)

    # Android VLC Intent URI (auto-loads `S.subtitles_location` when present!)
    raw_no_scheme = raw_url.split("://", 1)[-1]
    intent_extras = [
        f"scheme={scheme}",
        "package=org.videolan.vlc",
        "type=video/x-matroska",
        f"S.title={urllib.parse.quote(disp_title)}",
    ]
    if primary_srt_url:
        intent_extras.append(f"S.subtitles_location={urllib.parse.quote(primary_srt_url, safe='')}")
    vlc_android_intent_url = f"intent://{raw_no_scheme}#Intent;{';'.join(intent_extras)};end"

    v_track = probe.video_tracks[0] if probe.video_tracks else None
    v_codec = (v_track.codec or "").lower() if v_track else "unknown"
    can_direct_remux = any(k in v_codec for k in ("h264", "avc"))

    audio_list = []
    for idx_a, a_tr in enumerate(probe.audio_tracks):
        parts = [f"#{idx_a + 1}"]
        if a_tr.language:
            parts.append(a_tr.language.upper())
        if a_tr.codec:
            parts.append(a_tr.codec.upper())
        if a_tr.channels:
            parts.append(f"{a_tr.channels}ch")
        t_name = getattr(a_tr, "track_name", "") or ""
        if t_name:
            parts.append(t_name)
        audio_list.append(
            {
                "index": idx_a,
                "track_id": a_tr.id,
                "codec": a_tr.codec,
                "language": a_tr.language or "und",
                "channels": a_tr.channels or 2,
                "label": " • ".join(parts),
            }
        )

    duration_sec = float(probe.duration_seconds or 0.0)
    if duration_sec <= 0.0 and item_id:
        entry_lookup = orchestrator._find_entry_by_id(item_id)
        if entry_lookup is not None and entry_lookup.staged_item is not None:
            duration_sec = float(entry_lookup.staged_item.runtime_seconds or 0.0)

    chapter_seconds: list[float] = []
    for ch in probe.chapters or []:
        if hasattr(ch, "start_time_ms"):
            chapter_seconds.append(round(float(ch.start_time_ms) / 1000.0, 2))
        elif isinstance(ch, (int, float)):
            chapter_seconds.append(round(float(ch), 2))

    auth_info = getattr(request.state, "auth", None) or {}
    is_local_client = bool(auth_info.get("is_localhost"))
    local_player = detect_local_media_player() if is_local_client else {"found": False, "name": "", "kind": ""}

    return {
        "ok": True,
        "title": disp_title,
        "filename": target_mkv.name,
        "folder": str(target_mkv.parent),
        "size_bytes": probe.size_bytes,
        "size_gb": round(probe.size_bytes / (1024**3), 2),
        "duration_seconds": round(duration_sec, 2),
        "selected_variant": chosen_variant,
        "variants": [{"key": v["key"], "label": v["label"], "filename": v["filename"]} for v in variants],
        "video": {
            "codec": v_track.codec if v_track else "unknown",
            "width": v_track.width if v_track else 0,
            "height": v_track.height if v_track else 0,
            "stream_mode": "Direct H.264 Remux" if can_direct_remux else "Live H.264 Stream",
        },
        "audio_tracks": audio_list,
        "chapters": chapter_seconds,
        "subtitles": sub_entries,
        "launch": {
            "stream_base_url": stream_base_url,
            "raw_url": raw_url,
            "playlist_m3u_url": playlist_m3u_url,
            "vlc_ios_url": vlc_ios_url,
            "vlc_android_intent_url": vlc_android_intent_url,
            "can_launch_local": bool(is_local_client and local_player.get("found")),
            "local_player_name": local_player.get("name") or "Local Player",
        },
    }


def _resolve_ffmpeg_exe(config: RedroomConfig) -> str:
    cand = config.ffmpeg_path or "ffmpeg"
    if Path(cand).exists():
        return cand
    found = shutil.which(cand) or shutil.which("ffmpeg")
    return found or "ffmpeg"


def _build_ffmpeg_fmp4_args(
    ffmpeg_exe: str,
    mkv_path: Path,
    start_seconds: float,
    audio_idx: int,
    has_audio: bool,
    can_copy_video: bool,
    use_nvenc: bool,
) -> list[str]:
    cmd: list[str] = [ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start_seconds > 0.05:
        cmd.extend(["-ss", f"{start_seconds:.3f}"])
    cmd.extend(["-i", str(mkv_path), "-map", "0:v:0"])
    if has_audio:
        cmd.extend(["-map", f"0:a:{max(0, int(audio_idx))}?"])
    cmd.extend(["-sn", "-dn"])

    if can_copy_video:
        cmd.extend(["-c:v", "copy"])
    elif use_nvenc:
        cmd.extend(
            [
                "-c:v",
                "h264_nvenc",
                "-preset",
                "p2",
                "-cq",
                "24",
                "-pix_fmt",
                "yuv420p",
                "-vf",
                "scale=trunc(min(1920\\,iw)/2)*2:trunc(ow/dar/2)*2",
                "-g",
                "48",
            ]
        )
    else:
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-vf",
                "scale=trunc(min(1920\\,iw)/2)*2:trunc(ow/dar/2)*2",
                "-g",
                "48",
            ]
        )

    if has_audio:
        cmd.extend(["-c:a", "aac", "-ac", "2", "-b:a", "192k"])

    cmd.extend(
        [
            "-movflags",
            "frag_keyframe+empty_moov+default_base_moof",
            "-f",
            "mp4",
            "pipe:1",
        ]
    )
    return cmd


async def stream_fmp4_response(
    config: RedroomConfig,
    mkv_path: Path,
    start_seconds: float = 0.0,
    audio_idx: int = 0,
    force_transcode: bool = False,
) -> Response:
    """Streams `mkv_path` as HTML5 Fragmented MP4 (H.264 remux or NVENC/libx264 transcode)."""
    global _NVENC_WORKING
    probe = await asyncio.to_thread(probe_cached, config, mkv_path)
    v_track = probe.video_tracks[0] if probe.video_tracks else None
    v_codec = ((v_track.codec or "").lower()) if v_track else ""
    can_copy_video = (not force_transcode) and any(k in v_codec for k in ("h264", "avc"))
    has_audio = len(probe.audio_tracks) > 0
    ffmpeg_exe = _resolve_ffmpeg_exe(config)
    flags = CREATE_NO_WINDOW if os.name == "nt" else 0

    async def _spawn_and_prime(use_nvenc: bool):
        args = _build_ffmpeg_fmp4_args(
            ffmpeg_exe=ffmpeg_exe,
            mkv_path=mkv_path,
            start_seconds=start_seconds,
            audio_idx=audio_idx,
            has_audio=has_audio,
            can_copy_video=can_copy_video,
            use_nvenc=use_nvenc,
        )
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=flags,
        )
        assert proc.stdout is not None
        first_chunk = await proc.stdout.read(32768)
        return proc, first_chunk

    proc = None
    first_chunk = b""
    if not can_copy_video and _NVENC_WORKING is not False:
        proc, first_chunk = await _spawn_and_prime(use_nvenc=True)
        if first_chunk:
            _NVENC_WORKING = True
        else:
            _NVENC_WORKING = False
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            proc = None

    if proc is None:
        proc, first_chunk = await _spawn_and_prime(use_nvenc=False)

    # If `-c:v copy` failed on an unusual H.264 bitstream (e.g. Annex-B / non-MP4 profile), fall back to transcode!
    if not first_chunk and can_copy_video:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        can_copy_video = False
        proc, first_chunk = await _spawn_and_prime(use_nvenc=bool(_NVENC_WORKING))
        if not first_chunk and _NVENC_WORKING:
            _NVENC_WORKING = False
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            proc, first_chunk = await _spawn_and_prime(use_nvenc=False)

    if not first_chunk:
        err_bytes = b""
        if proc and proc.stderr:
            try:
                err_bytes = await proc.stderr.read()
            except Exception:
                pass
        if proc:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        err_msg = err_bytes.decode("utf-8", errors="replace").strip()[:300] or "ffmpeg produced no MP4 output"
        return JSONResponse({"ok": False, "error": f"Media stream initialization failed: {err_msg}"}, status_code=500)

    async def _chunk_gen() -> AsyncIterator[bytes]:
        try:
            yield first_chunk
            assert proc is not None and proc.stdout is not None
            while True:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.5)
                except Exception:
                    pass

    headers = {
        "Cache-Control": "no-store",
        "X-Redroom-Stream-Mode": "remux" if can_copy_video else ("nvenc" if _NVENC_WORKING else "x264"),
    }
    return StreamingResponse(_chunk_gen(), media_type="video/mp4", headers=headers)


async def serve_byte_range_file(
    request: Request,
    file_path: Path,
    content_type: str = "video/x-matroska",
    inline_filename: str | None = None,
) -> Response:
    """Serves `file_path` with RFC 9110 `HTTP 206 Partial Content` byte-range seeking for VLC / Infuse / mpv."""
    total_size = int(file_path.stat().st_size)
    range_hdr = (request.headers.get("range") or "").strip()
    disp_name = (inline_filename or file_path.name).replace('"', "'")
    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f'inline; filename="{disp_name}"',
        "Cache-Control": "no-store",
    }

    start = 0
    end = max(0, total_size - 1)
    status_code = 200

    if range_hdr.lower().startswith("bytes=") and total_size > 0:
        spec = range_hdr[6:].split(",")[0].strip()
        if "-" in spec:
            s_part, e_part = spec.split("-", 1)
            try:
                if s_part == "":
                    # Suffix byte range: `bytes=-500`
                    suffix_len = int(e_part)
                    start = max(0, total_size - suffix_len)
                    end = total_size - 1
                else:
                    start = int(s_part)
                    end = int(e_part) if e_part else (total_size - 1)
            except ValueError:
                return Response(status_code=416, headers={**base_headers, "Content-Range": f"bytes */{total_size}"})

            if start < 0 or start >= total_size or end < start:
                return Response(status_code=416, headers={**base_headers, "Content-Range": f"bytes */{total_size}"})
            end = min(end, total_size - 1)
            status_code = 206

    content_length = (end - start + 1) if total_size > 0 else 0
    resp_headers = {
        **base_headers,
        "Content-Length": str(content_length),
    }
    if status_code == 206:
        resp_headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"

    if request.method.upper() == "HEAD":
        return Response(status_code=status_code, media_type=content_type, headers=resp_headers)

    async def _file_reader() -> AsyncIterator[bytes]:
        with open(file_path, "rb") as f:
            f.seek(start)
            remaining = content_length
            while remaining > 0:
                to_read = min(262144, remaining)
                chunk = await asyncio.to_thread(f.read, to_read)
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        _file_reader(),
        status_code=status_code,
        media_type=content_type,
        headers=resp_headers,
    )


def build_m3u_playlist(
    title: str,
    duration_seconds: float,
    raw_video_url: str,
    subtitle_srt_url: str = "",
) -> str:
    """Generates a UTF-8 `.m3u` stream launcher bundling the signed video URL and active `.srt` subtitle URL."""
    dur_int = max(-1, round(float(duration_seconds or 0.0))) or -1
    safe_title = (title or "Redroom Preview").replace("\r", " ").replace("\n", " ")
    lines = [
        "#EXTM3U",
        f"#EXTINF:{dur_int},{safe_title}",
    ]
    if subtitle_srt_url:
        lines.append(f"#EXTVLCOPT:sub-file={subtitle_srt_url}")
    lines.append(raw_video_url)
    return "\n".join(lines) + "\n"
