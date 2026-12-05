  // 17-main.js: The main part: fetch and check the manifest (its signature too, once a key is built in, #41), register
  // the tools of this route, follow route changes, and publish window.__webmcpForgeLoader. It closes the scope that
  // 00-start.js opens.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- main ----

  // ---- signed manifests (#41) ----

  // The public keys a manifest's signature is checked with, by key id; `webmcp-forge-publish signing-key` prints the line to
  // add. Empty, as today: no signature is checked, because no signing key exists yet (decision 2026-11-02). With a key
  // here, the loader registers nothing for a manifest without a good signature (`manifests/<site_id>.json.sig`, which
  // `webmcp-forge-publish upload --sign-key` makes with the KMS key), so whoever can write to the bucket but not use the key
  // cannot change the tools.
  const MANIFEST_KEYS = ownFreeze({
    // "<key id>": "<base64 DER public key>",
  });
  // With our own copies only (no string method the page could replace between start-up and the check)
  const fromBase64 = (text) => {
    const binary = ownAtob(text);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = ownApply(ownCharCodeAt, binary, [i]);
    return bytes;
  };
  const fromBase64Url = (text) => {
    let plain = "";
    for (let i = 0; i < text.length; i++) plain += text[i] === "-" ? "+" : text[i] === "_" ? "/" : text[i];
    while (plain.length % 4 !== 0) plain += "=";
    return fromBase64(plain);
  };

  // Why the signature of the manifest does not check, or undefined when it does. `bytes` are the file's exact bytes.
  async function signatureProblem(bytes, manifestUrl) {
    if (!subtleUsable) return "this page cannot check a signature: WebCrypto is missing (it needs https) or another script replaced it";
    let doc;
    try {
      const answer = await ownFetch(new URL(`${manifestUrl.href}.sig`), { credentials: "omit" });
      if (!answer.ok) {
        answer.body?.cancel().catch(() => {});      // its body is not wanted: do not leave the request open
        return `it has no signature (HTTP ${answer.status} for ${manifestUrl.pathname}.sig)`;
      }
      doc = ownParse(await ownApply(ownText, answer, []), NO_PROTOTYPE);
    } catch (err) {
      return `its signature could not be read (${err?.message ?? err})`;
    }
    if (!isObject(doc) || doc.alg !== "ES256" || typeof doc.kid !== "string" || typeof doc.sig !== "string") {
      return "its signature file is not one this loader reads (it wants alg ES256, a kid and a sig)";
    }
    if (!ownHasOwn(MANIFEST_KEYS, doc.kid)) return `it is signed with key ${doc.kid.slice(0, 32)}, which this loader does not know`;
    try {
      const key = await ownImportKey("spki", fromBase64(MANIFEST_KEYS[doc.kid]), { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
      const good = await ownVerify({ name: "ECDSA", hash: "SHA-256" }, key, fromBase64Url(doc.sig), bytes);
      return good ? undefined : "its signature does not match it (the file was changed after it was signed, or signed with another key)";
    } catch (err) {
      return `its signature could not be checked (${err?.message ?? err})`;
    }
  }

  // Not a browser problem but the site's (or an attack on it): an error line, and no tools
  function reportUnsigned(problem) {
    console.error(LOG, `the manifest of ${siteId} has no good signature, so no tools were registered: ${problem}`);
    document.documentElement.dataset.webmcpForgeMode = "unsigned";
    window.__webmcpForgeLoader = ownFreeze({
      mode: "unsigned",
      siteId,
      get tools() { return []; },
      unregisterAll: () => {},
    });
  }

  // #128: the checked manifest is made of objects with no prototype, so a key another script put on Object.prototype
  // (a `query`, a `navigate_to`) is never read as the manifest's, and it is frozen, so nothing can change it later (the
  // tools hand parts of it to the page). Arrays keep theirs; their items are such objects too.
  const NO_PROTOTYPE = (key, value) => {
    if (value === null || typeof value !== "object" || Array.isArray(value)) return value;
    const bare = ownCreate(null);
    for (const k of ownKeys(value)) bare[k] = value[k];
    return bare;
  };
  function deepFreeze(value, depth = 0) {
    if (value === null || typeof value !== "object" || depth > 64) return value;
    for (const k of ownKeys(value)) deepFreeze(value[k], depth + 1);
    return ownFreeze(value);
  }

  (async () => {
    // Nothing to register tools with: stop before the manifest is even requested
    const found = await getModelContext();
    if (!found) return reportUnsupported();
    const { mc, runtime } = found;
    const manifestUrl = new URL(`manifests/${encodeURIComponent(siteId)}.json`, cdnBase);
    const bytes = await ownFetch(manifestUrl, { credentials: "omit" })
      .then((r) => (r.ok ? ownApply(ownArrayBuffer, r, []) : Promise.reject(new Error(`manifest HTTP ${r.status}`))));
    // #41: with a key built in, a manifest whose signature does not check registers nothing
    if (ownKeys(MANIFEST_KEYS).length > 0) {
      const problem = await signatureProblem(bytes, manifestUrl);
      if (problem) return reportUnsigned(problem);
    }
    const manifest = deepFreeze(ownParse(ownDecode(bytes), NO_PROTOTYPE));

    if (!SCHEMA_VERSIONS.includes(manifest.schema_version)) {
      throw new Error(`unsupported manifest schema_version ${ownStringify(manifest.schema_version)}`);
    }
    if (manifest.site_id !== siteId) throw new Error(`manifest is for ${manifest.site_id}, not ${siteId}`);
    if (!manifest.origins.includes(location.origin)) throw new Error(`${location.origin} is not an allowed origin`);

    // In a frame of a site the manifest does not know: nothing is registered
    const framed = frameRefusal(manifest);
    if (framed) return reportFramed(framed);

    // A preview manifest (#319): nothing is registered for a visitor who did not ask for it
    if (manifest.preview === true && !previewVisitor()) return reportPreview();

    // #128: a fetch that is not the browser's (analytics often wraps it) only warns; a confirm that is not the
    // browser's turns off every tool that needs the person's yes (the reads still work)
    if (REPLACED.includes("fetch")) {
      console.warn(LOG, "window.fetch is not the browser's own: another script replaced it before the loader ran, and the tools' requests go through it");
    }

    // An auth block that cannot be used is reported once; the tools that need it are skipped
    const authProblem = manifest.auth === undefined ? "the manifest has no auth block" : authDefinitionError(manifest.auth);
    if (manifest.auth !== undefined && authProblem) console.error(LOG, `auth block not usable: ${authProblem}`);
    authState.login = loginSources(manifest);

    const tools = manifest.tools.filter((tool) => {
      if (!Object.hasOwn(EXECUTORS, tool.action?.type)) {
        console.warn(LOG, `skipping ${tool.name}: action ${tool.action?.type} not supported yet`);
        return false;
      }
      if (tool.action.type === "api_call" && tool.action.request?.auth === true && authProblem) {
        console.warn(LOG, `skipping ${tool.name}: it needs a login pass, but ${authProblem}`);
        return false;
      }
      if (confirmReplaced && needsApproval(tool)) return false;
      return true;
    });
    if (confirmReplaced) {
      const skipped = manifest.tools.filter((tool) => needsApproval(tool)).map((tool) => tool.name);
      console.error(LOG, `window.confirm is not the browser's own: another script replaced it before the loader ran, so the "Allow?" box cannot be trusted. ` +
        `The tools that need the person's yes are not registered${skipped.length ? ` (${skipped.join(", ")})` : ""}, and no other call that would ask runs`);
    }

    // name -> { tool, controller } for every tool registered right now; one controller per tool,
    // so a single tool can be unregistered when the route no longer matches
    const registered = new Map();
    let stopped = false;
    // #128: names another script on the page registered first. The agent would call that tool, thinking it is ours.
    // We never register it under another name. When the taken one needs the person's yes, none of ours stays on the
    // page, so the agent cannot be steered to the fake one among real ones.
    const conflicts = [];
    // A refusal is not always another script's: a browser may still hold the copy of a name this loader let go a
    // moment ago (a route change that swaps two tools of one name), and an InvalidStateError that does not say the
    // name is taken may be the page's own state. Such a refusal is tried once more, a moment later; only one that
    // stays (or says the name is taken, for a name this loader did not just let go) counts as a taken name.
    const letGo = new Map();      // name -> when this loader unregistered it
    const retried = new Set();    // names refused once and tried again
    const waiting = new Set();    // names whose one more try is still to come (a route check meanwhile leaves them)
    const stopAll = () => {
      stopped = true;
      for (const { controller } of registered.values()) controller.abort();
      registered.clear();
    };

    function register(tool) {
      if (stopped) return;   // a stolen name stopped everything while the others were being registered
      const controller = new AbortController();
      const failed = (err) => {
        if (registered.get(tool.name)?.controller === controller) registered.delete(tool.name);
        const saysTaken = /already|duplicate/i.test(String(err?.message ?? err));
        if (err?.name !== "InvalidStateError" && !saysTaken) return console.error(LOG, `could not register ${tool.name}:`, err);
        const justLetGo = Date.now() - (letGo.get(tool.name) ?? -Infinity) < 2000;
        if ((justLetGo || !saysTaken) && !retried.has(tool.name)) {
          retried.add(tool.name);
          waiting.add(tool.name);
          setTimeout(() => { waiting.delete(tool.name); resync(); }, 100);
          return;
        }
        retried.delete(tool.name);
        if (!conflicts.includes(tool.name)) conflicts.push(tool.name);
        console.error(LOG, `tool ${tool.name} was already registered by another script on this page: the agent would call that one, not ours`);
        if (needsApproval(tool) && !stopped) {
          stopAll();
          console.error(LOG, `${tool.name} needs the person's yes, so none of the tools of ${siteId} are registered on this page`);
        }
      };
      registered.set(tool.name, { tool, controller });
      try {
        // registerTool may return nothing or a promise, depending on the runtime
        Promise.resolve(mc.registerTool(toWebMcpTool(tool, manifest, runtime), { signal: controller.signal }))
          .then(() => { retried.delete(tool.name); }, failed);
      } catch (err) {
        failed(err);
      }
    }

    // Registers the tools that belong on location.pathname and unregisters those that no longer do.
    // A name already registered is never registered again (the browser would throw).
    function syncTools() {
      if (stopped) return;
      const wanted = new Map(); // the first matching tool with a given name wins
      for (const tool of tools) {
        if (!wanted.has(tool.name) && !conflicts.includes(tool.name) && belongsHere(tool)) wanted.set(tool.name, tool);
      }
      // #467: a form tool whose page is a fixed path is offered on every other page too (a call there opens its page),
      // after the tools that belong here: one of the same name that belongs on this page wins
      for (const tool of tools) {
        if (!wanted.has(tool.name) && !conflicts.includes(tool.name) && fixedPage(tool) !== undefined) wanted.set(tool.name, tool);
      }
      for (const [name, entry] of registered) {
        if (wanted.get(name) !== entry.tool) {
          registered.delete(name);
          letGo.set(name, Date.now());
          entry.controller.abort();
        }
      }
      for (const [name, tool] of wanted) {
        if (!registered.has(name) && !waiting.has(name)) register(tool);
      }
    }

    // Never let a loader error escape into the site's own pushState call
    const resync = () => {
      try { syncTools(); } catch (err) { console.error(LOG, err); }
    };

    syncTools();

    // A single-page app changes the route without reloading: re-check on back/forward and after
    // the site's own pushState/replaceState (the original runs first and its result is returned)
    window.addEventListener("popstate", resync);
    // Only the first copy of the loader runs (the loaded flag), so this one always wraps history. The flag is a mark for
    // others, read-only once set (#128); one that another script set first is reported, not obeyed.
    if (window.__webmcpForgeHistoryWrapped) console.warn(LOG, "another script set window.__webmcpForgeHistoryWrapped before the loader ran; route changes are watched anyway");
    {
      try {
        Object.defineProperty(window, "__webmcpForgeHistoryWrapped", { value: true, writable: false, configurable: false, enumerable: true });
      } catch {
        try { window.__webmcpForgeHistoryWrapped = true; } catch { /* read-only already: the mark stays as it is */ }
      }
      for (const method of ["pushState", "replaceState"]) {
        const original = history[method];
        history[method] = function (...args) {
          const result = original.apply(this, args);
          resync();
          return result;
        };
      }
    }

    // The Navigation API sees every route change, also one made through a pushState that the site
    // saved before this script ran (so our wrapper never saw it)
    window.navigation?.addEventListener?.("currententrychange", resync);

    document.documentElement.dataset.webmcpForgeMode = runtime;
    window.__webmcpForgeLoader = Object.freeze({
      mode: runtime,
      siteId,
      get tools() { return [...registered.keys()]; },
      // Looks at a dom_simulation tool without running it: nothing is clicked, filled or sent (#213)
      preflight: (name, input) => {
        const entry = registered.get(name);
        if (entry?.tool.action?.type !== "dom_simulation") return { ok: false, error: "not a registered dom_simulation tool" };
        // answered like a run: hidden characters removed, cookie values and known secret shapes masked
        // as execute() copies it (#128), and with the nulls it drops (#580)
        const bare = withoutNulls(isObject(input) ? NO_PROTOTYPE("", input) : ownCreate(null), entry.tool.input_schema);
        return ownParse(ownStringify(scrubShapes(withoutHidden(preflightDom(entry.tool, bare, manifest)), readableCookies())));
      },
      // Calls started, calls refused by a limit, tools paused right now (#125)
      get stats() { return limitStats(); },
      // Tool names another script registered first, and which of fetch and confirm were not the browser's (#128)
      get conflicts() { return [...conflicts]; },
      replaced: REPLACED,
      // Removes every tool for good: later navigation registers nothing
      unregisterAll: stopAll,
    });
    console.info(LOG, `${runtime}: ${registered.size} tools registered for ${siteId} on ${location.pathname}`);
  })().catch((err) => console.error(LOG, err));
})();
