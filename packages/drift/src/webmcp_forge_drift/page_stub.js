// Runs in every page before the page's own scripts (Playwright add_init_script). The Python side puts the loader
// address and the site id in place of the two words in capitals.
//
// 1. No write leaves from a page while it closes. Playwright's network guard (browser.py) cannot see a request that a
//    page sends while it is being closed or left (an analytics call on `pagehide`), so the two ways a page does that
//    are switched off here, in every frame: navigator.sendBeacon, and a fetch with keepalive that is not a GET.
//    Each attempt is reported as a console line that starts with the mark below, which browser.py listens for.
// 2. A stand-in for document.modelContext: Chromium has no WebMCP yet, so this only remembers the tools the
//    real loader registers (and forgets one when its signal aborts, like the real thing). Like Chrome, it
//    throws when a name is already registered.
// 3. A note of the loader's own error and warning lines (they start with "[webmcp-forge]"), so the report can say why
//    a tool was not registered.
// 4. The script tag that loads the real loader, added once the page is parsed. A site may already have its own
//    tag; the network guard in browser.py stops that one, so this copy is the one that runs. Whether the page had its
//    own tag is written down in `ownTag`.
// 5. Preview mode (#319): a manifest with "preview": true gives its tools only to a visitor who asked for them; this
//    session is one (the loader's own sessionStorage mark), so a check of a site in preview sees its tools.
(() => {
  try { sessionStorage.setItem("webmcp-forge:preview:" + SITE_ID, "1"); } catch { /* no storage: a preview site shows no tools */ }
  const SAFE = ["GET", "HEAD", "OPTIONS"];
  const note = (method, url) => {
    try {
      const where = new URL(String(url), location.href);
      console.debug(`__drift_blocked__ ${method} ${where.hostname}${where.pathname}`);
    } catch { /* not written down */ }
  };

  Object.defineProperty(Navigator.prototype, "sendBeacon", {
    configurable: true, writable: true,
    value: function sendBeacon(url) { note("POST", url); return true; },      // the page is told it was sent
  });
  const realFetch = window.fetch;
  const guardedFetch = function (input, init) {
    const method = String((init && init.method) || (input instanceof Request ? input.method : "GET")).toUpperCase();
    if (init && init.keepalive && !SAFE.includes(method)) {
      note(method, input instanceof Request ? input.url : input);
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    return realFetch.apply(this, arguments);
  };
  window.fetch = guardedFetch;
  // The loader checks that fetch is the browser's own (#128) and warns when it is not. This guard says it is, so a
  // report does not carry that warning for every site; a wrapper of the site's own is still seen and reported.
  const realToString = Function.prototype.toString;
  Function.prototype.toString = function () {
    return this === guardedFetch ? "function fetch() { [native code] }" : realToString.call(this);
  };

  if (window !== window.top) return;      // below: the top page only, never a frame
  const drift = { tools: {}, lines: [] };
  window.__drift = drift;

  const show = (a) => {
    if (a instanceof Error) return `${a.name}: ${a.message}`;
    if (typeof a === "string") return a;
    try { return JSON.stringify(a); } catch { return String(a); }
  };
  for (const level of ["error", "warn"]) {
    const original = console[level].bind(console);
    console[level] = (...args) => {
      const text = args.map(show).join(" ");
      if (text.startsWith("[webmcp-forge]") && drift.lines.length < 50) drift.lines.push({ level, text: text.slice(0, 300) });
      original(...args);
    };
  }

  Object.defineProperty(document, "modelContext", {
    configurable: true,
    value: {
      registerTool(tool, options = {}) {
        if (Object.hasOwn(drift.tools, tool.name)) {
          throw new DOMException(`a tool named ${tool.name} is already registered`, "InvalidStateError");
        }
        drift.tools[tool.name] = tool;
        options.signal?.addEventListener("abort", () => { delete drift.tools[tool.name]; });
      },
    },
  });

  document.addEventListener("DOMContentLoaded", () => {
    // Does the page have the loader tag of its own for this site? Visitors only get tools if it does. (This check adds
    // its own tag below either way, so it cannot see the difference by itself: it writes this down for the report.)
    drift.ownTag = document.querySelector(`script[data-site-id=${JSON.stringify(SITE_ID)}]`) !== null;
    const tag = document.createElement("script");
    tag.src = LOADER_URL;
    tag.dataset.siteId = SITE_ID;
    tag.crossOrigin = "anonymous";
    document.head.append(tag);
  });
})();
