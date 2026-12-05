  // 15-routes.js: Which tools belong on this page (available_on; no regular expression is built from manifest data),
  // and a form tool that opens its own page when it is called on another page (#467).
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- routes: which tools belong on this page ----

  // "/product/{id}" -> ["", "product", "{id}"]; one trailing slash is ignored ("/cart/" is "/cart")
  function segments(path) {
    const parts = path.split("/");
    if (parts.length > 2 && parts[parts.length - 1] === "") parts.pop();
    return parts;
  }

  // Length of the placeholder ("{name}" or "{{name}}", name without braces or "/") at s[i], or 0
  function placeholderAt(s, i) {
    for (const [open, close] of [["{{", "}}"], ["{", "}"]]) {
      if (!s.startsWith(open, i)) continue;
      let j = i + open.length;
      while (j < s.length && s[j] !== "{" && s[j] !== "}" && s[j] !== "/") j++;
      if (j > i + open.length && s.startsWith(close, j)) return j + close.length - i;
    }
    return 0;
  }

  // "{id}-{slug}.html" -> [null, "-", null, ".html"]: null is a placeholder, a string is fixed text
  function segmentParts(segment) {
    const parts = [];
    let text = "";
    for (let i = 0; i < segment.length;) {
      const n = placeholderAt(segment, i);
      if (n === 0) { text += segment[i++]; continue; }
      if (text) parts.push(text);
      text = "";
      parts.push(null);
      i += n;
    }
    if (text) parts.push(text);
    return parts;
  }

  // Left to right: fixed text must be there as written (case kept); a placeholder takes one or more
  // characters, the fewest first, and the whole segment must be used up. Failed (part, position)
  // pairs are remembered, so a segment with many placeholders stays cheap.
  function segmentMatches(segment, actual) {
    const parts = segmentParts(segment);
    const failed = new Set();
    const match = (p, at) => {
      if (p === parts.length) return at === actual.length;
      const key = p * (actual.length + 1) + at;
      if (failed.has(key)) return false;
      const part = parts[p];
      let ok = false;
      if (part !== null) {
        ok = actual.startsWith(part, at) && match(p + 1, at + part.length);
      } else {
        for (let end = at + 1; end <= actual.length && !ok; end++) ok = match(p + 1, end);
      }
      if (!ok) failed.add(key);
      return ok;
    };
    return match(0, 0);
  }

  // The matcher's work grows with placeholders x characters^2, so past these limits a route never
  // matches (one console.warn per template)
  const MAX_ROUTE_CHARS = 2048;
  const MAX_ROUTE_SEGMENTS = 32;
  const MAX_SEGMENT_PLACEHOLDERS = 4;
  const warnedRoutes = new Set();

  function overLimits(template, pathname) {
    if (template.length > MAX_ROUTE_CHARS || pathname.length > MAX_ROUTE_CHARS) return true;
    const want = segments(template);
    if (want.length - 1 > MAX_ROUTE_SEGMENTS || segments(pathname).length - 1 > MAX_ROUTE_SEGMENTS) return true;
    return want.some((s) => segmentParts(s).filter((part) => part === null).length > MAX_SEGMENT_PLACEHOLDERS);
  }

  // Segment by segment: "/product/{id}" matches "/product/12"; "/{id}-{slug}.html" matches
  // "/12-blue-chair.html". A placeholder never spans a "/". No regular expression is ever built
  // from manifest data.
  function routeMatches(template, pathname) {
    if (overLimits(template, pathname)) {
      if (!warnedRoutes.has(template)) {
        warnedRoutes.add(template);
        console.warn(LOG, `route ${template.slice(0, 100)} or this page's path is over the route limits; no match`);
      }
      return false;
    }
    const want = segments(template);
    const have = segments(pathname);
    return want.length === have.length && want.every((segment, i) => segmentMatches(segment, have[i]));
  }

  // No available_on means every page; query and fragment are not part of location.pathname
  const belongsHere = ({ available_on: routes }) =>
    routes == null ||
    (Array.isArray(routes) &&
      routes.some((route) => typeof route === "string" && routeMatches(route, location.pathname)));

  // #467: the page a form tool can open when it is called on another page: the first route in its available_on that is
  // a fixed path ("/reserve", not "/product/{id}": the loader cannot know which product) and that the opened page
  // matches again: same origin, no query or fragment, and its path is the route (so not "/reserve?step=1", "/reserve#f",
  // "/a/../logout", an encoded "/r%C3%A9serve" for "/réserve", or a route the URL parser reads as another site).
  // A route the page never matches would open itself for ever. undefined: it has none, so it is offered only on its
  // own pages, as before.
  function fixedPage(tool) {
    const routes = tool.action?.type === "declarative_form" && Array.isArray(tool.available_on) ? tool.available_on : [];
    return routes.find((route) => {
      if (typeof route !== "string" || !route.startsWith("/") || route.startsWith("//")) return false;
      if (!segments(route).every((segment) => segmentParts(segment).every((part) => part !== null))) return false;
      let url;
      try { url = new URL(route, location.origin); } catch { return false; }
      return url.origin === location.origin && url.search === "" && url.hash === "" && routeMatches(route, url.pathname);
    });
  }

  // The page a form tool opened last (#467), kept for the next page: if a form tool is called again within 30 s and
  // that page was not reached (it redirected, to a login or elsewhere, also by the page's own router after the load),
  // it is not opened again and again; the tool says so. Keyed by the page, so two form tools of one page cannot take
  // turns opening it. Forgotten when a form tool runs on that page, and by the refusal itself (one more try opens it).
  const openedKey = () => `webmcp-forge:opened:${siteId}`;
  const REOPEN_MS = 30_000;
  const lastOpened = () => {
    try { const saved = JSON.parse(sessionStorage.getItem(openedKey()) ?? "null"); return isObject(saved) ? saved : null; } catch { return null; }
  };
  const forgetOpened = () => { try { sessionStorage.removeItem(openedKey()); } catch { /* no storage: no guard */ } };
  function forgetArrival() {
    const last = lastOpened();
    if (last && typeof last.page === "string" && routeMatches(last.page, location.pathname)) forgetOpened();
  }

  // The answer of a form tool called away from its page (#467): the loader opens that page a moment later (so the
  // answer reaches the agent first, as for a submit), and the agent calls the tool again there. Nothing is filled
  // or sent across the page load: the second call is a normal call on the form's own page, with the approval box,
  // the limits and every check. A page that keeps unsaved work can still ask "Leave site?" (the browser's own box).
  function openFormPage(tool, page, hold) {
    const last = lastOpened();
    if (last && last.page === page && Date.now() - Number(last.at) < REOPEN_MS) {
      forgetOpened();                                    // the agent may try once more on purpose; then it is opened again
      return { ok: false, error: `${tool.name} works on ${page}, but opening it a moment ago led to ${location.pathname} instead (a redirect?), so it is not opened again` };
    }
    try { sessionStorage.setItem(openedKey(), JSON.stringify({ name: tool.name, page, at: Date.now() })); } catch { /* no storage: no guard */ }
    hold(sleep(SUBMIT_DELAY_MS).then(() => holdWhileLeaving(() => {
      try { location.assign(new URL(page, location.origin).href); } catch (err) { console.warn(LOG, `${tool.name}: could not open ${page}:`, err); }
    })));
    return { ok: false, opened: page, error: `${tool.name} works on ${page}: the loader is opening that page, call ${tool.name} again there` };
  }

