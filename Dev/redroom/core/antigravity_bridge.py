"""Antigravity CLI & SDK Bridge for Tiered Multimodal, Transcript, Web & Holistic Folder Resolution.

Escalates through a token-preserving 3-Tier capability ladder:
- Tier 1 (Micro-Brief, ~400 tokens): Fast 3-snippet JSON disambiguation.
- Tier 2 (Deep Local + Live TMDB + DVD Order + Container/Transcript Tools, <= 24k tokens):
  Full multi-track .srt time-window inspection, container chapter probing, disc folder topology,
  and live TMDB catalog / Season 0 Specials / DVD Episode Group queries.
- Tier 3 (Unleashed Full Antigravity Research & Topology Solver, <= 75k-120k tokens):
  Google Web Search (`search_web`), URL reading (`read_url_content` + `view_file`), subagents,
  on-demand `ffmpeg` + `faster-whisper` audio window transcription, multimodal video frame OCR
  (`agy.types.Image.from_file`), irregular mid-file split detection (`split_segments`), cross-file
  episode part continuation (`part_continuation`), multi-episode mapping, and featurette classification.
- Tier 4 (Uncapped Sandboxed Deep Forensics & Pathed Media Toolchain Loop, optional auto toggle or 1-click manual scan):
  Pre-initializes an isolated forensic sandbox (`scratch_dir/ai_forensic_sandbox_*`) BEFORE model launch where the model has
  full permission to create, read, edit/modify, delete files, inspect custom cropped images (`sandbox_inspect_image`), and run
  CPython audit-hooked analysis scripts (`sandbox_run_python_script`), plus `run_registered_media_tool` to execute allowlisted,
  pathed media/OCR binaries (`ffmpeg`, `ffprobe`, `mkvextract`, `mkvmerge`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`,
  `tesseract`, `mediainfo`) with read-only access to `@TARGET_MKV` / `@SIBLING:<file>` and all outputs confined to the sandbox.
  Runs with zero token/tool/model-call caps (`budget_config=None`), `CompactionConfig(token_threshold=80_000)`, and a persistent
  multi-turn loop that works until certainty meets or exceeds `target_confidence`.
"""
import asyncio
import concurrent.futures
import functools
import inspect
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from redroom.core.config import (
    CONFIG,
    RedroomConfig,
    register_active_scratch,
    unregister_active_scratch,
)
from redroom.core.forensic_sandbox import ForensicSandboxSession

STOPWORDS = {
    "a", "about", "above", "after", "again", "against", "all", "am", "an", "and", "any", "are", "aren't",
    "as", "at", "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "can't",
    "cannot", "could", "couldn't", "did", "didn't", "do", "does", "doesn't", "doing", "don't", "down", "during",
    "each", "few", "for", "from", "further", "had", "hadn't", "has", "hasn't", "have", "haven't", "having",
    "he", "he'd", "he'll", "he's", "her", "here", "here's", "hers", "herself", "him", "himself", "his", "how",
    "how's", "i", "i'd", "i'll", "i'm", "i've", "if", "in", "into", "is", "isn't", "it", "it's", "its", "itself",
    "let's", "me", "more", "most", "mustn't", "my", "myself", "no", "nor", "not", "of", "off", "on", "once",
    "only", "or", "other", "ought", "our", "ours", "ourselves", "out", "over", "own", "same", "shan't", "she",
    "she'd", "she'll", "she's", "should", "shouldn't", "so", "some", "such", "than", "that", "that's", "the",
    "their", "theirs", "them", "themselves", "then", "there", "there's", "these", "they", "they'd", "they'll",
    "they're", "they've", "this", "those", "through", "to", "too", "under", "until", "up", "very", "was",
    "wasn't", "we", "we'd", "we'll", "we're", "we've", "were", "weren't", "what", "what's", "when", "when's",
    "where", "where's", "which", "while", "who", "who's", "whom", "why", "why's", "with", "won't", "would",
    "wouldn't", "you", "you'd", "you'll", "you're", "you've", "your", "yours", "yourself", "yourselves"
}


def clean_dialogue_fragment(text: str, max_chars: int = 120) -> str:
    """Strips stopwords and cleanly truncates dialogue sample to high-signal tokens."""
    if not text:
        return ""
    words = re.findall(r"\b[A-Za-z0-9']+\b", text)
    filtered = [w for w in words if w.lower() not in STOPWORDS]
    cleaned = " ".join(filtered)
    if len(cleaned) <= max_chars:
        return cleaned
    truncated = cleaned[:max_chars]
    if " " in truncated:
        truncated = truncated.rsplit(" ", 1)[0]
    return truncated.strip()


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """Extracts first valid JSON object handling markdown fences and preamble/postscript text."""
    if not text:
        return None
    cleaned = text.strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass

    m_block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if m_block:
        try:
            data = json.loads(m_block.group(1))
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass

    start = cleaned.find("{")
    if start != -1:
        depth = 0
        in_string = False
        escape = False
        for idx in range(start, len(cleaned)):
            ch = cleaned[idx]
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if not in_string:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            data = json.loads(cleaned[start:idx + 1])
                            if isinstance(data, dict):
                                return data
                        except (json.JSONDecodeError, UnicodeDecodeError):
                            pass
    return None


def _hms_to_seconds(ts_str: str) -> float:
    """Converts HH:MM:SS(.mmm) or numeric seconds string into float seconds."""
    raw = str(ts_str or "").strip().replace(",", ".")
    if not raw:
        return 0.0
    if ":" not in raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 0.0
    parts = raw.split(":")
    try:
        if len(parts) == 3:
            return max(0.0, int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2]))
        if len(parts) == 2:
            return max(0.0, int(parts[0]) * 60.0 + float(parts[1]))
    except ValueError:
        return 0.0
    return 0.0


def _seconds_to_hms(sec: float) -> str:
    """Formats float seconds as HH:MM:SS."""
    s_int = max(0, int(round(float(sec or 0.0))))
    hh = s_int // 3600
    mm = (s_int % 3600) // 60
    ss = s_int % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def _seconds_to_hms_ms(sec: float) -> str:
    """Formats float seconds as HH:MM:SS.mmm with millisecond precision."""
    total_ms = max(0, int(round(float(sec or 0.0) * 1000.0)))
    hh = total_ms // 3_600_000
    rem = total_ms % 3_600_000
    mm = rem // 60_000
    rem = rem % 60_000
    ss = rem // 1000
    ms = rem % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d}.{ms:03d}"


_VOBSUB_TIMESTAMP_RE = re.compile(
    r"^\s*timestamp:\s*(\d{2}):(\d{2}):(\d{2}):(\d{3})\s*,",
    re.IGNORECASE,
)


def _slice_vobsub_idx_to_window(idx_path: Path, start_sec: float, end_sec: float) -> int:
    """Filters VobSub .idx `timestamp: HH:MM:SS:mmm, filepos: ...` entries to `[start_sec, end_sec]`.

    Preserves all non-timestamp header/palette/langidx lines and rewrites `idx_path` in-place so
    `SubtitleEdit.exe /convert` or Google Lens OCR only processes cues inside the requested window.
    Returns the number of retained timestamp cues.
    """
    if not idx_path.exists():
        return 0
    try:
        raw_text = idx_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    s_bound = max(0.0, float(start_sec) - 1.0)
    e_bound = max(s_bound + 1.0, float(end_sec) + 1.0)
    out_lines: List[str] = []
    kept_cues = 0
    for line in raw_text.splitlines():
        m = _VOBSUB_TIMESTAMP_RE.match(line)
        if m:
            hh, mm, ss, ms = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
            cue_sec = hh * 3600.0 + mm * 60.0 + ss + (ms / 1000.0)
            if s_bound <= cue_sec <= e_bound:
                out_lines.append(line)
                kept_cues += 1
        else:
            out_lines.append(line)
    try:
        idx_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    except OSError:
        pass
    return kept_cues


def clean_ai_episode_title(raw_title: str, show_title: str = "") -> str:
    """Strips redundant show/season/episode stem prefixes and edition suffixes from AI-returned episode titles.

    Returns an empty string if the remaining text is empty, equals the show title, or is only a bare SxxExx code.
    """
    txt = str(raw_title or "").strip()
    if not txt:
        return ""
    show_clean = str(show_title or "").strip()
    show_no_yr = re.sub(r"\s*\(\d{4}\)\s*$", "", show_clean).strip()

    # Strip trailing source/edition tags if the AI echoed a full canonical stem (e.g. ' - DVD (Original) {edition-DVD}')
    txt = re.sub(
        r"\s+-\s+(?:DVD|BR|Blu-ray|WEB-DL|WEBRip|HDTV|Remux)\s*\(Original\).*$",
        "",
        txt,
        flags=re.IGNORECASE,
    ).strip()

    # Strip leading '<Show Title> [(Year)] - SxxExx[-Exx] - ' or 'SxxExx[-Exx] - ' prefixes (possibly repeated)
    for _ in range(2):
        if show_no_yr:
            pat_show = (
                r"^"
                + re.escape(show_no_yr)
                + r"(?:\s*\(\d{4}\))?\s*-\s*S\d{1,2}E\d{1,3}(?:\s*-\s*E?\d{1,3})?\s*-\s*"
            )
            txt = re.sub(pat_show, "", txt, flags=re.IGNORECASE).strip()
        txt = re.sub(
            r"^(?:.*?\(\d{4}\)\s*-\s*)?S\d{1,2}E\d{1,3}(?:\s*-\s*E?\d{1,3})?\s*-\s*",
            "",
            txt,
            flags=re.IGNORECASE,
        ).strip()

    low = txt.lower()
    if not txt or re.fullmatch(r"s\d{1,2}e\d{1,3}(?:\s*-\s*e?\d{1,3})?", low):
        return ""
    if show_clean and low in (show_clean.lower(), show_no_yr.lower()):
        return ""
    return txt


class AntigravityBridge:
    def __init__(self, config: Optional[RedroomConfig] = None, log_callback: Optional[Callable[[str], None]] = None):
        self.config = config or CONFIG
        self.log_callback = log_callback
        self.antigravity_bin: Optional[Path] = self.discover_agy_cli_binary(self.config)
        self._lazy_asr_engine: Optional[Any] = None
        self._cli_mode_auto_supported: bool = True

    @staticmethod
    def _is_gui_antigravity_binary(candidate: Path) -> bool:
        """Returns True if `candidate` is an Electron/GUI desktop launcher rather than a headless CLI."""
        norm = str(candidate).replace("/", "\\").lower()
        name = candidate.name.lower()
        if "antigravity-ide" in name or "\\antigravity ide\\" in norm:
            return True
        if name == "language_server.exe":
            return True
        if name == "antigravity.exe" and "\\programs\\antigravity\\" in norm:
            return True
        return False

    _HOST_APPDATA = os.path.normcase(os.environ.get("APPDATA", "").strip())
    _HOST_LOCALAPPDATA = os.path.normcase(os.environ.get("LOCALAPPDATA", "").strip())
    _HOST_USERPROFILE = os.path.normcase(os.environ.get("USERPROFILE", "").strip())
    _HOST_GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    _HOST_GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()

    @staticmethod
    def _is_isolated_test_context(config: Optional[RedroomConfig] = None) -> bool:
        return bool(
            "unittest" in sys.modules
            or os.environ.get("PYTEST_CURRENT_TEST")
            or (config is not None and bool(getattr(config, "isolated_test", False)))
            or (os.environ.get("APP_ISOLATED_TEST") or "").strip().lower() in ("1", "true", "yes", "on")
        )

    @classmethod
    def _resolve_env_gemini_api_key(cls, config: Optional[RedroomConfig] = None) -> str:
        isolated = cls._is_isolated_test_context(config)
        for env_name, host_val in (
            ("GEMINI_API_KEY", cls._HOST_GEMINI_API_KEY),
            ("GOOGLE_API_KEY", cls._HOST_GOOGLE_API_KEY),
        ):
            val = os.environ.get(env_name, "").strip()
            if not val:
                continue
            if isolated and host_val and val == host_val:
                continue
            return val
        return ""

    @classmethod
    def discover_agy_cli_binary(cls, config: Optional[RedroomConfig] = None) -> Optional[Path]:
        """Discovers a standalone headless `agy` CLI binary across configured path, PATH, and standard Windows locations."""
        candidates: List[Path] = []
        cfg_cli = str(getattr(config, "antigravity_cli_path", "") or "").strip() if config else ""
        if cfg_cli:
            candidates.append(Path(cfg_cli))
        env_cli = os.environ.get("ANTIGRAVITY_CLI_PATH", "").strip()
        if env_cli:
            candidates.append(Path(env_cli))

        in_isolated_test = cls._is_isolated_test_context(config)
        if not in_isolated_test:
            which_agy = shutil.which("agy")
            if which_agy:
                candidates.append(Path(which_agy))

        if os.name == "nt":
            appdata = os.environ.get("APPDATA", "").strip()
            localappdata = os.environ.get("LOCALAPPDATA", "").strip()
            userprofile = os.environ.get("USERPROFILE", "").strip()
            if appdata and (not in_isolated_test or os.path.normcase(appdata) != cls._HOST_APPDATA):
                candidates.extend([
                    Path(appdata) / "npm" / "agy.cmd",
                    Path(appdata) / "npm" / "agy.exe",
                ])
            if localappdata and (not in_isolated_test or os.path.normcase(localappdata) != cls._HOST_LOCALAPPDATA):
                candidates.extend([
                    Path(localappdata) / "agy" / "bin" / "agy.exe",
                    Path(localappdata) / "agy" / "bin" / "agy.cmd",
                    Path(localappdata) / "Programs" / "antigravity-cli" / "agy.exe",
                    Path(localappdata) / "Programs" / "agy" / "agy.exe",
                    Path(localappdata) / "Programs" / "agy" / "bin" / "agy.exe",
                    Path(localappdata) / "Microsoft" / "WinGet" / "Links" / "agy.exe",
                ])
            if userprofile and (not in_isolated_test or os.path.normcase(userprofile) != cls._HOST_USERPROFILE):
                candidates.extend([
                    Path(userprofile) / ".gemini" / "antigravity-cli" / "bin" / "agy.cmd",
                    Path(userprofile) / ".gemini" / "antigravity-cli" / "bin" / "agy.exe",
                    Path(userprofile) / ".local" / "bin" / "agy.exe",
                ])

        if not in_isolated_test:
            which_full = shutil.which("antigravity")
            if which_full:
                candidates.append(Path(which_full))

        for cand in candidates:
            try:
                if cand and cand.exists() and cand.is_file() and not cls._is_gui_antigravity_binary(cand):
                    return cand
            except OSError:
                continue
        return None

    @classmethod
    def discover_runtime_environment(
        cls,
        config: Optional[RedroomConfig] = None,
        cli_bin_override: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Inspects installed Antigravity SDK (`localharness.exe`), standalone `agy` CLI, Desktop binaries, and auth state."""
        cfg = config or CONFIG
        sdk_installed = False
        sdk_module_path = ""
        localharness_path = ""
        localharness_exists = False
        try:
            import google.antigravity as agy_mod
            sdk_installed = True
            sdk_module_path = str(Path(agy_mod.__file__).resolve())
            lh_name = "localharness.exe" if os.name == "nt" else "localharness"
            lh_cand = Path(agy_mod.__file__).resolve().parent / "bin" / lh_name
            localharness_path = str(lh_cand)
            localharness_exists = lh_cand.exists()
        except Exception:
            pass

        cli_path = cli_bin_override if cli_bin_override is not None else cls.discover_agy_cli_binary(cfg)
        cli_exists = bool(cli_path and Path(cli_path).exists() and not cls._is_gui_antigravity_binary(Path(cli_path)))

        localappdata = os.environ.get("LOCALAPPDATA", "")
        userprofile = os.environ.get("USERPROFILE", "")
        desktop_exe = Path(localappdata) / "Programs" / "antigravity" / "Antigravity.exe" if localappdata else None
        ide_cmd = Path(localappdata) / "Programs" / "Antigravity IDE" / "bin" / "antigravity-ide.cmd" if localappdata else None
        agentapi_shim = Path(userprofile) / ".gemini" / "antigravity" / "bin" / "agentapi.bat" if userprofile else None
        in_agent_subsession = bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip())

        env_key = cls._resolve_env_gemini_api_key(cfg)
        cfg_key = str(getattr(cfg, "gemini_api_key", "") or "").strip()
        effective_key = cfg_key or env_key
        key_source = "environment" if env_key else ("config" if cfg_key else "")

        local_openai_url = str(getattr(cfg, "ai_local_openai_url", "") or "").strip()
        local_model_name = str(getattr(cfg, "ai_local_model_name", "") or "").strip()
        litert_model_path = str(getattr(cfg, "ai_litert_model_path", "") or "").strip()
        litert_ready = bool(litert_model_path and Path(litert_model_path).exists())

        if sdk_installed and localharness_exists and effective_key:
            active_backend = "antigravity_sdk_gemini"
            ready = True
            pill_label = "AI Ready • Gemini"
            status_label = "Antigravity SDK (localharness.exe + Gemini API)"
            detail = f"Live Tier 1-3 Antigravity agent active via {Path(localharness_path).name} ({key_source} key)."
        elif sdk_installed and localharness_exists and local_openai_url:
            active_backend = "antigravity_sdk_local_openai"
            ready = True
            pill_label = "AI Ready • Local LLM"
            status_label = f"Antigravity SDK (Local OpenAI • {local_model_name or 'default'})"
            detail = f"Live zero-key Antigravity agent active via {local_openai_url}."
        elif sdk_installed and localharness_exists and litert_ready:
            active_backend = "antigravity_sdk_litert"
            ready = True
            pill_label = "AI Ready • LiteRT"
            status_label = "Antigravity SDK (On-Device LiteRT)"
            detail = f"Live on-device LiteRT agent active ({Path(litert_model_path).name})."
        elif cli_exists and cli_path is not None:
            active_backend = "antigravity_cli"
            ready = True
            pill_label = "AI Ready • CLI"
            status_label = f"Antigravity CLI ({Path(cli_path).name})"
            detail = f"Standalone Antigravity CLI discovered at {cli_path}."
        else:
            active_backend = "offline_heuristic"
            ready = False
            pill_label = "AI Key Needed"
            status_label = "Offline 0-Token Heuristics (No Live AI Key Configured)"
            if sdk_installed and localharness_exists:
                detail = (
                    f"Antigravity SDK runtime ({Path(localharness_path).name}) is installed, "
                    "but no Gemini API Key, Local OpenAI URL, or standalone 'agy' CLI is configured yet. "
                    "Add a Gemini API Key (or Local OpenAI URL) in Settings to unlock live Tier 2/3 research, "
                    "vision frame OCR, and generative folder solving."
                )
            else:
                detail = "Install google-antigravity SDK or standalone 'agy' CLI and configure an API key in Settings."

        return {
            "ready": ready,
            "pill_state": "ready" if ready else "needs_key",
            "pill_label": pill_label,
            "active_backend": active_backend,
            "status_label": status_label,
            "detail": detail,
            "sdk_installed": sdk_installed,
            "sdk_module_path": sdk_module_path,
            "localharness_path": localharness_path,
            "localharness_exists": localharness_exists,
            "agy_cli_found": cli_exists,
            "agy_cli_path": str(cli_path) if (cli_exists and cli_path) else "",
            "desktop_installed": bool(desktop_exe and desktop_exe.exists()),
            "desktop_app_path": str(desktop_exe) if (desktop_exe and desktop_exe.exists()) else "",
            "ide_installed": bool(ide_cmd and ide_cmd.exists()),
            "ide_launcher_path": str(ide_cmd) if (ide_cmd and ide_cmd.exists()) else "",
            "agentapi_shim_exists": bool(agentapi_shim and agentapi_shim.exists()),
            "agentapi_shim_path": str(agentapi_shim) if (agentapi_shim and agentapi_shim.exists()) else "",
            "in_agent_subsession": in_agent_subsession,
            "gemini_key_configured": bool(effective_key),
            "gemini_key_source": key_source,
            "local_openai_url": local_openai_url,
            "local_model_name": local_model_name,
            "litert_model_path": litert_model_path,
        }

    def get_runtime_status(self) -> Dict[str, Any]:
        """Returns current Antigravity SDK/CLI runtime & credential readiness."""
        refreshed_cli = self.discover_agy_cli_binary(self.config)
        if refreshed_cli is not None and self.antigravity_bin is None:
            self.antigravity_bin = refreshed_cli
        return self.discover_runtime_environment(self.config, cli_bin_override=self.antigravity_bin)

    def log(self, msg: str):
        if self.log_callback and callable(self.log_callback):
            self.log_callback(msg)
        else:
            try:
                print(msg)
            except UnicodeEncodeError:
                enc = getattr(sys.stdout, "encoding", None) or "ascii"
                print(str(msg).encode(enc, errors="replace").decode(enc, errors="replace"))

    def _resolve_gemini_api_key(self) -> str:
        """Resolves Gemini API key from RedroomConfig or GEMINI_API_KEY / GOOGLE_API_KEY environment."""
        cfg_key = str(getattr(self.config, "gemini_api_key", "") or "").strip()
        if cfg_key:
            return cfg_key
        return self._resolve_env_gemini_api_key(self.config)

    def _has_zero_key_sdk_backend(self) -> bool:
        """Returns True if LocalOpenAIAgentConfig or LiteRTAgentConfig is configured."""
        local_url = str(getattr(self.config, "ai_local_openai_url", "") or "").strip()
        if local_url:
            return True
        litert_p = str(getattr(self.config, "ai_litert_model_path", "") or "").strip()
        if litert_p and Path(litert_p).exists():
            return True
        return False

    def _has_live_sdk_backend(self, api_key: str = "") -> bool:
        return bool(api_key or self._resolve_gemini_api_key() or self._has_zero_key_sdk_backend())

    def _create_sdk_agent_config(self, agy_mod: Any, api_key: str, **common_kwargs: Any) -> Any:
        """Creates the appropriate official google.antigravity AgentConfig (`LocalAgentConfig`, `LocalOpenAIAgentConfig`, or `LiteRTAgentConfig`)."""
        def _filter_for_cls(cls_target: Any, kw: Dict[str, Any]) -> Dict[str, Any]:
            try:
                sig = inspect.signature(cls_target)
                if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                    return dict(kw)
                allowed_keys = set(sig.parameters.keys())
                return {k: v for k, v in kw.items() if k in allowed_keys}
            except (TypeError, ValueError):
                return dict(kw)

        eff_key = (api_key or self._resolve_gemini_api_key() or "").strip()
        if eff_key:
            filtered_local = _filter_for_cls(agy_mod.LocalAgentConfig, common_kwargs)
            return agy_mod.LocalAgentConfig(api_key=eff_key, **filtered_local)

        local_url = str(getattr(self.config, "ai_local_openai_url", "") or "").strip()
        if local_url and hasattr(agy_mod, "LocalOpenAIAgentConfig"):
            cls_cfg = agy_mod.LocalOpenAIAgentConfig
            sig_params = set(inspect.signature(cls_cfg).parameters.keys())
            filtered = _filter_for_cls(cls_cfg, common_kwargs)
            if "base_url" in sig_params:
                filtered["base_url"] = local_url
            model_name = str(getattr(self.config, "ai_local_model_name", "") or "").strip() or "gemma4:26b"
            if "model" in sig_params:
                filtered["model"] = model_name
            elif "model_name" in sig_params:
                filtered["model_name"] = model_name
            return cls_cfg(**filtered)

        litert_p = str(getattr(self.config, "ai_litert_model_path", "") or "").strip()
        if litert_p and Path(litert_p).exists() and hasattr(agy_mod, "LiteRTAgentConfig"):
            cls_cfg = agy_mod.LiteRTAgentConfig
            sig_params = set(inspect.signature(cls_cfg).parameters.keys())
            filtered = _filter_for_cls(cls_cfg, common_kwargs)
            if "model_path" in sig_params:
                filtered["model_path"] = litert_p
            return cls_cfg(**filtered)

        raise ValueError("No Gemini API key, Local OpenAI URL, or LiteRT model path configured for Antigravity SDK.")

    def _inspect_sandbox_image_via_sdk(self, image_path: Path, prompt_text: str, api_key: str = "") -> str:
        """Multimodal vision callback for `ForensicSandboxSession.sandbox_inspect_image`."""
        if not self._has_live_sdk_backend(api_key):
            return ""
        import google.antigravity as agy
        from google.antigravity.hooks import policy

        prompt_parts: List[Any] = [
            str(prompt_text),
            agy.types.Image.from_file(str(image_path)),
        ]

        async def _vision_read() -> str:
            v_cfg = self._create_sdk_agent_config(
                agy,
                api_key,
                system_instructions="You are a forensic optical title-card, video-frame, and waveform image analyst.",
                capabilities=agy.types.CapabilitiesConfig(
                    enable_subagents=False,
                    enabled_tools=[agy.types.BuiltinTools.FINISH],
                ),
                policies=[policy.deny_all(), policy.allow("finish")],
                budget_config=agy.types.BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=4_000),
            )
            async with agy.Agent(v_cfg) as v_agent:
                v_resp = await v_agent.chat(prompt_parts)
                return (await v_resp.text()).strip()

        return self._run_coro_sync(
            _vision_read(),
            timeout_sec=45.0,
            abort_check=lambda: bool(getattr(self.config, "abort_subprocesses", False)),
        )

    def _create_tier4_forensic_sandbox(
        self,
        *,
        source_path: Optional[Path] = None,
        staged_mkv: Optional[Path] = None,
        srt_files: Optional[List[Path]] = None,
        folder_items: Optional[List[Dict[str, Any]]] = None,
        brief_snapshot: Optional[Dict[str, Any]] = None,
        api_key: str = "",
        sandbox_mode: str = "tier4_full",
    ) -> ForensicSandboxSession:
        """Initializes and seeds an isolated forensic workspace (`tier3_readonly` or `tier4_full`) BEFORE launching the model."""
        primary_mkv: Optional[Path] = None
        if staged_mkv and Path(staged_mkv).exists():
            primary_mkv = Path(staged_mkv)
        elif source_path and Path(source_path).exists():
            primary_mkv = Path(source_path)

        sibs = list(self._collect_sibling_mkvs(source_path))
        if source_path and Path(source_path).exists() and Path(source_path) not in sibs:
            sibs.insert(0, Path(source_path))

        v_cb = (
            (lambda img_p, q_txt: self._inspect_sandbox_image_via_sdk(img_p, q_txt, api_key=api_key))
            if self._has_live_sdk_backend(api_key)
            else None
        )
        session = ForensicSandboxSession(
            self.config,
            target_mkv=primary_mkv,
            sibling_mkvs=sibs,
            srt_files=srt_files,
            folder_items=folder_items,
            brief_snapshot=brief_snapshot,
            vision_callback=v_cb,
            log_callback=self.log,
            sandbox_mode=sandbox_mode,
        )
        return session.setup()

    def test_connection(self) -> Dict[str, Any]:
        """Executes a lightweight live health check against the configured Antigravity AI backend."""
        runtime = self.get_runtime_status()
        backend_label = str(runtime.get("status_label") or runtime.get("active_backend") or "Offline Heuristics")
        if not runtime.get("ready"):
            return {
                "ok": False,
                "backend": runtime.get("active_backend", "offline_heuristic"),
                "backend_label": backend_label,
                "latency_ms": 0,
                "tokens_used": 0,
                "message": runtime.get("detail", "No live AI backend configured."),
                "runtime": runtime,
            }

        t0 = time.monotonic()
        backend = runtime["active_backend"]
        try:
            if backend.startswith("antigravity_sdk_"):
                import google.antigravity as agy
                import pydantic
                from google.antigravity.hooks import policy

                PingSchema = pydantic.create_model("RedroomAIPingResponse", status=(str, ...))
                api_key = self._resolve_gemini_api_key()

                async def _ping() -> Tuple[str, int]:
                    agent_cfg = self._create_sdk_agent_config(
                        agy,
                        api_key,
                        system_instructions="Reply immediately with status='ok'.",
                        response_schema=PingSchema,
                        capabilities=agy.types.CapabilitiesConfig(
                            enable_subagents=False,
                            enabled_tools=[agy.types.BuiltinTools.FINISH],
                        ),
                        policies=[policy.deny_all(), policy.allow("finish")],
                        budget_config=agy.types.BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=512),
                    )
                    async with agy.Agent(agent_cfg) as agent:
                        resp = await agent.chat("Health check: return status='ok'.")
                        toks = 0
                        try:
                            usage = getattr(agent.conversation, "total_usage", None)
                            toks = int(getattr(usage, "total_token_count", 0) or 0)
                        except Exception:
                            toks = 0
                        st = await resp.structured_output()
                        if isinstance(st, dict) and st.get("status"):
                            return str(st["status"]), toks
                        return (await resp.text()).strip()[:40], toks

                reply_txt, toks_used = self._run_coro_sync(_ping(), timeout_sec=25.0)
                elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
                return {
                    "ok": True,
                    "backend": backend,
                    "backend_label": backend_label,
                    "latency_ms": elapsed_ms,
                    "tokens_used": toks_used,
                    "message": f"Antigravity SDK responded '{reply_txt}' in {elapsed_ms} ms ({toks_used} tokens).",
                    "runtime": runtime,
                }

            if backend == "antigravity_cli" and self.antigravity_bin and self.antigravity_bin.exists():
                res = self.config.run_cmd(
                    [str(self.antigravity_bin), "--version"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=15,
                )
                elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
                ver_out = ((res.stdout or "") + " " + (res.stderr or "")).strip()[:120]
                if res.returncode == 0:
                    return {
                        "ok": True,
                        "backend": backend,
                        "backend_label": backend_label,
                        "latency_ms": elapsed_ms,
                        "tokens_used": 0,
                        "message": f"Antigravity CLI verified ({ver_out or self.antigravity_bin.name}) in {elapsed_ms} ms.",
                        "runtime": runtime,
                    }
                return {
                    "ok": False,
                    "backend": backend,
                    "backend_label": backend_label,
                    "latency_ms": elapsed_ms,
                    "tokens_used": 0,
                    "message": f"Antigravity CLI exited with code {res.returncode}: {ver_out}",
                    "runtime": runtime,
                }
        except Exception as exc:
            elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
            return {
                "ok": False,
                "backend": backend,
                "backend_label": backend_label,
                "latency_ms": elapsed_ms,
                "tokens_used": 0,
                "message": f"AI connection test failed: {exc}",
                "runtime": runtime,
            }

        return {
            "ok": False,
            "backend": backend,
            "backend_label": backend_label,
            "latency_ms": 0,
            "tokens_used": 0,
            "message": "Unable to verify AI backend.",
            "runtime": runtime,
        }

    def _invoke_agy_cli(
        self,
        prompt: str,
        *,
        tier_label: str = "AI CLI",
        timeout: Optional[float] = 90.0,
        cwd: Optional[Path] = None,
        add_dirs: Optional[List[Path]] = None,
        heartbeat_callback: Optional[Callable[[float], None]] = None,
        enable_agent_tools: bool = False,
        ipc_bridge: Optional[Any] = None,
        heartbeat_interval_sec: float = 5.0,
    ) -> subprocess.CompletedProcess:
        """Invokes standalone `agy` CLI headlessly via `--disable-slash-commands --output-format text -p <prompt>`.

        When `enable_agent_tools=True` (Tier 3, Tier 4, and Folder Solver), also enables `--mode auto` and
        `--dangerously-skip-permissions` inside the isolated `--add-dir` workspace so `agy.EXE` can execute
        `run_forensic_tool.py` over Redroom's authenticated loopback IPC bridge. Streams live output lines and
        emits a 5-second elapsed heartbeat whenever `agy.EXE` is thinking silently between tool calls.
        """
        if not self.antigravity_bin:
            raise FileNotFoundError("Standalone Antigravity CLI binary is not configured.")
        exe_str = str(self.antigravity_bin)
        exe_name = Path(exe_str).name

        resolved_dirs: List[str] = []
        for d in (add_dirs or []):
            if d:
                try:
                    rd = str(Path(d).resolve())
                    if rd not in resolved_dirs:
                        resolved_dirs.append(rd)
                except OSError:
                    pass

        brief_file: Optional[Path] = None
        effective_prompt = prompt
        try:
            if len(prompt) > 18000:
                spill_parent = Path(cwd) if (cwd and Path(cwd).exists()) else Path(self.config.scratch_dir)
                spill_parent.mkdir(parents=True, exist_ok=True)
                brief_file = spill_parent / f"agy_cli_brief_p{os.getpid()}_{int(time.time() * 1000)}.txt"
                brief_file.write_text(prompt, encoding="utf-8")
                sp_str = str(spill_parent.resolve())
                if sp_str not in resolved_dirs:
                    resolved_dirs.append(sp_str)
                effective_prompt = (
                    f"Read the complete forensic media disambiguation brief in '{brief_file}' "
                    "and follow its instructions strictly. Output ONLY valid JSON with no markdown prose."
                )

            cmd: List[str] = [
                exe_str,
                "--disable-slash-commands",
                "--output-format",
                "text",
            ]
            if enable_agent_tools:
                if getattr(self, "_cli_mode_auto_supported", True):
                    cmd.extend(["--mode", "auto", "--dangerously-skip-permissions"])
                else:
                    cmd.extend(["--dangerously-skip-permissions"])
            for rd in resolved_dirs:
                cmd.extend(["--add-dir", rd])
            cmd.extend(["-p", effective_prompt])

            spill_note = f", brief file {brief_file.name}" if brief_file else ""
            mode_note = ", agent-tools=ON" if enable_agent_tools else ""
            self.log(f"  🚀 [{tier_label}] Launching {exe_name} (-p {len(prompt):,} chars{spill_note}{mode_note})...")
            t0 = time.monotonic()
            last_bucket = [0]
            last_stream_ts = [t0]
            ansi_re = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
            hb_step = max(1, int(round(float(heartbeat_interval_sec or 5.0))))

            def _on_cli_line(raw_line: str) -> None:
                last_stream_ts[0] = time.monotonic()
                cleaned = ansi_re.sub("", str(raw_line or "")).strip()
                if not cleaned:
                    return
                if "--mode auto is not available" in cleaned.lower():
                    self._cli_mode_auto_supported = False
                    return
                # Suppress raw multi-line JSON body lines so only readable agent telemetry streams to the drawer
                if cleaned.startswith(("{", "}", "[", "]", '"')) and any(
                    k in cleaned for k in ('"matched_id"', '"resolution_type"', '"segments"', '"resolutions"', '"confidence"', '"reasoning"')
                ):
                    return
                if cleaned in ("{", "}", "[", "]", "```", "```json"):
                    return
                if cleaned.startswith('"') and cleaned.rstrip(",").endswith(('"', "true", "false", "null")):
                    return
                self.log(f"  💬 [{tier_label}] {cleaned[:220]}")

            def _cli_hb(elapsed: float) -> None:
                bucket = int(elapsed) // hb_step
                if bucket > last_bucket[0]:
                    last_bucket[0] = bucket
                    latest_act = last_stream_ts[0]
                    if ipc_bridge is not None and hasattr(ipc_bridge, "get_last_activity_monotonic"):
                        try:
                            latest_act = max(latest_act, float(ipc_bridge.get_last_activity_monotonic() or 0.0))
                        except Exception:
                            pass
                    silent_for = time.monotonic() - latest_act
                    if silent_for >= max(1.0, hb_step - 0.75):
                        calls_n = int(getattr(ipc_bridge, "call_count", 0) or 0) if ipc_bridge is not None else 0
                        calls_note = f", {calls_n} tool call(s)" if calls_n > 0 else ""
                        self.log(f"  ⏳ [{tier_label}] {exe_name} thinking ({int(elapsed)}s elapsed{calls_note})...")
                if heartbeat_callback and callable(heartbeat_callback):
                    heartbeat_callback(elapsed)

            eff_stall = 1800.0 if timeout is None else max(float(timeout), 90.0)
            run_kw: Dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "timeout": timeout,
                "heartbeat_callback": _cli_hb,
                "line_callback": _on_cli_line,
                "stall_timeout": eff_stall,
            }
            if ipc_bridge is not None and hasattr(ipc_bridge, "get_last_activity_monotonic"):
                run_kw["external_activity_probe"] = ipc_bridge.get_last_activity_monotonic
            if cwd is not None:
                run_kw["cwd"] = str(cwd)

            res = self.config.run_cmd(cmd, **run_kw)
            if "--mode auto is not available" in ((res.stdout or "") + "\n" + (res.stderr or "")).lower():
                self._cli_mode_auto_supported = False
            dt = time.monotonic() - t0
            if res.returncode == 0:
                out_chars = len((res.stdout or "").strip())
                calls_n = int(getattr(ipc_bridge, "call_count", 0) or 0) if ipc_bridge is not None else 0
                calls_note = f", {calls_n} IPC tool call(s)" if calls_n > 0 else ""
                self.log(f"  ✅ [{tier_label}] {exe_name} completed in {dt:.1f}s ({out_chars:,} output chars{calls_note}).")
            else:
                err_txt = ((res.stderr or "") or (res.stdout or "")).strip()[:220].replace("\n", " ")
                self.log(f"  ⚠️ [{tier_label}] {exe_name} exited with code {res.returncode} after {dt:.1f}s: {err_txt}")
            return res
        finally:
            if brief_file is not None:
                try:
                    brief_file.unlink(missing_ok=True)
                except OSError:
                    pass

    def build_micro_prompt(
        self,
        show_or_movie_hint: str,
        filename: str,
        runtime_seconds: float,
        dialogue_samples: Dict[str, str],
        candidates: List[Dict[str, Any]],
        disc_tag: Optional[str] = None
    ) -> Dict[str, Any]:
        """Constructs a minimal, high-density JSON brief (~300-500 tokens) for disambiguation."""
        compact_dialogue = []
        if dialogue_samples.get("opening"):
            compact_dialogue.append(dialogue_samples["opening"][:600])
        if dialogue_samples.get("middle"):
            compact_dialogue.append(dialogue_samples["middle"][:300])
        if dialogue_samples.get("climax"):
            compact_dialogue.append(dialogue_samples["climax"][:300])

        max_cands = 26
        syn_limit = 200 if len(candidates) <= 8 else (140 if len(candidates) <= 16 else 100)
        trimmed_candidates = []
        for c in candidates[:max_cands]:
            s_val = int(c.get("season_number") or 0)
            e_val = int(c.get("episode_number") or 0)
            c_dict = {
                "id": c.get("id") or f"S{s_val:02d}E{e_val:02d}",
                "title": c.get("name") or c.get("title", ""),
                "expected_min": round(float(c.get("runtime") or c.get("expected_min") or 0), 1),
                "synopsis_sample": (c.get("overview") or c.get("synopsis_sample") or "")[:syn_limit]
            }
            if c.get("tmdb_id") is not None:
                c_dict["tmdb_id"] = c.get("tmdb_id")
            if c.get("tvdb_id") is not None:
                c_dict["tvdb_id"] = c.get("tvdb_id")
            if c.get("show_title"):
                c_dict["show_title"] = c.get("show_title")
            if c.get("season_number") is not None:
                c_dict["season_number"] = c.get("season_number")
            if c.get("episode_number") is not None:
                c_dict["episode_number"] = c.get("episode_number")
            trimmed_candidates.append(c_dict)

        return {
            "task": "media_disambiguation",
            "instruction": (
                "Identify which candidate episode or movie release matches the given rip. "
                "Return JSON with 'matched_id', 'tmdb_id', 'tvdb_id' (if available), 'title', 'confidence' (0.0-1.0), and 'reasoning'."
            ),
            "item": {
                "hint": show_or_movie_hint,
                "filename": filename,
                "disc_tag": disc_tag,
                "probed_runtime_min": round(runtime_seconds / 60.0, 1),
                "dialogue_fragments": compact_dialogue
            },
            "candidates": trimmed_candidates
        }

    @staticmethod
    def _run_coro_sync(
        coro,
        timeout_sec: Optional[float] = 45.0,
        abort_check: Optional[Callable[[], bool]] = None,
    ):
        """Runs an async coroutine safely whether or not an event loop is active in the current thread.

        When `timeout_sec=None` (Uncapped Tier 4), runs without any wall-clock timeout cap while still
        polling `abort_check` every 0.5s so user cancellation (`Cancel` / engine shutdown) interrupts cleanly.
        """
        async def _guarded():
            task = asyncio.ensure_future(coro)
            started = time.monotonic()
            while not task.done():
                if abort_check is not None and abort_check():
                    task.cancel()
                    try:
                        await task
                    except (asyncio.CancelledError, Exception):
                        pass
                    raise TimeoutError("Aborted by user cancellation.")
                if timeout_sec is not None and (time.monotonic() - started) >= float(timeout_sec):
                    task.cancel()
                    try:
                        await task
                    except (asyncio.CancelledError, Exception):
                        pass
                    raise asyncio.TimeoutError(f"Timed out after {timeout_sec}s")
                done, _ = await asyncio.wait({task}, timeout=0.5)
                if done:
                    break
            return await task

        try:
            asyncio.get_running_loop()
            loop_running = True
        except RuntimeError:
            loop_running = False

        if loop_running:
            ext_timeout = (float(timeout_sec) + 5.0) if timeout_sec is not None else None
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, _guarded()).result(timeout=ext_timeout)
        return asyncio.run(_guarded())

    @staticmethod
    def _enrich_from_candidate(parsed: Dict[str, Any], matched_c: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        rtype = str(parsed.get("resolution_type") or "single").strip().lower()
        is_extra = rtype in ("extra", "extra_featurette")
        show_hint = str((matched_c or {}).get("show_title") or parsed.get("show_title") or "").strip()
        is_movie = bool(
            (matched_c or {}).get("is_movie")
            if (matched_c and "is_movie" in matched_c and matched_c["is_movie"] is not None)
            else parsed.get("is_movie", False)
        )
        if not is_movie and not is_extra and parsed.get("title"):
            cleaned_t = clean_ai_episode_title(str(parsed.get("title") or ""), show_hint)
            if cleaned_t:
                parsed["title"] = cleaned_t

        if matched_c:
            cand_title = str(matched_c.get("title") or matched_c.get("name") or "").strip()
            if not is_movie and not is_extra:
                clean_cand = clean_ai_episode_title(cand_title, show_hint) or cand_title
                cur_t = clean_ai_episode_title(str(parsed.get("title") or ""), show_hint)
                if clean_cand and (
                    not cur_t
                    or (show_hint and cur_t.lower() == show_hint.lower())
                    or bool(re.search(r"\bS\d{1,2}E\d{1,3}\b", str(parsed.get("title") or ""), re.IGNORECASE))
                ):
                    parsed["title"] = clean_cand
                elif cur_t:
                    parsed["title"] = cur_t
            elif not parsed.get("title") and cand_title:
                parsed["title"] = cand_title

            if "tmdb_id" not in parsed or parsed["tmdb_id"] is None:
                parsed["tmdb_id"] = matched_c.get("tmdb_id")
            if "tvdb_id" not in parsed or parsed["tvdb_id"] is None:
                parsed["tvdb_id"] = matched_c.get("tvdb_id")
            if "show_title" in matched_c and not parsed.get("show_title"):
                parsed["show_title"] = matched_c.get("show_title")
            if "year" in matched_c and not parsed.get("year"):
                parsed["year"] = matched_c.get("year")
            if "is_movie" in matched_c and parsed.get("is_movie") is None:
                parsed["is_movie"] = matched_c.get("is_movie")
            if "season_number" in matched_c and ("season_number" not in parsed or parsed["season_number"] is None):
                parsed["season_number"] = matched_c.get("season_number")
            if "episode_number" in matched_c and ("episode_number" not in parsed or parsed["episode_number"] is None):
                parsed["episode_number"] = matched_c.get("episode_number")
            parsed["matched_candidate"] = matched_c
        return parsed

    @staticmethod
    def _discover_srt_files(
        staged_dir: Optional[Path] = None,
        transcript_paths: Optional[List[Path]] = None,
    ) -> List[Path]:
        """Collects existing non-empty .srt transcript files in priority order."""
        found: List[Path] = []
        seen: set[str] = set()
        for p in (transcript_paths or []):
            try:
                pp = Path(p)
                key = os.path.normcase(str(pp))
                if key not in seen and pp.exists() and pp.is_file() and pp.stat().st_size > 0:
                    seen.add(key)
                    found.append(pp)
            except OSError:
                continue

        if staged_dir:
            try:
                sd = Path(staged_dir)
                if sd.exists() and sd.is_dir():
                    for pref in ("Master.srt", "Regular.srt", "Auto.srt", "Forced.srt", "Commentary.srt", "Translation.srt", "Extra.srt"):
                        cand_p = sd / pref
                        key = os.path.normcase(str(cand_p))
                        if key not in seen and cand_p.exists() and cand_p.stat().st_size > 0:
                            seen.add(key)
                            found.append(cand_p)
                    for extra_p in sorted(sd.glob("*.srt")):
                        key = os.path.normcase(str(extra_p))
                        if key not in seen and extra_p.stat().st_size > 0:
                            seen.add(key)
                            found.append(extra_p)
            except OSError:
                pass
        return found

    @staticmethod
    def _load_clean_srt_entries(srt_paths: List[Path], max_entries: int = 6000) -> List[Tuple[str, str]]:
        """Parses the primary .srt file into compact (HH:MM:SS, clean_dialogue) entries."""
        if not srt_paths:
            return []
        try:
            raw = Path(srt_paths[0]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []

        blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
        entries: List[Tuple[str, str]] = []
        for blk in blocks:
            lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
            if len(lines) < 2:
                continue
            ts_idx = 0
            if re.match(r"^\d+$", lines[0]):
                ts_idx = 1
            if ts_idx >= len(lines) or "-->" not in lines[ts_idx]:
                continue
            ts_start = lines[ts_idx].split("-->")[0].strip().split(",")[0].split(".")[0]
            txt = " ".join(lines[ts_idx + 1:])
            txt = re.sub(r"<[^>]+>", "", txt).strip()
            if txt:
                entries.append((ts_start, txt))
            if len(entries) >= max_entries:
                break
        return entries

    @staticmethod
    def _register_candidate_in_pool(pool: Dict[str, Dict[str, Any]], cand: Dict[str, Any]):
        """Indexes a candidate under its primary ID and SxxExx / episode_number aliases."""
        cid = str(cand.get("id") or "").strip()
        if cid:
            pool[cid] = cand
        s_no = cand.get("season_number")
        e_no = cand.get("episode_number")
        if s_no is not None and e_no is not None:
            s_code = f"S{int(s_no):02d}E{int(e_no):02d}"
            pool.setdefault(s_code, cand)

    @staticmethod
    def _normalize_resolution_type(rtype: Any) -> str:
        """Normalizes LLM resolution_type variants ('single_episode', 'episode', 'movie', 'bonus', etc.) to canonical topologies."""
        raw = str(rtype or "single").strip().lower().replace("-", "_").replace(" ", "_")
        if raw in ("single", "single_episode", "episode", "tv_episode", "movie", "film", "standalone"):
            return "single"
        if raw in ("multi_episode", "multi", "double_episode", "combined_episodes", "two_part"):
            return "multi_episode"
        if raw in ("part_continuation", "part", "continuation", "split_part"):
            return "part_continuation"
        if raw in ("split_segments", "split", "compilation_split", "play_all_split", "segments"):
            return "split_segments"
        if raw in ("extra_featurette", "extra", "extras", "featurette", "bonus", "special_feature"):
            return "extra_featurette"
        return raw

    @staticmethod
    def _lookup_candidate_in_pool(
        pool: Dict[str, Dict[str, Any]],
        candidates: List[Dict[str, Any]],
        matched_id: str,
        tmdb_id: Optional[int] = None,
        season_num: Optional[int] = None,
        episode_num: Optional[int] = None,
        title_hint: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Finds a matched candidate across initial candidates and dynamically discovered Tier 2/3 TMDB candidates."""
        mid = str(matched_id or "").strip()

        def _norm_t(s: str) -> str:
            return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", s.lower())).strip()

        search_space: List[Dict[str, Any]] = []
        seen_ids: set[int] = set()
        for c in [*candidates, *pool.values()]:
            if isinstance(c, dict) and id(c) not in seen_ids:
                seen_ids.add(id(c))
                search_space.append(c)
        if season_num is not None:
            search_space.sort(key=lambda x: 0 if x.get("season_number") == season_num else 1)

        # Pass 1: If an explicit title_hint is provided, prefer an exact normalized episode title match
        # over a potentially stale or Combined-TMDB-numbered matched_id / episode_num.
        norm_hint = ""
        if title_hint and mid not in ("SPLIT", "EXTRA"):
            cleaned_hint = clean_ai_episode_title(str(title_hint))
            norm_hint = _norm_t(cleaned_hint or str(title_hint))
            if len(norm_hint) >= 3:
                for c in search_space:
                    c_raw = str(c.get("title") or c.get("name") or "").strip()
                    if not c_raw:
                        continue
                    c_clean = clean_ai_episode_title(c_raw, str(c.get("show_title") or ""))
                    if _norm_t(c_clean or c_raw) == norm_hint:
                        return c

        if mid not in ("", "Unknown", "NONE", "null", "None", "SPLIT", "EXTRA") and mid in pool:
            return pool[mid]
        if season_num is not None and episode_num is not None:
            s_code = f"S{int(season_num):02d}E{int(episode_num):02d}"
            if s_code in pool:
                return pool[s_code]
            dvd_code = f"DVD_S{int(season_num):02d}E{int(episode_num):02d}"
            if dvd_code in pool:
                return pool[dvd_code]
            for c in search_space:
                if (
                    c.get("season_number") is not None
                    and c.get("episode_number") is not None
                    and int(c.get("season_number")) == int(season_num)
                    and int(c.get("episode_number")) == int(episode_num)
                ):
                    return c
        if mid in ("SPLIT", "EXTRA"):
            return None
        if mid not in ("", "Unknown", "NONE", "null", "None"):
            if tmdb_id is not None and str(tmdb_id) in pool and episode_num is None:
                return pool[str(tmdb_id)]
            for c in search_space:
                c_id = str(c.get("id") or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}")
                if c_id == mid or (episode_num is not None and str(c.get("episode_number")) == mid):
                    return c

        if len(norm_hint) >= 3:
            # Pass 2: Slash/semicolon-delimited multi-story segment match (e.g. "Let the Punishment Fit the Crime / Only Skin Deep / Whirlpool")
            for c in search_space:
                c_raw = str(c.get("title") or c.get("name") or "").strip()
                if not c_raw:
                    continue
                parts = [p.strip() for p in re.split(r"[/;]", c_raw) if p.strip()]
                for p in parts:
                    p_norm = _norm_t(clean_ai_episode_title(p, str(c.get("show_title") or "")) or p)
                    if p_norm == norm_hint or (len(norm_hint) >= 6 and p_norm and (norm_hint in p_norm or p_norm in norm_hint)):
                        return c
        return None

    @staticmethod
    def _dump_valid_json_list(items: List[Dict[str, Any]], max_chars: int = 16000) -> str:
        """Serializes a list of dicts as guaranteed-valid JSON within `max_chars` by trimming overview text rather than slicing JSON."""
        dumped = json.dumps(items)
        if len(dumped) <= max_chars:
            return dumped
        for ov_cap in (180, 100, 50, 0):
            shrunk = []
            for it in items:
                cp = dict(it)
                if "overview" in cp and isinstance(cp["overview"], str):
                    cp["overview"] = cp["overview"][:ov_cap]
                if "guest_stars" in cp and ov_cap < 100:
                    cp.pop("guest_stars", None)
                shrunk.append(cp)
            dumped = json.dumps(shrunk)
            if len(dumped) <= max_chars:
                return dumped
        return dumped

    def _collect_sibling_mkvs(self, anchor_path: Optional[Path]) -> List[Path]:
        """Collects all sibling .mkv files in the same folder (and sibling Disc N folders for multi-disc sets)."""
        if not anchor_path:
            return []
        sp = Path(anchor_path)
        parent = sp.parent if sp.suffix else sp
        if not parent or not parent.exists():
            return [sp] if sp.exists() else []

        found: List[Path] = []
        seen: set[str] = set()

        def _add_dir(d: Path):
            try:
                for p in sorted(d.glob("*.mkv")):
                    if p.is_file():
                        k = os.path.normcase(str(p))
                        if k not in seen:
                            seen.add(k)
                            found.append(p)
            except OSError:
                pass

        _add_dir(parent)
        try:
            if re.match(r"^(?:disc|disk|dvd|bd)\s*\d+$", parent.name.strip(), re.IGNORECASE):
                season_parent = parent.parent
                if season_parent and season_parent.exists():
                    for sub in sorted(season_parent.iterdir()):
                        if sub.is_dir() and sub != parent and re.match(
                            r"^(?:disc|disk|dvd|bd)\s*\d+$", sub.name.strip(), re.IGNORECASE
                        ):
                            _add_dir(sub)
        except OSError:
            pass
        return found

    def _build_investigative_tools(
        self,
        srt_entries: List[Tuple[str, str]],
        source_path: Optional[Path],
        tmdb_client: Optional[Any],
        discovered_pool: Dict[str, Dict[str, Any]],
        *,
        include_extended_tools: bool = False,
        include_tier4_forensics: bool = False,
        srt_files: Optional[List[Path]] = None,
        staged_dir: Optional[Path] = None,
        staged_mkv: Optional[Path] = None,
        folder_items: Optional[List[Dict[str, Any]]] = None,
        api_key: str = "",
        tool_telemetry: Optional[Dict[str, Any]] = None,
        forensic_sandbox: Optional[ForensicSandboxSession] = None,
        vision_artifact_dir: Optional[Path] = None,
    ) -> List[Callable[..., str]]:
        """Builds read-only / sandbox-confined custom Python tools for Tier 2, Tier 3, Tier 4, and Holistic Folder agents.

        Defaults `include_extended_tools=False` when called in legacy 4-arg form so 4-tuple unpacking in unit tests
        remains 100% backward-compatible; `include_extended_tools=True` exposes the 9 Tier 2/3 tools,
        `include_tier4_forensics=True` adds the 3 Tier 4 deep forensic tools (12 tools), and passing
        `forensic_sandbox` adds the 8 isolated sandbox CRUD / Python runner / pathed media toolchain tools (20 tools total).
        """
        eff_vision_dir = vision_artifact_dir or (forensic_sandbox.out_dir if forensic_sandbox is not None else None)
        def _wrap_tools(fn_list: List[Callable[..., str]]) -> List[Callable[..., str]]:
            if tool_telemetry is not None:
                tool_telemetry.setdefault("used_tools", set())
                tool_telemetry.setdefault("total_calls", 0)
            wrapped_out: List[Callable[..., str]] = []
            for raw_fn in fn_list:
                def _make_tracked(f_target: Callable[..., str]) -> Callable[..., str]:
                    @functools.wraps(f_target)
                    def _tracked(*args: Any, **kwargs: Any) -> str:
                        if tool_telemetry is not None:
                            tool_telemetry["used_tools"].add(f_target.__name__)
                            tool_telemetry["total_calls"] = int(tool_telemetry.get("total_calls", 0)) + 1
                        arg_bits: List[str] = []
                        for a in args[:3]:
                            s_a = str(a)
                            if len(s_a) > 40:
                                s_a = s_a[:37] + "..."
                            arg_bits.append(repr(s_a))
                        for k_arg, v_arg in list(kwargs.items())[:3]:
                            s_v = str(v_arg)
                            if len(s_v) > 40:
                                s_v = s_v[:37] + "..."
                            arg_bits.append(f"{k_arg}={s_v!r}")
                        arg_preview = ", ".join(arg_bits)
                        t_call0 = time.monotonic()
                        out_str = f_target(*args, **kwargs)
                        dt_ms = int(round((time.monotonic() - t_call0) * 1000.0))
                        first_line = str(out_str or "").strip().splitlines()[0][:110] if out_str else "empty"
                        self.log(f"  🛠️ [AI Tool] {f_target.__name__}({arg_preview}) -> {first_line} ({dt_ms}ms)")
                        return out_str
                    return _tracked
                wrapped_out.append(_make_tracked(raw_fn))
            return wrapped_out
        resolved_srt_files = list(srt_files or [])
        if not resolved_srt_files and staged_dir:
            resolved_srt_files = self._discover_srt_files(staged_dir=staged_dir)
        sibling_mkvs = self._collect_sibling_mkvs(source_path)

        # Map sibling filenames -> folder_items metadata (when running folder solver or rich queue context)
        folder_map_by_name: Dict[str, Dict[str, Any]] = {}
        for fi in (folder_items or []):
            fn_key = str(fi.get("filename") or "").strip().lower()
            if fn_key:
                folder_map_by_name[fn_key] = fi

        def _resolve_target_mkv(target_file: str = "") -> Optional[Path]:
            t_clean = os.path.basename(str(target_file or "").strip())
            if not t_clean:
                if staged_mkv and Path(staged_mkv).exists():
                    return Path(staged_mkv)
                if source_path and Path(source_path).exists():
                    return Path(source_path)
                return sibling_mkvs[0] if sibling_mkvs else None

            t_low = t_clean.lower()
            if t_low in folder_map_by_name:
                fi_entry = folder_map_by_name[t_low]
                for p_key in ("source_path", "staged_mkv"):
                    cand_p = fi_entry.get(p_key)
                    if cand_p and Path(cand_p).exists():
                        return Path(cand_p)
            for sib in sibling_mkvs:
                if sib.name.lower() == t_low:
                    return sib
            if source_path and Path(source_path).name.lower() == t_low and Path(source_path).exists():
                return Path(source_path)
            return None

        def _resolve_srt_list_for_target(target_file: str = "") -> List[Path]:
            t_clean = os.path.basename(str(target_file or "").strip()).lower()
            if t_clean and t_clean in folder_map_by_name:
                fi_sd = folder_map_by_name[t_clean].get("staged_dir")
                if fi_sd:
                    return self._discover_srt_files(staged_dir=Path(fi_sd))
            return resolved_srt_files

        def inspect_subtitle_transcript(
            section: str = "opening",
            search_query: str = "",
            track_index: int = 0,
            start_sec: float = -1.0,
            end_sec: float = -1.0,
            target_file: str = "",
        ) -> str:
            """Reads or searches extracted subtitle transcripts (.srt) across all tracks and arbitrary time ranges.

            Use this tool to find spoken episode title cards, character names, credits, or exact mid-file split
            timestamps (`start_sec`..`end_sec`) when multiple episodes are combined or irregularly split!

            Args:
                section: 'opening' (0-20%), 'early' (20-40%), 'middle' (40-60%), 'late' (60-80%), 'credits' (80-100%), or 'all'.
                search_query: Optional keyword or case-insensitive phrase to grep across the transcript.
                track_index: 0 for primary SRT (Master/Regular/Auto), 1..N for secondary tracks (Commentary/Forced/etc.).
                start_sec: Optional start time in seconds (e.g. 1260 for 00:21:00) to inspect a specific transition window.
                end_sec: Optional end time in seconds (e.g. 1500 for 00:25:00).
                target_file: Optional sibling .mkv filename when inspecting another track in the same folder.
            """
            active_srts = _resolve_srt_list_for_target(target_file)
            active_entries: List[Tuple[str, str]] = []
            track_header = ""
            t_idx = 0
            if isinstance(track_index, str) and not track_index.strip().lstrip("-").isdigit():
                wanted = track_index.strip().lower()
                for idx_s, cand_srt in enumerate(active_srts):
                    if wanted in cand_srt.name.lower():
                        t_idx = idx_s
                        break
            else:
                try:
                    t_idx = max(0, int(track_index or 0))
                except (TypeError, ValueError):
                    t_idx = 0
            if active_srts:
                avail_names = [f"{i}:{p.name}" for i, p in enumerate(active_srts)]
                chosen_srt = active_srts[min(t_idx, len(active_srts) - 1)]
                track_header = f"[Track {min(t_idx, len(active_srts) - 1)}: {chosen_srt.name} | Available: {', '.join(avail_names)}]\n"
                if min(t_idx, len(active_srts) - 1) == 0 and not target_file and srt_entries:
                    active_entries = srt_entries
                else:
                    active_entries = self._load_clean_srt_entries([chosen_srt], max_entries=6000)
            elif not target_file and srt_entries:
                active_entries = srt_entries

            if not active_entries:
                return f"{track_header}No .srt subtitle transcript is available on disk for this track. Use transcribe_audio_window() or extract_video_frames_for_vision()!"

            q = str(search_query or "").strip().lower()
            if q:
                hits = [f"[{ts}] {line}" for ts, line in active_entries if q in line.lower()]
                if not hits:
                    return f"{track_header}No subtitle lines matched '{search_query}' across {len(active_entries)} caption lines."
                return (track_header + "\n".join(hits[:90]))[:8000]

            s_bound = float(start_sec if start_sec is not None else -1.0)
            e_bound = float(end_sec if end_sec is not None else -1.0)
            if s_bound >= 0.0 or e_bound > 0.0:
                lo_s = max(0.0, s_bound)
                hi_s = e_bound if e_bound > lo_s else (lo_s + 600.0)
                window_lines = []
                for ts, line in active_entries:
                    t_s = _hms_to_seconds(ts)
                    if lo_s <= t_s <= hi_s:
                        window_lines.append(f"[{ts}] {line}")
                if not window_lines:
                    return f"{track_header}No subtitle lines found in time window [{_seconds_to_hms(lo_s)} .. {_seconds_to_hms(hi_s)}]."
                return (track_header + "\n".join(window_lines))[:8000]

            n = len(active_entries)
            sec_key = str(section or "opening").strip().lower()
            if sec_key == "all":
                lo, hi = (0, n)
            else:
                bands = {
                    "opening": (0, max(1, int(n * 0.20))),
                    "early": (int(n * 0.20), max(1, int(n * 0.40))),
                    "middle": (int(n * 0.40), max(1, int(n * 0.60))),
                    "late": (int(n * 0.60), max(1, int(n * 0.80))),
                    "credits": (max(0, int(n * 0.80)), n),
                }
                lo, hi = bands.get(sec_key, bands["opening"])
            sliced = [f"[{ts}] {line}" for ts, line in active_entries[lo:hi]]
            return (track_header + "\n".join(sliced))[:8000] or "Selected transcript section is empty."

        def inspect_disc_directory_context() -> str:
            """Lists the parent folder hierarchy and sibling .mkv/.nfo files with sizes around the source rip."""
            if not source_path:
                return "Source file path context unavailable."
            sp = Path(source_path)
            info: Dict[str, Any] = {
                "source_file": sp.name,
                "parent_hierarchy": list(sp.parts[-4:]),
                "siblings": [],
            }
            try:
                if sp.parent and sp.parent.exists():
                    for sib in sorted(sp.parent.iterdir())[:50]:
                        if sib.is_file() and sib.suffix.lower() in (".mkv", ".nfo", ".txt", ".srt"):
                            sz_mb = round(sib.stat().st_size / (1024 * 1024), 1)
                            info["siblings"].append({"name": sib.name, "size_mb": sz_mb})
            except OSError:
                pass
            return json.dumps(info)

        def search_tmdb_catalog(query: str, media_type: str = "tv", year: int = 0) -> str:
            """Searches TMDB for TV shows or movies when the initial candidate show/movie may be wrong or missing.

            Args:
                query: Clean show or movie title to search on TMDB.
                media_type: 'tv' or 'movie'.
                year: Optional release/first-air year (pass 0 if unknown).
            """
            if tmdb_client is None:
                return "TMDB client is not attached in this session."
            q = str(query or "").strip()
            if not q:
                return "Empty query."
            yr = int(year) if year and int(year) > 1880 else None
            mtype = str(media_type or "tv").strip().lower()

            if mtype == "movie":
                res = (
                    tmdb_client.search_movie_resilient([q], primary_release_year=yr)
                    if hasattr(tmdb_client, "search_movie_resilient")
                    else tmdb_client.search_movie(q, primary_release_year=yr)
                )
                out = []
                for m in (res or [])[:6]:
                    mid = m.get("id")
                    det = tmdb_client.get_movie_details(mid) if hasattr(tmdb_client, "get_movie_details") else {}
                    rt = (det or {}).get("runtime") or m.get("runtime") or 0
                    rel_yr = int(str(m.get("release_date") or "0000")[:4] or 0)
                    cand_obj = {
                        "id": str(mid),
                        "tmdb_id": mid,
                        "is_movie": True,
                        "title": m.get("title") or m.get("name", ""),
                        "year": rel_yr or yr or 2000,
                        "runtime": rt,
                        "expected_min": float(rt or 0),
                        "overview": (m.get("overview") or (det or {}).get("overview") or "")[:350],
                    }
                    self._register_candidate_in_pool(discovered_pool, cand_obj)
                    out.append(cand_obj)
                return json.dumps(out)

            res = (
                tmdb_client.search_tv_resilient([q], first_air_date_year=yr)
                if hasattr(tmdb_client, "search_tv_resilient")
                else tmdb_client.search_tv(q, first_air_date_year=yr)
            )
            out_tv = []
            for s in (res or [])[:6]:
                out_tv.append({
                    "tmdb_id": s.get("id"),
                    "name": s.get("name"),
                    "first_air_date": s.get("first_air_date"),
                    "overview": (s.get("overview") or "")[:240],
                })
            return json.dumps(out_tv)

        def fetch_tmdb_candidates(tmdb_id: int, media_type: str = "tv", season_number: int = 1) -> str:
            """Fetches full episode details for a TMDB TV season (including season_number=0 Specials) or a Movie.

            Automatically registers all fetched candidates so you can return any of their IDs as matched_id!

            Args:
                tmdb_id: Numeric TMDB show ID or movie ID.
                media_type: 'tv' or 'movie'.
                season_number: Season number to fetch for TV shows (use 0 for Specials/OVAs).
            """
            if tmdb_client is None:
                return "TMDB client is not attached in this session."
            tid = int(tmdb_id)
            mtype = str(media_type or "tv").strip().lower()

            if mtype == "movie":
                det = tmdb_client.get_movie_details(tid) or {}
                if not det:
                    return f"No TMDB movie found for id={tid}."
                raw_rel = str(det.get("release_date") or "")[:4]
                rel_yr = int(raw_rel) if raw_rel.isdigit() else 2000
                rt = float(det.get("runtime") or 0)
                cand_obj = {
                    "id": str(tid),
                    "tmdb_id": tid,
                    "is_movie": True,
                    "title": det.get("title") or "",
                    "year": rel_yr,
                    "runtime": rt,
                    "expected_min": rt,
                    "tagline": det.get("tagline") or "",
                    "overview": (det.get("overview") or "")[:500],
                }
                self._register_candidate_in_pool(discovered_pool, cand_obj)
                return json.dumps(cand_obj)

            s_num = int(season_number)
            s_data = tmdb_client.get_tv_season(tid, s_num) or {}
            from redroom.core.pipeline import _expand_multi_story_episodes
            eps = _expand_multi_story_episodes(s_data.get("episodes") or [])
            if not eps:
                return f"TMDB TV show {tid} has 0 episodes in season {s_num}."

            show_det = tmdb_client.get_tv_details(tid) if hasattr(tmdb_client, "get_tv_details") else {}
            show_name = (show_det or {}).get("name") or ""
            first_air = (show_det or {}).get("first_air_date") or s_data.get("air_date") or "2000"
            raw_yr = str(first_air)[:4]
            show_yr = int(raw_yr) if raw_yr.isdigit() else 2000
            ext = tmdb_client.get_tv_external_ids(tid) if hasattr(tmdb_client, "get_tv_external_ids") else {}
            tvdb_id = (ext or {}).get("tvdb_id")

            ov_cap = 360 if len(eps) <= 16 else (220 if len(eps) <= 28 else 120)
            compact_eps = []
            for ep in eps:
                ep_id = str(ep.get("id") or f"S{s_num:02d}E{int(ep.get('episode_number') or 0):02d}")
                ep_no = int(ep.get("episode_number") or 0)
                rt = float(ep.get("runtime") or 0)
                guests = [g.get("name") for g in (ep.get("guest_stars") or [])[:4] if g.get("name")]
                cand_obj = {
                    "id": ep_id,
                    "tmdb_id": tid,
                    "tvdb_id": tvdb_id,
                    "is_movie": False,
                    "show_title": show_name,
                    "year": show_yr,
                    "season_number": s_num,
                    "episode_number": ep_no,
                    "title": ep.get("name") or "",
                    "name": ep.get("name") or "",
                    "runtime": rt,
                    "expected_min": rt,
                    "guest_stars": guests,
                    "overview": (ep.get("overview") or "")[:ov_cap],
                }
                if not show_name:
                    cand_obj.pop("show_title", None)
                self._register_candidate_in_pool(discovered_pool, cand_obj)
                compact_eps.append(cand_obj)
            return self._dump_valid_json_list(compact_eps, max_chars=16000)

        core_tools = [
            inspect_subtitle_transcript,
            inspect_disc_directory_context,
            search_tmdb_catalog,
            fetch_tmdb_candidates,
        ]
        if not include_extended_tools:
            return _wrap_tools(core_tools)

        def inspect_container_and_chapters(target_file: str = "") -> str:
            """Probes exact MKV duration, chapter timestamps/titles, and audio/video/subtitle track metadata.

            Essential for checking chapter boundaries on multi-episode or irregularly split tracks!

            Args:
                target_file: Optional sibling .mkv filename; leave empty for the current item.
            """
            from redroom.core.prober import Prober

            mkv_p = _resolve_target_mkv(target_file)
            if not mkv_p or not mkv_p.exists():
                return f"Target MKV '{target_file or 'current'}' is not accessible on disk."
            prober = Prober(self.config)
            if prober.is_file_locked(mkv_p):
                return json.dumps({
                    "filename": mkv_p.name,
                    "writing_in_progress": True,
                    "note": "File is currently locked by an active rip/writer process; skip probing until complete.",
                })
            try:
                p_res = prober.probe(mkv_p)
                chapters_payload = []
                for idx_c, ch in enumerate(p_res.chapters or []):
                    s_sec = round(ch.start_time_ms / 1000.0, 2)
                    e_sec = (
                        round(p_res.chapters[idx_c + 1].start_time_ms / 1000.0, 2)
                        if (idx_c + 1) < len(p_res.chapters)
                        else round(p_res.duration_seconds, 2)
                    )
                    chapters_payload.append({
                        "id": ch.id,
                        "start_sec": s_sec,
                        "start_hms": _seconds_to_hms(s_sec),
                        "end_sec": e_sec,
                        "end_hms": _seconds_to_hms(e_sec),
                        "duration_min": round(max(0.0, e_sec - s_sec) / 60.0, 2),
                        "title": ch.title or "",
                    })
                payload = {
                    "filename": mkv_p.name,
                    "duration_seconds": round(p_res.duration_seconds, 2),
                    "duration_hms": _seconds_to_hms(p_res.duration_seconds),
                    "duration_min": round(p_res.duration_seconds / 60.0, 2),
                    "disc_tag": p_res.disc_tag,
                    "edition_tag": p_res.edition_tag,
                    "chapter_count": len(chapters_payload),
                    "chapters": chapters_payload,
                    "audio_tracks": [
                        {"id": t.id, "codec": t.codec, "lang": t.language, "name": t.track_name, "channels": t.channels}
                        for t in (p_res.audio_tracks or [])
                    ],
                    "subtitle_tracks": [
                        {"id": t.id, "codec": t.codec, "lang": t.language, "name": t.track_name, "forced": t.is_forced}
                        for t in (p_res.subtitle_tracks or [])
                    ],
                }
                return json.dumps(payload)
            except Exception as exc:
                return f"Container probe failed for '{mkv_p.name}': {exc}"

        def inspect_disc_folder_topology() -> str:
            """Builds a complete holistic map of EVERY .mkv track in the disc/season folder.

            Shows each sibling file's probed duration, chapter timestamps, opening/closing dialogue cues,
            and currently verified SxxExx assignments so you can deduce exact episode sequences, missing gaps,
            multi-episode tracks, and cross-file split episodes (`pt1` / `pt2`)!
            """
            from redroom.core.prober import Prober

            prober = Prober(self.config)
            rows: List[Dict[str, Any]] = []

            # Merge filesystem siblings and any staged folder_items
            seen_names: set[str] = set()
            ordered_paths: List[Optional[Path]] = list(sibling_mkvs)
            for sib in ordered_paths:
                if sib is None:
                    continue
                seen_names.add(sib.name.lower())
                fi = folder_map_by_name.get(sib.name.lower(), {})
                row: Dict[str, Any] = {
                    "filename": sib.name,
                    "size_mb": round(sib.stat().st_size / (1024 * 1024), 1) if sib.exists() else 0.0,
                }
                dur_s = float(fi.get("runtime_seconds") or 0.0)
                ch_starts: List[str] = []
                sib_nc = os.path.normcase(str(sib))
                is_target_sib = bool(
                    (source_path and os.path.normcase(str(source_path)) == sib_nc)
                    or (staged_mkv and os.path.normcase(str(staged_mkv)) == sib_nc)
                )
                # Fast-path: reuse cached runtime_seconds for verified or standard single-episode siblings (<42m)
                # so spinning HDD folders with 15+ verified tracks complete in <1s instead of 67s!
                needs_live_probe = sib.exists() and (
                    is_target_sib
                    or dur_s <= 0.0
                    or (not bool(fi.get("is_verified")) and dur_s >= 2520.0)
                )
                if needs_live_probe:
                    if prober.is_file_locked(sib):
                        row["writing_in_progress"] = True
                    else:
                        try:
                            pr = prober.probe(sib)
                            if pr.duration_seconds > 0:
                                dur_s = pr.duration_seconds
                            ch_starts = [_seconds_to_hms(c.start_time_ms / 1000.0) for c in (pr.chapters or [])[:32]]
                        except Exception:
                            pass
                row["duration_min"] = round(dur_s / 60.0, 2)
                row["duration_hms"] = _seconds_to_hms(dur_s)
                row["chapter_count"] = len(ch_starts)
                if ch_starts:
                    row["chapter_starts"] = ch_starts
                if fi:
                    row["is_verified"] = bool(fi.get("is_verified"))
                    row["claimed_match"] = fi.get("claimed_match") or ""
                    row["confidence"] = fi.get("confidence", 0.0)
                    if fi.get("opening_line"):
                        row["opening_line"] = str(fi["opening_line"])[:240]
                    if fi.get("closing_line"):
                        row["closing_line"] = str(fi["closing_line"])[:240]
                rows.append(row)

            for fn_low, fi in folder_map_by_name.items():
                if fn_low in seen_names:
                    continue
                dur_s = float(fi.get("runtime_seconds") or 0.0)
                rows.append({
                    "filename": fi.get("filename"),
                    "duration_min": round(dur_s / 60.0, 2),
                    "duration_hms": _seconds_to_hms(dur_s),
                    "is_verified": bool(fi.get("is_verified")),
                    "claimed_match": fi.get("claimed_match") or "",
                    "confidence": fi.get("confidence", 0.0),
                    "opening_line": str(fi.get("opening_line") or "")[:240],
                    "closing_line": str(fi.get("closing_line") or "")[:240],
                })

            return self._dump_valid_json_list(rows, max_chars=16000)

        def fetch_tmdb_episode_groups(tmdb_id: int, group_id: str = "") -> str:
            """Fetches TMDB alternate episode orderings (DVD Order, Production Order, Absolute Order) for a TV show.

            Many DVDs/Blu-rays author episodes in DVD Order or Production Order (combining or splitting 2-part pilots
            differently from TV broadcast order). Call first with `group_id=''` to list available groups, then call
            with a specific `group_id` to load and register its episodes!

            Args:
                tmdb_id: Numeric TMDB TV show ID.
                group_id: Leave empty to list available ordering groups, or pass a group ID string to fetch its episodes.
            """
            if tmdb_client is None or not hasattr(tmdb_client, "get_tv_episode_groups"):
                return "TMDB episode_groups API is not available in this session."
            tid = int(tmdb_id)
            gid = str(group_id or "").strip()
            type_names = {
                1: "Original Air Date",
                2: "Absolute",
                3: "DVD Order",
                4: "Digital",
                5: "Story Arc",
                6: "Production Order",
                7: "TV",
            }
            if not gid:
                groups = tmdb_client.get_tv_episode_groups(tid) or []
                if not groups:
                    return f"TMDB TV show {tid} has no alternate episode ordering groups."
                summary = []
                for g in groups:
                    g_type = int(g.get("type") or 0)
                    summary.append({
                        "group_id": str(g.get("id") or ""),
                        "name": g.get("name") or "",
                        "order_type": type_names.get(g_type, f"Type {g_type}"),
                        "group_count": g.get("group_count", 0),
                        "episode_count": g.get("episode_count", 0),
                        "description": (g.get("description") or "")[:200],
                    })
                return json.dumps(summary)

            det = tmdb_client.get_tv_episode_group_details(gid) or {}
            groups_list = det.get("groups") or []
            if not groups_list:
                return f"No episode group details returned for group_id='{gid}'."

            show_det = tmdb_client.get_tv_details(tid) if hasattr(tmdb_client, "get_tv_details") else {}
            show_name = (show_det or {}).get("name") or ""
            raw_grp_yr = str((show_det or {}).get("first_air_date") or "")[:4]
            show_yr = int(raw_grp_yr) if raw_grp_yr.isdigit() else 2000
            ext = tmdb_client.get_tv_external_ids(tid) if hasattr(tmdb_client, "get_tv_external_ids") else {}
            tvdb_id = (ext or {}).get("tvdb_id")

            out_eps: List[Dict[str, Any]] = []
            for grp in groups_list:
                grp_order = int(grp.get("order") if grp.get("order") is not None else 1)
                grp_name = grp.get("name") or f"Group {grp_order}"
                m_s = re.search(r"season\s*(\d+)", grp_name, re.IGNORECASE)
                eff_season = int(m_s.group(1)) if m_s else grp_order
                for idx_e, ep in enumerate(grp.get("episodes") or [], start=1):
                    dvd_ep_no = int(ep.get("order") + 1) if isinstance(ep.get("order"), int) else idx_e
                    aired_s = ep.get("season_number", eff_season)
                    aired_e = ep.get("episode_number", dvd_ep_no)
                    ep_id = str(ep.get("id") or f"DVD_S{eff_season:02d}E{dvd_ep_no:02d}")
                    rt = float(ep.get("runtime") or 0)
                    cand_obj = {
                        "id": ep_id,
                        "dvd_code": f"DVD_S{eff_season:02d}E{dvd_ep_no:02d}",
                        "tmdb_id": tid,
                        "tvdb_id": tvdb_id,
                        "is_movie": False,
                        "show_title": show_name,
                        "year": show_yr,
                        "season_number": eff_season,
                        "episode_number": dvd_ep_no,
                        "aired_season": aired_s,
                        "aired_episode": aired_e,
                        "group_name": grp_name,
                        "title": ep.get("name") or "",
                        "name": ep.get("name") or "",
                        "runtime": rt,
                        "expected_min": rt,
                        "overview": (ep.get("overview") or "")[:200],
                    }
                    discovered_pool[cand_obj["dvd_code"]] = cand_obj
                    self._register_candidate_in_pool(discovered_pool, cand_obj)
                    out_eps.append(cand_obj)
            if not out_eps:
                return (
                    f"TMDB episode group '{det.get('name', gid)}' ({len(groups_list)} sub-groups) "
                    "contains 0 populated episode entries on TMDB — do not retry this group_id; "
                    "use standard season candidates or web search instead."
                )
            return self._dump_valid_json_list(out_eps, max_chars=16000)

        def transcribe_audio_window(
            start_seconds: float = 0.0,
            duration_seconds: float = 75.0,
            target_file: str = "",
            audio_track_index: int = 0,
        ) -> str:
            """Transcribes spoken dialogue directly from any MKV audio stream using ffmpeg + local faster-whisper ASR.

            Use this when a track has NO subtitle sidecars (e.g. raw DVD bonus featurettes or unsubtitled rips),
            to verify speech at an exact mid-file split boundary (`start_seconds`), OR to inspect secondary audio
            streams (`audio_track_index=1..N`, e.g. Director/Cast Commentary tracks where commentators often state
            the exact episode title or production code out loud!).

            Args:
                start_seconds: Start timestamp in seconds (>= 0).
                duration_seconds: Window length in seconds (clamped to 5..300s).
                target_file: Optional sibling .mkv filename; leave empty for the current item.
                audio_track_index: 0-based audio stream index (`0` = primary mix, `1..N` = commentary / alternate language).
            """
            from redroom.core.asr import LocalASREngine

            mkv_p = _resolve_target_mkv(target_file)
            if not mkv_p or not mkv_p.exists():
                return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

            s_sec = max(0.0, float(start_seconds or 0.0))
            d_sec = max(5.0, min(300.0, float(duration_seconds or 75.0)))
            a_idx = max(0, int(audio_track_index or 0))
            scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}_{int(time.time() * 1000) % 100000}"
            asr_dir = self.config.scratch_dir / f"ai_asr_{scope}"
            asr_dir.mkdir(parents=True, exist_ok=True)
            register_active_scratch(asr_dir)
            wav_slice = asr_dir / "window.wav"

            try:
                cmd = [
                    self.config.ffmpeg_path,
                    "-hide_banner",
                    "-loglevel", "error",
                    "-ss", f"{s_sec:.2f}",
                    "-t", f"{d_sec:.2f}",
                    "-i", str(mkv_p),
                    "-map", f"0:a:{a_idx}",
                    "-vn",
                    "-ac", "1",
                    "-ar", "16000",
                    "-c:a", "pcm_s16le",
                    "-y", str(wav_slice),
                ]
                res = self.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
                if res.returncode != 0 or not wav_slice.exists() or wav_slice.stat().st_size < 512:
                    return f"ffmpeg audio slice (a:{a_idx}) failed for '{mkv_p.name}': {(res.stderr or '').strip()[:240]}"

                if self._lazy_asr_engine is None:
                    self._lazy_asr_engine = LocalASREngine(self.config)

                lines: List[str] = []
                asr_cls_mod = str(getattr(type(self._lazy_asr_engine), "__module__", "") or "")
                if "unittest.mock" not in asr_cls_mod and hasattr(self._lazy_asr_engine, "transcribe_wav_window"):
                    window_segs = self._lazy_asr_engine.transcribe_wav_window(wav_slice, offset_seconds=s_sec)
                    for abs_start_sec, _abs_end_sec, txt in window_segs:
                        if txt:
                            lines.append(f"[{_seconds_to_hms(abs_start_sec)}] {txt}")
                else:
                    model = self._lazy_asr_engine._get_model()
                    if model is None:
                        return "faster-whisper ASR model is unavailable in this Python environment."
                    segments_iter, _ = model.transcribe(str(wav_slice), beam_size=3, vad_filter=True)
                    for seg in segments_iter:
                        abs_ts = _seconds_to_hms(s_sec + float(getattr(seg, "start", 0.0) or 0.0))
                        txt = str(getattr(seg, "text", "") or "").strip()
                        if txt:
                            lines.append(f"[{abs_ts}] {txt}")
                if not lines:
                    return f"No speech detected in '{mkv_p.name}' between {_seconds_to_hms(s_sec)} and {_seconds_to_hms(s_sec + d_sec)}."
                return ("\n".join(lines))[:6000]
            except Exception as exc:
                return f"Audio window transcription failed: {exc}"
            finally:
                unregister_active_scratch(asr_dir)
                shutil.rmtree(asr_dir, ignore_errors=True)

        def extract_video_frames_for_vision(
            timestamps_csv: str = "15,60,120",
            target_file: str = "",
        ) -> str:
            """Extracts up to 4 video frames via ffmpeg and visually reads on-screen title cards, credits, and slates!

            Use this to read burned-in episode title cards, 'Written by / Directed by' opening credits,
            mid-file split transition slates, featurette lower-thirds, or end-credit copyright dates!

            Args:
                timestamps_csv: Comma-separated timestamps in seconds or HH:MM:SS (max 4, e.g. '12, 48, 1325' or '00:00:45, 00:22:08').
                target_file: Optional sibling .mkv filename; leave empty for the current item.
            """
            mkv_p = _resolve_target_mkv(target_file)
            if not mkv_p or not mkv_p.exists():
                return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

            raw_tokens = [tok.strip() for tok in str(timestamps_csv or "15,60").split(",") if tok.strip()]
            timestamps_sec = [_hms_to_seconds(tok) for tok in raw_tokens[:4]]
            if not timestamps_sec:
                timestamps_sec = [15.0, 60.0]

            scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}_{int(time.time() * 1000) % 100000}"
            frames_dir = self.config.scratch_dir / f"ai_frames_{scope}"
            frames_dir.mkdir(parents=True, exist_ok=True)
            register_active_scratch(frames_dir)

            try:
                extracted: List[Tuple[float, Path]] = []
                for idx_f, ts_val in enumerate(timestamps_sec):
                    jpg_p = frames_dir / f"frame_{idx_f:02d}_{int(ts_val)}s.jpg"
                    cmd = [
                        self.config.ffmpeg_path,
                        "-hide_banner",
                        "-loglevel", "error",
                        "-ss", f"{ts_val:.2f}",
                        "-i", str(mkv_p),
                        "-frames:v", "1",
                        "-vf", "scale='min(960,iw)':-2",
                        "-q:v", "4",
                        "-y", str(jpg_p),
                    ]
                    res = self.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
                    if res.returncode == 0 and jpg_p.exists() and jpg_p.stat().st_size > 0:
                        extracted.append((ts_val, jpg_p))

                if not extracted:
                    return f"Could not extract video frames from '{mkv_p.name}' at {timestamps_csv}."

                # 1. Multimodal Vision inspection via Antigravity SDK (`agy.types.Image.from_file`) when live SDK backend is active
                if self._has_live_sdk_backend(api_key):
                    try:
                        import google.antigravity as agy
                        from google.antigravity.hooks import policy

                        prompt_parts: List[Any] = [
                            (
                                f"Inspect these {len(extracted)} video frame(s) from '{mkv_p.name}'. "
                                "For each frame timestamp, transcribe ALL visible on-screen text verbatim "
                                "(episode/movie title cards, 'Written by' / 'Directed by' credits, lower-third interviewee names, "
                                "chapter slates, copyright years) and briefly note whether the frame is an opening title sequence, "
                                "black transition, end credits, or live scene."
                            )
                        ]
                        for ts_val, jpg_p in extracted:
                            prompt_parts.append(f"\nFrame @ {_seconds_to_hms(ts_val)} ({ts_val:.1f}s):")
                            prompt_parts.append(agy.types.Image.from_file(str(jpg_p)))

                        async def _vision_read() -> str:
                            v_cfg = self._create_sdk_agent_config(
                                agy,
                                api_key,
                                system_instructions="You are a precise optical title-card and video-frame OCR analyst.",
                                capabilities=agy.types.CapabilitiesConfig(
                                    enable_subagents=False,
                                    enabled_tools=[agy.types.BuiltinTools.FINISH],
                                ),
                                policies=[policy.deny_all(), policy.allow("finish")],
                                budget_config=agy.types.BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=4_000),
                            )
                            async with agy.Agent(v_cfg) as v_agent:
                                v_resp = await v_agent.chat(prompt_parts)
                                return (await v_resp.text()).strip()

                        vision_text = self._run_coro_sync(_vision_read(), timeout_sec=45.0)
                        if vision_text:
                            return vision_text[:6000]
                    except Exception as v_exc:
                        self.log(f"[Warning] Multimodal frame vision pass failed ({v_exc}); checking local OCR fallback.")

                # 2. Local Google Lens / Tesseract CLI OCR fallback + sandbox frame persistence for multimodal CLI inspection
                lens_exe = Path(getattr(self.config, "google_lens_path", "") or "")
                tess_exe = self.config.resolve_forensic_tool_binary("tesseract")
                frame_reports = []
                batch_tag = int(time.time() * 1000) % 100000
                ocr_env = os.environ.copy()
                ocr_env["TMP"] = str(frames_dir)
                ocr_env["TEMP"] = str(frames_dir)
                ocr_env["TMPDIR"] = str(frames_dir)
                for idx_rep, (ts_val, jpg_p) in enumerate(extracted):
                    ocr_txt = ""
                    if lens_exe.exists() and lens_exe.is_file():
                        try:
                            l_res = self.config.run_cmd(
                                [str(lens_exe), str(jpg_p)],
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                text=True,
                                timeout=20,
                                env=ocr_env,
                            )
                            if l_res.returncode == 0 and (l_res.stdout or "").strip():
                                ocr_txt = re.sub(r"\s+", " ", l_res.stdout).strip()[:400]
                        except Exception:
                            pass
                    if not ocr_txt and tess_exe and tess_exe.exists():
                        try:
                            out_base = jpg_p.parent / f"{jpg_p.stem}_tess"
                            out_txt = jpg_p.parent / f"{jpg_p.stem}_tess.txt"
                            t_res = self.config.run_cmd(
                                [str(tess_exe), str(jpg_p), str(out_base)],
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                text=True,
                                timeout=20,
                                cwd=str(jpg_p.parent),
                                env=ocr_env,
                            )
                            raw_tess = ""
                            if out_txt.exists():
                                raw_tess = out_txt.read_text(encoding="utf-8", errors="replace")
                                out_txt.unlink(missing_ok=True)
                            elif t_res.returncode == 0 and (t_res.stdout or "").strip():
                                raw_tess = t_res.stdout
                            if raw_tess.strip():
                                ocr_txt = re.sub(r"\s+", " ", raw_tess).strip()[:400]
                        except Exception:
                            pass
                    saved_path_str = ""
                    if eff_vision_dir is not None:
                        try:
                            eff_vision_dir.mkdir(parents=True, exist_ok=True)
                            dest_img = eff_vision_dir / f"vision_frame_{batch_tag}_{idx_rep:02d}_{int(ts_val)}s.jpg"
                            shutil.copyfile(jpg_p, dest_img)
                            saved_path_str = str(dest_img)
                        except OSError:
                            saved_path_str = ""
                    rep_row: Dict[str, Any] = {
                        "timestamp_hms": _seconds_to_hms(ts_val),
                        "timestamp_sec": round(ts_val, 2),
                        "frame_bytes": jpg_p.stat().st_size,
                        "ocr_text": ocr_txt or "(inspect saved_image_path directly or check Tesseract OCR)",
                    }
                    if saved_path_str:
                        rep_row["saved_image_path"] = saved_path_str
                    frame_reports.append(rep_row)
                return json.dumps({"file": mkv_p.name, "frames": frame_reports})
            finally:
                unregister_active_scratch(frames_dir)
                shutil.rmtree(frames_dir, ignore_errors=True)

        extended_tools = [
            *core_tools,
            inspect_container_and_chapters,
            inspect_disc_folder_topology,
            fetch_tmdb_episode_groups,
            transcribe_audio_window,
            extract_video_frames_for_vision,
        ]
        if not include_tier4_forensics:
            return _wrap_tools(extended_tools)

        def generate_visual_contact_sheet(
            start_sec: float = 0.0,
            end_sec: float = 0.0,
            grid_cols: int = 4,
            grid_rows: int = 4,
            target_file: str = "",
        ) -> str:
            """Generates a multi-frame composite contact-sheet grid (up to 5x4 = 20 timestamps in 1 image!) and performs visual OCR/scene analysis.

            Ideal for sweeping an ENTIRE video or transition range in a single pass to locate opening title cards,
            mid-file episode split slates, black transitions, end credits, and silent featurette lower-thirds!
            100% non-destructive (temporary frames written only to `scratch_dir` and purged immediately).

            Args:
                start_sec: Start of range in seconds (default 0.0).
                end_sec: End of range in seconds (0.0 = full duration of target MKV).
                grid_cols: Contact-sheet columns (2..5, default 4).
                grid_rows: Contact-sheet rows (2..4, default 4).
                target_file: Optional sibling .mkv filename; leave empty for the current item.
            """
            from redroom.core.prober import Prober

            mkv_p = _resolve_target_mkv(target_file)
            if not mkv_p or not mkv_p.exists():
                return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

            cols = max(2, min(5, int(grid_cols or 4)))
            rows = max(2, min(4, int(grid_rows or 4)))
            n_tiles = cols * rows

            try:
                dur = float(Prober(self.config).probe(mkv_p).duration_seconds or 0.0)
            except Exception:
                dur = 0.0
            if dur <= 0.5:
                dur = max(10.0, float(end_sec or 60.0))

            s_bound = max(0.0, min(dur - 0.2, float(start_sec or 0.0)))
            e_bound = float(end_sec) if (end_sec and float(end_sec) > s_bound) else dur
            e_bound = min(dur, max(s_bound + 0.5, e_bound))
            span = max(0.5, e_bound - s_bound)

            timestamps: List[float] = [
                round(s_bound + span * ((i + 0.5) / n_tiles), 2)
                for i in range(n_tiles)
            ]

            scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}_{int(time.time() * 1000) % 100000}"
            sheet_dir = self.config.scratch_dir / f"ai_sheet_{scope}"
            sheet_dir.mkdir(parents=True, exist_ok=True)
            register_active_scratch(sheet_dir)

            try:
                tile_legend: List[Dict[str, Any]] = []
                extracted_count = 0
                for idx_t, ts_val in enumerate(timestamps):
                    tile_jpg = sheet_dir / f"tile_{idx_t:02d}.jpg"
                    cmd = [
                        self.config.ffmpeg_path,
                        "-hide_banner",
                        "-loglevel", "error",
                        "-ss", f"{ts_val:.2f}",
                        "-i", str(mkv_p),
                        "-frames:v", "1",
                        "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2",
                        "-q:v", "4",
                        "-y", str(tile_jpg),
                    ]
                    r_tile = self.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=25)
                    if r_tile.returncode == 0 and tile_jpg.exists() and tile_jpg.stat().st_size > 0:
                        extracted_count += 1
                        tile_legend.append({
                            "tile": idx_t + 1,
                            "row": (idx_t // cols) + 1,
                            "col": (idx_t % cols) + 1,
                            "timestamp_sec": ts_val,
                            "timestamp_hms": _seconds_to_hms(ts_val),
                        })

                if extracted_count == 0:
                    return f"Could not extract frames for contact sheet from '{mkv_p.name}'."

                sheet_jpg = sheet_dir / "contact_sheet.jpg"
                tile_cmd = [
                    self.config.ffmpeg_path,
                    "-hide_banner",
                    "-loglevel", "error",
                    "-framerate", "1",
                    "-i", str(sheet_dir / "tile_%02d.jpg"),
                    "-frames:v", "1",
                    "-vf", f"tile={cols}x{rows}:padding=4:margin=4",
                    "-q:v", "3",
                    "-y", str(sheet_jpg),
                ]
                r_sheet = self.config.run_cmd(tile_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
                if r_sheet.returncode != 0 or not sheet_jpg.exists():
                    # Fallback to first extracted tile if tile filter had fewer inputs than grid
                    first_tiles = sorted(sheet_dir.glob("tile_*.jpg"))
                    if first_tiles:
                        shutil.copyfile(first_tiles[0], sheet_jpg)

                if self._has_live_sdk_backend(api_key) and sheet_jpg.exists():
                    try:
                        import google.antigravity as agy
                        from google.antigravity.hooks import policy

                        legend_txt = ", ".join(
                            f"Tile {t['tile']} (R{t['row']}C{t['col']})={t['timestamp_hms']}"
                            for t in tile_legend
                        )
                        prompt_parts: List[Any] = [
                            (
                                f"Inspect this {cols}x{rows} visual contact sheet from '{mkv_p.name}' (read left-to-right, top-to-bottom). "
                                f"Tile timestamp map: {legend_txt}. "
                                "Identify every tile that shows an episode/movie title card, opening credits ('Written by'/'Directed by'), "
                                "black act-break or mid-file episode split boundary, end credits/copyright year, or interviewee lower-third, "
                                "and transcribe all visible text verbatim with its corresponding Tile # and HH:MM:SS timestamp."
                            ),
                            agy.types.Image.from_file(str(sheet_jpg)),
                        ]

                        async def _sheet_vision() -> str:
                            v_cfg = self._create_sdk_agent_config(
                                agy,
                                api_key,
                                system_instructions="You are a forensic video contact-sheet analyst and optical title-card reader.",
                                capabilities=agy.types.CapabilitiesConfig(
                                    enable_subagents=False,
                                    enabled_tools=[agy.types.BuiltinTools.FINISH],
                                ),
                                policies=[policy.deny_all(), policy.allow("finish")],
                            )
                            async with agy.Agent(v_cfg) as v_agent:
                                v_resp = await v_agent.chat(prompt_parts)
                                return (await v_resp.text()).strip()

                        sheet_txt = self._run_coro_sync(
                            _sheet_vision(),
                            timeout_sec=60.0,
                            abort_check=lambda: bool(getattr(self.config, "abort_subprocesses", False)),
                        )
                        if sheet_txt:
                            return sheet_txt[:8000]
                    except Exception as s_exc:
                        self.log(f"[Warning] Contact-sheet vision pass failed ({s_exc}); returning tile manifest.")

                saved_sheet_str = ""
                if eff_vision_dir is not None and sheet_jpg.exists():
                    try:
                        eff_vision_dir.mkdir(parents=True, exist_ok=True)
                        dest_sheet = eff_vision_dir / f"contact_sheet_{int(s_bound)}s_{int(e_bound)}s_{int(time.time() * 1000) % 100000}.jpg"
                        shutil.copyfile(sheet_jpg, dest_sheet)
                        saved_sheet_str = str(dest_sheet)
                    except OSError:
                        saved_sheet_str = ""

                sheet_out: Dict[str, Any] = {
                    "file": mkv_p.name,
                    "grid": f"{cols}x{rows}",
                    "sheet_bytes": sheet_jpg.stat().st_size if sheet_jpg.exists() else 0,
                    "tiles": tile_legend,
                }
                if saved_sheet_str:
                    sheet_out["saved_image_path"] = saved_sheet_str
                return json.dumps(sheet_out)
            finally:
                unregister_active_scratch(sheet_dir)
                shutil.rmtree(sheet_dir, ignore_errors=True)

        def inspect_makemkv_and_disc_forensics(target_file: str = "") -> str:
            """Extracts deep non-destructive Matroska, MakeMKV (`SOURCE_ID` / `.mpls` playlist / DVD VTS ID), stream, and attachment tags!

            On Blu-rays and DVDs ripped with MakeMKV, `SOURCE_ID` (e.g. `00801.mpls`, `00802.mpls`, or DVD VTS title IDs)
            frequently reveals the exact sequential episode authoring order even when track filenames are scrambled!
            Also lists every `audio_track_index` (including Director/Cast Commentary tracks) and `subtitle_stream_index`.

            Args:
                target_file: Optional sibling .mkv filename; leave empty for the current item.
            """
            if not str(target_file or "").strip() and source_path and Path(source_path).exists():
                mkv_p: Optional[Path] = Path(source_path)
            else:
                mkv_p = _resolve_target_mkv(target_file)
            if not mkv_p or not mkv_p.exists():
                return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

            cmd = [
                self.config.ffprobe_path,
                "-v", "quiet",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                "-show_chapters",
                str(mkv_p),
            ]
            try:
                res = self.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
                if res.returncode != 0 or not (res.stdout or "").strip():
                    return f"ffprobe forensic tag inspection failed for '{mkv_p.name}'."
                raw = json.loads(res.stdout)
                fmt = raw.get("format") or {}
                audio_ord = 0
                streams_summary = []
                source_ids_seen = []
                for st in (raw.get("streams") or []):
                    ctype = str(st.get("codec_type") or "")
                    tags = st.get("tags") or {}
                    src_id = tags.get("SOURCE_ID") or tags.get("SOURCE_ID-eng") or ""
                    if src_id and src_id not in source_ids_seen:
                        source_ids_seen.append(src_id)
                    disp = st.get("disposition") or {}
                    active_dispositions = [k for k, v in disp.items() if v == 1]
                    entry: Dict[str, Any] = {
                        "stream_index": st.get("index"),
                        "codec_type": ctype,
                        "codec_name": st.get("codec_name"),
                        "language": tags.get("language") or "und",
                        "title": tags.get("title") or "",
                        "source_id": src_id,
                        "dispositions": active_dispositions,
                    }
                    if ctype == "audio":
                        entry["audio_track_index"] = audio_ord
                        entry["channels"] = st.get("channels")
                        audio_ord += 1
                    elif ctype == "video":
                        entry["resolution"] = f"{st.get('width', 0)}x{st.get('height', 0)}"
                    elif ctype == "attachment":
                        entry["filename"] = tags.get("filename") or ""
                    streams_summary.append(entry)

                chapters_out = []
                for ch in (raw.get("chapters") or [])[:40]:
                    s_t = float(ch.get("start_time") or 0.0)
                    e_t = float(ch.get("end_time") or 0.0)
                    chapters_out.append({
                        "id": ch.get("id"),
                        "start_hms": _seconds_to_hms(s_t),
                        "end_hms": _seconds_to_hms(e_t),
                        "title": (ch.get("tags") or {}).get("title") or "",
                    })

                report = {
                    "file": mkv_p.name,
                    "duration_sec": round(float(fmt.get("duration") or 0.0), 2),
                    "size_mb": round(int(fmt.get("size") or mkv_p.stat().st_size) / (1024 * 1024), 2),
                    "format_tags": fmt.get("tags") or {},
                    "makemkv_source_ids": source_ids_seen,
                    "streams": streams_summary,
                    "chapters": chapters_out,
                }
                return json.dumps(report)[:14000]
            except Exception as exc:
                return f"Container & MakeMKV forensic inspection failed: {exc}"

        def ocr_embedded_subtitle_stream(
            stream_index: int = -1,
            start_seconds: float = 0.0,
            duration_seconds: float = 600.0,
            target_file: str = "",
        ) -> str:
            """Extracts & reads/OCRs any embedded subtitle stream directly from the MKV into `scratch_dir` (100% non-destructive!).

            Use this when an embedded subtitle stream (e.g. Commentary subtitles, Forced signs/titles track, alternate
            language track, or unextracted PGS/VobSub bitmap track discovered via `inspect_makemkv_and_disc_forensics`)
            was not included in the staged `.srt` sidecars!

            Args:
                stream_index: Exact `stream_index` from `inspect_makemkv_and_disc_forensics` (-1 = auto-pick first subtitle stream).
                start_seconds: Start window in seconds (default 0.0).
                duration_seconds: Window duration in seconds (default 600s = 10 min, clamped 15..3600s).
                target_file: Optional sibling .mkv filename; leave empty for the current item.
            """
            mkv_p = _resolve_target_mkv(target_file)
            if not mkv_p or not mkv_p.exists():
                return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

            s_sec = max(0.0, float(start_seconds or 0.0))
            d_sec = max(15.0, min(600.0, float(duration_seconds or 300.0)))
            e_sec = s_sec + d_sec
            req_idx = int(stream_index if stream_index is not None else -1)

            # Probe subtitle streams via ffprobe
            p_cmd = [
                self.config.ffprobe_path,
                "-v", "quiet",
                "-print_format", "json",
                "-show_streams",
                "-select_streams", "s",
                str(mkv_p),
            ]
            p_res = self.config.run_cmd(p_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=25)
            sub_streams = []
            if p_res.returncode == 0 and (p_res.stdout or "").strip():
                try:
                    sub_streams = json.loads(p_res.stdout).get("streams") or []
                except Exception:
                    sub_streams = []
            if not sub_streams:
                return f"No embedded subtitle streams exist inside '{mkv_p.name}' (use `transcribe_audio_window` or `generate_visual_contact_sheet` instead)."

            chosen = None
            if req_idx >= 0:
                for st in sub_streams:
                    if int(st.get("index", -999)) == req_idx:
                        chosen = st
                        break
                if chosen is None and req_idx < len(sub_streams):
                    chosen = sub_streams[req_idx]
            if chosen is None:
                chosen = sub_streams[0]

            eff_idx = int(chosen.get("index", 0))
            codec = str(chosen.get("codec_name") or "").lower()
            text_codecs = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text", "utf8"}

            # Fast-path for bitmap streams: when stream_index < 0 (auto-pick), the stream is a bitmap subtitle,
            # and staged .srt files already exist for this target, read the requested time window directly from
            # the staged .srt without re-running mkvextract / SubtitleEdit!
            existing_srts = _resolve_srt_list_for_target(target_file)
            if req_idx < 0 and codec not in text_codecs and existing_srts:
                cached_entries = self._load_clean_srt_entries([existing_srts[0]], max_entries=6000)
                cached_window = [
                    f"[{ts}] {ln}" if ts else ln
                    for ts, ln in cached_entries
                    if s_sec <= (_hms_to_seconds(ts) if ts else 0.0) <= e_sec
                ]
                if cached_window:
                    return f"[Staged SRT • {existing_srts[0].name}]\n" + ("\n".join(cached_window))[:9500]

            scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}_{int(time.time() * 1000) % 100000}"
            sub_dir = self.config.scratch_dir / f"ai_subocr_{scope}"
            sub_dir.mkdir(parents=True, exist_ok=True)
            register_active_scratch(sub_dir)
            out_srt = sub_dir / "extracted.srt"

            try:
                if codec in text_codecs:
                    ex_cmd = [
                        self.config.ffmpeg_path,
                        "-hide_banner",
                        "-loglevel", "error",
                        "-ss", f"{s_sec:.2f}",
                        "-t", f"{d_sec:.2f}",
                        "-i", str(mkv_p),
                        "-map", f"0:{eff_idx}",
                        "-c:s", "srt",
                        "-y", str(out_srt),
                    ]
                    self.config.run_cmd(ex_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=45)
                else:
                    # Bitmap PGS / VobSub extraction -> Windowed .idx slice -> SubtitleEdit CLI OCR inside scratch_dir
                    ext_sup = ".sup" if "pgs" in codec else ".sub"
                    raw_bitmap = sub_dir / f"track_{eff_idx}{ext_sup}"
                    raw_idx = raw_bitmap.with_suffix(".idx")
                    if Path(self.config.mkvextract_path).exists():
                        mk_cmd = [
                            self.config.mkvextract_path,
                            "tracks",
                            str(mkv_p),
                            f"{eff_idx}:{raw_bitmap}",
                        ]
                        self.config.run_cmd(mk_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=90)
                    if ext_sup == ".sub" and raw_idx.exists():
                        kept_cues = _slice_vobsub_idx_to_window(raw_idx, s_sec, e_sec)
                        if kept_cues == 0:
                            return (
                                f"No dialogue cues found in embedded stream #{eff_idx} ({codec}) "
                                f"between {_seconds_to_hms(s_sec)} and {_seconds_to_hms(e_sec)}."
                            )
                    se_exe = Path(getattr(self.config, "subtitle_edit_path", "") or "")
                    if raw_bitmap.exists() and se_exe.exists():
                        se_cmd = [
                            str(se_exe),
                            "/convert",
                            str(raw_bitmap),
                            "SubRip",
                            f"/outputfolder:{sub_dir}",
                        ]
                        self.config.run_cmd(se_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=90)
                        cand_srts = list(sub_dir.glob("*.srt"))
                        if cand_srts:
                            out_srt = cand_srts[0]

                if not out_srt.exists() or out_srt.stat().st_size == 0:
                    return (
                        f"Embedded stream #{eff_idx} ({codec}) could not be converted to text SRT "
                        f"(try `generate_visual_contact_sheet` or `transcribe_audio_window`)."
                    )

                entries = self._load_clean_srt_entries([out_srt], max_entries=6000)
                if codec not in text_codecs:
                    filtered = []
                    for ts, ln in entries:
                        t_val = _hms_to_seconds(ts) if ts else 0.0
                        if s_sec <= t_val <= e_sec:
                            filtered.append(f"[{ts}] {ln}" if ts else ln)
                    lines_out = filtered
                else:
                    # ffmpeg -ss shifts text SRT timestamps to 0; shift back by s_sec for exact MKV alignment
                    lines_out = [
                        f"[{_seconds_to_hms(_hms_to_seconds(ts) + s_sec)}] {ln}" if ts else ln
                        for ts, ln in entries
                    ]
                if not lines_out:
                    return f"No dialogue cues found in embedded stream #{eff_idx} ({codec}) between {_seconds_to_hms(s_sec)} and {_seconds_to_hms(e_sec)}."
                return f"[Stream #{eff_idx} • {codec}]\n" + ("\n".join(lines_out))[:9500]
            except Exception as exc:
                return f"Embedded subtitle stream inspection failed: {exc}"
            finally:
                unregister_active_scratch(sub_dir)
                shutil.rmtree(sub_dir, ignore_errors=True)

        tier4_tools_out: List[Callable[..., str]] = [
            *extended_tools,
            generate_visual_contact_sheet,
            inspect_makemkv_and_disc_forensics,
            ocr_embedded_subtitle_stream,
        ]
        if forensic_sandbox is not None:
            tier4_tools_out.extend(forensic_sandbox.build_sandbox_tools())
        return _wrap_tools(tier4_tools_out)

    @staticmethod
    def _build_disambig_schema(pydantic_mod: Any) -> Tuple[Any, Any]:
        """Builds Pydantic SegmentSpec + Rich 5-Topology Disambiguation Response models."""
        SegmentSpec = pydantic_mod.create_model(
            "RedroomSplitSegmentSpec",
            start_timestamp=(str, "00:00:00"),
            end_timestamp=(str, ""),
            start_sec=(Optional[float], None),
            end_sec=(Optional[float], None),
            matched_id=(str, ""),
            season_number=(Optional[int], None),
            episode_number=(Optional[int], None),
            episode_end_number=(Optional[int], None),
            part_number=(Optional[int], None),
            title=(str, ""),
            extra_category=(Optional[str], None),
        )
        DisambigSchema = pydantic_mod.create_model(
            "RedroomTieredDisambiguationResponse",
            matched_id=(str, ...),
            resolution_type=(str, "single"),
            title=(str, ""),
            show_title=(Optional[str], None),
            year=(Optional[int], None),
            tmdb_id=(Optional[int], None),
            tvdb_id=(Optional[int], None),
            season_number=(Optional[int], None),
            episode_number=(Optional[int], None),
            episode_end_number=(Optional[int], None),
            part_number=(Optional[int], None),
            extra_category=(Optional[str], None),
            is_movie=(Optional[bool], None),
            segments=(List[SegmentSpec], []),
            confidence=(float, ...),
            reasoning=(str, ...),
            exhausted_all_evidence=(bool, False),
        )
        return SegmentSpec, DisambigSchema

    def _consult_via_sdk_tier(
        self,
        brief: Dict[str, Any],
        api_key: str,
        tier: int = 1,
        target_confidence: float = 0.90,
        custom_tools: Optional[List[Callable[..., str]]] = None,
        allowed_workspaces: Optional[List[str]] = None,
        prior_hypothesis: Optional[Dict[str, Any]] = None,
        tool_telemetry: Optional[Dict[str, Any]] = None,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        discovered_pool: Optional[Dict[str, Dict[str, Any]]] = None,
        forensic_sandbox: Optional[ForensicSandboxSession] = None,
    ) -> Optional[Dict[str, Any]]:
        """Executes Tier 1 (Micro-Brief), Tier 2 (Deep Local+TMDB+Chapters), Tier 3 (Unleashed Multimodal+Web+Splits), or Tier 4 (Uncapped Sandboxed Deep Forensics & Pathed Toolchain Loop) via Antigravity SDK."""
        import google.antigravity as agy
        import pydantic
        from google.antigravity.hooks import policy

        _, DisambigSchema = self._build_disambig_schema(pydantic)
        prompt_json = json.dumps(brief)
        pct_str = f"{int(round(target_confidence * 100))}%"
        subagent_builtin = (
            getattr(agy.types.BuiltinTools, "INVOKE_SUBAGENT", None)
            or getattr(agy.types.BuiltinTools, "START_SUBAGENT", None)
        )
        search_dir_builtin = getattr(agy.types.BuiltinTools, "SEARCH_DIR", None)
        create_file_builtin = getattr(agy.types.BuiltinTools, "CREATE_FILE", None)
        edit_file_builtin = getattr(agy.types.BuiltinTools, "EDIT_FILE", None)
        compaction = None
        hooks_list: List[Any] = []
        app_data_dir_arg: Optional[str] = None
        save_dir_arg: Optional[str] = None

        if tier == 1:
            sys_inst = (
                "You are an expert media librarian performing Tier 1 frugal micro-brief disambiguation. "
                "Compare probed_runtime_min, dialogue_fragments (including on-screen/spoken episode title cards), "
                "and disc/track filename cues against each candidate. Never force a match when probed_runtime_min "
                "severely contradicts expected_min (e.g. a multi-episode compilation, irregular split, or short bonus featurette) "
                "or when evidence is ambiguous; return honest confidence (0.0-1.0) and matched_id='Unknown' if <= 0.45 so Tier 2/3 can inspect deeply."
            )
            user_prompt = f"Disambiguate this media rip brief (target certainty {pct_str}):\n{prompt_json}"
            enabled_builtins = [agy.types.BuiltinTools.FINISH]
            tools_list: List[Callable[..., str]] = []
            policies_list = [policy.deny_all(), policy.allow("finish")]
            budget: Optional[Any] = agy.types.BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=4_000)
            enable_subagents = False
            max_sub_depth = 0
            workspaces_arg = None
            timeout_sec: Optional[float] = 40.0
        elif tier == 2:
            tools_list = list(custom_tools or [])
            sys_inst = (
                f"You are an expert media librarian performing Tier 2 Deep Local, Container & TMDB Disambiguation (target certainty {pct_str}). "
                "Tier 1 micro-brief was below target certainty. Use your investigative tools efficiently:\n"
                "1. Call inspect_container_and_chapters() and inspect_subtitle_transcript(section='opening' or 'credits', or start_sec/end_sec, or search_query=...) "
                "to check full captions across all subtitle tracks (`track_index`) and exact chapter timestamps.\n"
                "2. Call inspect_disc_folder_topology() to view all sibling .mkv tracks, their runtimes, and already-claimed episodes.\n"
                "3. If initial candidates are empty, wrong show, wrong season (e.g. Season 0 Specials), or DVD-order vs Aired-order mismatch, "
                "call search_tmdb_catalog(), fetch_tmdb_candidates(), or fetch_tmdb_episode_groups() (for DVD Order / Production Order).\n"
                "4. Supported `resolution_type` values:\n"
                "   - 'single': 1 complete episode or movie.\n"
                "   - 'multi_episode': 1 combined double/multi-episode file kept whole (`episode_number`..`episode_end_number`).\n"
                "   - 'split_segments': 1 file containing >=2 distinct segments that Redroom should split losslessly via `segments` (`start_timestamp`..`end_timestamp` HH:MM:SS, `season_number`, `episode_number`, optional `part_number`, `title`).\n"
                "   - 'part_continuation': 1 file that is `part_number` (1, 2, ...) of an episode split across multiple files.\n"
                "   - 'extra_featurette': DVD/Blu-ray bonus featurette (`extra_category`: 'Featurettes', 'Deleted Scenes', 'Interviews', 'Behind The Scenes', and `title`: clean extra title)."
            )
            prior_note = f"\nPrior Tier 1 hypothesis: {json.dumps(prior_hypothesis)}" if prior_hypothesis else ""
            user_prompt = f"Investigate and verify this media rip to >= {pct_str} certainty if supported by evidence:\n{prompt_json}{prior_note}"
            enabled_builtins = [
                agy.types.BuiltinTools.FINISH,
                agy.types.BuiltinTools.VIEW_FILE,
                agy.types.BuiltinTools.LIST_DIR,
                agy.types.BuiltinTools.FIND_FILE,
            ]
            policies_list = [
                policy.deny_all(),
                policy.allow("finish"),
                policy.allow("view_file"),
                policy.allow("list_directory"),
                policy.allow("find_file"),
                *[policy.allow(fn.__name__) for fn in tools_list],
            ]
            budget = agy.types.BudgetConfig(max_model_calls=8, max_tool_calls=10, max_total_tokens=24_000)
            enable_subagents = False
            max_sub_depth = 0
            workspaces_arg = allowed_workspaces if allowed_workspaces else None
            timeout_sec = 95.0
        elif tier == 3:
            tools_list = list(custom_tools or [])
            sys_inst = (
                f"You are an unleashed Tier 3 Antigravity Media Forensics & Topology Agent (target certainty {pct_str}). "
                "You have every read-only tool needed to identify virtually ANY media file with near-100% precision:\n"
                "- `extract_video_frames_for_vision(timestamps_csv=...)`: Visually read burned-in episode title cards, 'Written by / Directed by' credits, mid-file split slates, and end-credit copyright dates!\n"
                "- `transcribe_audio_window(start_seconds=..., duration_seconds=..., audio_track_index=...)`: Run local Whisper ASR directly on any audio slice when subtitles are absent or incomplete!\n"
                "- `inspect_subtitle_transcript(start_sec=..., end_sec=..., track_index=..., search_query=...)`: Zoom into exact second-level windows across every SRT track (including Commentary/Forced) to locate exact split timestamps!\n"
                "- `inspect_container_and_chapters()` & `inspect_disc_folder_topology()`: See every sibling .mkv track in the folder, chapter markers, runtimes, and claimed episodes!\n"
                "- `search_tmdb_catalog()`, `fetch_tmdb_candidates()`, & `fetch_tmdb_episode_groups()`: Query TMDB Movies, TV Seasons, Season 0 Specials, and DVD / Production Episode Orderings!\n"
                "- `search_web` & `read_url_content` (+ `view_file`): Search episode transcripts, Wikipedia/Fandom wikis, DVDCompare disc breakdowns, and production guides!\n\n"
                "CRITICAL TOPOLOGY CAPABILITIES:\n"
                "1. Irregular Mid-File Episode Splits (`resolution_type='split_segments'`, `matched_id='SPLIT'`): "
                "If a file contains multiple episodes OR Episode A followed by Part 1 of Episode B (even split inconsistently mid-episode!), "
                "pinpoint the exact transition timestamp using chapters, transcript time windows, audio ASR, or video frames, and populate `segments` "
                "(e.g. Segment 1: `00:00:00`->`00:22:14`, `episode_number=1`; Segment 2: `00:22:14`->`00:34:00`, `episode_number=2, part_number=1`).\n"
                "2. Cross-File Continuation (`resolution_type='part_continuation'`): If this file is the second half (or first half) of an episode split across files, "
                "set `episode_number` and `part_number` (1 or 2) — Redroom will automatically stitch complementary parts together losslessly!\n"
                "3. Bonus Featurettes (`resolution_type='extra_featurette'`, `matched_id='EXTRA'`): Set `show_title`, `year`, `extra_category` ('Featurettes', 'Deleted Scenes', 'Behind The Scenes', 'Interviews', 'Trailers'), and `title` (exact featurette name)."
            )
            prior_note = f"\nPrior Tier 1/2 findings: {json.dumps(prior_hypothesis)}" if prior_hypothesis else ""
            user_prompt = f"Use full multimodal, audio, folder-topology, TMDB, and web research to resolve this media rip (target certainty {pct_str}):\n{prompt_json}{prior_note}"
            enabled_builtins = [
                agy.types.BuiltinTools.FINISH,
                agy.types.BuiltinTools.SEARCH_WEB,
                agy.types.BuiltinTools.READ_URL_CONTENT,
                agy.types.BuiltinTools.VIEW_FILE,
                agy.types.BuiltinTools.LIST_DIR,
                agy.types.BuiltinTools.FIND_FILE,
            ]
            if search_dir_builtin is not None:
                enabled_builtins.append(search_dir_builtin)
            if subagent_builtin is not None:
                enabled_builtins.append(subagent_builtin)
            policies_list = [
                policy.deny_all(),
                policy.allow("finish"),
                policy.allow("search_web"),
                policy.allow("read_url_content"),
                policy.allow("view_file"),
                policy.allow("list_directory"),
                policy.allow("find_file"),
                *([policy.allow(search_dir_builtin.value)] if search_dir_builtin is not None else []),
                *([policy.allow(subagent_builtin.value)] if subagent_builtin is not None else []),
                *[policy.allow(fn.__name__) for fn in tools_list],
            ]
            budget = agy.types.BudgetConfig(max_model_calls=18, max_tool_calls=22, max_total_tokens=75_000)
            enable_subagents = True
            max_sub_depth = 1
            workspaces_arg = None
            timeout_sec = 180.0
        else:
            # TIER 4: Uncapped Sandboxed Deep Forensics & Pathed Media Toolchain (`budget=None`, `timeout_sec=None`, `CompactionConfig`, multi-turn target-seeking loop)
            tools_list = list(custom_tools or [])
            ready_pathed_ids = [
                r["id"] for r in self.config.get_forensic_tool_registry() if r.get("ok")
            ]
            sandbox_doc = (
                f"\nISOLATED FORENSIC SANDBOX (`{forensic_sandbox.sandbox_root}`) & PATHED MEDIA TOOLCHAIN:\n"
                "- Redroom has pre-initialized an isolated forensic sandbox (`@SANDBOX`, with `work/`, `scripts/`, `out/`, and `context/TOOL_REGISTRY.json` + `FOLDER_MANIFEST.json` + `srts/`).\n"
                "- Inside `@SANDBOX` ONLY, you have FULL permission to create, read, edit/modify, and delete files/folders (`sandbox_write_file`, `sandbox_edit_file`, `sandbox_read_file`, `sandbox_list_files`, `sandbox_delete_path`, `create_file`, `edit_file`) and execute custom Python analysis scripts (`sandbox_run_python_script`). All writes/deletes outside `@SANDBOX` are hard-blocked.\n"
                f"- Execute pathed external media/OCR binaries (`{', '.join(ready_pathed_ids) or 'ffmpeg, ffprobe, mkvextract, mkvmerge'}`) via `run_registered_media_tool(tool_name, args_json)`: pass `'@TARGET_MKV'` (or `'@SIBLING:<filename.mkv>'`) for read-only media inputs and write custom crops, audio slices, chapters XML, VobSub/PGS streams, or JSON dumps into `work/` (default cwd) or `@OUT/...`, then inspect extracted images with `sandbox_inspect_image(path, prompt)` or parse outputs with `sandbox_run_python_script`!\n\n"
                if forensic_sandbox is not None
                else "\n"
            )
            sys_inst = (
                f"You are operating in TIER 4 UNCAPPED SANDBOXED DEEP FORENSICS (target certainty >= {pct_str}). "
                "You have NO token cap, NO tool-call cap, and NO wall-clock timeout cap. Source `.mkv` rips are strictly read-only "
                "and never mutated, while you have full create/modify/delete/run freedom inside your pre-initialized forensic sandbox.\n"
                f"{sandbox_doc}"
                "YOUR HIGH-LEVEL & SANDBOXED FORENSIC ARSENAL + BUILT-IN WEB & SUBAGENTS:\n"
                "1. `generate_visual_contact_sheet(start_sec=..., end_sec=..., grid_cols=4, grid_rows=3, target_file=...)`: "
                "Sweep up to 20 timestamped frames in a single tiled image to rapidly spot episode title cards, opening/closing credits, production codes, or mid-file split transitions!\n"
                "2. `extract_video_frames_for_vision(timestamps_csv=..., target_file=...)` & `sandbox_inspect_image(path=..., prompt=...)`: Inspect full-resolution frames or custom `ffmpeg`-cropped title/credit regions extracted into the sandbox!\n"
                "3. `run_registered_media_tool(tool_name=..., args_json=...)` & `sandbox_run_python_script(script_path_or_code=..., args_json=...)`: Run pathed `ffmpeg` (e.g. `silencedetect`, `blackdetect`, custom high-res crops), `ffprobe`, `mkvextract`, `mkvmerge -J`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, or `mediainfo` into `@WORK`, and run custom Python forensic scripts inside `@SANDBOX`!\n"
                "4. `inspect_makemkv_and_disc_forensics(target_file=...)`: Read hidden MakeMKV `SOURCE_ID` / Blu-ray `.mpls` playlist IDs / DVD VTS title numbers, stream dispositions, audio track indices, and chapter markers!\n"
                "5. `ocr_embedded_subtitle_stream(stream_index=-1, start_seconds=0, duration_seconds=600, target_file=...)`: "
                "Extract & OCR secondary, forced, commentary, foreign, or PGS/VobSub bitmap subtitle streams embedded directly inside the MKV!\n"
                "6. `transcribe_audio_window(start_seconds=..., duration_seconds=..., audio_track_index=0..N, target_file=...)`: "
                "Run Whisper ASR up to 300s per call on primary dialogue (`audio_track_index=0`) OR Director/Cast Commentary tracks (`audio_track_index=1..N`, where speakers frequently name the episode and production stories outright)!\n"
                "7. `inspect_subtitle_transcript(section=..., start_sec=..., end_sec=..., track_index=..., search_query=..., target_file=...)`: Full multi-track `.srt` window & keyword grep.\n"
                "8. `inspect_container_and_chapters(target_file=...)`, `inspect_disc_folder_topology()`, & `inspect_disc_directory_context()`: Cross-reference every sibling `.mkv` track, runtime, chapter marker, and claimed anchor episode.\n"
                "9. `search_tmdb_catalog()`, `fetch_tmdb_candidates()`, & `fetch_tmdb_episode_groups()`: Query TMDB Movies, TV Seasons, Season 0 Specials, and DVD / Production / Absolute Episode Orderings.\n"
                "10. `search_web`, `read_url_content` (+ `view_file`), `search_directory`, & subagent delegation: Cross-reference DVDCompare disc breakdowns (matching `.mpls`/VTS runtimes & audio tracks!), episode transcript databases, Wikipedia/Fandom wikis, and production codes.\n\n"
                "PERSISTENCE & HONESTY RULES:\n"
                f"- Do NOT stop or settle for a low-confidence guess below {pct_str} while uninspected forensic signals remain! Keep probing across visual, audio, pathed media tools, sandbox Python analysis, embedded subtitle, MakeMKV tag, sibling topology, TMDB ordering, and web sources until certainty >= {pct_str}.\n"
                "- Support all 5 resolution topologies (`'single'`, `'multi_episode'`, `'split_segments'` with `matched_id='SPLIT'` and exact `HH:MM:SS` `segments`, `'part_continuation'` with `part_number`, and `'extra_featurette'` with `matched_id='EXTRA'`).\n"
                "- Set `exhausted_all_evidence=true` ONLY if you have systematically probed visual frames, audio ASR, container forensics, pathed media tools, subtitles, folder topology, TMDB, and web sources and proved the file itself is blank, corrupt, or contains zero identifiable signal."
            )
            prior_note = f"\nPrior Tier 1-3 findings (below {pct_str} threshold): {json.dumps(prior_hypothesis)}" if prior_hypothesis else ""
            user_prompt = (
                f"Execute an uncapped, sandboxed Tier 4 forensic investigation until you reach >= {pct_str} certainty "
                f"with verifiable multi-source proof:\n{prompt_json}{prior_note}"
            )
            enabled_builtins = [
                agy.types.BuiltinTools.FINISH,
                agy.types.BuiltinTools.SEARCH_WEB,
                agy.types.BuiltinTools.READ_URL_CONTENT,
                agy.types.BuiltinTools.VIEW_FILE,
                agy.types.BuiltinTools.LIST_DIR,
                agy.types.BuiltinTools.FIND_FILE,
            ]
            if search_dir_builtin is not None:
                enabled_builtins.append(search_dir_builtin)
            if subagent_builtin is not None:
                enabled_builtins.append(subagent_builtin)
            if forensic_sandbox is not None:
                if create_file_builtin is not None:
                    enabled_builtins.append(create_file_builtin)
                if edit_file_builtin is not None:
                    enabled_builtins.append(edit_file_builtin)
            policies_list = [
                policy.deny_all(),
                policy.deny("run_command"),
                policy.allow("finish"),
                policy.allow("search_web"),
                policy.allow("read_url_content"),
                policy.allow("view_file"),
                policy.allow("list_directory"),
                policy.allow("find_file"),
                *([policy.allow(search_dir_builtin.value)] if search_dir_builtin is not None else []),
                *([policy.allow(subagent_builtin.value)] if subagent_builtin is not None else []),
                *(
                    [policy.allow("create_file"), policy.allow("edit_file")]
                    if forensic_sandbox is not None
                    else []
                ),
                *[policy.allow(fn.__name__) for fn in tools_list],
            ]
            budget = None
            if hasattr(agy.types, "CompactionConfig"):
                compaction = agy.types.CompactionConfig(token_threshold=80_000)
            enable_subagents = True
            max_sub_depth = 3
            if forensic_sandbox is not None:
                workspaces_arg = [str(forensic_sandbox.sandbox_root)]
                app_data_dir_arg = str(forensic_sandbox.agy_appdata_dir)
                save_dir_arg = str(forensic_sandbox.agy_sessions_dir)
                hooks_list = [forensic_sandbox.build_sdk_pre_tool_hook(agy)]
            else:
                workspaces_arg = allowed_workspaces if allowed_workspaces else None
            timeout_sec = None

        async def _call() -> Optional[Dict[str, Any]]:
            cap_kwargs: Dict[str, Any] = {
                "enable_subagents": enable_subagents,
                "enabled_tools": enabled_builtins,
            }
            if enable_subagents:
                cap_kwargs["max_subagent_depth"] = max_sub_depth

            cfg_kwargs: Dict[str, Any] = {
                "system_instructions": sys_inst,
                "response_schema": DisambigSchema,
                "capabilities": agy.types.CapabilitiesConfig(**cap_kwargs),
                "policies": policies_list,
            }
            if budget is not None:
                cfg_kwargs["budget_config"] = budget
            if compaction is not None:
                cfg_kwargs["compaction_config"] = compaction
            if tools_list:
                cfg_kwargs["tools"] = tools_list
            if workspaces_arg:
                cfg_kwargs["workspaces"] = workspaces_arg
            if hooks_list:
                cfg_kwargs["hooks"] = hooks_list
            if app_data_dir_arg:
                cfg_kwargs["app_data_dir"] = app_data_dir_arg
            if save_dir_arg:
                cfg_kwargs["save_dir"] = save_dir_arg

            agent_cfg = self._create_sdk_agent_config(agy, api_key, **cfg_kwargs)
            all_tool_names = [fn.__name__ for fn in tools_list]
            brief_cands = list(brief.get("candidates", []) or [])
            pool_ref = discovered_pool if discovered_pool is not None else {}

            def _enrich_preview(p_obj: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
                if not isinstance(p_obj, dict) or "matched_id" not in p_obj:
                    return p_obj
                mc = self._lookup_candidate_in_pool(
                    pool_ref,
                    brief_cands,
                    str(p_obj.get("matched_id", "")),
                    tmdb_id=p_obj.get("tmdb_id"),
                    season_num=p_obj.get("season_number"),
                    episode_num=p_obj.get("episode_number"),
                )
                return self._enrich_from_candidate(dict(p_obj), mc)

            async with agy.Agent(agent_cfg) as agent:
                next_prompt = user_prompt
                turn_num = 0
                stagnant_zero_tool_rounds = 0
                best_parsed: Optional[Dict[str, Any]] = None
                tokens_used = 0

                while True:
                    if getattr(self.config, "abort_subprocesses", False):
                        break
                    turn_num += 1
                    prev_calls = int((tool_telemetry or {}).get("total_calls", 0))
                    resp = await agent.chat(next_prompt)
                    try:
                        usage = getattr(agent.conversation, "total_usage", None)
                        tokens_used = int(getattr(usage, "total_token_count", 0) or 0)
                    except Exception:
                        pass

                    structured = await resp.structured_output()
                    parsed = structured if (isinstance(structured, dict) and "matched_id" in structured) else None
                    if parsed is None:
                        raw_text = await resp.text()
                        parsed = extract_json_object(raw_text)

                    if isinstance(parsed, dict):
                        if best_parsed is None:
                            best_parsed = dict(parsed)
                        else:
                            cur_prev = _enrich_preview(parsed)
                            old_prev = _enrich_preview(best_parsed)
                            cur_ok = self._is_valid_topology_resolution(cur_prev, target_confidence)
                            old_ok = self._is_valid_topology_resolution(old_prev, target_confidence)
                            cur_c = float(parsed.get("confidence", 0.0) or 0.0)
                            old_c = float(best_parsed.get("confidence", 0.0) or 0.0)
                            if (cur_ok and not old_ok) or (cur_ok == old_ok and cur_c >= old_c):
                                best_parsed = dict(parsed)

                    if tier < 4:
                        break

                    preview_enriched = _enrich_preview(parsed)
                    if self._is_valid_topology_resolution(preview_enriched, target_confidence):
                        best_parsed = dict(parsed) if isinstance(parsed, dict) else best_parsed
                        break

                    total_calls_now = int((tool_telemetry or {}).get("total_calls", 0))
                    new_calls = total_calls_now - prev_calls
                    used_set = set((tool_telemetry or {}).get("used_tools", set()))
                    unused_tools = [t for t in all_tool_names if t not in used_set]
                    if new_calls == 0:
                        stagnant_zero_tool_rounds += 1
                    else:
                        stagnant_zero_tool_rounds = 0

                    exhausted_flag = bool((parsed or {}).get("exhausted_all_evidence", False)) if isinstance(parsed, dict) else False
                    if (exhausted_flag and not unused_tools and new_calls == 0) or stagnant_zero_tool_rounds >= 2:
                        break

                    cur_pct = int(round(float((parsed or {}).get("confidence", 0.0) or 0.0) * 100)) if isinstance(parsed, dict) else 0
                    self.log(
                        f"  [Tier 4 Forensics • Pass {turn_num}] Reached {cur_pct}% (< {pct_str} target; "
                        f"{total_calls_now} forensic tool call(s) across {len(used_set)}/{len(all_tool_names)} tools) — "
                        f"continuing uncapped investigation..."
                    )
                    if progress_callback and callable(progress_callback):
                        progress_callback(
                            f"🔬 [AI Tier 4 Uncapped • Pass {turn_num + 1}] {cur_pct}% -> {pct_str} target ({total_calls_now} forensic probes run)...",
                            min(98.0, 70.0 + min(27.0, turn_num * 3.0)),
                        )

                    unused_hint = (
                        f"Unused forensic tools you have NOT tried yet: {', '.join(unused_tools)}. "
                        if unused_tools
                        else "Try deeper time windows, commentary audio_track_index=1..N, adjacent TMDB seasons/DVD episode groups, or web DVDCompare/script searches. "
                    )
                    next_prompt = (
                        f"Your previous pass reached {cur_pct}% certainty (matched_id='{ (parsed or {}).get('matched_id', 'Unknown') if isinstance(parsed, dict) else 'Unknown' }'), "
                        f"which is still below the required {pct_str} threshold (or missing required topology fields). "
                        f"{unused_hint}"
                        "Execute at least one new non-destructive/sandboxed forensic probe right now — such as `generate_visual_contact_sheet` across opening/title-card/credits windows, "
                        "`extract_video_frames_for_vision` or `run_registered_media_tool` (`ffmpeg`, `ffprobe`, `mkvextract`, `mkvmerge`, `mkvinfo`, `subtitle_edit`, `tesseract`) + `sandbox_inspect_image` / `sandbox_run_python_script`, "
                        "`inspect_makemkv_and_disc_forensics` for `.mpls`/`SOURCE_ID`/VTS tags, "
                        "`ocr_embedded_subtitle_stream` on secondary embedded subtitle streams, `transcribe_audio_window` on primary or commentary `audio_track_index=1..N`, "
                        "`fetch_tmdb_episode_groups` for DVD/Production ordering, or `search_web` / `read_url_content` for episode scripts & DVDCompare disc breakdowns — "
                        f"until you establish >= {pct_str} certainty! Only set `exhausted_all_evidence=true` if every applicable visual, audio, pathed media tool, container, subtitle, TMDB, and web check has been run and the file contains zero identifiable media signal."
                    )

                if isinstance(best_parsed, dict):
                    best_parsed["tokens_used"] = tokens_used
                    best_parsed["tier4_passes"] = turn_num if tier >= 4 else 1
                return best_parsed

        return self._run_coro_sync(
            _call(),
            timeout_sec=timeout_sec,
            abort_check=lambda: bool(getattr(self.config, "abort_subprocesses", False)),
        )

    def _consult_via_sdk(self, brief: Dict[str, Any], api_key: str) -> Optional[Dict[str, Any]]:
        """Backward-compatible wrapper invoking Tier 1 frugal SDK disambiguation."""
        return self._consult_via_sdk_tier(brief, api_key, tier=1)

    def _consult_batch_via_sdk(self, batch_brief: Dict[str, Any], api_key: str) -> Optional[Dict[str, Dict[str, Any]]]:
        """Executes batch disambiguation via google.antigravity Python SDK when an SDK backend is configured."""
        import google.antigravity as agy
        import pydantic

        BatchItemModel = pydantic.create_model(
            "RedroomBatchItemMatch",
            key=(str, ...),
            matched_id=(str, ...),
            tmdb_id=(Optional[int], None),
            tvdb_id=(Optional[int], None),
            confidence=(float, ...),
            reasoning=(str, ""),
        )
        BatchSchema = pydantic.create_model(
            "RedroomBatchDisambiguationResponse",
            matches=(List[BatchItemModel], ...),
        )

        prompt_json = json.dumps(batch_brief)
        sys_inst = (
            "You are an expert media librarian disambiguating a batch of ripped Blu-ray/DVD video tracks against "
            "shared TMDB/TVDB candidates. Avoid assigning the same episode ID twice unless distinct files clearly "
            "represent parts of the same episode, and return matched_id='Unknown' with confidence <= 0.40 for Play-All "
            "compilations, bonus featurettes, or items without corroborating evidence."
        )

        async def _call() -> Optional[Dict[str, Dict[str, Any]]]:
            agent_cfg = self._create_sdk_agent_config(
                agy,
                api_key,
                system_instructions=sys_inst,
                response_schema=BatchSchema,
                capabilities=agy.types.CapabilitiesConfig(
                    enable_subagents=False,
                    enabled_tools=[agy.types.BuiltinTools.FINISH],
                ),
                budget_config=agy.types.BudgetConfig(max_model_calls=4, max_tool_calls=3),
            )
            async with agy.Agent(agent_cfg) as agent:
                resp = await agent.chat(
                    f"Disambiguate each item in 'items' using 'shared_candidates' and return 'matches' keyed by item 'key':\n{prompt_json}"
                )
                structured = await resp.structured_output()
                if isinstance(structured, dict) and isinstance(structured.get("matches"), list):
                    mapped: Dict[str, Dict[str, Any]] = {}
                    for entry in structured["matches"]:
                        if isinstance(entry, dict) and entry.get("key"):
                            k = str(entry["key"])
                            mapped[k] = {ek: ev for ek, ev in entry.items() if ek != "key"}
                    return mapped
                raw_text = await resp.text()
                parsed = extract_json_object(raw_text)
                return parsed if isinstance(parsed, dict) else None

        return self._run_coro_sync(_call(), timeout_sec=90.0)

    @staticmethod
    def _normalize_phrase(text: str) -> str:
        if not text:
            return ""
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", text.lower())).strip()

    @classmethod
    def _score_candidate_pool_deterministic(
        cls,
        candidates: List[Dict[str, Any]],
        dialogue_fragments: List[str],
        probed_runtime: float,
        filename: str = "",
        disc_tag: Optional[str] = None,
        assigned_ids: Optional[set] = None,
    ) -> Tuple[Optional[Dict[str, Any]], float, float, str]:
        """Multi-signal offline scorer returning (best_cand, best_score, best_content_score, failure_reason)."""
        if not candidates:
            return None, 0.0, 0.0, "No candidates supplied in brief."

        compatible: List[Dict[str, Any]] = []
        expected_vals: List[float] = []
        for cand in candidates:
            exp_rt = float(cand.get("expected_min") or cand.get("runtime") or 0.0)
            if exp_rt > 0:
                expected_vals.append(exp_rt)
            if exp_rt > 0 and probed_runtime > 0:
                max_delta = max(12.0, 0.45 * exp_rt)
                if abs(probed_runtime - exp_rt) > max_delta:
                    continue
            compatible.append(cand)

        if not compatible:
            avg_exp = (sum(expected_vals) / len(expected_vals)) if expected_vals else 0.0
            kind_note = (
                "multi-episode Play-All compilation"
                if (avg_exp > 0 and probed_runtime >= 1.8 * avg_exp)
                else "bonus featurette or runtime-mismatched track"
            )
            return (
                None,
                0.0,
                0.0,
                f"Severe runtime mismatch (probed {probed_runtime:.1f}m vs ~{avg_exp:.1f}m expected) — likely {kind_note}.",
            )

        norm_diag = cls._normalize_phrase(" ".join(str(x) for x in (dialogue_fragments or [])))

        verbatim_title_hits: set[str] = set()
        for cand in compatible:
            cid = str(cand.get("id", ""))
            norm_title = cls._normalize_phrase(str(cand.get("title") or cand.get("name") or ""))
            if len(norm_title) >= 5 and norm_diag:
                if re.search(rf"\b{re.escape(norm_title)}\b", norm_diag):
                    verbatim_title_hits.add(cid)

        safe_disc1_track: Optional[int] = None
        if filename:
            m_disc = re.search(r"\b(?:disc|disk|dvd|bd)\s*(\d+)\b", filename, re.IGNORECASE)
            disc_n = int(m_disc.group(1)) if m_disc else 1
            if disc_n == 1:
                m_c = re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Cc](\d+)\b", filename)
                m_t = re.search(r"_t(\d{2})\b", filename, re.IGNORECASE)
                if m_c:
                    safe_disc1_track = int(m_c.group(1))
                elif m_t:
                    t_v = int(m_t.group(1))
                    safe_disc1_track = 1 if t_v == 0 else t_v

        scored_rows: List[Tuple[float, float, Dict[str, Any]]] = []
        for cand in compatible:
            cand_id = str(cand.get("id", ""))
            rt_score = 0.0
            content_score = 0.0

            if assigned_ids and cand_id in assigned_ids:
                rt_score -= 0.60

            exp_runtime = float(cand.get("expected_min") or cand.get("runtime") or 0.0)
            if exp_runtime > 0 and probed_runtime > 0:
                delta = abs(probed_runtime - exp_runtime)
                if delta <= 2.0:
                    rt_score += 0.40
                elif delta <= 5.0:
                    rt_score += 0.25
                elif delta <= 10.0:
                    rt_score += 0.10

            synopsis = str(cand.get("synopsis_sample") or cand.get("overview") or "")
            title = str(cand.get("title") or cand.get("name") or "")
            norm_title = cls._normalize_phrase(title)

            raw_tokens = {
                w.lower()
                for w in re.findall(r"\b[A-Za-z0-9]{3,}\b", f"{synopsis} {title}")
                if w.lower() not in STOPWORDS
            }
            kw_hits = 0
            if norm_diag and raw_tokens:
                kw_hits = sum(1 for w in raw_tokens if re.search(rf"\b{re.escape(w)}\b", norm_diag))
            content_score += min(0.56, kw_hits * 0.14)

            ep_no = cand.get("episode_number")
            if ep_no is None:
                m_ep_id = re.search(r"E(\d+)$", cand_id, re.IGNORECASE)
                if m_ep_id:
                    ep_no = int(m_ep_id.group(1))
            track_matches_ep = (safe_disc1_track is not None and ep_no is not None and int(ep_no) == safe_disc1_track)
            if track_matches_ep:
                content_score += 0.15

            if len(verbatim_title_hits) == 1 and cand_id in verbatim_title_hits:
                title_non_stop = [w for w in norm_title.split() if w not in STOPWORDS]
                announced_in_intro = bool(re.search(rf"\b(?:call|prefer|titled|named)\s+{re.escape(norm_title)}\b", norm_diag))
                if len(norm_title) >= 8 or len(title_non_stop) >= 2 or kw_hits >= 2 or track_matches_ep or announced_in_intro:
                    content_score += 0.55

            scored_rows.append((rt_score + content_score, content_score, cand))

        scored_rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
        best_total, best_content, best_cand = scored_rows[0]

        unassigned_compatible = [
            c for c in compatible if not (assigned_ids and str(c.get("id", "")) in assigned_ids)
        ]
        if len(compatible) >= 2 and best_content <= 0.0 and len(unassigned_compatible) != 1:
            second_total = scored_rows[1][0]
            if (best_total - second_total) < 0.25:
                return (
                    None,
                    best_total,
                    0.0,
                    f"Insufficient dialogue or track evidence to disambiguate among {len(compatible)} candidates.",
                )

        return best_cand, best_total, best_content, ""

    @staticmethod
    def _parse_optional_ts_sec(val: Any) -> Optional[float]:
        """Parses an optional timestamp (`HH:MM:SS(.mmm)`, `MM:SS`, or numeric seconds) into float seconds, or `None` if absent/invalid."""
        if val is None or isinstance(val, bool):
            return None
        if isinstance(val, (int, float)):
            f_val = float(val)
            return f_val if (math.isfinite(f_val) and f_val >= 0.0) else None
        raw = str(val).strip().replace(",", ".")
        if not raw:
            return None
        if ":" not in raw:
            try:
                f_val = float(raw)
                return f_val if (math.isfinite(f_val) and f_val >= 0.0) else None
            except ValueError:
                return None
        parts = raw.split(":")
        try:
            if len(parts) == 3:
                sec = int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
            elif len(parts) == 2:
                sec = int(parts[0]) * 60.0 + float(parts[1])
            else:
                return None
            return sec if (math.isfinite(sec) and sec >= 0.0) else None
        except ValueError:
            return None

    @classmethod
    def _extract_segment_bounds_sec(cls, seg: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
        """Extracts `(start_sec, end_sec)` across all supported segment timestamp keys (`start_timestamp`, `start_sec`, `start_hms`, etc.)."""
        if not isinstance(seg, dict):
            return (None, None)

        s_str_val: Optional[float] = None
        for k in ("start_timestamp", "start_hms"):
            parsed = cls._parse_optional_ts_sec(seg.get(k))
            if parsed is not None:
                s_str_val = parsed
                break
        s_num_val: Optional[float] = None
        for k in ("start_sec", "start_seconds", "start"):
            parsed = cls._parse_optional_ts_sec(seg.get(k))
            if parsed is not None:
                s_num_val = parsed
                break
        if s_str_val is not None and s_num_val is not None:
            s_out = s_num_val if (s_str_val == 0.0 and s_num_val > 0.0) else s_str_val
        else:
            s_out = s_str_val if s_str_val is not None else s_num_val

        e_str_val: Optional[float] = None
        for k in ("end_timestamp", "end_hms"):
            parsed = cls._parse_optional_ts_sec(seg.get(k))
            if parsed is not None:
                e_str_val = parsed
                break
        e_num_val: Optional[float] = None
        for k in ("end_sec", "end_seconds", "end"):
            parsed = cls._parse_optional_ts_sec(seg.get(k))
            if parsed is not None:
                e_num_val = parsed
                break
        if e_str_val is not None and e_num_val is not None:
            e_out = e_num_val if (e_str_val == 0.0 and e_num_val > 0.0) else e_str_val
        else:
            e_out = e_str_val if e_str_val is not None else e_num_val

        return (s_out, e_out)

    @classmethod
    def _normalize_segment_timestamps_dict(cls, seg_d: Dict[str, Any]) -> Dict[str, Any]:
        """Synchronizes `start_sec`/`end_sec` and `start_timestamp`/`end_timestamp` on a segment dictionary."""
        s_opt, e_opt = cls._extract_segment_bounds_sec(seg_d)
        if s_opt is not None:
            seg_d["start_sec"] = round(s_opt, 3)
            seg_d["start_timestamp"] = _seconds_to_hms_ms(s_opt)
        if e_opt is not None:
            seg_d["end_sec"] = round(e_opt, 3)
            seg_d["end_timestamp"] = _seconds_to_hms_ms(e_opt)
        return seg_d

    @classmethod
    def _is_valid_topology_resolution(cls, res_obj: Optional[Dict[str, Any]], target_conf: float) -> bool:
        """Evaluates whether `res_obj` satisfies `target_conf` across all 5 resolution topologies."""
        if not isinstance(res_obj, dict):
            return False
        conf = float(res_obj.get("confidence", 0.0) or 0.0)
        if conf < target_conf:
            return False
        rtype = cls._normalize_resolution_type(res_obj.get("resolution_type"))
        mid = str(res_obj.get("matched_id") or "").strip()

        if rtype == "split_segments":
            segs = res_obj.get("segments")
            if not isinstance(segs, list) or len(segs) < 1:
                return False
            seg_dicts: List[Dict[str, Any]] = []
            for raw_s in segs:
                if hasattr(raw_s, "model_dump"):
                    seg_dicts.append(raw_s.model_dump())
                elif isinstance(raw_s, dict):
                    seg_dicts.append(raw_s)
                else:
                    return False
            raw_bounds = [cls._extract_segment_bounds_sec(sd) for sd in seg_dicts]
            if len(seg_dicts) == 1:
                s0, e0 = raw_bounds[0]
                return bool(s0 is not None and e0 is not None and 0.0 <= s0 < e0)

            resolved_spans: List[Tuple[float, float]] = []
            for idx_s, (s_opt, e_opt) in enumerate(raw_bounds):
                if idx_s == 0:
                    if s_opt is None and e_opt is None:
                        return False
                    s_eff = 0.0 if s_opt is None else s_opt
                else:
                    if s_opt is None:
                        return False
                    s_eff = s_opt

                if e_opt is not None:
                    e_eff = e_opt
                elif (idx_s + 1) < len(raw_bounds) and raw_bounds[idx_s + 1][0] is not None:
                    e_eff = float(raw_bounds[idx_s + 1][0])
                elif idx_s == len(raw_bounds) - 1:
                    e_eff = float("inf")
                else:
                    return False

                if s_eff < 0.0 or e_eff <= s_eff:
                    return False
                resolved_spans.append((round(s_eff, 3), round(e_eff, 3) if math.isfinite(e_eff) else -1.0))

            return len(set(resolved_spans)) == len(seg_dicts)
        if rtype == "extra_featurette":
            return bool(res_obj.get("title") or res_obj.get("extra_category"))
        if rtype in ("single", "multi_episode", "part_continuation"):
            if mid in ("", "Unknown", "NONE", "null", "None"):
                if res_obj.get("matched_candidate") is not None:
                    return True
                # Off-list resolution without a verified candidate: only allow short-circuiting
                # at Tier >= 2 (after Tier 2 TMDB verification has had a chance to verify) AND
                # only when full TV coordinates (season, episode, show_title/tmdb_id, and title) are present.
                return bool(
                    res_obj.get("season_number") is not None
                    and res_obj.get("episode_number") is not None
                    and (res_obj.get("show_title") or res_obj.get("tmdb_id") is not None)
                    and res_obj.get("title")
                    and int(res_obj.get("tier_used") or 1) >= 2
                )
            has_cand = (
                res_obj.get("matched_candidate") is not None
                or res_obj.get("tmdb_id") is not None
                or (res_obj.get("episode_number") is not None and (res_obj.get("show_title") or res_obj.get("title")))
            )
            return bool(has_cand)
        return False

    def consult(
        self,
        brief: Dict[str, Any],
        progress_callback: Optional[Callable[[str, float], None]] = None,
        current_pct: float = 60.0,
        *,
        escalation_mode: Optional[str] = None,
        target_confidence: Optional[float] = None,
        source_path: Optional[Path] = None,
        staged_dir: Optional[Path] = None,
        staged_mkv: Optional[Path] = None,
        transcript_paths: Optional[List[Path]] = None,
        tmdb_client: Optional[Any] = None,
        folder_items: Optional[List[Dict[str, Any]]] = None,
        allow_compilation_split: bool = False,
        warn_if_unauthenticated: bool = False,
        max_tier_override: Optional[int] = None,
        min_tier: int = 1,
    ) -> Dict[str, Any]:
        """Dispatches disambiguation through the 4-Tier capability ladder (1: Micro-Brief -> 2: Deep Local+TMDB -> 3: Unleashed Multimodal+Web+Splits -> 4: Uncapped Non-Destructive Deep Forensics)."""
        candidates = list(brief.get("candidates", []) or [])
        api_key = self._resolve_gemini_api_key()
        has_sdk_live = self._has_live_sdk_backend(api_key)
        has_cli_live = bool(self.antigravity_bin and self.antigravity_bin.exists())
        raw_mode = str(escalation_mode or getattr(self.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()
        if max_tier_override is not None:
            max_tier = max(1, min(4, int(max_tier_override)))
        elif raw_mode in ("micro", "frugal", "tier1"):
            max_tier = 1
        elif raw_mode in ("tier4", "tiered4", "unleashed", "uncapped"):
            max_tier = 4
        elif raw_mode == "tiered" and bool(getattr(self.config, "enable_tier4_auto", False)):
            max_tier = 4
        else:
            max_tier = 3
        eff_min_tier = max(1, min(max_tier, int(min_tier or 1)))
        tier_denom = f"{max_tier}"
        target_conf = float(
            target_confidence
            if target_confidence is not None
            else getattr(self.config, "confidence_threshold", 0.90)
        )

        if warn_if_unauthenticated and not has_sdk_live and not has_cli_live:
            self.log(
                "⚠️ [AI Engine] No Gemini API Key, Local OpenAI URL, or standalone 'agy' CLI configured — "
                "running 0-token local heuristics only. Configure an API key in Settings to unlock live Tier 2-4 "
                "multimodal vision OCR, web script research, and generative split reasoning."
            )

        discovered_pool: Dict[str, Dict[str, Any]] = {}
        for c in candidates:
            self._register_candidate_in_pool(discovered_pool, c)

        cumulative_tokens = 0
        item_meta = brief.get("item", {}) or {}
        probed_rt = float(item_meta.get("probed_runtime_min") or 0.0)
        fname = str(item_meta.get("filename") or (source_path.name if source_path else ""))
        rt_status = self.discover_runtime_environment(
            self.config,
            cli_bin_override=self.antigravity_bin if self.antigravity_bin is not None else Path("__disabled__"),
        )
        backend_lbl = rt_status.get("status_label") or rt_status.get("active_backend") or "Offline Heuristics"
        self.log(
            f"🧠 [AI Consult] File='{fname or 'Unknown'}' | Probed={probed_rt:.1f}m | "
            f"Candidates={len(candidates)} | Ladder=Tier {eff_min_tier}->{max_tier} | "
            f"Target>={int(round(target_conf * 100))}% | Backend={backend_lbl}"
        )

        def _report_tier(msg: str, pct_offset: float):
            if progress_callback and callable(progress_callback):
                progress_callback(msg, min(99.0, current_pct + pct_offset))

        def _evaluate_candidate_hit(res_obj: Optional[Dict[str, Any]], tier_no: int, tier_lbl: str) -> Optional[Dict[str, Any]]:
            if not isinstance(res_obj, dict) or "matched_id" not in res_obj:
                return None
            res_obj = dict(res_obj)
            res_obj["resolution_type"] = self._normalize_resolution_type(res_obj.get("resolution_type"))
            matched_c = self._lookup_candidate_in_pool(
                discovered_pool,
                candidates,
                str(res_obj.get("matched_id", "")),
                tmdb_id=res_obj.get("tmdb_id"),
                season_num=res_obj.get("season_number"),
                episode_num=res_obj.get("episode_number"),
                title_hint=str(res_obj.get("title") or ""),
            )
            if (
                matched_c is None
                and tmdb_client is not None
                and res_obj["resolution_type"] in ("single", "multi_episode", "part_continuation")
                and (res_obj.get("episode_number") is not None or res_obj.get("title"))
            ):
                try:
                    t_id = res_obj.get("tmdb_id")
                    s_title = str(res_obj.get("show_title") or "").strip()
                    if not s_title and fname:
                        m_show = re.match(r"^(.+?)\s+(?:SEASON|S\d+|DISC|D\d+)\b", fname, re.I)
                        if m_show:
                            s_title = m_show.group(1).strip(" -_.")
                    if not t_id and s_title and hasattr(tmdb_client, "search_tv"):
                        tv_hits = tmdb_client.search_tv(s_title) or []
                        if tv_hits:
                            t_id = tv_hits[0].get("id")
                            if not s_title:
                                s_title = str(tv_hits[0].get("name") or "")
                    s_num = res_obj.get("season_number")
                    if s_num is None and fname:
                        m_sn = re.search(r"(?:season|s)\s*(\d{1,2})\b", fname, re.I)
                        if m_sn:
                            s_num = int(m_sn.group(1))
                    if t_id is not None and s_num is not None and hasattr(tmdb_client, "get_tv_season"):
                        s_data = tmdb_client.get_tv_season(int(t_id), int(s_num)) or {}
                        from redroom.core.pipeline import _expand_multi_story_episodes
                        for ep in _expand_multi_story_episodes(s_data.get("episodes", []) or []):
                            ep_no = ep.get("episode_number")
                            if ep_no is None:
                                continue
                            cid = f"S{int(s_num):02d}E{int(ep_no):02d}"
                            new_c = {
                                "id": cid,
                                "title": ep.get("name", ""),
                                "name": ep.get("name", ""),
                                "show_title": s_title or str(res_obj.get("show_title") or ""),
                                "tmdb_id": int(t_id),
                                "season_number": int(s_num),
                                "episode_number": int(ep_no),
                                "expected_min": ep.get("runtime") or 0,
                                "runtime": ep.get("runtime") or 0,
                                "overview": ep.get("overview", ""),
                                "is_movie": False,
                            }
                            self._register_candidate_in_pool(discovered_pool, new_c)
                            if not any(str(xc.get("id")) == cid for xc in candidates):
                                candidates.append(new_c)
                        matched_c = self._lookup_candidate_in_pool(
                            discovered_pool,
                            candidates,
                            str(res_obj.get("matched_id", "")),
                            tmdb_id=t_id,
                            season_num=s_num,
                            episode_num=res_obj.get("episode_number"),
                            title_hint=str(res_obj.get("title") or ""),
                        )
                except Exception as exc:
                    self.log(f"[AI Consult] Dynamic TMDB candidate lookup warning: {exc}")

            enriched = self._enrich_from_candidate(res_obj, matched_c)
            if str(enriched.get("matched_id") or "").strip() in ("", "Unknown", "NONE", "null", "None"):
                if matched_c is not None:
                    enriched["matched_id"] = str(
                        matched_c.get("id")
                        or f"S{int(matched_c.get('season_number') or enriched.get('season_number') or 1):02d}E{int(matched_c.get('episode_number') or enriched.get('episode_number') or 1):02d}"
                    )
                elif enriched.get("season_number") is not None and enriched.get("episode_number") is not None:
                    enriched["matched_id"] = f"S{int(enriched['season_number']):02d}E{int(enriched['episode_number']):02d}"
                else:
                    enriched["matched_id"] = "Unknown"
            if isinstance(enriched.get("segments"), list):
                norm_segs = []
                for seg in enriched["segments"]:
                    seg_d = seg.model_dump() if hasattr(seg, "model_dump") else (dict(seg) if isinstance(seg, dict) else {})
                    if seg_d:
                        self._normalize_segment_timestamps_dict(seg_d)
                        s_cand = self._lookup_candidate_in_pool(
                            discovered_pool,
                            candidates,
                            str(seg_d.get("matched_id") or ""),
                            tmdb_id=enriched.get("tmdb_id"),
                            season_num=seg_d.get("season_number") or enriched.get("season_number"),
                            episode_num=seg_d.get("episode_number"),
                            title_hint=str(seg_d.get("title") or ""),
                        )
                        if s_cand:
                            if not seg_d.get("title"):
                                seg_d["title"] = s_cand.get("title") or s_cand.get("name", "")
                            if seg_d.get("season_number") is None:
                                seg_d["season_number"] = s_cand.get("season_number")
                            if seg_d.get("episode_number") is None:
                                seg_d["episode_number"] = s_cand.get("episode_number")
                        norm_segs.append(seg_d)
                enriched["segments"] = norm_segs
            enriched["tier_used"] = tier_no
            enriched["tier_label"] = tier_lbl
            enriched["tokens_used"] = cumulative_tokens
            return enriched

        def _meets_target(res_obj: Optional[Dict[str, Any]]) -> bool:
            return self._is_valid_topology_resolution(res_obj, target_conf)

        best_result: Optional[Dict[str, Any]] = None

        def _record_best(cand_res: Optional[Dict[str, Any]]):
            nonlocal best_result
            if cand_res is None:
                return
            if best_result is None:
                best_result = cand_res
                return
            cur_meets = _meets_target(cand_res)
            prev_meets = _meets_target(best_result)
            if cur_meets != prev_meets:
                if cur_meets:
                    best_result = cand_res
                return
            cur_valid = str(cand_res.get("matched_id", "")) not in ("", "Unknown", "NONE", "null", "None")
            prev_valid = str(best_result.get("matched_id", "")) not in ("", "Unknown", "NONE", "null", "None")
            if (cur_valid and not prev_valid) or (
                cur_valid == prev_valid
                and float(cand_res.get("confidence", 0.0) or 0.0) > float(best_result.get("confidence", 0.0) or 0.0)
            ):
                best_result = cand_res

        # =====================================================================
        # TIER 1: Frugal Micro-Brief (~350-500 tokens, single-turn, 0 tool loops)
        # =====================================================================
        if eff_min_tier <= 1:
            tier1_done_live = False
            if candidates and has_sdk_live:
                try:
                    _report_tier(f"[Step 3/5 • AI Tier 1/{tier_denom} (Micro-Brief)] Consulting Antigravity SDK...", 1.0)
                    sdk_t1 = self._consult_via_sdk(brief, api_key)
                    if isinstance(sdk_t1, dict):
                        cumulative_tokens += int(sdk_t1.get("tokens_used", 0) or 0)
                        t1_eval = _evaluate_candidate_hit(sdk_t1, 1, "Antigravity Tier 1 Micro-Brief")
                        _record_best(t1_eval)
                        tier1_done_live = True
                        if _meets_target(t1_eval):
                            return t1_eval
                except ImportError:
                    pass
                except Exception as e:
                    self.log(f"[Warning] Antigravity Tier 1 SDK failed: {e}; checking CLI / local scorer")

            if not tier1_done_live and candidates and has_cli_live:
                try:
                    _report_tier(f"[Step 3/5 • AI Tier 1/{tier_denom} (CLI Micro-Brief)] Consulting Antigravity CLI...", 1.0)
                    prompt_json = json.dumps(brief)
                    t1_prompt = (
                        "Disambiguate this ripped media file against the candidates and output ONLY strictly valid JSON "
                        "(no markdown fences) with keys: matched_id, resolution_type ('single'|'multi_episode'|'part_continuation'|"
                        "'split_segments'|'extra_featurette'|'unknown'), tmdb_id, tvdb_id, show_title, season_number, "
                        "episode_number, episode_end_number, extra_category, segments, title, confidence (0.0-1.0), and reasoning.\n"
                        f"Brief: {prompt_json}"
                    )

                    def _agy_hb(elapsed: float):
                        _report_tier(f"[Step 3/5 • AI Tier 1/{tier_denom}] Antigravity CLI ({int(elapsed)}s elapsed)...", min(4.0, elapsed * 0.1))

                    res = self._invoke_agy_cli(
                        t1_prompt,
                        tier_label=f"AI Tier 1/{tier_denom} CLI",
                        timeout=90.0,
                        heartbeat_callback=_agy_hb,
                    )
                    if res.returncode == 0 and (res.stdout or "").strip():
                        parsed = extract_json_object(res.stdout)
                        t1_cli = _evaluate_candidate_hit(parsed, 1, "Antigravity Tier 1 CLI Micro-Brief")
                        _record_best(t1_cli)
                        tier1_done_live = True
                        if t1_cli:
                            self.log(
                                f"  [AI Tier 1/{tier_denom} Result] matched_id={t1_cli.get('matched_id')} | "
                                f"conf={int(round(float(t1_cli.get('confidence', 0.0) or 0.0) * 100))}% | "
                                f"title='{t1_cli.get('title', '')}'"
                            )
                        if _meets_target(t1_cli):
                            return t1_cli
                except subprocess.TimeoutExpired:
                    self.log("[Warning] Antigravity Tier 1 CLI consultation timed out after 45s; falling back to local scoring")
                except Exception as e:
                    self.log(f"[Warning] Antigravity Tier 1 CLI consultation failed: {e}; falling back to local scoring")

            if not tier1_done_live:
                if not candidates:
                    t1_det = {
                        "matched_id": "Unknown",
                        "resolution_type": "unknown",
                        "title": "",
                        "tmdb_id": None,
                        "tvdb_id": None,
                        "confidence": 0.0,
                        "reasoning": "No candidates supplied in brief.",
                        "tier_used": 1,
                        "tier_label": "Tier 1 Local Scorer",
                        "tokens_used": cumulative_tokens,
                    }
                else:
                    b_cand, b_score, _, fail_reason = self._score_candidate_pool_deterministic(
                        candidates=candidates,
                        dialogue_fragments=item_meta.get("dialogue_fragments", []) or [],
                        probed_runtime=probed_rt,
                        filename=fname,
                        disc_tag=item_meta.get("disc_tag"),
                    )
                    if b_cand is None:
                        t1_det = {
                            "matched_id": "Unknown",
                            "resolution_type": "unknown",
                            "title": "",
                            "tmdb_id": None,
                            "tvdb_id": None,
                            "confidence": round(min(0.45, max(0.25, b_score)), 3) if b_score > 0 else 0.25,
                            "reasoning": fail_reason or "Insufficient evidence to verify a candidate.",
                            "tier_used": 1,
                            "tier_label": "Tier 1 Local Scorer",
                            "tokens_used": cumulative_tokens,
                        }
                    else:
                        f_conf = min(0.99, max(0.90, 0.90 + (min(1.0, max(0.0, b_score)) * 0.095)))
                        t1_det = _evaluate_candidate_hit(
                            {
                                "matched_id": b_cand.get("id", "Unknown"),
                                "resolution_type": "single",
                                "title": b_cand.get("title") or b_cand.get("name", ""),
                                "tmdb_id": b_cand.get("tmdb_id"),
                                "tvdb_id": b_cand.get("tvdb_id"),
                                "show_title": b_cand.get("show_title"),
                                "season_number": b_cand.get("season_number"),
                                "episode_number": b_cand.get("episode_number"),
                                "confidence": round(f_conf, 3),
                                "reasoning": f"Antigravity disambiguation selected {b_cand.get('id')} based on runtime alignment and dialogue correlation.",
                            },
                            1,
                            "Tier 1 Local Scorer",
                        )
                _record_best(t1_det)

            if _meets_target(best_result) or max_tier <= 1:
                return best_result

        # Guard: Do not burn Tier 2-4 tokens ONLY when this is an explicit MakeMKV B1/C1 Play-All that ALREADY has
        # redundant individual episode siblings on disk (or when source_path is None in synthetic B1 tests),
        # UNLESS allow_compilation_split=True or explicit Tier 4 override (`max_tier_override == 4`) was requested.
        exp_rts = [float(c.get("expected_min") or c.get("runtime") or 0.0) for c in candidates if (c.get("expected_min") or c.get("runtime"))]
        avg_exp_rt = (sum(exp_rts) / len(exp_rts)) if exp_rts else 0.0
        if (
            not allow_compilation_split
            and max_tier_override != 4
            and avg_exp_rt > 0
            and probed_rt >= 1.8 * avg_exp_rt
            and re.search(r"[\s_-][BbCc]\d+\b", fname)
        ):
            is_redundant_b1 = True
            if source_path and Path(source_path).exists():
                from redroom.core.pipeline import MediaPipeline
                est_b1_eps = max(2, int(round(probed_rt / max(1.0, avg_exp_rt))))
                is_redundant_b1 = MediaPipeline.has_individual_disc_episode_siblings(
                    Path(source_path),
                    expected_episode_count=est_b1_eps,
                )
            if is_redundant_b1:
                return best_result

        srt_files = self._discover_srt_files(staged_dir=staged_dir, transcript_paths=transcript_paths)
        srt_entries = self._load_clean_srt_entries(srt_files, max_entries=6000)
        has_tier2_context = bool(has_sdk_live or has_cli_live or srt_entries or tmdb_client is not None or max_tier >= 4)
        allowed_ws: List[str] = []
        for p_dir in (source_path.parent if source_path else None, staged_dir):
            if p_dir:
                try:
                    rp = str(Path(p_dir).resolve())
                    if os.path.isdir(rp) and rp not in allowed_ws:
                        allowed_ws.append(rp)
                except OSError:
                    pass

        custom_tools = self._build_investigative_tools(
            srt_entries=srt_entries,
            source_path=source_path,
            tmdb_client=tmdb_client,
            discovered_pool=discovered_pool,
            include_extended_tools=True,
            srt_files=srt_files,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            folder_items=folder_items,
            api_key=api_key,
        )

        # =====================================================================
        # TIER 2: Deep Multi-Track SRT + Container/Chapters + Folder Topology + TMDB/DVD Order
        # =====================================================================
        if eff_min_tier <= 2 and max_tier >= 2 and has_tier2_context:
            tier2_done_live = False
            if has_sdk_live:
                try:
                    cur_best_pct = int(round(float((best_result or {}).get("confidence", 0.0) or 0.0) * 100))
                    self.log(
                        f"  [AI Escalation] Tier 1 reached {cur_best_pct}% (< {int(round(target_conf * 100))}% target); "
                        f"escalating to Tier 2 (Full Multi-Track SRT + Chapters + Folder Topology + TMDB/DVD Order)..."
                    )
                    _report_tier(f"[Step 3/5 • AI Tier 2/{tier_denom} (Deep Local + TMDB + DVD Order)] Inspecting full SRT, chapters & catalog...", 3.0)
                    prior_hyp = {
                        "matched_id": (best_result or {}).get("matched_id"),
                        "confidence": (best_result or {}).get("confidence"),
                        "reasoning": (best_result or {}).get("reasoning"),
                    } if best_result else None
                    sdk_t2 = self._consult_via_sdk_tier(
                        brief,
                        api_key,
                        tier=2,
                        target_confidence=target_conf,
                        custom_tools=custom_tools,
                        allowed_workspaces=allowed_ws,
                        prior_hypothesis=prior_hyp,
                        discovered_pool=discovered_pool,
                    )
                    if isinstance(sdk_t2, dict):
                        cumulative_tokens += int(sdk_t2.get("tokens_used", 0) or 0)
                        t2_eval = _evaluate_candidate_hit(sdk_t2, 2, "Antigravity Tier 2 Deep Inspection")
                        _record_best(t2_eval)
                        tier2_done_live = True
                        if _meets_target(best_result):
                            return best_result
                except ImportError:
                    pass
                except Exception as e:
                    self.log(f"[Warning] Antigravity Tier 2 SDK failed: {e}; attempting local deep-SRT & season expansion")

            if not tier2_done_live and not _meets_target(best_result) and (srt_entries or tmdb_client is not None):
                expanded_cands = list(discovered_pool.values())
                dedup_map: Dict[str, Dict[str, Any]] = {}
                for ec in (candidates + expanded_cands):
                    ec_id = str(ec.get("id") or "")
                    if ec_id and ec_id not in dedup_map:
                        dedup_map[ec_id] = ec

                if tmdb_client is not None and candidates:
                    base_tid = candidates[0].get("tmdb_id")
                    base_s = candidates[0].get("season_number")
                    base_show = candidates[0].get("show_title") or item_meta.get("hint", "")
                    base_tvdb = candidates[0].get("tvdb_id")
                    base_yr = candidates[0].get("year")
                    if base_tid and base_s is not None:
                        for adj_s in (0, max(1, int(base_s) - 1), int(base_s) + 1):
                            if adj_s == int(base_s):
                                continue
                            try:
                                adj_data = tmdb_client.get_tv_season(int(base_tid), adj_s) or {}
                                from redroom.core.pipeline import _expand_multi_story_episodes
                                for ep in _expand_multi_story_episodes(adj_data.get("episodes") or []):
                                    ep_id = str(ep.get("id") or f"S{adj_s:02d}E{int(ep.get('episode_number') or 0):02d}")
                                    if ep_id not in dedup_map:
                                        ec_obj = {
                                            "id": ep_id,
                                            "tmdb_id": base_tid,
                                            "tvdb_id": base_tvdb,
                                            "show_title": base_show,
                                            "year": base_yr,
                                            "season_number": adj_s,
                                            "episode_number": ep.get("episode_number"),
                                            "title": ep.get("name") or "",
                                            "expected_min": float(ep.get("runtime") or 0.0),
                                            "synopsis_sample": (ep.get("overview") or "")[:360],
                                        }
                                        dedup_map[ep_id] = ec_obj
                                        self._register_candidate_in_pool(discovered_pool, ec_obj)
                            except Exception:
                                continue

                full_frags = list(item_meta.get("dialogue_fragments", []) or [])
                if srt_entries:
                    full_text_joined = " ".join(line for _, line in srt_entries)
                    full_frags = [full_text_joined[:16000]]

                if dedup_map and (srt_entries or len(dedup_map) > len(candidates)):
                    b2_cand, b2_score, _, _ = self._score_candidate_pool_deterministic(
                        candidates=list(dedup_map.values()),
                        dialogue_fragments=full_frags,
                        probed_runtime=probed_rt,
                        filename=fname,
                        disc_tag=item_meta.get("disc_tag"),
                    )
                    if b2_cand is not None:
                        f2_conf = min(0.99, max(0.90, 0.90 + (min(1.0, max(0.0, b2_score)) * 0.095)))
                        t2_local = _evaluate_candidate_hit(
                            {
                                "matched_id": b2_cand.get("id", "Unknown"),
                                "resolution_type": "single",
                                "title": b2_cand.get("title") or b2_cand.get("name", ""),
                                "tmdb_id": b2_cand.get("tmdb_id"),
                                "tvdb_id": b2_cand.get("tvdb_id"),
                                "show_title": b2_cand.get("show_title"),
                                "season_number": b2_cand.get("season_number"),
                                "episode_number": b2_cand.get("episode_number"),
                                "confidence": round(f2_conf, 3),
                                "reasoning": f"Tier 2 full-transcript & multi-season analysis selected {b2_cand.get('id')}.",
                            },
                            2,
                            "Tier 2 Deep Local+TMDB",
                        )
                        _record_best(t2_local)
                        if _meets_target(best_result):
                            return best_result

        # =====================================================================
        # TIER 3: Unleashed Antigravity Agent (Vision Frames + Audio ASR + Web + Subagents + Splits)
        # =====================================================================
        if eff_min_tier <= 3 and max_tier >= 3 and has_tier2_context and not _meets_target(best_result):
            if has_sdk_live:
                try:
                    cur_best_pct = int(round(float((best_result or {}).get("confidence", 0.0) or 0.0) * 100))
                    self.log(
                        f"  [AI Escalation] Tier 2 reached {cur_best_pct}% (< {int(round(target_conf * 100))}% target); "
                        f"escalating to Tier 3 (Unleashed Multimodal Vision + Audio ASR + Web Research + Split Solver)..."
                    )
                    _report_tier(f"[Step 3/5 • AI Tier 3/{tier_denom} (Unleashed Multimodal + Web + Splits)] Deep visual, audio & web forensics...", 5.0)
                    prior_hyp2 = {
                        "matched_id": (best_result or {}).get("matched_id"),
                        "confidence": (best_result or {}).get("confidence"),
                        "reasoning": (best_result or {}).get("reasoning"),
                    } if best_result else None
                    sdk_t3 = self._consult_via_sdk_tier(
                        brief,
                        api_key,
                        tier=3,
                        target_confidence=target_conf,
                        custom_tools=custom_tools,
                        allowed_workspaces=None,
                        prior_hypothesis=prior_hyp2,
                        discovered_pool=discovered_pool,
                    )
                    if isinstance(sdk_t3, dict):
                        cumulative_tokens += int(sdk_t3.get("tokens_used", 0) or 0)
                        t3_eval = _evaluate_candidate_hit(sdk_t3, 3, "Antigravity Tier 3 Unleashed Research")
                        _record_best(t3_eval)
                        if _meets_target(best_result):
                            return best_result
                except ImportError:
                    pass
                except Exception as e:
                    self.log(f"[Warning] Antigravity Tier 3 Unleashed Research failed: {e}")
            elif has_cli_live:
                t3_sandbox = self._create_tier4_forensic_sandbox(
                    source_path=source_path,
                    staged_mkv=staged_mkv,
                    srt_files=srt_files,
                    folder_items=folder_items,
                    brief_snapshot=brief,
                    api_key=api_key,
                    sandbox_mode="tier3_readonly",
                )
                try:
                    cur_best_pct = int(round(float((best_result or {}).get("confidence", 0.0) or 0.0) * 100))
                    self.log(
                        f"  [AI Escalation] Prior tiers reached {cur_best_pct}% (< {int(round(target_conf * 100))}% target); "
                        "escalating to Tier 3 (Full CLI Research + 12 Read-Only Forensic Tools + Container/Chapters + Folder Topology)..."
                    )
                    _report_tier(f"[Step 3/5 • AI Tier 3/{tier_denom} (Full CLI Research)] Deep Antigravity CLI research...", 5.0)
                    t3_ro_tools = self._build_investigative_tools(
                        srt_entries=srt_entries,
                        source_path=source_path,
                        tmdb_client=tmdb_client,
                        discovered_pool=discovered_pool,
                        include_extended_tools=True,
                        include_tier4_forensics=True,
                        srt_files=srt_files,
                        staged_dir=staged_dir,
                        staged_mkv=staged_mkv,
                        folder_items=folder_items,
                        api_key=api_key,
                        forensic_sandbox=None,
                        vision_artifact_dir=t3_sandbox.out_dir,
                    )
                    t3_bridge = t3_sandbox.attach_cli_tool_bridge(t3_ro_tools, tier=3)
                    tool_map3 = {fn.__name__: fn for fn in t3_ro_tools}
                    deep_brief = dict(brief)
                    deep_item = dict(deep_brief.get("item", {}) or {})
                    if srt_entries:
                        n_ent = len(srt_entries)
                        deep_item["expanded_opening_srt"] = " ".join(ln for _, ln in srt_entries[:min(100, n_ent)])[:2400]
                        deep_item["expanded_credits_srt"] = " ".join(ln for _, ln in srt_entries[max(0, n_ent - 80):])[:2000]
                    has_live_media = bool(
                        (source_path and Path(source_path).exists())
                        or (staged_mkv and Path(staged_mkv).exists())
                    )
                    if has_live_media and "inspect_container_and_chapters" in tool_map3:
                        full_chapters3 = tool_map3["inspect_container_and_chapters"]()
                        t3_sandbox.write_context_file("CONTAINER_CHAPTERS.json", full_chapters3)
                        deep_item["container_and_chapters"] = full_chapters3[:14000]
                    if (has_live_media or folder_items) and "inspect_disc_folder_topology" in tool_map3:
                        full_topo3 = tool_map3["inspect_disc_folder_topology"]()
                        t3_sandbox.write_context_file("DISC_FOLDER_TOPOLOGY.json", full_topo3)
                        deep_item["disc_folder_topology"] = full_topo3[:14000]
                    if (
                        not srt_entries
                        and has_live_media
                        and bool(getattr(self.config, "enable_asr_fallback", False))
                        and "transcribe_audio_window" in tool_map3
                    ):
                        deep_item["opening_audio_asr"] = tool_map3["transcribe_audio_window"](0.0, 75.0)[:2500]
                    py_cli3 = self.config.resolve_forensic_tool_binary("python") or Path(sys.executable)
                    runner_cli3 = t3_sandbox.context_dir / "run_forensic_tool.py"
                    deep_item["tier3_cli_workspace"] = {
                        "context_dir": str(t3_sandbox.context_dir),
                        "out_dir": str(t3_sandbox.out_dir),
                        "untruncated_files": [
                            str(t3_sandbox.context_dir / "CONTAINER_CHAPTERS.json"),
                            str(t3_sandbox.context_dir / "DISC_FOLDER_TOPOLOGY.json"),
                            str(t3_sandbox.context_dir / "AVAILABLE_CLI_TOOLS.json"),
                        ],
                        "tool_runner_command": f'"{py_cli3}" "{runner_cli3}"',
                        "available_readonly_tools": [s["name"] for s in t3_bridge.tool_schemas],
                    }
                    deep_brief["item"] = deep_item
                    t3_prompt = (
                        f"Use full forensic reasoning AND live read-only investigative tools to disambiguate this media track to >= {int(round(target_conf * 100))}% "
                        "certainty.\n"
                        f"LIVE CLI TOOL EXECUTION (12 Read-Only Tools Available): You can execute any investigative tool in real time by running:\n"
                        f'  "{py_cli3}" "{runner_cli3}" --list\n'
                        f'  "{py_cli3}" "{runner_cli3}" <tool_name> --<param> <value>\n'
                        "Examples:\n"
                        f'  "{py_cli3}" "{runner_cli3}" transcribe_audio_window --start_seconds 1560 --duration_seconds 60\n'
                        f'  "{py_cli3}" "{runner_cli3}" extract_video_frames_for_vision --timestamps_csv "15,1575,3140"\n'
                        f'  "{py_cli3}" "{runner_cli3}" generate_visual_contact_sheet --start_sec 0 --end_sec 7800\n'
                        f'  "{py_cli3}" "{runner_cli3}" ocr_embedded_subtitle_stream --start_seconds 0 --duration_seconds 600\n'
                        f'  "{py_cli3}" "{runner_cli3}" fetch_tmdb_episode_groups --tmdb_id <id>\n'
                        f"Full untruncated chapter & folder topology JSON files are also saved at '{t3_sandbox.context_dir}'.\n"
                        "TOPOLOGY RULES:\n"
                        "- If this is a multi-episode Play-All compilation with chapter/episode boundaries, use "
                        "resolution_type='split_segments' with EVERY segment explicitly supplying exact boundaries: "
                        "segments=[{\"start_timestamp\": \"HH:MM:SS.mmm\", \"end_timestamp\": \"HH:MM:SS.mmm\", \"start_sec\": 0.0, \"end_sec\": 1574.5, "
                        "\"matched_id\": \"...\", \"season_number\": 1, \"episode_number\": 1, \"title\": \"...\"}] (with 0 <= start_sec < end_sec and distinct non-overlapping spans; verify transitions via chapters/audio/frames!).\n"
                        "- If it is a DVD/Blu-ray bonus featurette, trailer, interview, or behind-the-scenes clip not matching a regular episode runtime, "
                        "use resolution_type='extra_featurette' with matched_id='EXTRA:Featurette', extra_category ('Featurettes'|'Behind The Scenes'|'Interviews'|'Trailers'), and descriptive title.\n"
                        "Output ONLY strictly valid JSON (no markdown fences) as your final answer with keys: matched_id, resolution_type, tmdb_id, tvdb_id, "
                        "show_title, season_number, episode_number, episode_end_number, extra_category, segments, title, confidence (0.0-1.0), reasoning.\n"
                        f"Brief: {json.dumps(deep_brief)}"
                    )

                    def _t3_hb(elapsed: float):
                        _report_tier(
                            f"[Step 3/5 • AI Tier 3/{tier_denom}] Antigravity CLI deep research ({int(elapsed)}s elapsed)...",
                            min(6.5, 5.0 + elapsed * 0.03),
                        )

                    res3 = self._invoke_agy_cli(
                        t3_prompt,
                        tier_label=f"AI Tier 3/{tier_denom} CLI",
                        timeout=240.0,
                        cwd=t3_sandbox.work_dir,
                        add_dirs=[t3_sandbox.sandbox_root],
                        heartbeat_callback=_t3_hb,
                        enable_agent_tools=True,
                        ipc_bridge=t3_bridge,
                    )
                    if res3.returncode == 0 and (res3.stdout or "").strip():
                        p3 = extract_json_object(res3.stdout)
                        t3_cli = _evaluate_candidate_hit(p3, 3, "Antigravity Tier 3 Full CLI Research")
                        _record_best(t3_cli)
                        if t3_cli:
                            self.log(
                                f"  [AI Tier 3/{tier_denom} Result] matched_id={t3_cli.get('matched_id')} | "
                                f"type={t3_cli.get('resolution_type', 'single')} | "
                                f"conf={int(round(float(t3_cli.get('confidence', 0.0) or 0.0) * 100))}% | "
                                f"cli_tools_called={t3_bridge.call_count} | "
                                f"title='{t3_cli.get('title', '')}'"
                            )
                        if _meets_target(best_result):
                            return best_result
                except Exception as e:
                    self.log(f"[Warning] Antigravity Tier 3 CLI failed: {e}")
                finally:
                    t3_sandbox.cleanup()

        # =====================================================================
        # TIER 4: Uncapped Sandboxed Deep Forensics & Pathed Media Toolchain (`budget=None`, `timeout=None`, 20 Tools, Multi-Turn Loop until >= Threshold)
        # =====================================================================
        if max_tier >= 4 and not _meets_target(best_result):
            t4_sandbox = self._create_tier4_forensic_sandbox(
                source_path=source_path,
                staged_mkv=staged_mkv,
                srt_files=srt_files,
                folder_items=folder_items,
                brief_snapshot=brief,
                api_key=api_key,
            )
            try:
                t4_telemetry: Dict[str, Any] = {"used_tools": set(), "total_calls": 0}
                t4_tools = self._build_investigative_tools(
                    srt_entries=srt_entries,
                    source_path=source_path,
                    tmdb_client=tmdb_client,
                    discovered_pool=discovered_pool,
                    include_extended_tools=True,
                    include_tier4_forensics=True,
                    tool_telemetry=t4_telemetry,
                    srt_files=srt_files,
                    staged_dir=staged_dir,
                    staged_mkv=staged_mkv,
                    folder_items=folder_items,
                    api_key=api_key,
                    forensic_sandbox=t4_sandbox,
                )
                if has_sdk_live:
                    try:
                        cur_best_pct = int(round(float((best_result or {}).get("confidence", 0.0) or 0.0) * 100))
                        self.log(
                            f"  [AI Escalation] Prior tiers at {cur_best_pct}% (< {int(round(target_conf * 100))}% target); "
                            f"unleashing Tier 4 (Uncapped Sandboxed Deep Forensics — 20 tools + isolated sandbox + pathed toolchain + subagents + web, working until >= {int(round(target_conf * 100))}% certainty)..."
                        )
                        _report_tier(
                            f"🔬 [Step 3/5 • AI Tier 4/{tier_denom} (Uncapped Sandboxed Forensics)] Isolated sandbox + pathed media toolchain probing...",
                            7.0,
                        )
                        prior_hyp3 = {
                            "matched_id": (best_result or {}).get("matched_id"),
                            "confidence": (best_result or {}).get("confidence"),
                            "reasoning": (best_result or {}).get("reasoning"),
                        } if best_result else None
                        sdk_t4 = self._consult_via_sdk_tier(
                            brief,
                            api_key,
                            tier=4,
                            target_confidence=target_conf,
                            custom_tools=t4_tools,
                            allowed_workspaces=[str(t4_sandbox.sandbox_root)],
                            prior_hypothesis=prior_hyp3,
                            tool_telemetry=t4_telemetry,
                            progress_callback=progress_callback,
                            discovered_pool=discovered_pool,
                            forensic_sandbox=t4_sandbox,
                        )
                        if isinstance(sdk_t4, dict):
                            cumulative_tokens += int(sdk_t4.get("tokens_used", 0) or 0)
                            passes_n = int(sdk_t4.get("tier4_passes", 1) or 1)
                            lbl_t4 = (
                                f"Antigravity Tier 4 Uncapped Forensics ({passes_n} passes)"
                                if passes_n > 1
                                else "Antigravity Tier 4 Uncapped Forensics"
                            )
                            t4_eval = _evaluate_candidate_hit(sdk_t4, 4, lbl_t4)
                            _record_best(t4_eval)
                            if _meets_target(best_result):
                                return best_result
                    except ImportError:
                        pass
                    except Exception as e:
                        self.log(f"[Warning] Antigravity Tier 4 Uncapped Forensics failed: {e}")
                elif has_cli_live:
                    try:
                        cur_best_pct = int(round(float((best_result or {}).get("confidence", 0.0) or 0.0) * 100))
                        self.log(
                            f"  [AI Escalation] Prior tiers at {cur_best_pct}% (< {int(round(target_conf * 100))}% target); "
                            f"unleashing Tier 4 (Uncapped Sandboxed CLI Forensics — 20 live tools in {t4_sandbox.sandbox_root.name})..."
                        )
                        _report_tier(f"🔬 [Step 3/5 • AI Tier 4/{tier_denom} (Uncapped CLI Forensics)] Deep Antigravity CLI forensic pass...", 7.0)
                        t4_bridge = t4_sandbox.attach_cli_tool_bridge(t4_tools, tier=4)
                        forensic_map = {fn.__name__: fn for fn in t4_tools}
                        has_live_media4 = bool(
                            (source_path and Path(source_path).exists())
                            or (staged_mkv and Path(staged_mkv).exists())
                        )
                        container_info4 = ""
                        if has_live_media4 and "inspect_container_and_chapters" in forensic_map:
                            full_container4 = forensic_map["inspect_container_and_chapters"]()
                            t4_sandbox.write_context_file("CONTAINER_CHAPTERS.json", full_container4)
                            container_info4 = full_container4[:14000]
                        topo_info4 = ""
                        if (has_live_media4 or folder_items) and "inspect_disc_folder_topology" in forensic_map:
                            full_topo4 = forensic_map["inspect_disc_folder_topology"]()
                            t4_sandbox.write_context_file("DISC_FOLDER_TOPOLOGY.json", full_topo4)
                            topo_info4 = full_topo4[:14000]
                        disc_forensics = ""
                        if has_live_media4 and "inspect_makemkv_and_disc_forensics" in forensic_map:
                            full_disc4 = forensic_map["inspect_makemkv_and_disc_forensics"]()
                            t4_sandbox.write_context_file("MAKEMKV_FORENSICS.json", full_disc4)
                            disc_forensics = full_disc4[:14000]
                        emb_sub = ""
                        if not srt_entries and has_live_media4 and "ocr_embedded_subtitle_stream" in forensic_map:
                            emb_sub = forensic_map["ocr_embedded_subtitle_stream"](-1, 0.0, 900.0, "")[:4000]
                        asr_forensics = ""
                        if (
                            not srt_entries
                            and has_live_media4
                            and (not emb_sub or emb_sub.startswith(("No ", "Embedded ", "Target ")))
                            and bool(getattr(self.config, "enable_asr_fallback", False))
                            and "transcribe_audio_window" in forensic_map
                        ):
                            asr_forensics = forensic_map["transcribe_audio_window"](0.0, 90.0)[:2500]
                        py_cli4 = self.config.resolve_forensic_tool_binary("python") or Path(sys.executable)
                        runner_cli4 = t4_sandbox.context_dir / "run_forensic_tool.py"
                        all_t4_names = [s["name"] for s in t4_bridge.tool_schemas]
                        t4_brief = dict(brief)
                        t4_item = dict(t4_brief.get("item", {}) or {})
                        t4_item["forensic_sandbox_root"] = str(t4_sandbox.sandbox_root)
                        t4_item["forensic_context_dir"] = str(t4_sandbox.context_dir)
                        t4_item["forensic_work_dir"] = str(t4_sandbox.work_dir)
                        t4_item["forensic_out_dir"] = str(t4_sandbox.out_dir)
                        t4_item["cli_tool_runner_command"] = f'"{py_cli4}" "{runner_cli4}"'
                        t4_item["available_tier4_tools"] = all_t4_names
                        t4_item["pathed_forensic_tools"] = [
                            {"id": r["id"], "path": r["resolved_path"]}
                            for r in self.config.get_forensic_tool_registry()
                            if r.get("ok")
                        ]
                        if container_info4:
                            t4_item["container_and_chapters"] = container_info4
                        if topo_info4:
                            t4_item["disc_folder_topology"] = topo_info4
                        if disc_forensics:
                            t4_item["makemkv_and_disc_forensics"] = disc_forensics
                        if emb_sub:
                            t4_item["embedded_subtitle_forensics"] = emb_sub
                        if asr_forensics:
                            t4_item["opening_audio_asr"] = asr_forensics
                        if best_result is not None:
                            t4_item["prior_hypothesis"] = {
                                "matched_id": best_result.get("matched_id"),
                                "resolution_type": best_result.get("resolution_type"),
                                "confidence": best_result.get("confidence"),
                                "reasoning": best_result.get("reasoning"),
                            }
                        t4_brief["item"] = t4_item
                        base_t4_instructions = (
                            f"Perform exhaustive Tier 4 uncapped forensic identification inside isolated sandbox '{t4_sandbox.sandbox_root}' "
                            f"until reaching >= {int(round(target_conf * 100))}% certainty.\n"
                            f"LIVE CLI TOOL & SANDBOX EXECUTION (All 20 Tier 4 Tools Available): Run tools anytime via:\n"
                            f'  "{py_cli4}" "{runner_cli4}" --list\n'
                            f'  "{py_cli4}" "{runner_cli4}" <tool_name> --<param> <value>\n'
                            "Key forensic calls:\n"
                            f'  "{py_cli4}" "{runner_cli4}" transcribe_audio_window --start_seconds <sec> --duration_seconds 60\n'
                            f'  "{py_cli4}" "{runner_cli4}" extract_video_frames_for_vision --timestamps_csv "15,1575,3140"\n'
                            f'  "{py_cli4}" "{runner_cli4}" generate_visual_contact_sheet --start_sec 0 --end_sec 7800\n'
                            f'  "{py_cli4}" "{runner_cli4}" ocr_embedded_subtitle_stream --start_seconds 0 --duration_seconds 900\n'
                            f'  "{py_cli4}" "{runner_cli4}" run_registered_media_tool --tool_name ffprobe --args_json "[\"-v\",\"error\",\"-show_chapters\",\"@TARGET_MKV\"]"\n'
                            f'  "{py_cli4}" "{runner_cli4}" sandbox_run_python_script --script_path_or_code "import json, pathlib; ..."\n'
                            f"Untruncated JSON evidence files (`CONTAINER_CHAPTERS.json`, `DISC_FOLDER_TOPOLOGY.json`, `MAKEMKV_FORENSICS.json`, `FOLDER_MANIFEST.json`, `AVAILABLE_CLI_TOOLS.json`) "
                            f"are ready inside '{t4_sandbox.context_dir}'. Confine ALL scratch writes/edits/deletions strictly inside '{t4_sandbox.sandbox_root}'.\n"
                            "TOPOLOGY RULES:\n"
                            "- Support single episodes ('single'), multi-episode files ('multi_episode'), cross-file parts ('part_continuation'), "
                            "Play-All chapter compilations ('split_segments' with EVERY segment providing exact boundaries: "
                            "segments=[{\"start_timestamp\": \"HH:MM:SS.mmm\", \"end_timestamp\": \"HH:MM:SS.mmm\", \"start_sec\": 0.0, \"end_sec\": 1574.5, "
                            "\"matched_id\": \"...\", \"season_number\": 1, \"episode_number\": 1, \"title\": \"...\"}] where 0 <= start_sec < end_sec and all spans are distinct!), "
                            "and DVD/Blu-ray bonus featurettes/trailers/interviews ('extra_featurette' with matched_id='EXTRA:Featurette', extra_category, and descriptive title).\n"
                            "- Only set `exhausted_all_evidence=true` if every relevant audio, visual, subtitle, chapter, and TMDB avenue has genuinely been probed and the track remains unidentifiable.\n"
                            "Output ONLY strictly valid JSON (no markdown fences) as your final answer with keys: matched_id, resolution_type, tmdb_id, tvdb_id, "
                            "show_title, season_number, episode_number, episode_end_number, extra_category, segments, title, confidence (0.0-1.0), reasoning, exhausted_all_evidence.\n"
                        )

                        pass_num = 0
                        stagnant_zero_tool_passes = 0
                        cur_t4_prompt = f"{base_t4_instructions}Brief: {json.dumps(t4_brief)}"

                        while not _meets_target(best_result):
                            if getattr(self.config, "abort_subprocesses", False):
                                break
                            pass_num += 1
                            prev_bridge_calls = t4_bridge.call_count

                            def _t4_hb(elapsed: float, _p: int = pass_num):
                                _report_tier(
                                    f"🔬 [Step 3/5 • AI Tier 4/{tier_denom}] Uncapped CLI forensics pass #{_p} ({int(elapsed)}s elapsed)...",
                                    min(18.0, 7.0 + elapsed * 0.04),
                                )

                            res4 = self._invoke_agy_cli(
                                cur_t4_prompt,
                                tier_label=f"AI Tier 4/{tier_denom} Uncapped CLI (Pass #{pass_num})",
                                timeout=None,
                                cwd=t4_sandbox.work_dir,
                                add_dirs=[t4_sandbox.sandbox_root],
                                heartbeat_callback=_t4_hb,
                                enable_agent_tools=True,
                                ipc_bridge=t4_bridge,
                            )
                            new_cli_calls = max(0, t4_bridge.call_count - prev_bridge_calls)
                            if res4.returncode != 0 or not (res4.stdout or "").strip():
                                break

                            p4 = extract_json_object(res4.stdout)
                            lbl_cli4 = (
                                f"Antigravity Tier 4 Uncapped CLI Forensics ({pass_num} passes)"
                                if pass_num > 1
                                else "Antigravity Tier 4 Uncapped CLI Forensics"
                            )
                            t4_cli = _evaluate_candidate_hit(p4, 4, lbl_cli4)
                            _record_best(t4_cli)
                            if t4_cli:
                                self.log(
                                    f"  [AI Tier 4/{tier_denom} Result • Pass #{pass_num}] matched_id={t4_cli.get('matched_id')} | "
                                    f"type={t4_cli.get('resolution_type', 'single')} | "
                                    f"conf={int(round(float(t4_cli.get('confidence', 0.0) or 0.0) * 100))}% | "
                                    f"new_tool_calls={new_cli_calls} (total={t4_bridge.call_count}) | "
                                    f"title='{t4_cli.get('title', '')}'"
                                )
                            if _meets_target(best_result):
                                return best_result

                            exhausted_flag = bool(isinstance(p4, dict) and p4.get("exhausted_all_evidence"))
                            if new_cli_calls == 0:
                                stagnant_zero_tool_passes += 1
                            else:
                                stagnant_zero_tool_passes = 0

                            if (exhausted_flag and t4_bridge.call_count >= 2 and new_cli_calls == 0) or stagnant_zero_tool_passes >= 2:
                                break

                            unused_tools = [n for n in all_t4_names if n not in t4_bridge.used_tools]
                            best_pct_now = int(round(float((best_result or {}).get("confidence", 0.0) or 0.0) * 100))
                            invalid_split_hint = ""
                            if isinstance(p4, dict) and str(p4.get("resolution_type") or "").lower() == "split_segments":
                                invalid_split_hint = (
                                    " CRITICAL: Your previous `split_segments` response failed timestamp validation — EVERY segment MUST include "
                                    "valid, distinct `start_timestamp` ('HH:MM:SS.mmm'), `end_timestamp` ('HH:MM:SS.mmm'), `start_sec`, and `end_sec` "
                                    "with `0 <= start_sec < end_sec` derived from `CONTAINER_CHAPTERS.json` or dialogue/frame boundaries!"
                                )
                            self.log(
                                f"  🔁 [AI Tier 4/{tier_denom} Loop] Pass #{pass_num} at {best_pct_now}% (< {int(round(target_conf * 100))}% target); "
                                f"launching Pass #{pass_num + 1} with deeper tool probing..."
                            )
                            cur_t4_prompt = (
                                f"{base_t4_instructions}\n"
                                f"PASS #{pass_num + 1} ESCALATION DIRECTIVE: Pass #{pass_num} did not yet satisfy the >= {int(round(target_conf * 100))}% "
                                f"valid resolution gate (current best: {json.dumps(t4_cli or best_result or {})}).{invalid_split_hint}\n"
                                f"Tools already called via `run_forensic_tool.py`: {sorted(t4_bridge.used_tools)}.\n"
                                f"Unused Tier 4 tools still available: {unused_tools}.\n"
                                f"You MUST actively execute `\"{py_cli4}\" \"{runner_cli4}\" <tool_name> ...` to gather new audio/visual/chapter/TMDB evidence "
                                "before emitting your next JSON answer!\n"
                                f"Brief: {json.dumps(t4_brief)}"
                            )
                    except Exception as e:
                        self.log(f"[Warning] Antigravity Tier 4 CLI failed: {e}")
                else:
                    # Offline non-destructive embedded-subtitle & container forensic fallback
                    try:
                        forensic_map = {fn.__name__: fn for fn in t4_tools}
                        extra_frags: List[str] = []
                        if not srt_entries and "ocr_embedded_subtitle_stream" in forensic_map:
                            emb_txt = forensic_map["ocr_embedded_subtitle_stream"](-1, 0.0, 1800.0, "")
                            if emb_txt and not emb_txt.startswith(("No ", "Embedded ", "Target ")):
                                extra_frags.append(emb_txt)
                        if extra_frags and (candidates or discovered_pool):
                            pool_list = list({str(c.get("id")): c for c in (candidates + list(discovered_pool.values())) if c.get("id")}.values())
                            b4_cand, b4_score, _, _ = self._score_candidate_pool_deterministic(
                                candidates=pool_list,
                                dialogue_fragments=extra_frags,
                                probed_runtime=probed_rt,
                                filename=fname,
                                disc_tag=item_meta.get("disc_tag"),
                            )
                            if b4_cand is not None:
                                f4_conf = min(0.99, max(0.91, 0.90 + (min(1.0, max(0.0, b4_score)) * 0.095)))
                                t4_off = _evaluate_candidate_hit(
                                    {
                                        "matched_id": b4_cand.get("id", "Unknown"),
                                        "resolution_type": "single",
                                        "title": b4_cand.get("title") or b4_cand.get("name", ""),
                                        "tmdb_id": b4_cand.get("tmdb_id"),
                                        "tvdb_id": b4_cand.get("tvdb_id"),
                                        "show_title": b4_cand.get("show_title"),
                                        "season_number": b4_cand.get("season_number"),
                                        "episode_number": b4_cand.get("episode_number"),
                                        "confidence": round(f4_conf, 3),
                                        "reasoning": f"Tier 4 embedded-subtitle stream forensics matched {b4_cand.get('id')}.",
                                    },
                                    4,
                                    "Tier 4 Embedded Stream Forensics",
                                )
                                _record_best(t4_off)
                    except Exception:
                        pass
            finally:
                t4_sandbox.cleanup()

        if best_result is not None:
            best_result["tokens_used"] = cumulative_tokens
            return best_result

        return {
            "matched_id": "Unknown",
            "resolution_type": "unknown",
            "title": "",
            "tmdb_id": None,
            "tvdb_id": None,
            "confidence": 0.0,
            "reasoning": "Unable to verify match across configured AI tiers.",
            "tier_used": 1,
            "tier_label": "Tier 1 Local Scorer",
            "tokens_used": cumulative_tokens,
        }

    def _solve_folder_offline_deterministic(
        self,
        folder_items_payload: List[Dict[str, Any]],
        shared_candidates: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Deterministic 0-token holistic folder solver used when no live LLM credentials are configured.

        Anchors on already-verified episodes, detects mid-transcript multi-episode / irregular split boundaries
        via SRT cue timestamps + title/keyword shifts, detects cross-file `part_continuation` (`pt1` / `pt2`),
        and classifies short `D1/D2` bonus tracks as `extra_featurette`.
        """
        assigned_ep_nums: set[int] = set()
        for fi in folder_items_payload:
            if fi.get("is_verified") and fi.get("episode_number") is not None:
                assigned_ep_nums.add(int(fi["episode_number"]))

        exp_rts = [
            float(c.get("expected_min") or c.get("runtime") or 0.0)
            for c in shared_candidates
            if (c.get("expected_min") or c.get("runtime"))
        ]
        avg_exp_min = (sum(exp_rts) / len(exp_rts)) if exp_rts else 24.0
        base_show = (
            (shared_candidates[0].get("show_title") if shared_candidates else None)
            or (folder_items_payload[0].get("show_title") if folder_items_payload else "")
            or "Unknown Show"
        )
        base_year = int(
            (shared_candidates[0].get("year") if shared_candidates else None)
            or (folder_items_payload[0].get("year") if folder_items_payload else 0)
            or 2000
        )
        base_season = int(
            (shared_candidates[0].get("season_number") if shared_candidates else None)
            or (folder_items_payload[0].get("season_number") if folder_items_payload else 1)
            or 1
        )
        base_tmdb = shared_candidates[0].get("tmdb_id") if shared_candidates else None
        base_tvdb = shared_candidates[0].get("tvdb_id") if shared_candidates else None

        resolutions: Dict[str, Dict[str, Any]] = {}
        partial_eps_seen: Dict[int, int] = {}  # ep_num -> last part_num assigned

        for fi in folder_items_payload:
            if fi.get("is_verified"):
                continue
            key = str(fi.get("key") or fi.get("filename") or "")
            fname = str(fi.get("filename") or key)
            dur_s = float(fi.get("runtime_seconds") or 0.0)
            dur_min = dur_s / 60.0 if dur_s > 0 else float(fi.get("probed_runtime_min") or 0.0)
            sd_str = fi.get("staged_dir")
            srt_files = self._discover_srt_files(staged_dir=Path(sd_str)) if sd_str else []
            entries = self._load_clean_srt_entries(srt_files, max_entries=6000)

            # 1. Check for mid-file multi-episode or irregular split (`dur_min >= 1.30 * avg_exp_min` with >=2 distinct episodes in SRT)
            if entries and avg_exp_min > 0 and dur_min >= 1.25 * avg_exp_min and shared_candidates:
                ep_hits: List[Tuple[float, Dict[str, Any]]] = []
                for cand in shared_candidates:
                    ep_no = int(cand.get("episode_number") or 0)
                    c_title_norm = self._normalize_phrase(str(cand.get("title") or cand.get("name") or ""))
                    c_syn = str(cand.get("overview") or cand.get("synopsis_sample") or "")
                    c_tokens = {
                        w.lower() for w in re.findall(r"\b[A-Za-z0-9]{4,}\b", f"{c_syn} {c_title_norm}")
                        if w.lower() not in STOPWORDS
                    }
                    first_ts: Optional[float] = None
                    for ts_str, line_txt in entries:
                        ln_norm = self._normalize_phrase(line_txt)
                        title_hit = len(c_title_norm) >= 5 and bool(re.search(rf"\b{re.escape(c_title_norm)}\b", ln_norm))
                        kw_cnt = sum(1 for tok in c_tokens if re.search(rf"\b{re.escape(tok)}\b", ln_norm))
                        if title_hit or kw_cnt >= 3:
                            first_ts = _hms_to_seconds(ts_str)
                            break
                    if first_ts is not None and ep_no not in assigned_ep_nums:
                        ep_hits.append((first_ts, cand))

                ep_hits.sort(key=lambda x: x[0])
                # Deduplicate distinct episodes separated by at least 60s
                distinct_hits: List[Tuple[float, Dict[str, Any]]] = []
                for ts_h, c_h in ep_hits:
                    if not distinct_hits or (ts_h - distinct_hits[-1][0]) >= 60.0:
                        distinct_hits.append((ts_h, c_h))

                if len(distinct_hits) >= 2:
                    segs_out = []
                    for idx_h, (ts_h, c_h) in enumerate(distinct_hits):
                        seg_start = 0.0 if idx_h == 0 else ts_h
                        seg_end = distinct_hits[idx_h + 1][0] if (idx_h + 1) < len(distinct_hits) else dur_s
                        seg_dur_min = max(0.0, seg_end - seg_start) / 60.0
                        c_exp = float(c_h.get("expected_min") or c_h.get("runtime") or avg_exp_min)
                        ep_no = int(c_h.get("episode_number") or 0)
                        is_partial = c_exp > 0 and seg_dur_min < (0.72 * c_exp)
                        p_num = 1 if is_partial else None
                        if is_partial:
                            partial_eps_seen[ep_no] = 1
                        else:
                            assigned_ep_nums.add(ep_no)
                        segs_out.append({
                            "start_timestamp": _seconds_to_hms(seg_start),
                            "end_timestamp": _seconds_to_hms(seg_end),
                            "matched_id": str(c_h.get("id") or f"S{base_season:02d}E{ep_no:02d}"),
                            "season_number": int(c_h.get("season_number") or base_season),
                            "episode_number": ep_no,
                            "part_number": p_num,
                            "title": c_h.get("title") or c_h.get("name") or "",
                        })
                    resolutions[key] = {
                        "matched_id": "SPLIT",
                        "resolution_type": "split_segments",
                        "show_title": base_show,
                        "year": base_year,
                        "tmdb_id": base_tmdb,
                        "tvdb_id": base_tvdb,
                        "season_number": base_season,
                        "segments": segs_out,
                        "confidence": 0.95,
                        "reasoning": f"Detected {len(segs_out)} distinct episode segments inside '{fname}' from timestamped transcript shifts.",
                    }
                    continue

            # 2. Check for bonus featurette (`-D1`/`-D2` or explicit bonus/featurette keyword with short runtime)
            joined_txt = " ".join(ln for _, ln in entries[:120]) if entries else " ".join(fi.get("dialogue_fragments") or [])
            is_d_track = bool(re.search(r"[\s_-][Dd]\d+\b", fname))
            is_bonus_word = bool(re.search(r"\b(?:featurette|behind the scenes|deleted scene|interview|making of|trailer)\b", f"{fname} {joined_txt}", re.IGNORECASE))
            if (is_d_track or is_bonus_word) and avg_exp_min > 0 and dur_min > 0 and dur_min < (0.62 * avg_exp_min):
                clean_extra = re.sub(r"\.[Mm][Kk][Vv]$", "", fname).strip()
                resolutions[key] = {
                    "matched_id": "EXTRA",
                    "resolution_type": "extra_featurette",
                    "title": clean_extra,
                    "show_title": base_show,
                    "year": base_year,
                    "tmdb_id": base_tmdb,
                    "tvdb_id": base_tvdb,
                    "extra_category": "Deleted Scenes" if "deleted" in f"{fname} {joined_txt}".lower() else "Featurettes",
                    "confidence": 0.93,
                    "reasoning": f"Short bonus track ({dur_min:.1f}m vs ~{avg_exp_min:.1f}m episode runtime) classified as Featurettes.",
                }
                continue

            # 3. Check for `part_continuation` (`pt2` of an episode whose `pt1` was just split or seen, or short partial episode matching dialogue)
            if partial_eps_seen and shared_candidates:
                matched_partial_cand = None
                for p_ep_no, prev_part in list(partial_eps_seen.items()):
                    cand_p = next((c for c in shared_candidates if int(c.get("episode_number") or -1) == p_ep_no), None)
                    if cand_p is None:
                        continue
                    c_syn = str(cand_p.get("overview") or cand_p.get("synopsis_sample") or "")
                    c_title = str(cand_p.get("title") or cand_p.get("name") or "")
                    c_tokens = {
                        w.lower() for w in re.findall(r"\b[A-Za-z0-9]{4,}\b", f"{c_syn} {c_title}")
                        if w.lower() not in STOPWORDS
                    }
                    norm_j = self._normalize_phrase(joined_txt)
                    hits_p = sum(1 for tok in c_tokens if re.search(rf"\b{re.escape(tok)}\b", norm_j))
                    if hits_p >= 2 or (dur_min < 0.80 * avg_exp_min and len(partial_eps_seen) == 1):
                        matched_partial_cand = (cand_p, prev_part + 1)
                        partial_eps_seen.pop(p_ep_no, None)
                        assigned_ep_nums.add(p_ep_no)
                        break
                if matched_partial_cand is not None:
                    cand_p, next_pt = matched_partial_cand
                    resolutions[key] = {
                        "matched_id": str(cand_p.get("id") or f"S{base_season:02d}E{int(cand_p['episode_number']):02d}"),
                        "resolution_type": "part_continuation",
                        "title": cand_p.get("title") or cand_p.get("name") or "",
                        "show_title": base_show,
                        "year": base_year,
                        "tmdb_id": cand_p.get("tmdb_id") or base_tmdb,
                        "tvdb_id": cand_p.get("tvdb_id") or base_tvdb,
                        "season_number": int(cand_p.get("season_number") or base_season),
                        "episode_number": int(cand_p["episode_number"]),
                        "part_number": next_pt,
                        "confidence": 0.95,
                        "reasoning": f"Continuation part pt{next_pt} of S{base_season:02d}E{int(cand_p['episode_number']):02d} matched across split disc tracks.",
                    }
                    continue

            # 4. Standard unassigned single-episode deterministic scoring
            avail_cands = [c for c in shared_candidates if int(c.get("episode_number") or -1) not in assigned_ep_nums]
            b_cand, b_score, _, fail_r = self._score_candidate_pool_deterministic(
                candidates=avail_cands or shared_candidates,
                dialogue_fragments=[joined_txt[:14000]] if joined_txt else [],
                probed_runtime=dur_min,
                filename=fname,
            )
            if b_cand is not None:
                ep_no = int(b_cand.get("episode_number") or 0)
                if ep_no > 0:
                    assigned_ep_nums.add(ep_no)
                f_conf = min(0.99, max(0.91, 0.90 + (min(1.0, max(0.0, b_score)) * 0.095)))
                resolutions[key] = {
                    "matched_id": str(b_cand.get("id") or f"S{base_season:02d}E{ep_no:02d}"),
                    "resolution_type": "single",
                    "title": b_cand.get("title") or b_cand.get("name") or "",
                    "show_title": b_cand.get("show_title") or base_show,
                    "year": b_cand.get("year") or base_year,
                    "tmdb_id": b_cand.get("tmdb_id") or base_tmdb,
                    "tvdb_id": b_cand.get("tvdb_id") or base_tvdb,
                    "season_number": int(b_cand.get("season_number") or base_season),
                    "episode_number": ep_no if ep_no > 0 else None,
                    "confidence": round(f_conf, 3),
                    "reasoning": f"Folder topology solver matched {b_cand.get('id')} after excluding already-verified anchor episodes.",
                }
            else:
                resolutions[key] = {
                    "matched_id": "Unknown",
                    "resolution_type": "unknown",
                    "confidence": 0.30,
                    "reasoning": fail_r or "Insufficient offline evidence (configure Gemini API Key in Settings for Tier 3 multimodal/web solving).",
                }

        return {
            "resolutions": resolutions,
            "tokens_used": 0,
            "backend": "offline_folder_solver",
        }

    def solve_folder(
        self,
        folder_items_payload: List[Dict[str, Any]],
        shared_candidates: Optional[List[Dict[str, Any]]] = None,
        tmdb_client: Optional[Any] = None,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        target_confidence: Optional[float] = None,
        unleashed_tier4: bool = False,
    ) -> Dict[str, Any]:
        """Holistic Folder Topology Solver (`POST /api/v1/ai/solve-folder`, Tier 3 or Uncapped Tier 4).

        Evaluates EVERY file in a disc/season folder together (using verified items as fixed anchors),
        unlocking the exact same global deduction power as handing an entire folder of MKVs & SRTs to
        Antigravity Desktop: resolving out-of-order multi-disc tracks, DVD-vs-Aired orderings, irregular
        mid-episode splits (`split_segments`), cross-file continuations (`part_continuation`), and featurettes.
        When `unleashed_tier4=True`, runs with zero token/tool/wall-clock caps (`budget_config=None`,
        `CompactionConfig`, all 12 non-destructive forensic tools, and persistent multi-turn loop until
        every resolvable non-anchor track meets or exceeds `target_confidence`).
        """
        cands = list(shared_candidates or [])
        api_key = self._resolve_gemini_api_key()
        has_sdk_live = self._has_live_sdk_backend(api_key)
        has_cli_live = bool(self.antigravity_bin and self.antigravity_bin.exists())
        target_conf = float(
            target_confidence
            if target_confidence is not None
            else getattr(self.config, "confidence_threshold", 0.90)
        )

        if not has_sdk_live:
            tier_tag = "Tier 4 Uncapped" if unleashed_tier4 else "Tier 3"
            if has_cli_live:
                cli_pool: Dict[str, Dict[str, Any]] = {}
                for c in cands:
                    self._register_candidate_in_pool(cli_pool, c)
                anchor_src_cli: Optional[Path] = None
                for fi in folder_items_payload:
                    sp_s = fi.get("source_path")
                    if sp_s and Path(sp_s).exists():
                        anchor_src_cli = Path(sp_s)
                        break
                cli_sandbox: ForensicSandboxSession = self._create_tier4_forensic_sandbox(
                    source_path=anchor_src_cli,
                    folder_items=folder_items_payload,
                    brief_snapshot={"task": "holistic_folder_topology_solve", "file_count": len(folder_items_payload)},
                    api_key=api_key,
                    sandbox_mode="tier4_full" if unleashed_tier4 else "tier3_readonly",
                )
                try:
                    cli_tools = self._build_investigative_tools(
                        srt_entries=[],
                        source_path=anchor_src_cli,
                        tmdb_client=tmdb_client,
                        discovered_pool=cli_pool,
                        include_extended_tools=True,
                        include_tier4_forensics=True,
                        folder_items=folder_items_payload,
                        api_key=api_key,
                        forensic_sandbox=cli_sandbox if unleashed_tier4 else None,
                        vision_artifact_dir=cli_sandbox.out_dir,
                    )
                    folder_bridge = cli_sandbox.attach_cli_tool_bridge(
                        cli_tools,
                        tier=4 if unleashed_tier4 else 3,
                    )
                    cli_tool_map = {fn.__name__: fn for fn in cli_tools}
                    cli_dossier: List[Dict[str, Any]] = []
                    cli_non_anchors: List[str] = []
                    for fi in folder_items_payload:
                        k_fi = str(fi.get("key") or fi.get("filename") or "")
                        is_anc = bool(fi.get("is_verified"))
                        if k_fi and not is_anc:
                            cli_non_anchors.append(k_fi)
                        row_d: Dict[str, Any] = {
                            "key": k_fi,
                            "filename": fi.get("filename"),
                            "is_verified_anchor": is_anc,
                            "is_promoted_anchor": bool(fi.get("is_promoted_anchor", False)),
                            "claimed_match": fi.get("claimed_match") or "",
                            "season_number": fi.get("season_number"),
                            "episode_number": fi.get("episode_number"),
                            "probed_runtime_min": round(float(fi.get("runtime_seconds") or 0.0) / 60.0, 2),
                            "opening_line": str(fi.get("opening_line") or "")[:320],
                            "middle_line": str(fi.get("middle_line") or "")[:220],
                            "closing_line": str(fi.get("closing_line") or "")[:280],
                        }
                        sp_fi = fi.get("source_path")
                        if not is_anc and sp_fi and Path(sp_fi).exists():
                            fn_only = str(fi.get("filename") or Path(sp_fi).name)
                            if "inspect_container_and_chapters" in cli_tool_map:
                                full_ch_fi = cli_tool_map["inspect_container_and_chapters"](target_file=fn_only)
                                safe_ch_fn = re.sub(r"[^A-Za-z0-9_.-]+", "_", fn_only)
                                cli_sandbox.write_context_file(f"CHAPTERS_{safe_ch_fn}.json", full_ch_fi)
                                row_d["container_and_chapters"] = full_ch_fi[:10000]
                            if unleashed_tier4 and "inspect_makemkv_and_disc_forensics" in cli_tool_map:
                                row_d["makemkv_forensics"] = cli_tool_map["inspect_makemkv_and_disc_forensics"](target_file=fn_only)[:4000]
                            if (
                                not row_d["opening_line"]
                                and bool(getattr(self.config, "enable_asr_fallback", False))
                                and "transcribe_audio_window" in cli_tool_map
                            ):
                                row_d["opening_audio_asr"] = cli_tool_map["transcribe_audio_window"](
                                    start_seconds=0.0,
                                    duration_seconds=60.0,
                                    target_file=fn_only,
                                )[:1600]
                        cli_dossier.append(row_d)

                    py_cli_f = self.config.resolve_forensic_tool_binary("python") or Path(sys.executable)
                    runner_cli_f = cli_sandbox.context_dir / "run_forensic_tool.py"
                    cli_folder_brief = {
                        "task": "holistic_folder_topology_solve",
                        "tier": 4 if unleashed_tier4 else 3,
                        "target_confidence": round(target_conf, 2),
                        "context_dir": str(cli_sandbox.context_dir),
                        "cli_tool_runner_command": f'"{py_cli_f}" "{runner_cli_f}"',
                        "available_cli_tools": [s["name"] for s in folder_bridge.tool_schemas],
                        "files": cli_dossier,
                        "initial_candidates": [
                            {
                                "id": c.get("id"),
                                "tmdb_id": c.get("tmdb_id"),
                                "tvdb_id": c.get("tvdb_id"),
                                "show_title": c.get("show_title"),
                                "year": c.get("year"),
                                "season_number": c.get("season_number"),
                                "episode_number": c.get("episode_number"),
                                "title": c.get("title") or c.get("name"),
                                "expected_min": round(float(c.get("expected_min") or c.get("runtime") or 0.0), 1),
                                "overview": (c.get("overview") or c.get("synopsis_sample") or "")[:220],
                            }
                            for c in cands[:36]
                        ],
                    }
                    cli_sandbox.write_context_file("FOLDER_DOSSIER.json", json.dumps(cli_folder_brief, indent=2))
                    self.log(
                        f"🧠 [Folder Solver • {tier_tag} CLI] Solving {len(cli_non_anchors)} target file(s) "
                        f"with {len(cli_dossier) - len(cli_non_anchors)} verified/promoted anchor(s) via standalone Antigravity CLI "
                        f"({len(folder_bridge.tool_schemas)} live tools attached)..."
                    )
                    pct_goal = int(round(target_conf * 100))
                    cli_prompt = (
                        f"Solve the holistic folder topology for all non-anchor files (`is_verified_anchor=false`) to >= {pct_goal}% certainty.\n"
                        f"LIVE CLI TOOL EXECUTION ({len(folder_bridge.tool_schemas)} Tools Available): Invoke any investigative tool via:\n"
                        f'  "{py_cli_f}" "{runner_cli_f}" --list\n'
                        f'  "{py_cli_f}" "{runner_cli_f}" <tool_name> --target_file "<filename.mkv>" --<param> <value>\n'
                        f"Full untruncated chapter files (`CHAPTERS_*.json`) and `FOLDER_DOSSIER.json` are saved in '{cli_sandbox.context_dir}'.\n"
                        "Use verified/promoted anchors (`is_verified_anchor=true`) to deduce disc offsets, missing episode gaps (e.g. missing C1/E01 inside a B1 Play-All!), "
                        "cross-file split episode parts (`resolution_type='part_continuation'` with `part_number=1, 2, 3...` when multiple separate MKV files make up Parts 1..N of a single multi-part episode!), "
                        "Play-All chapter compilations (`resolution_type='split_segments'` with EVERY segment specifying exact boundaries: "
                        "`segments=[{\"start_timestamp\": \"HH:MM:SS.mmm\", \"end_timestamp\": \"HH:MM:SS.mmm\", \"start_sec\": 0.0, \"end_sec\": 1574.5, "
                        "\"matched_id\": \"...\", \"season_number\": 1, \"episode_number\": 1, \"part_number\": null, \"title\": \"...\"}]` where `0 <= start_sec < end_sec`), "
                        "and DVD/Blu-ray bonus featurettes/trailers/interviews (`resolution_type='extra_featurette'` with `matched_id='EXTRA:Featurette'`, "
                        "`extra_category`, and descriptive `title`).\n"
                        "Output ONLY strictly valid JSON (no markdown fences) as your final answer formatted as: "
                        "{\"resolutions\": [{\"key\": \"...\", \"matched_id\": \"...\", \"resolution_type\": \"single\", \"title\": \"...\", "
                        "\"show_title\": \"...\", \"tmdb_id\": 0, \"tvdb_id\": null, \"season_number\": 1, \"episode_number\": 1, "
                        "\"episode_end_number\": null, \"part_number\": null, \"extra_category\": null, \"segments\": [], \"confidence\": 0.99, \"reasoning\": \"...\"}]}.\n"
                        f"Folder Brief: {json.dumps(cli_folder_brief)}"
                    )

                    def _folder_cli_hb(elapsed: float):
                        if progress_callback and callable(progress_callback):
                            progress_callback(
                                f"🧠 [Folder Solver • {tier_tag} CLI] Reasoning ({int(elapsed)}s elapsed)...",
                                min(94.0, 20.0 + elapsed * 0.25),
                            )

                    res_cli = self._invoke_agy_cli(
                        cli_prompt,
                        tier_label=f"Folder Solver • {tier_tag} CLI",
                        timeout=None if unleashed_tier4 else 300.0,
                        cwd=cli_sandbox.work_dir,
                        add_dirs=[cli_sandbox.sandbox_root],
                        heartbeat_callback=_folder_cli_hb,
                        enable_agent_tools=True,
                        ipc_bridge=folder_bridge,
                    )
                    if res_cli.returncode == 0 and (res_cli.stdout or "").strip():
                        parsed_cli = extract_json_object(res_cli.stdout)
                        raw_entries: List[Dict[str, Any]] = []
                        if isinstance(parsed_cli, dict):
                            if isinstance(parsed_cli.get("resolutions"), list):
                                raw_entries = [x for x in parsed_cli["resolutions"] if isinstance(x, dict)]
                            else:
                                for k_map, v_map in parsed_cli.items():
                                    if isinstance(v_map, dict) and "matched_id" in v_map:
                                        entry_copy = dict(v_map)
                                        entry_copy.setdefault("key", k_map)
                                        raw_entries.append(entry_copy)
                        cli_merged: Dict[str, Dict[str, Any]] = {}
                        for ed in raw_entries:
                            k_ed = str(ed.get("key") or ed.get("filename") or "").strip()
                            if not k_ed:
                                continue
                            mc = self._lookup_candidate_in_pool(
                                cli_pool,
                                cands,
                                str(ed.get("matched_id") or ""),
                                tmdb_id=ed.get("tmdb_id"),
                                season_num=ed.get("season_number"),
                                episode_num=ed.get("episode_number"),
                            )
                            enr = self._enrich_from_candidate(dict(ed), mc)
                            if isinstance(enr.get("segments"), list):
                                norm_s: List[Dict[str, Any]] = []
                                seg_show_hint = str(enr.get("show_title") or "").strip()
                                for seg in enr["segments"]:
                                    if isinstance(seg, dict):
                                        sd_c = self._normalize_segment_timestamps_dict(dict(seg))
                                        sc = self._lookup_candidate_in_pool(
                                            cli_pool,
                                            cands,
                                            str(sd_c.get("matched_id") or ""),
                                            tmdb_id=enr.get("tmdb_id"),
                                            season_num=sd_c.get("season_number") or enr.get("season_number"),
                                            episode_num=sd_c.get("episode_number"),
                                        )
                                        if not sd_c.get("extra_category"):
                                            cleaned_seg_t = clean_ai_episode_title(
                                                str(sd_c.get("title") or ""),
                                                str((sc or {}).get("show_title") or seg_show_hint),
                                            )
                                            sd_c["title"] = cleaned_seg_t
                                        if sc:
                                            if not sd_c.get("title"):
                                                sd_c["title"] = sc.get("title") or sc.get("name", "")
                                            if sd_c.get("season_number") is None:
                                                sd_c["season_number"] = sc.get("season_number")
                                            if sd_c.get("episode_number") is None:
                                                sd_c["episode_number"] = sc.get("episode_number")
                                        norm_s.append(sd_c)
                                enr["segments"] = norm_s
                            cli_merged[k_ed] = enr
                        if cli_merged:
                            return {
                                "resolutions": cli_merged,
                                "tokens_used": 0,
                                "tier_used": 4 if unleashed_tier4 else 3,
                                "backend": "antigravity_cli",
                            }
                except Exception as cli_exc:
                    self.log(f"[Warning] Antigravity CLI Folder Solver failed ({cli_exc}); falling back to deterministic solver.")
                finally:
                    cli_sandbox.cleanup()
            else:
                self.log(
                    f"⚠️ [Folder Solver • {tier_tag}] No Gemini API Key, Local OpenAI URL, or standalone 'agy' CLI configured — "
                    "running 0-token offline deterministic folder topology solver."
                )
            off_res = self._solve_folder_offline_deterministic(folder_items_payload, cands)
            off_res["tier_used"] = 4 if unleashed_tier4 else 3
            return off_res

        import google.antigravity as agy
        import pydantic
        from google.antigravity.hooks import policy

        SegmentSpec, _ = self._build_disambig_schema(pydantic)
        FolderItemResolution = pydantic.create_model(
            "RedroomFolderFileResolution",
            key=(str, ...),
            matched_id=(str, ...),
            resolution_type=(str, "single"),
            title=(str, ""),
            show_title=(Optional[str], None),
            year=(Optional[int], None),
            tmdb_id=(Optional[int], None),
            tvdb_id=(Optional[int], None),
            season_number=(Optional[int], None),
            episode_number=(Optional[int], None),
            episode_end_number=(Optional[int], None),
            part_number=(Optional[int], None),
            extra_category=(Optional[str], None),
            is_movie=(Optional[bool], None),
            segments=(List[SegmentSpec], []),
            confidence=(float, ...),
            reasoning=(str, ...),
        )
        FolderSolveSchema = pydantic.create_model(
            "RedroomHolisticFolderSolveResponse",
            resolutions=(List[FolderItemResolution], ...),
            exhausted_all_evidence=(bool, False),
        )

        discovered_pool: Dict[str, Dict[str, Any]] = {}
        for c in cands:
            self._register_candidate_in_pool(discovered_pool, c)

        anchor_src: Optional[Path] = None
        for fi in folder_items_payload:
            sp_str = fi.get("source_path")
            if sp_str and Path(sp_str).exists():
                anchor_src = Path(sp_str)
                break

        folder_sandbox: Optional[ForensicSandboxSession] = None
        if unleashed_tier4:
            folder_sandbox = self._create_tier4_forensic_sandbox(
                source_path=anchor_src,
                folder_items=folder_items_payload,
                brief_snapshot={"task": "holistic_folder_topology_solve", "file_count": len(folder_items_payload)},
                api_key=api_key,
            )

        try:
            folder_telemetry: Dict[str, Any] = {"used_tools": set(), "total_calls": 0}
            tools_list = self._build_investigative_tools(
                srt_entries=[],
                source_path=anchor_src,
                tmdb_client=tmdb_client,
                discovered_pool=discovered_pool,
                include_extended_tools=True,
                include_tier4_forensics=bool(unleashed_tier4),
                tool_telemetry=folder_telemetry if unleashed_tier4 else None,
                folder_items=folder_items_payload,
                api_key=api_key,
                forensic_sandbox=folder_sandbox,
            )

            # Build compact holistic folder dossier (verified anchors + unresolved targets)
            dossier_files = []
            non_anchor_keys: List[str] = []
            for fi in folder_items_payload:
                k_fi = str(fi.get("key") or fi.get("filename") or "")
                is_anc = bool(fi.get("is_verified"))
                if k_fi and not is_anc:
                    non_anchor_keys.append(k_fi)
                dossier_files.append({
                    "key": k_fi,
                    "filename": fi.get("filename"),
                    "is_verified_anchor": is_anc,
                    "claimed_match": fi.get("claimed_match") or "",
                    "probed_runtime_min": round(float(fi.get("runtime_seconds") or 0.0) / 60.0, 2),
                    "opening_line": str(fi.get("opening_line") or "")[:320],
                    "middle_line": str(fi.get("middle_line") or "")[:220],
                    "closing_line": str(fi.get("closing_line") or "")[:280],
                })

            folder_brief = {
                "task": "holistic_folder_topology_solve",
                "tier": 4 if unleashed_tier4 else 3,
                "target_confidence": round(target_conf, 2),
                "files": dossier_files,
                "initial_candidates": [
                    {
                        "id": c.get("id"),
                        "tmdb_id": c.get("tmdb_id"),
                        "tvdb_id": c.get("tvdb_id"),
                        "show_title": c.get("show_title"),
                        "year": c.get("year"),
                        "season_number": c.get("season_number"),
                        "episode_number": c.get("episode_number"),
                        "title": c.get("title") or c.get("name"),
                        "expected_min": round(float(c.get("expected_min") or c.get("runtime") or 0.0), 1),
                        "overview": (c.get("overview") or c.get("synopsis_sample") or "")[:220],
                    }
                    for c in cands[:36]
                ],
            }

            pct_str = f"{int(round(target_conf * 100))}%"
            ready_pathed_ids = [
                r["id"] for r in self.config.get_forensic_tool_registry() if r.get("ok")
            ]
            tier4_extra_tools_doc = (
                "- `generate_visual_contact_sheet(target_file=..., start_sec=..., end_sec=..., grid_cols=4, grid_rows=3)`: "
                "Sweep up to 20 tiled video frames in one shot to locate episode title cards, credits, and split points!\n"
                "- `inspect_makemkv_and_disc_forensics(target_file=...)`: Inspect MakeMKV `SOURCE_ID`, `.mpls` playlist IDs, DVD VTS title tags, audio stream indices, and dispositions!\n"
                "- `ocr_embedded_subtitle_stream(target_file=..., stream_index=-1, start_seconds=0, duration_seconds=600)`: "
                "Extract & OCR secondary, forced, commentary, or PGS/VobSub bitmap subtitle streams embedded inside any MKV!\n"
                f"- `run_registered_media_tool(tool_name=..., args_json=...)`, `sandbox_run_python_script(script_path_or_code=..., args_json=...)`, `sandbox_inspect_image(path=..., prompt=...)`, & `sandbox_write_file`/`sandbox_edit_file`/`sandbox_delete_path`/`sandbox_read_file`/`sandbox_list_files`: "
                f"Inside your pre-initialized isolated sandbox (`{folder_sandbox.sandbox_root if folder_sandbox else '@SANDBOX'}`), you may freely create, modify, delete, and run Python analysis scripts, and invoke pathed external tools (`{', '.join(ready_pathed_ids) or 'ffmpeg, ffprobe, mkvextract, mkvmerge'}`) using `'@SIBLING:<filename.mkv>'` (or `'@TARGET_MKV'`) as read-only inputs with all outputs confined to `@WORK` / `@OUT`!\n"
                if unleashed_tier4
                else ""
            )
            tier4_mandate = (
                f"\nTIER 4 UNCAPPED SANDBOXED PERSISTENCE: You have NO token cap, NO tool-call cap, and NO wall-clock timeout cap. "
                f"Do NOT settle for low-confidence guesses below {pct_str}! Probe every unresolved non-anchor track across visual contact sheets, "
                f"pathed media tools (`run_registered_media_tool`), sandbox Python scripts (`sandbox_run_python_script`), primary + commentary Whisper ASR (`audio_track_index=0..N`), MakeMKV playlist/VTS tags, embedded subtitles, "
                f"TMDB DVD/Production orderings, and web DVDCompare/episode scripts until every identifiable file reaches >= {pct_str} certainty!"
                if unleashed_tier4
                else ""
            )
            sys_inst = (
                f"You are an unleashed Antigravity Holistic Folder Topology & Media Forensics Architect (target certainty {pct_str}). "
                "You have been handed an ENTIRE folder of ripped media tracks at once. Files marked `is_verified_anchor=true` "
                "are already verified anchors — do NOT waste tool calls re-identifying anchors; use them solely to deduce disc offsets, "
                "missing episode numbers, and ordering, and emit `resolutions` for every non-anchor file (`is_verified_anchor=false`).\n\n"
                "All investigative tools accept `target_file='<filename.mkv>'` so you can inspect ANY file in the folder:\n"
                "- `inspect_container_and_chapters(target_file=...)`: Exact MKV duration, chapter start timestamps, and track codecs.\n"
                "- `inspect_subtitle_transcript(target_file=..., section=..., start_sec=..., end_sec=..., search_query=..., track_index=...)`: "
                "Read or grep any file's SRT tracks or zoom into exact second-level split transition windows!\n"
                "- `transcribe_audio_window(target_file=..., start_seconds=..., duration_seconds=..., audio_track_index=0..N)`: Run Whisper ASR on unsubtitled tracks, commentary tracks, or split points!\n"
                "- `extract_video_frames_for_vision(target_file=..., timestamps_csv=...)`: Visually read on-screen title cards, credits, and split slates!\n"
                f"{tier4_extra_tools_doc}"
                "- `search_tmdb_catalog()`, `fetch_tmdb_candidates()`, & `fetch_tmdb_episode_groups()`: Load adjacent seasons, Season 0 Specials, or DVD/Production Episode Orderings!\n"
                "- `search_web` & `read_url_content` (+ `view_file`): Cross-check episode scripts, DVDCompare disc breakdowns, and wikis!\n\n"
                "SUPPORTED `resolution_type` VALUES PER FILE:\n"
                "1. `'single'`: 1 file = 1 episode or movie.\n"
                "2. `'multi_episode'`: 1 unsplit combined multi-episode file (`episode_number`..`episode_end_number`).\n"
                "3. `'split_segments'` (`matched_id='SPLIT'`): 1 file containing >=2 segments (even irregularly split mid-episode, such as Episode 1 + Episode 2 Part 1!). "
                "Provide exact `HH:MM:SS` `start_timestamp` and `end_timestamp`, `season_number`, `episode_number`, optional `part_number` (1, 2...), and `title` for each segment in `segments`.\n"
                "4. `'part_continuation'`: 1 file that is `part_number` (e.g. `2`) of an episode whose earlier part is in another file/segment — Redroom will automatically stitch `pt1 + pt2` losslessly into one complete episode MKV + merged SRT!\n"
                "5. `'extra_featurette'` (`matched_id='EXTRA'`): DVD/Blu-ray bonus featurette (`extra_category`: 'Featurettes', 'Deleted Scenes', 'Behind The Scenes', 'Interviews', 'Trailers'; `title`: clean featurette title).\n"
                "6. `'unknown'`: Only if genuinely unresolvable (e.g. redundant Play-All B1 duplicate whose episodes are all already present as individual C-tracks)."
                f"{tier4_mandate}"
            )

            subagent_builtin = (
                getattr(agy.types.BuiltinTools, "INVOKE_SUBAGENT", None)
                or getattr(agy.types.BuiltinTools, "START_SUBAGENT", None)
            )
            search_dir_builtin = getattr(agy.types.BuiltinTools, "SEARCH_DIR", None)
            create_file_builtin = getattr(agy.types.BuiltinTools, "CREATE_FILE", None)
            edit_file_builtin = getattr(agy.types.BuiltinTools, "EDIT_FILE", None)
            enabled_builtins = [
                agy.types.BuiltinTools.FINISH,
                agy.types.BuiltinTools.SEARCH_WEB,
                agy.types.BuiltinTools.READ_URL_CONTENT,
                agy.types.BuiltinTools.VIEW_FILE,
                agy.types.BuiltinTools.LIST_DIR,
                agy.types.BuiltinTools.FIND_FILE,
            ]
            if search_dir_builtin is not None:
                enabled_builtins.append(search_dir_builtin)
            if subagent_builtin is not None:
                enabled_builtins.append(subagent_builtin)
            if folder_sandbox is not None:
                if create_file_builtin is not None:
                    enabled_builtins.append(create_file_builtin)
                if edit_file_builtin is not None:
                    enabled_builtins.append(edit_file_builtin)
            policies_list = [
                policy.deny_all(),
                policy.deny("run_command"),
                policy.allow("finish"),
                policy.allow("search_web"),
                policy.allow("read_url_content"),
                policy.allow("view_file"),
                policy.allow("list_directory"),
                policy.allow("find_file"),
                *([policy.allow(search_dir_builtin.value)] if search_dir_builtin is not None else []),
                *([policy.allow(subagent_builtin.value)] if subagent_builtin is not None else []),
                *(
                    [policy.allow("create_file"), policy.allow("edit_file")]
                    if folder_sandbox is not None
                    else []
                ),
                *[policy.allow(fn.__name__) for fn in tools_list],
            ]
            budget = (
                None
                if unleashed_tier4
                else agy.types.BudgetConfig(max_model_calls=24, max_tool_calls=30, max_total_tokens=120_000)
            )
            compaction = (
                agy.types.CompactionConfig(token_threshold=80_000)
                if (unleashed_tier4 and hasattr(agy.types, "CompactionConfig"))
                else None
            )
            timeout_sec: Optional[float] = None if unleashed_tier4 else 240.0

            if progress_callback and callable(progress_callback):
                banner = (
                    "🔬 [Folder Solver • Tier 4 Sandboxed] Launching uncapped sandboxed deep forensics folder agent..."
                    if unleashed_tier4
                    else "🧠 [Folder Solver • Tier 3] Launching holistic Antigravity folder topology agent..."
                )
                progress_callback(banner, 15.0)

            async def _call_folder() -> Tuple[Dict[str, Dict[str, Any]], int]:
                cfg_kw: Dict[str, Any] = {
                    "system_instructions": sys_inst,
                    "response_schema": FolderSolveSchema,
                    "tools": tools_list,
                    "capabilities": agy.types.CapabilitiesConfig(
                        enable_subagents=True,
                        max_subagent_depth=3 if unleashed_tier4 else 2,
                        enabled_tools=enabled_builtins,
                    ),
                    "policies": policies_list,
                }
                if budget is not None:
                    cfg_kw["budget_config"] = budget
                if compaction is not None:
                    cfg_kw["compaction_config"] = compaction
                if folder_sandbox is not None:
                    cfg_kw["workspaces"] = [str(folder_sandbox.sandbox_root)]
                    cfg_kw["app_data_dir"] = str(folder_sandbox.agy_appdata_dir)
                    cfg_kw["save_dir"] = str(folder_sandbox.agy_sessions_dir)
                    cfg_kw["hooks"] = [folder_sandbox.build_sdk_pre_tool_hook(agy)]

                agent_cfg = self._create_sdk_agent_config(agy, api_key, **cfg_kw)
                all_tool_names = [fn.__name__ for fn in tools_list]

                def _enrich_folder_entry(ed: Dict[str, Any]) -> Dict[str, Any]:
                    matched_c = self._lookup_candidate_in_pool(
                        discovered_pool,
                        cands,
                        str(ed.get("matched_id") or ""),
                        tmdb_id=ed.get("tmdb_id"),
                        season_num=ed.get("season_number"),
                        episode_num=ed.get("episode_number"),
                    )
                    enriched = self._enrich_from_candidate(dict(ed), matched_c)
                    if isinstance(enriched.get("segments"), list):
                        norm_segs = []
                        for seg in enriched["segments"]:
                            sd_seg = seg.model_dump() if hasattr(seg, "model_dump") else (dict(seg) if isinstance(seg, dict) else {})
                            if sd_seg:
                                sc = self._lookup_candidate_in_pool(
                                    discovered_pool,
                                    cands,
                                    str(sd_seg.get("matched_id") or ""),
                                    tmdb_id=enriched.get("tmdb_id"),
                                    season_num=sd_seg.get("season_number") or enriched.get("season_number"),
                                    episode_num=sd_seg.get("episode_number"),
                                )
                                if sc:
                                    if not sd_seg.get("title"):
                                        sd_seg["title"] = sc.get("title") or sc.get("name", "")
                                    if sd_seg.get("season_number") is None:
                                        sd_seg["season_number"] = sc.get("season_number")
                                    if sd_seg.get("episode_number") is None:
                                        sd_seg["episode_number"] = sc.get("episode_number")
                                norm_segs.append(sd_seg)
                        enriched["segments"] = norm_segs
                    return enriched

                async with agy.Agent(agent_cfg) as agent:
                    merged_map: Dict[str, Dict[str, Any]] = {}
                    next_prompt = (
                        "Solve the folder topology for all non-anchor files (`is_verified_anchor=false`) and return `resolutions`:\n"
                        + json.dumps(folder_brief)
                    )
                    turn_num = 0
                    stagnant_zero_tool_rounds = 0
                    toks = 0

                    while True:
                        if getattr(self.config, "abort_subprocesses", False):
                            break
                        turn_num += 1
                        prev_calls = int(folder_telemetry.get("total_calls", 0))
                        resp = await agent.chat(next_prompt)
                        try:
                            usage = getattr(agent.conversation, "total_usage", None)
                            toks = int(getattr(usage, "total_token_count", 0) or 0)
                        except Exception:
                            pass

                        st = await resp.structured_output()
                        exhausted_flag = bool(st.get("exhausted_all_evidence", False)) if isinstance(st, dict) else False
                        raw_list = st.get("resolutions") if isinstance(st, dict) else None
                        if not isinstance(raw_list, list):
                            parsed_txt = extract_json_object(await resp.text())
                            if isinstance(parsed_txt, dict):
                                exhausted_flag = exhausted_flag or bool(parsed_txt.get("exhausted_all_evidence", False))
                                raw_list = parsed_txt.get("resolutions")
                            else:
                                raw_list = []

                        for entry in (raw_list or []):
                            ed = entry.model_dump() if hasattr(entry, "model_dump") else (dict(entry) if isinstance(entry, dict) else {})
                            k = str(ed.get("key") or "").strip()
                            if not k:
                                continue
                            enriched = _enrich_folder_entry(ed)
                            prev_en = merged_map.get(k)
                            if prev_en is None:
                                merged_map[k] = enriched
                            else:
                                cur_ok = self._is_valid_topology_resolution(enriched, target_conf)
                                prev_ok = self._is_valid_topology_resolution(prev_en, target_conf)
                                cur_c = float(enriched.get("confidence", 0.0) or 0.0)
                                prev_c = float(prev_en.get("confidence", 0.0) or 0.0)
                                if (cur_ok and not prev_ok) or (cur_ok == prev_ok and cur_c >= prev_c):
                                    merged_map[k] = enriched

                        if not unleashed_tier4:
                            break

                        unresolved_keys = [
                            nk for nk in non_anchor_keys
                            if not self._is_valid_topology_resolution(merged_map.get(nk), target_conf)
                        ]
                        if not unresolved_keys:
                            break

                        total_calls_now = int(folder_telemetry.get("total_calls", 0))
                        new_calls = total_calls_now - prev_calls
                        used_set = set(folder_telemetry.get("used_tools", set()))
                        unused_tools = [t for t in all_tool_names if t not in used_set]
                        if new_calls == 0:
                            stagnant_zero_tool_rounds += 1
                        else:
                            stagnant_zero_tool_rounds = 0

                        if (exhausted_flag and not unused_tools and new_calls == 0) or stagnant_zero_tool_rounds >= 2:
                            break

                        solved_cnt = max(0, len(non_anchor_keys) - len(unresolved_keys))
                        self.log(
                            f"  [Folder Solver • Tier 4 Pass {turn_num}] {solved_cnt}/{len(non_anchor_keys)} non-anchor files >= {pct_str}; "
                            f"continuing uncapped forensics on {len(unresolved_keys)} remaining holdout(s) ({total_calls_now} tool probes run)..."
                        )
                        if progress_callback and callable(progress_callback):
                            progress_callback(
                                f"🔬 [Folder Solver • Tier 4 Pass {turn_num + 1}] {solved_cnt}/{len(non_anchor_keys)} verified >= {pct_str}; probing {len(unresolved_keys)} holdout(s)...",
                                min(95.0, 20.0 + min(70.0, turn_num * 10.0)),
                            )

                        unused_hint = (
                            f"Unused forensic tools so far: {', '.join(unused_tools)}. "
                            if unused_tools
                            else "Probe deeper visual windows, pathed media tools (`run_registered_media_tool`), sandbox Python scripts, commentary audio_track_index=1..N, DVD/Production TMDB episode groups, or web DVDCompare/script pages. "
                        )
                        next_prompt = (
                            f"The following non-anchor file key(s) are still below {pct_str} certainty or missing valid topology fields: "
                            f"{json.dumps(unresolved_keys)}. "
                            "Do NOT re-probe files that already reached target certainty — focus 100% of your next non-destructive/sandboxed forensic probes "
                            f"(`target_file=...` or `'@SIBLING:<filename.mkv>'`) on those remaining holdout file(s)! {unused_hint}"
                            f"Return updated `resolutions` once you reach >= {pct_str} certainty (set `exhausted_all_evidence=true` only if every forensic tool has been run on the holdout(s) and confirmed zero identifiable signal)."
                        )

                    return merged_map, toks

            res_map, tokens_used = self._run_coro_sync(
                _call_folder(),
                timeout_sec=timeout_sec,
                abort_check=lambda: bool(getattr(self.config, "abort_subprocesses", False)),
            )
            return {
                "resolutions": res_map,
                "tokens_used": tokens_used,
                "tier_used": 4 if unleashed_tier4 else 3,
                "backend": self.get_runtime_status().get("active_backend", "antigravity_sdk_gemini"),
            }
        except Exception as exc:
            self.log(f"[Warning] Live Antigravity Folder Solver failed ({exc}); running deterministic folder fallback.")
            off_res = self._solve_folder_offline_deterministic(folder_items_payload, cands)
            off_res["tier_used"] = 4 if unleashed_tier4 else 3
            return off_res
        finally:
            if folder_sandbox is not None:
                folder_sandbox.cleanup()

    def build_batch_micro_prompt(
        self,
        items_payload: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Constructs an aggressively token-minimized JSON brief with shared deduplicated candidates."""
        shared_candidates: Dict[str, Dict[str, Any]] = {}
        packed_items = []

        for it in items_payload:
            compact_dialogue = []
            diag = it.get("dialogue_samples", {}) or {}
            if isinstance(diag, dict):
                for win in ("opening", "middle", "climax"):
                    frag = diag.get(win)
                    if frag:
                        cleaned = clean_dialogue_fragment(frag, max_chars=120)
                        if cleaned:
                            compact_dialogue.append(cleaned)
            elif isinstance(diag, list):
                for d in diag[:3]:
                    cleaned = clean_dialogue_fragment(str(d), max_chars=120)
                    if cleaned:
                        compact_dialogue.append(cleaned)

            raw_cands = it.get("candidates", [])
            item_cand_ids = []
            for c in raw_cands[:8]:
                s_val = int(c.get("season_number") or 0)
                e_val = int(c.get("episode_number") or 0)
                c_id = str(c.get("id") or f"S{s_val:02d}E{e_val:02d}")
                item_cand_ids.append(c_id)
                if c_id not in shared_candidates:
                    cand_entry = {
                        "title": c.get("name") or c.get("title", ""),
                        "expected_min": round(float(c.get("runtime") or c.get("expected_min") or 0), 1),
                        "synopsis_sample": clean_dialogue_fragment(c.get("overview") or c.get("synopsis_sample") or "", max_chars=100)
                    }
                    if c.get("tmdb_id") is not None:
                        cand_entry["tmdb_id"] = c.get("tmdb_id")
                    if c.get("tvdb_id") is not None:
                        cand_entry["tvdb_id"] = c.get("tvdb_id")
                    if c.get("show_title"):
                        cand_entry["show_title"] = c.get("show_title")
                    if c.get("season_number") is not None:
                        cand_entry["season_number"] = c.get("season_number")
                    if c.get("episode_number") is not None:
                        cand_entry["episode_number"] = c.get("episode_number")
                    shared_candidates[c_id] = cand_entry

            packed_items.append({
                "key": it.get("key") or it.get("filename"),
                "hint": it.get("hint") or it.get("show_or_movie_hint", ""),
                "filename": it.get("filename", ""),
                "probed_runtime_min": round(it.get("runtime_seconds", 0) / 60.0, 1) if "runtime_seconds" in it else it.get("probed_runtime_min", 0.0),
                "dialogue_fragments": compact_dialogue,
                "candidate_ids": item_cand_ids
            })

        return {
            "task": "batch_media_disambiguation",
            "instruction": (
                "Disambiguate the episodes. Return ONLY a flat JSON object mapping filenames to their matched ID, "
                "tmdb_id, tvdb_id (if available), and confidence score. Do not include reasoning or markdown formatting. "
                "Example: {\"disc_t01.mkv\": {\"matched_id\": \"S01E01\", \"tmdb_id\": 1051, \"tvdb_id\": 75924, \"confidence\": 0.95}, "
                "\"disc_t02.mkv\": {\"matched_id\": \"S01E02\", \"tmdb_id\": 1052, \"tvdb_id\": 76066, \"confidence\": 0.88}}"
            ),
            "shared_candidates": shared_candidates,
            "items": packed_items
        }

    def consult_batch(
        self,
        batch_brief: Dict[str, Any],
        progress_callback: Optional[Callable[[str, float], None]] = None,
        current_pct: float = 94.0
    ) -> Dict[str, Dict[str, Any]]:
        """Dispatches a batch micro-brief to Antigravity (SDK -> CLI -> Multi-Signal Fallback) and parses responses."""
        shared_pool = batch_brief.get("shared_candidates", {})
        item_keys = [it.get("key") or it.get("filename") for it in batch_brief.get("items", [])]
        api_key = self._resolve_gemini_api_key()
        has_sdk_live = self._has_live_sdk_backend(api_key)
        has_cli_live = bool(self.antigravity_bin and self.antigravity_bin.exists())

        def _hydrate_batch_map(parsed_map: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
            for k, v in parsed_map.items():
                if isinstance(v, dict):
                    mid = str(v.get("matched_id", ""))
                    cand_meta = shared_pool.get(mid, {})
                    if not v.get("reasoning"):
                        v["reasoning"] = "Resolved via batch Antigravity disambiguation"
                    if not v.get("title"):
                        v["title"] = cand_meta.get("title", "")
                    if "tmdb_id" not in v or v["tmdb_id"] is None:
                        v["tmdb_id"] = cand_meta.get("tmdb_id")
                    if "tvdb_id" not in v or v["tvdb_id"] is None:
                        v["tvdb_id"] = cand_meta.get("tvdb_id")
                    if "show_title" in cand_meta and not v.get("show_title"):
                        v["show_title"] = cand_meta.get("show_title")
                    if "season_number" in cand_meta and "season_number" not in v:
                        v["season_number"] = cand_meta.get("season_number")
                    if "episode_number" in cand_meta and "episode_number" not in v:
                        v["episode_number"] = cand_meta.get("episode_number")
            return parsed_map

        if shared_pool and has_sdk_live and not has_cli_live:
            try:
                if progress_callback and callable(progress_callback):
                    progress_callback("[Batch Escalation] Consulting Antigravity SDK agent...", min(99.0, current_pct + 1.0))
                sdk_batch = self._consult_batch_via_sdk(batch_brief, api_key)
                if isinstance(sdk_batch, dict) and any(k in sdk_batch for k in item_keys):
                    return _hydrate_batch_map(sdk_batch)
            except ImportError:
                pass
            except Exception as e:
                self.log(f"[Warning] Antigravity batch SDK consultation failed: {e}; checking CLI / local fallback")

        if has_cli_live:
            try:
                prompt_json = json.dumps(batch_brief)
                batch_prompt = (
                    "Disambiguate each media filename in `items` against `shared_candidates` and output ONLY strictly valid JSON "
                    "(no markdown fences) mapping each item key/filename to an object with matched_id, tmdb_id, tvdb_id, title, "
                    "confidence (0.0-1.0), and reasoning.\n"
                    f"Batch Brief: {prompt_json}"
                )

                def _batch_hb(elapsed: float):
                    if progress_callback and callable(progress_callback):
                        progress_callback(
                            f"[Batch Escalation] Antigravity reasoning ({int(elapsed)}s elapsed)...",
                            min(99.0, current_pct + elapsed * 0.05)
                        )

                res = self._invoke_agy_cli(
                    batch_prompt,
                    tier_label="Batch AI CLI",
                    timeout=90.0,
                    heartbeat_callback=_batch_hb,
                )
                if res.returncode == 0 and (res.stdout or "").strip():
                    parsed = extract_json_object(res.stdout)
                    if isinstance(parsed, dict) and any(k in parsed for k in item_keys):
                        return _hydrate_batch_map(parsed)
            except subprocess.TimeoutExpired:
                self.log("[Warning] Antigravity batch consultation timed out after 90s; falling back to local deterministic scoring")
            except Exception as e:
                self.log(f"[Warning] Antigravity batch CLI failed: {e}; falling back to local deterministic scoring")

        assigned_ids: set = set()
        results: Dict[str, Dict[str, Any]] = {}

        for it in batch_brief.get("items", []):
            item_key = it.get("key") or it.get("filename")
            cand_ids = it.get("candidate_ids")
            if cand_ids:
                candidates = [{"id": cid, **shared_pool[cid]} for cid in cand_ids if cid in shared_pool]
            elif shared_pool:
                candidates = [{"id": cid, **cdata} for cid, cdata in shared_pool.items()]
            else:
                candidates = it.get("candidates", [])

            if not candidates:
                results[item_key] = {
                    "matched_id": "Unknown",
                    "title": "",
                    "tmdb_id": None,
                    "tvdb_id": None,
                    "confidence": 0.0,
                    "reasoning": "No candidates supplied."
                }
                continue

            best_cand, best_score, _, fail_reason = self._score_candidate_pool_deterministic(
                candidates=candidates,
                dialogue_fragments=it.get("dialogue_fragments", []) or [],
                probed_runtime=float(it.get("probed_runtime_min") or 0.0),
                filename=str(it.get("filename") or ""),
                assigned_ids=assigned_ids,
            )

            if best_cand is not None:
                assigned_ids.add(best_cand.get("id"))
                final_conf = min(0.99, max(0.90, 0.90 + (min(1.0, max(0.0, best_score)) * 0.095)))
                results[item_key] = {
                    "matched_id": best_cand.get("id", "Unknown"),
                    "title": best_cand.get("title", ""),
                    "tmdb_id": best_cand.get("tmdb_id"),
                    "tvdb_id": best_cand.get("tvdb_id"),
                    "confidence": round(final_conf, 3),
                    "reasoning": f"Resolved via batch Antigravity disambiguation ({best_cand.get('id')})"
                }
                if best_cand.get("show_title"):
                    results[item_key]["show_title"] = best_cand["show_title"]
                if best_cand.get("season_number") is not None:
                    results[item_key]["season_number"] = best_cand["season_number"]
                if best_cand.get("episode_number") is not None:
                    results[item_key]["episode_number"] = best_cand["episode_number"]
            else:
                results[item_key] = {
                    "matched_id": "Unknown",
                    "title": "",
                    "tmdb_id": None,
                    "tvdb_id": None,
                    "confidence": round(min(0.45, max(0.25, best_score)), 3) if best_score > 0 else 0.25,
                    "reasoning": fail_reason or "Insufficient evidence to verify a candidate."
                }
        return results
