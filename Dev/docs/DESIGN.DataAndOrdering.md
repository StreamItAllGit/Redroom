# Redroom — Design Spoke: Data Contracts, Editions & Ordering Authority

**Parent Hub:** [DESIGN.md](DESIGN.md)  
**Maturity:** `Implemented` *(Editions, Extras, SettingsStoreV2, DPAPI, `.mkv.hash`)* · `Locked for v0.3.0` *(Global + per-show TMDB/TVDB ordering via `SettingsStoreV2`, `settings.ai.json`)*  
**Target Horizon:** `v0.2.1` -> `v0.3.0`  
**Last Updated:** `2026-12-06`

---

## 1. Purpose & Data Integrity Guarantees

Redroom treats user libraries and credentials as sacred: canonical media paths stay collision-free via `<Edition>` isolation, TV episode numbering adapts cleanly across `TMDB` and `TheTVDB` ordering authorities, configs persist atomically in split v2 JSON files, and secrets live strictly inside Windows DPAPI encryption.

---

## 2. TV Ordering Authority (`TMDB` & `TheTVDB`) (`Implemented` + `v0.3.0` Expansion)

Because Plex ended its partnership with TheTVDB and home-lab libraries vary by scanner/agent configuration, Redroom must never hardcode a single episode ordering authority:

| Level | Supported Authorities | Behavior |
| :--- | :--- | :--- |
| **Global Default (`tvEpisodeOrderingSource`)** | `tmdb_aired`, `tmdb_episode_groups` *(DVD/Aired)*, `tvdb_aired` | Operator chooses the global library default during onboarding or in `Settings` (no longer locked to TVDB-only). |
| **Per-Show / Per-Library Override** | Any supported authority per show or library root | Stored strictly inside Redroom's `SettingsStoreV2` (`data/config/settings.pipeline.json` map—zero extra Redroom files inside media folders), letting legacy TVDB shows keep `tvdb_aired` while TMDB shows use `tmdb_aired` or `tmdb_episode_groups` and enabling clean re-ordering in Library Healing. |
| **Specials & Multi-Story Unrolling** | Inline specials (`Season 00`), 2/3-part premieres, 4-digit year-seasons | Preserved under whichever authority governs the show, surfacing exact season/episode mapping rationale on the Light Table. |

---

## 3. Canonical Library Structure & Edition Isolation (`Implemented`)

Every promoted master lands in a deterministic, Plex/Jellyfin-compatible folder hierarchy so multiple physical releases never clobber each other:

```text
<MediaRoot>/
├── Movies/
│   └── <Title> (<Year>)/
│       ├── <Edition>/                               # e.g., Theatrical/, Extended/, BR/, UHD/
│       │   ├── <Title> (<Year>) {edition-<Edition>} (Original).mkv
│       │   ├── <Title> (<Year>) {edition-<Edition>} (Original).mkv.hash
│       │   ├── <Title> (<Year>) {edition-<Edition>} (Original).Master.srt
│       │   └── <Title> (<Year>) {edition-<Edition>} (Original).Forced.srt
│       └── Extras/                                  # Unified bonus featurettes across editions
└── TV Shows/
    └── <Show> (<Year>)/
        ├── Season XX/
        │   └── <Show> (<Year>) - SxxExx/
        │       └── <Edition>/
        │           ├── <Show> (<Year>) - SxxExx - <Episode> {edition-<Edition>} (Original).mkv
        │           └── ... (.mkv.hash, 8-role .srt sidecars, optional pt1/pt2 when keep_ptx)
        └── Extras/
```

- **Multi-Part Rules:** Under `merge` (default), split parts stitch losslessly (with optional smart-GOP dead-air gap removal) into one master; under `keep_ptx`, terminal `* - * ptX.mkv` naming preserves sibling parts cleanly for Plex/Jellyfin stacking.
- **Edition Collision Policy (`Keep Both` vs. `Replace`):** `Keep Both` isolates variants into distinct `<Edition>` folders with unprefixed sidecars; `Replace` swaps cleanly and prunes empty superseded edition folders into quarantine/cleanup.
- **8-Role Subtitle Naming:** `.Master.srt`, `.Regular.srt`, `.Forced.srt`, `.Translation.srt`, `.JPN.srt`, `.Commentary.srt`, `.Extra.srt`, `.Auto.srt` (plus embedded UTF-8 `.srt` tracks inside `.mkv` when injection is enabled).

---

## 4. Configuration, Secrets & Persistence Architecture (`Implemented` + `v0.3.0` Additions)

### 4.1 Granular `SettingsStoreV2` (`data/config/`)
| Config File | Domain Owned | Key Examples (`camelCase`) |
| :--- | :--- | :--- |
| `settings.json` | Core shell, paths, UI, trust & gateway | `controlDeckPort`, `density`, `sourceDir`, `libraryDir`, `mediaLibraries`, `isLocalhostTrusted`, `isTailscaleHeadersTrusted` |
| `settings.pipeline.json` | Watcher, matching, ordering, subtitles & promotions | `tvEpisodeOrderingSource`, `isAutoIngestEnabled`, `isAutoPromoteEnabled`, `confidenceThresholdPercent`, `subtitleExtractionMode`, `subtitleDeliveryMode`, `autoMergeMultipartMedia`, `shouldPreserveSourceOnPromote` |
| `settings.tools.json` | External tool paths, scheduler load-guards & priorities | `autoDeferCpuThresholdPercent`, `taskPriorityClass`, `hashFilePlacement`, `forensicToolPaths` |
| `settings.ai.json` *(Target `v0.3.0`–`v0.5.0`)* | Pluggable AI providers, smart-GOP toggle, Healing & MCP prefs | `aiProviderKind`, `aiEscalationMode`, `isSmartGopBoundaryCutEnabled`, `libraryHealAutonomyProfile`, `miniMediaCacheLimitGb`, `isMcpServerEnabled`, `mcpTransportMode` |

- **Forward Compatibility:** Unknown future keys survive round-trip saves cleanly via `_extra` preservation; automated test runners (`APP_ISOLATED_TEST=1`) are blocked from ever overwriting live workspace or production configs.

### 4.2 DPAPI Secret Vault (`data/secrets.dpapi`) & Quarantine (`data/quarantine/`)
- **Secrets Isolation:** API keys (`tmdbApiKey`, `tvdbApiKey`, `geminiApiKey`, `openaiApiKey`), Admin PIN hashes (`PBKDF2-HMAC-SHA256`, `200,000` rounds), and API tokens live strictly in Windows DPAPI-encrypted `data/secrets.dpapi` (never plaintext JSON or logs). UI receives only `has*` booleans and masked hints (`••••1234`), with safe wrong-user recovery if copied across Windows profiles.
- **Quarantine & Integrity Ledgers:** `QuarantineStoreV2` (`quarantine.manifest.json`, `schemaVersion: 2`) retains rejected/replaced files safely; `promoted_integrity.json` + `.mkv.hash` (`StreamHashDigest`) maintain IEEE 802.3 CRC32 receipts so downstream tools never recompute checksums.

---

## 5. Acceptance & Verification Bar

- [ ] **Ordering Switch Round-Trip:** Switching a test show between `tvdb_aired` and `tmdb_aired` / `tmdb_episode_groups` updates candidate alignment cleanly and flags mismatched existing filenames in Library Healing.
- [ ] **Zero-Secret Leak Check:** Config export (`/api/v1/config/export`), logs, and diagnostic bundles strip all DPAPI secrets and host paths cleanly.
- [ ] **Atomic Persistence:** Sudden process termination during cache/settings save leaves previous `.json` / `.bak` intact with zero corrupted zero-byte files.
