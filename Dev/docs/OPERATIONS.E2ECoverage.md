# Redroom — Stage 2 E2E Surface Coverage & Performance Ledger

- **Current Version:** `v0.3.0-alpha.1` (New `/e2e-qa` Base) | **Last Run:** `2026-12-06T08:30:33Z` | **Seed:** `20261206`
- **Summary:** `22` Total Surfaces | `22` Verified (`100%`) | `0` Stale/Untested | `0` Failed | `0` Overdue Perf Checks
- **Machine Ledgers:** [`Dev/docs/tests/e2e_coverage.json`](tests/e2e_coverage.json) · [`Dev/docs/tests/e2e_perf_history.json`](tests/e2e_perf_history.json)

---

## 1. Verified E2E Surface Inventory

| Surface ID | Kind | Selector / Entrypoint | Channel | Last Verified |
| :--- | :--- | :--- | :--- | :--- |
| `wizard.offline_setup` | Installer | `Redroom-Offline-Setup-v0.3.0-alpha.1-win-x64.exe` (`3,807` files) | `foundation_automation` | `0.3.0-alpha.1` |
| `wizard.offline_upgrade` | Installer | `--silent --upgrade` (clean sandbox upgrade) | `cli_sandbox_upgrade` | `0.3.0-alpha.1` |
| `wizard.online_setup` | Installer | `Redroom-Setup-v0.3.0-alpha.1-win-x64.exe` (+ `404` & tampered SHA gates) | `foundation_automation` | `0.3.0-alpha.1` |
| `lifecycle.clean_uninstall` | Installer | `Redroom-Setup-v0.3.0-alpha.1-win-x64.exe --uninstall --silent` | `cli_sandbox_uninstall` | `0.3.0-alpha.1` |
| `portable.relocation` | Entrypoint | `Redroom-v0.3.0-alpha.1-win-x64-Portable.zip` (host Python stripped) | `cli_sandbox` | `0.3.0-alpha.1` |
| `fail_closed.release_gates` | Security | `--automation-port 5999` (`ExitCode 2`), escape probe (`ExitCode 3`) | `cli_sandbox` | `0.3.0-alpha.1` |
| `proxy.mother_subpath` | Integration | `Mother.exe` `/app/redroom/` (`SSE`, `Range 206`, `DPAPI`, `drives`) | `http_sse_cdp` | `0.3.0-alpha.1` |
| `config.ai_ordering_roundtrip` | Integration | `data/config/settings.ai.json` (`domain: ai`) + `perShowOrderingMap` round-trip | `http_sandbox` | `0.3.0-alpha.1` |
| `tab.dashboard` | Screen | `#tab-btn-dashboard` (`#version-pill == v0.3.0-alpha.1`, 0-overflow) | `chromium_dom_click` | `0.3.0-alpha.1` |
| `tab.inspector` | Screen | `#tab-btn-inspector` | `chromium_dom_click` | `0.3.0-alpha.1` |
| `tab.library` | Screen | `#tab-btn-library` | `chromium_dom_click` | `0.3.0-alpha.1` |
| `tab.schedules` | Screen | `#tab-btn-schedules` | `chromium_dom_click` | `0.3.0-alpha.1` |
| `tab.remote` | Screen | `#tab-btn-remote` | `chromium_dom_click` | `0.3.0-alpha.1` |
| `tab.doctor` | Screen | `#tab-btn-doctor` | `chromium_dom_click` | `0.3.0-alpha.1` |
| `tab.settings` | Screen | `#tab-btn-settings` + `#new-tool-id-err` negative validation banner | `chromium_dom_click` | `0.3.0-alpha.1` |
| `drawer.terminal` | Control | `#toggle-terminal-btn` / `#close-terminal-btn` | `chromium_dom_click` | `0.3.0-alpha.1` |
| `modal.drives_table` | Control | `#open-drives-modal-btn` / `#drives-modal-close-btn` | `chromium_dom_click` | `0.3.0-alpha.1` |
| `viewport.desktop_matrix` | Responsive | `1920x1080`, `1280x720`, `1280x800@100%/130%` zero-overflow | `chromium_cdp` | `0.3.0-alpha.1` |
| `viewport.compact_1024_800` | Responsive | `1024x768`, `800x600` zero-overflow + bottom mobile nav | `chromium_cdp` | `0.3.0-alpha.1` |
| `viewport.ultrawide_1680x720` | Responsive | `1680x720` (21:9) zero-overflow | `chromium_cdp` | `0.3.0-alpha.1` |
| `viewport.mobile_390x844` | Responsive | `390x844` @ `100%` & `130%` zoom zero-overflow | `chromium_cdp` | `0.3.0-alpha.1` |
| `viewport.mobile_844x390` | Responsive | `844x390` mobile landscape zero-overflow | `chromium_cdp` | `0.3.0-alpha.1` |

---

## 2. Performance Baseline History (`0.2.1 -> 0.3.0-alpha.1`)

- **Previous Historical Run:** `e2e-20261130-2005` (`v0.2.1`, `CLEAN` — CPU `10.0%`, RAM `33.3%`, GPU `12.0%`, VRAM `2161.0 MB`)
- **Current Base Run (`isBase: true`):** `e2e-20261206-0830` (`v0.3.0-alpha.1`, `MODERATE` — CPU `50.0%`, RAM `37.0%`, GPU `2.0%`, VRAM `1401.0 MB`, `hostDiffCount: 0`)

| Metric | Direction | Prior (`v0.2.1`) | New Base (`v0.3.0-alpha.1`) | Delta | % Change | Host Band | Verdict |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| Isolated Unit Suite (s) | lower is better | `104.83` (`303` tests) | `119.65` (`306` tests) | `+14.82s` | `+14.1%` | `MODERATE` | `NEUTRAL (306 tests / host load)` |
| Startup -> `/api/v1/health` (ms) | lower is better | `6780.0` | `6760.1` | `-19.9ms` | `-0.3%` | `MODERATE` | `PASS (Stable)` |
| Silent Upgrade (ms) | lower is better | `21197.3` | `19659.5` | `-1537.8ms` | `-7.3%` | `MODERATE` | `GAIN` |
| Installed `--version` Probe (ms) | lower is better | `3047.9` | `4606.7` | `+1558.8ms` | `+51.1%` | `MODERATE` | `NEUTRAL (MODERATE CPU)` |
