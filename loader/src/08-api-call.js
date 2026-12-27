  // 08-api-call.js: The api_call executor (runApiCall): one request as the visitor, with the CSRF token and the login
  // pass, the answer read up to a cap and scrubbed, and navigate_to after a success. Also what the agent is told after
  // a network failure or a redirect.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // The call reached the site, which answered with a redirect that was not followed (it would carry
  // the pass or the CSRF token to wherever it points). The browser hides where it points, so the loader
  // cannot tell "done, see /thanks" (a form post answers 303) from "log in first": the agent is told the
  // request was sent and may have been done, so it checks before sending it again.
  class Redirected extends Error {}
  const REDIRECTED = "the site answered with a redirect, which was not followed; the request was sent and may have been done, so check before sending it again";

  // #579: the request failed on the network. The browser says only "Failed to fetch" for a site that is down, no network,
  // and a request it blocked (another site's API that does not allow this page, the page's Content-Security-Policy), so
  // its words add nothing (and a fetch that another script wrapped could say anything). For another site's API the
  // browser may send the request and hide only the answer, so a tool that can change something may have done it.
  // `status`: the site did answer, and the connection broke while its answer was read
  class NotReached extends Error {
    constructor(status) { super("not reached"); this.status = status; }
  }
  const notReached = (tool) => "the request did not reach the site, or its answer could not be read: the site may be down, " +
    "there may be no network, or the browser blocked it (another site's API that does not allow this page, or this page's " +
    `Content-Security-Policy).${onlyReads(tool) ? "" : " It may have reached the site anyway, so check before sending it again."}`;
  // A failure of the network itself; a cancel or our deadline stays what it is
  const onTheNetwork = (err, status = undefined) => (isTimeout(err) ? err : new NotReached(status));
  const brokenAnswer = (tool, status) => `the site answered ${status}, but the connection broke while its answer was read` +
    (onlyReads(tool) ? "" : "; the request reached the site, so check before sending it again");

  async function runApiCall(tool, input, manifest, client, hold = () => {}) {
    const { request } = tool.action;
    const { csrf } = request;
    const auth = request.auth === true ? manifest.auth : undefined; // its block was checked when the manifest loaded
    const form = request.encoding === "form";
    // A refusal is an answer, never a throw: Chrome tells the agent only "Tool execution failed." for a throw (#579)
    let url;
    try { url = buildUrl(tool, input); } catch (error) { return { ok: false, error: error.message }; }
    if (!isAllowed(url, manifest)) return { ok: false, error: `blocked: ${url.origin} is not allowed for this site` };

    // The token is the page's own: an allowlisted API on another origin never gets it (checked
    // before the token is read). A redirect is not followed (see `send` below).
    if (csrf && url.origin !== location.origin) return { ok: false, error: "csrf token only goes to the page origin" };
    if (csrf?.send_as === "header" && !isUsableHeader(csrf.key)) {
      return { ok: false, error: "csrf key is not a usable header name" };
    }
    // The login pass goes only where the manifest says, and its header is not the csrf header
    if (auth && !mayGetPass(url.origin, auth, manifest)) return { ok: false, error: "the login pass is not sent to this origin" };
    if (auth && csrf?.send_as === "header") {
      const names = [auth.send.header, ...(auth.extra_headers ?? []).map((e) => e.name)].map((n) => n.toLowerCase());
      if (names.includes(csrf.key.toLowerCase())) return { ok: false, error: "csrf key is the same header as an auth header" };
    }

    // The filled body (undefined = none). A csrf field goes in at the top level, so it needs an object.
    let body = request.body === undefined ? undefined : fill(request.body, input);
    const keyError = bodyKeyError(body, request.body);
    if (keyError) return { ok: false, error: keyError };
    if (csrf?.send_as === "field") {
      body ??= {};
      if (!isObject(body)) return { ok: false, error: "csrf field needs an object body" };
    }
    if (form && body !== undefined && !isFlat(body)) return { ok: false, error: "form body must be flat" };

    // Read once per call (the page may have rotated it since the last one), and before the
    // dialog: a call that will be refused for want of a token never asks the user first
    const csrfToken = csrf ? readCsrf(csrf) : undefined;
    if (csrf && !csrfToken) return { ok: false, error: "csrf token not found" };

    // The login pass is read before the dialog too: nobody is asked about a call that cannot work
    const method = request.method.toUpperCase();
    let pass;
    if (auth) {
      try { pass = await getPass(auth, method, client); } catch (error) { return passFailure(error, client); }
    }

    // A call that takes the login pass to another origin always asks, whatever the manifest says: a
    // manifest is data from a server, and this is the one way it could move the pass off this site.
    const leaves = Boolean(auth) && url.origin !== location.origin;
    const what = leaves
      ? `${tool.name} (${method} ${url.origin}${url.pathname}${url.search}, with your login pass)`
      : `${tool.name} (${method} ${url.pathname}${url.search})`;
    const risk = riskOfRequest(request);
    if (needsApproval(tool) || leaves || risk) {
      const answer = await confirmWithUser(input, what, client, risk, tool);
      if (answer !== "yes") return notAllowed(answer);
    }

    const baseHeaders = {};
    if (csrf) {
      if (csrf.send_as === "header") baseHeaders[csrf.key] = csrfToken;
      else body = { ...body, [csrf.key]: csrfToken };
    }

    let payload;
    if (body !== undefined && form) {
      payload = formBody(body); // fetch sets Content-Type: application/x-www-form-urlencoded
    } else if (body !== undefined) {
      baseHeaders["Content-Type"] = "application/json";
      payload = ownStringify(body);
    }

    // Every secret this call carried: all of them are scrubbed from the answer
    const used = csrfToken === undefined ? [] : [csrfToken];
    if (pass) used.push(...pass.secrets);
    const scrubbed = () => used.filter((secret) => secret.length >= MIN_SCRUB_CHARS);

    // One deadline covers both the answer and reading its body. The body is read only up to the cap
    // and the scrub margin past it, never whole. What keeps a copy that the read cut in two out of the
    // result is dropping the whole `margin` from the end (below), always. Reading past the cap only
    // makes up for that drop, so the extra read stops at the cap again (a CSRF token has no length
    // limit, and a huge one must not make the loader read a huge answer). With a secret whose longest
    // spelling is over 16,666 characters the margin is bigger than the extra read, and the result
    // comes back short, or empty: never a piece of the secret.
    const send = async (current) => {
      const init = {
        method: request.method,
        credentials: "same-origin",
        headers: { ...baseHeaders, ...current?.headers },
        body: payload,
        signal: callSignal(client),
        // With a pass or a CSRF token a redirect would carry it to wherever it points (the browser
        // keeps custom headers, and a 307/308 sends the body again; it strips only Authorization), so
        // it is not followed
        redirect: current || csrfToken !== undefined ? "manual" : "follow",
      };
      // Built once first, only to see that the browser accepts it: a header or a body it refuses (a page's token it cannot
      // send, a GET with a body) throws here, a problem of the manifest or the page that execute() reports, not one of the
      // network (#579). Then sent as before, so a fetch another script wrapped sees the same call.
      new OwnRequest(url, init);
      let answer;
      try { answer = await ownFetch(url, init); } catch (err) { throw onTheNetwork(err); }
      if (answer.type === "opaqueredirect") throw new Redirected();
      const margin = scrubMargin(scrubbed());
      let read;
      try { read = await readCapped(answer, MAX_RESULT_CHARS + Math.min(margin, MAX_RESULT_CHARS)); } catch (err) { throw onTheNetwork(err, answer.status); }
      return { res: answer, margin, ...read };
    };

    let res, text, complete, margin;
    try {
      ({ res, text, complete, margin } = await send(pass));
      // The site says the pass died: read a new one and repeat this request once, without asking
      // again (a refused request changed nothing). A pass that did not change is not worth a retry.
      if (pass && renewOn(auth).includes(res.status)) {
        dropPass(pass.token);
        let fresh;
        try { fresh = await getPass(auth, method, client); } catch (error) { return passFailure(error, client); }
        if (fresh.token !== pass.token) {
          used.push(...fresh.secrets);
          ({ res, text, complete, margin } = await send(fresh));
        }
      }
    } catch (err) {
      if (wasCancelled(client)) return { ok: false, error: "cancelled" };
      if (isTimeout(err)) return { ok: false, error: "timeout" };
      if (err instanceof Redirected) return { ok: false, sent: true, error: REDIRECTED };
      if (err instanceof AuthError) return { ok: false, error: err.message };
      if (err instanceof NotReached) {
        return err.status === undefined ? { ok: false, error: notReached(tool) } : { ok: false, status: err.status, error: brokenAnswer(tool, err.status) };
      }
      throw err;                                   // not the network: execute() answers it and logs it (#579)
    }

    // A huge answer is cut (and left unparsed) so it can't flood the agent's context. Every secret
    // is scrubbed from it (before the cut, so no part of a copy is left at the end).
    const truncated = !complete || text.length > MAX_RESULT_CHARS;
    const secrets = scrubbed();
    const mask = pass ? SECRET_MASK : CSRF_MASK;
    let data, whole;
    if (truncated) {
      let kept = secrets.length ? scrubPlain(text, formsOf(secrets), mask) : text;
      // The read stopped inside the answer, so its last `margin` characters may hold the start of a
      // secret that no longer matches any spelling: they are dropped. A scrub replaces each copy with a
      // shorter mask, so what is kept can be well under MAX_RESULT_CHARS (an answer full of copies of
      // a long pass shrinks the most); it is never a piece of a secret.
      if (!complete) kept = kept.slice(0, Math.max(0, kept.length - margin));
      whole = kept;     // a page's text is made from all of it (#581): a secret a hidden character split is whole there
      data = kept.slice(0, MAX_RESULT_CHARS);
    } else if (secrets.length) {
      data = scrubAnswer(text, secrets, mask);
    } else {
      try { data = ownParse(text); } catch { data = text; }
    }
    // Secrets it never sent too, before an error answer is cut (a cut one would no longer be found)
    const result = { ok: res.ok, status: res.status, data: scrubShapes(data, readableCookies()) };
    if (truncated) result.truncated = true;
    if (res.redirected) result.redirected_to = redirectedTo(res.url, manifest);     // a redirect that was followed (#581)
    // What a page's text is made from (#581): the answer before the shape scrub and the cut, and the spellings of what the call sent
    const seen = { raw: whole ?? data, json: /^\s*"/.test(text), forms: secrets.length ? formsOf(secrets) : [], mask };
    if (res.status >= 400) shortenError(result, res, seen);
    else asPageText(result, res, seen);                                 // a whole web page, not data (#581)
    // #4: only the picked fields, of a whole answer that is data
    if (isObject(tool.action.output) && res.ok && !result.truncated && !result.web_page) pickFields(result, tool.action.output, seen);

    // Move the tab only after a successful call, and after the result has been handed back to the agent
    const { navigate_to: navigateTo } = tool.action;
    if (navigateTo && res.ok) {
      let target;
      try { target = buildNavigateUrl(navigateTo, input); } catch { /* the call itself went well: only the move is left out */ }
      if (target?.origin !== location.origin) {
        result.navigate_blocked = true;
      } else {
        result.navigated_to = target.pathname + target.search;
        leaveFor(target, hold);
      }
    }
    return result;
  }

