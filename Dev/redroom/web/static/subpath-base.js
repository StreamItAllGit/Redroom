/* @module: redroom.web.static.subpath-base
 * @purpose: Reverse-proxy subpath prefix detector (`rrBasePrefix`, `rrUrl`, `BASE_PREFIX`) for `/` and `/app/redroom/` deployments
 * @depends-on: window.location
 * @exports: window.rrBasePrefix, window.rrUrl, window.BASE_PREFIX, window.RedroomSubpath
 */
(function (global) {
  "use strict";

  function rrBasePrefix() {
    try {
      const pathname = (global.location && global.location.pathname) || "/";
      const m = pathname.match(/^(\/app\/[A-Za-z0-9_-]+)(?:\/|$)/i);
      if (m && m[1]) return m[1];
      const baseEl = global.document && global.document.querySelector("base[href]");
      if (baseEl) {
        const bp = new URL(baseEl.getAttribute("href"), global.location.href).pathname.replace(/\/+$/, "");
        if (bp && bp !== "/") return bp;
      }
    } catch (_) {}
    return "";
  }

  const BASE_PREFIX = rrBasePrefix();

  function rrUrl(path) {
    const raw = String(path || "");
    if (!raw) return BASE_PREFIX || "/";
    if (/^(?:https?:|wss?:|blob:|data:|intent:|vlc-x-callback:)/i.test(raw)) {
      return raw;
    }
    let clean = raw;
    if (clean.startsWith("./")) {
      clean = clean.slice(1);
    } else if (!clean.startsWith("/")) {
      clean = `/${clean}`;
    }
    if (BASE_PREFIX && (clean === BASE_PREFIX || clean.startsWith(`${BASE_PREFIX}/`))) {
      return clean;
    }
    return `${BASE_PREFIX}${clean}`;
  }

  function rewriteStaticApiLinks() {
    try {
      const doc = global.document;
      if (!doc) return;
      for (const a of doc.querySelectorAll('a[href^="/api/"], a[href^="./api/"]')) {
        const orig = a.getAttribute("href");
        if (orig) a.setAttribute("href", rrUrl(orig));
      }
    } catch (_) {}
  }

  global.BASE_PREFIX = BASE_PREFIX;
  global.rrBasePrefix = rrBasePrefix;
  global.rrUrl = rrUrl;
  global.RedroomSubpath = {
    BASE_PREFIX,
    rrBasePrefix,
    rrUrl,
    rewriteStaticApiLinks,
  };
  if (global.document && global.document.readyState === "loading") {
    global.document.addEventListener("DOMContentLoaded", rewriteStaticApiLinks);
  } else {
    rewriteStaticApiLinks();
  }
})(typeof window !== "undefined" ? window : globalThis);
