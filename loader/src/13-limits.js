  // 13-limits.js: How often tools may run (#125): limits per tool and in total, an exclusive tool runs once at a
  // time, a pause after failures, and a limit per page load. The windows, failures and pauses are kept in
  // sessionStorage; the count per page load is not.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- limits: how often tools may run (#125) ----
  // Checked before anything else (no question, no request, no input check):
  // - a sliding window per tool and one for all tools together: at most N calls started in the last
  //   W ms (a refused call does not count);
  // - an exclusive tool (see `exclusive`) runs once at a time: a second call while the first runs,
  //   waits for "Allow?", or has left work running (a page function that outlived its timeout, a form
  //   submit or a navigate_to a moment after the answer, and the page load they start) is refused. A
  //   tool is never held busy longer than MAX_HOLD_MS;
  // - a tool that failed LIMITS.failures times in a row pauses for LIMITS.pauseMs; one success, or the
  //   end of the pause, starts the count again (a call that ends during the pause does not count);
  // - a backstop: after LIMITS.perPage calls on this page load every tool refuses until a reload.
  // The windows, the failure counts and the pauses are kept in sessionStorage for this site, so a
  // tool that loads a new page (a form submit, navigate_to) is still counted after the load. Every call
  // reads storage and merges it before it counts and writes, so an older page (back from the
  // back/forward cache) never wipes what a newer one counted. A tool is known by its name and its routes.
  const LIMITS_KEY = `webmcp-forge:limits:${siteId}`;
  const MAX_HOLD_MS = 60000;
  const limiter = {
    calls: 0,
    refused: 0,
    total: [],                          // start times (Date.now()) of the calls in the window, oldest first
    tools: new Map(),                   // key -> { name, starts, failures, pausedUntil, busy }
    warnedPage: false,
  };
  // JSON, so ["/a,b"] and ["/a", "b"] are two keys
  const limitKey = (tool) => ownStringify([tool.name, Array.isArray(tool.available_on) ? tool.available_on : null]);
  const nameOfKey = (key) => {
    try { const [name] = ownParse(key); return typeof name === "string" ? name : undefined; } catch { return undefined; }
  };
  const newState = (name) => ({ name, starts: [], failures: 0, pausedUntil: 0, busy: 0 });
  const toolState = (tool) => {
    const key = limitKey(tool);
    if (!limiter.tools.has(key)) limiter.tools.set(key, newState(tool.name));
    return limiter.tools.get(key);
  };

  // A tool that runs once at a time: it needs the person's yes; the loader asks about it itself (a
  // DELETE, a risk word); or what it does is known only on the page, where the loader may find it risky
  // while it runs: every form (it submits) and every DOM tool that clicks; or it moves the tab. Worked out once per tool.
  const exclusiveOf = new WeakMap();
  function exclusive(tool) {
    if (!exclusiveOf.has(tool)) {
      const { action } = tool;
      const onPage = action?.type === "declarative_form"
        || (action?.type === "dom_simulation" && Array.isArray(action.steps) && action.steps.some((step) => step?.op === "click" || step?.op === "open"))
        || onlyNavigates(action);
      exclusiveOf.set(tool, needsApproval(tool) || Boolean(riskOfTool(tool)) || onPage);
    }
    return exclusiveOf.get(tool);
  }

  // Start times from storage or memory that can be used now: inside the window and not in the future
  // (a clock set back would otherwise fill a window for an hour), at most as many as the window holds
  const usable = (v, [count, ms], now) =>
    (Array.isArray(v) ? v.filter((t) => Number.isFinite(t) && t <= now && t > now - ms).slice(-count) : []);
  // A pause that ends further away than a whole pause came from another clock: cut to one pause
  const usablePause = (v, now) => (Number.isFinite(v) ? Math.min(v, now + LIMITS.pauseMs) : 0);

  // Merges what storage holds (written by this page or another page of this visit) into memory:
  // both windows' starts, the higher failure count, the later pause. Anything odd is dropped.
  function readLimits() {
    let saved;
    try { saved = ownParse(sessionStorage.getItem(LIMITS_KEY) ?? "null"); } catch { return; }
    if (!isObject(saved)) return;
    const now = Date.now();
    // the starts of both lists, each time as often as the list that has it more often (two calls in
    // one millisecond are two starts; a start both lists have is one)
    const merge = (mine, theirs, size) => {
      const counts = new Map();
      for (const list of [mine, usable(theirs, size, now)]) {
        const here = new Map();
        for (const t of list) here.set(t, (here.get(t) ?? 0) + 1);
        for (const [t, n] of here) counts.set(t, Math.max(counts.get(t) ?? 0, n));
      }
      return usable([...counts].flatMap(([t, n]) => Array(n).fill(t)).sort((a, b) => a - b), size, now);
    };
    limiter.total = merge(limiter.total, saved.total, LIMITS.total);
    if (!isObject(saved.tools)) return;
    for (const [key, v] of Object.entries(saved.tools)) {
      const name = nameOfKey(key);
      if (!isObject(v) || name === undefined) continue;
      if (!limiter.tools.has(key)) limiter.tools.set(key, newState(name));
      const state = limiter.tools.get(key);
      state.starts = merge(state.starts, v.starts, LIMITS.perTool);
      state.failures = Math.max(state.failures, whole(v.failures, 0) ? Math.min(v.failures, LIMITS.failures - 1) : 0);
      state.pausedUntil = Math.max(state.pausedUntil, usablePause(v.pausedUntil, now));
    }
  }
  // Writes memory to storage. admit and settle read storage first (readLimits) in the same task, so no
  // other page can write in between. A tool with nothing to remember (no start in its window, no
  // failure, no pause, not busy) is left out, so storage does not grow.
  function saveLimits() {
    const now = Date.now();
    const tools = {};
    for (const [key, state] of limiter.tools) {
      state.starts = usable(state.starts, LIMITS.perTool, now);
      if (!state.starts.length && !state.failures && state.pausedUntil <= now && !state.busy) {
        limiter.tools.delete(key);
        continue;
      }
      tools[key] = { starts: state.starts, failures: state.failures, pausedUntil: state.pausedUntil };
    }
    limiter.total = usable(limiter.total, LIMITS.total, now);
    try { sessionStorage.setItem(LIMITS_KEY, ownStringify({ total: limiter.total, tools })); } catch { /* no storage: limits per page */ }
  }
  readLimits();

  // How long until a window of [count, ms] has room again (0 = room now). Drops the starts that left it
  // (and any from the future).
  function waitFor(starts, size, now) {
    const kept = usable(starts, size, now);
    starts.splice(0, starts.length, ...kept);
    return kept.length < size[0] ? 0 : kept[0] + size[1] - now;
  }

  // The refusal for this call, or undefined when it may run (then it is counted as started)
  function admit(tool) {
    readLimits();
    const now = Date.now();
    const state = toolState(tool);
    const refuse = (result) => { limiter.refused++; return result; };
    if (limiter.calls >= LIMITS.perPage) {
      if (!limiter.warnedPage) console.warn(LOG, `${LIMITS.perPage} tool calls on this page; every tool is refused until the page is reloaded`);
      limiter.warnedPage = true;
      return refuse({ ok: false, error: "too many calls on this page; reload to continue" });
    }
    state.pausedUntil = usablePause(state.pausedUntil, now);
    if (state.pausedUntil > now) {
      return refuse({ ok: false, error: "tool paused after repeated failures", retry_after_ms: Math.ceil(state.pausedUntil - now) });
    }
    const wait = Math.max(waitFor(state.starts, LIMITS.perTool, now), waitFor(limiter.total, LIMITS.total, now));
    if (wait > 0) return refuse({ ok: false, error: "rate_limited", retry_after_ms: Math.ceil(wait) });
    if (exclusive(tool) && state.busy > 0) return refuse({ ok: false, error: "already running" });
    limiter.calls++;
    state.starts.push(now);
    limiter.total.push(now);
    saveLimits();
    return undefined;
  }

  // Counts a finished call for the pause rule. The person saying no (or an "Allow?" box nobody saw), the agent cancelling, a call
  // that was sent but redirected (it may have worked) and a form tool that opened its own page (#467) are
  // neither a failure nor a success; so is a call that ends while the tool is paused (it started before the pause).
  function settle(tool, result) {
    if (!isObject(result) || result.cancelled === true || result.error === "cancelled" || result.sent === true) return;
    if (result.approval_unavailable === true) return;  // a box nobody saw says nothing about the tool (#33)
    if (result.opened !== undefined) return;            // a form tool that opened its own page (#467): it did not fail
    readLimits();
    const state = toolState(tool);
    if (state.pausedUntil > Date.now()) return;
    if (result.ok !== false) {
      state.failures = 0;
    } else if (++state.failures >= LIMITS.failures) {
      state.failures = 0;
      state.pausedUntil = Date.now() + LIMITS.pauseMs;
    }
    saveLimits();
  }

  // A promise that ends when the page starts loading another page and that load has had time to end
  // (FETCH_TIMEOUT_MS), or at once when `start()` loads nothing. Uses the Navigation API's navigate
  // event (fired as a navigation starts); without it, the load is not waited for.
  function holdWhileLeaving(start) {
    let leaving = false;
    const onNavigate = () => { leaving = true; };
    window.navigation?.addEventListener?.("navigate", onNavigate);
    try { start(); } finally { window.navigation?.removeEventListener?.("navigate", onNavigate); }
    return leaving ? sleep(FETCH_TIMEOUT_MS) : Promise.resolve();
  }

  // Moves the tab a moment after the answer was handed back; the tool stays busy until the tab has moved (or had time to)
  const leaveFor = (target, hold) => hold(sleep(NAVIGATE_DELAY_MS).then(() => holdWhileLeaving(() => location.assign(target))));

  // What window.__webmcpForgeLoader.stats shows: a fresh copy every time
  const limitStats = () => {
    const now = Date.now();
    const paused = [...limiter.tools.values()].filter((state) => state.pausedUntil > now).map((state) => state.name);
    return { calls: limiter.calls, refused: limiter.refused, paused: [...new Set(paused)] };
  };

