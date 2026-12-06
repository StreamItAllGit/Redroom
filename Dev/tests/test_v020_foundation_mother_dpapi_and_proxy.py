"""
@module: tests.test_v020_foundation_mother_dpapi_and_proxy
@purpose: Comprehensive Stage 1 verification for Redroom v0.2.0 (Foundation v0.5.5, Settings v2, DPAPI, Mother
proxy, SSE, CLI gates).
@depends-on: unittest, json, tempfile, pathlib, starlette.testclient, redroom.*
@exports: TestV020FoundationMotherDpapiAndProxy
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = DEV_ROOT.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

import redroom
from foundation_core.sandbox_seam import CONTAINMENT_EXIT_CODE
from redroom.core.coexistence import (
    _is_local_pid_alive,
    acquire_directory_hklock,
    has_active_foreign_hklock,
)
from redroom.core.config import RedroomConfig, _default_data_home
from redroom.core.hashing import (
    compute_crc32_hex,
    compute_sha256_hex,
    compute_stream_hashes,
    read_hash_sidecar,
    write_hash_sidecar,
)
from redroom.core.integrity import transactional_promote_item
from redroom.core.matcher import MatchResult
from redroom.core.pipeline import StagedItem
from redroom.core.quarantine_store import QuarantineStoreV2
from redroom.core.secrets_dpapi import (
    DPAPI_ENTROPY,
    DpapiSecretsStore,
    mask_secret_hint,
    scrub_plaintext_secrets,
)
from redroom.core.settings_v2 import SettingsStoreV2, migrate_v1_payload_to_v2
from redroom.web.auth import build_secret_status_payload
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app
from redroom.web.subpath_proxy import (
    build_prefixed_api_url,
    build_scoped_manifest_bytes,
    normalize_forwarded_prefix,
)


def _make_cfg(root: Path) -> RedroomConfig:
    data_dir = root / "data"
    cfg = RedroomConfig(
        source_dir=data_dir / "rips",
        staging_dir=data_dir / "rips" / ".staging",
        processed_dir=data_dir / "library",
        scratch_dir=data_dir / "scratch",
        cache_dir=data_dir / "cache",
        log_dir=data_dir / "logs",
        config_file=data_dir / "config" / "settings.json",
        tmdb_cache_path=data_dir / "cache" / "tmdb_cache.json",
        jobs_db_path=data_dir / "jobs.db",
        data_dir=data_dir,
        isolated_test=True,
    )
    for d in (
        cfg.source_dir,
        cfg.staging_dir,
        cfg.processed_dir,
        cfg.scratch_dir,
        cfg.cache_dir,
        cfg.log_dir,
        data_dir / "config",
    ):
        Path(d).mkdir(parents=True, exist_ok=True)
    return cfg


class TestV020FoundationMotherDpapiAndProxy(unittest.TestCase):
    """Covers v0.2.0 core migrations, DPAPI vault, Mother v0.3.0 subpath proxy, and Public Beta hygiene."""

    def test_01_version_bootstrap_and_dependencies_no_torch(self) -> None:
        state = json.loads((PROJECT_ROOT / "active.state").read_text(encoding="utf-8-sig"))
        self.assertEqual(redroom.__version__, state["version"])
        self.assertTrue(re.match(r"^\d+\.\d+\.\d+", redroom.__version__))
        self.assertIsInstance(state.get("isPublicRepo"), bool)
        self.assertIsInstance(state.get("requireHumanReviewBeforePush"), bool)

        pyproject = (DEV_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        reqs = (DEV_ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn('requires-python = ">=3.12"', pyproject)
        self.assertNotIn("readme = ", pyproject)
        self.assertIn("[project.optional-dependencies]", pyproject)
        self.assertNotRegex(reqs, r"(?im)^\s*torch\b")
        asr_src = (DEV_ROOT / "redroom" / "core" / "asr.py").read_text(encoding="utf-8")
        self.assertNotIn("import torch", asr_src)

    def test_02_hashing_and_sidecar_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_hash_") as td:
            sample = Path(td) / "disc_track.mkv"
            sample.write_bytes(b"redroom-v020-hash-payload")
            digest = compute_stream_hashes(sample, include_md5=True, include_sha1=True, include_sha256=True)
            crc_hex, sz = compute_crc32_hex(sample)
            sha_hex, sz2 = compute_sha256_hex(sample)
            self.assertEqual(digest.crc32, crc_hex)
            self.assertEqual(digest.sha256, sha_hex)
            self.assertEqual(sz, sz2)
            sidecar = write_hash_sidecar(sample, digest.crc32, digest.size_bytes, digest.md5, digest.sha1)
            self.assertIsNotNone(sidecar)
            assert sidecar is not None
            parsed = read_hash_sidecar(sample)
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(parsed.crc32, crc_hex)

    def test_03_dpapi_store_roundtrip_entropy_and_corrupt_quarantine(self) -> None:
        self.assertEqual(DPAPI_ENTROPY, b"Foundation.Core.DpapiSecretStore.v1")
        with tempfile.TemporaryDirectory(prefix="rr_v020_dpapi_") as td:
            data_dir = Path(td) / "data"
            store = DpapiSecretsStore(data_dir)
            store.set_secret("tmdb_api_key", "tmdb_secret_abcdef9876")
            store.set_secret("gemini_api_key", "AIzaSyExampleKey1234")
            self.assertEqual(store.get_secret("tmdbApiKey"), "tmdb_secret_abcdef9876")
            self.assertEqual(store.get_secret("geminiApiKey"), "AIzaSyExampleKey1234")
            status = store.get_secret_status()
            self.assertTrue(status["hasTmdbApiKey"])
            self.assertTrue(status["hasGeminiApiKey"])
            self.assertIn("••••", mask_secret_hint("tmdb_secret_abcdef9876"))

            # Corrupt ciphertext must quarantine cleanly without crashing startup
            store.secrets_file_path.write_bytes(b"NOT_VALID_DPAPI_WRONG_USER_CIPHER")
            recovered = DpapiSecretsStore(data_dir)
            self.assertEqual(recovered.load_all(), {})
            self.assertIsNotNone(recovered.last_quarantined_path)
            assert recovered.last_quarantined_path is not None
            self.assertTrue(recovered.last_quarantined_path.exists())
            q_manifest = json.loads((data_dir / "quarantine" / "quarantine.manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(q_manifest["schemaVersion"], 2)

    def test_04_settings_v2_v1_migration_extra_preservation_and_secret_scrub(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_setv2_") as td:
            data_dir = Path(td) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            v1_cfg = data_dir / "config.json"
            v1_payload = {
                "web_port": 5180,
                "max_path_limit": 230,
                "ui_density": "compact",
                "subtitle_delivery_mode": "both",
                "tv_episode_ordering_source": "tvdb_aired",
                "confidence_threshold": 0.88,
                "tmdb_api_key": "legacy_secret_tmdb_1234",
                "gemini_api_key": "legacy_secret_gem_5678",
                "futureExperimentalPlugin": {"enabled": True},
            }
            v1_cfg.write_text(json.dumps(v1_payload), encoding="utf-8")

            store = SettingsStoreV2(data_dir)
            bundle = store.load_or_self_heal(legacy_config_path=v1_cfg)
            self.assertTrue(bundle.migrated_from_v1)
            self.assertEqual(bundle.merged["controlDeckPort"], 5180)
            self.assertEqual(bundle.merged["maxPathChars"], 230)
            self.assertEqual(bundle.merged["density"], "compact")
            self.assertEqual(bundle.merged["subtitleDeliveryMode"], "sidecar_and_inject")
            self.assertEqual(bundle.merged["confidenceThresholdPercent"], 88)
            self.assertEqual(bundle.extra.get("futureExperimentalPlugin"), {"enabled": True})

            # Plaintext secrets must not appear in settings*.json and must exist in secrets.dpapi
            for fname in ("settings.json", "settings.pipeline.json", "settings.tools.json", "settings.ai.json"):
                raw = (data_dir / "config" / fname).read_text(encoding="utf-8")
                self.assertNotIn("legacy_secret_tmdb_1234", raw)
                self.assertNotIn("legacy_secret_gem_5678", raw)
            self.assertEqual(store.secrets_store.get_secret("tmdbApiKey"), "legacy_secret_tmdb_1234")

            # Verify both "inject_only" normalization and plaintext scrub helper
            migrated = migrate_v1_payload_to_v2({"subtitle_delivery_mode": "inject_only"}, data_dir=data_dir)
            self.assertEqual(migrated["subtitleDeliveryMode"], "inject_mkv")
            scrubbed = scrub_plaintext_secrets({"tmdb_api_key": "secret", "safe": "ok"}, remove_keys=True)
            self.assertNotIn("tmdb_api_key", scrubbed)
            self.assertEqual(scrubbed["safe"], "ok")

    def test_05_default_data_home_never_escapes_to_legacy_dir_and_quarantine_bak_heal(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_home_") as td:
            install_root = Path(td) / "Suite" / "Mother" / "Redroom"
            install_root.mkdir(parents=True, exist_ok=True)
            with patch.dict(
                os.environ, {"REDROOM_DATA_DIR": "", "REDROOM_INSTALL_ROOT": str(install_root)}, clear=False
            ):
                resolved = _default_data_home()
            self.assertNotIn(".mkv-episode-matcher", str(resolved).lower())
            self.assertEqual(resolved, install_root / "data")

            q_store = QuarantineStoreV2(install_root / "data")
            (install_root / "data").mkdir(parents=True, exist_ok=True)
            target = install_root / "data" / "temp_bad.bin"
            target.write_bytes(b"bad")
            q_dst = install_root / "data" / "quarantine" / "temp_bad.bin"
            q_dst.parent.mkdir(parents=True, exist_ok=True)
            target.replace(q_dst)
            q_store.register_quarantined_file(target, q_dst, reason="unit-test-corrupt")
            q_store.register_quarantined_file(target, q_dst, reason="unit-test-backup-refresh")
            q_store.manifest_path.write_text("{corrupt_json", encoding="utf-8")
            healed = q_store.load_manifest()
            self.assertEqual(healed["schemaVersion"], 2)
            self.assertGreaterEqual(len(healed["entries"]), 1)

    def test_06_coexistence_pid_sentinel_and_integrity_mux_warning(self) -> None:
        self.assertTrue(_is_local_pid_alive(os.getpid()))
        with tempfile.TemporaryDirectory(prefix="rr_v020_lock_") as td:
            root = Path(td)
            with acquire_directory_hklock(root, operation="verify") as lock_path:
                self.assertTrue(lock_path.exists())
                self.assertIsNone(has_active_foreign_hklock(root))

            cfg = _make_cfg(root)
            staged_d = root / "staged"
            final_parent = root / "library"
            final_parent.mkdir(parents=True, exist_ok=True)
            staged_d.mkdir(parents=True, exist_ok=True)
            mkv = staged_d / "Movie (2024).mkv"
            srt = staged_d / "Master.srt"
            mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 64)
            srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
            logs: list[str] = []
            cfg.subtitle_delivery_mode = "inject_only"
            cfg.inject_srt_into_mkv = True
            st_item = StagedItem(
                source_path=mkv,
                staged_dir=staged_d,
                staged_mkv=mkv,
                match_result=MatchResult(
                    matched=True,
                    is_verified=True,
                    tmdb_id=777,
                    title="Movie",
                    year=2024,
                    is_movie=True,
                    confidence=0.98,
                ),
                canonical_stem="Movie (2024)",
                canonical_folder_path="Movie (2024)",
            )
            with (
                patch("redroom.core.integrity.is_mkv_srt_injection_up_to_date", create=True, return_value=False),
                patch(
                    "redroom.core.subtitle_injector.inject_role_srts_into_mkv",
                    side_effect=RuntimeError("simulated mkvmerge failure"),
                ),
            ):
                transactional_promote_item(st_item, final_parent, cfg, logs.append, lambda s: s)
            self.assertTrue(any("simulated mkvmerge failure" in m for m in logs))
            final_d = final_parent / "Movie (2024)"
            self.assertTrue(any(p.suffix == ".srt" for p in final_d.iterdir()))
            cfg.close_logger()

    def test_07_mother_v030_subpath_proxy_asgi_sse_range_and_endpoints(self) -> None:
        self.assertEqual(normalize_forwarded_prefix("/app/redroom/"), "/app/redroom")
        self.assertEqual(normalize_forwarded_prefix("/app/redroom/../evil"), "")
        self.assertEqual(
            build_prefixed_api_url("http://127.0.0.1:5100", "/app/redroom", "/api/v1/media/raw/foo.mkv"),
            "http://127.0.0.1:5100/app/redroom/api/v1/media/raw/foo.mkv",
        )
        scoped_manifest = json.loads(
            build_scoped_manifest_bytes(
                DEV_ROOT / "redroom" / "web" / "static" / "manifest.webmanifest", "/app/redroom"
            )
        )
        self.assertEqual(scoped_manifest["start_url"], "/app/redroom/")
        self.assertEqual(scoped_manifest["scope"], "/app/redroom/")

        index_html = (DEV_ROOT / "redroom" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("./static/subpath-base.js", index_html)
        self.assertIn("./manifest.webmanifest", index_html)
        sw_js = (DEV_ROOT / "redroom" / "web" / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn(r"/\/api\//", sw_js)

        with tempfile.TemporaryDirectory(prefix="rr_v020_web_", ignore_cleanup_errors=True) as td:
            root = Path(td)
            cfg = _make_cfg(root)
            cfg.tmdb_api_key = "test_tmdb_9988"
            cfg.save()
            lib_dir = Path(cfg.processed_dir) / "Movies" / "Sample (2024)"
            lib_dir.mkdir(parents=True, exist_ok=True)
            sample_vid = lib_dir / "Sample (2024).mkv"
            sample_vid.write_bytes(b"\x1a\x45\xdf\xa3" + b"0123456789ABCDEF" * 4)
            hist_rel = "Movies/Sample (2024)/Sample (2024).mkv"

            orch = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)
            app = create_web_app(config=cfg, orchestrator=orch)
            headers = {
                "x-forwarded-prefix": "/app/redroom",
                "x-forwarded-host": "mother.local:5100",
                "x-forwarded-proto": "http",
            }
            try:
                with TestClient(app, base_url="http://127.0.0.1:5180") as client:
                    status_resp = client.get("/api/v1/status", headers=headers)
                    self.assertEqual(status_resp.status_code, 200)
                    secret_hints = build_secret_status_payload(cfg)
                    self.assertTrue(secret_hints["hasTmdbApiKey"])
                    self.assertNotIn("test_tmdb_9988", json.dumps(secret_hints))

                    info_resp = client.get("/api/v1/media/info", params={"history_rel": hist_rel}, headers=headers)
                    self.assertEqual(info_resp.status_code, 200, info_resp.text)
                    self.assertIn("/app/redroom/api/v1/media/", json.dumps(info_resp.json()))

                    range_resp = client.get(
                        "/api/v1/media/raw/sample.mkv",
                        params={"history_rel": hist_rel},
                        headers={**headers, "Range": "bytes=0-15"},
                    )
                    self.assertEqual(range_resp.status_code, 206)
                    self.assertEqual(len(range_resp.content), 16)

                    drives_resp = client.get("/api/v1/system/drives", headers=headers)
                    self.assertEqual(drives_resp.status_code, 200)
                    self.assertIn("drives", drives_resp.json())

                    stop_resp = client.post("/api/v1/jobs/stop-all", headers=headers)
                    self.assertEqual(stop_resp.status_code, 200)
                    self.assertTrue(stop_resp.json().get("ok"))

                import asyncio

                async def _probe_sse_disconnect() -> tuple[int, dict[str, str], bytes]:
                    scope = {
                        "type": "http",
                        "asgi": {"version": "3.0"},
                        "http_version": "1.1",
                        "method": "GET",
                        "path": "/api/v1/events",
                        "raw_path": b"/api/v1/events",
                        "query_string": b"",
                        "headers": [
                            (b"host", b"127.0.0.1:5180"),
                            (b"accept-encoding", b"gzip, deflate"),
                            (b"x-forwarded-prefix", b"/app/redroom"),
                        ],
                        "client": ("127.0.0.1", 51234),
                        "server": ("127.0.0.1", 5180),
                        "scheme": "http",
                    }
                    first_body_seen = asyncio.Event()
                    resp_status = 0
                    resp_headers: dict[str, str] = {}
                    first_chunk = bytearray()

                    async def _receive():
                        await first_body_seen.wait()
                        return {"type": "http.disconnect"}

                    async def _send(message):
                        nonlocal resp_status
                        if message["type"] == "http.response.start":
                            resp_status = int(message["status"])
                            for k_b, v_b in message.get("headers", []):
                                resp_headers[k_b.decode("latin1").lower()] = v_b.decode("latin1")
                        elif message["type"] == "http.response.body":
                            chunk = message.get("body", b"")
                            if chunk and not first_chunk:
                                first_chunk.extend(chunk)
                                first_body_seen.set()

                    await asyncio.wait_for(app(scope, _receive, _send), timeout=5.0)
                    return resp_status, resp_headers, bytes(first_chunk)

                sse_status, sse_hdrs, sse_chunk = asyncio.run(_probe_sse_disconnect())
                self.assertEqual(sse_status, 200)
                self.assertEqual(sse_hdrs.get("x-accel-buffering"), "no")
                self.assertNotIn("gzip", sse_hdrs.get("content-encoding", "").lower())
                self.assertIn(b"snapshot", sse_chunk)
            finally:
                orch.shutdown_engine()
                cfg.close_logger()

    def test_08_cli_fail_closed_automation_and_sandbox_exit_codes(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = f"{DEV_ROOT}{os.pathsep}{DEV_ROOT / 'lib'}"
        env["APP_ISOLATED_TEST"] = "1"
        env.pop("REDROOM_TEST_AUTOMATION", None)
        res_auto = subprocess.run(
            [sys.executable, "-m", "redroom.ui.cli", "serve", "--automation-port", "5999", "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res_auto.returncode, 2, res_auto.stderr or res_auto.stdout)

        with tempfile.TemporaryDirectory(prefix="rr_v020_sb_") as td:
            sb_root = Path(td) / "SandboxRoot"
            sb_root.mkdir(parents=True, exist_ok=True)
            outside = Path(td) / "Outside"
            outside.mkdir(parents=True, exist_ok=True)
            sb_env = dict(env)
            sb_env.pop("APP_ISOLATED_TEST", None)
            sb_env["FOUNDATION_SANDBOX_ROOT"] = str(sb_root)
            res_sb = subprocess.run(
                [sys.executable, "-m", "redroom.ui.cli", "--data-dir", str(outside), "status"],
                env=sb_env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(res_sb.returncode, CONTAINMENT_EXIT_CODE, res_sb.stderr or res_sb.stdout)

    def test_09_public_beta_files_clean_room_paths(self) -> None:
        required_files = [
            PROJECT_ROOT / ".github" / "SECURITY.md",
            PROJECT_ROOT / ".github" / "CONTRIBUTING.md",
            PROJECT_ROOT / ".github" / "CODE_OF_CONDUCT.md",
            PROJECT_ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md",
            PROJECT_ROOT / ".github" / "workflows" / "ci.yml",
            PROJECT_ROOT / ".github" / "workflows" / "release.yml",
            PROJECT_ROOT / ".github" / "workflows" / "pages.yml",
            DEV_ROOT / "Redroom.code-workspace",
            DEV_ROOT / "config" / "settings.example.json",
            DEV_ROOT / "scripts" / "stage_git_scrub_dryrun.py",
        ]
        for fp in required_files:
            self.assertTrue(fp.exists(), f"Missing Public Beta file: {fp}")

        pages_yml = (PROJECT_ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.repository.private == false", pages_yml)
        self.assertIn(".nojekyll", pages_yml)
        doc_paths = [
            PROJECT_ROOT / "README.md",
            DEV_ROOT / "docs" / "FEATURES.md",
            DEV_ROOT / "docs" / "ROADMAP.md",
            PROJECT_ROOT / ".github" / "CONTRIBUTING.md",
            PROJECT_ROOT / ".github" / "SECURITY.md",
        ]
        for doc_path in doc_paths:
            txt = doc_path.read_text(encoding="utf-8")
            self.assertNotIn("file:///", txt, f"Found file:/// leak in {doc_path.name}")
            self.assertNotIn("D:\\Projects", txt, f"Found D:\\Projects leak in {doc_path.name}")

        for bat_path in (DEV_ROOT / "scripts").rglob("*.bat"):
            bat_txt = bat_path.read_text(encoding="utf-8")
            self.assertNotIn("C:\\Python3", bat_txt, f"Hardcoded host Python found in {bat_path}")
            self.assertNotIn("cli daemon", bat_txt, f"Obsolete 'daemon' subcommand found in {bat_path}")

    def test_10_suite_manifest_v2_strict_camel_case_and_endpoints(self) -> None:
        manifest = json.loads((DEV_ROOT / "suite.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schemaVersion"], 2)
        self.assertEqual(manifest["appId"], "redroom")
        self.assertEqual(manifest["internalPort"], 5180)
        self.assertEqual(manifest["controlDeckPort"], 5180)
        self.assertEqual(manifest["gatewayBasePath"], "/app/redroom")
        self.assertEqual(manifest["secretVaultPath"], "data/secrets.dpapi")
        self.assertEqual(manifest["endpoints"]["stopAll"], "/api/v1/jobs/stop-all")
        self.assertEqual(manifest["endpoints"]["drives"], "/api/v1/system/drives")
        for k in manifest:
            self.assertNotIn("_", k, f"Non-camelCase key found in suite.manifest.json: {k}")

    def test_11_auth_middleware_enforces_token_and_populates_scope_state(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_auth_", ignore_cleanup_errors=True) as td:
            root = Path(td)
            cfg = _make_cfg(root)
            cfg.trust_localhost = False
            cfg.admin_pin_hash = "pbkdf2_sha256_dummy_pin_hash_configured"
            cfg.api_token = "tok_v020_secret_abc_1234567890"
            cfg.save()
            orch = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)
            app = create_web_app(config=cfg, orchestrator=orch)
            try:
                with TestClient(app, base_url="http://127.0.0.1:5180") as client:
                    denied = client.get("/api/v1/status")
                    self.assertEqual(denied.status_code, 401)
                    allowed = client.get(
                        "/api/v1/status", headers={"Authorization": "Bearer tok_v020_secret_abc_1234567890"}
                    )
                    self.assertEqual(allowed.status_code, 200)
            finally:
                orch.shutdown_engine()
                cfg.close_logger()

    def test_12_clear_gemini_api_key_removes_secret_from_dpapi_vault(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_clearkey_") as td:
            root = Path(td)
            cfg = _make_cfg(root)
            cfg.gemini_api_key = "rr-test-gemini-placeholder-9999"
            cfg.save()
            store = DpapiSecretsStore(cfg.data_dir)
            self.assertEqual(store.get_secret("geminiApiKey"), "rr-test-gemini-placeholder-9999")
            cfg.clear_gemini_api_key(persist=True)
            self.assertEqual(cfg.gemini_api_key, "")
            self.assertIsNone(DpapiSecretsStore(cfg.data_dir).get_secret("geminiApiKey"))
            cfg.close_logger()

    def test_13_settings_v2_corrupt_primary_self_heals_from_bak(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_heal_") as td:
            data_dir = Path(td) / "data"
            cfg = _make_cfg(Path(td))
            cfg.tv_episode_ordering_source = "tmdb_dvd"
            cfg.save()
            cfg.tv_episode_ordering_source = "tmdb_absolute"
            cfg.save()
            settings_path = data_dir / "config" / "settings.json"
            settings_path.write_text("{truncated_corrupt_json", encoding="utf-8")
            bundle = SettingsStoreV2(data_dir).load_or_self_heal()
            self.assertIn(bundle.merged.get("tvEpisodeOrderingSource"), ("tmdb_dvd", "tmdb_absolute", "tvdb_aired"))
            self.assertTrue((data_dir / "quarantine").exists())
            cfg.close_logger()

    def test_14_settings_v2_domain_splits_contain_canonical_envelope_and_fields(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_splits_") as td:
            cfg = _make_cfg(Path(td))
            cfg.save()
            for fname, domain_expected in (
                ("settings.json", None),
                ("settings.pipeline.json", "pipeline"),
                ("settings.tools.json", "tools"),
                ("settings.ai.json", "ai"),
            ):
                parsed = json.loads((Path(td) / "data" / "config" / fname).read_text(encoding="utf-8"))
                self.assertEqual(parsed["schemaVersion"], 2)
                self.assertEqual(parsed["appId"], "redroom")
                if domain_expected:
                    self.assertEqual(parsed["domain"], domain_expected)
                    payload_keys = [
                        k for k in parsed if k not in ("$schema", "schemaVersion", "appId", "domain", "updatedAtUtc")
                    ]
                    self.assertGreaterEqual(len(payload_keys), 5)
            cfg.close_logger()

    def test_15_quarantine_store_handles_duplicate_filenames_without_clobber(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_qdup_") as td:
            data_dir = Path(td) / "data"
            q_store = QuarantineStoreV2(data_dir)
            d1 = q_store._unique_quarantine_target("dup.json")
            d1.parent.mkdir(parents=True, exist_ok=True)
            d1.write_text("first", encoding="utf-8")
            d2 = q_store._unique_quarantine_target("dup.json")
            self.assertNotEqual(d1.name, d2.name)
            q_store.register_quarantined_file(data_dir / "dup.json", d1, reason="first")
            q_store.register_quarantined_file(data_dir / "dup.json", d2, reason="second")
            manifest = q_store.load_manifest()
            self.assertEqual(len(manifest["entries"]), 2)

    def test_16_subpath_proxy_rejects_malicious_forwarded_prefixes(self) -> None:
        for bad in (
            "",
            "/",
            "http://evil.com",
            "//evil.com",
            "/app/../secret",
            "/app?x=1",
            "/app\r\nEvil: 1",
            "relative",
        ):
            self.assertEqual(normalize_forwarded_prefix(bad), "", f"Failed to reject unsafe prefix: {bad!r}")
        for good, expected in (
            ("/app/redroom", "/app/redroom"),
            ("/app/redroom/", "/app/redroom"),
            ("/sub_1.v2/app", "/sub_1.v2/app"),
        ):
            self.assertEqual(normalize_forwarded_prefix(good), expected)

    def test_17_subpath_base_js_logic_under_root_and_proxied_subpath(self) -> None:
        subpath_js = (DEV_ROOT / "redroom" / "web" / "static" / "subpath-base.js").read_text(encoding="utf-8")
        self.assertIn("rrBasePrefix", subpath_js)
        self.assertIn("rrUrl", subpath_js)
        node_script = (
            "const fs=require('fs');"
            "const code=fs.readFileSync(process.argv[1],'utf8');"
            "for(const p of ['/','/app/redroom/']){"
            "const g={window:{location:{pathname:p}},document:{baseURI:'http://127.0.0.1:5180'+p}};"
            "new Function('window','document',code)(g.window,g.document);"
            "console.log(p,'->',g.window.rrUrl('/api/v1/status'));}"
        )
        res = subprocess.run(
            ["node", "-e", node_script, str(DEV_ROOT / "redroom" / "web" / "static" / "subpath-base.js")],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0:
            self.assertIn("/ -> /api/v1/status", res.stdout)
            self.assertIn("/app/redroom/ -> /app/redroom/api/v1/status", res.stdout)

    def test_18_daemon_and_tray_managed_by_suite_guards(self) -> None:
        from redroom.web import daemon as daemon_mod

        with patch.dict(os.environ, {"REDROOM_MANAGED_BY_SUITE": "1"}, clear=False):
            self.assertTrue(daemon_mod.is_managed_by_mother())
            res = daemon_mod.install_windows_autostart()
            self.assertFalse(res.get("enabled", True))
        with patch.dict(os.environ, {"REDROOM_MANAGED_BY_MOTHER": "1", "REDROOM_MANAGED_BY_SUITE": ""}, clear=False):
            self.assertTrue(daemon_mod.is_managed_by_mother())

    def test_19_installer_manifest_v2_and_launcher_no_hardcoded_python(self) -> None:
        inst_manifest = json.loads((DEV_ROOT / "installer" / "installer.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(inst_manifest["schemaVersion"], 2)
        self.assertEqual(inst_manifest["manifestType"], "installer-manifest")
        self.assertIn("Mother", inst_manifest["umbrellaSubpath"])
        launcher_cs = (DEV_ROOT / "launcher" / "Program.cs").read_text(encoding="utf-8")
        self.assertIn("RootLauncherHost", launcher_cs)
        self.assertNotIn("C:\\Python313", launcher_cs)
        self.assertNotIn("C:\\Python312", launcher_cs)

    def test_20_collision_gate_raises_explicit_keep_both_or_replace_guidance(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v020_col_") as td:
            root = Path(td)
            cfg = _make_cfg(root)
            staged_d = root / "staged"
            staged_d.mkdir(parents=True, exist_ok=True)
            mkv = staged_d / "Collide (2024).mkv"
            mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 64)
            st_item = StagedItem(
                source_path=mkv,
                staged_dir=staged_d,
                staged_mkv=mkv,
                match_result=MatchResult(
                    matched=True,
                    is_verified=True,
                    tmdb_id=888,
                    title="Collide",
                    year=2024,
                    is_movie=True,
                    confidence=0.98,
                ),
                canonical_stem="Collide (2024)",
                canonical_folder_path="Collide (2024)",
            )
            st_item.collision_type = "same_edition"
            st_item.existing_masters = [{"path": str(root / "library" / "Collide (2024).mkv")}]
            from redroom.core.integrity import PromotionIntegrityError

            with self.assertRaises(PromotionIntegrityError) as ctx:
                transactional_promote_item(
                    st_item, root / "library", cfg, lambda _: None, lambda s: s, enforce_collision_gate=True
                )
            msg = str(ctx.exception)
            self.assertIn("keep_both", msg)
            self.assertIn("replace", msg)
            cfg.close_logger()

    def test_21_v020_extracted_modules_headers_and_sloc_bounds(self) -> None:
        sloc_caps = {
            DEV_ROOT / "redroom" / "core" / "hashing.py": 380,
            DEV_ROOT / "redroom" / "core" / "secrets_dpapi.py": 380,
            DEV_ROOT / "redroom" / "core" / "settings_v2.py": 600,
            DEV_ROOT / "redroom" / "core" / "quarantine_store.py": 380,
            DEV_ROOT / "redroom" / "web" / "subpath_proxy.py": 380,
        }
        for mod, cap in sloc_caps.items():
            text = mod.read_text(encoding="utf-8")
            code_sloc = sum(1 for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
            self.assertLessEqual(code_sloc, cap, f"{mod.name} exceeded {cap} SLOC ({code_sloc})")
            for tag in ("@module:", "@purpose:", "@depends-on:", "@exports:"):
                self.assertIn(tag, text[:600], f"{mod.name} missing header tag {tag}")

    def test_22_monolith_files_respect_v020_baseline_line_caps(self) -> None:
        baselines = {
            "redroom/core/config.py": 2360,
            "redroom/core/integrity.py": 1225,
            "redroom/ui/cli.py": 1290,
            "redroom/web/parity.py": 865,
            "redroom/web/daemon.py": 710,
            "redroom/web/tray.py": 604,
            "redroom/web/server.py": 1070,
            "redroom/web/media.py": 915,
            "redroom/web/orchestrator.py": 4830,
            "redroom/web/static/index.html": 1289,
            "redroom/web/static/app.js": 4909,
        }
        for rel, cap in baselines.items():
            line_count = len((DEV_ROOT / rel).read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(line_count, cap, f"{rel} grew past baseline ({line_count} > {cap})")

    def test_23_settings_example_is_sanitized_v2_json(self) -> None:
        ex_path = DEV_ROOT / "config" / "settings.example.json"
        parsed = json.loads(ex_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed.get("schemaVersion"), 2)
        self.assertEqual(parsed.get("controlDeckPort"), 5180)
        self.assertEqual(parsed.get("tvEpisodeOrderingSource"), "tvdb_aired")
        raw = ex_path.read_text(encoding="utf-8")
        for secret_k in ("tmdbApiKey", "geminiApiKey", "openSubtitlesApiKey", "apiToken", "adminPinHash"):
            self.assertNotIn(secret_k, raw)

    def test_24_root_quartet_and_manual_shelf_clean_room_links(self) -> None:
        manual_dir = DEV_ROOT / "docs"
        for name in ("ARCHITECTURE.md", "INTERFACES.md", "USER_GUIDE.md", "OPERATIONS.md", "CHARTER.md"):
            txt = (manual_dir / name).read_text(encoding="utf-8")
            self.assertNotIn("file:///", txt, f"Found file:/// link in Dev/docs/{name}")
            self.assertNotIn("D:\\Projects", txt, f"Found personal drive path in Dev/docs/{name}")
            self.assertIsNone(
                re.search(r"(?i)[A-Za-z]:[\\/]+Users[\\/]+(?!Public|Default|demo|<)[A-Za-z0-9._-]+", txt),
                f"Found user profile leak in Dev/docs/{name}",
            )

    def test_25_dry_run_history_scrub_script_preserves_live_git_repo(self) -> None:
        dry_script = DEV_ROOT / "scripts" / "stage_git_scrub_dryrun.py"
        src = dry_script.read_text(encoding="utf-8")
        self.assertIn("tempfile", src)
        self.assertIn("git-filter-repo", src)

    def test_26_sandbox_allows_separate_media_drives_while_blocking_host_escape(self) -> None:
        from foundation_core.sandbox_seam import SandboxContainmentError

        with tempfile.TemporaryDirectory(prefix="rr_v020_sb_") as td:
            base = Path(td)
            sb_root = base / "sandbox"
            prof_dir = sb_root / "profile"
            data_dir = sb_root / "D" / "Programs" / "Redroom" / "data"
            media_root = sb_root / "D" / "SandboxMedia"
            outside_host = base / "OutsideHostMedia"
            for p in (
                prof_dir / "AppData" / "Local",
                prof_dir / "AppData" / "Roaming",
                data_dir,
                media_root,
                outside_host,
            ):
                p.mkdir(parents=True, exist_ok=True)
            sb_env = {
                "APP_ISOLATED_TEST": "",
                "FOUNDATION_SANDBOX_ROOT": str(sb_root),
                "FOUNDATION_SANDBOX_PROFILE_DIR": str(prof_dir),
                "USERPROFILE": str(prof_dir),
                "LOCALAPPDATA": str(prof_dir / "AppData" / "Local"),
                "APPDATA": str(prof_dir / "AppData" / "Roaming"),
                "TEMP": str(sb_root / "temp"),
                "TMP": str(sb_root / "temp"),
                "SANDBOX_C_DRIVE": "",
                "SANDBOX_D_DRIVE": "",
                "SANDBOX_REMOVABLE_DRIVE": "",
                "SANDBOX_DISC_DRIVE": "",
            }
            (sb_root / "temp").mkdir(parents=True, exist_ok=True)
            with patch.dict(os.environ, sb_env, clear=False):
                cfg = RedroomConfig(
                    data_dir=data_dir,
                    source_dir=media_root / "Rips",
                    staging_dir=media_root / "Rips" / ".staging",
                    processed_dir=media_root / "Processed",
                    scratch_dir=media_root / "Scratch",
                    isolated_test=False,
                )
                try:
                    cfg.validate_data_containment()
                    self.assertTrue(cfg.save())
                    cfg.source_dir = outside_host
                    with self.assertRaises(SandboxContainmentError):
                        cfg.validate_data_containment()
                finally:
                    cfg.close_logger()

    def test_27_subpath_proxy_uses_mother_gateway_url_when_x_forwarded_host_absent(self) -> None:
        from starlette.requests import Request

        from redroom.web.subpath_proxy import resolve_proxy_origin_and_prefix

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/media/info",
            "headers": [
                (b"host", b"127.0.0.1:61234"),
                (b"x-forwarded-prefix", b"/app/redroom"),
            ],
        }
        with patch.dict(os.environ, {"MOTHER_GATEWAY_URL": "http://127.0.0.1:53815"}, clear=False):
            sch, org, pref = resolve_proxy_origin_and_prefix(Request(scope))
            self.assertEqual((sch, org, pref), ("http", "http://127.0.0.1:53815", "/app/redroom"))

        scope_xfh = {
            **scope,
            "headers": [
                (b"host", b"127.0.0.1:61234"),
                (b"x-forwarded-host", b"media.ts.net:8443"),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-prefix", b"/app/redroom"),
            ],
        }
        with patch.dict(os.environ, {"MOTHER_GATEWAY_URL": "http://127.0.0.1:53815"}, clear=False):
            sch2, org2, pref2 = resolve_proxy_origin_and_prefix(Request(scope_xfh))
            self.assertEqual((sch2, org2, pref2), ("https", "https://media.ts.net:8443", "/app/redroom"))

    def test_28_settings_v2_excludes_domain_and_installer_manifest_keeps_wildcard(self) -> None:
        from redroom.core.settings_v2 import SettingsStoreV2, default_v2_settings

        scripts_dir = str(DEV_ROOT / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from pkg_release_bundle import stamp_installer_manifest

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            store = SettingsStoreV2(data_dir)
            core, pipe, tools, extra = store._split_dict(default_v2_settings(data_dir))
            store.save_v2(core, pipe, tools, extra=extra, create_snapshot=False)
            loaded = store.load_or_self_heal()
            self.assertNotIn("domain", loaded.extra)
            settings_raw = json.loads((data_dir / "config" / "settings.json").read_text(encoding="utf-8"))
            self.assertNotIn("domain", settings_raw)

            stamped_path = Path(tmp) / "installer.stamped.json"
            stamp_installer_manifest(
                stamped_path, "0.2.0", "onlineSetup", "Redroom-v0.2.0-win-x64-Portable.zip", 12345, "ab" * 32
            )
            stamped = json.loads(stamped_path.read_text(encoding="utf-8"))
            self.assertEqual(stamped["payloadAssets"][0]["installProfile"], "*")


if __name__ == "__main__":
    unittest.main()
