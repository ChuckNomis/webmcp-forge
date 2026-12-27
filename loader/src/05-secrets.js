  // 05-secrets.js: Secrets the loader never sent, found by their shape (#124): tokens, secret headers and key=value
  // pairs, and the page's readable cookies.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- secrets the loader never sent, found by their shape (#124) ----
  // The scrub above knows only the secrets a call carried. A server can print others: a debug page
  // with the request headers, a JWT, another user's session id, a cookie of the page. Every result of
  // every tool type goes through these fixed patterns (constants here, never built from a manifest)
  // before the agent sees it. Best effort: a harmless value that looks like a secret is hidden too.

  // A JWT: base64url JSON ("eyJ") and at least one dot, so a cut one is still found
  const JWT = /(?<![\w-])eyJ[\w-]{5,}\.[\w-]{5,}(?:\.[\w-]*)?/g;
  // "Bearer <token>" and "Basic <base64>". A Bearer token needs a digit and a Basic value must decode
  // to "user:password", so "Bearer of news" and "Basic information" stay.
  const SCHEME_TOKEN = /\b(Bearer|Basic)(\s+)([\w~+/.=-]{8,})/gi;
  function schemeToken(match, scheme, space, token) {
    let hidden = /\d/.test(token);
    if (/^basic$/i.test(scheme)) {
      try { hidden = atob(token).includes(":"); } catch { hidden = false; }
    }
    return hidden ? `${scheme}${space}${SECRET_MASK}` : match;
  }
  // A header-like line: its whole value, to the end of the line (a cookie header holds several).
  // Also as a server variable ("HTTP_COOKIE: ..."). Values never take a quote or a backslash, so a
  // JSON string stays valid around the mask.
  const SECRET_HEADER = /\b((?:http_)?(?:(?:proxy[-_])?authorization|set[-_]cookie|cookie|x[-_]api[-_]key|x[-_]auth[-_]token|x[-_]x?csrf[-_]token|x[-_]xsrf[-_]token))(["']?[ \t]*:[ \t]*["']?)([^"'\\\r\n<]+)/gi;
  // "password=...", "access_token: ...", "PHPSESSID=...", "AWS_SECRET_ACCESS_KEY=...": one word after a
  // secret name. The common session cookie names are spelled out: a letter before "sessid" would
  // otherwise hide the name.
  const SECRET_PAIR = /(?<![a-z])(password|passwd|passphrase|client[-_]?secret|secret(?:[-_]?access)?(?:[-_]?key)?|api[-_]?(?:key|token)|access[-_]?token|refresh[-_]?token|id[-_]?token|auth[-_]?token|session[-_]?(?:id|token)|sessid|phpsessid|jsessionid|asp\.net_sessionid|connect\.sid|laravel_session|private[-_]?key)(["']?[ \t]*[:=][ \t]*["']?)([^\s"'\\&<>,;}]{4,})/gi;
  // JSON keys whose value is a secret (lower case, without "-" and "_"), and any key ending in one of
  // SECRET_KEY_ENDS ("db_password", "client_secret", "aws_secret_access_key", "set-cookie"). A key
  // named just "token" or "csrf_token" is left alone: paging tokens ("next_token") are what an agent
  // needs, and the loader's own CSRF token is scrubbed by value.
  const SECRET_KEYS = new Set(["passwd", "passphrase", "apikey", "xapikey", "apitoken", "accesstoken", "refreshtoken",
    "idtoken", "authtoken", "xauthtoken", "sessionid", "sessid", "phpsessid", "jsessionid", "sessiontoken",
    "privatekey", "authorization", "proxyauthorization"]);
  const SECRET_KEY_ENDS = ["password", "secret", "secretkey", "secretaccesskey", "cookie", "cookies"];
  // A cookie value this long is treated as a secret wherever it shows up
  const MIN_COOKIE_CHARS = 16;
  // How deep a result is walked; a deeper part is kept only if nothing in it looks like a secret
  const MAX_SHAPE_DEPTH = 64;

  const MASKS = [SECRET_MASK, CSRF_MASK];
  function isSecretKey(key) {
    const k = key.toLowerCase().replace(/[-_]/g, "");
    return SECRET_KEYS.has(k) || SECRET_KEY_ENDS.some((end) => k.endsWith(end));
  }
  // A value under a secret key that is hidden: a string, number, list or object, unless it is empty or
  // already a mask (true, false and null say nothing)
  const hidesValue = (v) => (typeof v === "string" && v !== "" && !MASKS.includes(v)) || typeof v === "number"
    || (Array.isArray(v) && v.length > 0) || (isObject(v) && Object.keys(v).length > 0);
  // Every key in a JSON text, for a part too deep to walk
  const JSON_KEY = /"((?:[^"\\]|\\.){1,200})"\s*:/g;
  const hasSecretKey = (json) => [...json.matchAll(JSON_KEY)].some((m) => isSecretKey(m[1]));

  // The values of the page's cookies that scripts can read, 16 characters or longer, as they are and
  // %-decoded, longest first. One with a quote, a backslash or a control character is left out (it
  // would be written differently in JSON). Read at every call: the page may have set new ones.
  function readableCookies() {
    const values = new Set();
    let jar = "";
    try { jar = document.cookie; } catch { /* a sandboxed page has no cookies */ }
    for (const pair of jar.split(";")) {
      const eq = pair.indexOf("=");
      if (eq === -1) continue;
      const raw = pair.slice(eq + 1).trim();
      let decoded = raw;
      try { decoded = decodeURIComponent(raw); } catch { /* not %-encoded */ }
      for (const value of [raw, decoded]) {
        if (value.length >= MIN_COOKIE_CHARS && !/["\\\x00-\x1F]/.test(value)) values.add(value);
      }
    }
    return [...values].sort((a, b) => b.length - a.length);
  }

  function shapeText(text, cookies) {
    return cookies.reduce((out, cookie) => replaceAll(out, cookie, SECRET_MASK), text)
      .replace(SECRET_HEADER, `$1$2${SECRET_MASK}`)
      .replace(JWT, SECRET_MASK)
      .replace(SCHEME_TOKEN, schemeToken)
      .replace(SECRET_PAIR, `$1$2${SECRET_MASK}`);
  }

  // A copy of `value` with every string scrubbed and the value of every secret-named key masked
  function scrubShapes(value, cookies, depth = 0) {
    if (typeof value === "string") return shapeText(value, cookies);
    if (value === null || typeof value !== "object") return value;
    if (depth >= MAX_SHAPE_DEPTH) {
      let json;
      try { json = ownStringify(value); } catch { return SECRET_MASK; }
      return shapeText(json, cookies) === json && !hasSecretKey(json) ? value : SECRET_MASK;
    }
    if (Array.isArray(value)) return value.map((v) => scrubShapes(v, cookies, depth + 1));
    // Keys are scrubbed too (a map keyed by session id). Two keys that scrub to the same text are kept
    // apart ("[secret]", "[secret] 2"), so no entry is lost. fromEntries defines each key, so a
    // "__proto__" key stays a key.
    const taken = new Set(Object.keys(value));
    return Object.fromEntries(Object.entries(value).map(([k, v]) => {
      let key = shapeText(k, cookies);
      if (key !== k) {
        for (let n = 2; taken.has(key); n++) key = `${shapeText(k, cookies)} ${n}`;
        taken.add(key);
      }
      return [key, isSecretKey(k) && hidesValue(v) ? SECRET_MASK : scrubShapes(v, cookies, depth + 1)];
    }));
  }

