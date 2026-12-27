  // 01-webmcp.js: Finds the page's WebMCP (document.modelContext), also one that arrives a moment after the load, and
  // reports a browser without it (mode unsupported).
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- adapter: the only place that touches modelContext ----

  // A getter that throws (a polyfill that failed half way leaves one behind) counts as "there is none"
  function findModelContext() {
    try { return document.modelContext ?? navigator.modelContext; } catch { return undefined; }
  }

  // The page's own WebMCP: the browser's, or one the site (or an extension) installed itself. It is
  // looked for now, after the page's load event, and then for MODEL_CONTEXT_WAIT_MS more. "native"
  // therefore means "the page's own", and cannot tell the browser's API from such a polyfill. No fallback
  // file is loaded: a polyfill only creates the object in the page and an agent still has to read it, so
  // shipping one waits until a real agent is seen reading it (decision 2026-10-19,
  // infrastructure/STATUS.md). Returns undefined when there is none.
  async function getModelContext() {
    let mc = findModelContext();
    if (!mc && document.readyState !== "complete") {
      await new Promise((resolve) => window.addEventListener("load", resolve, { once: true }));
      mc = findModelContext();
    }
    for (const deadline = Date.now() + MODEL_CONTEXT_WAIT_MS; !mc && Date.now() < deadline;) {
      await sleep(100);
      mc = findModelContext();
    }
    return mc ? { mc, runtime: "native" } : undefined;
  }

  // A browser with no WebMCP is not a site error, and today most visitors' browsers have none, so this
  // is an info line, not a warning. It also shows up in the same places as a mode.
  function reportUnsupported() {
    console.info(
      LOG,
      `this browser has no WebMCP (document.modelContext is missing), so no tools were registered for ${siteId}. ` +
      "This is not an error on the site. Chrome has WebMCP behind chrome://flags/#enable-webmcp-testing. " +
      "No fallback script is loaded.",
    );
    document.documentElement.dataset.webmcpForgeMode = "unsupported";
    window.__webmcpForgeLoader = Object.freeze({
      mode: "unsupported",
      siteId,
      get tools() { return []; },
      unregisterAll: () => {},
    });
  }

