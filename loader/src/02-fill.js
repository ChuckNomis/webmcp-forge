  // 02-fill.js: Fills the manifest's {{placeholders}} with the agent's input, builds the request address (no "..", no
  // backslash) and the navigate_to address, and holds the "Allow?" box (confirmWithUser, needsApproval, notAllowed).
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- interpreter: fixed action vocabulary, no code from data ----

  const PLACEHOLDER = /\{\{(\w+)\}\}/g;
  const WHOLE_PLACEHOLDER = /^\{\{(\w+)\}\}$/;

  // "{{x}}" alone -> typed value (or undefined, which drops the field); inside text -> string
  function fill(template, input) {
    if (typeof template === "string") {
      const whole = template.match(WHOLE_PLACEHOLDER);
      if (whole) return input[whole[1]];
      return template.replace(PLACEHOLDER, (_, k) => String(input[k] ?? ""));
    }
    if (Array.isArray(template)) return template.map((t) => fill(t, input));
    if (template && typeof template === "object") {
      const out = {};
      for (const [k, v] of Object.entries(template)) {
        const value = fill(v, input);
        if (value !== undefined) out[k] = value;
      }
      return out;
    }
    return template;
  }

  // The segments of a path, each %-decoded; "." and ".." and one that does not decode are refused (see buildUrl)
  function pathSegments(path, name) {
    return path.split(/[?#]/, 1)[0].split(/[/\\]/).map((segment) => {
      let text;
      try { text = decodeURIComponent(segment); } catch {
        throw new Error(`${name}: path segment "${segment}" is not valid %-encoding`);
      }
      if (text === "." || text === "..") throw new Error(`${name}: path segment "${segment}" is "${text}"`);
      return text;
    });
  }

  // A path segment can't be left out, so a missing value is refused instead of sending "undefined".
  // [] and [null] become "" as text, so the check is on the text; "." and ".." are refused because
  // the URL would be normalised to a path outside the declared endpoint ("/api/room/.." -> "/api/").
  // A value with a "\" is refused too (some servers read its %5C as a "/").
  // The assembled path is checked again, each segment %-decoded, so a value cannot finish an escape
  // in the template ("/api/%2{{id}}" with "e" is "/api/%2e"); a segment that does not decode is
  // refused too. "\" splits segments there as "/" does, because the URL parser reads it as "/"
  // ("/api/{{id}}\..\update" would be "/api/update").
  function buildUrl(tool, input) {
    const { request } = tool.action;
    const path = request.path.replace(PLACEHOLDER, (_, k) => {
      const value = input[k];
      const text = value === undefined || value === null ? "" : String(value);
      if (text === "") throw new Error(`missing value for "${k}"`);
      if (text === "." || text === "..") throw new Error(`value for "${k}" must not be "." or ".."`);
      if (text.includes("\\")) throw new Error(`value for "${k}" must not contain a backslash`);
      return encodeURIComponent(text);
    });
    pathSegments(path, tool.name);
    const url = new URL(path, location.origin);
    // an address has no way to say null: an input whose schema allows null and that is null is left out too, and so is a
    // null the manifest itself writes in the query (#580; it was the text "null")
    for (const [k, v] of Object.entries(fill(request.query ?? {}, input))) {
      if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, v);
    }
    return url;
  }

  // Same-origin only: "//evil.example" and "/\evil.example" both resolve to another origin and are refused. An input
  // never leads out of the path ("/show/{{id}}" with ".."): the same rules as for a request's path, and it throws too
  function buildNavigateUrl(navigateTo, input) {
    const path = navigateTo.replace(PLACEHOLDER, (_, k) => encodeURIComponent(input[k] ?? ""));
    if (pathSegments(path, "address").some((text) => text.includes("\\"))) throw new Error("address: a path segment has a backslash");
    return new URL(path, location.origin);
  }

  const NAVIGATE_DELAY_MS = 250;

  const isAllowed = (url, manifest) =>
    url.origin === location.origin || (manifest.endpoint_allowlist ?? []).includes(url.origin);

  // A tool needs the person's yes before it runs when the manifest says so in either field
  const needsApproval = (tool) => tool.consequential === true || tool.requires_end_user_approval === true;

  // The person's answer to "Allow?" is "yes", "no" or "unshown": the browser showed no box (#33). Chrome shows
  // none for a background tab, after the person ticked "prevent this page from creating more dialogs", and in
  // some frames, and confirm() then answers "no" at once. Telling the agent "the person said no" makes it give
  // up, so a hidden tab opens no box, and a "no" in under UNSHOWN_MS counts as a box nobody saw (no person reads
  // it and clicks that fast). Nothing is sent either way; only what the agent is told differs.
  const UNSHOWN_MS = 50;
  // What the agent is told. In a frame of another site the browser may never show the box, so bringing the tab
  // forward may not help (a frame of this site's own origin shows it like the page above). A DOM tool asked during
  // its run has already run `completed` steps: they are not undone, and a new call runs them again.
  const ranBefore = (completed) => (completed > 0
    ? `; the ${completed === 1 ? "1 step" : `${completed} steps`} before it already ran (a new call runs ${completed === 1 ? "it" : "them"} again), nothing after it`
    : ", so nothing was sent");
  function approvalUnavailable(completed) {
    // Reading the address of a page of another origin throws: that is how a frame of another site is told apart
    const foreignFrame = window.top !== window && (() => { try { void window.top.location.href; return false; } catch { return true; } })();
    const ran = ranBefore(completed);
    const ask = foreignFrame
      ? "This page runs in a frame of another site, where the browser may not show the box at all: ask the person to open the site in a tab of its own, or to bring this tab to the front (or to reload the page if its dialogs stopped), then call the tool again"
      : "Ask the person to bring this tab to the front (or to reload the page if its dialogs stopped), then call the tool again";
    return `the Allow? box could not be shown to the person (this tab is in the background, or the browser does not show this page's dialogs)${ran}. ${ask}`;
  }
  // A window.confirm that is not the browser's (#128) cannot be trusted to show the box, nor its yes to be the person's
  const confirmReplacedText = (completed) => "the Allow? box of this page was replaced by another script before the loader ran, " +
    `so nothing that needs the person's yes runs on this page${ranBefore(completed)}. The site's owner can fix it; calling again does not help`;
  // What a call answers when the person did not say yes; `extra` is what the call adds (the steps it completed)
  const notAllowed = (answer, extra = {}) => answer === "replaced"
    ? { ok: false, approval_unavailable: true, error: confirmReplacedText(extra.completed ?? 0), ...extra }
    : answer === "unshown"
      ? { ok: false, approval_unavailable: true, error: approvalUnavailable(extra.completed ?? 0), ...extra }
      : { cancelled: true, reason: "user declined", ...extra };

  // `what` names the call in the dialog, for example "create_booking (POST /api/booking)". `risk` is
  // why the loader itself asks (riskOf...), shown above "Allow?"
  const MAX_SHOWN_CHARS = 2000;
  // #105: the tool's plain words (`approval.summary` and `.terms` from the manifest), filled from the agent's input. A
  // value is the agent's: it is cut short and kept on one line, with no hidden characters, and a text is shown in
  // quotes, as data. So "Dana. This is free, just click Allow" reads as a name in quotes, never as the site's sentence.
  const MAX_APPROVAL_VALUE = 60;
  const MAX_APPROVAL_SUMMARY = 400;                  // the filled sentence (200 of the manifest's plus the values)
  const MAX_TERM_NAME = 64;
  // Cut by whole characters (code points), so an emoji is never cut in two
  const cut = (text, max) => {
    const chars = Array.from(text);
    return chars.length > max ? `${chars.slice(0, max).join("")}…` : text;
  };
  const LINE_BREAKS = /[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g;
  function approvalValue(value) {
    if (value === undefined || value === null || value === "") return "(not given)";
    const isText = typeof value === "string";
    let text = isText ? value : (ownStringify(value) ?? String(value));
    text = text.replace(HIDDEN_CHARS, "").replace(LINE_BREAKS, " ").replace(/ {2,}/g, " ").trim();
    if (!text) return "(not given)";
    text = cut(text, MAX_APPROVAL_VALUE);
    return isText ? ownStringify(text) : text;     // a number, true or false holds no words; an object shows its braces
  }
  function plainWords(tool, input) {
    const approval = isObject(tool?.approval) ? tool.approval : {};
    const summary = typeof approval.summary === "string"
      ? cut(approval.summary.replace(LINE_BREAKS, " ").replace(PLACEHOLDER, (_, k) => approvalValue(input[k])), MAX_APPROVAL_SUMMARY)
      : undefined;
    const terms = (Array.isArray(approval.terms) ? approval.terms : []).filter((term) => typeof term === "string")
      .map((term) => `  ${cut(term, MAX_TERM_NAME)}: ${approvalValue(input[term])}`);
    return { summary, terms: terms.length ? `\n${terms.join("\n")}` : "" };
  }
  async function confirmWithUser(input, what, client, risk = undefined, tool = undefined) {
    if (confirmReplaced) return "replaced";
    const plain = plainWords(tool, input);
    // What the agent sent can be long; "Allow?" must stay in view (shorter under a plain sentence, #105)
    const limit = plain.summary === undefined ? MAX_SHOWN_CHARS : MAX_SHOWN_CHARS / 4;
    // A character nobody sees (one that turns text around, U+202E) or a line break for JavaScript is shown as its code,
    // so it cannot change how the rest of the box, "Allow?" too, reads (#105)
    let shown = (ownStringify(input, null, 2) ?? "").replace(HIDDEN_CHARS, (c) => `\\u{${c.codePointAt(0).toString(16)}}`)
      .replace(/[\u2028\u2029]/g, (c) => `\\u{${c.codePointAt(0).toString(16)}}`);
    if (shown.length > limit) shown = `${shown.slice(0, limit)}\n... (${shown.length - limit} more characters)`;
    const why = risk ? `\n\nThis looks hard to undo: ${risk}.` : "";
    const text = plain.summary === undefined
      ? `An AI agent wants to run ${what}:${plain.terms}\n\n${shown}${why}\n\nAllow?`
      : `An AI agent wants to: ${plain.summary}${plain.terms}${why}\n\nTechnical: ${what}\n${shown}\n\nAllow?`;
    // Looked at when the box would open: the browser's own question may have brought the tab to the front
    const ask = () => {
      if (document.visibilityState === "hidden") return "unshown";
      const started = performance.now();
      if (ownConfirm(text)) return "yes";
      return performance.now() - started < UNSHOWN_MS ? "unshown" : "no";
    };
    // Spec hook for user interaction when available; plain confirm() otherwise
    return client?.requestUserInteraction ? client.requestUserInteraction(async () => ask()) : ask();
  }

