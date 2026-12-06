"""Unit tests for Redroom v0.3.0-alpha.1 schema splits (`settings.ai.json`), TV ordering, and core facades."""

import json
import tempfile
import unittest
from pathlib import Path

from redroom.core.config import (
    VALID_AI_PROVIDER_KINDS,
    VALID_TV_EPISODE_ORDERING_SOURCES,
    RedroomConfig,
)
from redroom.core.settings_v2 import AI_SETTINGS_FILE, TOOLS_SETTINGS_FILE, SettingsStoreV2


class TestV030Alpha1SchemaAndCore(unittest.TestCase):
    def test_01_four_domain_persistence_and_ai_domain_split(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v030_a1_") as td:
            data_dir = Path(td) / "data"
            cfg = RedroomConfig(
                source_dir=data_dir / "rips",
                staging_dir=data_dir / "rips" / ".staging",
                processed_dir=data_dir / "processed",
                scratch_dir=data_dir / "scratch",
                cache_dir=data_dir / "cache",
                log_dir=data_dir / "logs",
                config_file=data_dir / "config" / "settings.json",
                data_dir=data_dir,
            )
            cfg.set_ai_provider_kind("local_openai", persist=False)
            cfg.set_library_heal_autonomy_profile("propose", persist=False)
            cfg.enable_smart_gop_cut = True
            cfg.mini_media_cache_limit_gb = 4.5
            cfg.enable_mcp_server = False
            cfg.mcp_transport_mode = "stdio"
            cfg.save()

            ai_doc = json.loads((data_dir / "config" / AI_SETTINGS_FILE).read_text(encoding="utf-8"))
            self.assertEqual(ai_doc["domain"], "ai")
            self.assertEqual(ai_doc["aiProviderKind"], "local_openai")
            self.assertTrue(ai_doc["isSmartGopBoundaryCutEnabled"])
            self.assertEqual(ai_doc["libraryHealAutonomyProfile"], "propose")
            self.assertEqual(ai_doc["miniMediaCacheLimitGb"], 4.5)
            self.assertFalse(ai_doc["isMcpServerEnabled"])
            self.assertEqual(ai_doc["mcpTransportMode"], "stdio")

            reloaded = RedroomConfig.load(data_dir=data_dir, log_dir=data_dir / "logs")
            self.assertEqual(reloaded.ai_provider_kind, "local_openai")
            self.assertEqual(reloaded.library_heal_autonomy_profile, "propose")
            self.assertTrue(reloaded.enable_smart_gop_cut)
            self.assertEqual(reloaded.mini_media_cache_limit_gb, 4.5)
            self.assertFalse(reloaded.enable_mcp_server)
            self.assertEqual(reloaded.mcp_transport_mode, "stdio")
            cfg.close_logger()
            reloaded.close_logger()

    def test_02_v021_tools_upgrade_seeds_settings_ai_json(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v030_upgrade_") as td:
            data_dir = Path(td) / "data"
            cfg_dir = data_dir / "config"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (cfg_dir / "settings.json").write_text(
                json.dumps(
                    {
                        "$schema": "https://schemas.local/settings.v2.json",
                        "schemaVersion": 2,
                        "appId": "redroom",
                        "controlDeckPort": 5180,
                        "taskPriorityClass": "below_normal",
                        "autoDeferCpuThresholdPercent": 55.0,
                        "sourceDir": str(data_dir / "rips"),
                        "stagingDir": str(data_dir / "rips" / ".staging"),
                        "libraryDir": str(data_dir / "processed"),
                        "scratchDir": str(data_dir / "scratch"),
                        "cacheDir": str(data_dir / "cache"),
                        "logDir": str(data_dir / "logs"),
                    }
                ),
                encoding="utf-8",
            )
            (cfg_dir / "settings.pipeline.json").write_text(
                json.dumps(
                    {
                        "$schema": "https://schemas.local/settings.v2.json",
                        "schemaVersion": 2,
                        "appId": "redroom",
                        "domain": "pipeline",
                        "tvEpisodeOrderingSource": "tvdb_aired",
                    }
                ),
                encoding="utf-8",
            )
            (cfg_dir / TOOLS_SETTINGS_FILE).write_text(
                json.dumps(
                    {
                        "$schema": "https://schemas.local/settings.v2.json",
                        "schemaVersion": 2,
                        "appId": "redroom",
                        "domain": "tools",
                        "aiEscalationMode": "tier4",
                        "isTier4AutoEnabled": True,
                        "aiLocalModelName": "qwen2.5:14b",
                        "forensicToolPaths": {},
                    }
                ),
                encoding="utf-8",
            )
            bundle = SettingsStoreV2(data_dir).load_or_self_heal()
            self.assertTrue((cfg_dir / AI_SETTINGS_FILE).exists())
            self.assertEqual(bundle.merged["aiEscalationMode"], "tier4")
            self.assertTrue(bundle.merged["isTier4AutoEnabled"])
            self.assertEqual(bundle.merged["aiLocalModelName"], "qwen2.5:14b")
            self.assertEqual(bundle.merged["taskPriorityClass"], "below_normal")
            self.assertEqual(bundle.merged["autoDeferCpuThresholdPercent"], 55.0)
            self.assertNotIn("aiEscalationMode", bundle.extra)

    def test_03_tv_ordering_precedence_and_zero_media_sidecars(self) -> None:
        self.assertIn("tmdb_aired", VALID_TV_EPISODE_ORDERING_SOURCES)
        self.assertIn("tmdb_episode_groups", VALID_TV_EPISODE_ORDERING_SOURCES)
        self.assertIn("local_openai", VALID_AI_PROVIDER_KINDS)
        with tempfile.TemporaryDirectory(prefix="rr_v030_ord_") as td:
            root = Path(td)
            data_dir = root / "data"
            media_lib = data_dir / "processed" / "TV Shows"
            show_dir = media_lib / "Futurama (1999)"
            show_dir.mkdir(parents=True, exist_ok=True)
            cfg = RedroomConfig(
                source_dir=data_dir / "rips",
                staging_dir=data_dir / "rips" / ".staging",
                processed_dir=media_lib.parent,
                scratch_dir=data_dir / "scratch",
                cache_dir=data_dir / "cache",
                log_dir=data_dir / "logs",
                config_file=data_dir / "config" / "settings.json",
                data_dir=data_dir,
            )
            cfg.set_tv_episode_ordering_source("tmdb_aired", persist=False)
            cfg.set_library_ordering_override(media_lib, "tvdb_aired", persist=False)
            cfg.set_show_ordering_override("Futurama (1999)", "tmdb_episode_groups", persist=False)
            cfg.save()

            self.assertEqual(cfg.resolve_tv_ordering_source(), "tmdb_aired")
            self.assertEqual(cfg.resolve_tv_ordering_source(library_root=show_dir), "tvdb_aired")
            self.assertEqual(
                cfg.resolve_tv_ordering_source(show_key="Futurama (1999)", library_root=show_dir),
                "tmdb_episode_groups",
            )
            self.assertEqual(list(show_dir.iterdir()), [])
            cfg.close_logger()


if __name__ == "__main__":
    unittest.main()
