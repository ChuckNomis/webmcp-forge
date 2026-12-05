  // 16-frames-preview.js: No tools in a frame of another site, unless the manifest lists that site in
  // allow_in_frames_from (#126), and preview mode (#319).
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- frames (#126) ----

  // The shop in a hidden frame of another site: the visitor is logged in to the shop, and tools that
  // registered in that frame would work with the visitor's login for whoever can reach the frame. So a
  // page in a frame registers its tools only when every page above it is the site itself (an origin in
  // the manifest's `origins`) or an origin in its optional `allow_in_frames_from` list. A browser that
  // does not say who the parents are (Firefox has no location.ancestorOrigins) gets none: not knowing is
  // not a reason to trust.
  // Returns undefined when the tools may be registered here, or the sentence for the console when not.
  function frameRefusal(manifest) {
    if (window.top === window) return undefined;
    const parents = Array.from(location.ancestorOrigins ?? []);   // nearest parent first
    const why = (reason, hint = "") => `${reason}, so no tools were registered for ${siteId}.${hint}`;
    if (parents.length === 0) return why("this page is in a frame and this browser does not say which site framed it");
    const listed = Array.isArray(manifest.allow_in_frames_from) ? manifest.allow_in_frames_from : [];
    const allowed = new Set([...manifest.origins, ...listed].filter((origin) => typeof origin === "string"));
    // "null" is every page that has no origin (a sandboxed page, a data: page): it names nobody
    const refused = parents.filter((origin) => origin === "null" || !allowed.has(origin));
    if (refused.length === 0) return undefined;
    const named = refused.map((origin) => (origin === "null" ? "a page with no origin (sandboxed, or a data: page; no list can allow it)" : origin));
    return why(
      `this page is framed by ${named.join(", ")}, which the manifest does not allow`,
      refused.some((origin) => origin !== "null") ? " A site that must show this one in a frame can be listed in the manifest's allow_in_frames_from." : "",
    );
  }

  // Not an error on the site (the framing is somebody else's doing), so an info line, like "unsupported"
  function reportFramed(message) {
    console.info(LOG, message);
    document.documentElement.dataset.webmcpForgeMode = "framed";
    window.__webmcpForgeLoader = Object.freeze({
      mode: "framed",
      siteId,
      get tools() { return []; },
      unregisterAll: () => {},
    });
  }

  // ---- preview (#319) ----

  // A manifest with "preview": true (webmcp-forge-publish publish --preview) is for the people who try the tools on the real
  // site first: a visitor gets them only after opening a page of the site with ?webmcp-forge=preview (kept for that tab, in
  // sessionStorage, so the other pages of the tab have them too) or with the cookie webmcp_forge_preview=1. Not a lock: anyone
  // who knows the address gets them; it keeps a new set of tools from every visitor until it is published for everyone.
  // Known limits: the flag is read from the query only (not after a "#"), a cookie set HttpOnly is not seen (document.cookie
  // cannot read it), the mark is kept per origin (a sister host of the site needs the flag again), and a router that tidies
  // the address is beaten only when this script runs before the app's own (a tag added late: use the cookie).
  function previewVisitor() {
    const key = `webmcp-forge:preview:${siteId}`;
    if (previewAsked) {
      try { sessionStorage.setItem(key, "1"); } catch { /* no storage: this page has the tools, the next one needs the flag again */ }
      return true;
    }
    try { if (sessionStorage.getItem(key) === "1") return true; } catch { /* no storage: only the flag and the cookie count */ }
    try { return document.cookie.split(";").some((pair) => pair.trim() === "webmcp_forge_preview=1"); } catch { return false; }
  }

  // Not an error on the site: an info line, like "unsupported" and "framed"
  function reportPreview() {
    console.info(LOG, `preview mode: the tools of ${siteId} are shown only to visitors who opened a page of the site with ?webmcp-forge=preview (or have the cookie webmcp_forge_preview=1)`);
    document.documentElement.dataset.webmcpForgeMode = "preview";
    window.__webmcpForgeLoader = Object.freeze({
      mode: "preview",
      siteId,
      get tools() { return []; },
      unregisterAll: () => {},
    });
  }

