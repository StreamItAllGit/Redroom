/* @module: redroom.web.static.app
 * @purpose: Redroom v0.2.0 Sister-App Web Dashboard & Remote PWA Client (:5180 REST + SSE)
 * @depends-on: index.html, styles.css, subpath-base.js, shell-parity.js, library-parity.js
 * @exports: window.RedroomAppBridge
 */
(() => {
  "use strict";

  const MAX_RENDERED_LOGS = 600;
  const BASE_PREFIX = (typeof window.rrBasePrefix === "function" ? window.rrBasePrefix() : "") || "";
  const rrUrl = (p) => (typeof window.rrUrl === "function" ? window.rrUrl(p) : p);

  const state = {
    version: "0.2.0",
    auth: { authorized: false, is_localhost: false, pin_configured: false, mode: "checking" },
    config: {},
    queue: {
      items: [],
      counts: {
        total: 0,
        staged: 0,
        verified: 0,
        review_needed: 0,
        active: 0,
        queued: 0,
        session_promoted: 0,
        session_promoted_gb: 0,
      },
      batch_label: "Queue: Idle",
      scan_running: false,
      folder_solver_running: false,
      watcher_active: false,
      auto_promote: false,
      dry_run: false,
      processes_suspended: false,
      progress_text: "Ready.",
      progress_pct: 0,
      active_activity: null,
      tracks: {},
    },
    logs: [],
    seenLogKeys: new Set(),
    telemetry: { drives: [], sister_apps: [], cpu_pct: 0, ram_used_gb: 0, ram_total_gb: 0 },
    tools: [],
    autostart: { supported: false, enabled: false, path: "" },
    history: [],
    remote: null,
    scheduler: null,
    doctor: null,
    notifications: null,
    snapshots: [],
    activeTab: "dashboard",
    queueFilter: "all",
    queueSearch: "",
    queueSortCol: "",
    queueSortAsc: true,
    selectedQueueIds: new Set(),
    libFilter: "all",
    libSource: "all",
    libSearch: "",
    libSortCol: "date",
    libSortAsc: false,
    libPage: 1,
    libLimit: 100,
    libTotal: 0,
    libTotalPages: 1,
    libPromotedTotal: 0,
    libLibraryTotal: 0,
    libSearchTimer: null,
    logLevelFilter: "ALL",
    inlineTermHidden: false,
    inspectedId: "",
    lastInspectedPopulatedId: "",
    sse: null,
    sseConnected: false,
    sseReconnectTimer: null,
    fallbackPollTimer: null,
    syncInFlight: false,
    engineStopped: false,
    deferredInstallPrompt: null,
    fpTargetInputId: "",
    fpParentPath: "",
    fpCurrentPath: "",
    confirmResolver: null,
    viewer: {
      open: false,
      itemId: "",
      variant: "0",
      historyRel: "",
      info: null,
      startOffset: 0,
      audioIdx: 0,
      activeSubFilename: "",
      forceTranscode: false,
      isScrubbing: false,
      activeAndroidUrl: "",
      activeIosUrl: "",
      activeM3uUrl: "",
    },
  };

  const $ = (id) => document.getElementById(id);

  // -------------------------------------------------------------------------
  // Toast Notifications
  // -------------------------------------------------------------------------
  function showToast(message, tone = "info", durationMs = 3800) {
    const stack = $("toast-stack");
    if (!stack || !message) return;
    const el = document.createElement("div");
    const toneCls =
      tone === "ok" ? "rr-toast-ok" : tone === "warn" ? "rr-toast-warn" : tone === "err" ? "rr-toast-err" : "";
    el.className = toneCls ? `rr-toast ${toneCls}` : "rr-toast";
    el.textContent = String(message);
    stack.appendChild(el);
    window.setTimeout(() => {
      el.remove();
    }, durationMs);
  }

  // -------------------------------------------------------------------------
  // Native <dialog> Modals & Light-Dismiss Fallback (`dialog` / `light-dismiss-a-dialog`)
  // -------------------------------------------------------------------------
  function initDialogs() {
    // Mandatory pointer-coordinate fallback for browsers without native `<dialog closedby="any">`
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const outside = (e, dialog) => {
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
        let pressedOutside = false;
        dialog.addEventListener("pointerdown", (e) => {
          pressedOutside = outside(e, dialog);
        });
        dialog.addEventListener("pointerup", (e) => {
          if (pressedOutside && outside(e, dialog)) dialog.close();
        });
      }
    }

    // Security gate: prevent Esc dismissal on `#pin-unlock-dialog` when unauthorized
    const pinDialog = $("pin-unlock-dialog");
    if (pinDialog) {
      pinDialog.addEventListener("cancel", (e) => {
        if (!state.auth.authorized) {
          e.preventDefault();
          const errEl = $("unlock-error-msg");
          const pinInput = $("unlock-pin-field");
          if (errEl) {
            errEl.textContent = "Remote authentication is required before dismissing this dialog.";
            errEl.hidden = false;
            if (pinInput) pinInput.setAttribute("aria-describedby", "unlock-error-msg");
          }
        }
      });
      pinDialog.addEventListener("close", () => {
        pinDialog.returnValue = "";
      });
    }

    const pwaDialog = $("pwa-help-dialog");
    if (pwaDialog) {
      pwaDialog.addEventListener("close", () => {
        pwaDialog.returnValue = "";
      });
    }

    const confirmDialog = $("confirm-action-dialog");
    if (confirmDialog) {
      confirmDialog.addEventListener("close", () => {
        const outcome = confirmDialog.returnValue;
        // Mandatory reset so stale returnValue never leaks across subsequent Esc / backdrop dismissals
        confirmDialog.returnValue = "";
        const extraChecked = Boolean($("confirm-extra-check")?.checked);
        const resolver = state.confirmResolver;
        state.confirmResolver = null;
        if (resolver) {
          resolver({ confirmed: outcome === "confirm", extraChecked });
        }
      });
    }

    const fpDialog = $("folder-picker-dialog");
    if (fpDialog) {
      fpDialog.addEventListener("close", () => {
        const outcome = fpDialog.returnValue;
        fpDialog.returnValue = "";
        if (outcome === "select" && state.fpTargetInputId) {
          const chosen = ($("fp-current-path")?.value || state.fpCurrentPath || "").trim();
          const targetInput = $(state.fpTargetInputId);
          if (chosen && targetInput) {
            targetInput.value = chosen;
            savePathInput(state.fpTargetInputId);
          }
        }
      });
    }

    const viewerDialog = $("media-viewer-dialog");
    if (viewerDialog) {
      viewerDialog.addEventListener("close", () => {
        viewerDialog.returnValue = "";
        teardownMediaViewer();
      });
    }
  }

  function askConfirmation({
    title = "Confirm Action",
    body = "Are you sure you want to continue?",
    confirmLabel = "Confirm",
    confirmClass = "rr-btn rr-btn-danger",
    extraCheckboxLabel = "",
    extraCheckboxDefault = false,
  }) {
    const dlg = $("confirm-action-dialog");
    if (!dlg) return Promise.resolve({ confirmed: false, extraChecked: false });

    $("confirm-dialog-title").textContent = title;
    $("confirm-dialog-body").textContent = body;
    const okBtn = $("confirm-ok-btn");
    okBtn.textContent = confirmLabel;
    okBtn.className = confirmClass;

    const extraWrap = $("confirm-extra-wrap");
    const extraCheck = $("confirm-extra-check");
    const extraLbl = $("confirm-extra-label");
    if (extraCheckboxLabel) {
      extraLbl.textContent = extraCheckboxLabel;
      extraCheck.checked = Boolean(extraCheckboxDefault);
      extraWrap.hidden = false;
    } else {
      extraCheck.checked = false;
      extraWrap.hidden = true;
    }

    return new Promise((resolve) => {
      state.confirmResolver = resolve;
      dlg.returnValue = "";
      if (!dlg.open) dlg.showModal();
    });
  }

  // -------------------------------------------------------------------------
  // 3-State Color Scheme & UI Density (`dark-mode-toggle`)
  // -------------------------------------------------------------------------
  function updateSystemColorSchemeOptionLabel() {
    const opt = $("scheme-opt-system");
    if (!opt) return;
    const sysDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    opt.textContent = `System (Currently ${sysDark ? "dark" : "light"})`;
  }

  function syncColorSchemeControlFromStorage() {
    let stored = null;
    try {
      stored = localStorage.getItem("color-scheme");
    } catch (_) {
      stored = null;
    }
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) {
      meta.content = stored === "dark" || stored === "light" ? stored : "light dark";
    }
    const sel = $("color-scheme-select");
    if (sel) {
      sel.value = stored === "dark" || stored === "light" ? stored : "system";
    }
    updateSystemColorSchemeOptionLabel();
  }

  function applyColorSchemeSelection(choice) {
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (choice === "dark" || choice === "light") {
      if (meta) meta.content = choice;
      try {
        localStorage.setItem("color-scheme", choice);
      } catch (_) {}
    } else {
      if (meta) meta.content = "light dark";
      try {
        localStorage.removeItem("color-scheme");
      } catch (_) {}
    }
    syncColorSchemeControlFromStorage();
  }

  function applyDensity(density, persistServer = false) {
    const valid = density === "comfortable" || density === "touch" ? density : "compact";
    document.documentElement.dataset.density = valid;
    try {
      localStorage.setItem("rr-density", valid);
    } catch (_) {}
    const sel = $("ui-density-select");
    if (sel && sel.value !== valid) sel.value = valid;
    const topSel = $("topbar-density-select");
    if (topSel && topSel.value !== valid) topSel.value = valid;
    if (persistServer && state.auth.authorized) {
      updateServerConfig({ ui_density: valid });
    }
  }

  function initThemeAndDensity() {
    syncColorSchemeControlFromStorage();
    if (window.matchMedia) {
      // Update label ONLY — never clear stored preference when OS preference coincides
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      if (typeof mq.addEventListener === "function") {
        mq.addEventListener("change", updateSystemColorSchemeOptionLabel);
      }
    }
    window.addEventListener("storage", (e) => {
      if (e.key === "color-scheme" || e.key === null) syncColorSchemeControlFromStorage();
      if (e.key === "rr-density" && e.newValue) applyDensity(e.newValue, false);
    });

    $("color-scheme-select")?.addEventListener("change", (e) => {
      applyColorSchemeSelection(e.target.value);
    });
    $("ui-density-select")?.addEventListener("change", (e) => {
      applyDensity(e.target.value, true);
    });
  }

  // -------------------------------------------------------------------------
  // Service Worker & PWA Install Prompt
  // -------------------------------------------------------------------------
  function initPWA() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("./sw.js", { scope: "./" }).catch(() => {});
    }
    window.addEventListener("beforeinstallprompt", (e) => {
      e.preventDefault();
      state.deferredInstallPrompt = e;
    });
    $("pwa-install-btn")?.addEventListener("click", async () => {
      if (state.deferredInstallPrompt) {
        const promptEvt = state.deferredInstallPrompt;
        state.deferredInstallPrompt = null;
        try {
          await promptEvt.prompt();
          return;
        } catch (_) {}
      }
      const dlg = $("pwa-help-dialog");
      if (dlg && !dlg.open) dlg.showModal();
    });
  }

  // -------------------------------------------------------------------------
  // Fetch Helper & Auth Gate
  // -------------------------------------------------------------------------
  async function apiFetch(path, options = {}) {
    const targetUrl = rrUrl(path);
    const opts = {
      credentials: "same-origin",
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
      ...options,
    };
    const resp = await fetch(targetUrl, opts);
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    if (resp.status === 401 && path !== "/api/v1/auth/unlock" && targetUrl !== rrUrl("/api/v1/auth/unlock")) {
      state.auth = data.auth || { authorized: false, pin_configured: true };
      closeSSE();
      openPinUnlockModal();
      throw new Error(data.error || "Authentication required");
    }
    return { status: resp.status, ok: resp.ok && data.ok !== false, data };
  }

  function openPinUnlockModal() {
    const dlg = $("pin-unlock-dialog");
    if (!dlg) return;
    const errEl = $("unlock-error-msg");
    if (errEl) {
      errEl.hidden = true;
      errEl.textContent = "";
    }
    if (!dlg.open) dlg.showModal();
    $("unlock-pin-field")?.focus();
  }

  async function bootstrapAuth() {
    try {
      const { data } = await apiFetch("/api/v1/auth/status");
      if (data.version) {
        state.version = data.version;
        const vp = $("version-pill");
        if (vp) vp.textContent = `v${data.version}`;
      }
      state.auth = data.auth || { authorized: false };
      if (!state.auth.authorized) {
        openPinUnlockModal();
        return;
      }
      const dlg = $("pin-unlock-dialog");
      if (dlg && dlg.open) dlg.close();
      await loadFullState();
      connectSSE();
      startFallbackSyncLoop();
    } catch (err) {
      state.sseConnected = false;
      setSSEStatus(false, "Offline");
      showToast(`Unable to reach Redroom Engine: ${err.message}`, "err");
      startFallbackSyncLoop();
      scheduleSSEReconnect(3500);
    }
  }

  // -------------------------------------------------------------------------
  // Server State & Real-Time SSE Stream
  // -------------------------------------------------------------------------
  function setSSEStatus(online, labelText) {
    const pill = $("sse-pill");
    const lbl = $("sse-label");
    if (pill) pill.classList.toggle("is-offline", !online);
    if (lbl) lbl.textContent = labelText || (online ? "Live" : "Reconnecting");
  }

  function closeSSE() {
    if (state.sseReconnectTimer) {
      window.clearTimeout(state.sseReconnectTimer);
      state.sseReconnectTimer = null;
    }
    if (state.sse) {
      state.sse.close();
      state.sse = null;
    }
    state.sseConnected = false;
  }

  function scheduleSSEReconnect(delayMs = 3000) {
    if (state.engineStopped || state.sseReconnectTimer) return;
    if (state.sse) {
      try {
        state.sse.close();
      } catch (_) {}
      state.sse = null;
    }
    state.sseConnected = false;
    state.sseReconnectTimer = window.setTimeout(async () => {
      state.sseReconnectTimer = null;
      if (state.engineStopped) return;
      await syncStateQuietly();
      if (state.auth?.authorized !== false) {
        connectSSE();
      } else {
        scheduleSSEReconnect(4000);
      }
    }, delayMs);
  }

  function isEngineBusy() {
    const q = state.queue || {};
    if (q.scan_running || q.folder_solver_running) return true;
    if (q.active_activity && q.active_activity.busy) return true;
    if (Array.isArray(q.items) && q.items.some((it) => it.consulting || it.promoting || it.state === "processing")) {
      return true;
    }
    return false;
  }

  async function syncStateQuietly() {
    if (state.engineStopped || state.syncInFlight) return;
    state.syncInFlight = true;
    try {
      await loadFullState();
    } catch (_) {
      // Quiet background sync; SSE status handles offline indicator.
    } finally {
      state.syncInFlight = false;
    }
  }

  function startFallbackSyncLoop() {
    if (state.fallbackPollTimer) return;
    let tickCount = 0;
    state.fallbackPollTimer = window.setInterval(() => {
      if (state.engineStopped || document.hidden) return;
      tickCount += 1;
      if (!state.sseConnected || isEngineBusy() || tickCount % 5 === 0) {
        syncStateQuietly();
      }
    }, 2200);
  }

  function connectSSE() {
    closeSSE();
    if (!window.EventSource || state.engineStopped) return;

    const es = new EventSource(rrUrl("/api/v1/events"));
    state.sse = es;

    es.onopen = () => {
      state.sseConnected = true;
      setSSEStatus(true, "Live");
    };

    es.onerror = () => {
      state.sseConnected = false;
      setSSEStatus(false, "Reconnecting");
      scheduleSSEReconnect(3000);
    };

    es.addEventListener("snapshot", (e) => {
      try {
        const snap = JSON.parse(e.data);
        state.sseConnected = true;
        setSSEStatus(true, "Live");
        if (snap.version) {
          state.version = snap.version;
          const vp = $("version-pill");
          if (vp) vp.textContent = `v${snap.version}`;
        }
        if (snap.config) applyServerConfig(snap.config);
        if (Array.isArray(snap.logs)) mergeLogsFromServer(snap.logs);
        if (snap.queue) applyQueuePayload(snap.queue);
      } catch (_) {}
    });

    es.addEventListener("queue_update", (e) => {
      try {
        applyQueuePayload(JSON.parse(e.data));
      } catch (_) {}
    });

    es.addEventListener("progress", (e) => {
      try {
        const p = JSON.parse(e.data);
        if (p.tracks) {
          state.queue.tracks = p.tracks;
        }
        state.queue.progress_text = p.text ?? state.queue.progress_text;
        state.queue.progress_pct = Number(p.pct ?? state.queue.progress_pct);
        if (p.batch_label !== undefined) state.queue.batch_label = p.batch_label;
        if (p.scan_running !== undefined) state.queue.scan_running = Boolean(p.scan_running);
        if (p.folder_solver_running !== undefined) state.queue.folder_solver_running = Boolean(p.folder_solver_running);
        if (p.watcher_active !== undefined) state.queue.watcher_active = Boolean(p.watcher_active);
        if (p.active_activity !== undefined) state.queue.active_activity = p.active_activity;
        renderProgressAndGlobalControls();
      } catch (_) {}
    });

    es.addEventListener("library_progress", (e) => {
      try {
        const p = JSON.parse(e.data);
        const progressContainer = $("lib-progress-container");
        const progressLabel = $("lib-progress-label");
        const progressBar = $("lib-progress-bar");
        const progressPct = $("lib-progress-pct");
        if (!progressContainer) return;

        if (p.active) {
          progressContainer.hidden = false;
          if (progressLabel && p.text) progressLabel.textContent = p.text;
          const pctVal = Math.max(0, Math.min(100, Number(p.pct || 0)));
          if (progressBar) {
            progressBar.classList.remove("rr-progress-indeterminate");
            progressBar.style.width = `${pctVal}%`;
            progressBar.setAttribute("aria-valuenow", String(Math.round(pctVal)));
          }
          if (progressPct) progressPct.textContent = `${Math.round(pctVal)}%`;
        } else {
          if (progressBar) {
            progressBar.style.width = "100%";
            progressBar.setAttribute("aria-valuenow", "100");
          }
          if (progressPct) progressPct.textContent = "100%";
          if (progressLabel && p.text) progressLabel.textContent = p.text;
          setTimeout(() => {
            if (progressContainer) progressContainer.hidden = true;
          }, 450);
        }
      } catch (_) {}
    });

    es.addEventListener("log", (e) => {
      try {
        appendLogEntry(JSON.parse(e.data));
      } catch (_) {}
    });

    es.addEventListener("telemetry", (e) => {
      try {
        state.telemetry = JSON.parse(e.data);
        renderTelemetry();
      } catch (_) {}
    });

    es.addEventListener("config_updated", (e) => {
      try {
        applyServerConfig(JSON.parse(e.data));
      } catch (_) {}
    });

    es.addEventListener("schedule_updated", (e) => {
      try {
        state.scheduler = JSON.parse(e.data);
        renderSchedules();
      } catch (_) {}
    });

    es.addEventListener("shutdown", () => {
      state.engineStopped = true;
      closeSSE();
      setSSEStatus(false, "Stopped");
      try {
        window.close();
      } catch (_) {}
    });
  }

  async function loadFullState() {
    const { ok, data } = await apiFetch("/api/v1/state");
    if (!ok) return;
    if (data.version) {
      state.version = data.version;
      const vp = $("version-pill");
      if (vp) vp.textContent = `v${data.version}`;
    }
    if (data.auth) state.auth = data.auth;
    if (data.autostart) {
      state.autostart = data.autostart;
      const asToggle = $("autostart-toggle");
      if (asToggle) {
        asToggle.checked = Boolean(data.autostart.enabled);
        asToggle.disabled = !data.autostart.supported;
      }
    }
    if (data.tools) {
      state.tools = data.tools;
      renderToolHealth();
    }
    if (data.telemetry) {
      state.telemetry = data.telemetry;
      renderTelemetry();
    }
    if (data.config) applyServerConfig(data.config);
    if (data.scheduler) {
      state.scheduler = data.scheduler;
      renderSchedules();
    }
    if (data.notifications) {
      state.notifications = data.notifications;
      syncNotificationsFormFromState();
    }
    if (Array.isArray(data.logs)) {
      mergeLogsFromServer(data.logs);
    }
    if (data.queue) applyQueuePayload(data.queue);
    checkCoexistenceStatus();
    if (!state._initialLibraryLoaded) {
      state._initialLibraryLoaded = true;
      loadHistory(1, false);
    }
  }

  async function checkCoexistenceStatus() {
    if (window.RedroomLibraryParity?.checkCoexistenceStatus) {
      return window.RedroomLibraryParity.checkCoexistenceStatus();
    }
  }

  // -------------------------------------------------------------------------
  // Rendering: Top Command Bar, Drive Strip, Sister Apps & KPIs
  // -------------------------------------------------------------------------
  function renderTelemetry() {
    const t = state.telemetry || {};
    if (window.RedroomShellParity?.renderEnhancedDrives && Array.isArray(t.drives)) {
      window.RedroomShellParity.renderEnhancedDrives(t.drives);
    }

    // Host KPI card
    const kpiHost = $("kpi-host");
    const kpiHostSub = $("kpi-host-sub");
    const counts = state.queue.counts || {};
    if (kpiHost) kpiHost.textContent = `${t.cpu_pct ?? 0}% CPU`;
    if (kpiHostSub) {
      kpiHostSub.textContent = `RAM ${t.ram_used_gb ?? 0}/${t.ram_total_gb ?? 0} GB • ${counts.session_promoted ?? 0} promoted`;
    }
  }

  function applyServerConfig(cfg) {
    state.config = cfg || {};
    const setIfUnfocused = (id, val) => {
      const el = $(id);
      if (el && document.activeElement !== el && val !== undefined && val !== null) {
        el.value = String(val);
      }
    };

    setIfUnfocused("cfg-source-dir", cfg.source_dir);
    setIfUnfocused("cfg-processed-dir", cfg.processed_dir);
    setIfUnfocused("cfg-scratch-dir", cfg.scratch_dir);
    setIfUnfocused("cfg-subtitles", cfg.subtitle_mode || "full");
    setIfUnfocused("cfg-priority", cfg.process_priority_name || "high");
    setIfUnfocused("set-process-priority", cfg.process_priority_name || "high");
    setIfUnfocused("set-multipart-mode", cfg.multipart_handling_mode || cfg.multipartHandlingMode || "merge");
    setIfUnfocused("set-subtitle-delivery-mode", cfg.subtitle_delivery_mode || cfg.subtitleDeliveryMode || "both");
    setIfUnfocused("set-tv-ordering-source", cfg.tv_episode_ordering_source || cfg.tvEpisodeOrderingSource || "tvdb_aired");
    setIfUnfocused("cfg-ai-mode", cfg.ai_escalation_mode || "tiered");

    const setCheck = (id, val) => {
      const el = $(id);
      if (el) el.checked = Boolean(val);
    };
    setCheck("cfg-deep-scan", cfg.deep_scan);
    setCheck("cfg-asr-fallback", cfg.enable_asr_fallback);
    setCheck("cfg-auto-split", cfg.enable_auto_split);
    setCheck("cfg-keep-source", cfg.keep_source_on_promote);
    setCheck("cfg-verify-promotions", cfg.verify_promotions !== false);
    setCheck("cfg-tier4-auto", cfg.enable_tier4_auto);
    setCheck("set-tier4-auto", cfg.enable_tier4_auto);
    setCheck("set-write-hash-sidecars", cfg.write_hash_sidecars_on_promote !== false);
    setCheck("set-auto-align-sisters", cfg.auto_align_with_sister_apps);
    setCheck("autopromote-toggle", cfg.auto_promote_default);
    setCheck("dryrun-toggle", cfg.dry_run);

    const aiModeSelect = $("cfg-ai-mode");
    const tieredOpt = aiModeSelect?.querySelector('option[value="tiered"]');
    if (tieredOpt) {
      tieredOpt.textContent = cfg.enable_tier4_auto ? "Tiered AI (1→4 Auto)" : "Tiered AI (1→3)";
    }

    // Threshold pills
    const curThresh = Number(cfg.confidence_threshold ?? 0.98);
    for (const btn of document.querySelectorAll("#threshold-pills .rr-seg-btn")) {
      const tVal = Number(btn.dataset.threshold || 0);
      btn.classList.toggle("is-active", Math.abs(tVal - curThresh) < 0.006);
    }
    const threshSub = $("kpi-threshold-sub");
    if (threshSub) threshSub.textContent = `Threshold: ${cfg.confidence_threshold_pct ?? Math.round(curThresh * 100)}%`;

    // Settings tab inputs
    setIfUnfocused("set-stall-timeout", Math.round(Number(cfg.stall_timeout_seconds ?? 90)));
    setIfUnfocused("set-stability-sec", Number(cfg.file_stability_seconds ?? 15));
    setIfUnfocused("set-movie-tol", Math.round(Number(cfg.movie_runtime_tolerance_pct ?? 0.15) * 100));
    setIfUnfocused("set-tv-tol", Math.round(Number(cfg.tv_runtime_tolerance_pct ?? 0.12) * 100));
    setIfUnfocused("set-local-openai-url", cfg.ai_local_openai_url || "");
    setIfUnfocused("set-local-model-name", cfg.ai_local_model_name || "gemma3");
    setIfUnfocused("set-agy-cli-path", cfg.antigravity_cli_path || "");
    const libsList = Array.isArray(cfg.media_libraries) ? cfg.media_libraries : [];
    setIfUnfocused("cfg-media-libraries", libsList.join("\n"));

    const hints = cfg.maskedKeyHint || {};
    const tmdbInput = $("set-tmdb-key");
    if (tmdbInput && !tmdbInput.value) {
      tmdbInput.placeholder = (cfg.hasTmdbApiKey ?? cfg.has_tmdb_key)
        ? `Configured (${hints.tmdbApiKey || "hidden"})`
        : "Enter TMDB API Key";
    }
    const gemInput = $("set-gemini-key");
    if (gemInput && !gemInput.value) {
      gemInput.placeholder = (cfg.hasGeminiApiKey ?? cfg.has_gemini_key)
        ? `Configured (${hints.geminiApiKey || "hidden"} — paste to replace)`
        : "Paste Gemini API Key (or set GEMINI_API_KEY in .env)";
    }

    renderAiRuntimeStatus(cfg);
    renderForensicToolRegistry(cfg);

    if (cfg.ui_density && !localStorage.getItem("rr-density")) {
      applyDensity(cfg.ui_density, false);
    }

    const pinPill = $("pin-status-pill");
    if (pinPill) {
      pinPill.textContent = cfg.pin_configured ? "🔐 PIN Protected" : "Open LAN / Tailscale";
      pinPill.className = cfg.pin_configured ? "rr-pill rr-pill-ok" : "rr-pill rr-pill-warn";
    }
  }

  function renderAiRuntimeStatus(cfg) {
    const rt = cfg?.ai_runtime || {};
    const ready = Boolean(rt.ready ?? cfg?.has_gemini_key);
    const pill = $("ai-status-pill");
    if (pill) {
      const label = rt.pill_label || (ready ? "AI Ready • Gemini" : "AI Key Needed");
      pill.textContent = ready ? `🧠 ${label}` : `⚠️ ${label}`;
      pill.className = ready
        ? "rr-pill rr-pill-ok rr-pill-btn"
        : "rr-pill rr-pill-warn rr-pill-btn";
      pill.title = rt.detail || (ready ? "Antigravity AI Engine Ready (click for settings)" : "Click to configure Gemini API Key or Local LLM");
    }

    const summaryBox = $("ai-runtime-summary");
    if (summaryBox) {
      const statusTitle = rt.status_label || (ready ? "Antigravity SDK Ready" : "Offline 0-Token Heuristics (No Live AI Key Configured)");
      const harnessInfo = rt.localharness_exists
        ? `SDK Harness: ${rt.localharness_path}`
        : "SDK Harness: google-antigravity not detected";
      const cliInfo = rt.agy_cli_found
        ? `Standalone CLI: ${rt.agy_cli_path}`
        : "Standalone 'agy' CLI: not installed (using Python SDK localharness.exe)";
      summaryBox.textContent = `${ready ? "✅" : "⚠️"} ${statusTitle} — ${rt.detail || ""} [${harnessInfo} • ${cliInfo}]`;
    }
  }

  function renderProgressAndGlobalControls() {
    const q = state.queue;
    const counts = q.counts || {};

    const watcherEl = $("watcher-toggle");
    if (watcherEl) watcherEl.checked = Boolean(q.watcher_active);

    const autoPromEl = $("autopromote-toggle");
    if (autoPromEl) autoPromEl.checked = Boolean(q.auto_promote);

    const dryRunEl = $("dryrun-toggle");
    if (dryRunEl) dryRunEl.checked = Boolean(q.dry_run ?? state.config.dry_run);

    const suspendBtn = $("btn-suspend-procs");
    if (suspendBtn) {
      const susp = Boolean(q.processes_suspended);
      suspendBtn.textContent = susp ? "▶️ Resume Procs" : "⏸️ Suspend Procs";
      suspendBtn.className = susp ? "rr-btn rr-btn-success" : "rr-btn rr-btn-secondary";
    }

    const scanBtn = $("scan-btn");
    const cancelBtn = $("cancel-btn");
    const anyConsulting = Array.isArray(q.items) && q.items.some((it) => Boolean(it.consulting));
    if (scanBtn) scanBtn.disabled = Boolean(q.scan_running || q.folder_solver_running);
    if (cancelBtn) cancelBtn.hidden = !(q.scan_running || q.folder_solver_running || anyConsulting);

    const solveBtn = $("solve-folder-btn");
    const tier4FolderBtn = $("tier4-folder-btn");
    const revCount = Number(counts.review_needed || 0);
    const aiBusy = Boolean(q.folder_solver_running || q.scan_running);
    if (solveBtn) {
      solveBtn.disabled = aiBusy || revCount === 0;
      solveBtn.textContent = q.folder_solver_running
        ? "🧠 Solving Folder..."
        : revCount > 0
          ? `🧠 Solve Folder with AI (${revCount})`
          : "🧠 Solve Folder with AI";
    }
    if (tier4FolderBtn) {
      tier4FolderBtn.disabled = aiBusy || revCount === 0;
      tier4FolderBtn.textContent = q.folder_solver_running
        ? "🔬 Deep Scanning..."
        : revCount > 0
          ? `🔬 Tier 4 Deep Scan (${revCount})`
          : "🔬 Tier 4 Deep Scan";
    }

    const promoteAllBtn = $("promote-all-btn");
    const verCount = Number(counts.verified || 0);
    if (promoteAllBtn) {
      promoteAllBtn.disabled = verCount === 0;
      promoteAllBtn.textContent = `✅ Promote Verified (${verCount})`;
    }

    // Primary Progress Strip (Pipeline / Solver / Fallback)
    const pText = $("progress-text");
    const bSum = $("batch-summary");
    const pWrap = $("progress-bar-wrap");
    const pFill = $("progress-fill");

    const tracks = q.tracks || {};
    const pipelineTrack = tracks.pipeline;
    const solverTrack = tracks.solver;
    const promoTrack = tracks.promotion;

    let displayProgText = q.progress_text || "Ready.";
    let displayProgPct = Number(q.progress_pct || 0);
    let displayBatchLabel = q.batch_label || "Queue: Idle";

    if (pipelineTrack && pipelineTrack.active) {
      displayProgText = pipelineTrack.text || displayProgText;
      displayProgPct = Number(pipelineTrack.pct ?? displayProgPct);
      displayBatchLabel = pipelineTrack.batch_label || "Processing Pipeline";
    } else if (solverTrack && solverTrack.active) {
      displayProgText = solverTrack.text || displayProgText;
      displayProgPct = Number(solverTrack.pct ?? displayProgPct);
      displayBatchLabel = solverTrack.batch_label || "AI Solver Active";
    }

    const pct = Math.max(0, Math.min(100, displayProgPct));
    if (pText) pText.textContent = displayProgText;
    if (bSum) bSum.textContent = displayBatchLabel;
    if (pWrap) pWrap.setAttribute("aria-valuenow", String(Math.round(pct)));
    if (pFill) pFill.style.width = `${pct}%`;

    // Secondary Promotion Transfer Strip
    const promoStrip = $("promo-progress-strip");
    const promoText = $("promo-progress-text");
    const promoSum = $("promo-batch-summary");
    const promoWrap = $("promo-bar-wrap");
    const promoFill = $("promo-fill");

    if (promoStrip) {
      if (promoTrack && promoTrack.active) {
        promoStrip.hidden = false;
        promoStrip.classList.add("is-active");
        if (promoText) promoText.textContent = promoTrack.text || "Promoting items...";
        if (promoSum) {
          const sp = promoTrack.speed_str ? ` • ${promoTrack.speed_str}` : "";
          promoSum.textContent = `${promoTrack.batch_label || "Active Transfer"}${sp}`;
        }
        const promoPct = Math.max(0, Math.min(100, Number(promoTrack.pct || 0)));
        if (promoWrap) promoWrap.setAttribute("aria-valuenow", String(Math.round(promoPct)));
        if (promoFill) promoFill.style.width = `${promoPct}%`;
      } else {
        if (!promoStrip.hidden) {
          promoStrip.classList.remove("is-active");
          if (state._promoHideTimer) clearTimeout(state._promoHideTimer);
          state._promoHideTimer = setTimeout(() => {
            if (!state.queue.tracks?.promotion?.active && promoStrip) {
              promoStrip.hidden = true;
            }
          }, 450);
        }
      }
    }

    // Footer & KPIs
    const footerStatus = $("footer-status");
    if (footerStatus) {
      const modeStr = q.processes_suspended
        ? "⏸️ Child Media Processes Suspended"
        : q.folder_solver_running
          ? "Folder AI Solver Active..."
          : anyConsulting
            ? "AI Consultation Active..."
            : q.scan_running
              ? "Scanning & Staging..."
              : q.watcher_active
                ? "Auto Watcher Active"
                : "Redroom Engine Ready (Watcher OFF)";
      footerStatus.textContent = modeStr;
    }
    renderTerminalActivityBanner();
    const footerSess = $("footer-session");
    if (footerSess) {
      footerSess.textContent = `Session: ${counts.session_promoted ?? 0} promoted (${(counts.session_promoted_gb ?? 0).toFixed(2)} GB)`;
    }

    const kpiStaged = $("kpi-staged");
    const kpiQueueSub = $("kpi-queue-sub");
    const kpiVerified = $("kpi-verified");
    const kpiReview = $("kpi-review");
    if (kpiStaged) kpiStaged.textContent = String(counts.staged ?? 0);
    if (kpiQueueSub) kpiQueueSub.textContent = `${counts.active ?? 0} active • ${counts.queued ?? 0} queued`;
    if (kpiVerified) kpiVerified.textContent = String(counts.verified ?? 0);
    if (kpiReview) kpiReview.textContent = String(counts.review_needed ?? 0);

    const badgeQ = $("tab-badge-queue");
    if (badgeQ) badgeQ.textContent = String(counts.total ?? 0);

    const badgeRev = $("tab-badge-review");
    if (badgeRev) {
      const revN = Number(counts.review_needed || 0);
      badgeRev.textContent = String(revN);
      badgeRev.hidden = revN === 0;
    }
  }

  function applyQueuePayload(qPayload) {
    if (!qPayload) return;
    state.queue = { ...state.queue, ...qPayload };
    renderProgressAndGlobalControls();
    renderTelemetry();
    renderQueueTable();
    syncInspectorSelect();
    if (state.activeTab === "inspector") {
      renderInspectorDetail();
    }
  }

  // -------------------------------------------------------------------------
  // Rendering: Queue & Staging Table (`responsive-table` compliant)
  // -------------------------------------------------------------------------
  function itemMatchesQueueFilter(item) {
    const f = state.queueFilter;
    if (f === "verified" && !(item.state === "staged" && item.is_verified)) return false;
    if (f === "review" && !(item.state === "staged" && !item.is_verified)) return false;
    if (f === "active" && !["processing", "queued"].includes(item.state)) return false;

    const q = state.queueSearch.trim().toLowerCase();
    if (!q) return true;
    const hay = [
      item.display_title,
      item.source_name,
      item.canonical_stem,
      item.title,
      item.episode_title,
      item.stage_text,
      item.method,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  }

  function stageToneClass(item) {
    if (item.state === "failed") return "rr-stage-badge rr-stage-err";
    if (item.state === "processing") return "rr-stage-badge rr-stage-info";
    if (item.state === "staged") {
      if ((item.collision_type === "same_edition" || item.collision_type === "cross_edition") && !item.conflict_resolution) {
        return "rr-stage-badge rr-stage-warn";
      }
      return item.is_verified ? "rr-stage-badge rr-stage-ok" : "rr-stage-badge rr-stage-warn";
    }
    return "rr-stage-badge";
  }

  async function handleQueueNextItem(item) {
    try {
      const { ok, data } = await apiFetch(`/api/v1/items/${encodeURIComponent(item.id)}/queue-next`, {
        method: "POST",
      });
      if (ok) {
        showToast(`⏫ Moved "${item.display_title || item.source_name}" to front of queue`, "ok", 2600);
        syncStateQuietly();
      } else {
        showToast(data.error || "Could not prioritize queued item", "warn");
      }
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  function renderQueueTable() {
    const tbody = $("queue-tbody");
    const emptyBox = $("queue-empty");
    const tableWrap = tbody?.closest(".table-wrapper");
    if (!tbody) return;

    const items = (state.queue.items || []).filter(itemMatchesQueueFilter);
    if (state.queueSortCol) {
      const col = state.queueSortCol;
      const dir = state.queueSortAsc ? 1 : -1;
      items.sort((a, b) => {
        if (col === "confidence") {
          return ((a.confidence_pct || 0) - (b.confidence_pct || 0)) * dir;
        }
        if (col === "status") {
          return String(a.stage_text || a.state || "").localeCompare(String(b.stage_text || b.state || "")) * dir;
        }
        if (col === "subtitles") {
          return String(a.subtitles_badge || "").localeCompare(String(b.subtitles_badge || "")) * dir;
        }
        return String(a.display_title || a.source_name || "").localeCompare(String(b.display_title || b.source_name || "")) * dir;
      });
    }
    tbody.replaceChildren();

    if (items.length === 0) {
      if (tableWrap) tableWrap.hidden = true;
      if (emptyBox) emptyBox.hidden = false;
      return;
    }
    if (tableWrap) tableWrap.hidden = false;
    if (emptyBox) emptyBox.hidden = true;

    const frag = document.createDocumentFragment();

    for (const item of items) {
      const tr = document.createElement("tr");
      if (item.state === "processing") tr.classList.add("is-processing");

      // Column 0: Bulk-Select Checkbox
      const tdCheck = document.createElement("td");
      tdCheck.className = "rr-col-check";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.className = "rr-row-check";
      chk.dataset.itemId = item.id;
      chk.checked = state.selectedQueueIds.has(item.id);
      chk.setAttribute("aria-label", `Select ${item.display_title || item.source_name}`);
      chk.addEventListener("change", () => {
        if (chk.checked) state.selectedQueueIds.add(item.id);
        else state.selectedQueueIds.delete(item.id);
      });
      tdCheck.appendChild(chk);
      tr.appendChild(tdCheck);

      // Column 1: Sticky Row Header (<th scope="row">)
      const th = document.createElement("th");
      th.scope = "row";
      const primary = document.createElement("span");
      primary.className = "rr-row-primary";
      primary.textContent = item.display_title || item.source_name;
      th.appendChild(primary);

      const subParts = [];
      if (item.source_name && item.source_name !== item.display_title) subParts.push(item.source_name);
      if (Array.isArray(item.additional_sources) && item.additional_sources.length > 0) {
        subParts.push(`🔗 Stitched (+${item.additional_sources.join(", ")})`);
      }
      if (item.is_split_child) subParts.push("✂️ Split Segment");
      if (item.extra_category) subParts.push(`🎞️ ${item.extra_category}`);
      if (item.part_num) subParts.push(`pt${item.part_num}`);
      if (item.size_gb) subParts.push(`${item.size_gb} GB`);
      if (item.runtime_min) subParts.push(`${item.runtime_min}m`);
      if (item.is_dual_staged) subParts.push(`Split (${1 + (item.secondary_count || 0)} eps)`);
      if (item.collision_type === "same_edition") subParts.push("⚠️ Existing Same-Edition Master");
      else if (item.collision_type === "cross_edition") subParts.push("📀 Existing Other Edition");
      if (subParts.length) {
        const sub = document.createElement("span");
        sub.className = "rr-row-sub";
        sub.textContent = subParts.join(" • ");
        th.appendChild(sub);
      }
      tr.appendChild(th);

      // Column 2: Pipeline Status / Stage
      const tdStage = document.createElement("td");
      const stageSpan = document.createElement("span");
      stageSpan.className = stageToneClass(item);
      stageSpan.textContent = item.consulting ? "🤖 Consulting AI..." : item.stage_text || item.state;
      tdStage.appendChild(stageSpan);
      if (item.error_reason) {
        const errSub = document.createElement("span");
        errSub.className = "rr-row-sub";
        errSub.textContent = item.error_reason;
        tdStage.appendChild(errSub);
      }
      tr.appendChild(tdStage);

      // Column 3: Confidence & Evidence
      const tdConf = document.createElement("td");
      if (item.state === "staged") {
        const cTop = document.createElement("span");
        cTop.className = "rr-row-primary";
        cTop.textContent = `${item.confidence_pct}% (${item.is_verified ? "Verified" : "Review"})`;
        tdConf.appendChild(cTop);
        const ev = item.evidence_summary || item.method || "";
        if (ev) {
          const cSub = document.createElement("span");
          cSub.className = "rr-row-sub";
          cSub.textContent = ev.length > 140 ? `${ev.slice(0, 140)}...` : ev;
          cSub.title = `${item.method || ""}${item.evidence_summary ? ` | ${item.evidence_summary}` : ""}`;
          tdConf.appendChild(cSub);
        }
      } else {
        tdConf.textContent = item.confidence_preview || "—";
      }
      tr.appendChild(tdConf);

      // Column 4: Subtitle Suite
      const tdSubs = document.createElement("td");
      const subBadge = document.createElement("span");
      subBadge.textContent = item.subtitles_badge || "None";
      if (item.subtitles_generated?.length) {
        subBadge.title = item.subtitles_generated.join(", ");
      }
      tdSubs.appendChild(subBadge);
      if (item.asr_fallback_used) {
        const asrTag = document.createElement("span");
        asrTag.className = "rr-row-sub";
        asrTag.textContent = "🎙️ Whisper ASR";
        tdSubs.appendChild(asrTag);
      }
      tr.appendChild(tdSubs);

      // Column 5: Actions
      const tdAct = document.createElement("td");
      const actRow = document.createElement("div");
      actRow.className = "rr-row-actions";

      if (item.state === "queued") {
        const nextBtn = document.createElement("button");
        nextBtn.type = "button";
        nextBtn.className = "rr-btn rr-btn-primary rr-btn-sm";
        nextBtn.textContent = "⏫ Next";
        nextBtn.title = "Promote this queued item to the front of the processing queue";
        nextBtn.addEventListener("click", () => handleQueueNextItem(item));
        actRow.appendChild(nextBtn);
      }

      if (item.state === "staged" || item.source_exists) {
        const prevBtn = document.createElement("button");
        prevBtn.type = "button";
        prevBtn.className = "rr-btn rr-btn-secondary rr-btn-sm";
        prevBtn.textContent = "🎬 Preview";
        prevBtn.title = "Preview video with auto-imported sidecar subtitles or launch on this device";
        prevBtn.addEventListener("click", () =>
          openMediaViewer({ itemId: item.id, variant: item.state === "staged" ? "0" : "source" })
        );
        actRow.appendChild(prevBtn);
      }

      if (item.state === "staged") {
        if (item.part_num) {
          const stitchBtn = document.createElement("button");
          stitchBtn.type = "button";
          stitchBtn.className = "rr-btn rr-btn-secondary rr-btn-sm";
          stitchBtn.textContent = "🔗 Stitch Parts Now";
          stitchBtn.title = "Losslessly stitch split pt1..ptN parts for this episode/movie in staging";
          stitchBtn.addEventListener("click", async () => {
            stitchBtn.disabled = true;
            try {
              const { ok, data } = await apiFetch("/api/v1/staging/multipart/stitch", {
                method: "POST",
                body: JSON.stringify({ group_key: item.id }),
              });
              if (ok) {
                showToast(`🔗 Stitched ${data.stitched_groups || 0} multi-part group(s)`, "ok");
                await loadFullState();
              }
            } finally {
              stitchBtn.disabled = false;
            }
          });
          actRow.appendChild(stitchBtn);
        }

        const inspBtn = document.createElement("button");
        inspBtn.type = "button";
        inspBtn.className = item.is_verified ? "rr-btn rr-btn-secondary rr-btn-sm" : "rr-btn rr-btn-primary rr-btn-sm";
        inspBtn.textContent = item.is_verified ? "Inspect" : "Inspect / Match";
        inspBtn.addEventListener("click", () => openItemInInspector(item.id));
        actRow.appendChild(inspBtn);

        if (!item.is_verified) {
          const aiBtn = document.createElement("button");
          aiBtn.type = "button";
          aiBtn.className = "rr-btn rr-btn-secondary rr-btn-sm";
          aiBtn.disabled = Boolean(item.consulting);
          aiBtn.textContent = item.consulting
            ? "AI..."
            : item.is_playall
              ? "✂️ AI Split"
              : "🤖 Consult AI";
          aiBtn.title = item.is_playall
            ? "Analyze Play-All compilation with AI Split Solver to detect episode boundaries or inspect track identity"
            : "Run Tiered Antigravity AI (dialogue, chapters, audio ASR, vision frames & TMDB research)";
          aiBtn.addEventListener("click", () => handleConsultItem(item, false));
          actRow.appendChild(aiBtn);

          const t4Btn = document.createElement("button");
          t4Btn.type = "button";
          t4Btn.className = "rr-btn rr-btn-secondary rr-btn-tier4 rr-btn-sm";
          t4Btn.disabled = Boolean(item.consulting);
          t4Btn.textContent = item.consulting ? "🔬..." : "🔬 Tier 4";
          t4Btn.title =
            "Run Uncapped Tier 4 Sandboxed Deep Forensics (contact sheets, pathed media tools, commentary ASR, MakeMKV playlist forensics & embedded subtitle OCR) until certainty meets or exceeds threshold";
          t4Btn.addEventListener("click", () => handleConsultItem(item, true));
          actRow.appendChild(t4Btn);
        } else {
          const recheckBtn = document.createElement("button");
          recheckBtn.type = "button";
          recheckBtn.className = "rr-btn rr-btn-ghost rr-btn-sm";
          recheckBtn.disabled = Boolean(item.consulting);
          recheckBtn.textContent = item.consulting ? "AI..." : "🤖 Re-Check";
          recheckBtn.title = "Run an explicit live AI verification check on this item and stream full diagnostics to the engine log";
          recheckBtn.addEventListener("click", () => handleConsultItem(item, false));
          actRow.appendChild(recheckBtn);
        }

        if (!item.is_playall) {
          const hasCollision = item.collision_type === "same_edition" || item.collision_type === "cross_edition";
          if (hasCollision) {
            const keepBtn = document.createElement("button");
            keepBtn.type = "button";
            keepBtn.className = "rr-btn rr-btn-success rr-btn-sm";
            keepBtn.textContent = "✨ Keep Both";
            keepBtn.title = "Coexist side-by-side in library folder with edition-disambiguated filename & subtitle sidecars";
            keepBtn.addEventListener("click", () => handleResolveConflict(item, "keep_both", true));
            actRow.appendChild(keepBtn);

            const repBtn = document.createElement("button");
            repBtn.type = "button";
            repBtn.className = "rr-btn rr-btn-danger rr-btn-sm";
            repBtn.textContent = "♻️ Replace";
            repBtn.title = "Promote new master and purge superseded MKV + companion .mp4 transcode + stale .srt sidecars";
            repBtn.addEventListener("click", () => handleResolveConflict(item, "replace", true));
            actRow.appendChild(repBtn);

            const skipBtn = document.createElement("button");
            skipBtn.type = "button";
            skipBtn.className = "rr-btn rr-btn-ghost rr-btn-sm";
            skipBtn.textContent = "⏭️ Skip";
            skipBtn.title = "Skip promotion and remove from staging (preserves raw source MKV rip)";
            skipBtn.addEventListener("click", () => handleResolveConflict(item, "skip", false));
            actRow.appendChild(skipBtn);
          } else {
            const promBtn = document.createElement("button");
            promBtn.type = "button";
            promBtn.className = item.is_verified ? "rr-btn rr-btn-success rr-btn-sm" : "rr-btn rr-btn-ghost rr-btn-sm";
            promBtn.textContent = item.is_verified ? "Promote" : "Force Promote";
            promBtn.addEventListener("click", () => handlePromoteItem(item));
            actRow.appendChild(promBtn);
          }
        }
      }

      if (item.state !== "processing") {
        const remBtn = document.createElement("button");
        remBtn.type = "button";
        remBtn.className = "rr-btn rr-btn-ghost rr-btn-sm";
        remBtn.textContent = "Remove";
        remBtn.addEventListener("click", () => handleRemoveItem(item));
        actRow.appendChild(remBtn);
      }

      tdAct.appendChild(actRow);
      tr.appendChild(tdAct);
      frag.appendChild(tr);
    }

    tbody.appendChild(frag);
  }

  // -------------------------------------------------------------------------
  // Item & Folder AI Actions (Consult AI, Solve Folder, Promote, Remove, Override)
  // -------------------------------------------------------------------------
  async function handleConsultItem(item, tier4Unleashed = false) {
    item.consulting = true;
    renderProgressAndGlobalControls();
    renderQueueTable();
    if (state.activeTab === "inspector") renderInspectorDetail();
    try {
      const { ok, data } = await apiFetch(`/api/v1/items/${encodeURIComponent(item.id)}/consult`, {
        method: "POST",
        body: JSON.stringify({
          wait: false,
          force_split: Boolean(item.is_playall && !tier4Unleashed),
          tier4_unleashed: Boolean(tier4Unleashed),
          force_recheck: true,
        }),
      });
      if (ok) {
        showToast(
          tier4Unleashed
            ? `🔬 Launched Uncapped Tier 4 Deep Forensics on ${item.source_name}...`
            : item.is_playall
              ? `Running AI Split Solver on ${item.source_name}...`
              : item.is_verified
                ? `Re-checking verified item ${item.source_name} with AI...`
                : `Consulting Tiered AI for ${item.source_name}...`,
          "info",
          tier4Unleashed ? 4400 : 3800
        );
        window.setTimeout(() => syncStateQuietly(), 350);
      } else {
        item.consulting = false;
        renderProgressAndGlobalControls();
        renderQueueTable();
        if (state.activeTab === "inspector") renderInspectorDetail();
        showToast(data.error || "Consultation could not start.", "err");
      }
    } catch (err) {
      item.consulting = false;
      renderProgressAndGlobalControls();
      renderQueueTable();
      if (state.activeTab === "inspector") renderInspectorDetail();
      showToast(err.message, "err");
    }
  }

  async function handleSolveFolder(btnEl, tier4Unleashed = false) {
    if (btnEl) btnEl.disabled = true;
    try {
      const { ok, data } = await apiFetch("/api/v1/ai/solve-folder", {
        method: "POST",
        body: JSON.stringify({ wait: false, tier4_unleashed: Boolean(tier4Unleashed) }),
      });
      if (ok) {
        if (data.started === false) {
          showToast(data.message || "All non-redundant staged items are already verified.", "info", 3500);
          renderProgressAndGlobalControls();
          return;
        }
        state.queue.folder_solver_running = true;
        renderProgressAndGlobalControls();
        showToast(
          tier4Unleashed
            ? "🔬 Started Uncapped Tier 4 Deep Scan on unresolved items (already-verified items skipped)..."
            : "Started holistic Folder AI Solver on unresolved items (already-verified items skipped)...",
          "info",
          4500
        );
        window.setTimeout(() => syncStateQuietly(), 400);
      } else {
        showToast(data.error || "Folder AI Solver could not start.", "warn");
        renderProgressAndGlobalControls();
      }
    } catch (err) {
      showToast(err.message, "err");
      renderProgressAndGlobalControls();
    }
  }

  async function handleResolveConflict(item, resolution, promoteNow = true) {
    if (resolution === "replace") {
      const existingList = (item.existing_masters || [])
        .map((m) => m.mkv_name || m.mkv_path || "existing master")
        .join(", ");
      const { confirmed } = await askConfirmation({
        title: "Replace Existing Library Master?",
        body: `This will promote "${item.display_title}" and permanently purge the superseded master (${existingList}) along with its companion .mp4 transcode and stale .srt sidecar files.`,
        confirmLabel: "♻️ Replace & Purge Old Master",
        confirmClass: "rr-btn rr-btn-danger",
      });
      if (!confirmed) return;
    }

    try {
      const { ok, data } = await apiFetch(`/api/v1/items/${encodeURIComponent(item.id)}/resolve-conflict`, {
        method: "POST",
        body: JSON.stringify({ resolution, promote_now: Boolean(promoteNow) }),
      });
      if (ok) {
        if (data.skipped) {
          showToast(`Skipped ${item.display_title} (removed from staging, raw rip preserved)`, "info");
        } else if (data.promoted) {
          const purgedN = Array.isArray(data.purged_replaced_files) ? data.purged_replaced_files.length : 0;
          showToast(
            purgedN > 0
              ? `Promoted ${data.promoted} & purged ${purgedN} superseded master/MP4/SRT file(s)`
              : `Promoted ${data.promoted} (${resolution === "keep_both" ? "coexisting side-by-side" : "resolved"})`,
            "ok",
            4200
          );
        } else {
          showToast(`Set collision resolution for ${item.display_title} -> ${resolution}`, "ok");
        }
        await loadFullState();
      } else {
        showToast(data.error || "Could not resolve master collision.", "err");
      }
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  async function handlePromoteItem(item) {
    const hasCollision = item.collision_type === "same_edition" || item.collision_type === "cross_edition";
    if (hasCollision && !item.conflict_resolution) {
      openItemInInspector(item.id);
      showToast(
        `Existing master detected (${item.collision_type === "same_edition" ? "Same Edition" : "Other Edition"}) — choose Keep Both, Replace, or Skip in Match Inspector.`,
        "warn",
        4800
      );
      return;
    }
    if (!item.is_verified) {
      const { confirmed } = await askConfirmation({
        title: "Force Promote Unverified Item?",
        body: `"${item.display_title}" is currently at ${item.confidence_pct}% confidence (below threshold). Force promote to Processed anyway?`,
        confirmLabel: "Force Promote",
        confirmClass: "rr-btn rr-btn-success",
      });
      if (!confirmed) return;
    }
    try {
      const { ok, data } = await apiFetch(`/api/v1/items/${encodeURIComponent(item.id)}/promote`, {
        method: "POST",
        body: JSON.stringify({
          force: true,
          ...(item.conflict_resolution ? { conflict_resolution: item.conflict_resolution } : {}),
        }),
      });
      if (ok) {
        showToast(`Promoted ${data.promoted || item.display_title}`, "ok");
      } else {
        showToast(data.error || "Promotion failed.", "err");
      }
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  async function handleRemoveItem(item) {
    const extraLabel = item.source_exists
      ? `Also permanently delete raw source rip (${item.source_name})`
      : "";
    const bodyMsg = item.is_playall
      ? `"${item.source_name}" is a held Play-All compilation track. Removing clears its staging folder while keeping your individual C1..Cn episode tracks untouched.`
      : `Remove "${item.source_name}" from the staging queue? By default, your raw source MKV in Rips is preserved.`;

    const { confirmed, extraChecked } = await askConfirmation({
      title: "Remove from Staging Queue",
      body: bodyMsg,
      confirmLabel: extraLabel ? "Remove" : "Remove Staging",
      confirmClass: "rr-btn rr-btn-danger",
      extraCheckboxLabel: extraLabel,
      extraCheckboxDefault: false,
    });
    if (!confirmed) return;

    try {
      const { ok, data } = await apiFetch(`/api/v1/items/${encodeURIComponent(item.id)}/remove`, {
        method: "POST",
        body: JSON.stringify({ delete_source: Boolean(extraChecked) }),
      });
      if (ok) {
        showToast(
          data.source_deleted
            ? `Removed staging & deleted raw source ${data.removed}`
            : `Removed ${data.removed} from staging (raw rip preserved)`,
          "ok"
        );
      } else {
        showToast(data.error || "Remove failed.", "err");
      }
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  async function applyManualOverride(itemId, payload) {
    try {
      const { ok, data } = await apiFetch(`/api/v1/items/${encodeURIComponent(itemId)}/override`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (ok) {
        showToast(`Matched & restaged -> ${data.item?.canonical_stem || "100% Verified"}`, "ok");
        await loadFullState();
      } else {
        showToast(data.error || "Manual override failed.", "err");
      }
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  // -------------------------------------------------------------------------
  // Tab 2: Match Inspector & Manual Override
  // -------------------------------------------------------------------------
  function getStagedItems() {
    return (state.queue.items || []).filter((it) => it.state === "staged");
  }

  function syncInspectorSelect() {
    const sel = $("inspector-select");
    if (!sel) return;
    const staged = getStagedItems();
    const prevId = state.inspectedId;

    sel.replaceChildren();
    if (staged.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No staged items available";
      sel.appendChild(opt);
      state.inspectedId = "";
      return;
    }

    for (const it of staged) {
      const opt = document.createElement("option");
      opt.value = it.id;
      const statusTag = it.is_verified ? `✅ ${it.confidence_pct}%` : `⚠️ ${it.confidence_pct}%`;
      opt.textContent = `[${statusTag}] ${it.source_name} → ${it.canonical_stem || it.display_title}`;
      sel.appendChild(opt);
    }

    const stillExists = staged.some((it) => it.id === prevId);
    if (stillExists) {
      state.inspectedId = prevId;
    } else {
      const firstUnverified = staged.find((it) => !it.is_verified);
      state.inspectedId = (firstUnverified || staged[0]).id;
    }
    sel.value = state.inspectedId;
  }

  function openItemInInspector(itemId) {
    state.inspectedId = itemId;
    state.lastInspectedPopulatedId = "";
    switchTab("inspector");
    syncInspectorSelect();
    renderInspectorDetail();
  }

  function renderInspectorCollisionBanner(item) {
    const banner = $("insp-collision-banner");
    if (!banner) return;
    banner.replaceChildren();
    const cType = item?.collision_type || "none";
    if (!item || (cType !== "same_edition" && cType !== "cross_edition")) {
      banner.hidden = true;
      return;
    }

    banner.hidden = false;
    const titleEl = document.createElement("strong");
    titleEl.textContent =
      cType === "same_edition"
        ? "⚠️ Duplicate Master Detected (Same Edition Exists in Library)"
        : "📀 Existing Master Detected (Different Edition Exists in Library)";
    banner.appendChild(titleEl);

    const descEl = document.createElement("p");
    descEl.className = "rr-muted";
    const masters = Array.isArray(item.existing_masters) ? item.existing_masters : [];
    const summaryParts = masters.map((m) => {
      const mp4Count = Array.isArray(m.companion_mp4_paths) ? m.companion_mp4_paths.length : 0;
      const srtCount = Array.isArray(m.companion_srt_paths) ? m.companion_srt_paths.length : 0;
      return `${m.mkv_path || m.mkv_name} [Edition: ${m.edition_tag || "Original"} • ${mp4Count} MP4 transcode(s) • ${srtCount} SRT sidecar(s)]`;
    });
    descEl.textContent =
      summaryParts.length > 0
        ? `Found in configured media libraries: ${summaryParts.join(" | ")}`
        : "Found matching title/episode in configured media libraries.";
    banner.appendChild(descEl);

    const btnRow = document.createElement("div");
    btnRow.className = "rr-btn-row";

    const keepBtn = document.createElement("button");
    keepBtn.type = "button";
    keepBtn.className = "rr-btn rr-btn-success";
    keepBtn.textContent = "✨ Keep Both (Coexist Side-by-Side)";
    keepBtn.addEventListener("click", () => handleResolveConflict(item, "keep_both", true));

    const replaceBtn = document.createElement("button");
    replaceBtn.type = "button";
    replaceBtn.className = "rr-btn rr-btn-danger";
    replaceBtn.textContent = "♻️ Replace (Purge Older MKV + MP4/SRT)";
    replaceBtn.addEventListener("click", () => handleResolveConflict(item, "replace", true));

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className = "rr-btn rr-btn-secondary";
    skipBtn.textContent = "⏭️ Skip (Remove from Staging)";
    skipBtn.addEventListener("click", () => handleResolveConflict(item, "skip", false));

    btnRow.append(keepBtn, replaceBtn, skipBtn);
    banner.appendChild(btnRow);
  }

  function renderInspectorDetail() {
    const emptyEl = $("inspector-empty");
    const contentEl = $("inspector-content");
    const item = getStagedItems().find((it) => it.id === state.inspectedId);

    renderInspectorCollisionBanner(item);

    const prevBtn = $("insp-preview-btn");
    const consultBtn = $("insp-consult-btn");
    const tier4Btn = $("insp-tier4-btn");
    const promBtn = $("insp-promote-btn");
    const remBtn = $("insp-remove-btn");

    if (!item) {
      if (emptyEl) emptyEl.hidden = false;
      if (contentEl) contentEl.hidden = true;
      if (prevBtn) prevBtn.disabled = true;
      if (consultBtn) consultBtn.disabled = true;
      if (tier4Btn) tier4Btn.disabled = true;
      if (promBtn) promBtn.disabled = true;
      if (remBtn) remBtn.disabled = true;
      return;
    }

    if (emptyEl) emptyEl.hidden = true;
    if (contentEl) contentEl.hidden = false;
    if (prevBtn) prevBtn.disabled = false;
    if (consultBtn) {
      consultBtn.disabled = Boolean(item.consulting);
      consultBtn.textContent = item.consulting
        ? "🤖 Consulting AI..."
        : item.is_playall
          ? "✂️ Run AI Split Solver"
          : item.is_verified
            ? "🤖 Re-Check with AI"
            : "🤖 Consult Tiered AI";
    }
    if (tier4Btn) {
      tier4Btn.disabled = Boolean(item.consulting);
      tier4Btn.textContent = item.consulting ? "🔬 Tier 4 Running..." : "🔬 Tier 4 Uncapped";
    }
    if (promBtn) promBtn.disabled = Boolean(item.is_playall);
    if (remBtn) remBtn.disabled = false;

    $("insp-title").textContent = item.canonical_stem || item.display_title;
    const badge = $("insp-badge");
    badge.textContent = `${item.confidence_pct}% • ${item.stage_text}`;
    badge.className = item.is_verified ? "rr-pill rr-pill-ok" : "rr-pill rr-pill-warn";

    // Metadata DL
    const dl = $("insp-meta-list");
    dl.replaceChildren();
    let epTag = "Feature Film";
    if (item.extra_category) {
      epTag = `${item.extra_category} • ${item.episode_title || item.title}`;
    } else if (!item.is_movie && item.season_num !== null && item.episode_num !== null) {
      const endSuffix =
        item.episode_end_num && item.episode_end_num > item.episode_num
          ? `-E${String(item.episode_end_num).padStart(2, "0")}`
          : "";
      const partSuffix = item.part_num ? ` (pt${item.part_num})` : "";
      epTag = `S${String(item.season_num).padStart(2, "0")}E${String(item.episode_num).padStart(2, "0")}${endSuffix}${partSuffix} — ${item.episode_title || ""}`;
    }
    const srcDisplay =
      Array.isArray(item.additional_sources) && item.additional_sources.length > 0
        ? `${item.source_name} + ${item.additional_sources.join(" + ")}`
        : item.source_name;
    const pairs = [
      ["Source File(s)", srcDisplay],
      ["Target Folder", item.canonical_folder_path || "—"],
      ["Target File Name", item.target_filename || (item.canonical_stem ? `${item.canonical_stem}.mkv` : "—")],
      ["Format / Episode", `${item.is_movie ? "Movie" : "TV"} • ${epTag}`],
      ["Runtime & Size", `${item.runtime_min} min • ${item.size_gb} GB`],
      ["Resolution Method", item.method || "—"],
      ["TMDB / TVDB ID", `TMDB: ${item.tmdb_id ?? "—"} • TVDB: ${item.tvdb_id ?? "—"}`],
    ];
    for (const [k, v] of pairs) {
      const wrap = document.createElement("div");
      const dt = document.createElement("dt");
      dt.textContent = k;
      const dd = document.createElement("dd");
      dd.textContent = String(v || "—");
      wrap.append(dt, dd);
      dl.appendChild(wrap);
    }

    // Confidence Breakdown Bars
    const factorsEl = $("insp-factors");
    factorsEl.replaceChildren();
    const bd = item.confidence_breakdown;
    const rows = bd
      ? [
          ["Runtime Fit", bd.runtime_score],
          ["Title / Name Match", bd.name_score],
          [`Dialogue (${bd.dialogue_stage || "opening"})`, bd.dialogue_score],
          ["Disc / Track Sequence", bd.sequence_score],
          ["Final Confidence", bd.final_score ?? item.confidence],
        ]
      : [["Final Confidence", item.confidence]];

    for (const [lbl, val] of rows) {
      const pct = Math.max(0, Math.min(100, Math.round(Number(val || 0) * 100)));
      const row = document.createElement("div");
      row.className = "rr-factor-row";
      const nameSpan = document.createElement("span");
      nameSpan.textContent = lbl;
      const bar = document.createElement("div");
      bar.className = "rr-factor-bar";
      const fill = document.createElement("div");
      fill.className = "rr-factor-fill";
      fill.style.width = `${pct}%`;
      bar.appendChild(fill);
      const valSpan = document.createElement("strong");
      valSpan.textContent = `${pct}%`;
      row.append(nameSpan, bar, valSpan);
      factorsEl.appendChild(row);
    }
    if (bd?.escalation_reasoning) {
      const note = document.createElement("div");
      note.className = "rr-notice-box";
      note.textContent = `Reasoning: ${bd.escalation_reasoning}`;
      factorsEl.appendChild(note);
    }

    // Subtitle chips + Dialogue samples
    const subsList = $("insp-subs-list");
    subsList.replaceChildren();
    const genSubs = item.subtitles_generated || [];
    if (genSubs.length === 0) {
      const pill = document.createElement("span");
      pill.className = "rr-pill";
      pill.textContent = "No sidecar SRTs generated";
      subsList.appendChild(pill);
    } else {
      for (const sName of genSubs) {
        const pill = document.createElement("span");
        pill.className = "rr-pill rr-pill-ok";
        pill.textContent = sName;
        subsList.appendChild(pill);
      }
    }

    const dlgGrid = $("insp-dialogue-windows");
    dlgGrid.replaceChildren();
    const samples = item.dialogue_samples || {};
    const sampleKeys = Object.keys(samples).filter((k) => String(samples[k] || "").trim());
    if (sampleKeys.length === 0) {
      const p = document.createElement("p");
      p.className = "rr-muted";
      p.textContent = "No dialogue excerpt required or extracted (e.g. Fast-Path Name + Runtime match or held Play-All).";
      dlgGrid.appendChild(p);
    } else {
      for (const winName of sampleKeys) {
        const box = document.createElement("div");
        box.className = "rr-dialogue-box";
        const st = document.createElement("strong");
        st.textContent = `${winName} Window`;
        const p = document.createElement("p");
        p.textContent = String(samples[winName]);
        box.append(st, p);
        dlgGrid.appendChild(box);
      }
    }

    // Pipeline Ranked Candidates
    const rankedList = $("insp-ranked-list");
    rankedList.replaceChildren();
    const ranked = item.candidates_ranked || [];
    if (ranked.length === 0) {
      const p = document.createElement("p");
      p.className = "rr-muted";
      p.textContent = "No pipeline candidate list cached on this item — use TMDB Search below to match any Movie or TV Episode.";
      rankedList.appendChild(p);
    } else {
      for (const cand of ranked) {
        rankedList.appendChild(buildCandidateCard(item, cand));
      }
    }

    // Pre-populate TMDB search & Custom Override forms once per newly selected item
    if (state.lastInspectedPopulatedId !== item.id) {
      state.lastInspectedPopulatedId = item.id;
      const mType = item.is_movie ? "movie" : "tv";
      $("tmdb-type").value = mType;
      $("tmdb-query").value = item.title && item.title !== "Unknown" ? item.title : "";
      $("tmdb-season").value = String(item.season_num ?? 1);
      $("tmdb-year").value = item.year ? String(item.year) : "";
      $("tmdb-season").disabled = mType === "movie";
      $("tmdb-results").replaceChildren();

      $("ov-type").value = mType;
      $("ov-title").value = item.title && item.title !== "Unknown" ? item.title : "";
      $("ov-year").value = String(item.year || 2000);
      $("ov-season").value = String(item.season_num ?? 1);
      $("ov-episode").value = String(item.episode_num ?? 1);
      $("ov-episode-title").value = item.episode_title || "";
      $("ov-source-type").value = item.source_type || "BR";
      $("ov-edition").value = item.edition_tag || "";
      syncCustomOverrideFieldVisibility();
    }
  }

  function buildCandidateCard(item, cand) {
    const card = document.createElement("div");
    card.className = cand.ai_recommended ? "rr-cand-card rr-cand-ai" : "rr-cand-card";

    const info = document.createElement("div");
    const isMov = Boolean(cand.is_movie);
    if (cand.ai_recommended) {
      const aiPill = document.createElement("span");
      aiPill.className = "rr-pill rr-pill-ok";
      aiPill.style.marginRight = "6px";
      aiPill.textContent = "🧠 AI Suggestion";
      info.appendChild(aiPill);
    }
    const titleEl = document.createElement("strong");
    if (isMov) {
      titleEl.textContent = `${cand.title || "Movie"} (${cand.year || "—"})`;
    } else {
      const sNum = cand.season_number ?? cand.season_num ?? item.season_num ?? 1;
      const eNum = cand.episode_number ?? cand.episode_num ?? 0;
      const epName = cand.episode_title || cand.name || cand.title || `Episode ${eNum}`;
      const showTitle = cand.show_title || item.title || "Show";
      titleEl.textContent = `${showTitle} — S${String(sNum).padStart(2, "0")}E${String(eNum).padStart(2, "0")} — ${epName}`;
    }
    info.appendChild(titleEl);

    const metaBits = [];
    const rt = cand.runtime_min || cand.runtime || cand.expected_min || 0;
    if (rt) metaBits.push(`${rt} min`);
    const rawScore = cand.score ?? cand.composite;
    if (rawScore !== undefined) metaBits.push(`Score: ${Math.round(Number(rawScore) * 100)}%`);
    if (cand.overview) {
      const ov = String(cand.overview);
      metaBits.push(ov.length > 110 ? `${ov.slice(0, 107)}...` : ov);
    }
    if (metaBits.length) {
      const meta = document.createElement("div");
      meta.className = "rr-cand-meta";
      meta.textContent = metaBits.join(" • ");
      info.appendChild(meta);
    }

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rr-btn rr-btn-success rr-btn-sm";
    btn.textContent = cand.ai_recommended ? "🧠 Match & Restage" : "Match & Restage";
    btn.addEventListener("click", () => {
      if (isMov) {
        applyManualOverride(item.id, {
          is_movie: true,
          title: cand.title || item.title,
          year: cand.year || item.year || 2000,
          tmdb_id: cand.tmdb_id || cand.id || item.tmdb_id,
          source_type: item.source_type || "BR",
          edition_tag: item.edition_tag || "",
        });
      } else {
        const sNum = cand.season_number ?? cand.season_num ?? item.season_num ?? 1;
        const eNum = cand.episode_number ?? cand.episode_num ?? 1;
        applyManualOverride(item.id, {
          is_movie: false,
          title: cand.show_title || item.title,
          year: cand.show_year || cand.year || item.year || 2000,
          season_num: sNum,
          episode_num: eNum,
          episode_title: cand.episode_title || cand.name || cand.title || `Episode ${eNum}`,
          tmdb_id: cand.show_tmdb_id || cand.tmdb_id || item.tmdb_id,
          tvdb_id: cand.tvdb_id || item.tvdb_id,
          source_type: item.source_type || "BR",
          edition_tag: item.edition_tag || "",
        });
      }
    });

    card.append(info, btn);
    return card;
  }

  function syncCustomOverrideFieldVisibility() {
    const isMov = $("ov-type")?.value === "movie";
    for (const id of ["ov-season-wrap", "ov-ep-wrap", "ov-eptitle-wrap"]) {
      const el = $(id);
      if (el) el.hidden = isMov;
    }
  }

  // -------------------------------------------------------------------------
  // Dual-Mode Path Inputs & Folder Picker Modal
  // -------------------------------------------------------------------------
  function markUnsavedState(dirty) {
    const el = $("footer-save-state");
    if (el) el.textContent = dirty ? "Unsaved path edit..." : "All settings saved";
  }

  async function updateServerConfig(patch) {
    try {
      const { ok, data } = await apiFetch("/api/v1/config", {
        method: "POST",
        body: JSON.stringify(patch),
      });
      if (ok && data.config) {
        applyServerConfig(data.config);
        markUnsavedState(false);
        if (patch && (patch.forensic_tool_paths || patch.remove_forensic_tools)) {
          loadFullState().catch(() => {});
        }
        return true;
      }
      if (!ok && data?.error) {
        showToast(data.error, "err", 4800);
      }
    } catch (err) {
      showToast(`Failed to save setting: ${err.message}`, "err");
    }
    return false;
  }

  async function savePathInput(inputId) {
    const map = {
      "cfg-source-dir": "source_dir",
      "cfg-processed-dir": "processed_dir",
      "cfg-scratch-dir": "scratch_dir",
    };
    const key = map[inputId];
    const el = $(inputId);
    if (!key || !el) return;
    const val = el.value.trim();
    if (!val) return;
    const saved = await updateServerConfig({ [key]: val });
    if (saved) showToast(`Updated ${key.replace("_dir", "")} path`, "ok", 2200);
  }

  async function saveAllDirtyPaths() {
    const patch = {};
    const src = $("cfg-source-dir")?.value.trim();
    const proc = $("cfg-processed-dir")?.value.trim();
    const scr = $("cfg-scratch-dir")?.value.trim();
    if (src && src !== state.config.source_dir) patch.source_dir = src;
    if (proc && proc !== state.config.processed_dir) patch.processed_dir = proc;
    if (scr && scr !== state.config.scratch_dir) patch.scratch_dir = scr;
    if (Object.keys(patch).length > 0) {
      await updateServerConfig(patch);
    }
  }

  async function handleBrowseClick(targetInputId, mode) {
    const targetEl = $(targetInputId);
    const currentPath = targetEl?.value.trim() || "";

    if (mode === "auto" && state.auth.is_localhost) {
      try {
        const { ok, data } = await apiFetch("/api/v1/fs/pick-native", {
          method: "POST",
          body: JSON.stringify({
            initial_dir: currentPath,
            title: `Select Folder (${targetInputId.replace("cfg-", "")}) — Redroom`,
          }),
        });
        if (ok) {
          if (data.selected && targetEl) {
            targetEl.value = data.selected;
            await savePathInput(targetInputId);
          }
          return;
        }
      } catch (_) {}
    }
    await openRemoteFolderPicker(targetInputId, currentPath);
  }

  async function openRemoteFolderPicker(targetInputId, startPath) {
    state.fpTargetInputId = targetInputId;
    const dlg = $("folder-picker-dialog");
    if (!dlg) return;
    await loadFolderPickerDirectory(startPath || "");
    dlg.returnValue = "";
    if (!dlg.open) dlg.showModal();
  }

  async function loadFolderPickerDirectory(dirPath) {
    const listEl = $("fp-entries");
    const pathInput = $("fp-current-path");
    const selectBtn = $("fp-select-btn");
    if (!listEl) return;

    try {
      const { ok, data } = await apiFetch(`/api/v1/fs/browse?path=${encodeURIComponent(dirPath || "")}`);
      if (!ok) return;
      state.fpCurrentPath = data.current_path || "";
      state.fpParentPath = data.parent_path || "";
      if (pathInput) pathInput.value = state.fpCurrentPath;
      if (selectBtn) selectBtn.disabled = !state.fpCurrentPath;

      listEl.replaceChildren();
      if (data.error) {
        const errDiv = document.createElement("div");
        errDiv.className = "rr-empty-state";
        errDiv.textContent = data.error;
        listEl.appendChild(errDiv);
        return;
      }

      const entries = data.entries || [];
      if (entries.length === 0) {
        const empty = document.createElement("div");
        empty.className = "rr-empty-state";
        empty.textContent = "No subdirectories inside this folder.";
        listEl.appendChild(empty);
        return;
      }

      for (const ent of entries) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "rr-fp-row";
        btn.disabled = ent.online === false;
        btn.textContent = `${ent.is_drive ? "🖴" : "📁"} ${ent.name}`;
        btn.addEventListener("click", () => {
          loadFolderPickerDirectory(ent.path);
        });
        listEl.appendChild(btn);
      }
    } catch (err) {
      showToast(`Directory browse failed: ${err.message}`, "err");
    }
  }

  // -------------------------------------------------------------------------
  // Terminals (Inline Split-View + Global Ctrl+` Drawer + Resizing + Live Activity)
  // -------------------------------------------------------------------------
  function computeLogKey(entry) {
    if (!entry) return "";
    if (entry.id !== undefined && entry.id !== null) return `id:${entry.id}`;
    return `txt:${entry.ts || ""}|${entry.level || "INFO"}|${entry.text || ""}`;
  }

  function createLogLineNode(entry) {
    const div = document.createElement("div");
    div.className = `rr-log-line rr-log-${entry.level || "INFO"}`;
    const ts = document.createElement("span");
    ts.className = "rr-log-ts";
    ts.textContent = `[${entry.ts}] `;
    const txt = document.createElement("span");
    txt.textContent = entry.text;
    div.append(ts, txt);
    return div;
  }

  function logMatchesFilter(entry) {
    if (state.logLevelFilter === "ALL") return true;
    return (entry.level || "INFO") === state.logLevelFilter;
  }

  function updateLogCountLabel() {
    const txt = `${state.logs.length} lines`;
    const cnt1 = $("inline-log-count");
    const cnt2 = $("drawer-log-count");
    if (cnt1) cnt1.textContent = txt;
    if (cnt2) cnt2.textContent = txt;
  }

  function renderTerminalActivityBanner() {
    const q = state.queue || {};
    const act = q.active_activity || null;
    const anyConsulting = Array.isArray(q.items) && q.items.some((it) => Boolean(it.consulting));
    const busy = Boolean(
      (act && act.busy) || q.scan_running || q.folder_solver_running || anyConsulting
    );
    let label = "";
    if (act && act.headline) {
      label = act.headline;
      if (Array.isArray(act.subprocesses) && act.subprocesses.length > 0) {
        const procTags = act.subprocesses
          .map((sp) => `${sp.exe}${sp.detail ? ` (${sp.detail})` : ""} ${Number(sp.elapsed_sec || 0).toFixed(1)}s`)
          .join(" • ");
        label = `${label} — ⚡ ${procTags}`;
      }
    } else if (anyConsulting) {
      label = "AI Consultation Active...";
    } else if (q.folder_solver_running) {
      label = q.progress_text || "Holistic Folder AI Solver running...";
    } else if (q.scan_running) {
      label = q.progress_text || "Scanning & Staging...";
    } else {
      label = q.watcher_active ? "Idle • Auto Watcher Active" : "Idle • Watcher OFF";
    }

    for (const pillId of ["inline-activity-pill", "drawer-activity-pill"]) {
      const el = $(pillId);
      if (!el) continue;
      el.dataset.busy = busy ? "true" : "false";
      el.textContent = label;
      el.title = label;
    }
  }

  function renderAllLogs() {
    const inlineBody = $("inline-terminal-body");
    const drawerBody = $("drawer-terminal-body");
    if (inlineBody) inlineBody.replaceChildren();
    if (drawerBody) drawerBody.replaceChildren();

    const filtered = state.logs.filter(logMatchesFilter);
    const frag1 = document.createDocumentFragment();
    const frag2 = document.createDocumentFragment();
    for (const entry of filtered) {
      frag1.appendChild(createLogLineNode(entry));
      frag2.appendChild(createLogLineNode(entry));
    }
    if (inlineBody) {
      inlineBody.appendChild(frag1);
      inlineBody.scrollTop = inlineBody.scrollHeight;
    }
    if (drawerBody) {
      drawerBody.appendChild(frag2);
      drawerBody.scrollTop = drawerBody.scrollHeight;
    }
    updateLogCountLabel();
  }

  function mergeLogsFromServer(serverLogs) {
    if (!Array.isArray(serverLogs)) return;
    if (state.logs.length === 0 && state.seenLogKeys.size === 0) {
      const initial = serverLogs.slice(-MAX_RENDERED_LOGS);
      state.logs = initial;
      for (const ent of initial) {
        const k = computeLogKey(ent);
        if (k) state.seenLogKeys.add(k);
      }
      renderAllLogs();
      return;
    }
    for (const ent of serverLogs) {
      if (!ent || !ent.text) continue;
      const k = computeLogKey(ent);
      if (k && state.seenLogKeys.has(k)) continue;
      appendLogEntry(ent);
    }
  }

  function appendLogEntry(entry) {
    if (!entry || !entry.text) return;
    const key = computeLogKey(entry);
    if (key) {
      if (state.seenLogKeys.has(key)) return;
      state.seenLogKeys.add(key);
    }
    state.logs.push(entry);
    if (state.logs.length > MAX_RENDERED_LOGS) {
      state.logs.shift();
    }
    updateLogCountLabel();
    if (!logMatchesFilter(entry)) return;

    for (const bodyId of ["inline-terminal-body", "drawer-terminal-body"]) {
      const el = $(bodyId);
      if (!el) continue;
      const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 65;
      el.appendChild(createLogLineNode(entry));
      while (el.childNodes.length > MAX_RENDERED_LOGS) {
        el.removeChild(el.firstChild);
      }
      if (nearBottom) el.scrollTop = el.scrollHeight;
    }
  }

  function setTerminalLogLevelFilter(nextLevel) {
    state.logLevelFilter = nextLevel || "ALL";
    const s1 = $("inline-log-level");
    const s2 = $("drawer-log-level");
    if (s1 && s1.value !== state.logLevelFilter) s1.value = state.logLevelFilter;
    if (s2 && s2.value !== state.logLevelFilter) s2.value = state.logLevelFilter;
    renderAllLogs();
  }

  async function openPersistentLogsFolder() {
    try {
      const { ok, data } = await apiFetch("/api/v1/logs/open-folder", { method: "POST" });
      if (!ok) showToast(data.error || "Logs folder available on local host only", "warn");
    } catch (err) {
      showToast(err.message, "warn");
    }
  }

  async function copyVisibleEngineLogs() {
    const text = state.logs
      .filter(logMatchesFilter)
      .map((l) => `[${l.ts}] [${l.level}] ${l.text}`)
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      showToast("Copied visible engine logs to clipboard", "ok", 2000);
    } catch (_) {}
  }

  function clearVisibleEngineLogs() {
    state.logs = [];
    renderAllLogs();
  }

  function applyTerminalHeight(kind, heightPx, persist = true) {
    const maxPx = Math.max(240, Math.round(window.innerHeight * 0.78));
    const minPx = kind === "drawer" ? 150 : 140;
    const clamped = Math.max(minPx, Math.min(maxPx, Math.round(Number(heightPx) || 260)));
    const cssVar = kind === "drawer" ? "--rr-drawer-h" : "--rr-inline-term-h";
    document.documentElement.style.setProperty(cssVar, `${clamped}px`);
    if (persist) {
      try {
        localStorage.setItem(kind === "drawer" ? "rr-drawer-height" : "rr-inline-term-height", String(clamped));
      } catch (_) {}
    }
    const attrName = kind === "drawer" ? "data-drawer-size" : "data-inline-size";
    for (const btn of document.querySelectorAll(`[${attrName}]`)) {
      const preset = btn.getAttribute(attrName);
      const targetPx =
        preset === "compact"
          ? kind === "drawer"
            ? 220
            : 190
          : preset === "tall"
            ? kind === "drawer"
              ? 430
              : 370
            : Math.round(window.innerHeight * 0.65);
      btn.classList.toggle("is-active", Math.abs(clamped - targetPx) < 28);
    }
  }

  function initTerminalResizers() {
    try {
      const savedDrawer = Number(localStorage.getItem("rr-drawer-height") || 0);
      if (savedDrawer >= 140) applyTerminalHeight("drawer", savedDrawer, false);
      const savedInline = Number(localStorage.getItem("rr-inline-term-height") || 0);
      if (savedInline >= 130) applyTerminalHeight("inline", savedInline, false);
    } catch (_) {}

    const bindResizer = (handleId, bodyId, kind, invertDelta) => {
      const handle = $(handleId);
      const bodyEl = $(bodyId);
      if (!handle || !bodyEl) return;

      let startY = 0;
      let startH = 0;
      let dragging = false;

      handle.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 && e.pointerType === "mouse") return;
        e.preventDefault();
        dragging = true;
        startY = e.clientY;
        startH = bodyEl.getBoundingClientRect().height;
        handle.classList.add("is-dragging");
        try {
          handle.setPointerCapture(e.pointerId);
        } catch (_) {}
      });

      handle.addEventListener("pointermove", (e) => {
        if (!dragging) return;
        const dy = e.clientY - startY;
        const nextH = invertDelta ? startH - dy : startH + dy;
        applyTerminalHeight(kind, nextH, false);
      });

      const finishDrag = (e) => {
        if (!dragging) return;
        dragging = false;
        handle.classList.remove("is-dragging");
        try {
          if (e?.pointerId !== undefined) handle.releasePointerCapture(e.pointerId);
        } catch (_) {}
        applyTerminalHeight(kind, bodyEl.getBoundingClientRect().height, true);
      };

      handle.addEventListener("pointerup", finishDrag);
      handle.addEventListener("pointercancel", finishDrag);
      handle.addEventListener("keydown", (e) => {
        if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
        e.preventDefault();
        const curH = bodyEl.getBoundingClientRect().height;
        const step = e.key === "ArrowUp" ? (invertDelta ? 36 : -36) : invertDelta ? -36 : 36;
        applyTerminalHeight(kind, curH + step, true);
      });
    };

    bindResizer("drawer-resize-handle", "drawer-terminal-body", "drawer", true);
    bindResizer("inline-resize-handle", "inline-terminal-body", "inline", false);

    for (const btn of document.querySelectorAll("[data-drawer-size]")) {
      btn.addEventListener("click", () => {
        const p = btn.dataset.drawerSize;
        const h = p === "compact" ? 220 : p === "tall" ? 430 : Math.round(window.innerHeight * 0.65);
        applyTerminalHeight("drawer", h, true);
      });
    }
    for (const btn of document.querySelectorAll("[data-inline-size]")) {
      btn.addEventListener("click", () => {
        const p = btn.dataset.inlineSize;
        const h = p === "compact" ? 190 : p === "tall" ? 370 : Math.round(window.innerHeight * 0.62);
        applyTerminalHeight("inline", h, true);
      });
    }
  }

  function toggleTerminalDrawer(forceState) {
    const drawer = $("terminal-drawer");
    if (!drawer) return;
    const nextHidden = forceState !== undefined ? !forceState : !drawer.hidden;
    drawer.hidden = nextHidden;
    if (!nextHidden) {
      const body = $("drawer-terminal-body");
      if (body) body.scrollTop = body.scrollHeight;
    }
  }

  // -------------------------------------------------------------------------
  // Tab 3: Unified Media Library & Promotions (Delegated to library-parity.js)
  // -------------------------------------------------------------------------
  async function loadHistory(page = state.libPage, refresh = false) {
    if (window.RedroomLibraryParity?.loadHistory) {
      return window.RedroomLibraryParity.loadHistory(page, refresh);
    }
  }
  const loadLibrary = loadHistory;

  function renderHistoryTable() {
    if (window.RedroomLibraryParity?.renderHistoryTable) {
      return window.RedroomLibraryParity.renderHistoryTable();
    }
  }
  const renderLibraryTable = renderHistoryTable;

  async function handleVerifyHistoryItem(it, btnEl) {
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "⏳ Verifying...";
    }
    try {
      const { ok, data } = await apiFetch("/api/v1/library/verify", {
        method: "POST",
        body: JSON.stringify({ path: it.path || "", relative_path: it.relative_path || "" }),
      });
      if (ok) {
        showToast(
          `Verified ${it.name} [CRC32: ${data.crc32}]${data.status === "verified" ? " (matches promotion ledger)" : ""}`,
          "ok",
          4200
        );
      } else {
        showToast(data.error || `Integrity check failed for ${it.name}`, "err", 5500);
      }
      await loadHistory(state.libPage, true);
    } catch (err) {
      showToast(`CRC32 verification error: ${err.message}`, "err");
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = "🛡️ Verify CRC32";
      }
    }
  }

  // -------------------------------------------------------------------------
  // Built-In Media & Auto-Subtitle Viewer + Device-Aware Player Launcher
  // -------------------------------------------------------------------------
  function formatClock(totalSeconds) {
    const sec = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    const hrs = Math.floor(sec / 3600);
    const mins = Math.floor((sec % 3600) / 60);
    const rem = sec % 60;
    if (hrs > 0) {
      return `${hrs}:${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
    }
    return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
  }

  function detectClientPlatform() {
    const ua = navigator.userAgent || "";
    if (/android/i.test(ua)) return "android";
    if (/iPad|iPhone|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)) {
      return "ios";
    }
    return "desktop";
  }

  function teardownMediaViewer() {
    state.viewer.open = false;
    state.viewer.isScrubbing = false;
    const video = $("viewer-video");
    if (video) {
      try {
        video.pause();
      } catch (_) {}
      video.removeAttribute("src");
      video.replaceChildren();
      try {
        video.load();
      } catch (_) {}
    }
  }

  function setViewerCueIdleText(text) {
    const cueBar = $("viewer-cue-bar");
    if (!cueBar) return;
    cueBar.textContent = text;
    cueBar.classList.add("is-idle");
  }

  function syncViewerLaunchLinks() {
    const info = state.viewer.info;
    if (!info || !info.launch) return;
    const subs = Array.isArray(info.subtitles) ? info.subtitles : [];
    const activeName = state.viewer.activeSubFilename;
    const matchedSub =
      activeName && activeName !== "off"
        ? subs.find((s) => s.filename.toLowerCase() === activeName.toLowerCase()) || null
        : null;

    const rawUrl = rrUrl(info.launch.raw_url || "#");
    const subParam = matchedSub ? matchedSub.filename : "off";
    const m3uBase = rrUrl(info.launch.playlist_m3u_url || "");
    const m3uUrl = `${m3uBase}${m3uBase.includes("?") ? "&" : "?"}sub=${encodeURIComponent(subParam)}`;
    const srtUrl = matchedSub ? rrUrl(matchedSub.srt_url) : "";

    // Build dynamic iOS VLC x-callback URL with currently selected subtitle
    const iosParams = new URLSearchParams({ url: rawUrl });
    if (srtUrl) iosParams.set("sub", srtUrl);
    const iosUrl = `vlc-x-callback://x-callback-url/stream?${iosParams.toString()}`;

    // Build dynamic Android VLC Intent URI with currently selected S.subtitles_location
    const scheme = rawUrl.startsWith("https://") ? "https" : "http";
    const rawNoScheme = rawUrl.replace(/^https?:\/\//i, "");
    const intentExtras = [
      `scheme=${scheme}`,
      "package=org.videolan.vlc",
      "type=video/x-matroska",
      `S.title=${encodeURIComponent(info.title || info.filename || "Redroom")}`,
    ];
    if (srtUrl) {
      intentExtras.push(`S.subtitles_location=${encodeURIComponent(srtUrl)}`);
    }
    const androidUrl = `intent://${rawNoScheme}#Intent;${intentExtras.join(";")};end`;

    state.viewer.activeAndroidUrl = androidUrl;
    state.viewer.activeIosUrl = iosUrl;
    state.viewer.activeM3uUrl = m3uUrl;

    const m3uLink = $("viewer-m3u-link");
    if (m3uLink) m3uLink.href = m3uUrl;
    const rawLink = $("viewer-raw-link");
    if (rawLink) rawLink.href = rawUrl;
    const srtLink = $("viewer-srt-link");
    if (srtLink) {
      srtLink.href = srtUrl || "#";
      srtLink.hidden = !srtUrl;
      if (matchedSub) srtLink.textContent = `💬 ${matchedSub.filename}`;
    }

    const localBtn = $("viewer-launch-local-btn");
    if (localBtn) {
      const canLocal = Boolean(info.launch.can_launch_local);
      localBtn.hidden = !canLocal;
      if (canLocal) {
        const pName = info.launch.local_player_name || "Local VLC";
        localBtn.textContent = `🖥️ Launch in ${pName} (Auto-Subs)`;
      }
    }

    const devBtn = $("viewer-launch-device-btn");
    if (devBtn) {
      const plat = detectClientPlatform();
      if (plat === "android") {
        devBtn.textContent = "📱 Open in VLC for Android (Auto-Subs)";
      } else if (plat === "ios") {
        devBtn.textContent = "📱 Open in VLC for iOS (Auto-Subs)";
      } else {
        devBtn.textContent = "🎞️ Open .m3u Stream in Device Player (Auto-Subs)";
      }
    }
  }

  function applyActiveSubtitleTrackMode() {
    const video = $("viewer-video");
    const info = state.viewer.info;
    if (!video || !info) return;

    const subs = Array.isArray(info.subtitles) ? info.subtitles : [];
    const activeName = state.viewer.activeSubFilename;

    for (const btn of document.querySelectorAll("#viewer-sub-pills .rr-seg-btn")) {
      btn.classList.toggle("is-active", btn.dataset.subFile === activeName);
    }

    const trackEls = Array.from(video.querySelectorAll("track"));
    let activeTrackObj = null;
    for (const trEl of trackEls) {
      const isTarget = activeName !== "off" && trEl.dataset.subFile === activeName;
      if (trEl.track) {
        trEl.track.mode = isTarget ? "showing" : "disabled";
        trEl.track.oncuechange = isTarget
          ? () => {
              const cues = trEl.track.activeCues;
              const cueBar = $("viewer-cue-bar");
              if (!cueBar) return;
              if (cues && cues.length > 0) {
                const lines = [];
                for (let i = 0; i < cues.length; i += 1) {
                  if (cues[i].text) lines.push(cues[i].text);
                }
                cueBar.textContent = lines.join("\n");
                cueBar.classList.remove("is-idle");
              } else {
                setViewerCueIdleText(`Auto-imported ${activeName} (waiting for next dialogue cue...)`);
              }
            }
          : null;
        if (isTarget) activeTrackObj = trEl.track;
      }
    }

    if (subs.length === 0) {
      setViewerCueIdleText("No sidecar .srt files present in this folder");
    } else if (activeName === "off") {
      setViewerCueIdleText("Subtitles turned off");
    } else if (!activeTrackObj || !activeTrackObj.activeCues || activeTrackObj.activeCues.length === 0) {
      setViewerCueIdleText(`Auto-imported ${activeName} (${subs.length} sidecar track${subs.length === 1 ? "" : "s"} ready)`);
    }

    syncViewerLaunchLinks();
  }

  function loadViewerStream(offsetSeconds = 0, autoPlay = true) {
    const info = state.viewer.info;
    const video = $("viewer-video");
    if (!info || !video || !info.launch) return;

    const totalDur = Math.max(0, Number(info.duration_seconds || 0));
    const clampedStart =
      totalDur > 2 ? Math.max(0, Math.min(totalDur - 1, Number(offsetSeconds) || 0)) : Math.max(0, Number(offsetSeconds) || 0);
    state.viewer.startOffset = clampedStart;

    const streamParams = new URLSearchParams({
      start: clampedStart.toFixed(2),
      audio_idx: String(state.viewer.audioIdx || 0),
    });
    if (state.viewer.forceTranscode) {
      streamParams.set("transcode", "1");
    }

    const streamBase = rrUrl(info.launch.stream_base_url || "");
    const sep = streamBase.includes("?") ? "&" : "?";
    const streamUrl = `${streamBase}${sep}${streamParams.toString()}`;

    video.pause();
    video.replaceChildren();
    video.src = streamUrl;

    const subs = Array.isArray(info.subtitles) ? info.subtitles : [];
    for (const s of subs) {
      const tr = document.createElement("track");
      tr.kind = "subtitles";
      tr.label = s.label || s.filename;
      tr.srclang = s.srclang || "en";
      tr.dataset.subFile = s.filename;
      const vttBase = rrUrl(s.vtt_base_url || "");
      const vttSep = vttBase.includes("?") ? "&" : "?";
      tr.src = `${vttBase}${vttSep}start=${clampedStart.toFixed(2)}`;
      if (state.viewer.activeSubFilename && s.filename === state.viewer.activeSubFilename) {
        tr.default = true;
      }
      video.appendChild(tr);
    }

    const slider = $("viewer-seek-slider");
    if (slider) {
      slider.max = String(Math.max(1, Math.round(totalDur || 100)));
      slider.value = String(Math.round(clampedStart));
    }
    const timeLbl = $("viewer-time-label");
    if (timeLbl) {
      timeLbl.textContent = `${formatClock(clampedStart)} / ${formatClock(totalDur)}`;
    }

    video.load();
    applyActiveSubtitleTrackMode();
    if (autoPlay) {
      video.play().catch(() => {});
    }
  }

  function seekViewerTo(targetSeconds) {
    const info = state.viewer.info;
    const video = $("viewer-video");
    if (!info || !video) return;

    const totalDur = Math.max(0, Number(info.duration_seconds || 0));
    const clamped = totalDur > 2 ? Math.max(0, Math.min(totalDur - 1, targetSeconds)) : Math.max(0, targetSeconds);
    const rel = clamped - state.viewer.startOffset;

    // Fast in-buffer seek if target timestamp is already buffered inside <video>
    if (rel >= 0 && video.buffered && video.buffered.length > 0) {
      for (let i = 0; i < video.buffered.length; i += 1) {
        if (rel >= video.buffered.start(i) && rel <= video.buffered.end(i)) {
          video.currentTime = rel;
          return;
        }
      }
    }
    loadViewerStream(clamped, true);
  }

  async function openMediaViewer({ itemId = "", variant = "0", historyRel = "" } = {}) {
    const dlg = $("media-viewer-dialog");
    if (!dlg) return;

    state.viewer.open = true;
    state.viewer.itemId = itemId;
    state.viewer.variant = variant || "0";
    state.viewer.historyRel = historyRel;
    state.viewer.startOffset = 0;
    state.viewer.audioIdx = 0;
    state.viewer.forceTranscode = false;

    $("viewer-dialog-title").textContent = "Loading Media Preview...";
    const techPill = $("viewer-tech-pill");
    if (techPill) {
      techPill.textContent = "Probing container...";
      techPill.className = "rr-pill";
    }
    setViewerCueIdleText("Probing video, audio tracks, and sidecar subtitles...");

    dlg.returnValue = "";
    if (!dlg.open) dlg.showModal();

    await refreshViewerMetadataAndPlay({ preserveOffset: false });
  }

  async function refreshViewerMetadataAndPlay({ preserveOffset = false } = {}) {
    const params = new URLSearchParams();
    if (state.viewer.historyRel) {
      params.set("history_rel", state.viewer.historyRel);
    } else {
      params.set("item_id", state.viewer.itemId);
      params.set("variant", state.viewer.variant || "0");
    }

    try {
      const { ok, data } = await apiFetch(`/api/v1/media/info?${params.toString()}`);
      if (!ok) {
        showToast(data.error || "Unable to load media preview metadata", "err");
        $("media-viewer-dialog")?.close();
        return;
      }

      state.viewer.info = data;
      state.viewer.variant = data.selected_variant || state.viewer.variant || "0";

      $("viewer-dialog-title").textContent = data.title || data.filename || "Media Preview";
      const techPill = $("viewer-tech-pill");
      if (techPill) {
        const resTag =
          data.video?.width && data.video?.height ? `${data.video.width}×${data.video.height} • ` : "";
        const codecTag = (data.video?.codec || "MKV").toUpperCase();
        techPill.textContent = `${resTag}${codecTag} • ${data.video?.stream_mode || "Stream"} • ${data.size_gb} GB`;
        techPill.className = "rr-pill rr-pill-ok";
      }

      // Populate Variant dropdown (Staged MKV / Split Segments / Raw Source Rip)
      const varWrap = $("viewer-variant-wrap");
      const varSel = $("viewer-variant-select");
      const variants = Array.isArray(data.variants) ? data.variants : [];
      if (varSel && varWrap) {
        varSel.replaceChildren();
        for (const v of variants) {
          const opt = document.createElement("option");
          opt.value = v.key;
          opt.textContent = v.label;
          varSel.appendChild(opt);
        }
        varSel.value = state.viewer.variant;
        varWrap.hidden = variants.length <= 1;
      }

      // Populate Audio Track dropdown
      const audWrap = $("viewer-audio-wrap");
      const audSel = $("viewer-audio-select");
      const audTracks = Array.isArray(data.audio_tracks) ? data.audio_tracks : [];
      if (audSel && audWrap) {
        audSel.replaceChildren();
        if (audTracks.length === 0) {
          const opt = document.createElement("option");
          opt.value = "0";
          opt.textContent = "No Audio Track";
          audSel.appendChild(opt);
        } else {
          for (const a of audTracks) {
            const opt = document.createElement("option");
            opt.value = String(a.index);
            opt.textContent = a.label;
            audSel.appendChild(opt);
          }
        }
        state.viewer.audioIdx = 0;
        audSel.value = "0";
        audWrap.hidden = audTracks.length <= 1;
      }

      // Populate Auto-Imported Sidecar Subtitle Pills (Master.srt active by default!)
      const subPills = $("viewer-sub-pills");
      const subs = Array.isArray(data.subtitles) ? data.subtitles : [];
      if (subPills) {
        subPills.replaceChildren();
        for (const s of subs) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "rr-seg-btn";
          btn.dataset.subFile = s.filename;
          btn.textContent = s.filename.replace(/\.srt$/i, "");
          btn.title = s.label;
          btn.addEventListener("click", () => {
            state.viewer.activeSubFilename = s.filename;
            applyActiveSubtitleTrackMode();
          });
          subPills.appendChild(btn);
        }
        const offBtn = document.createElement("button");
        offBtn.type = "button";
        offBtn.className = "rr-seg-btn";
        offBtn.dataset.subFile = "off";
        offBtn.textContent = subs.length ? "Off" : "None";
        offBtn.addEventListener("click", () => {
          state.viewer.activeSubFilename = "off";
          applyActiveSubtitleTrackMode();
        });
        subPills.appendChild(offBtn);
      }

      state.viewer.activeSubFilename = subs.length > 0 ? subs[0].filename : "off";

      // Populate Disc Chapter quick-jump chips (up to 8 representative chapters)
      const chapWrap = $("viewer-chapter-chips");
      if (chapWrap) {
        chapWrap.replaceChildren();
        const chaps = (Array.isArray(data.chapters) ? data.chapters : []).filter((c) => Number(c) > 5);
        const step = Math.max(1, Math.ceil(chaps.length / 6));
        for (let i = 0; i < chaps.length; i += step) {
          const cSec = Number(chaps[i]);
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "rr-btn rr-btn-ghost rr-btn-sm";
          btn.textContent = `Ch ${i + 1} (${formatClock(cSec)})`;
          btn.addEventListener("click", () => seekViewerTo(cSec));
          chapWrap.appendChild(btn);
        }
      }

      loadViewerStream(preserveOffset ? state.viewer.startOffset : 0, true);
    } catch (err) {
      showToast(`Media preview error: ${err.message}`, "err");
    }
  }

  async function launchLocalPlayerFromViewer() {
    const info = state.viewer.info;
    const video = $("viewer-video");
    if (!info) return;
    const absSec = Math.max(0, Math.floor(state.viewer.startOffset + (video?.currentTime || 0)));
    try { video?.pause(); } catch (_) {}

    try {
      const { ok, data } = await apiFetch("/api/v1/media/launch-local", {
        method: "POST",
        body: JSON.stringify({
          item_id: state.viewer.itemId, variant: state.viewer.variant,
          history_rel: state.viewer.historyRel, sub: state.viewer.activeSubFilename || "", start_seconds: absSec,
        }),
      });
      if (ok) {
        const subCnt = (data.subtitles_loaded || []).length;
        showToast(`Launched in ${data.player}${subCnt ? ` with ${subCnt} auto-imported subtitle file(s)` : ""}`, "ok", 3800);
      } else {
        showToast(data.error || "Could not launch local media player", "warn");
      }
    } catch (err) { showToast(err.message, "err"); }
  }

  function launchOnCurrentDeviceFromViewer() {
    const video = $("viewer-video");
    try { video?.pause(); } catch (_) {}
    const plat = detectClientPlatform();
    if (plat === "android" && state.viewer.activeAndroidUrl) { window.location.href = state.viewer.activeAndroidUrl; return; }
    if (plat === "ios" && state.viewer.activeIosUrl) { window.location.href = state.viewer.activeIosUrl; return; }
    if (state.viewer.activeM3uUrl) window.location.href = state.viewer.activeM3uUrl;
  }

  function wireMediaViewerControls() {
    const video = $("viewer-video");
    const slider = $("viewer-seek-slider");

    if (video) {
      video.addEventListener("loadedmetadata", () => {
        applyActiveSubtitleTrackMode();
      });

      video.addEventListener("timeupdate", () => {
        if (!state.viewer.open || !state.viewer.info) return;
        const totalDur = Math.max(0, Number(state.viewer.info.duration_seconds || 0));
        const absSec = Math.min(
          totalDur || Infinity,
          state.viewer.startOffset + Number(video.currentTime || 0)
        );
        if (!state.viewer.isScrubbing) {
          const timeLbl = $("viewer-time-label");
          if (timeLbl) timeLbl.textContent = `${formatClock(absSec)} / ${formatClock(totalDur)}`;
          if (slider) slider.value = String(Math.round(absSec));
        }
      });

      video.addEventListener("error", () => {
        if (state.viewer.open && state.viewer.info && !state.viewer.forceTranscode) {
          state.viewer.forceTranscode = true;
          const techPill = $("viewer-tech-pill");
          if (techPill) {
            techPill.textContent = `${(state.viewer.info.video?.codec || "MKV").toUpperCase()} • Live H.264 Fallback`;
          }
          loadViewerStream(state.viewer.startOffset, true);
        }
      });
    }

    if (slider) {
      slider.addEventListener("input", () => {
        state.viewer.isScrubbing = true;
        const totalDur = Math.max(0, Number(state.viewer.info?.duration_seconds || 0));
        const timeLbl = $("viewer-time-label");
        if (timeLbl) timeLbl.textContent = `${formatClock(slider.value)} / ${formatClock(totalDur)}`;
      });
      slider.addEventListener("change", () => {
        const target = Number(slider.value || 0);
        state.viewer.isScrubbing = false;
        seekViewerTo(target);
      });
    }

    $("viewer-variant-select")?.addEventListener("change", (e) => {
      state.viewer.variant = e.target.value;
      state.viewer.startOffset = 0;
      state.viewer.forceTranscode = false;
      refreshViewerMetadataAndPlay({ preserveOffset: false });
    });

    $("viewer-audio-select")?.addEventListener("change", (e) => {
      state.viewer.audioIdx = Number(e.target.value || 0);
      const absSec = state.viewer.startOffset + Number($("viewer-video")?.currentTime || 0);
      loadViewerStream(absSec, true);
    });

    for (const btn of document.querySelectorAll("[data-seek-delta]")) {
      btn.addEventListener("click", () => {
        const delta = Number(btn.dataset.seekDelta || 0);
        const absSec = state.viewer.startOffset + Number($("viewer-video")?.currentTime || 0);
        seekViewerTo(absSec + delta);
      });
    }

    for (const btn of document.querySelectorAll("[data-jump-pct]")) {
      btn.addEventListener("click", () => {
        const pct = Number(btn.dataset.jumpPct || 0);
        const totalDur = Math.max(0, Number(state.viewer.info?.duration_seconds || 0));
        seekViewerTo(totalDur * pct);
      });
    }

    for (const btn of document.querySelectorAll("[data-jump-sec]")) {
      btn.addEventListener("click", () => {
        seekViewerTo(Number(btn.dataset.jumpSec || 0));
      });
    }

    $("viewer-launch-local-btn")?.addEventListener("click", launchLocalPlayerFromViewer);
    $("viewer-launch-device-btn")?.addEventListener("click", launchOnCurrentDeviceFromViewer);

    $("viewer-pip-btn")?.addEventListener("click", async () => {
      const v = $("viewer-video");
      if (!v) return;
      try {
        if (document.pictureInPictureElement) {
          await document.exitPictureInPicture();
        } else if (typeof v.requestPictureInPicture === "function") {
          await v.requestPictureInPicture();
        } else if (typeof v.webkitSetPresentationMode === "function") {
          v.webkitSetPresentationMode(v.webkitPresentationMode === "picture-in-picture" ? "inline" : "picture-in-picture");
        } else {
          showToast("Picture-in-Picture is not supported in this browser", "warn");
        }
      } catch (err) {
        showToast(`PiP unavailable: ${err.message}`, "warn");
      }
    });
  }

  // -------------------------------------------------------------------------
  // Tab 4: Remote & PWA Pairing, QR SVG & Tailscale Serve
  // -------------------------------------------------------------------------
  function renderTrustedSvgInto(container, svgMarkup) {
    if (!container) return;
    container.replaceChildren();
    const raw = String(svgMarkup || "").trim();
    if (!raw.startsWith("<svg")) return;
    const doc = new DOMParser().parseFromString(raw, "image/svg+xml");
    if (doc.documentElement && doc.documentElement.tagName.toLowerCase() === "svg") {
      container.appendChild(document.importNode(doc.documentElement, true));
    }
  }

  async function selectQrEndpoint(url) {
    try {
      const { ok, data } = await apiFetch(`/api/v1/remote/qr?url=${encodeURIComponent(url)}`);
      if (ok) {
        renderTrustedSvgInto($("remote-qr-svg"), data.qr_svg);
        const codeEl = $("remote-qr-url");
        if (codeEl) codeEl.textContent = data.url;
      }
    } catch (_) {}
  }

  async function loadRemoteInfo() {
    try {
      const { ok, data } = await apiFetch("/api/v1/remote/info");
      if (!ok) return;
      state.remote = data;

      renderTrustedSvgInto($("remote-qr-svg"), data.qr_svg);
      const qrLbl = $("remote-qr-url");
      if (qrLbl) qrLbl.textContent = data.qr_target || "";

      const tokInput = $("api-token-display");
      if (tokInput) tokInput.value = data.api_token || "";

      const pinPill = $("pin-status-pill");
      if (pinPill) {
        pinPill.textContent = data.pin_configured ? "🔐 PIN Protected" : "Open LAN / Tailscale";
        pinPill.className = data.pin_configured ? "rr-pill rr-pill-ok" : "rr-pill rr-pill-warn";
      }

      const net = data.network || {};
      const urlList = $("remote-url-list");
      if (urlList) {
        urlList.replaceChildren();
        const endpoints = [];
        if (net.tailscale_https_url) endpoints.push(["Tailscale HTTPS (PWA)", net.tailscale_https_url]);
        for (const u of net.tailscale_urls || []) endpoints.push(["Tailscale Private IP", u]);
        for (const u of net.lan_urls || []) endpoints.push(["Local Wi-Fi / LAN", u]);
        if (net.localhost_url) endpoints.push(["Localhost Loopback", net.localhost_url]);

        for (const [label, url] of endpoints) {
          const row = document.createElement("div");
          row.className = "rr-url-item";
          const left = document.createElement("div");
          const st = document.createElement("strong");
          st.textContent = `${label}: `;
          const code = document.createElement("code");
          code.className = "rr-code-pill";
          code.textContent = url;
          left.append(st, code);

          const btns = document.createElement("div");
          btns.className = "rr-row-actions";
          const qrBtn = document.createElement("button");
          qrBtn.type = "button";
          qrBtn.className = "rr-btn rr-btn-ghost rr-btn-sm";
          qrBtn.textContent = "QR";
          qrBtn.addEventListener("click", () => selectQrEndpoint(url));

          const cpBtn = document.createElement("button");
          cpBtn.type = "button";
          cpBtn.className = "rr-btn rr-btn-secondary rr-btn-sm";
          cpBtn.textContent = "Copy";
          cpBtn.addEventListener("click", async () => {
            try {
              await navigator.clipboard.writeText(url);
              showToast(`Copied ${url}`, "ok", 2000);
            } catch (_) {}
          });

          btns.append(qrBtn, cpBtn);
          row.append(left, btns);
          urlList.appendChild(row);
        }
      }

      const ts = net.tailscale || {};
      const tsPill = $("ts-status-pill");
      const tsBox = $("ts-detail-box");
      if (tsPill) {
        if (ts.https_enabled) {
          tsPill.textContent = "HTTPS Active";
          tsPill.className = "rr-pill rr-pill-ok";
        } else if (ts.running) {
          tsPill.textContent = "Tailnet Connected";
          tsPill.className = "rr-pill";
        } else {
          tsPill.textContent = ts.installed ? "Tailscale Stopped" : "Not Installed";
          tsPill.className = "rr-pill rr-pill-warn";
        }
      }
      if (tsBox) {
        tsBox.textContent = ts.https_enabled
          ? `Active HTTPS endpoint: ${ts.https_url || "enabled on :8580"}`
          : ts.running
            ? `Node: ${ts.dns_name || (ts.tailscale_ips || [])[0] || "connected"} — Click Enable Tailscale HTTPS to expose port :8580 with TLS.`
            : "Install and sign in to Tailscale on this host to enable 1-click private HTTPS PWA access.";
      }
    } catch (err) {
      showToast(`Remote status check failed: ${err.message}`, "err");
    }
  }

  // -------------------------------------------------------------------------
  // Tab 5: Tool Health Diagnostics & Sandboxed Forensic Tool Registry
  // -------------------------------------------------------------------------
  function renderToolHealth() {
    const list = $("tools-health-list");
    if (!list) return;
    list.replaceChildren();
    for (const tool of state.tools || []) {
      const row = document.createElement("div");
      row.className = "rr-health-item";
      const left = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = tool.label;
      const sub = document.createElement("div");
      sub.className = "rr-cand-meta";
      sub.textContent = tool.detail || "";
      left.append(title, sub);

      const pill = document.createElement("span");
      pill.className = tool.ok ? "rr-pill rr-pill-ok" : tool.required ? "rr-pill rr-pill-warn" : "rr-pill";
      pill.textContent = tool.ok ? "✅ Ready" : tool.required ? "⚠️ Missing" : "Optional";
      row.append(left, pill);
      list.appendChild(row);
    }
  }

  function renderForensicToolRegistry(cfg) {
    const list = $("forensic-tools-registry-list");
    if (!list) return;
    const tools = Array.isArray(cfg?.forensic_tools) ? cfg.forensic_tools : [];

    // Preserve active edit value if the user is currently typing in one of the path inputs
    const activeEl = document.activeElement;
    const activeToolId = activeEl?.dataset?.forensicToolId || "";
    const activeVal = activeToolId ? activeEl.value : "";

    list.replaceChildren();
    for (const tool of tools) {
      const row = document.createElement("div");
      row.className = "rr-forensic-row";

      const head = document.createElement("div");
      head.className = "rr-forensic-head";

      const headLeft = document.createElement("div");
      headLeft.className = "rr-forensic-head-left";

      const keyPill = document.createElement("code");
      keyPill.className = "rr-code-pill rr-forensic-key";
      keyPill.textContent = tool.id;

      const labelEl = document.createElement("strong");
      labelEl.textContent = tool.label || tool.id;

      const isReady = Boolean(tool.ok ?? tool.available);
      const isCustom = Boolean(tool.custom ?? !tool.builtin);
      const isLocked = Boolean(tool.locked);
      const hintText = tool.usage_hint || tool.description || "configure explicit binary path below";

      const kindEl = document.createElement("span");
      kindEl.className = "rr-cand-meta";
      kindEl.textContent = isLocked ? "(Sandbox Runner)" : isCustom ? "(Custom Pathed)" : "(Built-In)";

      headLeft.append(keyPill, labelEl, kindEl);

      const statusPill = document.createElement("span");
      statusPill.className = isReady
        ? "rr-pill rr-pill-ok"
        : tool.required
          ? "rr-pill rr-pill-warn"
          : "rr-pill";
      statusPill.textContent = isReady
        ? "✅ Ready"
        : tool.required
          ? "⚠️ Missing"
          : "Optional";

      head.append(headLeft, statusPill);

      const meta = document.createElement("div");
      meta.className = "rr-cand-meta";
      meta.textContent = isReady
        ? `Resolved: ${tool.resolved_path}`
        : `Not detected on host (${hintText})`;

      const controls = document.createElement("div");
      controls.className = "rr-forensic-controls";

      const inp = document.createElement("input");
      inp.type = "text";
      inp.className = "rr-forensic-path-input";
      inp.dataset.forensicToolId = tool.id;
      inp.setAttribute("aria-label", `Executable path for ${tool.id}`);
      inp.placeholder =
        !tool.configured_path && !isLocked
          ? "Auto-discovered (enter custom path to override)"
          : tool.resolved_path || `${tool.id}.exe`;
      inp.readOnly = isLocked;
      inp.value =
        activeToolId === tool.id
          ? activeVal
          : tool.configured_path || (isLocked ? tool.resolved_path || "" : "");
      inp.title = inp.value || tool.resolved_path || "";

      controls.appendChild(inp);

      if (!isLocked) {
        const saveBtn = document.createElement("button");
        saveBtn.type = "button";
        saveBtn.className = "rr-btn rr-btn-secondary rr-btn-sm";
        saveBtn.textContent = "Save";
        saveBtn.addEventListener("click", async () => {
          const nextPath = inp.value.trim();
          const saved = await updateServerConfig({
            forensic_tool_paths: { [tool.id]: nextPath },
          });
          if (saved) {
            showToast(
              nextPath
                ? `Updated Tier 4 path for '${tool.id}'`
                : `Reset '${tool.id}' to automatic discovery`,
              "ok",
              2400
            );
          }
        });

        inp.addEventListener("keydown", (e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            saveBtn.click();
          }
        });

        controls.appendChild(saveBtn);

        if (isCustom) {
          const remBtn = document.createElement("button");
          remBtn.type = "button";
          remBtn.className = "rr-btn rr-btn-ghost rr-btn-sm";
          remBtn.textContent = "Remove";
          remBtn.addEventListener("click", async () => {
            const saved = await updateServerConfig({
              remove_forensic_tools: [tool.id],
            });
            if (saved) {
              showToast(`Removed custom forensic tool '${tool.id}'`, "info", 2400);
            }
          });
          controls.appendChild(remBtn);
        } else {
          const autoBtn = document.createElement("button");
          autoBtn.type = "button";
          autoBtn.className = "rr-btn rr-btn-ghost rr-btn-sm";
          autoBtn.textContent = "Auto";
          autoBtn.title = "Reset to automatic Redroom & PATH discovery";
          autoBtn.addEventListener("click", async () => {
            const saved = await updateServerConfig({
              forensic_tool_paths: { [tool.id]: "" },
            });
            if (saved) {
              showToast(`Reset '${tool.id}' to automatic discovery`, "info", 2200);
            }
          });
          controls.appendChild(autoBtn);
        }
      }

      row.append(head, meta, controls);
      list.appendChild(row);
    }

    if (activeToolId) {
      const restored = list.querySelector(`input[data-forensic-tool-id="${CSS.escape(activeToolId)}"]`);
      if (restored) restored.focus();
    }
  }

  // -------------------------------------------------------------------------
  // Phase 4: Table Exports, Schedules, System Doctor, Notifications, Snapshots & Omni-Search
  // -------------------------------------------------------------------------
  function exportTableData(rows, filenameBase, format) {
    if (!Array.isArray(rows) || rows.length === 0) {
      showToast("No rows available to export", "warn");
      return;
    }
    let content = "";
    let mime = "application/json;charset=utf-8";
    let ext = "json";
    if (format === "csv") {
      mime = "text/csv;charset=utf-8";
      ext = "csv";
      const keys = Object.keys(rows[0]);
      const escapeCsv = (val) => {
        const s = val === null || val === undefined ? "" : String(val);
        return s.includes(",") || s.includes('"') || s.includes("\n")
          ? `"${s.replace(/"/g, '""')}"`
          : s;
      };
      const lines = [keys.join(",")];
      for (const r of rows) {
        lines.push(keys.map((k) => escapeCsv(r[k])).join(","));
      }
      content = lines.join("\r\n");
    } else {
      content = JSON.stringify(rows, null, 2);
    }
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${filenameBase}-${new Date().toISOString().slice(0, 10)}.${ext}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
    showToast(`Exported ${rows.length} row(s) as ${ext.toUpperCase()}`, "ok", 2200);
  }

  async function loadSchedules() {
    try {
      const { ok, data } = await apiFetch("/api/v1/scheduler/status");
      if (ok && data.scheduler) {
        state.scheduler = data.scheduler;
        renderSchedules();
      }
    } catch (err) {
      showToast(`Unable to load schedules: ${err.message}`, "err");
    }
  }

  function renderSchedules() {
    const list = $("schedules-list");
    const pill = $("sched-status-pill") || $("sched-defer-pill");
    if (!list) return;
    const sched = state.scheduler || {};
    const autoDeferChk = $("sched-auto-defer-chk");
    if (autoDeferChk) autoDeferChk.checked = sched.auto_defer_enabled !== false;
    const cpuThreshInp = $("sched-cpu-thresh");
    if (cpuThreshInp && document.activeElement !== cpuThreshInp && sched.auto_defer_cpu_threshold !== undefined) {
      cpuThreshInp.value = String(sched.auto_defer_cpu_threshold);
    }
    const fsChk = $("sched-fullscreen-chk");
    if (fsChk) fsChk.checked = sched.auto_defer_fullscreen !== false;
    const loadSum = $("sched-load-summary");
    const lg = sched.load_guard || {};
    if (loadSum) {
      if (sched.is_auto_deferred) {
        loadSum.textContent = `🛡️ Holding due jobs: ${sched.auto_defer_reason || lg.reason || "System Busy"}`;
      } else {
        const cpuTxt = lg.cpu_pct !== undefined ? `CPU ${lg.cpu_pct}%` : "CPU Ready";
        loadSum.textContent = `Load Guard: Ready (${cpuTxt} • ${lg.fullscreen_state || "Normal"})`;
      }
    }
    if (pill) {
      if ((sched.is_deferred || sched.deferred) && sched.deferred_until) {
        const remMin = Math.max(1, Math.ceil((Number(sched.deferred_until) - Date.now() / 1000) / 60));
        pill.textContent = `⏸️ Deferred (${remMin}m left)`;
        pill.className = "rr-pill rr-pill-warn";
      } else if (sched.is_auto_deferred) {
        pill.textContent = `🛡️ Auto-Deferred (${sched.auto_defer_reason || "Heavy System Load"})`;
        pill.className = "rr-pill rr-pill-warn";
      } else {
        pill.textContent = "✅ Active";
        pill.className = "rr-pill rr-pill-ok";
      }
    }
    const rawJobs = sched.jobs || sched.schedules || [];
    const jobList = Array.isArray(rawJobs)
      ? rawJobs
      : Object.entries(rawJobs).map(([k, v]) => ({ id: k, ...(v || {}) }));
    list.replaceChildren();
    const prioLabels = {
      high: "High",
      above_normal: "Above Normal",
      normal: "Normal",
      below_normal: "Below Normal",
      low: "Low / Idle",
    };
    for (const j of jobList) {
      const actualId = j.id || j.job_id || "";
      const displayName = j.name || j.label || actualId;
      const row = document.createElement("div");
      row.className = "rr-health-item rr-sched-row";
      const left = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = displayName;
      left.appendChild(title);
      if (j.description) {
        const desc = document.createElement("p");
        desc.className = "rr-job-desc rr-muted";
        desc.textContent = j.description;
        left.appendChild(desc);
      }
      const sub = document.createElement("div");
      sub.className = "rr-cand-meta";
      const schedPart = j.schedule
        ? `Schedule: ${j.schedule}`
        : (j.interval_hours ? `Interval: every ${j.interval_hours}h` : "Schedule: Daily");
      const nextPart = j.next_run_at ? ` • Next: ${j.next_run_at}` : "";
      const lastStr = j.last_run_at || j.last_run_iso || "Never";
      const lastResult = j.last_result || "idle";
      const missedStr = j.run_if_missed ? "ON" : "OFF";
      const prioKey = j.task_priority || "below_normal";
      const prioStr = prioLabels[prioKey] || "Below Normal";
      sub.textContent = `${schedPart}${nextPart} • Priority: ${prioStr} • Last Run: ${lastStr} (${lastResult}) • Catch-Up (RunIfMissed): ${missedStr}`;
      left.appendChild(sub);

      const controls = document.createElement("div");
      controls.className = "rr-row-actions rr-sched-controls";

      const saveJobSchedule = async (patch, toastMsg) => {
        const { ok, data } = await apiFetch("/api/v1/scheduler/update", {
          method: "POST",
          body: JSON.stringify({ id: actualId, job_id: actualId, ...patch }),
        });
        if (ok && data.scheduler) {
          state.scheduler = data.scheduler;
          renderSchedules();
          const updatedJob = (data.scheduler.jobs || []).find((x) => x.id === actualId);
          const newTitle = updatedJob?.name || displayName;
          showToast(toastMsg || `${newTitle} updated`, "ok", 2200);
        } else {
          showToast(data.error || `Failed to update ${displayName}`, "err");
        }
      };

      const cadenceVal = j.cadence_type || (Number(j.interval_hours) === 168 ? "weekly" : "daily");

      // Cadence selector
      const cadSelect = document.createElement("select");
      cadSelect.className = "rr-select rr-select-sm rr-sched-cadence";
      cadSelect.setAttribute("aria-label", `${displayName} cadence`);
      for (const [val, lbl] of [
        ["daily", "Daily"],
        ["weekly", "Weekly"],
        ["interval", "Periodic (Hours)"],
      ]) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = lbl;
        if (val === cadenceVal) opt.selected = true;
        cadSelect.appendChild(opt);
      }

      // Day of week selector (for weekly)
      const daySelect = document.createElement("select");
      daySelect.className = "rr-select rr-select-sm rr-sched-day";
      daySelect.setAttribute("aria-label", `${displayName} day of week`);
      daySelect.hidden = cadenceVal !== "weekly";
      const currentDay = j.day_of_week || "Sun";
      for (const d of ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]) {
        const opt = document.createElement("option");
        opt.value = d;
        opt.textContent = d;
        if (d === currentDay) opt.selected = true;
        daySelect.appendChild(opt);
      }

      // Time input (HH:MM)
      const timeInput = document.createElement("input");
      timeInput.type = "time";
      timeInput.className = "rr-input rr-input-sm rr-sched-time";
      timeInput.setAttribute("aria-label", `${displayName} run time`);
      timeInput.value = j.run_time || "03:00";
      timeInput.hidden = cadenceVal === "interval";

      // Interval hours input (for interval cadence)
      const intInput = document.createElement("input");
      intInput.type = "number";
      intInput.min = "1";
      intInput.max = "168";
      intInput.className = "rr-input rr-input-sm rr-sched-interval";
      intInput.setAttribute("aria-label", `${displayName} interval hours`);
      intInput.title = "Interval in hours (1–168)";
      intInput.value = String(j.interval_hours || 24);
      intInput.hidden = cadenceVal !== "interval";

      // Task Priority selector (per-schedule)
      const prioSelect = document.createElement("select");
      prioSelect.className = "rr-select rr-select-sm rr-sched-priority";
      prioSelect.setAttribute("aria-label", `${displayName} task priority`);
      prioSelect.title = "Win32 CPU/I/O priority class when this scheduled job spawns tasks";
      const currentPrio = j.task_priority || "below_normal";
      for (const [pVal, pLbl] of [
        ["high", "Priority: High"],
        ["above_normal", "Priority: Above Normal"],
        ["normal", "Priority: Normal"],
        ["below_normal", "Priority: Below Normal"],
        ["low", "Priority: Low / Idle"],
      ]) {
        const opt = document.createElement("option");
        opt.value = pVal;
        opt.textContent = pLbl;
        if (pVal === currentPrio) opt.selected = true;
        prioSelect.appendChild(opt);
      }

      // Catch-up checkbox
      const missedLabel = document.createElement("label");
      missedLabel.className = "rr-check-chip rr-sched-missed-chip";
      missedLabel.title = "Run immediately on startup if scheduled window was missed";
      const missedChk = document.createElement("input");
      missedChk.type = "checkbox";
      missedChk.className = "rr-sched-missed";
      missedChk.checked = Boolean(j.run_if_missed);
      const missedSpan = document.createElement("span");
      missedSpan.textContent = "Catch-Up";
      missedLabel.append(missedChk, missedSpan);

      cadSelect.addEventListener("change", () => {
        const nextCad = cadSelect.value;
        saveJobSchedule({
          cadence_type: nextCad,
          run_time: timeInput.value || "03:00",
          day_of_week: daySelect.value || "Sun",
          interval_hours: nextCad === "weekly" ? 168 : nextCad === "daily" ? 24 : Number(intInput.value || 24),
        });
      });

      daySelect.addEventListener("change", () => {
        saveJobSchedule({
          cadence_type: "weekly",
          day_of_week: daySelect.value,
          run_time: timeInput.value || "03:00",
        });
      });

      timeInput.addEventListener("change", () => {
        if (!timeInput.value) return;
        saveJobSchedule({
          cadence_type: cadSelect.value,
          run_time: timeInput.value,
          day_of_week: daySelect.value || "Sun",
        });
      });

      intInput.addEventListener("change", () => {
        const hrs = Math.max(1, Math.min(168, Number(intInput.value || 24)));
        saveJobSchedule({
          cadence_type: "interval",
          interval_hours: hrs,
        });
      });

      prioSelect.addEventListener("change", () => {
        saveJobSchedule(
          { task_priority: prioSelect.value },
          `${displayName}: Task Priority set to ${prioLabels[prioSelect.value] || prioSelect.value}`
        );
      });

      missedChk.addEventListener("change", () => {
        saveJobSchedule(
          { run_if_missed: missedChk.checked },
          `${displayName}: Catch-Up ${missedChk.checked ? "ON" : "OFF"}`
        );
      });

      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = j.enabled ? "rr-btn rr-btn-success rr-btn-sm" : "rr-btn rr-btn-secondary rr-btn-sm";
      toggleBtn.textContent = j.enabled ? "✅ Enabled" : "Off";
      toggleBtn.addEventListener("click", () => {
        saveJobSchedule(
          { enabled: !j.enabled },
          `${displayName}: ${!j.enabled ? "Enabled" : "Disabled"}`
        );
      });

      controls.append(cadSelect, daySelect, timeInput, intInput, prioSelect, missedLabel, toggleBtn);
      row.append(left, controls);
      list.appendChild(row);
    }
  }

  async function runSystemDoctor() {
    const banner = $("doctor-summary-banner");
    const list = $("doctor-checks-list");
    if (banner) banner.textContent = "⏳ Running System Doctor health checks...";
    try {
      const { ok, data } = await apiFetch("/api/v1/doctor");
      if (!ok) return;
      state.doctor = data;
      if (banner) {
        banner.textContent = data.healthy
          ? `✅ All ${data.total} System Doctor checks passed (${data.passed}/${data.total} OK)`
          : `⚠️ ${data.passed}/${data.total} checks passed — review warnings below`;
      }
      if (list && Array.isArray(data.checks)) {
        list.replaceChildren();
        for (const chk of data.checks) {
          const row = document.createElement("div");
          row.className = "rr-health-item";
          const left = document.createElement("div");
          const st = document.createElement("strong");
          st.textContent = chk.label || chk.id;
          const meta = document.createElement("div");
          meta.className = "rr-cand-meta";
          meta.textContent = chk.detail || "";
          left.append(st, meta);

          const pill = document.createElement("span");
          pill.className = chk.ok ? "rr-pill rr-pill-ok" : "rr-pill rr-pill-warn";
          pill.textContent = chk.ok ? "✅ Healthy" : "⚠️ Attention";
          row.append(left, pill);
          list.appendChild(row);
        }
      }
    } catch (err) {
      if (banner) banner.textContent = `❌ System Doctor check failed: ${err.message}`;
    }
  }

  function syncNotificationsFormFromState() {
    const n = state.notifications;
    if (!n) return;
    const trayEl = $("notif-tray-toast");
    const discEl = $("notif-discord-enabled");
    const urlEl = $("notif-discord-url");
    if (trayEl) trayEl.checked = Boolean(n.tray_toast_enabled);
    if (discEl) discEl.checked = Boolean(n.discord_enabled);
    if (urlEl && document.activeElement !== urlEl) {
      urlEl.value = n.discord_webhook_url || "";
    }
  }

  async function loadNotificationsSettings() {
    try {
      const { ok, data } = await apiFetch("/api/v1/notifications");
      if (ok && data.notifications) {
        state.notifications = data.notifications;
        syncNotificationsFormFromState();
      }
    } catch (_) {}
  }

  async function loadConfigSnapshots() {
    const list = $("snapshots-list");
    if (!list) return;
    try {
      const { ok, data } = await apiFetch("/api/v1/config/snapshots");
      if (!ok) return;
      const snaps = Array.isArray(data.snapshots) ? data.snapshots : [];
      state.snapshots = snaps;
      list.replaceChildren();
      if (snaps.length === 0) {
        const empty = document.createElement("p");
        empty.className = "rr-muted";
        empty.textContent = "No configuration snapshots recorded yet.";
        list.appendChild(empty);
        return;
      }
      for (const s of snaps.slice(0, 8)) {
        const row = document.createElement("div");
        row.className = "rr-health-item";
        const left = document.createElement("div");
        const st = document.createElement("strong");
        st.textContent = s.filename;
        const meta = document.createElement("div");
        meta.className = "rr-cand-meta";
        meta.textContent = `${s.created_at} (${s.size_bytes} bytes)`;
        left.append(st, meta);

        const restoreBtn = document.createElement("button");
        restoreBtn.type = "button";
        restoreBtn.className = "rr-btn rr-btn-secondary rr-btn-sm";
        restoreBtn.textContent = "⏪ Restore";
        restoreBtn.addEventListener("click", async () => {
          const { ok: rOk, data: rData } = await apiFetch("/api/v1/config/snapshots/restore", {
            method: "POST",
            body: JSON.stringify({ filename: s.filename }),
          });
          if (rOk) {
            if (rData.config) applyServerConfig(rData.config);
            showToast(`Restored config snapshot ${s.filename}`, "ok");
            loadConfigSnapshots();
          } else {
            showToast(rData.error || "Snapshot restore failed", "err");
          }
        });
        row.append(left, restoreBtn);
        list.appendChild(row);
      }
    } catch (_) {}
  }

  function openOmniSearchModal() {
    const dlg = $("omni-search-dialog");
    if (!dlg) return;
    const inp = $("omni-search-input");
    if (inp) inp.value = "";
    renderOmniSearchResults("");
    if (!dlg.open) dlg.showModal();
    inp?.focus();
  }

  function renderOmniSearchResults(rawQuery) {
    const box = $("omni-search-results");
    if (!box) return;
    box.replaceChildren();
    const q = String(rawQuery || "").trim().toLowerCase();

    const entries = [
      { label: "📊 Switch to Queue & Staging", meta: "Tab 1 (Alt+1)", run: () => switchTab("dashboard") },
      { label: "🔬 Switch to Match Inspector", meta: "Tab 2 (Alt+2)", run: () => switchTab("inspector") },
      { label: "🎬 Switch to Promoted Library", meta: "Tab 3 (Alt+3)", run: () => switchTab("library") },
      { label: "📅 Switch to Schedules", meta: "Tab 4 (Alt+4)", run: () => switchTab("schedules") },
      { label: "🩺 Switch to System Doctor", meta: "Tab 5 (Alt+5)", run: () => switchTab("doctor") },
      { label: "📱 Switch to Remote & PWA", meta: "Tab 6 (Alt+6)", run: () => switchTab("remote") },
      { label: "⚙️ Switch to Settings & Lifecycle", meta: "Tab 7 (Alt+7)", run: () => switchTab("settings") },
      { label: "🚀 Scan & Stage Now", meta: "Pipeline Action", run: () => $("scan-btn")?.click() },
      { label: "⏸️ Suspend / Resume Child Media Processes", meta: "Engine Control", run: () => $("btn-suspend-procs")?.click() },
      { label: "📦 Export Sanitized Diagnostic Bundle (.zip)", meta: "System Doctor", run: () => $("btn-diag-bundle-doctor")?.click() },
    ];

    for (const it of state.queue.items || []) {
      entries.push({
        label: `🎞️ ${it.display_title || it.source_name}`,
        meta: `Queue (${it.stage_text || it.state})`,
        run: () => {
          if (it.state === "staged") openItemInInspector(it.id);
          else switchTab("dashboard");
        },
      });
    }

    for (const h of (state.history || []).slice(0, 40)) {
      entries.push({
        label: `📚 ${h.stem}`,
        meta: `Promoted Library (${h.category})`,
        run: () => {
          switchTab("library");
          state.libSearch = h.stem;
          const ls = $("lib-search");
          if (ls) ls.value = h.stem;
          renderHistoryTable();
        },
      });
    }

    const filtered = q
      ? entries.filter((e) => `${e.label} ${e.meta}`.toLowerCase().includes(q)).slice(0, 18)
      : entries.slice(0, 12);

    for (const ent of filtered) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "rr-omni-item";
      const left = document.createElement("span");
      left.textContent = ent.label;
      const right = document.createElement("span");
      right.className = "rr-cand-meta";
      right.textContent = ent.meta;
      btn.append(left, right);
      btn.addEventListener("click", () => {
        const dlg = $("omni-search-dialog");
        if (dlg && dlg.open) dlg.close();
        ent.run();
      });
      box.appendChild(btn);
    }
  }

  // -------------------------------------------------------------------------
  // Tab Switching & Keyboard Navigation
  // -------------------------------------------------------------------------
  function switchTab(tabName) {
    state.activeTab = tabName;
    for (const btn of document.querySelectorAll(".rr-tab[data-tab]")) {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    }
    for (const panel of document.querySelectorAll(".rr-tabpanel")) {
      const active = panel.id === `panel-${tabName}`;
      panel.classList.toggle("is-active", active);
      panel.hidden = !active;
    }
    if (tabName === "inspector") {
      syncInspectorSelect();
      renderInspectorDetail();
    } else if (tabName === "library") {
      loadHistory();
    } else if (tabName === "schedules") {
      loadSchedules();
    } else if (tabName === "doctor") {
      runSystemDoctor();
    } else if (tabName === "remote") {
      loadRemoteInfo();
    } else if (tabName === "settings") {
      loadNotificationsSettings();
      loadConfigSnapshots();
    }
  }

  // -------------------------------------------------------------------------
  // Event Listeners Wiring
  // -------------------------------------------------------------------------
  function wireControls() {
    // Sidebar Collapse Rail (`localStorage` persisted)
    const appShell = $("app-shell");
    const collapseBtn = $("sidebar-collapse-btn");
    try {
      if (localStorage.getItem("rr-sidebar-collapsed") === "1" && appShell) {
        appShell.classList.add("is-sidebar-collapsed");
      }
    } catch (_) {}
    collapseBtn?.addEventListener("click", () => {
      if (!appShell) return;
      const collapsed = appShell.classList.toggle("is-sidebar-collapsed");
      try {
        localStorage.setItem("rr-sidebar-collapsed", collapsed ? "1" : "0");
      } catch (_) {}
    });

    // Tabs
    const tabBtns = Array.from(document.querySelectorAll(".rr-tab[data-tab]"));
    for (const btn of tabBtns) {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
      btn.addEventListener("keydown", (e) => {
        const idx = tabBtns.indexOf(btn);
        if (e.key === "ArrowRight" || e.key === "ArrowDown") {
          e.preventDefault();
          const next = tabBtns[(idx + 1) % tabBtns.length];
          next.focus();
          switchTab(next.dataset.tab);
        } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
          e.preventDefault();
          const prev = tabBtns[(idx - 1 + tabBtns.length) % tabBtns.length];
          prev.focus();
          switchTab(prev.dataset.tab);
        }
      });
    }

    // Global Keyboard Shortcuts: Ctrl+K (Omni-Search), Ctrl+` (Terminal Drawer), Ctrl+S (Save), ? (Hotkeys), Alt+1..7
    window.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openOmniSearchModal();
      } else if ((e.ctrlKey || e.metaKey) && e.key === "`") {
        e.preventDefault();
        toggleTerminalDrawer();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        saveAllDirtyPaths()
          .then(() => showToast("Saved Redroom configuration", "ok", 1800))
          .catch((err) => showToast(`Save failed: ${err.message || err}`, "err", 3200));
      } else if (e.altKey && !e.ctrlKey && !e.metaKey && /^[1-7]$/.test(e.key)) {
        e.preventDefault();
        const tabOrder = ["dashboard", "inspector", "library", "schedules", "doctor", "remote", "settings"];
        const targetTab = tabOrder[Number(e.key) - 1];
        if (targetTab) switchTab(targetTab);
      } else if (
        e.key === "?" &&
        !e.ctrlKey &&
        !e.metaKey &&
        !["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement?.tagName || "").toUpperCase())
      ) {
        e.preventDefault();
        const hkDlg = $("hotkeys-dialog");
        if (hkDlg && !hkDlg.open) hkDlg.showModal();
      }
    });

    $("btn-omni-search")?.addEventListener("click", () => openOmniSearchModal());
    $("omni-search-input")?.addEventListener("input", (e) => renderOmniSearchResults(e.target.value));
    $("btn-hotkeys-help")?.addEventListener("click", () => {
      const hkDlg = $("hotkeys-dialog");
      if (hkDlg && !hkDlg.open) hkDlg.showModal();
    });

    $("drawer-toggle-btn")?.addEventListener("click", () => toggleTerminalDrawer());
    $("drawer-close-btn")?.addEventListener("click", () => toggleTerminalDrawer(false));

    // Top Command Bar Actions
    $("watcher-toggle")?.addEventListener("change", async (e) => {
      const enabled = e.target.checked;
      try {
        const { ok, data } = await apiFetch("/api/v1/watcher", {
          method: "POST",
          body: JSON.stringify({ enabled }),
        });
        if (!ok) {
          e.target.checked = !enabled;
          renderProgressAndGlobalControls();
          showToast(data.error || "Failed to toggle Auto Watcher", "err");
        } else {
          state.queue.watcher_active = Boolean(data.watcher_active ?? enabled);
          renderProgressAndGlobalControls();
          showToast(
            state.queue.watcher_active ? "Auto Watcher enabled" : "Auto Watcher stopped",
            state.queue.watcher_active ? "ok" : "info",
            2200
          );
          syncStateQuietly();
        }
      } catch (err) {
        e.target.checked = !enabled;
        renderProgressAndGlobalControls();
        showToast(err.message, "err");
      }
    });

    $("autopromote-toggle")?.addEventListener("change", (e) => {
      updateServerConfig({ auto_promote: e.target.checked });
    });

    $("dryrun-toggle")?.addEventListener("change", async (e) => {
      const enabled = e.target.checked;
      try {
        const { ok, data } = await apiFetch("/api/v1/engine/dry-run", {
          method: "POST",
          body: JSON.stringify({ enabled }),
        });
        if (ok) {
          state.queue.dry_run = Boolean(data.dry_run);
          state.config.dry_run = Boolean(data.dry_run);
          renderProgressAndGlobalControls();
          showToast(
            data.dry_run
              ? "🧪 Dry-Run Simulation enabled (promotions log without moving files)"
              : "Live Promotion mode active",
            data.dry_run ? "warn" : "ok",
            2600
          );
        }
      } catch (err) {
        e.target.checked = !enabled;
        showToast(err.message, "err");
      }
    });

    $("btn-suspend-procs")?.addEventListener("click", async () => {
      const targetSuspend = !state.queue.processes_suspended;
      try {
        const { ok, data } = await apiFetch("/api/v1/engine/suspend", {
          method: "POST",
          body: JSON.stringify({ suspend: targetSuspend }),
        });
        if (ok) {
          state.queue.processes_suspended = Boolean(data.suspended);
          renderProgressAndGlobalControls();
          showToast(
            data.suspended
              ? `⏸️ Suspended ${data.count || 0} child media process(es)`
              : `▶️ Resumed ${data.count || 0} child media process(es)`,
            data.suspended ? "warn" : "ok",
            2800
          );
        }
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $("scan-btn")?.addEventListener("click", async () => {
      await saveAllDirtyPaths();
      try {
        const { ok, data } = await apiFetch("/api/v1/scan", { method: "POST" });
        if (ok) {
          state.queue.scan_running = true;
          renderProgressAndGlobalControls();
          showToast("Scan & Stage started", "ok", 2200);
          window.setTimeout(() => syncStateQuietly(), 300);
        } else {
          showToast(data.error || "Scan already running", "warn");
        }
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $("cancel-btn")?.addEventListener("click", async () => {
      try {
        await apiFetch("/api/v1/scan/cancel", { method: "POST" });
        showToast("Cancelling active scan...", "warn");
        window.setTimeout(() => syncStateQuietly(), 350);
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $("btn-stop-all")?.addEventListener("click", async () => {
      try {
        const { ok, data } = await apiFetch("/api/v1/engine/stop_all", { method: "POST" });
        if (ok) {
          showToast(
            `🛑 Emergency Stop: Halted active scans/AI/watcher & terminated ${data.killed_subprocesses || 0} child media process(es)`,
            "warn",
            4500
          );
          await loadFullState();
        } else {
          showToast(data.error || "Stop All failed", "err");
        }
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $("promote-all-btn")?.addEventListener("click", async () => {
      try {
        const { ok, data } = await apiFetch("/api/v1/promote-all", { method: "POST" });
        if (ok) {
          const deferredN = Number(data.deferred_collisions || 0);
          showToast(
            deferredN > 0
              ? `Promoted ${data.promoted_count || 0} verified item(s) • ${deferredN} collision(s) deferred for Keep Both / Replace resolution`
              : `Promoted ${data.promoted_count || 0} verified item(s) to Processed`,
            deferredN > 0 ? "warn" : "ok",
            deferredN > 0 ? 4800 : 3200
          );
        }
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    // Path Inputs & Dual-Mode Browse Buttons
    for (const id of ["cfg-source-dir", "cfg-processed-dir", "cfg-scratch-dir"]) {
      const el = $(id);
      if (!el) continue;
      el.addEventListener("input", () => markUnsavedState(true));
      el.addEventListener("change", () => savePathInput(id));
      el.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          savePathInput(id);
          el.blur();
        }
      });
    }

    for (const btn of document.querySelectorAll("[data-browse-target]")) {
      btn.addEventListener("click", () => {
        handleBrowseClick(btn.dataset.browseTarget, btn.dataset.browseMode || "auto");
      });
    }

    // Folder Picker Modal Navigation
    $("fp-roots-btn")?.addEventListener("click", () => loadFolderPickerDirectory(""));
    $("fp-up-btn")?.addEventListener("click", () => loadFolderPickerDirectory(state.fpParentPath || ""));
    $("fp-go-btn")?.addEventListener("click", () => {
      loadFolderPickerDirectory($("fp-current-path")?.value.trim() || "");
    });
    $("fp-current-path")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        loadFolderPickerDirectory(e.target.value.trim());
      }
    });

    // Pipeline Options Bar
    for (const btn of document.querySelectorAll("#threshold-pills .rr-seg-btn")) {
      btn.addEventListener("click", () => {
        updateServerConfig({ confidence_threshold: Number(btn.dataset.threshold) });
      });
    }
    $("cfg-subtitles")?.addEventListener("change", (e) => updateServerConfig({ subtitle_mode: e.target.value }));
    $("cfg-priority")?.addEventListener("change", (e) => updateServerConfig({ process_priority_name: e.target.value }));
    $("cfg-ai-mode")?.addEventListener("change", (e) => updateServerConfig({ ai_escalation_mode: e.target.value }));
    $("cfg-deep-scan")?.addEventListener("change", (e) => updateServerConfig({ deep_scan: e.target.checked }));
    $("cfg-asr-fallback")?.addEventListener("change", (e) =>
      updateServerConfig({ enable_asr_fallback: e.target.checked })
    );
    $("cfg-auto-split")?.addEventListener("change", (e) =>
      updateServerConfig({ enable_auto_split: e.target.checked })
    );
    $("cfg-keep-source")?.addEventListener("change", (e) =>
      updateServerConfig({ keep_source_on_promote: e.target.checked })
    );
    $("cfg-verify-promotions")?.addEventListener("change", (e) =>
      updateServerConfig({ verify_promotions: e.target.checked })
    );
    $("cfg-tier4-auto")?.addEventListener("change", (e) =>
      updateServerConfig({ enable_tier4_auto: e.target.checked })
    );
    $("set-multipart-mode")?.addEventListener("change", (e) =>
      updateServerConfig({ multipart_handling_mode: e.target.value })
    );
    $("set-subtitle-delivery-mode")?.addEventListener("change", (e) =>
      updateServerConfig({ subtitle_delivery_mode: e.target.value })
    );
    $("set-tv-ordering-source")?.addEventListener("change", (e) =>
      updateServerConfig({ tv_episode_ordering_source: e.target.value })
    );

    // Queue Filters & Controls
    for (const btn of document.querySelectorAll("#queue-filter-pills .rr-seg-btn")) {
      btn.addEventListener("click", () => {
        state.queueFilter = btn.dataset.filter || "all";
        for (const b of document.querySelectorAll("#queue-filter-pills .rr-seg-btn")) {
          b.classList.toggle("is-active", b === btn);
        }
        renderQueueTable();
      });
    }
    $("queue-search")?.addEventListener("input", (e) => {
      state.queueSearch = e.target.value;
      renderQueueTable();
    });
    $("solve-folder-btn")?.addEventListener("click", (e) => {
      handleSolveFolder(e.currentTarget, false);
    });
    $("tier4-folder-btn")?.addEventListener("click", (e) => {
      handleSolveFolder(e.currentTarget, true);
    });
    $("ai-status-pill")?.addEventListener("click", () => {
      switchTab("settings");
      window.setTimeout(() => {
        $("set-gemini-key")?.focus();
      }, 60);
    });
    $("reload-staging-btn")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/queue/reload", { method: "POST" });
      if (ok && data.queue) {
        applyQueuePayload(data.queue);
        showToast(`Reloaded ${data.staged_count} staged item(s) from disk`, "ok", 2200);
      }
    });
    $("btn-force-clear-staging")?.addEventListener("click", async () => {
      const { confirmed } = await askConfirmation({
        title: "Clear & Reload Staging?",
        body: "This stops any active scans/AI work and wipes all staged copies inside .staging so you can start with a clean queue. Your raw source MKV rips in Source are 100% preserved and untouched.",
        confirmLabel: "🧹 Clear .staging Now",
        confirmClass: "rr-btn rr-btn-danger",
      });
      if (!confirmed) return;
      try {
        const { ok, data } = await apiFetch("/api/v1/staging/force_clear", { method: "POST" });
        if (ok) {
          showToast(
            `🧹 Cleared .staging (${data.purged_entries || 0} entries, ${data.freed_mb || 0} MB freed; raw source rips untouched)`,
            "ok",
            4500
          );
          await loadFullState();
        } else {
          showToast(data.error || "Could not clear .staging", "err");
        }
      } catch (err) {
        showToast(err.message, "err");
      }
    });
    $("toggle-inline-term-btn")?.addEventListener("click", (e) => {
      state.inlineTermHidden = !state.inlineTermHidden;
      const card = $("inline-terminal-card");
      if (card) card.hidden = state.inlineTermHidden;
      e.currentTarget.textContent = state.inlineTermHidden ? "Show Log" : "Hide Log";
    });

    // Terminal Actions (Inline + Global Drawer)
    $("inline-log-level")?.addEventListener("change", (e) => setTerminalLogLevelFilter(e.target.value));
    $("drawer-log-level")?.addEventListener("change", (e) => setTerminalLogLevelFilter(e.target.value));
    $("open-logs-btn")?.addEventListener("click", openPersistentLogsFolder);
    $("drawer-open-logs-btn")?.addEventListener("click", openPersistentLogsFolder);
    $("copy-logs-btn")?.addEventListener("click", copyVisibleEngineLogs);
    $("drawer-copy-logs-btn")?.addEventListener("click", copyVisibleEngineLogs);
    $("clear-logs-btn")?.addEventListener("click", clearVisibleEngineLogs);
    $("drawer-clear-logs-btn")?.addEventListener("click", clearVisibleEngineLogs);

    // Inspector Controls
    $("inspector-select")?.addEventListener("change", (e) => {
      state.inspectedId = e.target.value;
      state.lastInspectedPopulatedId = "";
      renderInspectorDetail();
    });
    $("insp-preview-btn")?.addEventListener("click", () => {
      const item = getStagedItems().find((it) => it.id === state.inspectedId);
      if (item) openMediaViewer({ itemId: item.id, variant: "0" });
    });
    $("insp-consult-btn")?.addEventListener("click", () => {
      const item = getStagedItems().find((it) => it.id === state.inspectedId);
      if (item) handleConsultItem(item, false);
    });
    $("insp-tier4-btn")?.addEventListener("click", () => {
      const item = getStagedItems().find((it) => it.id === state.inspectedId);
      if (item) handleConsultItem(item, true);
    });
    $("insp-promote-btn")?.addEventListener("click", () => {
      const item = getStagedItems().find((it) => it.id === state.inspectedId);
      if (item) handlePromoteItem(item);
    });
    $("insp-remove-btn")?.addEventListener("click", () => {
      const item = getStagedItems().find((it) => it.id === state.inspectedId);
      if (item) handleRemoveItem(item);
    });

    $("tmdb-type")?.addEventListener("change", (e) => {
      const seasonEl = $("tmdb-season");
      if (seasonEl) seasonEl.disabled = e.target.value === "movie";
    });

    $("tmdb-search-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const item = getStagedItems().find((it) => it.id === state.inspectedId);
      if (!item) return;
      const q = $("tmdb-query")?.value.trim() || "";
      const type = $("tmdb-type")?.value || "tv";
      const season = $("tmdb-season")?.value || "1";
      const year = $("tmdb-year")?.value || "";
      const resultsBox = $("tmdb-results");
      if (!q || !resultsBox) return;

      resultsBox.replaceChildren();
      const loading = document.createElement("p");
      loading.className = "rr-muted";
      loading.textContent = "Querying TMDB...";
      resultsBox.appendChild(loading);

      try {
        const params = new URLSearchParams({ q, type, season, year });
        const { ok, data } = await apiFetch(`/api/v1/tmdb/search?${params.toString()}`);
        resultsBox.replaceChildren();
        if (!ok || !Array.isArray(data.results) || data.results.length === 0) {
          const empty = document.createElement("p");
          empty.className = "rr-muted";
          empty.textContent = data.error || "No TMDB matches found. Try adjusting title, season (0 = Specials), or year.";
          resultsBox.appendChild(empty);
          return;
        }

        if (data.media_type === "movie") {
          for (const mov of data.results) {
            resultsBox.appendChild(buildCandidateCard(item, { ...mov, is_movie: true }));
          }
        } else {
          for (const show of data.results) {
            for (const ep of show.episodes || []) {
              resultsBox.appendChild(
                buildCandidateCard(item, {
                  is_movie: false,
                  show_title: show.title,
                  show_year: show.year,
                  show_tmdb_id: show.tmdb_id,
                  tvdb_id: show.tvdb_id,
                  season_num: ep.season_num,
                  episode_num: ep.episode_num,
                  episode_title: ep.episode_title,
                  runtime_min: ep.runtime_min,
                  overview: ep.overview,
                })
              );
            }
          }
        }
      } catch (err) {
        resultsBox.replaceChildren();
        showToast(err.message, "err");
      }
    });

    $("ov-type")?.addEventListener("change", syncCustomOverrideFieldVisibility);
    $("custom-override-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      if (!state.inspectedId) return;
      const isMov = $("ov-type")?.value === "movie";
      applyManualOverride(state.inspectedId, {
        is_movie: isMov,
        title: $("ov-title")?.value.trim(),
        year: Number($("ov-year")?.value || 2000),
        season_num: isMov ? null : Number($("ov-season")?.value ?? 1),
        episode_num: isMov ? null : Number($("ov-episode")?.value ?? 1),
        episode_title: isMov ? null : $("ov-episode-title")?.value.trim(),
        source_type: $("ov-source-type")?.value || "BR",
        edition_tag: $("ov-edition")?.value.trim() || "",
      });
    });

    // Unified Library Tab
    for (const btn of document.querySelectorAll("#lib-filter-pills .rr-seg-btn")) {
      btn.addEventListener("click", () => {
        state.libFilter = btn.dataset.libFilter || "all";
        for (const b of document.querySelectorAll("#lib-filter-pills .rr-seg-btn")) {
          b.classList.toggle("is-active", b === btn);
        }
        loadHistory(1, false);
      });
    }
    for (const btn of document.querySelectorAll("#lib-source-pills .rr-seg-btn")) {
      btn.addEventListener("click", () => {
        state.libSource = btn.dataset.libSource || "all";
        for (const b of document.querySelectorAll("#lib-source-pills .rr-seg-btn")) {
          b.classList.toggle("is-active", b === btn);
        }
        loadHistory(1, false);
      });
    }
    $("lib-search")?.addEventListener("input", (e) => {
      state.libSearch = e.target.value;
      if (state.libSearchTimer) window.clearTimeout(state.libSearchTimer);
      state.libSearchTimer = window.setTimeout(() => {
        loadHistory(1, false);
      }, 250);
    });
    $("lib-refresh-btn")?.addEventListener("click", () => loadHistory(1, true));
    $("lib-page-prev")?.addEventListener("click", () => {
      if (state.libPage > 1) loadHistory(state.libPage - 1, false);
    });
    $("lib-page-next")?.addEventListener("click", () => {
      if (state.libPage < state.libTotalPages) loadHistory(state.libPage + 1, false);
    });
    $("lib-page-limit")?.addEventListener("change", (e) => {
      state.libLimit = Math.max(10, Math.min(500, Number(e.target.value) || 100));
      loadHistory(1, false);
    });

    // Remote & PWA Tab
    $("refresh-remote-btn")?.addEventListener("click", () => loadRemoteInfo());
    $("ts-enable-btn")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/remote/tailscale", {
        method: "POST",
        body: JSON.stringify({ enabled: true }),
      });
      showToast(data.message || (ok ? "Tailscale HTTPS enabled" : "Tailscale Serve failed"), ok ? "ok" : "warn");
      loadRemoteInfo();
    });
    $("ts-disable-btn")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/remote/tailscale", {
        method: "POST",
        body: JSON.stringify({ enabled: false }),
      });
      showToast(data.message || "Tailscale HTTPS disabled", ok ? "info" : "warn");
      loadRemoteInfo();
    });

    $("pin-setup-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const pinVal = $("new-pin-input")?.value.trim() || "";
      if (pinVal.length < 4) {
        showToast("Admin PIN/Password must be at least 4 characters.", "warn");
        return;
      }
      const { ok, data } = await apiFetch("/api/v1/auth/pin", {
        method: "POST",
        body: JSON.stringify({ pin: pinVal }),
      });
      if (ok) {
        $("new-pin-input").value = "";
        showToast("Remote Admin PIN saved (30-day session cookie active)", "ok");
        loadRemoteInfo();
      } else {
        showToast(data.error || "Failed to update PIN", "err");
      }
    });

    $("clear-pin-btn")?.addEventListener("click", async () => {
      const { confirmed } = await askConfirmation({
        title: "Clear Remote Admin PIN?",
        body: "Clearing the PIN switches Redroom back to open LAN / Tailscale convenience mode (no PIN prompt on your local network).",
        confirmLabel: "Clear PIN",
        confirmClass: "rr-btn rr-btn-primary",
      });
      if (!confirmed) return;
      const { ok } = await apiFetch("/api/v1/auth/pin", {
        method: "POST",
        body: JSON.stringify({ clear: true }),
      });
      if (ok) {
        showToast("Remote Admin PIN cleared", "info");
        loadRemoteInfo();
      }
    });

    $("toggle-token-vis-btn")?.addEventListener("click", (e) => {
      const inp = $("api-token-display");
      if (!inp) return;
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      e.currentTarget.textContent = show ? "Hide" : "Show";
    });
    $("copy-token-btn")?.addEventListener("click", async () => {
      const val = $("api-token-display")?.value || "";
      if (!val) return;
      try {
        await navigator.clipboard.writeText(val);
        showToast("Copied Redroom API Token", "ok", 2000);
      } catch (_) {}
    });
    $("rotate-token-btn")?.addEventListener("click", async () => {
      const { confirmed } = await askConfirmation({
        title: "Rotate API Token?",
        body: "Any automation scripts using the previous X-Redroom-Token will need the new token.",
        confirmLabel: "Rotate Token",
        confirmClass: "rr-btn rr-btn-primary",
      });
      if (!confirmed) return;
      const { ok, data } = await apiFetch("/api/v1/auth/token/rotate", { method: "POST" });
      if (ok && data.api_token) {
        const inp = $("api-token-display");
        if (inp) inp.value = data.api_token;
        showToast("API Token rotated", "ok");
      }
    });

    // Settings & Lifecycle Tab
    $("toggle-gemini-vis-btn")?.addEventListener("click", (e) => {
      const inp = $("set-gemini-key");
      const btn = e.currentTarget;
      if (!inp || !btn) return;
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
      btn.setAttribute("aria-pressed", show ? "true" : "false");
      btn.setAttribute("aria-label", show ? "Hide Gemini API Key" : "Show Gemini API Key");
    });

    $("clear-gemini-key-btn")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      if (btn) btn.disabled = true;
      try {
        const saved = await updateServerConfig({ clear_gemini_api_key: true });
        if (saved) {
          if ($("set-gemini-key")) $("set-gemini-key").value = "";
          showToast("Cleared saved Gemini API key from Redroom config", "info");
        }
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    $("test-ai-btn")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      if (btn) {
        btn.disabled = true;
        btn.textContent = "⏳ Testing AI...";
      }
      try {
        // Save any newly typed AI key / Local LLM / CLI path before testing
        const pendingPatch = {};
        const gemVal = $("set-gemini-key")?.value.trim();
        const localUrl = $("set-local-openai-url")?.value.trim();
        const localModel = $("set-local-model-name")?.value.trim();
        const cliPath = $("set-agy-cli-path")?.value.trim();
        if (gemVal) pendingPatch.gemini_api_key = gemVal;
        if (localUrl !== undefined && localUrl !== (state.config.ai_local_openai_url || "")) {
          pendingPatch.ai_local_openai_url = localUrl;
        }
        if (localModel !== undefined && localModel !== (state.config.ai_local_model_name || "")) {
          pendingPatch.ai_local_model_name = localModel;
        }
        if (cliPath !== undefined && cliPath !== (state.config.antigravity_cli_path || "")) {
          pendingPatch.antigravity_cli_path = cliPath;
        }
        if (Object.keys(pendingPatch).length > 0) {
          const saved = await updateServerConfig(pendingPatch);
          if (saved && gemVal && $("set-gemini-key")) {
            $("set-gemini-key").value = "";
          }
        }

        const { ok, data } = await apiFetch("/api/v1/ai/test", { method: "POST" });
        if (data?.runtime) {
          state.config.ai_runtime = data.runtime;
          renderAiRuntimeStatus(state.config);
        }
        const summaryBox = $("ai-runtime-summary");
        if (ok && data?.ok) {
          const msg = `${data.message || "Antigravity AI ready"} (${data.latency_ms ?? 0}ms)`;
          if (summaryBox) summaryBox.textContent = `✅ ${msg}`;
          showToast(msg, "ok", 4500);
        } else {
          const errMsg = data?.message || data?.error || "Live AI connection not ready — add a Gemini API key or Local LLM URL.";
          if (summaryBox) summaryBox.textContent = `⚠️ ${errMsg}`;
          showToast(errMsg, "warn", 5200);
        }
        syncStateQuietly();
      } catch (err) {
        showToast(`AI connection test error: ${err.message}`, "err");
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = "🧪 Test AI Connection";
        }
      }
    });

    $("advanced-settings-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const saveBtn = $("save-settings-btn");
      if (saveBtn) saveBtn.disabled = true;
      try {
        const libsRaw = $("cfg-media-libraries")?.value || "";
        const mediaLibraries = libsRaw
          .split(/\r?\n/)
          .map((s) => s.trim())
          .filter(Boolean);
        const patch = {
          stall_timeout_seconds: Number($("set-stall-timeout")?.value || 90),
          file_stability_seconds: Number($("set-stability-sec")?.value || 15),
          movie_runtime_tolerance_pct: Number($("set-movie-tol")?.value || 15),
          tv_runtime_tolerance_pct: Number($("set-tv-tol")?.value || 12),
          process_priority_name: $("set-process-priority")?.value || $("cfg-priority")?.value || "high",
          multipart_handling_mode: $("set-multipart-mode")?.value || "merge",
          subtitle_delivery_mode: $("set-subtitle-delivery-mode")?.value || "both",
          tv_episode_ordering_source: $("set-tv-ordering-source")?.value || "tvdb_aired",
          ai_local_openai_url: $("set-local-openai-url")?.value.trim() || "",
          ai_local_model_name: $("set-local-model-name")?.value.trim() || "gemma3",
          antigravity_cli_path: $("set-agy-cli-path")?.value.trim() || "",
          enable_tier4_auto: Boolean($("set-tier4-auto")?.checked),
          write_hash_sidecars_on_promote: Boolean($("set-write-hash-sidecars")?.checked),
          auto_align_with_sister_apps: Boolean($("set-auto-align-sisters")?.checked),
          media_libraries: mediaLibraries,
        };
        const tmdbVal = $("set-tmdb-key")?.value.trim();
        const gemVal = $("set-gemini-key")?.value.trim();
        if (tmdbVal) patch.tmdb_api_key = tmdbVal;
        if (gemVal) patch.gemini_api_key = gemVal;

        const saved = await updateServerConfig(patch);
        if (saved) {
          if ($("set-tmdb-key")) $("set-tmdb-key").value = "";
          if ($("set-gemini-key")) $("set-gemini-key").value = "";
          await loadFullState();
          showToast("Saved Redroom engine & Antigravity AI settings", "ok");
        }
      } finally {
        if (saveBtn) saveBtn.disabled = false;
      }
    });

    // Accessible validation bridge (`required-field-feedback`) for adding pathed forensic binaries
    const newToolIdInput = $("new-tool-id");
    const newToolIdErr = $("new-tool-id-err");
    const newToolPathInput = $("new-tool-path");
    const newToolPathErr = $("new-tool-path-err");

    const syncForensicFieldValidity = (inputEl, errEl) => {
      if (!inputEl) return true;
      const valid = inputEl.checkValidity();
      inputEl.setAttribute("aria-invalid", valid ? "false" : "true");
      if (errEl) errEl.hidden = valid;
      return valid;
    };

    for (const [inpEl, errEl] of [
      [newToolIdInput, newToolIdErr],
      [newToolPathInput, newToolPathErr],
    ]) {
      if (!inpEl) continue;
      inpEl.addEventListener("blur", () => {
        if (inpEl.value.length > 0 || inpEl.dataset.touched === "1") {
          inpEl.dataset.touched = "1";
          syncForensicFieldValidity(inpEl, errEl);
        }
      });
      inpEl.addEventListener("input", () => {
        if (inpEl.getAttribute("aria-invalid") === "true" || inpEl.dataset.touched === "1") {
          syncForensicFieldValidity(inpEl, errEl);
        }
      });
    }

    $("add-forensic-tool-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (newToolIdInput) {
        newToolIdInput.value = newToolIdInput.value.trim().toLowerCase();
        newToolIdInput.dataset.touched = "1";
      }
      if (newToolPathInput) {
        newToolPathInput.value = newToolPathInput.value.trim();
        newToolPathInput.dataset.touched = "1";
      }
      const idOk = syncForensicFieldValidity(newToolIdInput, newToolIdErr);
      const pathOk = syncForensicFieldValidity(newToolPathInput, newToolPathErr);
      if (!idOk) {
        newToolIdInput?.focus();
        return;
      }
      if (!pathOk) {
        newToolPathInput?.focus();
        return;
      }

      const addBtn = $("add-forensic-tool-btn");
      if (addBtn) addBtn.disabled = true;
      try {
        const keyVal = newToolIdInput.value;
        const pathVal = newToolPathInput.value;
        const saved = await updateServerConfig({
          forensic_tool_paths: { [keyVal]: pathVal },
        });
        if (saved) {
          newToolIdInput.value = "";
          newToolPathInput.value = "";
          delete newToolIdInput.dataset.touched;
          delete newToolPathInput.dataset.touched;
          newToolIdInput.removeAttribute("aria-invalid");
          newToolPathInput.removeAttribute("aria-invalid");
          if (newToolIdErr) newToolIdErr.hidden = true;
          if (newToolPathErr) newToolPathErr.hidden = true;
          showToast(`Registered pathed Tier 4 tool '${keyVal}'`, "ok", 2800);
        }
      } finally {
        if (addBtn) addBtn.disabled = false;
      }
    });

    $("autostart-toggle")?.addEventListener("change", async (e) => {
      const enabled = e.target.checked;
      const { ok, data } = await apiFetch("/api/v1/system/autostart", {
        method: "POST",
        body: JSON.stringify({ enabled }),
      });
      if (ok) {
        showToast(enabled ? "Enabled Windows login autostart" : "Removed Windows login autostart", "ok");
      } else {
        e.target.checked = !enabled;
        showToast(data.error || "Could not update Windows Startup entry", "err");
      }
    });

    $("clean-dryrun-btn")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/clean", {
        method: "POST",
        body: JSON.stringify({ dry_run: true, max_age_hours: 0 }),
      });
      if (ok) {
        showToast(
          `Preview: ${data.mb_freed} MB reclaimable (${data.scratch_files_removed} scratch files, ${data.orphan_dirs_removed} orphan dirs)`,
          "info",
          4500
        );
      }
    });

    $("clean-exec-btn")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/clean", {
        method: "POST",
        body: JSON.stringify({ dry_run: false, max_age_hours: 0 }),
      });
      if (ok) {
        showToast(`Reclaimed ${data.mb_freed} MB of temporary scratch space`, "ok");
      }
    });

    $("shutdown-engine-btn")?.addEventListener("click", async () => {
      const { confirmed } = await askConfirmation({
        title: "Shut Down Redroom Engine?",
        body: "This stops the background Redroom web server (:5180), system tray icon, and any active processes. Closing the browser window alone leaves the tray daemon running at 0 MB UI RAM.",
        confirmLabel: "⏻ Shut Down Engine",
        confirmClass: "rr-btn rr-btn-danger",
      });
      if (!confirmed) return;
      try {
        state.engineStopped = true;
        await apiFetch("/api/v1/system/shutdown", { method: "POST" });
        closeSSE();
        setSSEStatus(false, "Stopped");
      try {
        window.close();
      } catch (_) {}
        showToast("Redroom Engine shut down.", "warn", 6000);
      } catch (_) {}
    });

    // Table Sorting & Bulk Selection
    for (const th of document.querySelectorAll("#queue-table th.rr-sortable[data-sort-col]")) {
      th.addEventListener("click", () => {
        const col = th.dataset.sortCol;
        if (state.queueSortCol === col) state.queueSortAsc = !state.queueSortAsc;
        else {
          state.queueSortCol = col;
          state.queueSortAsc = true;
        }
        renderQueueTable();
      });
    }
    for (const th of document.querySelectorAll("#lib-table th.rr-sortable")) {
      th.addEventListener("click", () => {
        const col = th.dataset.sortCol || th.dataset.libSort;
        if (!col) return;
        if (state.libSortCol === col) state.libSortAsc = !state.libSortAsc;
        else {
          state.libSortCol = col;
          state.libSortAsc = true;
        }
        loadHistory(1, false);
      });
    }

    $("queue-select-all")?.addEventListener("change", (e) => {
      const checked = e.target.checked;
      const items = (state.queue.items || []).filter(itemMatchesQueueFilter);
      if (checked) {
        for (const it of items) state.selectedQueueIds.add(it.id);
      } else {
        state.selectedQueueIds.clear();
      }
      renderQueueTable();
    });

    // CSV & JSON Table Exports
    const getQueueExportRows = () =>
      (state.queue.items || []).filter(itemMatchesQueueFilter).map((it) => ({
        id: it.id,
        display_title: it.display_title || it.source_name,
        source_name: it.source_name,
        state: it.state,
        stage_text: it.stage_text || it.state,
        confidence_pct: it.confidence_pct,
        is_verified: it.is_verified,
        subtitles_badge: it.subtitles_badge || "None",
        size_gb: it.size_gb,
        runtime_min: it.runtime_min,
      }));
    $("btn-queue-export-csv")?.addEventListener("click", () =>
      exportTableData(getQueueExportRows(), "redroom-queue", "csv")
    );
    $("btn-queue-export-json")?.addEventListener("click", () =>
      exportTableData(getQueueExportRows(), "redroom-queue", "json")
    );

    const getLibExportRows = () =>
      (state.history || []).map((it) => ({
        stem: it.stem,
        relative_path: it.relative_path,
        category: it.category,
        subtitles_badge: it.subtitles_badge || "None",
        size_gb: it.size_gb,
        crc32: it.crc32 || "",
        crc_verified: Boolean(it.crc_verified),
        promoted_at: it.promoted_at,
      }));
    $("btn-lib-export-csv")?.addEventListener("click", () =>
      exportTableData(getLibExportRows(), "redroom-promoted-library", "csv")
    );
    $("btn-lib-export-json")?.addEventListener("click", () =>
      exportTableData(getLibExportRows(), "redroom-promoted-library", "json")
    );

    // Schedules Tab Controls
    const updateLoadGuardSettings = async (patch, msg) => {
      const { ok, data } = await apiFetch("/api/v1/scheduler/update", {
        method: "POST",
        body: JSON.stringify(patch),
      });
      if (ok && data.scheduler) {
        state.scheduler = data.scheduler;
        renderSchedules();
        if (msg) showToast(msg, "ok", 2200);
      }
    };
    $("sched-auto-defer-chk")?.addEventListener("change", (e) => {
      updateLoadGuardSettings(
        { auto_defer_enabled: Boolean(e.target.checked) },
        `Smart Heavy-Load Auto-Deferral ${e.target.checked ? "enabled" : "disabled"}`
      );
    });
    $("sched-cpu-thresh")?.addEventListener("change", (e) => {
      const val = Math.max(30, Math.min(95, Number(e.target.value) || 65));
      e.target.value = String(val);
      updateLoadGuardSettings(
        { auto_defer_cpu_threshold: val },
        `Auto-defer CPU threshold set to ${val}%`
      );
    });
    $("sched-fullscreen-chk")?.addEventListener("change", (e) => {
      updateLoadGuardSettings(
        { auto_defer_fullscreen: Boolean(e.target.checked) },
        `Fullscreen / D3D Game Guard ${e.target.checked ? "enabled" : "disabled"}`
      );
    });
    $("btn-sched-defer-60")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/scheduler/defer", {
        method: "POST",
        body: JSON.stringify({ minutes: 60 }),
      });
      if (ok && data.scheduler) {
        state.scheduler = data.scheduler;
        renderSchedules();
        showToast("⏸️ Deferred scheduled maintenance jobs for 60 minutes", "warn", 2600);
      }
    });
    $("btn-sched-resume")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/scheduler/defer", {
        method: "POST",
        body: JSON.stringify({ minutes: 0 }),
      });
      if (ok && data.scheduler) {
        state.scheduler = data.scheduler;
        renderSchedules();
        showToast("▶️ Resumed scheduled maintenance jobs", "ok", 2200);
      }
    });

    // System Doctor & Backup / Diagnostic Bundle Controls
    $("btn-run-doctor")?.addEventListener("click", () => runSystemDoctor());
    $("btn-apply-coexistence")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/coexistence/apply-recommendations", {
        method: "POST",
        body: JSON.stringify({ preset: "align_housekeeping_media_parity" }),
      });
      if (ok) {
        const banner = $("rr-coexistence-banner");
        if (banner) banner.hidden = true;
        showToast("🤝 Aligned shared library coexistence settings with Housekeeping (snapshot saved)", "ok", 3800);
        await loadFullState();
      } else {
        showToast(data?.error || "Failed to apply coexistence preset", "err");
      }
    });
    $("btn-backup-now")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/system/backup", { method: "POST" });
      if (ok) {
        showToast(`💾 Created state backup ${data.filename || ""} (${data.size_bytes || 0} bytes)`, "ok", 3800);
      } else {
        showToast(data.error || "State backup failed", "err");
      }
    });

    const handleDiagnosticBundle = async () => {
      const { ok, data } = await apiFetch("/api/v1/system/diagnostic-bundle", { method: "POST" });
      if (ok) {
        showToast(
          `📦 Created sanitized diagnostic bundle: ${data.filename || "bundle.zip"} (${data.size_bytes || 0} bytes)`,
          "ok",
          4200
        );
      } else {
        showToast(data.error || "Could not create diagnostic bundle", "err");
      }
    };
    $("btn-diag-bundle-doctor")?.addEventListener("click", handleDiagnosticBundle);
    $("btn-diag-bundle-settings")?.addEventListener("click", handleDiagnosticBundle);

    // Notifications Form & Test Alert
    $("notifications-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        tray_toast_enabled: Boolean($("notif-tray-toast")?.checked),
        discord_enabled: Boolean($("notif-discord-enabled")?.checked),
        discord_webhook_url: $("notif-discord-url")?.value.trim() || "",
      };
      const { ok, data } = await apiFetch("/api/v1/notifications", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (ok && data.notifications) {
        state.notifications = data.notifications;
        showToast("Saved notifications & alerts configuration", "ok", 2200);
      } else {
        showToast(data.error || "Failed to save notification settings", "err");
      }
    });

    $("btn-test-notification")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/notifications/test", { method: "POST" });
      if (ok) {
        showToast("🧪 Dispatched test notification (Tray Toast / Discord)", "ok", 2800);
      } else {
        showToast(data.error || "Test notification failed", "warn");
      }
    });

    // Config Export & Snapshots
    $("btn-export-yaml")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/config/export?format=yaml");
      if (ok && data.content) {
        const blob = new Blob([data.content], { type: "text/yaml;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "redroom-config.yaml";
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1500);
        showToast("Exported sanitized redroom-config.yaml", "ok", 2200);
      }
    });
    $("btn-export-json")?.addEventListener("click", async () => {
      const { ok, data } = await apiFetch("/api/v1/config/export?format=json");
      if (ok && data.content) {
        const blob = new Blob([data.content], { type: "application/json;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "redroom-config.json";
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1500);
        showToast("Exported sanitized redroom-config.json", "ok", 2200);
      }
    });
    $("btn-refresh-snapshots")?.addEventListener("click", () => loadConfigSnapshots());

    // PIN Unlock Modal Form
    $("pin-unlock-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const val = $("unlock-pin-field")?.value.trim() || "";
      const errEl = $("unlock-error-msg");
      if (!val) return;
      try {
        const { ok, data } = await apiFetch("/api/v1/auth/unlock", {
          method: "POST",
          body: JSON.stringify({ pin: val, token: val }),
        });
        if (ok) {
          state.auth.authorized = true;
          $("unlock-pin-field").value = "";
          if (errEl) errEl.hidden = true;
          const dlg = $("pin-unlock-dialog");
          if (dlg && dlg.open) dlg.close();
          await loadFullState();
          connectSSE();
          startFallbackSyncLoop();
          showToast("Redroom unlocked", "ok", 2000);
        } else if (errEl) {
          errEl.textContent = data.error || "Invalid Admin PIN or API Token.";
          errEl.hidden = false;
        }
      } catch (err) {
        if (errEl) {
          errEl.textContent = err.message;
          errEl.hidden = false;
        }
      }
    });
  }

  // -------------------------------------------------------------------------
  // Boot
  // -------------------------------------------------------------------------
  window.RedroomAppBridge = {
    state,
    apiFetch,
    showToast,
    openMediaViewer,
    handleVerifyHistoryItem,
    updateServerConfig,
    loadFullState,
  };
  initDialogs();
  initThemeAndDensity();
  initTerminalResizers();
  initPWA();
  wireControls();
  wireMediaViewerControls();
  bootstrapAuth();
})();
