# Redroom — Stage 2 E2E Input Playbook & Storyboard Reference

- **Target Surface:** Setup Wizards (`Foundation.Installer` / `Redroom.Installer`) + Web Dashboard (`:5180` / `/app/redroom/` CDP)
- **Last Calibrated:** `2026-12-06` (`v0.3.0-alpha.1`)
- **Stage 2 Runner:** [`Dev/scripts/run_stage2_sandbox_e2e.ps1`](../scripts/run_stage2_sandbox_e2e.ps1) -> [`Dev/scripts/stage2_e2e_runner.py`](../scripts/stage2_e2e_runner.py)

---

## 1. Installer Wizard Timed Input Storyboard (`Foundation.Automation`)

| Beat | Target Surface | Action / Input | Settle / Hold | Expected Visual & State Delta |
| :--- | :--- | :--- | :--- | :--- |
| **W1** | `Redroom Offline Setup` / `Online Setup` | `wait_ready()` -> check subtitle badge (`OFFLINE SETUP` / `ONLINE SETUP`), uncheck `Launch` checkbox if checked | `150ms` settle | Wizard stays open after install (`--no-launch`), screenshot `setup_*_wizard.png` |
| **W2** | `Install` / `Upgrade` button | `click()` `Install` or `Upgrade` button | Poll `500ms` up to `240s` | Progress bar reaches `100%`, `Installed Redroom v<Version> (3,807 files)` visible |
| **W3** | `Finish` / `Close` button | Uncheck `Launch` checkbox if shown, capture `setup_offline_complete.png`, click `Finish` | Exit `0` (`<= 30s`) | Installer exits `0`; `Redroom.exe` and `app\python\python.exe` present in sandbox |
| **W4** | Silent Uninstall | Run `Redroom-Setup-v<Version>-win-x64.exe --uninstall --silent` on Online Sandbox dir | Wait clean exit `0` | Install directory removed cleanly with zero stray sandbox/host locks |

---

## 2. Web Dashboard & Mother `/app/redroom/` Proxy Storyboard (Chromium CDP)

| Beat | Viewport | Target Selector / Route | Expected Visual & State Delta |
| :--- | :--- | :--- | :--- |
| **D1** | `1440x900` | Navigate `/app/redroom/` | `#version-pill` shows `v0.3.0-alpha.1`, `#topbar-density-select` == `comfortable`, `scrollWidth <= innerWidth` |
| **D2** | `1440x900` | Click `#tab-btn-dashboard`, `#tab-btn-inspector`, `#tab-btn-library`, `#tab-btn-schedules`, `#tab-btn-remote`, `#tab-btn-doctor`, `#tab-btn-settings` | All 7 workspace tabs render cleanly with zero console errors or horizontal overflow (`stage2_desktop_*.png`) |
| **D3** | `1440x900` | Click `#toggle-terminal-btn` -> `#close-terminal-btn`; `#open-drives-modal-btn` -> `#drives-modal-close-btn` | Docked terminal drawer & Vault Drives capacity modal open/close cleanly (`stage2_terminal_drawer.png`, `stage2_drives_modal.png`) |
| **D4** | `1440x900` | Open `#add-forensic-tool-form`, enter `bad!key` + empty path, click `#add-forensic-tool-btn` | `#new-tool-id-err` becomes visible (`hidden === false`), screenshot `stage2_error_banner.png` |
| **D5** | 10-Point Matrix | `1920x1080`, `1280x720`, `1280x800@100%/130%`, `1024x768`, `800x600`, `1680x720`, `390x844@100%/130%`, `844x390` | Zero horizontal document overflow across desktop, compact, ultrawide 21:9, portrait, and landscape mobile viewports |
