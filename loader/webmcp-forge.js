// WebMCP Forge's small first file (#570): with no WebMCP it writes one line and stops, so the full loader is never
// downloaded; with WebMCP it adds the full loader's tag. A site that requires Trusted Types uses the full loader's tag.
(() => {
  "use strict";
  const LOG = "[webmcp-forge]";
  // `webmcp-forge-publish upload-loader` writes the full loader's versioned file and its hash here (#40)
  const LOADER_FILE = "webmcp-forge-loader.js";
  const LOADER_INTEGRITY = "";

  const script = document.currentScript || document.querySelector("script[data-site-id]");
  const siteId = script?.dataset.siteId;
  if (!siteId) return console.warn(LOG, "missing data-site-id");
  // One copy only, and none next to a running full loader; the flag cannot be changed (#128)
  if (window.__webmcpForgeStub || window.__webmcpForgeLoaderLoaded) return console.warn(LOG, "already loaded, ignoring this copy");
  try {
    Object.defineProperty(window, "__webmcpForgeStub", { value: true, writable: false, configurable: false, enumerable: true });
  } catch {
    window.__webmcpForgeStub = true;
  }

  // Read now, before a page script can change the tag or the address (#319: the preview flag goes on the new tag)
  let loaderUrl;
  try { loaderUrl = new URL(LOADER_FILE, script.src).href; } catch { return console.warn(LOG, "this script has no address"); }
  const nonce = script.nonce;
  let previewAsked = false;
  try { previewAsked = new URLSearchParams(location.search).get("webmcp-forge") === "preview"; } catch { /* no address */ }

  // The full loader's look for WebMCP: now, after the load event, then for modelContextWaitMs more
  const options = window.__webmcpForgeLoaderOptions ?? {};
  const waitMs = Number.isFinite(options.modelContextWaitMs) && options.modelContextWaitMs >= 0 ? options.modelContextWaitMs : 1000;
  const found = () => { try { return document.modelContext ?? navigator.modelContext; } catch { return undefined; } };

  function none() {
    console.info(
      LOG,
      `this browser has no WebMCP (document.modelContext is missing), so no tools were registered for ${siteId}. ` +
      "This is not an error on the site. Chrome has WebMCP behind chrome://flags/#enable-webmcp-testing. " +
      "The full loader was not downloaded.",
    );
    document.documentElement.dataset.webmcpForgeMode = "unsupported";
    window.__webmcpForgeLoader = Object.freeze({ mode: "unsupported", siteId, get tools() { return []; }, unregisterAll: () => {} });
  }

  function start() {
    const tag = document.createElement("script");
    try {
      tag.src = loaderUrl;
    } catch {
      return console.error(LOG, "this site requires Trusted Types, so the small first file cannot add the loader: " +
        "use the full loader's tag (webmcp-forge-loader.v<version>.js, see the site-owner guide)");
    }
    if (LOADER_INTEGRITY) tag.integrity = LOADER_INTEGRITY;
    tag.crossOrigin = "anonymous";
    tag.async = true;
    tag.dataset.siteId = siteId;
    if (previewAsked) tag.dataset.webmcpForgePreview = "1";
    if (nonce) tag.nonce = nonce;                    // a nonce CSP without 'strict-dynamic' needs it
    tag.addEventListener("error", () => console.error(LOG, `the full loader could not be loaded for ${siteId} ` +
      "(the network, the site's Content-Security-Policy, or a file that is not the one its hash names)"));
    (document.head || document.documentElement).append(tag);
  }

  (async () => {
    if (!found() && document.readyState !== "complete") {
      await new Promise((resolve) => window.addEventListener("load", resolve, { once: true }));
    }
    for (const deadline = Date.now() + waitMs; !found() && Date.now() < deadline;) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    if (window.__webmcpForgeLoaderLoaded) return;          // a full loader tag on the page ran meanwhile
    if (found()) start(); else none();
  })();
})();
