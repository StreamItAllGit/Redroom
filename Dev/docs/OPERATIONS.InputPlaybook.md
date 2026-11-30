# Redroom — Stage 2 E2E Input Playbook & Storyboard Reference

- **Target Surface:** Setup Wizards (`Foundation.Installer` / `Redroom.Installer`) + Web Dashboard (`:5180` / `/app/redroom/` CDP)
- **Last Calibrated:** `2026-11-30` (`v0.2.1`)
- **Stage 2 Runner:** [`Dev/scripts/run_stage2_sandbox_e2e.ps1`](../scripts/run_stage2_sandbox_e2e.ps1) -> [`Dev/scripts/stage2_e2e_runner.py`](../scripts/stage2_e2e_runner.py)

---

## 1. Installer Wizard Timed Input Storyboard (`Foundation.Automation`)

| Beat | Target Surface | Action / Input | Settle / Hold | Expected Visual & State Delta |
| :--- | :--- | :--- | :--- | :--- |
| **W1** | `Redroom Offline Setup` / `Online Setup` | `wait_ready()` -> check subtitle badge (`OFFLINE SETUP` / `ONLINE SETUP`), uncheck `Launch` checkbox if checked | `150ms` settle | Wizard stays open after install (`--no-launch`), screenshot `setup_*_wizard.png` |
| **W2** | `Install` / `Upgrade` button | `click()` `Install` or `Upgrade` button | Poll `500ms` up to `240s` | Progress bar reaches `100%`, `Installed Redroom v<Version> (3,709 files)` visible |
| **W3** | `Finish` / `Close` button | Uncheck `Launch` checkbox if shown, capture `setup_offline_complete.png`, click `Finish` | Exit `0` (`<= 30s`) | Installer exits `0`; `Redroom.exe` and `app\python\python.exe` present in sandbox |

---

## 2. Web Dashboard & Mother `/app/redroom/` Proxy Storyboard (Chromium CDP)

| Beat | Viewport | Target Selector / Route | Expected Visual & State Delta |
| :--- | :--- | :--- | :--- |
| **D1** | `1440x900` | Navigate `/app/redroom/` | `#version-pill` shows `v<Version>`, `#topbar-density-select` == `comfortable`, `scrollWidth <= innerWidth` |
| **D2** | `1440x900` | Click `#tab-btn-library`, `#tab-btn-schedules`, `#tab-btn-doctor` (`300ms` each) | Each panel renders cleanly with zero horizontal overflow (`scrollWidth <= innerWidth`) |
| **D3** | `1440x900` | Click `#tab-btn-settings` (`700ms` settle) | `#ui-density-select` == `comfortable`, toolchain diagnostics visible, screenshot `stage2_desktop_settings.png` |
| **D4** | `1440x900` | Open `#add-forensic-tool-form`, enter `BAD!KEY` + empty path, click `#add-forensic-tool-btn` | `#new-tool-id-err` becomes visible (`hidden === false`), screenshot `stage2_error_banner.png` |
| **D5** | `390x844` | Click `#tab-btn-dashboard`, override device metrics (`mobile: true`), `700ms` settle | Bottom mobile navigation visible, `scrollWidth <= innerWidth`, zero console errors, screenshot `stage2_mobile_390x844.png` |
