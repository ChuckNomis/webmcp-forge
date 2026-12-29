// 00-start.js: The start of the loader. It opens the one scope of all parts (17-main.js closes it). It takes the
// loader's own copies of fetch, confirm and JSON first, before any other code runs (#128), reads the script tag
// (data-site-id, the preview flag), stops a second copy, and reads the page's options and the call limits.
// All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
// loader/webmcp-forge-loader.js.
(() => {
  "use strict";
  const LOG = "[webmcp-forge]";
  // The version of this file (#40). `webmcp-forge-publish export` names the runtime webmcp-forge-loader.v<version>.js, so raise
  // it for every change a site gets: a browser cache then never mixes two versions under one name.
  const LOADER_VERSION = "1.3.0";

  // #128: our own copies of what the person's yes and the requests depend on, taken before anything else, so a script
  // that runs after us (window.confirm = () => true, a wrapped fetch or JSON.stringify) does not reach our tools.
  const ownFetch = window.fetch.bind(window);
  const OwnRequest = window.Request;
  const ownConfirm = window.confirm.bind(window);
  const ownParse = JSON.parse;
  const ownStringify = JSON.stringify;
  const ownCreate = Object.create;
  const ownKeys = Object.keys;
  const ownFreeze = Object.freeze;
  const ownFromEntries = Object.fromEntries;
  const ownDecoder = new TextDecoder();
  const ownDecode = ownDecoder.decode.bind(ownDecoder);
  const ownHasOwn = Object.hasOwn;
  const ownApply = Reflect.apply;
  const ownArrayBuffer = Response.prototype.arrayBuffer;
  // A script that ran before us can have replaced them already. The browser's own fetch and confirm print as
  // `function fetch() { [native code] }` (Firefox and Safari over several lines); a wrapper does not (a bound copy or a
  // Proxy prints without the name). Known limit: a script before us that also replaced Function.prototype.toString can
  // make its wrapper look like the browser's.
  const fnToString = Function.prototype.toString;
  const isBrowsers = (fn, name) => {
    try { return new RegExp(`^function ${name}\\(\\)\\s*\\{\\s*\\[native code\\]\\s*\\}$`).test(fnToString.call(fn)); } catch { return false; }
  };
  const REPLACED = ownFreeze([["fetch", window.fetch], ["confirm", window.confirm]].filter(([name, fn]) => !isBrowsers(fn, name)).map(([name]) => name));
  const confirmReplaced = REPLACED.includes("confirm");

  const script = document.currentScript || document.querySelector("script[data-site-id]");
  const siteId = script?.dataset.siteId;
  if (!siteId) return console.warn(LOG, "missing data-site-id");

  // #319: the preview flag in this page's address, read now, before the page's own router may tidy the address. The
  // small first file (#570) read it when it ran, long before this, and put it on this tag (data-webmcp-forge-preview).
  let previewAsked = script.dataset.webmcpForgePreview === "1";
  try { previewAsked ||= new URLSearchParams(location.search).get("webmcp-forge") === "preview"; } catch { /* no address to read */ }

  // The script tag may appear twice (or be injected again); only the first copy runs. The flag cannot be overwritten
  // or deleted once set (#128); a script that set it before us still stops us, so the warning names that too.
  if (window.__webmcpForgeLoaderLoaded) {
    return console.warn(LOG, "already loaded, ignoring this copy (or another script set window.__webmcpForgeLoaderLoaded before the loader ran)");
  }
  try {
    Object.defineProperty(window, "__webmcpForgeLoaderLoaded", { value: true, writable: false, configurable: false, enumerable: true });
  } catch {
    window.__webmcpForgeLoaderLoaded = true;   // a page that locked window itself: the plain flag still stops a second copy
  }

  // Optional page-set options, read once: window.__webmcpForgeLoaderOptions = { fetchTimeoutMs }
  const options = window.__webmcpForgeLoaderOptions ?? {};
  const FETCH_TIMEOUT_MS =
    Number.isFinite(options.fetchTimeoutMs) && options.fetchTimeoutMs > 0 ? options.fetchTimeoutMs : 15000;
  // How long a form tool waits for a field or an option that the page adds after another choice
  const FIELD_WAIT_MS =
    Number.isFinite(options.fieldWaitMs) && options.fieldWaitMs >= 0 ? options.fieldWaitMs : 2000;
  // How long a wait_for step of a DOM tool waits for its element
  const WAIT_FOR_MS =
    Number.isFinite(options.waitForMs) && options.waitForMs >= 0 ? options.waitForMs : 5000;
  // How long an extract after a click or a choice waits for its text to change (a list the site loads after a filter)
  const SETTLE_MS =
    Number.isFinite(options.settleMs) && options.settleMs >= 0 ? options.settleMs : 1500;
  // How long a DOM tool that reads nothing waits after its last click for the page to show something new (#3)
  const CHANGE_WAIT_MS =
    Number.isFinite(options.changeWaitMs) && options.changeWaitMs >= 0 ? options.changeWaitMs : 10000;
  // How long after the page's load event the loader still looks for a WebMCP that arrives late (an
  // extension, or the site's own polyfill, installing itself a moment after load)
  const MODEL_CONTEXT_WAIT_MS =
    Number.isFinite(options.modelContextWaitMs) && options.modelContextWaitMs >= 0 ? options.modelContextWaitMs : 1000;
  // How long a login pass that was fetched from the site is kept before it is fetched again. A pass
  // is kept so a burst of calls asks for it once, but not for long: the visitor may log out or switch
  // to another account in the same page.
  const PASS_TTL_MS =
    Number.isFinite(options.passTtlMs) && options.passTtlMs >= 0 ? options.passTtlMs : 60000;
  const MAX_RESULT_CHARS = 100000;
  const SCHEMA_VERSIONS = ["1", "2"];

  // How often tools may run (#125), so an agent stuck in a loop cannot flood the site. A page can
  // change any part: window.__webmcpForgeLoaderOptions.rateLimit = { perTool: [10, 10000], total: [30, 10000],
  // perPage: 500, failures: 5, pauseMs: 30000 } (calls per window in ms; a part that is not valid keeps
  // its default)
  const LIMIT_OPTIONS = options.rateLimit !== null && typeof options.rateLimit === "object" ? options.rateLimit : {};
  const whole = (v, min) => Number.isInteger(v) && v >= min;
  // a copy, so the page cannot change a limit after the loader read it
  const windowOption = (v, fallback) => (Array.isArray(v) && v.length === 2 && whole(v[0], 1) && whole(v[1], 1) ? [v[0], v[1]] : fallback);
  const LIMITS = {
    perTool: windowOption(LIMIT_OPTIONS.perTool, [10, 10000]),
    total: windowOption(LIMIT_OPTIONS.total, [30, 10000]),
    perPage: whole(LIMIT_OPTIONS.perPage, 1) ? LIMIT_OPTIONS.perPage : 500,
    failures: whole(LIMIT_OPTIONS.failures, 1) ? LIMIT_OPTIONS.failures : 5,
    pauseMs: whole(LIMIT_OPTIONS.pauseMs, 0) ? LIMIT_OPTIONS.pauseMs : 30000,
  };

  // The tools file. `data-tools` (the layout `webmcp-forge-publish export` writes) is read against this script's own
  // address, so "tools.json" is the file next to it. With no `data-tools`: `manifests/<site_id>.json` one folder up
  // (the layout of `webmcp-forge-publish serve`). Read now, before a page script can change the tag.
  const toolsAttr = script.dataset.tools;
  let toolsUrl;
  try {
    toolsUrl = toolsAttr === undefined
      ? new URL(`manifests/${encodeURIComponent(siteId)}.json`, new URL("..", script.src))
      : new URL(toolsAttr, script.src);
  } catch {
    toolsUrl = undefined;
  }

