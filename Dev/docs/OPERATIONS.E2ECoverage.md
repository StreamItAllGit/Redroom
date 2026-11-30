# Redroom — Stage 2 E2E Surface Coverage & Performance Ledger

- **Current Version:** `v0.2.1` | **Last Run:** `2026-11-30T20:05:12Z` | **Seed:** `20261130`
- **Summary:** `12` Total Surfaces | `12` Verified (`100%`) | `0` Stale/Untested | `0` Failed | `0` Overdue Perf Checks
- **Machine Ledgers:** [`Dev/docs/tests/e2e_coverage.json`](tests/e2e_coverage.json) · [`Dev/docs/tests/e2e_perf_history.json`](tests/e2e_perf_history.json)

---

## 1. Verified E2E Surface Inventory

| Surface ID | Kind | Selector / Entrypoint | Channel | Last Verified |
| :--- | :--- | :--- | :--- | :--- |
| `wizard.offline_setup` | Installer | `Redroom-Offline-Setup-v0.2.1-win-x64.exe` | `foundation_automation` | `0.2.1` |
| `wizard.offline_upgrade` | Installer | `--silent --upgrade` (`0.2.0 -> 0.2.1` shipped + sandbox) | `cli_sandbox_upgrade` | `0.2.1` |
| `wizard.online_setup` | Installer | `Redroom-Setup-v0.2.1-win-x64.exe` (+ `404` & tampered SHA gates) | `foundation_automation` | `0.2.1` |
| `portable.relocation` | Entrypoint | `Redroom-v0.2.1-win-x64-Portable.zip` (host Python stripped) | `cli_sandbox` | `0.2.1` |
| `fail_closed.release_gates` | Security | `--automation-port 5999` (`ExitCode 2`), escape probe (`ExitCode 3`) | `cli_sandbox` | `0.2.1` |
| `proxy.mother_subpath` | Integration | `Mother.exe` `/app/redroom/` (`SSE`, `Range 206`, `DPAPI`, `drives`) | `http_sse_cdp` | `0.2.1` |
| `tab.dashboard` | Screen | `#tab-btn-dashboard` (`#version-pill == v0.2.1`, `1440x900` 0-overflow) | `chromium_dom_click` | `0.2.1` |
| `tab.library` | Screen | `#tab-btn-library` (`1440x900` 0-overflow) | `chromium_dom_click` | `0.2.1` |
| `tab.schedules` | Screen | `#tab-btn-schedules` (`1440x900` 0-overflow) | `chromium_dom_click` | `0.2.1` |
| `tab.doctor` | Screen | `#tab-btn-doctor` (`1440x900` 0-overflow) | `chromium_dom_click` | `0.2.1` |
| `tab.settings` | Screen | `#tab-btn-settings` + `#new-tool-id-err` negative validation banner | `chromium_dom_click` | `0.2.1` |
| `viewport.mobile_390x844` | Responsive | `390x844` mobile layout (`scrollWidth <= innerWidth`, bottom nav) | `chromium_cdp` | `0.2.1` |

---

## 2. Performance Comparison vs. Base (`0.2.0 -> 0.2.1`)

- **Base Run:** `e2e-20261123-0026` (`v0.2.0`, `CLEAN`) | **Current Run:** `e2e-20261130-2005` (`v0.2.1`, `CLEAN` — CPU `10%`, RAM `33.3%`, GPU `12%`, Free VRAM `6031 MB`)
- **Net Summary:** `1` Gain, `0` Regressions, `1` Baseline-Initialized (`Overall: NET GAIN`)

| Metric | Direction | Base (`0.2.0`) | Current (`0.2.1`) | Delta | % Change | Host Band | Verdict |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| Isolated Unit Suite (s) | lower is better | `119.38` | `104.83` | `-14.55s` | `-12.2%` | `CLEAN` | `GAIN` |
| Startup -> `/api/v1/health` (ms) | lower is better | `—` | `6780.0` | `—` | `Baseline` | `CLEAN` | `NEUTRAL (Initialized)` |
| Shipped Upgrade `0.2.0 -> 0.2.1` (ms) | lower is better | `—` | `21197.3` | `—` | `Baseline` | `CLEAN` | `NEUTRAL (Initialized)` |
| Installed `Redroom.exe --version` (ms) | lower is better | `—` | `3047.9` | `—` | `Baseline` | `CLEAN` | `NEUTRAL (Initialized)` |
