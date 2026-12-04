# @module: redroom.core.config_env
# @purpose: Config loading, dotenv parsing, v1/v2/DPAPI hydration, secret status, and runtime env sync.
# @depends-on: contextlib, dataclasses, json, os, sys, pathlib, typing, foundation_core.sandbox_seam
# @exports: parse_dotenv_file, get_secret_status_for, load_redroom_config, configure_runtime_environment_for
"""Config loading, dotenv/env override resolution, and runtime environment sync."""

import contextlib
import dataclasses
import json
import os
import sys
from pathlib import Path
from typing import Any

from foundation_core.sandbox_seam import assert_sandbox_path_if_active, resolve_sandbox_environment
from redroom.core.config_paths import (
    _DEFAULT_REPO_LOG_DIR,
    _HOST_GEMINI_KEYS,
    _default_cache_dir,
    _default_data_home,
    _default_scratch_dir,
    _resolve_env_data_dir,
    _resolve_install_or_repo_root,
)
from redroom.core.config_self_heal import heal_polluted_temp_paths_if_needed, save_config_json
from redroom.core.config_tools import resolve_default_executables
from redroom.core.secrets_dpapi import DpapiSecretsStore, extract_secrets_from_mapping, mask_secret_hint
from redroom.core.settings_v2 import SettingsStoreV2, apply_v2_to_config, migrate_v1_payload_to_v2


def parse_dotenv_file(dotenv_path: Path) -> dict[str, str]:
    """Parses simple KEY=VALUE lines from an optional `.env` file without mutating `os.environ`."""
    out: dict[str, str] = {}
    if not dotenv_path or not dotenv_path.exists() or not dotenv_path.is_file():
        return out
    with contextlib.suppress(OSError):
        for raw_line in dotenv_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.lower().startswith("export "):
                line = line[7:].strip()
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
                v = v[1:-1].strip()
            if k:
                out[k] = v
    return out


def get_secret_status_for(config: Any) -> dict[str, Any]:
    """Returns non-sensitive DPAPI/env secret presence flags and masked hints."""
    store_dir = (
        Path(config.data_dir)
        if config.data_dir is not None
        else (
            config.config_file.parent.parent
            if config.config_file.parent.name.lower() == "config"
            else config.config_file.parent
        )
    )
    try:
        dpapi_status = DpapiSecretsStore(store_dir).get_secret_status()
    except Exception:
        dpapi_status = {}
    tmdb = str(config.tmdb_api_key or "").strip()
    opensub = str(config.open_subtitles_api_key or "").strip()
    gemini = str(config.gemini_api_key or "").strip()
    pin_h = str(config.admin_pin_hash or "").strip()
    tok = str(config.api_token or "").strip()
    hints = dpapi_status.get("maskedKeyHint") or {}
    return {
        "hasTmdbApiKey": bool(tmdb or dpapi_status.get("hasTmdbApiKey")),
        "hasOpenSubtitlesApiKey": bool(opensub or dpapi_status.get("hasOpenSubtitlesApiKey")),
        "hasGeminiApiKey": bool(gemini or dpapi_status.get("hasGeminiApiKey")),
        "hasAdminPin": bool(pin_h or dpapi_status.get("hasAdminPin")),
        "hasApiToken": bool(tok or dpapi_status.get("hasApiToken")),
        "maskedKeyHint": {
            "tmdbApiKey": mask_secret_hint(tmdb) or hints.get("tmdbApiKey", ""),
            "openSubtitlesApiKey": mask_secret_hint(opensub) or hints.get("openSubtitlesApiKey", ""),
            "geminiApiKey": mask_secret_hint(gemini) or hints.get("geminiApiKey", ""),
            "adminPinHash": "••••" if (pin_h or dpapi_status.get("hasAdminPin")) else "",
            "apiToken": "••••" if (tok or dpapi_status.get("hasApiToken")) else "",
        },
        "lastWarning": dpapi_status.get("lastWarning"),
        "quarantinedSecretsPath": dpapi_status.get("quarantinedSecretsPath"),
    }


def _resolve_v1_source(
    json_path: Path, v2_settings_path: Path, store_dir: Path, custom_path: Path | None, migrate_legacy: bool
) -> Path | None:
    use_legacy_opt_in = migrate_legacy or (
        os.environ.get("REDROOM_MIGRATE_LEGACY", "").strip().lower() in ("1", "true", "yes", "on")
    )
    if (
        json_path.exists()
        and json_path.name.lower() == "config.json"
        and (custom_path is not None or not v2_settings_path.exists())
    ):
        return json_path
    if not v2_settings_path.exists() and (store_dir / "settings.json").exists():
        return store_dir / "settings.json"
    if not v2_settings_path.exists() and use_legacy_opt_in:
        legacy_cfg = Path.home() / ".mkv-episode-matcher" / "config.json"
        if legacy_cfg.exists():
            return legacy_cfg
    return None


def _hydrate_from_store(
    config: Any,
    store_dir: Path,
    json_path: Path,
    v2_settings_path: Path,
    dpapi_store: DpapiSecretsStore,
    custom_path: Path | None,
    migrate_legacy: bool,
) -> tuple[dict[str, Any] | None, Path | None]:
    v1_data: dict[str, Any] | None = None
    v1_source = _resolve_v1_source(json_path, v2_settings_path, store_dir, custom_path, migrate_legacy)
    if v1_source is not None and v1_source.exists():
        try:
            loaded_raw = json.loads(v1_source.read_text(encoding="utf-8-sig"))
            if isinstance(loaded_raw, dict):
                v1_data = loaded_raw
                v2_mem = migrate_v1_payload_to_v2(loaded_raw, data_dir=store_dir, secrets_store=None)
                apply_v2_to_config(config, v2_mem)
                sec_mem = extract_secrets_from_mapping(loaded_raw)
                config.tmdb_api_key = sec_mem.get("tmdbApiKey", config.tmdb_api_key)
                config.open_subtitles_api_key = sec_mem.get("openSubtitlesApiKey", config.open_subtitles_api_key)
                config.gemini_api_key = sec_mem.get("geminiApiKey", config.gemini_api_key)
                config.admin_pin_hash = sec_mem.get("adminPinHash", config.admin_pin_hash)
                config.api_token = sec_mem.get("apiToken", config.api_token)
        except Exception as exc:
            print(f"[Warning] Could not parse config file {v1_source}: {exc}")
    elif v2_settings_path.exists() or json_path.name.lower() == "settings.json":
        try:
            bundle = SettingsStoreV2(store_dir, secrets_store=dpapi_store).load_or_self_heal(
                legacy_config_path=(store_dir / "config.json") if (store_dir / "config.json").exists() else None
            )
            apply_v2_to_config(config, bundle.merged)
        except Exception as exc:
            print(f"[Warning] Could not load v2 settings in {store_dir}: {exc}")

    if dpapi_store.secrets_file_path.exists():
        dpapi_secrets = dpapi_store.load_all()
        for dpapi_k, attr_n in (
            ("tmdbApiKey", "tmdb_api_key"),
            ("openSubtitlesApiKey", "open_subtitles_api_key"),
            ("geminiApiKey", "gemini_api_key"),
            ("adminPinHash", "admin_pin_hash"),
            ("apiToken", "api_token"),
        ):
            if dpapi_secrets.get(dpapi_k) and not getattr(config, attr_n):
                setattr(config, attr_n, dpapi_secrets[dpapi_k])
    return (v1_data, v1_source)


def _apply_dotenv_and_env(config: Any, json_path: Path, eff_data_dir: Path | None, eff_log_dir: Path | None) -> None:
    dotenv_candidates = [json_path.parent / ".env"]
    is_iso_test = bool(config.isolated_test or "unittest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"))
    if eff_data_dir is None and not is_iso_test:
        inst_root = _resolve_install_or_repo_root()
        dotenv_candidates.extend([inst_root / ".env", inst_root / "data" / ".env"])
        pkg_root = Path(__file__).resolve().parents[2]
        if pkg_root != inst_root:
            dotenv_candidates.append(pkg_root / ".env")
    for dotenv_candidate in dotenv_candidates:
        dotenv_vals = parse_dotenv_file(dotenv_candidate)
        if not dotenv_vals:
            continue
        if not config.tmdb_api_key and dotenv_vals.get("TMDB_API_KEY"):
            config.tmdb_api_key = dotenv_vals["TMDB_API_KEY"].strip()
        if not config.gemini_api_key:
            dotenv_key = (dotenv_vals.get("GEMINI_API_KEY") or dotenv_vals.get("GOOGLE_API_KEY") or "").strip()
            if dotenv_key:
                config.gemini_api_key = dotenv_key
        if not config.ai_local_openai_url and dotenv_vals.get("REDROOM_LOCAL_OPENAI_URL"):
            config.ai_local_openai_url = dotenv_vals["REDROOM_LOCAL_OPENAI_URL"].strip()
        if not config.ai_local_model_name and dotenv_vals.get("REDROOM_LOCAL_MODEL"):
            config.ai_local_model_name = dotenv_vals["REDROOM_LOCAL_MODEL"].strip()

    env_tmdb_key = os.environ.get("TMDB_API_KEY", "").strip()
    if env_tmdb_key:
        config.tmdb_api_key = env_tmdb_key
    env_gemini_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if env_gemini_key and (not is_iso_test or env_gemini_key not in _HOST_GEMINI_KEYS):
        config.gemini_api_key = env_gemini_key
    for env_key, attr_name in (
        ("ANTIGRAVITY_CLI_PATH", "antigravity_cli_path"),
        ("REDROOM_LOCAL_OPENAI_URL", "ai_local_openai_url"),
        ("REDROOM_LOCAL_MODEL", "ai_local_model_name"),
    ):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            setattr(config, attr_name, env_val)
    if eff_log_dir is not None:
        config.log_dir = eff_log_dir
        config._log_dir_explicit = True
    env_t4 = os.environ.get("REDROOM_TIER4_AUTO", "").strip().lower()
    if env_t4 in ("1", "true", "yes", "on"):
        config.enable_tier4_auto = True
    elif env_t4 in ("0", "false", "no", "off"):
        config.enable_tier4_auto = False


def load_redroom_config(
    config_cls: type[Any],
    custom_path: Path | None = None,
    data_dir: Path | None = None,
    log_dir: Path | None = None,
    isolated_test: bool | None = None,
    tray_only: bool | None = None,
    migrate_legacy: bool = False,
) -> Any:
    """Instantiates and hydrates a `RedroomConfig` from disk stores, `.env`, and environment overrides."""
    config = config_cls()
    eff_data_dir = Path(data_dir) if data_dir is not None else _resolve_env_data_dir()
    env_cfg = (os.environ.get("REDROOM_CONFIG_FILE") or os.environ.get("CONFIG_FILE") or "").strip()
    env_log_raw = (os.environ.get("REDROOM_LOG_DIR") or os.environ.get("LOG_DIR") or "").strip()
    eff_log_dir = Path(log_dir) if log_dir is not None else (Path(env_log_raw) if env_log_raw else None)

    sandbox_res = resolve_sandbox_environment()
    if sandbox_res.is_sandbox_active:
        for check_p in (eff_data_dir, custom_path, Path(env_cfg) if env_cfg else None, eff_log_dir):
            if check_p is not None:
                assert_sandbox_path_if_active(check_p, sandbox_res)

    env_tm = (os.environ.get("APP_ISOLATED_TEST") or "").strip().lower() in ("1", "true", "yes", "on")
    env_hl = (os.environ.get("REDROOM_TRAY_ONLY") or "").strip().lower() in ("1", "true", "yes", "on")
    config.isolated_test = bool(isolated_test) if isolated_test is not None else env_tm
    config.tray_only = bool(tray_only) if tray_only is not None else env_hl

    if eff_data_dir is not None:
        config.apply_data_dir(
            eff_data_dir,
            update_config_file=(custom_path is None and not env_cfg),
            update_log_dir=(eff_log_dir is None),
        )
    if custom_path is not None:
        config.config_file = Path(custom_path)
    elif env_cfg:
        config.config_file = Path(env_cfg)

    json_path = Path(custom_path or config.config_file)
    if eff_data_dir is not None:
        store_dir = Path(eff_data_dir)
    elif custom_path is not None or env_cfg:
        store_dir = json_path.parent.parent if json_path.parent.name.lower() == "config" else json_path.parent
    else:
        store_dir = _default_data_home(migrate_legacy=migrate_legacy)

    v2_settings_path = store_dir / "config" / "settings.json"
    dpapi_store = DpapiSecretsStore(store_dir)
    v1_data, v1_source = _hydrate_from_store(
        config, store_dir, json_path, v2_settings_path, dpapi_store, custom_path, migrate_legacy
    )
    _apply_dotenv_and_env(config, json_path, eff_data_dir, eff_log_dir)

    resolve_default_executables(config)
    config.refresh_forensic_tool_paths()
    heal_polluted_temp_paths_if_needed(
        config=config,
        json_path=json_path,
        eff_data_dir=eff_data_dir,
        default_scratch_fn=_default_scratch_dir,
        default_cache_fn=_default_cache_dir,
        default_log_dir=_DEFAULT_REPO_LOG_DIR,
    )

    if eff_data_dir is not None or sandbox_res.is_sandbox_active:
        extra_roots: list[Path] = []
        if eff_log_dir is not None:
            extra_roots.append(eff_log_dir)
        if custom_path is not None or env_cfg:
            extra_roots.append(json_path.parent)
        config.validate_data_containment(extra_allowed_roots=extra_roots)

    if v1_data is not None and v1_source is not None and not v2_settings_path.exists():
        with contextlib.suppress(Exception):
            SettingsStoreV2(store_dir, secrets_store=dpapi_store).migrate_from_v1_config(v1_source)

    for req_dir in (config.scratch_dir, config.cache_dir, config.log_dir):
        if req_dir is None:
            continue
        try:
            req_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(f"[Warning] Could not initialize directory {req_dir}: {exc}")
    if dpapi_store.last_warning:
        config.log_to_file(f"[Secrets Warning] {dpapi_store.last_warning}", level="WARNING")
    return config


def configure_runtime_environment_for(
    config_obj: Any,
    config_cls: type[Any],
    data_dir: Path | None = None,
    config_file: Path | None = None,
    log_dir: Path | None = None,
    isolated_test: bool | None = None,
    tray_only: bool | None = None,
    migrate_legacy: bool | None = None,
) -> Any:
    """Applies CLI runtime overrides to environment variables and refreshes the shared CONFIG instance."""
    if data_dir is not None:
        d_str = str(Path(data_dir).resolve())
        os.environ["REDROOM_DATA_DIR"] = d_str
        os.environ["DATA_DIR"] = d_str
    if config_file is not None:
        c_str = str(Path(config_file).resolve())
        os.environ["REDROOM_CONFIG_FILE"] = c_str
        os.environ["CONFIG_FILE"] = c_str
    if log_dir is not None:
        l_str = str(Path(log_dir).resolve())
        os.environ["REDROOM_LOG_DIR"] = l_str
        os.environ["LOG_DIR"] = l_str
    if isolated_test is not None:
        os.environ["APP_ISOLATED_TEST"] = "1" if isolated_test else "0"
    if tray_only is not None:
        os.environ["REDROOM_TRAY_ONLY"] = "1" if tray_only else "0"
    if migrate_legacy is not None:
        os.environ["REDROOM_MIGRATE_LEGACY"] = "1" if migrate_legacy else "0"

    fresh = config_cls.load(
        custom_path=Path(config_file) if config_file is not None else None,
        data_dir=Path(data_dir) if data_dir is not None else None,
        log_dir=Path(log_dir) if log_dir is not None else None,
        isolated_test=isolated_test,
        tray_only=tray_only,
        migrate_legacy=bool(migrate_legacy) if migrate_legacy is not None else False,
    )
    with contextlib.suppress(Exception):
        config_obj.close_logger()
    sync_names = [f.name for f in dataclasses.fields(config_cls) if f.init and f.name != "suite_roles"] + [
        "_extra",
        "_log_dir_explicit",
    ]
    for attr_name in sync_names:
        setattr(config_obj, attr_name, getattr(fresh, attr_name))
    return fresh


__all__ = [
    "configure_runtime_environment_for",
    "get_secret_status_for",
    "load_redroom_config",
    "parse_dotenv_file",
    "save_config_json",
]
