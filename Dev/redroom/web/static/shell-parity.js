/* @module: redroom.web.static.shell-parity
 * @purpose: Sister-app suite shell, docked terminal, mobile nav, drives modal, topbar, and 2-line tooltip controller
 * @depends-on: subpath-base.js, app.js, shell-parity.css
 * @exports: window.RedroomShellParity
 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const rrUrl = (p) => (typeof window.rrUrl === "function" ? window.rrUrl(p) : p);
  const escapeHtml = (val) =>
    String(val ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  const TAB_TITLES = {
    dashboard: "Dashboard & Queue",
    inspector: "Match Inspector",
    library: "Media Library",
    schedules: "Schedules & Deferral",
    remote: "Remote & PWA",
    doctor: "System Doctor",
    settings: "Settings & Tools",
  };
  let lastMobileState = null;

  function applyDrawerPreset(sizeKey, persist = true) {
    const ratio = sizeKey === "s" ? 0.25 : sizeKey === "l" ? 0.6 : 0.4;
    const drawer = $("terminal-drawer");
    const bodyEl = $("drawer-terminal-body");
    const targetH = Math.max(120, Math.min(Math.round(window.innerHeight * 0.65), Math.round(window.innerHeight * ratio) - 42));
    document.documentElement.style.setProperty("--rr-drawer-h", `${targetH}px`);
    if (bodyEl) bodyEl.style.height = `${targetH}px`;
    if (drawer) drawer.setAttribute("data-term-size", sizeKey);
    if (persist) {
      try {
        localStorage.setItem("rr-drawer-preset", sizeKey);
        localStorage.setItem("rr-drawer-height", String(targetH));
      } catch (_) {}
    }
    for (const btn of document.querySelectorAll("[data-drawer-size]")) {
      btn.classList.toggle("is-active", btn.dataset.drawerSize === sizeKey);
    }
  }

  function detectPresentationMode() {
    const params = new URLSearchParams(window.location.search);
    const explicit = (params.get("mode") || "").trim().toLowerCase();
    const isMobileViewport = window.innerWidth <= 820 || window.innerHeight <= 480;
    let mode = "browser";
    if (explicit === "suite-tab" || window.self !== window.top) mode = "suite-tab";
    else if (window.matchMedia("(display-mode: standalone)").matches) {
      mode = isMobileViewport ? "mobile-pwa" : "window";
    } else if (isMobileViewport) mode = "mobile-pwa";
    document.documentElement.dataset.presentationMode = mode;

    const drawer = $("terminal-drawer");
    if (drawer && lastMobileState !== isMobileViewport) {
      lastMobileState = isMobileViewport;
      drawer.hidden = isMobileViewport;
      if (!isMobileViewport) {
        applyDrawerPreset(localStorage.getItem("rr-drawer-preset") || "m", false);
      }
    }
    return mode;
  }

  function filterVisibleTerminalLines() {
    const bodyEl = $("drawer-terminal-body");
    if (!bodyEl) return;
    const query = ($("drawer-log-search")?.value || "").trim().toLowerCase();
    const verbosity = ($("term-verbosity-select")?.value || "normal").toLowerCase();
    const maxLines = Math.max(50, Number($("term-history-limit")?.value || 250));
    const lines = Array.from(bodyEl.querySelectorAll(".rr-log-line"));
    let shown = 0;
    for (let i = lines.length - 1; i >= 0; i -= 1) {
      const node = lines[i];
      const txt = (node.textContent || "").toLowerCase();
      let match = !query || txt.includes(query);
      if (match && verbosity === "quiet") {
        match = txt.includes("[warn") || txt.includes("[err") || txt.includes("error") || txt.includes("warning");
      } else if (match && verbosity === "normal") {
        match = !txt.includes("[trace]");
      }
      if (match && shown < maxLines) {
        node.hidden = false;
        shown += 1;
      } else {
        node.hidden = true;
      }
    }
  }

  function initDockedTerminalParity() {
    const bodyEl = $("drawer-terminal-body");
    const handle = $("drawer-resize-handle");
    detectPresentationMode();

    for (const btn of document.querySelectorAll("[data-drawer-size]")) {
      btn.addEventListener("click", (e) => {
        e.stopImmediatePropagation();
        applyDrawerPreset(btn.dataset.drawerSize || "m", true);
      });
    }
    handle?.addEventListener("dblclick", () => applyDrawerPreset("m", true));

    const filterBtn = $("btn-toggle-term-filters");
    const filterBar = $("term-filters-bar");
    filterBtn?.addEventListener("click", () => {
      if (!filterBar) return;
      const nextOpen = filterBar.hidden;
      filterBar.hidden = !nextOpen;
      filterBtn.setAttribute("aria-expanded", nextOpen ? "true" : "false");
      filterBtn.classList.toggle("is-active", nextOpen);
    });

    $("drawer-log-search")?.addEventListener("input", filterVisibleTerminalLines);
    $("term-verbosity-select")?.addEventListener("change", filterVisibleTerminalLines);
    $("term-history-limit")?.addEventListener("change", filterVisibleTerminalLines);
    $("drawer-wrap-toggle")?.addEventListener("change", (e) => bodyEl?.classList.toggle("is-nowrap", !e.target.checked));

    if (bodyEl && typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => {
        if ($("drawer-autoscroll-toggle")?.checked !== false) bodyEl.scrollTop = bodyEl.scrollHeight;
      }).observe(bodyEl);
      new MutationObserver(() => {
        filterVisibleTerminalLines();
        if ($("drawer-autoscroll-toggle")?.checked !== false) bodyEl.scrollTop = bodyEl.scrollHeight;
      }).observe(bodyEl, { childList: true });
    }
    $("term-stop-current-btn")?.addEventListener("click", () => fetch(rrUrl("/api/v1/scan/cancel"), { method: "POST" }));
  }

  function syncActiveTabChrome(tabName) {
    const clean = (tabName || "dashboard").trim();
    const bc = $("topbar-active-breadcrumb");
    if (bc && TAB_TITLES[clean]) bc.textContent = TAB_TITLES[clean];
    for (const mBtn of document.querySelectorAll("[data-mobile-tab]")) {
      mBtn.classList.toggle("is-active", mBtn.dataset.mobileTab === clean);
    }
  }

  function initNavigationAndTopbarParity() {
    for (const tabBtn of document.querySelectorAll(".rr-tab[data-tab]")) {
      tabBtn.addEventListener("click", () => syncActiveTabChrome(tabBtn.dataset.tab));
    }
    for (const mBtn of document.querySelectorAll("[data-mobile-tab]")) {
      mBtn.addEventListener("click", () => {
        document.querySelector(`.rr-tab[data-tab="${mBtn.dataset.mobileTab}"]`)?.click();
        syncActiveTabChrome(mBtn.dataset.mobileTab);
      });
    }

    const mobDrawerBtn = $("mobile-topbar-drawer-btn");
    const collapsible = $("topbar-collapsible-actions");
    mobDrawerBtn?.addEventListener("click", () => {
      if (!collapsible) return;
      const open = collapsible.classList.toggle("is-open");
      mobDrawerBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
        const tag = (document.activeElement?.tagName || "").toLowerCase();
        if (tag === "input" || tag === "textarea") return;
        e.preventDefault();
        $("sidebar-collapse-btn")?.click();
      }
    });

    const topDensity = $("topbar-density-select");
    const setDensity = $("ui-density-select");
    if (topDensity) topDensity.value = document.documentElement.dataset.density || "compact";
    topDensity?.addEventListener("change", () => {
      const val = topDensity.value || "compact";
      document.documentElement.dataset.density = val;
      try { localStorage.setItem("rr-density", val); } catch (_) {}
      if (setDensity && setDensity.value !== val) {
        setDensity.value = val;
        setDensity.dispatchEvent(new Event("change", { bubbles: true }));
      }
    });

    const topTheme = $("topbar-theme-select");
    const setTheme = $("color-scheme-select");
    if (topTheme) topTheme.value = localStorage.getItem("color-scheme") || "light dark";
    topTheme?.addEventListener("change", () => {
      const val = topTheme.value || "light dark";
      const meta = document.querySelector('meta[name="color-scheme"]');
      if (meta) meta.content = val;
      try { localStorage.setItem("color-scheme", val); } catch (_) {}
      if (setTheme) {
        setTheme.value = val === "light dark" ? "system" : val;
        setTheme.dispatchEvent(new Event("change", { bubbles: true }));
      }
    });

    const confirmStopAll = (e) => {
      if (e.detail === 999) return;
      e.stopImmediatePropagation();
      e.preventDefault();
      const dlg = $("confirm-action-dialog");
      if (!dlg || typeof dlg.showModal !== "function") {
        fetch(rrUrl("/api/v1/engine/stop_all"), { method: "POST" });
        return;
      }
      if ($("confirm-dialog-title")) $("confirm-dialog-title").textContent = "Confirm Emergency Stop All?";
      if ($("confirm-dialog-body")) {
        $("confirm-dialog-body").textContent =
          "This will immediately halt all active scans, AI consultations, folder watchers, and child media subprocesses.";
      }
      if ($("confirm-extra-wrap")) $("confirm-extra-wrap").hidden = true;
      const onClose = () => {
        dlg.removeEventListener("close", onClose);
        if (dlg.returnValue === "confirm") fetch(rrUrl("/api/v1/engine/stop_all"), { method: "POST" });
      };
      dlg.addEventListener("close", onClose);
      dlg.showModal();
    };
    $("btn-stop-all")?.addEventListener("click", confirmStopAll, true);
    $("term-stop-all-btn")?.addEventListener("click", confirmStopAll, true);
  }

  let cachedDrives = [];

  function renderEnhancedDrives(drives) {
    if (!Array.isArray(drives)) return;
    cachedDrives = drives;
    const strip = $("drive-strip");
    if (strip) {
      strip.replaceChildren();
      for (const d of drives) {
        const card = document.createElement("div");
        card.className = "rr-drive-card";
        const usedPct = Number(d.used_pct || 0);
        const stateCls = !d.online || d.health === "crit" ? "is-critical" : d.health === "warn" ? "is-warning" : "";
        const rolesTxt = Array.isArray(d.roles) && d.roles.length ? d.roles.join("/") : d.is_network ? "NAS" : "Local";
        const barWidth = d.online ? Math.min(100, Math.max(3, usedPct)) : 100;
        const statusText = d.online ? `${escapeHtml(d.free_gb)} GB free` : "OFFLINE";
        card.innerHTML = `
          <div class="rr-drive-top">
            <strong>${escapeHtml(d.drive)} <span class="rr-drive-role">(${escapeHtml(rolesTxt)})</span></strong>
            <span>${statusText}</span>
          </div>
          <div class="rr-drive-bar-track">
            <div class="rr-drive-bar-fill ${stateCls}" style="width:${barWidth}%"></div>
          </div>
        `;
        card.addEventListener("click", openDrivesModal);
        strip.appendChild(card);
      }
    }
    const tbody = $("drives-modal-tbody");
    if (tbody) {
      tbody.replaceChildren();
      for (const d of drives) {
        const tr = document.createElement("tr");
        const freePct = d.online && d.total_gb > 0 ? Math.max(0, 100 - Number(d.used_pct || 0)).toFixed(1) : "0.0";
        const statusTxt = !d.online ? "OFFLINE" : d.health === "crit" ? "CRITICAL" : d.health === "warn" ? "WARNING" : "HEALTHY";
        const rolesTxt = Array.isArray(d.roles) && d.roles.length ? d.roles.join(", ") : "Media Volume";
        const mountText = escapeHtml(d.unc || d.mount || d.drive);
        const freeCell = d.online ? `${escapeHtml(d.free_gb)} GB` : "—";
        const totalCell = d.online ? `${escapeHtml(d.total_gb)} GB` : "—";
        const pctCell = d.online ? `${freePct}%` : "—";
        tr.innerHTML = `
          <th scope="row"><code>${escapeHtml(d.drive)}</code></th>
          <td>${mountText}</td>
          <td>${freeCell}</td>
          <td>${totalCell}</td>
          <td>${pctCell}</td>
          <td><span class="rr-pill ${d.online ? "rr-pill-ok" : "rr-pill-warn"}">${statusTxt}</span></td>
          <td>${escapeHtml(rolesTxt)}</td>
        `;
        tbody.appendChild(tr);
      }
    }
  }

  async function refreshDrivesNow() {
    try {
      const resp = await fetch(rrUrl("/api/v1/state"));
      const data = await resp.json();
      if (data?.telemetry?.drives) renderEnhancedDrives(data.telemetry.drives);
    } catch (_) {}
  }

  function openDrivesModal() {
    const dlg = $("drives-table-dialog");
    if (!dlg) return;
    if (!cachedDrives.length) refreshDrivesNow();
    if (typeof dlg.showModal === "function") dlg.showModal();
  }

  function initDrivesAndDialogFallbacks() {
    $("btn-open-drives-modal")?.addEventListener("click", openDrivesModal);
    $("btn-refresh-drives")?.addEventListener("click", refreshDrivesNow);
    setTimeout(refreshDrivesNow, 500);
    if (typeof HTMLDialogElement !== "undefined" && !("closedBy" in HTMLDialogElement.prototype)) {
      for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
        dialog.addEventListener("click", (event) => {
          if (event.target !== dialog) return;
          const r = dialog.getBoundingClientRect();
          if (event.clientY < r.top || event.clientY > r.bottom || event.clientX < r.left || event.clientX > r.right) {
            dialog.close();
          }
        });
      }
    }
  }

  function initStyledTooltipsAndUppercasePills() {
    const tip = $("rr-styled-tooltip");
    const titleEl = $("rr-tooltip-title");
    const hkEl = $("rr-tooltip-hotkey");
    const descEl = $("rr-tooltip-desc");
    if (!tip || !titleEl || !hkEl || !descEl) return;

    let timer = null;
    const parseRawTitle = (el) => {
      const raw = (el.getAttribute("data-rr-raw-title") || el.getAttribute("title") || "").trim();
      if (!raw) return null;
      if (el.hasAttribute("title")) {
        el.setAttribute("data-rr-raw-title", raw);
        el.removeAttribute("title");
      }
      const hkMatch = raw.match(/\[([^\]]+)\]|\((Ctrl\+[^)]+|Alt\+[^)]+|\?)\)/i);
      const hotkey = hkMatch ? hkMatch[1] || hkMatch[2] : "";
      const cleaned = raw.replace(/\s*(\[[^\]]+\]|\((?:Ctrl\+|Alt\+)[^)]+\)|\s*\(\?\))/, "").trim();
      const parts = cleaned.split(/:\s+|\s+—\s+|\s+-\s+/);
      const label = (el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 34);
      return {
        line1: parts.length > 1 ? parts[0] : label || "Action Control",
        line2: parts.length > 1 ? parts.slice(1).join(": ") : cleaned,
        hotkey,
      };
    };

    const showFor = (target) => {
      const info = parseRawTitle(target);
      if (!info) return;
      titleEl.textContent = info.line1;
      descEl.textContent = info.line2;
      hkEl.textContent = info.hotkey ? `[${info.hotkey}]` : "";
      hkEl.hidden = !info.hotkey;
      tip.hidden = false;
      const r = target.getBoundingClientRect();
      const tr = tip.getBoundingClientRect();
      let top = r.bottom + 8;
      if (top + tr.height > window.innerHeight - 8) top = Math.max(8, r.top - tr.height - 8);
      const left = Math.max(8, Math.min(window.innerWidth - tr.width - 8, r.left + r.width / 2 - tr.width / 2));
      tip.style.top = `${Math.round(top)}px`;
      tip.style.left = `${Math.round(left)}px`;
    };

    const hideTip = () => {
      if (timer) clearTimeout(timer);
      timer = null;
      tip.hidden = true;
    };

    document.addEventListener("pointerover", (e) => {
      const el = e.target?.closest?.("[title], [data-rr-raw-title]");
      if (!el) return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => showFor(el), 250);
    });
    document.addEventListener("pointerout", (e) => {
      if (e.target?.closest?.("[title], [data-rr-raw-title]")) hideTip();
    });
    document.addEventListener("scroll", hideTip, true);

    const upperIds = ["sse-label", "sched-status-pill", "ts-status-pill", "pin-status-pill", "drawer-activity-pill"];
    const normalizePills = () => {
      for (const id of upperIds) {
        const el = $(id);
        if (el && el.textContent && el.textContent !== el.textContent.toUpperCase()) {
          el.textContent = el.textContent.toUpperCase();
        }
      }
    };
    normalizePills();
    setInterval(normalizePills, 1500);
  }

  document.addEventListener("DOMContentLoaded", () => {
    window.addEventListener("resize", detectPresentationMode);
    initDockedTerminalParity();
    initNavigationAndTopbarParity();
    initDrivesAndDialogFallbacks();
    initStyledTooltipsAndUppercasePills();
  });

  window.RedroomShellParity = { detectPresentationMode, renderEnhancedDrives, refreshDrivesNow };
})();
