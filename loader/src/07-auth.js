  // 07-auth.js: The login pass some APIs want: the manifest's auth block checked, where the pass comes from (the page,
  // or a request to the site), how long it is kept, and when it is read again.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- auth: the login pass some APIs want (slice 5) ----
  // A manifest with an `auth` block says where the pass (a token) is, how to show it and when it has
  // died. Only a tool with request.auth = true gets it. The pass lives in this closure and nowhere
  // else, and it is scrubbed from every answer.

  const MAX_SECRET_CHARS = 8192;
  const HEADER_VALUE = /^[\x21-\x7E](?:[\x20-\x7E]*[\x21-\x7E])?$/;  // printable ASCII, no edge spaces
  const JSON_PATH = /^[^.\s]+(?:\.[^.\s]+)*$/;
  const SAME_ORIGIN_PATH = /^\/(?![/\\])\S*$/;
  const PAGE_SOURCES = ["cookie", "meta", "local_storage", "session_storage"];
  const CHANGING_METHODS = ["POST", "PUT", "PATCH", "DELETE"];
  const ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];

  class AuthError extends Error {
    constructor(message, loginRequired = false) {
      super(message);
      this.loginRequired = loginRequired;
    }
  }

  // Authorization is allowed only as the header that carries the pass, never as any other header
  const isPassHeader = (name) =>
    typeof name === "string" && name.length <= 64 &&
    (isUsableHeader(name) || (HEADER_NAME.test(name) && name.toLowerCase() === "authorization"));

  // The reason a source is not usable, or undefined
  function sourceError(source) {
    if (!isObject(source)) return "is not an object";
    if (source.from === "request") {
      if (source.method !== "GET" && source.method !== "POST") return "request method must be GET or POST";
      if (typeof source.path !== "string" || !SAME_ORIGIN_PATH.test(source.path) || source.path.includes("\\")) {
        return "request path must be a same-origin path";
      }
      const keys = isObject(source.read) ? Object.keys(source.read) : [];
      if (keys.length !== 1 || (keys[0] !== "json" && keys[0] !== "header")) return "read needs exactly one of json and header";
      if (keys[0] === "json" && !(typeof source.read.json === "string" && JSON_PATH.test(source.read.json))) return "read.json is not a dotted path";
      if (keys[0] === "header" && !(typeof source.read.header === "string" && HEADER_NAME.test(source.read.header))) return "read.header is not a header name";
      if (source.csrf !== undefined) {
        const c = source.csrf;
        if (!isObject(c) || !["cookie", "meta", "input"].includes(c.from) || typeof c.name !== "string" || !c.name) return "csrf is not a csrf block";
        if (c.send_as !== "header" || !isUsableHeader(c.key)) return "csrf of a login pass request must go in a usable header";
      }
      if (source.body !== undefined) {
        if (source.encoding === "form" && !isFlat(source.body)) return "a form body must be flat";
        if (ownStringify(source.body).includes("{{")) return "body takes no placeholder";
      }
      return undefined;
    }
    if (PAGE_SOURCES.includes(source.from)) {
      if (typeof source.name !== "string" || !source.name || source.name.length > 256) return "name is missing";
      if (source.json !== undefined && !(typeof source.json === "string" && JSON_PATH.test(source.json))) return "json is not a dotted path";
      return undefined;
    }
    return "from is not a known source";
  }

  // The reason the whole block is not usable, or undefined
  function authDefinitionError(auth) {
    if (!isObject(auth)) return "auth is not an object";
    const bad = sourceError(auth.token);
    if (bad) return `token ${bad}`;
    if (!isObject(auth.send) || !isPassHeader(auth.send.header)) return "send.header is not a usable header name";
    const prefix = auth.send.prefix;
    if (prefix !== undefined && !(typeof prefix === "string" && prefix.length <= 32 && /^[\x20-\x7E]*$/.test(prefix))) return "send.prefix is not plain text";
    const renew = auth.renew_on;
    if (renew !== undefined && !(Array.isArray(renew) && renew.length >= 1 && renew.length <= 8 &&
        renew.every((s) => Number.isInteger(s) && s >= 400 && s <= 599))) return "renew_on is not a list of statuses";
    if (auth.send_to !== undefined && !(Array.isArray(auth.send_to) && auth.send_to.every((o) => typeof o === "string"))) return "send_to is not a list of origins";
    if (auth.extra_headers !== undefined) {
      const extras = auth.extra_headers;
      if (!Array.isArray(extras) || extras.length > 8) return "extra_headers is not a short list";
      const names = new Set([auth.send.header.toLowerCase()]);
      for (const extra of extras) {
        if (!isObject(extra) || !isUsableHeader(extra.name)) return "an extra header has no usable name";
        if (names.has(extra.name.toLowerCase())) return `header ${extra.name} is named twice`;
        names.add(extra.name.toLowerCase());
        const problem = sourceError(extra.value);
        if (problem) return `extra header ${extra.name}: ${problem}`;
        if (extra.on_methods !== undefined && !(Array.isArray(extra.on_methods) && extra.on_methods.every((m) => ALL_METHODS.includes(m)))) {
          return `extra header ${extra.name}: on_methods is not a list of methods`;
        }
      }
    }
    return undefined;
  }

  const renewOn = (auth) => auth.renew_on ?? [401];

  // The pass goes to this site's own origin, and to an origin in send_to that the manifest allows
  const mayGetPass = (origin, auth, manifest) =>
    origin === location.origin || ((auth.send_to ?? []).includes(origin) && isAllowed(new URL(origin), manifest));

  // Dotted keys into a JSON value: "data.token", "items.0.key". Own properties only. undefined: not there; null: the
  // path ends at a null or goes through one.
  function valueAt(value, path) {
    for (const key of path.split(".")) {
      if (value === null) return null;
      if (typeof value !== "object" || !Object.hasOwn(value, key)) return undefined;
      value = value[key];
    }
    return value;
  }

  // The text or number at a path of JSON text, as text, or undefined
  function jsonAt(text, path) {
    let value;
    try { value = valueAt(ownParse(text), path); } catch { return undefined; }
    return typeof value === "string" || typeof value === "number" ? String(value) : undefined;
  }

  // A cookie, a meta tag or a storage key, by name (storage can throw when it is blocked)
  function pageSourceValue(source) {
    let value;
    try {
      if (source.from === "cookie") value = readCookie(source.name);
      else if (source.from === "meta") value = document.querySelector(`meta[name="${CSS.escape(source.name)}"]`)?.content;
      else value = (source.from === "local_storage" ? window.localStorage : window.sessionStorage).getItem(source.name);
    } catch { value = undefined; }
    if (typeof value !== "string" || value === "") return undefined;
    return source.json === undefined ? value : jsonAt(value, source.json);
  }

  // The answer of a same-origin request (the visitor's cookies go along). `more` are headers to add.
  async function requestSourceValue(source, more, signal) {
    const url = new URL(source.path, location.origin);
    if (url.origin !== location.origin) throw new AuthError("the login pass request must stay on this site");
    const headers = { ...more };
    let payload;
    if (source.csrf) {
      const csrfToken = readCsrf(source.csrf);
      if (!csrfToken) throw new AuthError("csrf token for the login pass request not found", true);
      headers[source.csrf.key] = csrfToken;
    }
    if (source.body !== undefined && source.method === "POST") {
      if (source.encoding === "form") {
        payload = formBody(source.body);
      } else {
        headers["Content-Type"] = "application/json";
        payload = ownStringify(source.body);
      }
    }
    let res;
    try {
      // redirect "manual": a redirect would carry our headers to wherever it points, so it is not followed
      res = await ownFetch(url, { method: source.method, credentials: "same-origin", headers, body: payload, signal, redirect: "manual" });
      if (res.type === "opaqueredirect") throw new AuthError("the login pass request was redirected, so it was not followed");
      if (res.status === 401 || res.status === 403) {
        throw new AuthError(`the site answered ${res.status} to the login pass request`, true);
      }
      if (!res.ok) throw new AuthError(`the site answered ${res.status} to the login pass request`);
      if (source.read.header !== undefined) return res.headers.get(source.read.header) ?? undefined;
      const { text, complete } = await readCapped(res, MAX_RESULT_CHARS);
      if (!complete || text.length > MAX_RESULT_CHARS) throw new AuthError("the answer to the login pass request is too large");
      return jsonAt(text, source.read.json);
    } catch (error) {
      if (error instanceof AuthError) throw error;
      if (isTimeout(error)) throw new AuthError("timeout reading the login pass");
      throw new AuthError("could not read the login pass");
    } finally {
      // A body that was not read (a refusal, a pass taken from a header) is not needed: hang up on it.
      // readCapped hangs up on the one it read (its stream is locked then).
      if (res?.body && !res.body.locked) res.body.cancel().catch(() => {});
    }
  }

  // A value that can be put in a header, or an AuthError that does not repeat it
  function usableSecret(value, what) {
    if (value === undefined || value === "") throw new AuthError(`${what} not found`, true);
    if (value.length > MAX_SECRET_CHARS || !HEADER_VALUE.test(value)) throw new AuthError(`${what} is not a usable header value`);
    return value;
  }

  // What is known right now: the pass, the extra header values, and the reads in flight. `login` holds the page values
  // that the manifest names for the login (see loginSources), `loginSeen` their values when they were last looked at,
  // `loginGen` the number of those values, and `tokenGen` the number that the kept pass was read with (#667).
  const authState = { token: undefined, tokenAt: 0, extras: new Map(), extrasFor: undefined, flights: new Map(),
    login: [], loginSeen: [], loginGen: 0, tokenGen: -1 };

  // One read at a time per source, shared by every call that needs it. The read has our deadline only;
  // the agent's cancel signal ends that agent's wait, not the read the others wait for.
  function sharedRead(key, read, client) {
    let flight = authState.flights.get(key);
    if (!flight) {
      flight = read(AbortSignal.timeout(FETCH_TIMEOUT_MS)).finally(() => authState.flights.delete(key));
      authState.flights.set(key, flight);
    }
    const signal = agentSignal(client);
    return signal ? raceAbort(flight, signal) : flight;
  }

  async function sourceValue(source, more, signal) {
    return source.from === "request" ? requestSourceValue(source, more, signal) : pageSourceValue(source);
  }

  // #667: the page values that the manifest reads for the login and for CSRF: the cookies, meta tags and storage keys
  // in `auth` (the CSRF of the pass request, the extra headers) and the CSRF cookies and meta tags of the tools. Not a
  // form's field: it belongs to a form, and a page draws forms and takes them away. A new login changes some of these
  // values (most sites give a new CSRF cookie), so a kept pass is used again only while they are the same as when it
  // was read: the visitor may have logged out and another person logged in, in another tab or in this page, at a site
  // that does not end the old pass. Known limit: a login that changes only an HttpOnly cookie cannot be seen.
  function loginSources(manifest) {
    const sources = [];
    const add = (source) => {
      if (!isObject(source) || !PAGE_SOURCES.includes(source.from) || typeof source.name !== "string") return;
      if (!sources.some((s) => s.from === source.from && s.name === source.name)) sources.push({ from: source.from, name: source.name });
    };
    if (isObject(manifest.auth)) {
      add(manifest.auth.token?.csrf);
      for (const extra of Array.isArray(manifest.auth.extra_headers) ? manifest.auth.extra_headers : []) {
        add(extra?.value);
        add(extra?.value?.csrf);                  // the CSRF of an extra header's own request
      }
    }
    for (const tool of manifest.tools) add(tool?.action?.request?.csrf);
    return sources;
  }
  // The login values get a new number each time they are seen to change. A pass, its extra headers and a read in
  // flight belong to the number they were read with. A read that ends after a change is used by the calls that waited
  // for it, but it is not kept, and a call after the change never joins it. Thus a site that sets one of these values
  // itself at each pass or extra-header request gets its pass read at every call: safe, because the loader cannot tell
  // that from a login.
  function loginGeneration() {
    const now = authState.login.map((source) => pageSourceValue(source));
    if (now.length !== authState.loginSeen.length || now.some((value, i) => value !== authState.loginSeen[i])) {
      authState.loginSeen = now;
      authState.loginGen += 1;
    }
    return authState.loginGen;
  }
  const passKept = () => authState.token !== undefined && Date.now() - authState.tokenAt < PASS_TTL_MS
    && authState.tokenGen === loginGeneration();

  // A pass from the page (cookie, meta tag, storage) is read every time: the page owns it and may have
  // changed it. A pass from a request is kept for PASS_TTL_MS, while the login values stay the same (#667).
  // Returns the pass and the number of the login values it belongs to.
  async function getToken(auth, client) {
    const gen = loginGeneration();
    if (auth.token.from !== "request") return { token: usableSecret(pageSourceValue(auth.token), "login pass"), gen };
    if (passKept()) return { token: authState.token, gen };
    const token = await sharedRead(`token:${gen}`, async (signal) => {
      const read = usableSecret(await sourceValue(auth.token, {}, signal), "login pass");
      if (loginGeneration() === gen) {           // not kept when the login values changed during the read
        authState.token = read;
        authState.tokenAt = Date.now();
        authState.tokenGen = gen;
      }
      return read;
    }, client);
    return { token, gen };
  }

  // Everything an auth call carries: the pass in its header, and the extra headers for this method
  // A kept pass that the site refuses while an extra header is read (it died since the last call) is
  // dropped and read again, once, like a dead pass in the tool request itself.
  async function getPass(auth, method, client) {
    const kept = auth.token.from === "request" && passKept();
    const before = authState.token;
    try {
      return await readPass(auth, method, client);
    } catch (error) {
      if (!(kept && error instanceof AuthError && error.loginRequired)) throw error;
      dropPass(before);
      return readPass(auth, method, client);
    }
  }

  async function readPass(auth, method, client) {
    const { token, gen } = await getToken(auth, client);
    // The extra headers belong to the pass and to the login values they were read with (#667): a new login with the
    // same pass text still reads them again
    const owner = `${gen}:${token}`;
    if (authState.extrasFor !== owner) {
      authState.extras.clear();
      authState.extrasFor = owner;
    }
    const headers = { [auth.send.header]: (auth.send.prefix ?? "") + token };
    const secrets = [token];
    const extras = auth.extra_headers ?? [];
    for (let i = 0; i < extras.length; i++) {
      const extra = extras[i];
      if (!(extra.on_methods ?? CHANGING_METHODS).includes(method)) continue;
      // The cache is this pass's only while extrasFor says so: the visitor may have switched account
      // while an earlier header was being read
      let value = authState.extrasFor === owner ? authState.extras.get(i) : undefined;
      if (value === undefined) {
        // The read belongs to this pass: another pass (an account switch) starts its own read and
        // never gets this one's answer
        value = await sharedRead(`extra:${i}:${owner}`, async (signal) => {
          const found = usableSecret(await sourceValue(extra.value, { [auth.send.header]: headers[auth.send.header] }, signal), `header ${extra.name}`);
          if (authState.extrasFor === owner) authState.extras.set(i, found);
          return found;
        }, client);
      }
      headers[extra.name] = value;
      secrets.push(value);
    }
    return { token, headers, secrets };
  }

  // The pass died. Another call may already have read a new one: only drop the one that failed.
  function dropPass(failed) {
    if (authState.token === failed) authState.token = undefined;
    authState.extras.clear();
    authState.extrasFor = undefined;
  }

  // The answer for a call that could not get the pass
  function passFailure(error, client) {
    if (wasCancelled(client) || error?.name === "AbortError") return { ok: false, error: "cancelled" };
    if (error instanceof AuthError) {
      return error.loginRequired ? { ok: false, login_required: true, error: error.message } : { ok: false, error: error.message };
    }
    return { ok: false, error: "could not read the login pass" };
  }

