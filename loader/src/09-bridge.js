  // 09-bridge.js: The bridge_call executor (runBridgeCall): a call to a function the site put on window.__toolBridge.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- bridge_call: a function the site itself put on window.__toolBridge ----

  // Stops waiting when the signal fires. The page's function itself cannot be stopped from here: it
  // gets the same signal as its second argument and may watch it.
  function raceAbort(promise, signal) {
    return new Promise((resolve, reject) => {
      const onAbort = () => reject(signal.reason ?? new DOMException("aborted", "AbortError"));
      if (signal.aborted) return onAbort();
      signal.addEventListener("abort", onAbort, { once: true });
      promise.then(resolve, reject).finally(() => signal.removeEventListener("abort", onAbort));
    });
  }

  // The bridge is looked up when the tool is called, not when it is registered: a page may add it
  // later and take it away again (the golden checkout does). Only the bridge's own functions can be
  // called, so a manifest can never reach `constructor`, `toString` or anything else inherited (the
  // schema's name pattern would allow them). It is checked before the person is asked: no point in
  // "Allow?" for a call that cannot run.
  async function runBridgeCall(tool, input, manifest, client, hold = () => {}) {
    const { method, args } = tool.action;
    const bridge = window.__toolBridge;
    if (bridge === null || typeof bridge !== "object") return { ok: false, error: "bridge not available on this page" };
    if (!Object.hasOwn(bridge, method) || typeof bridge[method] !== "function") {
      return { ok: false, error: `bridge method ${method} is not available` };
    }
    // New objects every time (fill builds them), so the page cannot change the manifest's template
    const filled = fill(args ?? {}, input);
    const what = `${tool.name} (bridge ${method})`;
    const risk = riskyWord([method]);
    if (needsApproval(tool) || risk) {
      const answer = await confirmWithUser(input, what, client, risk, tool);
      if (answer !== "yes") return notAllowed(answer);
    }

    const signal = callSignal(client);
    let value;
    try {
      // the page's function may run on after a timeout or a cancel: the tool stays busy until it ends
      const work = Promise.resolve().then(() => bridge[method](filled, { signal }));
      hold(work);
      value = await raceAbort(work, signal);
    } catch (err) {
      if (wasCancelled(client)) return { ok: false, error: "cancelled" };
      if (isTimeout(err)) return { ok: false, error: "timeout" };
      // The page's own words, so under `data` like any other site text (#127). Scrubbed before the
      // cut, so a secret cut in two is still found (#124).
      return { ok: false, error: "bridge method failed", data: shapeText(visible(String(err?.message ?? err)), readableCookies()).slice(0, 300) };
    }

    if (value === undefined) return { ok: true };
    let json;
    try { json = ownStringify(value); } catch { return { ok: false, error: "bridge result is not JSON" }; }
    if (json === undefined) return { ok: true };                   // a function or a symbol
    // a big result is scrubbed before it is cut, like an error message
    if (json.length > MAX_RESULT_CHARS) {
      return { ok: true, data: ownStringify(scrubShapes(ownParse(json), readableCookies())).slice(0, MAX_RESULT_CHARS), truncated: true };
    }
    return { ok: true, data: ownParse(json) };
  }

