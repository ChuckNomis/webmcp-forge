  // 11-dom.js: The dom_simulation executor (runDomSimulation): the steps on the page the person sees (navigate, fill,
  // select, click, open, wait_for, extract), the preflight that only looks (#213), and the table EXECUTORS of the four
  // executors.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- dom_simulation: steps on the page the person is looking at ----

  const DOM_OPS = new Set(["navigate", "fill", "select", "click", "open", "wait_for", "extract"]);
  const MAX_STEPS = 50;
  const MAX_EXTRACT = 100;
  const MAX_EXTRACT_TEXT = 2000;

  // The call was cancelled by the agent or ran out of time
  class StepStop extends Error {}

  // A click step with a value (#3) chooses: its selector names a group of options, and the value is the text of one of
  // them. The whole text wins over a part of it; spaces do not count ("5 + 1" is "5+1").
  const choosing = (s) => s?.op === "click" && s.value !== undefined;
  const takesValue = (s) => s?.op === "fill" || s?.op === "select" || choosing(s);
  function optionsWith(found, value, fail, failLater) {
    const words = (text) => visible(String(text ?? "")).replace(/\s+/g, "").toLowerCase();
    const want = typeof value === "string" || typeof value === "number" ? words(value) : "";
    if (!want) return fail("needs the text of one option");
    const texts = found.map((el) => [words(el.textContent), words(attr(el, "aria-label"))]);
    for (const fits of [(text) => text === want, (text) => text.includes(want)]) {
      const hits = found.filter((el, i) => texts[i].some(fits));
      if (hits.length) return hits;
    }
    return failLater(`has no option ${ownStringify(String(value))}`);
  }

  // Looks at a click target WITHOUT clicking. Returns { click } or throws a FormToolError. Never a file
  // or password box, never a link or a form that leaves the site (a javascript: address has no origin and
  // never passes), never a link or form that opens another window, never what a person cannot see.
  function planClick(label, selector, manifest, settling = false, value = undefined) {
    const fail = (why) => { throw new FormToolError(`${label} ${why}`); };
    const failLater = (why) => { throw new FormToolError(`${label} ${why}`, true); };
    let found;
    try { found = queryAll(document, selector); } catch { return fail("has a selector that is not valid"); }
    if (found.length === 0) failLater("is not on the page");
    if (value !== undefined) found = optionsWith(found, value, fail, failLater);
    // The site's marks for steps only the person may do (#418), looked at before the checks that only wait,
    // so a marked button that is disabled for now is still refused before any step runs (and on every
    // twin, before the shown one is picked). Nothing inside "interaction" is clicked; inside "submission"
    // only a click that fills is (a box, the label of a field, a drawer); nothing sends or resets a marked
    // form. A click on a label also reaches the field it is for, which may sit inside another mark, so
    // that field is looked at too.
    for (const one of found) {
      const labelled = one.closest("label")?.control;
      for (const target of labelled && labelled !== one ? [one, labelled] : [one]) {
        const mark = userStep(target);
        if (mark === "interaction") fail(ONLY_PERSON.interaction);
        if (mark === "submission" && !onlyFills(target)) fail(ONLY_PERSON.submission);
        const button = target.closest('button, input') ?? target;
        const sends = formItSubmits(button);
        if (sends && sendMarked(sends)) fail(userStep(sends) === "interaction" ? ONLY_PERSON.interaction : ONLY_PERSON.submission);
        const resets = formItResets(button);
        if (resets && resetMarked(resets)) fail(ONLY_PERSON.interaction);
      }
    }
    const el = found.length > 1 ? oneShown(found, fail, failLater, settling) : found[0];   // a hidden twin is left out (#463)
    if (!(el instanceof HTMLElement)) fail("is not something to click");
    if (el instanceof HTMLInputElement && ["file", "password", "hidden"].includes(el.type)) fail("is never clicked");
    if (el.matches(":disabled")) failLater("is disabled");
    const hidden = hiding(el, settling);
    if (hidden === "trap") fail("is hidden from people");
    if (hidden === "later") failLater("is hidden from people");

    const where = (url, how) => {
      if (!isAllowed(url, manifest)) fail(`blocked: this click ${how} ${url.origin}, which is not allowed for this site`);
    };
    // What the click says it does: the words on it, and where its link or form goes. A click on an icon
    // or a <span> inside a button or a link lands on that button or link, so it counts too: a <button>
    // with its text, anything bigger (a link around a whole product card) only with its own labels and
    // its address, or every word on the card would count.
    // (out of a shadow root too, #560: a click inside a component that sits in a link follows that link)
    const control = closestComposed(el, 'button, input, a[href], [role="button"], [role="link"]') ?? el;
    const around = control === el ? [] : control instanceof HTMLButtonElement ? labelsOf(control) : ownLabels(control);
    const says = [...labelsOf(el), ...around];
    const link = closestComposed(el, "a[href]");
    if (link) {
      let url;
      try { url = new URL(attr(link, "href"), location.href); } catch { return fail("has an address that is not valid"); }
      where(url, "goes to");
      const target = attr(link, "target");
      if (target && target !== "_self") fail("opens another window or frame");
      says.push(addressWords(url), readable(url.hash));
    }
    const form = formItSubmits(control);
    if (form) {
      let url;
      try { url = new URL(attr(control, "formaction") ?? attr(form, "action") ?? "", location.href); } catch { return fail("has an address that is not valid"); }
      where(url, "sends a form to");
      const target = attr(control, "formtarget") ?? attr(form, "target");
      if (target && target !== "_self") fail("opens another window or frame");
      says.push(addressWords(url));
    }
    return { el, click: () => el.click(), risk: riskyWord(says) };
  }

  // open: "open this drawer if it is closed, do nothing if it is open". A click on a <summary> would
  // close a drawer that is already open (or was left open by the last call).
  function planOpen(label, selector, manifest, settling = false) {
    const plan = planClick(label, selector, manifest, settling);
    const details = plan.el.localName === "summary" ? plan.el.parentElement : null;
    if (details?.localName !== "details") throw new FormToolError(`${label} is not the summary of a drawer`);
    return { ...plan, click: () => { if (!details.open) plan.click(); } };
  }

  // Tries again while the problem is only "not there yet", until `waitMs` have passed
  async function untilReady(attempt, waitMs, stopped) {
    const deadline = Date.now() + waitMs;
    for (;;) {
      try {
        return attempt();
      } catch (error) {
        if (!(error instanceof FormToolError) || !error.later || Date.now() >= deadline) throw error;
        const halt = stopped();
        if (halt) throw new StepStop(halt);
        await sleep(100);
      }
    }
  }

  // wait_for: an element that is there and shown (display: none does not count)
  async function waitForElement(selector, waitMs, stopped, pick = keepSelector) {
    const deadline = Date.now() + waitMs;
    for (;;) {
      if (queryAll(document, pick(document, selector)).some((el) => el.getClientRects().length > 0)) return true;
      const halt = stopped();
      if (halt) throw new StepStop(halt);
      if (Date.now() >= deadline) return false;
      await sleep(50);
    }
  }

  // #735: the attributes an extract step may read with the text: a data-* attribute, or the href of a link on this
  // origin. Never one whose name says it may hold a secret (the same words as webmcp_forge_schema/extract_attributes.py).
  const EXTRACT_ATTR = /^(?:href|data-[a-z0-9][a-z0-9_.:-]{0,58})$/;
  const SECRET_ATTR = /token|secret|passw|passphrase|credential|csrf|xsrf|nonce|session|sessid|authoriz|apikey|cookie|privatekey|signature|jwt/;
  const MAX_EXTRACT_ATTRS = 5;
  const MAX_ATTR_CHARS = 500;
  function attributesProblem(names) {
    if (!Array.isArray(names) || names.length === 0 || names.length > MAX_EXTRACT_ATTRS || new Set(names).size !== names.length) {
      return `may name 1 to ${MAX_EXTRACT_ATTRS} different attributes`;
    }
    for (const name of names) {
      if (typeof name !== "string" || !EXTRACT_ATTR.test(name)) return `may not read the attribute ${ownStringify(name)}: only data-* and href are read`;
      if (SECRET_ATTR.test(name.replace(/[-_.:]/g, ""))) return `may not read the attribute ${name}: its name says it may hold a secret`;
    }
    return null;
  }
  function readAttribute(el, name) {
    const raw = attr(el, name);
    if (raw === null) return null;
    if (name === "href") {
      let url;
      try { url = new URL(raw, document.baseURI); } catch { return null; }   // where the link really goes (a <base> counts)
      // a link to another site, with a user:password@ in it, or too long to give whole is not given
      return url.origin === location.origin && !url.username && !url.password && url.href.length <= MAX_ATTR_CHARS ? url.href : null;
    }
    return visible(raw).slice(0, MAX_ATTR_CHARS);
  }

  // The tidied texts of what a person can see under a selector (an extract step, #127), and with `attributes`
  // one item per element: its text and those attributes (#735). `found`: some text or attribute value was read.
  function readExtract(selector, attributes) {
    const texts = [];
    const items = attributes ? [] : undefined;
    let found = false;
    let truncated = false;
    let total = 0;
    for (const el of queryAll(document, selector)) {
      if (hiding(el)) continue;                                    // what a person cannot see is not read
      // hidden characters go first, so the squeeze, the trim and the cut see what a person sees (#127)
      const text = visible(String(el.innerText ?? el.textContent ?? "")).replace(/\s+/g, " ").trim().slice(0, MAX_EXTRACT_TEXT);
      const item = attributes ? { text } : undefined;
      let size = text.length;
      for (const name of attributes ?? []) { item[name] = readAttribute(el, name); size += item[name]?.length ?? 0; }
      if (texts.length >= MAX_EXTRACT || total + size > MAX_RESULT_CHARS) { truncated = true; break; }
      texts.push(text);
      items?.push(item);
      total += size;
      if (size > 0) found = true;
    }
    return { texts, items, found, truncated };
  }

  // The look at one fill, select, click or open step, shared by a run and the preflight so they cannot drift apart
  // `settling`: a look during a run, after a step that may have set something moving (see hiding)
  function planStep(label, s, value, manifest, settling = false, pick = keepSelector) {
    const selector = pick(document, s.selector);
    if (s.op === "fill" || s.op === "select") return planField(document, label, selector, value, "on the page", s.op === "fill" ? "text" : "choice", settling);
    if (s.op === "click") return planClick(label, selector, manifest, settling, value);
    if (s.op === "open") return planOpen(label, selector, manifest, settling);
    return undefined;
  }

  // Is this address another page than the one the person is on?
  function leavesPage(target) {
    const trim = (path) => (path.length > 1 ? path.replace(/\/$/, "") : path);
    return trim(target.pathname) !== trim(location.pathname);
  }

  // A tool that only takes the person to a page (go_to_login). Only such a tool may go to another page: the load ends
  // the run, so no step can follow it
  const onlyNavigates = (action) => action?.type === "dom_simulation" && Array.isArray(action.steps)
    && action.steps.length === 1 && action.steps[0]?.op === "navigate";

  // What is wrong with a step before the page is even looked at (shared with the preflight), or null. `alone`: onlyNavigates
  function stepProblem(s, i, label, given, alone) {
    if (!isObject(s) || !DOM_OPS.has(s.op)) return `step ${i + 1} has an unknown op ${ownStringify(s?.op)}`;
    if (s.op === "navigate") {
      const address = String(s.url ?? "");
      let target;
      try { target = buildNavigateUrl(address, given); } catch { return `${label} has an address that is not valid`; }
      if (target.origin !== location.origin) return `blocked: ${label} goes to ${target.origin}`;
      if (leavesPage(target)) {
        if (!alone) return `${label} is not supported yet: open that page first`;
        // "#details" or "login" is read from the site's root, not from this page, so it would open a page nobody meant
        if (!/^(?:\/|https?:)/i.test(address)) return `${label} has an address that is not valid`;
      }
    } else if (typeof s.selector !== "string" || s.selector.length === 0 || s.selector.length > 1000) {
      return `${label} needs a selector`;
    }
    if (s.op === "extract" && s.attributes !== undefined) {
      const bad = attributesProblem(s.attributes);
      if (bad) return `${label} ${bad}`;
    }
    return null;
  }

  async function runDomSimulation(tool, input, manifest, client, hold = () => {}, pick = keepSelector) {
    const steps = tool.action.steps;
    if (!Array.isArray(steps) || steps.length === 0) return { ok: false, error: "a DOM tool needs steps" };
    if (steps.length > MAX_STEPS) return { ok: false, error: `a DOM tool may have at most ${MAX_STEPS} steps` };
    const given = isObject(input) ? input : ownCreate(null);
    const labelOf = (i) => {
      const s = steps[i];
      const target = typeof s.selector === "string" ? s.selector : typeof s.url === "string" ? s.url : "";
      return `step ${i + 1} (${s.op}${target ? " " + target.slice(0, 60) : ""})`;
    };

    // 1. The steps themselves, and the page they are for. Nothing is touched.
    const prepared = [];
    for (let i = 0; i < steps.length; i++) {
      const s = steps[i];
      const bad = stepProblem(s, i, labelOf(i), given, onlyNavigates(tool.action));
      if (bad) return { ok: false, error: bad, step: i + 1 };
      prepared.push({ s, label: labelOf(i), index: i, value: takesValue(s) ? fill(s.value, given) : undefined });
    }
    const skip = (p) => takesValue(p.s) && (p.value === undefined || p.value === null);
    const planOf = (p, settling = false) => planStep(p.label, p.s, p.value, manifest, settling, pick);
    const acts = (p) => p.s.op === "fill" || p.s.op === "select" || p.s.op === "click" || p.s.op === "open";
    // #39: a filled box is left (blur, focusout) when a person would leave it. Look at the next step that acts (not a
    // wait_for, an extract or a navigate). It fills or chooses in a box: this box is left right after it is filled (a
    // page may load the next box's choices only then). Else the box stays entered, until a later step fills or chooses
    // in a box, or clicks or opens something that was shown before the typing (a Send button): the box is left just
    // before that click, which is then looked up on the page as leaving the box left it. A click on something the
    // typing brought up (a suggestion: React Select and most site searches close their list when the box is left)
    // keeps it entered.
    const fills = (q) => q?.s.op === "fill" || q?.s.op === "select";
    const nextActing = (p) => prepared.find((q) => q.index > p.index && !skip(q) && acts(q));
    const matches = (q) => { try { return queryAll(document, pick(document, q.s.selector)); } catch { return []; } };
    // What the clicks after p may hit that is shown now, before the typing: the targets of its later click and open
    // steps, up to the next step that fills or chooses in a box
    const shownBefore = (p) => {
      const out = new Set();
      for (const q of prepared) {
        if (q.index <= p.index || skip(q) || !acts(q)) continue;
        if (fills(q)) break;
        for (const el of matches(q)) if (!hiding(el)) out.add(el);
      }
      return out;
    };

    // 2. Look at every step that can be looked at, changing nothing: what can never work is reported
    // now, before the person is asked. A step whose element is only "not there yet" waits for later.
    // A click that looks hard to undo is found now too, so the person is asked before any step runs.
    // A step after one that acts (a click, open, fill or select) is looked at with the patient rule of a
    // run (see hiding): the step before it may open the drawer it sits in, closed off screen for now (#463).
    const risks = [];
    for (const p of prepared) {
      if (skip(p)) continue;
      try {
        if (p.s.op === "wait_for" || p.s.op === "extract") queryAll(document, pick(document, p.s.selector));
        else {
          const plan = planOf(p, prepared.some((q) => q.index < p.index && !skip(q) && acts(q)));   // always: it is the check (a navigate step has no plan)
          if (plan?.risk && !risks.includes(plan.risk)) risks.push(plan.risk);
        }
      } catch (error) {
        if (error instanceof FormToolError && error.later) continue;
        if (error instanceof FormToolError) return { ok: false, error: error.message, step: p.index + 1 };
        if (error instanceof DOMException && error.name === "SyntaxError") {
          return { ok: false, error: `${p.label} has a selector that is not valid`, step: p.index + 1 };
        }
        throw error;
      }
    }

    const todo = prepared.filter((p) => !skip(p));
    const listing = todo.slice(0, 8).map((p) => `${p.s.op} ${p.s.selector ?? p.s.url}`).join(", ");
    const what = `${tool.name} (${todo.length} steps on this page: ${listing}${todo.length > 8 ? ", ..." : ""})`.slice(0, 400);
    // Every reason is named (two risky buttons: both), and remembered: a step asks again for any reason not among them
    const risk = risks.join("; and ") || undefined;
    if (needsApproval(tool) || risk) {
      const answer = await confirmWithUser(input, what, client, risk, tool);
      if (answer !== "yes") return notAllowed(answer);
    }
    const named = new Set(risks.filter((reason) => reason !== TOO_MUCH_TO_CHECK));      // "too much to check" names nothing
    if (wasCancelled(client)) return { ok: false, error: "cancelled" };
    const target = onlyNavigates(tool.action) ? buildNavigateUrl(String(steps[0].url ?? ""), given) : undefined;
    if (target && leavesPage(target)) {
      leaveFor(target, hold);
      return { ok: true, steps: 1, navigated_to: target.pathname + target.search };
    }

    // 3. Run them in order. The time limit is for the whole call and starts after the person said yes.
    const reports = reportsChanges(tool);                          // #3: it tells what the steps changed on the page
    const atStart = reports ? pageLines() : [];
    const lastActing = prepared.findLast((p) => !skip(p) && acts(p));
    const filled = () => prepared.filter((p) => !skip(p) && fills(p)).flatMap(matches);
    let atLast;                                                    // the page just before the last step that acts
    const lookBefore = (p) => {
      if (!reports || p !== lastActing) return;
      atLast = { lines: pageLines(), errors: fieldErrors(filled()) };
      leaving.refused = false;
    };
    const leaving = watchLeaving();
    let signal = callSignal(client);                               // a new one after a yes in the middle of the run
    const stopped = () => (signal.aborted ? (wasCancelled(client) ? "cancelled" : "timeout") : null);
    const extracted = [];
    const skipped = [];
    let completed = 0;
    let ranOne = false;                                            // a step that acts has run, so something may be moving
    let drawn = false;                                             // some extract of this call found text
    let firstExtract;
    let gaveUp = false;                                            // an extract waited its full time and found nothing
    let before;                                                    // what the next extract read just before a step that acts
    const nextExtract = (p) => prepared.find((q) => q.index > p.index && q.s.op === "extract");
    const textOf = (q) => {                                        // the texts, or the items when attributes are read
      try { const got = readExtract(pick(document, q.s.selector), q.s.attributes); return ownStringify(got.items ?? got.texts); } catch { return ""; }
    };
    const failed = (p, message) => ({ ok: false, error: message, step: p.index + 1, completed });
    let entered = null;                                            // { plan, p, shown, clicked }: a filled box not left yet (#39)
    const emptied = [];                                            // steps whose box the page emptied after the fill (see fillPlan)
    const noteEmptied = (plan, p) => { if (plan.emptied() && !emptied.includes(p.index + 1)) emptied.push(p.index + 1); };
    const leaveEntered = () => {
      if (!entered) return;
      entered.plan.leave(!entered.clicked);
      noteEmptied(entered.plan, entered.p);
      entered = null;
    };
    const typedEditors = [];                                       // rich-text boxes that got a real focus (#561)
    try {
    for (const p of prepared) {
      const halt = stopped();
      if (halt) return { ok: false, error: halt };
      if (skip(p)) { skipped.push(p.index + 1); continue; }
      try {
        if (p.s.op === "fill" || p.s.op === "select" || p.s.op === "click" || p.s.op === "open") {
          const q = nextExtract(p);
          if (q) before = { q, text: textOf(q) };                  // again before each step: an opened drawer may show the old list
          // the person moves on to this box, or presses something that was there before the typing (#39)
          if (entered && (fills(p) || matches(p).some((el) => entered.shown.has(el)))) leaveEntered();
          const wait = p.s.op === "click" || p.s.op === "open" ? WAIT_FOR_MS : FIELD_WAIT_MS;
          let plan = await untilReady(() => planOf(p, ranOne), wait, stopped);   // looked up again: the page may have redrawn it
          // A risky button (or box, radio, option) whose reason the person has not been shown: one that was not
          // on the page when the call started, or that changed, also after a plain "Allow?" that named no risk
          // (#502). The person is asked now, before it is pressed (the steps before it have run). After the yes
          // it is looked up again (the page may have redrawn it while the question was open) and asked about
          // again if it now shows another reason. The time limit starts again after the yes, as it does after
          // the question before a run: time spent reading the box is not counted.
          while (plan.risk && !named.has(plan.risk)) {
            const answer = await confirmWithUser(input, `${what} at ${p.label}`, client, plan.risk, tool);
            if (answer !== "yes") return notAllowed(answer, { completed });
            named.add(plan.risk);
            if (wasCancelled(client)) return { ok: false, error: "cancelled", completed };
            signal = callSignal(client);
            plan = await untilReady(() => planOf(p, true), wait, stopped);
          }
          if (p.s.op === "click" || p.s.op === "open") {
            lookBefore(p);
            plan.click();
            if (entered) entered.clicked = true;                  // a suggestion was chosen: the box is still entered
          } else {
            const next = nextActing(p);
            const shown = plan.leave && !fills(next) ? shownBefore(p) : new Set();   // before the typing
            lookBefore(p);
            plan.apply(false);
            if (plan.finish) typedEditors.push(plan);
            if (plan.settle) await plan.settle();                   // a rich-text editor may draw the text a moment later (#561)
            if (!plan.verify()) return failed(p, `${p.label} ${plan.why?.() ?? FILL_FAILURE.refused}`);
            if (plan.leave) {                                      // a text box or a list (radios and checkboxes are clicked)
              entered = { plan, p, shown, clicked: false };
              noteEmptied(plan, p);
              if (fills(next)) leaveEntered();
            }
          }
        } else if (p.s.op === "wait_for") {
          if (!(await waitForElement(p.s.selector, WAIT_FOR_MS, stopped, pick))) {
            return failed(p, `${p.label} did not appear within ${WAIT_FOR_MS} ms`);
          }
        } else if (p.s.op === "extract") {
          // A page that draws itself after load: wait for text until some extract of this call has found
          // some (then the page has drawn, and an empty selector after it is just empty) (#330)
          // A filter that loads its list from the site redraws it a moment after the click: wait until the text
          // changes from what it was before the step, at most SETTLE_MS (a step that changes nothing is read then)
          if (before?.q === p) {
            const settleBy = Date.now() + SETTLE_MS;
            while (textOf(p) === before.text && Date.now() < settleBy) {
              const halt = stopped();
              if (halt) throw new StepStop(halt);
              await sleep(100);
            }
          }
          before = undefined;
          const deadline = Date.now() + WAIT_FOR_MS;
          let got = readExtract(pick(document, p.s.selector), p.s.attributes);
          while (!drawn && !gaveUp && !got.found && Date.now() < deadline) {
            const halt = stopped();
            if (halt) throw new StepStop(halt);
            await sleep(100);
            got = readExtract(pick(document, p.s.selector), p.s.attributes);
          }
          const halt = stopped();                                  // text that came during the last sleep must not hide a cancel or a timeout
          if (halt) throw new StepStop(halt);
          if (got.found) drawn = true;
          else if (!drawn) gaveUp = true;                          // one full wait is enough: later empty extracts do not wait again, so the call stays inside its time limit
          firstExtract ??= p;
          const entry = got.items ? { selector: p.s.selector, items: got.items } : { selector: p.s.selector, texts: got.texts };
          extracted.push(got.truncated ? { ...entry, truncated: true } : entry);
        }
        // navigate: this page (checked above), so nothing is left to do
      } catch (error) {
        if (error instanceof StepStop) return { ok: false, error: error.message };
        if (error instanceof FormToolError) return failed(p, error.message);
        throw error;
      }
      completed++;
      if (acts(p)) ranOne = true;
    }
    if (firstExtract && !drawn) {
      return failed(firstExtract, `${firstExtract.label} found nothing to read within ${WAIT_FOR_MS} ms: the page may still be loading, or has nothing there`);
    }
    const result = { ok: true, steps: completed };
    if (reports && lastActing) {
      const news = (waitMs) => waitForChange(atLast, waitMs, signal, leaving, filled);
      // Many pages check a box when it is left. A box that brought something up (a suggestion list) stays entered.
      const early = entered !== null && await news(SETTLE_MS);
      if (!early && !signal.aborted) {                             // after a cancel the page hears nothing more
        leaveEntered();
        await news(fills(lastActing) ? SETTLE_MS : CHANGE_WAIT_MS);
      }
      if (wasCancelled(client)) return { ok: false, error: "cancelled", completed };
      Object.assign(result, pageReport(atStart, filled()));
    }
    if (extracted.length) result.data = extracted;                 // the page's text: `data`, like every site text (#127)
    if (skipped.length) result.skipped_steps = skipped;
    if (emptied.length) result.emptied_by_page = emptied.sort((a, b) => a - b);   // a box left later is noted later
    return result;
    } finally {
      leaving.stop();
      for (const plan of typedEditors) plan.finish();             // the person's own focus and selection come back (#561)
    }
  }

  // Preflight (#213): the same selector, visibility and hidden-field checks as a run, on the page as it
  // is now, and NOTHING is clicked, filled, asked or sent. Returns { ok, checked, total, notes, error?, step? }.
  // Steps after the first click depend on what that click does to the page, so they are not looked at.
  // An open step is not that boundary: it only unfolds a <details> on the same page, so the steps after it are
  // still looked at. What sits in a closed drawer is "hidden for now", which is a note, not a failure.
  function preflightDom(tool, input, manifest) {
    const pick = selectorPicker(tool);
    const steps = tool.action.steps;
    if (!Array.isArray(steps) || steps.length === 0) return { ok: false, error: "a DOM tool needs steps" };
    if (steps.length > MAX_STEPS) return { ok: false, error: `a DOM tool may have at most ${MAX_STEPS} steps` };
    const given = isObject(input) ? input : ownCreate(null);
    const notes = [];
    const labelOf = (s, i) => `step ${i + 1} (${s?.op}${typeof s?.selector === "string" ? " " + s.selector.slice(0, 60) : ""})`;
    // every step's own problem first, as a run finds it, also after the click where the look at the page stops (#735)
    for (let i = 0; i < steps.length; i++) {
      const bad = stepProblem(steps[i], i, labelOf(steps[i], i), given, onlyNavigates(tool.action));
      if (bad) return { ok: false, error: bad, step: i + 1 };
    }
    for (let i = 0; i < steps.length; i++) {
      const s = steps[i];
      const label = labelOf(s, i);
      if (s.op === "navigate") continue;
      const value = takesValue(s) ? fill(s.value, given) : undefined;
      if (takesValue(s) && (value === undefined || value === null)) continue;
      try {
        if (s.op === "wait_for" || s.op === "extract") {
          const selector = pick(document, s.selector);
          const ready = s.op === "extract" ? readExtract(selector, s.attributes).found : queryAll(document, selector).some((el) => el.getClientRects().length > 0);
          if (!ready) notes.push(`${label} shows nothing yet (the page may still be drawing)`);
        } else planStep(label, s, value, manifest, false, pick);     // the same look as a run; nothing is clicked, opened or filled
      } catch (error) {
        if (error instanceof FormToolError && error.later) notes.push(error.message);   // not there yet: a note, and a click is still the boundary
        else if (error instanceof FormToolError) return { ok: false, error: error.message, step: i + 1 };
        else if (error instanceof DOMException && error.name === "SyntaxError") return { ok: false, error: `${label} has a selector that is not valid`, step: i + 1 };
        else throw error;
      }
      if (s.op === "click") return withFallbacksUsed({ ok: true, checked: i + 1, total: steps.length, notes }, pick);
    }
    return withFallbacksUsed({ ok: true, checked: steps.length, total: steps.length, notes }, pick);
  }

  // A form or DOM tool gets its own selector picker for the call, and its result names the fallbacks it used (#497)
  const withFallbacks = (run) => async (tool, input, manifest, client, hold) => {
    const pick = selectorPicker(tool);
    return withFallbacksUsed(await run(tool, input, manifest, client, hold, pick), pick);
  };

  // ---- executors: one function per action type ----
  // Each takes (tool, input, manifest, client, hold) and returns the result object for the agent.
  // `hold(promise)` keeps an exclusive tool busy until work the call leaves running has ended. A tool
  // whose type has no executor here is skipped when the manifest is loaded.
  const EXECUTORS = {
    api_call: runApiCall,
    bridge_call: runBridgeCall,
    declarative_form: withFallbacks(runDeclarativeForm),
    dom_simulation: withFallbacks(runDomSimulation),
  };

