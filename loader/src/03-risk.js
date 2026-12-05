  // 03-risk.js: What the loader itself finds risky, whatever the manifest says (#123): a DELETE, a risk or money word
  // (English and Hebrew) in the request's fixed text, on the button a step presses or in a bridge name, and the steps
  // only the person may do (#418). At its end: the call's cancel signal and reading an answer up to a cap.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- risk: what the loader itself sees in a call, whatever the manifest says ----
  // A manifest can be wrong ("check_order", not consequential, clicks "Cancel order"). So the loader
  // asks the person itself before a call that looks hard to undo: a DELETE, or a risk word in the
  // request's fixed text (path, query, body: the manifest's template with every {{placeholder}} taken
  // out), on the button or link it presses and where that goes (read on the page when the tool runs),
  // or in a bridge function's name. What the agent typed into the request never counts: searching for
  // "cancel" is not cancelling. Each riskOf... returns the reason for the dialog, or undefined. What is
  // too big to read whole is asked about too: a word may hide in the part that was not read.

  // The verbs and Hebrew stems are IRREVERSIBLE_VERBS and IRREVERSIBLE_STEMS of
  // packages/schema/webmcp_forge_schema/get_verbs.py, the list the scanner and the validator use
  // (loader-tests/tests/test_risk_words.py keeps them the same); the money words are the loader's own.
  const RISK_VERBS = ["delete", "remove", "cancel", "unsubscribe", "deactivate", "destroy", "close account"];
  const RISK_STEMS = ["מחק(?!ר)", "מחוק", "מחיק", "ביטול", "בטל(?!פ)", "הסר(?!ט)"];
  // Whole words, with no ending and no prefix letter except the "and" in ושלם and וקנו. The Hebrew ones
  // are the "pay!" and "buy!" of a button (שלם, שלמו, קנה, קנו). Not as stems, because another prefix or
  // an ending would turn them into other words: מושלם (perfect), השלם (complete!), שלמות (perfection),
  // קנוניה (conspiracy). שלם also means "whole", so "יום שלם" (a whole day) asks once too many; the
  // question says which word it saw.
  const MONEY_WORDS = ["pay", "buy", "purchase", "checkout", "check out", "refund", "transfer", "withdraw",
    "שלם", "שלמו", "קנה", "קנו", "ושלם", "ושלמו", "וקנה", "וקנו"];
  // Hebrew money stems (#134): payment, purchase, "to buy", "to pay", "a purchase" (קנייה, and קניה, the
  // spelling many sites use; it is also Kenya, an accepted extra question). Written with the final letter
  // where the word has one (תשלום, תשלומים). Left out on purpose: קניות and קניון (shopping, mall), רכוש
  // (property: only לרכוש, "to buy", counts, so "damage to property", נזק לרכוש, asks once too many)
  // and שלום (hello), which is not שלם.
  const MONEY_STEMS = ["תשלו(?:ם|מ)", "רכיש", "רכש", "לרכוש", "לשלם", "לקנות", "קנייה", "קניה", "קניית"];
  // Whole words only ("payment" is not "pay"); a Hebrew stem may carry up to two prefix letters and
  // any ending, as in get_verbs.py. The match runs on to the end of the word (15 letters at most), so
  // the question quotes the whole word: "לרכישת", not "לרכיש". Built once from the lists above, never
  // from manifest data.
  const LETTER = "[\\p{L}\\p{N}]";
  const escapeForRegExp = (word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const RISKY = new RegExp(
    `(?<!${LETTER})(?:(?:${[...RISK_VERBS, ...MONEY_WORDS].map((w) => escapeForRegExp(w).replaceAll(" ", " ?")).join("|")})(?!${LETTER})` +
    `|[והבלמכש]{0,2}(?:${[...RISK_STEMS, ...MONEY_STEMS].join("|")})${LETTER}{0,15})`,
    "u",
  );
  const MAX_RISK_TEXT = 10000;
  const MAX_RISK_TEXTS = 2000;                                     // a flat body of hundreds of fields is read whole
  // A manifest's own body may be deeper than the 8 levels an agent may send (MAX_BODY_DEPTH)
  const MAX_RISK_DEPTH = 32;
  const TOO_MUCH_TO_CHECK = "it has more text than the loader reads to check it";

  // The first risk word in any of the texts, as `"cancel"`. camelCase is split and anything that is
  // not a letter or a digit is a space, so "/api/order/7/cancel", "cancel_order" and "cancelOrder" match.
  // Combining marks (Hebrew vowel signs as in תַּשְׁלוּם, an accent written as its own character) are left
  // out first: they are not letters, so they would cut the word in pieces.
  function riskyWord(texts) {
    const given = texts.filter((text) => typeof text === "string" && text !== "");
    for (const text of given.slice(0, MAX_RISK_TEXTS)) {
      const words = text.slice(0, MAX_RISK_TEXT).replace(/\p{M}+/gu, "").replace(/(?<=[a-z0-9])(?=[A-Z])/g, " ")
        .replace(/[^\p{L}\p{N}]+/gu, " ").toLowerCase();
      const found = words.match(RISKY);
      if (found) return `it says "${found[0]}"`;
    }
    if (given.length > MAX_RISK_TEXTS || given.some((text) => text.length > MAX_RISK_TEXT)) return TOO_MUCH_TO_CHECK;
    return undefined;
  }

  // %-encoded text as a person reads it ("/api/l%C3%B6schen" -> "/api/löschen"). Each run of %XX is
  // decoded on its own, so a stray "%" elsewhere ("?off=50%") does not leave the rest encoded.
  function readable(text) {
    return text.replace(/(?:%[0-9A-Fa-f]{2})+/g, (run) => {
      try { return decodeURIComponent(run); } catch { return run; }
    });
  }

  // Where a link or a form goes, as words: its path and its query ("/cart?delete=1")
  const addressWords = (url) => readable(url.pathname + url.search);

  // The fixed text of a request template: its keys and its strings, with every {{placeholder}} taken
  // out (that part is the agent's). `out.cut` says a part was too deep or too long to read.
  function templateTexts(template, out = [], depth = 0) {
    if (out.cut) return out;
    if (depth > MAX_RISK_DEPTH || out.length > MAX_RISK_TEXTS) {
      out.cut = true;
      return out;
    }
    if (typeof template === "string") out.push(template.replace(PLACEHOLDER, " "));
    else if (Array.isArray(template)) template.forEach((t) => templateTexts(t, out, depth + 1));
    else if (isObject(template)) {
      for (const [key, value] of Object.entries(template)) {
        out.push(key);
        templateTexts(value, out, depth + 1);
      }
    }
    return out;
  }

  // From the manifest's request alone, so the hint and the question always agree. A read (GET) is left
  // alone here: a GET that changes state needs approval from the validator.
  function riskOfRequest(request) {
    const method = String(request.method ?? "").toUpperCase();
    if (method === "DELETE") return "it is a DELETE request";
    if (method === "GET") return undefined;
    const query = templateTexts(request.query ?? {});
    const body = templateTexts(request.body);
    const path = readable(String(request.path ?? "").replace(PLACEHOLDER, " "));
    return riskyWord([path, ...query, ...body]) ?? (query.cut || body.cut ? TOO_MUCH_TO_CHECK : undefined);
  }

  // The words an element carries on itself: aria-label, title, (an input button's) value, alt
  const ownLabels = (el) => [attr(el, "aria-label"), attr(el, "title"), attr(el, "value"), attr(el, "alt")];

  // What a person reads on a button: its text, its own labels and the alt text of icons inside it
  function labelsOf(el) {
    const icons = queryAll(el, "img[alt]").slice(0, 20).map((img) => attr(img, "alt"));
    return [el.innerText ?? el.textContent, ...ownLabels(el), ...icons];
  }

  // The form a submit button sends (its form owner, also a form named with form="..."), or null for
  // anything else. Read through the prototypes, so the page cannot shadow `type` or `form` on it.
  const getterOf = (proto, name) => Object.getOwnPropertyDescriptor(proto, name).get;
  function formItSubmits(el) {
    if (el instanceof HTMLButtonElement) {
      return getterOf(HTMLButtonElement.prototype, "type").call(el) === "submit" ? getterOf(HTMLButtonElement.prototype, "form").call(el) : null;
    }
    if (el instanceof HTMLInputElement) {
      const type = getterOf(HTMLInputElement.prototype, "type").call(el);
      return type === "submit" || type === "image" ? getterOf(HTMLInputElement.prototype, "form").call(el) : null;
    }
    return null;
  }

  // Steps only the person may do (#418, Poppy 1.0): the site marks an element or a wrapper around it.
  // "interaction": an agent may read it, never change it. "submission": an agent may fill the form,
  // never send it. Any other value counts as "interaction", the stricter one. Returns the strictest mark
  // on the element and everything around it (out of a shadow root too), or null.
  const USER_STEP = "data-poppy-user-step";
  const ONLY_PERSON = {
    interaction: `is marked ${USER_STEP}="interaction" by the site: only the person may change it`,
    submission: `would send what the site marked ${USER_STEP}: only the person may send it`,
  };
  // #560: the way up from an element, across shadow roots: its <slot> when it is slotted (it is shown inside the shadow
  // tree's wrappers), its parent, or the host of the shadow root it is in. Read through the prototypes, taken at the
  // start (#128), so a page cannot answer for them on the element. The marks, the hidden check and a click's link use it.
  const getRootNode = Node.prototype.getRootNode;
  const parentOf = getterOf(Node.prototype, "parentElement");
  const slotOf = getterOf(Element.prototype, "assignedSlot");
  const hostOf = getterOf(ShadowRoot.prototype, "host");
  const matchesOf = Element.prototype.matches;
  const rootOf = (node) => getRootNode.call(node);
  const composedParent = (node) => {
    const up = slotOf.call(node) ?? parentOf.call(node);
    if (up) return up;
    const root = rootOf(node);
    return root instanceof ShadowRoot ? hostOf.call(root) : null;
  };
  const closestComposed = (el, selector) => {
    for (let node = el; node; node = composedParent(node)) if (matchesOf.call(node, selector)) return node;
    return null;
  };
  function userStep(el) {
    let mark = null;
    for (let node = el; node; node = composedParent(node)) {
      const value = node instanceof Element ? attr(node, USER_STEP) : null;
      if (value === null) continue;
      if (value.trim().toLowerCase() !== "submission") return "interaction";
      mark = "submission";
    }
    return mark;
  }
  // A field a click may tick or open: a text box, a list, a radio or a checkbox (never a button)
  function isField(el) {
    if (el instanceof HTMLSelectElement || el instanceof HTMLTextAreaElement) return true;
    if (!(el instanceof HTMLInputElement)) return false;
    const type = getterOf(HTMLInputElement.prototype, "type").call(el);
    return TEXT_FIELD_TYPES.has(type) || type === "radio" || type === "checkbox";
  }
  // A click that only fills a form, never sends or resets one: on a field, on the label of a field or on
  // a drawer's summary (also on a <span> inside that label or summary, but not on a link or a button there)
  function onlyFills(el) {
    if (el instanceof HTMLInputElement || el instanceof HTMLSelectElement || el instanceof HTMLTextAreaElement
      || el instanceof HTMLButtonElement) return isField(el);
    const holder = el.closest("label, summary");
    if (!holder) return false;
    const control = el.closest('a[href], button, [role="button"], [role="link"]');
    if (control && holder.contains(control)) return false;
    if (holder.localName === "summary") return true;
    return holder instanceof HTMLLabelElement && isField(holder.control);
  }
  // A form the agent may not send: the form (or what is around it) is marked, one of its submit buttons
  // is, or one of its fields sits inside a "submission" mark (a fieldset around the card fields). A field
  // inside "interaction" alone does not stop the send: it is never filled, and sent as the person left it.
  // (Submit buttons are looked up in the page, not in form.elements: it leaves out <input type=image>.)
  const sendMarked = (form) => Boolean(userStep(form))
    || queryAll(rootOf(form), "button, input").some((el) => formItSubmits(el) === form && userStep(el))
    || [...getterOf(HTMLFormElement.prototype, "elements").call(form)].some((el) => userStep(el) === "submission");
  // The form a reset button clears, or null
  function formItResets(el) {
    const proto = el instanceof HTMLButtonElement ? HTMLButtonElement.prototype : el instanceof HTMLInputElement ? HTMLInputElement.prototype : null;
    return proto && getterOf(proto, "type").call(el) === "reset" ? getterOf(proto, "form").call(el) : null;
  }
  // A form the agent may not reset: the form or one of its fields is inside "interaction" (clearing is
  // changing; a "submission" field may be filled, so it may be cleared too)
  const resetMarked = (form) => userStep(form) === "interaction"
    || [...getterOf(HTMLFormElement.prototype, "elements").call(form)].some((el) => userStep(el) === "interaction");
  // Why a form may not be sent, in the words of its strictest mark
  const formRefusal = (form) => `the form ${userStep(form) === "interaction" ? ONLY_PERSON.interaction : ONLY_PERSON.submission}`;

  // A call that takes the login pass to another origin: runApiCall always asks about it (#230).
  const PASS_LEAVES = "it takes your login pass to another site";
  // A placeholder may sit in the host or the port, so two sample values are tried: either one off the
  // page's origin (or not a URL at all, when a placeholder is in it) counts.
  function passLeaves(request) {
    if (request.auth !== true) return false;
    const path = String(request.path ?? "");
    return ["x", "1"].some((v) => {
      try { return new URL(path.replace(PLACEHOLDER, v), location.origin).origin !== location.origin; } catch { return /\{\{\w+\}\}/.test(path); }
    });
  }

  // What the loader can tell before the tool runs, for the browser's consequentialHint. A form or a
  // DOM click is known only on the page, when it runs.
  function riskOfTool(tool) {
    const action = tool.action ?? {};
    if (action.type === "api_call") return riskOfRequest(action.request ?? {}) ?? (passLeaves(action.request ?? {}) ? PASS_LEAVES : undefined);
    if (action.type === "bridge_call") return riskyWord([String(action.method ?? "")]);
    return undefined;
  }

  // The agent's cancel signal is the second argument of execute (Chrome's docs: `{ signal }`)
  const agentSignal = (client) => (client?.signal instanceof AbortSignal ? client.signal : undefined);
  const wasCancelled = (client) => agentSignal(client)?.aborted === true;

  // Our own deadline, and the agent's cancel signal too when it gave one
  function callSignal(client) {
    const deadline = AbortSignal.timeout(FETCH_TIMEOUT_MS);
    const agent = agentSignal(client);
    return agent && typeof AbortSignal.any === "function" ? AbortSignal.any([deadline, agent]) : deadline;
  }

  // Reads an answer's body piece by piece and stops once it holds more than `limit` characters, so a
  // huge answer (or one that never ends) is not loaded whole. Decoded as UTF-8 like res.text().
  // `complete` is true only when the body was read to its end; false means the read stopped at the
  // limit (the body may have ended right there, but that is not known), and the rest is never asked for.
  async function readCapped(res, limit) {
    if (!res.body) return { text: "", complete: true };
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let text = "";
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return { text: text + decoder.decode(), complete: true };
        text += decoder.decode(value, { stream: true });
        if (text.length > limit) return { text, complete: false };
      }
    } finally {
      // hangs up on the rest of the answer (nothing to do when it was read to the end)
      reader.cancel().catch(() => {});
    }
  }

