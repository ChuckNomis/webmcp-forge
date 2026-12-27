  // 04-csrf.js: The CSRF token (read from the page by its name at call time), the header rules, and the scrub of the
  // exact secrets a call sent (#124).
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- csrf: the token is read from the page at call time, by name; it is never logged ----

  // Exact name match ("XSRF-TOKEN" is not "XXSRF-TOKEN"); the value is %-decoded
  function readCookie(name) {
    for (const pair of document.cookie.split(";")) {
      const eq = pair.indexOf("=");
      if (eq === -1 || pair.slice(0, eq).trim() !== name) continue;
      const raw = pair.slice(eq + 1).trim();
      try { return decodeURIComponent(raw); } catch { return raw; }
    }
    return undefined;
  }

  // undefined when the page has no such cookie, meta tag or input
  function readCsrf({ from, name }) {
    if (from === "cookie") return readCookie(name);
    if (from === "meta") return document.querySelector(`meta[name="${CSS.escape(name)}"]`)?.content;
    if (from === "input") return document.querySelector(`input[name="${CSS.escape(name)}"]`)?.value;
    return undefined;
  }

  // An HTTP token (no space, colon, CR or LF), and not a header the browser sets itself or forbids
  // (the token would be dropped, or would break the request) or that carries the request's own
  // meaning (X-HTTP-Method-Override changes the method on some servers)
  const HEADER_NAME = /^[A-Za-z0-9!#$&'*+.^_`|~-]+$/;
  const RESERVED_HEADERS = new Set([
    "host", "cookie", "cookie2", "accept-charset", "content-type", "content-length", "origin", "referer", "user-agent", "accept",
    "accept-encoding", "connection", "authorization", "transfer-encoding", "set-cookie",
    "access-control-request-method", "access-control-request-headers", "dnt", "via", "upgrade",
    "expect", "keep-alive", "te", "trailer", "date", "x-http-method", "x-http-method-override",
    "x-method-override",
  ]);
  const RESERVED_HEADER_PREFIXES = ["sec-", "proxy-", "access-control-request-"];
  function isUsableHeader(key) {
    if (typeof key !== "string" || !HEADER_NAME.test(key)) return false;
    const lower = key.toLowerCase();
    return !RESERVED_HEADERS.has(lower) && !RESERVED_HEADER_PREFIXES.some((p) => lower.startsWith(p));
  }

  // Best effort: every copy of the token in an answer (a header dump, a page with the hidden field)
  // becomes CSRF_MASK, as it is and in its common encodings. A server that changes the token in
  // other ways can still return it. Not for a token under MIN_SCRUB_CHARS, which would also hit
  // ordinary text.
  const CSRF_MASK = "[csrf-token]";
  const SECRET_MASK = "[secret]";  // the login pass, and secrets found by their shape
  const MIN_SCRUB_CHARS = 6;
  const replaceAll = (text, find, by) => text.split(find).join(by);
  const jsonEscaped = (text) => ownStringify(text).slice(1, -1);

  // The token as it is, inside a JSON string and inside a JSON string in a JSON string (each also
  // with "/" written "\/", as PHP writes it, at every level), %-encoded (encodeURIComponent, also
  // with lower-case hex), form-encoded (URLSearchParams: a space is "+") and HTML-escaped. Longest
  // first, so no form is cut by a shorter one.
  const htmlEscaped = (text) => text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const htmlNamed = (text) => text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const lowerHex = (text) => text.replace(/%[0-9A-F]{2}/g, (m) => m.toLowerCase());
  function tokenForms(token) {
    const forms = new Set();
    // encodeURIComponent throws on a lone surrogate; that form is skipped, the others still count
    try { forms.add(encodeURIComponent(token)); } catch { /* no %-encoded form */ }
    forms.add(new URLSearchParams([["", token]]).toString().slice(1));
    for (const form of [...forms]) forms.add(lowerHex(form));
    // the bases: the token, HTML-escaped (two spellings), and with a lone surrogate written as the
    // U+FFFD that a form encoder sends and a server echoes back
    const wellFormed = token.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, "\uFFFD");
    let layer = new Set();
    for (const base of [token, wellFormed]) {
      for (const text of [base, htmlEscaped(base), htmlNamed(base), htmlNamed(base).replaceAll("&#39;", "&apos;")]) {   // &apos; too (#581)
        layer.add(text);
        layer.add(text.replaceAll("/", "\\/"));
      }
    }
    for (let level = 0; level < 3; level++) {
      layer.forEach((text) => forms.add(text));
      const next = new Set();
      layer.forEach((text) => {
        const escaped = jsonEscaped(text);
        next.add(escaped);
        next.add(escaped.replaceAll("/", "\\/"));
      });
      layer = next;
    }
    forms.delete("");
    return [...forms].sort((a, b) => b.length - a.length);
  }

  const scrubText = (text, forms, mask) => forms.reduce((out, form) => replaceAll(out, form, mask), text);

  // Every string (and object key) in parsed JSON, so a token in a JSON string inside a string is
  // found too
  function scrubValue(value, forms, numberLike, mask) {
    if (typeof value === "string") return scrubText(value, forms, mask);
    // a number that prints as (or contains) a secret
    if (numberLike && typeof value === "number") {
      const printed = String(value);
      return scrubText(printed, forms, mask) === printed ? value : mask;
    }
    if (Array.isArray(value)) return value.map((v) => scrubValue(v, forms, numberLike, mask));
    if (isObject(value)) {
      // fromEntries defines each key, so a "__proto__" key stays a key
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [scrubText(k, forms, mask), scrubValue(v, forms, numberLike, mask)]));
    }
    return value;
  }

  // JSON writes any character as a backslash-u escape; text that is not parsed (a long answer, a
  // page) is read with those decoded, so "\u0073ecret" is found as "secret"
  const unescapeU = (text) => text.replace(/\\u([0-9a-fA-F]{4})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
  function scrubPlain(text, forms, mask) {
    const decoded = unescapeU(text);
    const found = scrubText(decoded, forms, mask);
    return found === decoded ? scrubText(text, forms, mask) : found;
  }

  // A secret that could be written as a JSON number (digits, sign, dot, exponent)
  const NUMBER_LIKE = /^[-+0-9.eE]+$/;

  // Every spelling of every secret, longest first, so no spelling is cut by a shorter one
  const formsOf = (secrets) => [...new Set(secrets.flatMap(tokenForms))].sort((a, b) => b.length - a.length);

  // How far past the cut an answer is read when secrets must be scrubbed from it: far enough that a
  // copy that starts before the cut is read whole, in its longest spelling, even with every character
  // written as a six-character backslash-u escape (scrubPlain decodes those)
  const scrubMargin = (secrets) => 6 * Math.max(0, ...formsOf(secrets).map((form) => form.length));

  // The text is scrubbed before it is parsed, and the parsed value again. A scrub that breaks the
  // JSON (a secret that ends inside an escape) falls back to scrubbing the parsed original, except
  // for a secret that can be a JSON number: parsing would round or reprint it and scrubValue never
  // looks at numbers, so the scrubbed text is returned. A scrub that cannot finish (JSON nested too
  // deep to walk) returns the mask for the whole answer. An answer that is not JSON stays scrubbed
  // text. `secrets` is a list (the CSRF token, the login pass, the extra header values).
  function scrubAnswer(text, secrets, mask) {
    const forms = formsOf(secrets);
    const clean = scrubText(text, forms, mask);
    const numberLike = secrets.some((secret) => NUMBER_LIKE.test(secret));
    for (const candidate of [clean, text]) {
      if (candidate === text && numberLike && clean !== text) break;
      let parsed;
      try {
        parsed = ownParse(candidate);
      } catch (error) {
        if (error instanceof RangeError) return mask;
        continue;
      }
      try { return scrubValue(parsed, forms, numberLike, mask); } catch { return mask; }
    }
    return scrubPlain(text, forms, mask);
  }

