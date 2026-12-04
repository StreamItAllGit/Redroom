/* @module: redroom.web.static.library-parity
 * @purpose: Tab 3 Unified Library Explorer (Drive Root filter, Flat/Grouped view, Rung/Subtitle badges, @container cards) & Sister-App Coexistence Banner parity
 * @depends-on: subpath-base.js, app.js
 * @exports: window.RedroomLibraryParity
 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const rrUrl = (p) => (typeof window.rrUrl === "function" ? window.rrUrl(p) : p);
  const expandedGroups = new Set();
  const getBridge = () => window.RedroomAppBridge || {};

  function populateRootSelect(configuredRoots, selectedRoot) {
    const sel = $("lib-filter-root");
    if (!sel) return;
    const roots = Array.isArray(configuredRoots) ? configuredRoots : [];
    const currentVal = selectedRoot || sel.value || "all";
    sel.replaceChildren();

    const allOpt = document.createElement("option");
    allOpt.value = "all";
    allOpt.textContent = "All Drives / Roots";
    sel.appendChild(allOpt);

    for (const r of roots) {
      const val = typeof r === "string" ? r : r.root || r.path || "";
      if (!val) continue;
      const opt = document.createElement("option");
      opt.value = val;
      const onlineTag = typeof r === "object" && r.online === false ? " (Offline)" : "";
      opt.textContent = `🖴 ${val}${onlineTag}`;
      sel.appendChild(opt);
    }
    sel.value = Array.from(sel.options).some((o) => o.value === currentVal) ? currentVal : "all";
  }

  async function loadHistory(page = 1, refresh = false) {
    const bridge = getBridge();
    const { state, apiFetch, showToast = () => {} } = bridge;
    if (!state || !apiFetch) return;

    const refreshBtn = $("lib-refresh-btn");
    const progressContainer = $("lib-progress-container");
    const progressLabel = $("lib-progress-label");
    const progressBar = $("lib-progress-bar");
    const progressPct = $("lib-progress-pct");

    if (refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.classList.add("is-loading");
    }
    if (progressContainer) {
      progressContainer.hidden = false;
      if (progressLabel) {
        progressLabel.textContent = refresh ? "Scanning & updating library roots..." : "Loading media library...";
      }
      if (progressBar) {
        progressBar.style.width = "0%";
        progressBar.classList.add("rr-progress-indeterminate");
      }
      if (progressPct) progressPct.textContent = "0%";
    }

    try {
      const targetPage = Math.max(1, Number(page) || 1);
      const rootFilter = state.libRoot || $("lib-filter-root")?.value || "all";
      const params = new URLSearchParams({
        page: String(targetPage), limit: String(state.libLimit || 100),
        category: state.libFilter || "all", source: state.libSource || "all",
        root: rootFilter, q: state.libSearch || "",
        sort: state.libSortCol || "date", dir: state.libSortAsc ? "asc" : "desc",
      });
      if (refresh) params.set("refresh", "1");
      const { ok, data } = await apiFetch(rrUrl(`/api/v1/library?${params.toString()}`));
      if (ok && Array.isArray(data.items)) {
        state.history = data.items;
        state.libPage = Number(data.page || targetPage);
        state.libLimit = Number(data.limit || state.libLimit || 100);
        state.libTotal = Number(data.total ?? data.items.length);
        state.libTotalPages = Math.max(1, Number(data.total_pages || 1));
        state.libPromotedTotal = Number(data.promoted_total || 0);
        state.libLibraryTotal = Number(data.library_total || 0);
        state.libConfiguredRoots = data.configured_roots || data.configuredRoots || [];
        populateRootSelect(state.libConfiguredRoots, rootFilter);
        const badgeLib = $("tab-badge-library");
        if (badgeLib) badgeLib.textContent = String(state.libTotal);
        renderHistoryTable();
      }
      if (progressBar) progressBar.style.width = "100%";
      if (progressPct) progressPct.textContent = "100%";
    } catch (err) {
      showToast(`Unable to load media library: ${err.message}`, "err");
    } finally {
      if (refreshBtn) {
        refreshBtn.disabled = false;
        refreshBtn.classList.remove("is-loading");
      }
      window.setTimeout(() => {
        if (progressContainer && !refresh) progressContainer.hidden = true;
      }, 400);
    }
  }

  function buildLibraryRow(it, isChildRow = false) {
    const bridge = getBridge();
    const tr = document.createElement("tr");
    tr.className = isChildRow ? "rr-lib-row rr-group-child-row" : "rr-lib-row";

    const th = document.createElement("th");
    th.scope = "row";
    const pSpan = document.createElement("span");
    pSpan.className = "rr-row-primary";
    pSpan.textContent = it.stem || it.name;
    const sSpan = document.createElement("span");
    sSpan.className = "rr-row-sub";
    const rootPrefix = it.library_root || it.libraryRoot || "";
    sSpan.textContent = rootPrefix ? `[${rootPrefix}] ${it.relative_path}` : it.relative_path;
    th.append(pSpan, sSpan);
    tr.appendChild(th);

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    tdCat.textContent = it.category || "Video";
    tr.appendChild(tdCat);

    const tdSource = document.createElement("td");
    tdSource.dataset.label = "Source";
    const srcBadge = document.createElement("span");
    const isPromoted = Boolean(it.is_promoted || it.source === "promoted");
    srcBadge.className = isPromoted ? "rr-pill rr-pill-ok rr-source-badge" : "rr-pill rr-source-badge rr-source-lib";
    srcBadge.textContent = isPromoted ? "🛡️ PROMOTED" : "📁 LIBRARY FILE";
    srcBadge.title = isPromoted
      ? "Promoted by Redroom (tracked in Processed destination or Integrity Ledger)"
      : `Indexed from External Media Library${rootPrefix ? ` (${rootPrefix})` : ""}`;
    tdSource.appendChild(srcBadge);
    tr.appendChild(tdSource);

    const tdSubs = document.createElement("td");
    tdSubs.dataset.label = "Subtitles & Rungs";
    const badgesWrap = document.createElement("div");
    badgesWrap.className = "rr-lib-badges-wrap";

    const ptNum = it.part_num ?? it.partNum ?? ((it.stem || "").match(/\s+pt(\d+)$/i)?.[1] || null);
    if (ptNum) {
      const ptPill = document.createElement("span");
      ptPill.className = "rr-rung-badge";
      ptPill.textContent = `🧩 Multi-Part (pt${ptNum})`;
      badgesWrap.appendChild(ptPill);
    }

    const rungsCount = Number(it.rungs_count ?? it.rungsCount ?? 0);
    const transcodes = Array.isArray(it.companion_transcodes || it.companionTranscodes)
      ? it.companion_transcodes || it.companionTranscodes
      : [];
    if (rungsCount > 0) {
      const rungPill = document.createElement("span");
      rungPill.className = "rr-rung-badge";
      rungPill.textContent = `🎞️ ${rungsCount} rung${rungsCount === 1 ? "" : "s"}`;
      rungPill.title = transcodes.length
        ? `Housekeeping streaming rungs: ${transcodes.join(", ")}`
        : `${rungsCount} companion transcode rung(s)`;
      badgesWrap.appendChild(rungPill);
    }

    const subs = Array.isArray(it.subtitles) ? it.subtitles : [];
    if (subs.length > 0) {
      for (const subFile of subs.slice(0, 3)) {
        const sp = document.createElement("span");
        sp.className = "rr-sub-pill";
        sp.textContent = subFile;
        badgesWrap.appendChild(sp);
      }
      if (subs.length > 3) {
        const more = document.createElement("span");
        more.className = "rr-sub-pill";
        more.textContent = `+${subs.length - 3}`;
        more.title = subs.join(", ");
        badgesWrap.appendChild(more);
      }
    } else if (rungsCount === 0) {
      const noneSpan = document.createElement("span");
      noneSpan.className = "rr-muted";
      noneSpan.textContent = it.subtitles_badge || "None";
      badgesWrap.appendChild(noneSpan);
    }
    tdSubs.appendChild(badgesWrap);
    tr.appendChild(tdSubs);

    const tdSize = document.createElement("td");
    tdSize.dataset.label = "Size";
    tdSize.textContent = `${it.size_gb} GB`;
    tr.appendChild(tdSize);

    const tdCrc = document.createElement("td");
    tdCrc.dataset.label = "Integrity";
    const crcPill = document.createElement("span");
    if (it.crc_verified && it.crc32) {
      crcPill.className = "rr-pill rr-pill-ok rr-crc-pill";
      crcPill.textContent = `🛡️ ${it.crc32}${it.crc_repaired ? " • HEALED" : ""}`;
    } else if (it.crc32 && !it.crc_verified) {
      crcPill.className = "rr-pill rr-crc-pill rr-crc-err";
      crcPill.textContent = `❌ ${it.crc32}`;
    } else {
      crcPill.className = "rr-pill rr-crc-pill";
      crcPill.textContent = "UNCHECKED";
    }
    tdCrc.appendChild(crcPill);
    tr.appendChild(tdCrc);

    const tdAt = document.createElement("td");
    tdAt.dataset.label = "Added";
    tdAt.textContent = it.promoted_at || "";
    tr.appendChild(tdAt);

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const actRow = document.createElement("div");
    actRow.className = "rr-row-actions";

    const prevBtn = document.createElement("button");
    prevBtn.type = "button";
    prevBtn.className = "rr-btn rr-btn-secondary rr-btn-sm";
    prevBtn.textContent = "🎬 Preview";
    prevBtn.addEventListener("click", () =>
      bridge.openMediaViewer?.({ historyRel: it.path || it.relative_path })
    );
    actRow.appendChild(prevBtn);

    const verBtn = document.createElement("button");
    verBtn.type = "button";
    verBtn.className = "rr-btn rr-btn-ghost rr-btn-sm";
    verBtn.textContent = "🛡️ Verify CRC32";
    verBtn.addEventListener("click", () => bridge.handleVerifyHistoryItem?.(it, verBtn));
    actRow.appendChild(verBtn);

    if (ptNum && it.folder) {
      const mkAct = (lbl, cls, fn) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = cls;
        b.textContent = lbl;
        b.addEventListener("click", fn);
        actRow.appendChild(b);
      };
      mkAct("Normalize ptX", "rr-btn rr-btn-ghost rr-btn-sm", async () => {
        const { ok } = await bridge.apiFetch(rrUrl("/api/v1/media/multipart/normalize"), {
          method: "POST",
          body: JSON.stringify({ directory: it.folder }),
        });
        if (ok) {
          bridge.showToast?.("Normalized multi-part filenames", "ok");
          loadHistory(bridge.state?.libPage || 1, true);
        }
      });
      mkAct("Merge Parts", "rr-btn rr-btn-secondary rr-btn-sm", async () => {
        const siblings = (bridge.state?.history || [])
          .filter((x) => x.folder === it.folder && (x.part_num || x.partNum))
          .map((x) => x.path);
        const { ok } = await bridge.apiFetch(rrUrl("/api/v1/media/multipart/merge"), {
          method: "POST",
          body: JSON.stringify({ part_paths: siblings.length ? siblings : [it.path] }),
        });
        if (ok) {
          bridge.showToast?.("Merged multi-part group", "ok");
          loadHistory(bridge.state?.libPage || 1, true);
        }
      });
    }
    tdAct.appendChild(actRow);
    tr.appendChild(tdAct);
    return tr;
  }

  function renderHistoryTable() {
    const bridge = getBridge(), state = bridge.state;
    if (!state) return;
    const tbody = $("lib-tbody"), emptyEl = $("lib-empty"), wrap = tbody?.closest(".table-wrapper");
    const pageBar = $("lib-pagination-bar"), pageInfo = $("lib-page-info"), prevBtnEl = $("lib-page-prev"), nextBtnEl = $("lib-page-next");
    if (!tbody) return;

    const items = Array.isArray(state.history) ? state.history : [];
    const viewMode = state.libViewMode || $("lib-view-mode")?.value || "flat";

    if (pageInfo) {
      pageInfo.textContent = `Page ${state.libPage} of ${state.libTotalPages} (${state.libTotal} items — ${state.libPromotedTotal} promoted, ${state.libLibraryTotal} external)`;
    }
    if (prevBtnEl) prevBtnEl.disabled = state.libPage <= 1;
    if (nextBtnEl) nextBtnEl.disabled = state.libPage >= state.libTotalPages;

    tbody.replaceChildren();
    if (items.length === 0) {
      if (wrap) wrap.hidden = true;
      if (pageBar) pageBar.hidden = true;
      if (emptyEl) emptyEl.hidden = false;
      return;
    }
    if (wrap) wrap.hidden = false;
    if (pageBar) pageBar.hidden = false;
    if (emptyEl) emptyEl.hidden = true;

    const frag = document.createDocumentFragment();
    if (viewMode === "grouped") {
      const groups = new Map();
      for (const it of items) {
        const baseTitle = String(it.title || it.stem || "Untitled")
          .replace(/\s*-\s*[Ss]\d{1,2}[Ee]\d{1,3}.*$/, "")
          .replace(/\s*-\s*(?:BR|UHD|DVD|WEB|1080p|2160p|480p)\b.*$/i, "")
          .replace(/\s*\{edition-[^}]+\}/gi, "")
          .trim();
        const gKey = it.year && !baseTitle.includes(`(${it.year})`) ? `${baseTitle} (${it.year})` : baseTitle;
        if (!groups.has(gKey)) groups.set(gKey, []);
        groups.get(gKey).push(it);
      }
      for (const [gTitle, gItems] of groups.entries()) {
        if (gItems.length === 1) {
          frag.appendChild(buildLibraryRow(gItems[0], false));
          continue;
        }
        const isOpen = expandedGroups.has(gTitle);
        const gTr = document.createElement("tr");
        gTr.className = "rr-lib-row rr-group-row";
        const gTh = document.createElement("th");
        gTh.scope = "row";
        gTh.colSpan = 8;
        const gBtn = document.createElement("button");
        gBtn.type = "button";
        gBtn.className = "rr-group-toggle-btn";
        const totalGb = gItems.reduce((acc, x) => acc + Number(x.size_gb || 0), 0).toFixed(2);
        gBtn.textContent = `${isOpen ? "▾" : "▸"} 📚 ${gTitle} — ${gItems.length} episodes/editions (${totalGb} GB)`;
        gBtn.addEventListener("click", () => {
          if (expandedGroups.has(gTitle)) expandedGroups.delete(gTitle);
          else expandedGroups.add(gTitle);
          renderHistoryTable();
        });
        gTh.appendChild(gBtn);
        gTr.appendChild(gTh);
        frag.appendChild(gTr);
        if (isOpen) {
          for (const child of gItems) frag.appendChild(buildLibraryRow(child, true));
        }
      }
    } else {
      for (const it of items) frag.appendChild(buildLibraryRow(it, false));
    }
    tbody.appendChild(frag);
  }

  async function checkCoexistenceStatus() {
    const bridge = getBridge();
    const apiFetch = bridge.apiFetch;
    const banner = $("rr-coexistence-banner");
    const msgEl = $("rr-coexistence-banner-msg");
    if (!banner || !apiFetch) return;
    try {
      const { ok, data } = await apiFetch(rrUrl("/api/v1/coexistence/status"));
      if (!ok || !data) return;
      banner.hidden = false;

      const peerStatuses = data.peerStatuses || data.peer_statuses || {};
      for (const [key, label, port] of [
        ["housekeeping", "HOUSEKEEPING", 5178],
        ["shadowlibrary", "SHADOWLIBRARY", 5179],
        ["greenroom", "GREENROOM", 8420],
      ]) {
        const pill = document.querySelector(`[data-peer="${key}"], #peer-pill-${key}`);
        if (!pill) continue;
        const info = peerStatuses[key] || {};
        const online = Boolean(info.online);
        pill.className = `rr-peer-pill ${online ? "is-online" : "is-offline"}`;
        pill.textContent = `${online ? "●" : "○"} ${label} :${port}`;
      }

      const locksPill = $("rr-coexistence-locks-pill");
      const lockCount = Number(data.activeHklockCount ?? data.active_hklock_count ?? 0);
      if (locksPill) locksPill.textContent = `🔒 ${lockCount} .HKLOCK`;

      const alignChk = $("banner-auto-align-sisters");
      if (alignChk) alignChk.checked = Boolean(data.autoAlignWithSisterApps ?? data.auto_align_with_sister_apps);

      const conflicts = Array.isArray(data.detectedConflicts) ? data.detectedConflicts : [];
      if (msgEl) {
        msgEl.textContent = conflicts.length > 0
          ? `⚠️ Sister-App Coexistence Advisory: ${conflicts[0].message}`
          : `🤝 Sister-App Coexistence Active (${(data.managedRoots || []).length} shared roots)`;
      }
    } catch (_) {}
  }

  function wireLibraryParityControls() {
    const bridge = getBridge();
    $("lib-filter-root")?.addEventListener("change", (e) => {
      if (bridge.state) bridge.state.libRoot = e.target.value || "all";
      loadHistory(1, false);
    });
    const viewGroup = $("lib-view-mode");
    viewGroup?.addEventListener("change", (e) => {
      if (bridge.state) bridge.state.libViewMode = e.target.value || "flat";
      renderHistoryTable();
    });
    viewGroup?.querySelectorAll("[data-lib-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.getAttribute("data-lib-view") || "flat";
        viewGroup.querySelectorAll("[data-lib-view]").forEach((b) => b.classList.toggle("is-active", b === btn));
        if (bridge.state) bridge.state.libViewMode = mode;
        renderHistoryTable();
      });
    });
    $("btn-probe-peers")?.addEventListener("click", () => checkCoexistenceStatus());
    $("banner-auto-align-sisters")?.addEventListener("change", async (e) => {
      await bridge.updateServerConfig?.({ auto_align_with_sister_apps: Boolean(e.target.checked) });
      await checkCoexistenceStatus();
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wireLibraryParityControls);
  else wireLibraryParityControls();

  window.RedroomLibraryParity = { loadHistory, renderHistoryTable, checkCoexistenceStatus };
})();
