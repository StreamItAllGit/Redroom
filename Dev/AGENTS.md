# Project Context: Redroom

- **Role:** Autonomous Physical-Media Disc-Rip Ingestion, Subtitle OCR/ASR, Matching & Promotion Appliance (Tier A 4-Folder, `v0.3.0-alpha.1`, `MPL-2.0`).
- **Dev & Test Workspace:** [Dev/](.) (`redroom/` source + `tests/` via `APP_ISOLATED_TEST=1`)
- **Production Target & SDK (Read-Only):** `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\` (legacy custom install roots read-only) | `Foundation` SDK (`Dev/lib/` sync only)

## 1. Root Documentation Quartet & Lifecycle State
- **Quartet & State:** [README.md](../README.md) | [FEATURES.md](docs/FEATURES.md) | [ROADMAP.md](docs/ROADMAP.md) | [CHANGELOG.md](../CHANGELOG.md) | [active.state](../active.state)

## 2. Technical Manuals & Active Engineering (`Dev/docs/`)
- **Charter & Design:** [DESIGN.md](docs/DESIGN.md) (`PipelineAndAgents`, `ScreensAndUX`, `DataAndOrdering`, `EcosystemContracts`)
- **Project Charter & Boundaries:** [CHARTER.md](docs/CHARTER.md)
- **Manual Shelf:** [ARCHITECTURE.md](docs/ARCHITECTURE.md) | [INTERFACES.md](docs/INTERFACES.md) | [USER_GUIDE.md](docs/USER_GUIDE.md) | [OPERATIONS.md](docs/OPERATIONS.md)
- **Local Working Docs (Gitignored):** `Dev/docs/plans/` | `Dev/docs/reports/`

## 3. Governance & Manual Sync Pointer
- **License & Policy:** `MPL-2.0` ([LICENSE](../LICENSE)) — clean-room, local-first, opt-in migration only.
- **Local Hub Pointer:** `<NOTION_PROJECT_PAGE_ID>` (stored locally in gitignored `Dev/data/notion_hub.local.json`; manual master-chat sync only).
