# @module: redroom.core.config_paths
# @purpose: Runtime path defaults, filename sanitization, library normalization, and data containment guards.
# @depends-on: os, re, sys, tempfile, pathlib, typing, foundation_core.sandbox_seam, redroom.core.config_self_heal
# @exports: _default_data_home, sanitize_filename, validate_data_containment_paths
"""Path resolution, filename sanitization, and fail-closed data containment helpers."""

import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from foundation_core.sandbox_seam import (
    assert_sandbox_path_if_active,
    resolve_known_folders,
    resolve_sandbox_environment,
)
from redroom.core.config_self_heal import _is_test_runner_active


def _resolve_install_or_repo_root() -> Path:
    pkg_parent = Path(__file__).resolve().parents[2]
    if (
        pkg_parent.name.lower() == "app"
        and pkg_parent.parent != pkg_parent
        and (pkg_parent.parent / "Redroom.exe").exists()
    ):
        return pkg_parent.parent
    return pkg_parent


_DEFAULT_REPO_LOG_DIR = _resolve_install_or_repo_root() / "logs"
_UNITTEST_FALLBACK_LOG_DIR = Path(tempfile.gettempdir()) / "redroom_unittest_logs"
_HOST_GEMINI_KEYS = tuple(
    v for v in (os.environ.get("GEMINI_API_KEY", "").strip(), os.environ.get("GOOGLE_API_KEY", "").strip()) if v
)
_WINDOWS_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _resolve_env_data_dir() -> Path | None:
    raw = (os.environ.get("REDROOM_DATA_DIR") or os.environ.get("DATA_DIR") or os.environ.get("APP_HOME") or "").strip()
    return Path(raw) if raw else None


def _default_data_home(migrate_legacy: bool = False) -> Path:
    """Resolves the default Redroom data directory from env overrides, install layout, or user profile."""
    env_dir = _resolve_env_data_dir()
    if env_dir is not None:
        return env_dir
    inst_raw = (os.environ.get("REDROOM_INSTALL_ROOT") or "").strip()
    if inst_raw:
        return Path(inst_raw) / "data"
    pkg_parent = Path(__file__).resolve().parents[2]
    if pkg_parent.name.lower() == "app" and (pkg_parent.parent / "Redroom.exe").exists():
        return pkg_parent.parent / "data"
    use_legacy = migrate_legacy or (
        os.environ.get("REDROOM_MIGRATE_LEGACY", "").strip().lower() in ("1", "true", "yes", "on")
    )
    if use_legacy:
        legacy_home = Path.home() / ".mkv-episode-matcher"
        if legacy_home.exists():
            return legacy_home
    try:
        local_app = resolve_known_folders().get("LocalApplicationData")
    except Exception:
        local_app = None
    if local_app is None:
        raw_local = (os.environ.get("LOCALAPPDATA") or "").strip()
        local_app = Path(raw_local) if raw_local else (Path.home() / "AppData" / "Local")
    return local_app / "Redroom" / "data"


def _default_source_dir() -> Path:
    return _default_data_home() / "rips"


def _default_processed_dir() -> Path:
    return _default_data_home() / "processed"


def _default_staging_dir() -> Path:
    return _default_data_home() / "rips" / ".staging"


def _default_scratch_dir() -> Path:
    return _default_data_home() / "scratch"


def _default_cache_dir() -> Path:
    return _default_data_home() / "cache"


def _default_config_file() -> Path:
    raw_cfg = (os.environ.get("REDROOM_CONFIG_FILE") or os.environ.get("CONFIG_FILE") or "").strip()
    if raw_cfg:
        return Path(raw_cfg)
    return _default_data_home() / "config.json"


def _default_google_lens_path() -> str:
    appdata = (os.environ.get("APPDATA") or "").strip()
    base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
    return str(base / "Subtitle Edit" / "Google-Lens" / "chrome-lens-cli.exe")


_DEFAULT_SCRATCH_DIR = _default_scratch_dir()


def sanitize_filename(name: str | None) -> str:
    """Strips Windows-illegal path characters, collapses repeated whitespace, and trims trailing dots/spaces."""
    if not name:
        return ""
    cleaned = _WINDOWS_ILLEGAL_CHARS_RE.sub("", str(name))
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.lstrip().rstrip(" .")


def get_effective_media_libraries_for(processed_dir: Path | None, media_libraries: list[Path] | None) -> list[Path]:
    """Returns deduplicated master library roots, always prioritizing `processed_dir`."""
    out: list[Path] = []
    seen: set[str] = set()
    candidates: list[Path] = []
    if processed_dir is not None and str(processed_dir).strip():
        candidates.append(Path(processed_dir))
    for lib in media_libraries or []:
        if lib is not None and str(lib).strip():
            candidates.append(Path(lib))
    for path_item in candidates:
        norm = os.path.normcase(os.path.normpath(str(path_item)))
        if norm not in seen:
            seen.add(norm)
            out.append(path_item)
    return out


def normalize_media_libraries(libraries: list[Any] | None) -> list[Path]:
    """Normalizes and deduplicates raw library path inputs into `Path` objects."""
    cleaned: list[Path] = []
    seen: set[str] = set()
    for raw in libraries or []:
        raw_str = str(raw or "").strip().strip('"')
        if not raw_str:
            continue
        path_item = Path(raw_str)
        norm = os.path.normcase(os.path.normpath(str(path_item)))
        if norm not in seen:
            seen.add(norm)
            cleaned.append(path_item)
    return cleaned


def validate_data_containment_paths(config: Any, extra_allowed_roots: list[Path] | None = None) -> None:
    """Fail-closed guard: aborts if sandbox containment is violated or state escapes `data_dir`."""
    state_paths: list[tuple[str, Path | None]] = [
        ("cache_dir", config.cache_dir),
        ("log_dir", config.log_dir),
        ("config_file", config.config_file),
        ("tmdb_cache_path", config.tmdb_cache_path),
        ("jobs_db_path", config.jobs_db_path),
    ]
    media_paths: list[tuple[str, Path | None]] = [
        ("source_dir", config.source_dir),
        ("staging_dir", config.staging_dir),
        ("processed_dir", config.processed_dir),
        ("scratch_dir", config.scratch_dir),
        *((f"media_libraries[{idx}]", lib_p) for idx, lib_p in enumerate(config.media_libraries or [])),
    ]
    all_paths = state_paths + media_paths

    sandbox_res = resolve_sandbox_environment()
    if sandbox_res.is_sandbox_active:
        if config.data_dir is not None:
            assert_sandbox_path_if_active(config.data_dir, sandbox_res)
        for extra in extra_allowed_roots or []:
            if extra is not None:
                assert_sandbox_path_if_active(extra, sandbox_res)
        for _, p_val in all_paths:
            if p_val is not None:
                assert_sandbox_path_if_active(p_val, sandbox_res)

    if config.data_dir is None:
        return

    raw_roots = [Path(config.data_dir)]
    for extra in extra_allowed_roots or []:
        if extra is not None:
            raw_roots.append(Path(extra))
    allowed_norm: list[str] = []
    for root_item in raw_roots:
        rn = os.path.normcase(os.path.normpath(str(root_item.resolve())))
        if rn not in allowed_norm:
            allowed_norm.append(rn)

    strict_media = (not sandbox_res.is_sandbox_active) and (
        bool(getattr(config, "isolated_test", False)) or _is_test_runner_active()
    )
    paths_to_check = all_paths if strict_media else state_paths
    for field_name, p_val in paths_to_check:
        if p_val is None:
            continue
        target_norm = os.path.normcase(os.path.normpath(str(Path(p_val).resolve())))
        contained = any(target_norm == root_n or target_norm.startswith(root_n + os.sep) for root_n in allowed_norm)
        if not contained:
            raise RuntimeError(
                f"Fail-closed containment violation: {field_name}='{p_val}' "
                f"escapes allowed data root(s) {[str(r) for r in raw_roots]}"
            )


def init_config_data_dir_paths(config: Any) -> None:
    """Initializes relative default directories under `config.data_dir` when set."""
    if config.data_dir is None:
        return
    d = Path(config.data_dir)
    config.data_dir = d
    def_home = _default_data_home()
    if Path(config.source_dir) == _default_source_dir():
        config.source_dir = d / "rips"
    if Path(config.staging_dir) == _default_staging_dir():
        config.staging_dir = config.source_dir / ".staging"
    if Path(config.processed_dir) == _default_processed_dir():
        config.processed_dir = d / "processed"
    if Path(config.scratch_dir) == _default_scratch_dir():
        config.scratch_dir = d / "scratch"
    if Path(config.cache_dir) == _default_cache_dir():
        config.cache_dir = d / "cache"
    if Path(config.config_file) == _default_config_file():
        config.config_file = d / "config.json"
    if Path(config.tmdb_cache_path) == _default_cache_dir() / "tmdb_cache.json":
        config.tmdb_cache_path = Path(config.cache_dir) / "tmdb_cache.json"
    if Path(config.jobs_db_path) == def_home / "jobs.db":
        config.jobs_db_path = d / "jobs.db"


def init_config_log_dir(config: Any) -> None:
    """Resolves `config.log_dir` and `_log_dir_explicit` during RedroomConfig initialization."""
    if config.log_dir is not None:
        config.log_dir = Path(config.log_dir)
        config._log_dir_explicit = True
        return
    if config.data_dir is not None:
        config.log_dir = config.data_dir / "logs"
        config._log_dir_explicit = True
        return
    if "unittest" in sys.modules:
        config.log_dir = _UNITTEST_FALLBACK_LOG_DIR
        config._log_dir_explicit = False
        return
    env_log = (os.environ.get("REDROOM_LOG_DIR") or os.environ.get("LOG_DIR") or "").strip()
    env_data = _resolve_env_data_dir()
    if env_log:
        config.log_dir = Path(env_log)
        config._log_dir_explicit = True
    elif env_data is not None:
        config.log_dir = env_data / "logs"
        config._log_dir_explicit = True
    elif resolve_sandbox_environment().is_sandbox_active:
        config.log_dir = _default_data_home() / "logs"
        config._log_dir_explicit = False
    else:
        config.log_dir = _DEFAULT_REPO_LOG_DIR
        config._log_dir_explicit = False


def apply_data_dir_on(
    config: Any, data_dir: Path, update_config_file: bool = True, update_log_dir: bool = True
) -> None:
    """Roots all runtime state, working folders, cache, and config under an isolated `data_dir`."""
    d = Path(data_dir)
    config.data_dir = d
    config.source_dir = d / "rips"
    config.staging_dir = d / "rips" / ".staging"
    config.processed_dir = d / "processed"
    config.media_libraries = []
    config.scratch_dir = d / "scratch"
    config.cache_dir = d / "cache"
    config.tmdb_cache_path = d / "cache" / "tmdb_cache.json"
    config.jobs_db_path = d / "jobs.db"
    if update_config_file:
        config.config_file = d / "config.json"
    if update_log_dir:
        config.close_logger()
        config.log_dir = d / "logs"
        config._log_dir_explicit = True
