  // 10-form.js: The declarative_form executor (runDeclarativeForm): fill a form on the page like a person (typing,
  // rich editors, fallback selectors, >>> into open shadow roots), then submit it a moment after the answer.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- declarative_form: fill a form that is already on the page, then submit it like a person ----

  // The submit happens a moment after the answer, so the answer can reach the agent before the page
  // unloads (Chrome's executeTool gives null when a navigation is triggered)
  const SUBMIT_DELAY_MS = 250;
  const TEXT_FIELD_TYPES = new Set([
    "text", "search", "email", "tel", "url", "number", "date", "time", "datetime-local", "month", "week",
  ]);

  // `later` marks a problem that waiting may fix: the field or the option is not there yet
  class FormToolError extends Error {
    constructor(message, later = false) {
      super(message);
      this.later = later;
    }
  }
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // A form's named fields shadow its own members in the DOM: an input called "action" is form.action,
  // one called "requestSubmit" is form.requestSubmit. So everything is read through the prototypes.
  // Our own copies, taken at the start (#128): a script that replaces them later does not choose what a selector finds.
  const qsaDoc = Document.prototype.querySelectorAll;
  const qsaPart = DocumentFragment.prototype.querySelectorAll;
  const qsaEl = Element.prototype.querySelectorAll;
  const plainAll = (root, selector) =>
    [...(root instanceof Document ? qsaDoc : root instanceof DocumentFragment ? qsaPart : qsaEl).call(root, selector)];
  // #560: a selector can go into open shadow roots. "promo-widget >>> input[name=coupon]" finds the input inside the
  // open shadow root of each <promo-widget> (a web component). ">>>" is never valid CSS, so it is no part of a real
  // selector; inside quotes, brackets or a /* comment */ it is text. A closed root, or no root, finds nothing there.
  // Every part is checked first, also one after a host that is not on the page: an empty or broken part throws, as
  // any selector that is not valid does. When a script before us replaced the shadowRoot getter or a shadow root's
  // querySelectorAll (they no longer print as the browser's), ">>>" finds nothing: a closed root must stay closed.
  const shadowRootOf = getterOf(Element.prototype, "shadowRoot");
  const shadowsOwn = isBrowsers(shadowRootOf, "get shadowRoot") && isBrowsers(qsaPart, "querySelectorAll");
  const NO_PAGE = document.createDocumentFragment();
  function shadowParts(selector) {
    if (!selector.includes(">>>")) return [selector];
    const parts = [];
    let start = 0, quote = "", depth = 0;
    for (let i = 0; i < selector.length; i++) {
      const c = selector[i];
      if (c === "\\") i++;
      else if (quote) { if (c === quote) quote = ""; }
      else if (c === "/" && selector[i + 1] === "*") { const end = selector.indexOf("*/", i + 2); i = end < 0 ? selector.length : end + 1; }
      else if (c === '"' || c === "'") quote = c;
      else if (c === "[") depth++;
      else if (c === "]") depth = Math.max(0, depth - 1);
      else if (depth === 0 && selector.startsWith(">>>", i)) { parts.push(selector.slice(start, i)); start = i + 3; i += 2; }
    }
    return [...parts, selector.slice(start)];
  }
  const queryAll = (root, selector) => {
    const [first, ...inside] = shadowParts(selector);
    for (const part of inside) plainAll(NO_PAGE, part);       // throws for a part that is not valid
    let found = plainAll(root, first);
    for (const part of inside) {
      found = shadowsOwn ? found.flatMap((host) => { const shadow = shadowRootOf.call(host); return shadow ? plainAll(shadow, part) : []; }) : [];
    }
    return found;
  };
  const attr = (el, name) => Element.prototype.getAttribute.call(el, name);

  // #497: a selector of a read tool that finds nothing is tried again with its fallbacks
  // (`action.fallback_selectors`: the scan found each one to find the same element), in order, and the first
  // that finds something is used, with every check the selector itself would get. Never on a tool that needs
  // approval (after a big site change a fallback could reach another element, and a write must not land there),
  // and never when the selector finds one or more elements (two: the page is ambiguous, not changed). An invalid
  // selector is kept, so its error is still reported. `pick.used` names each fallback used, once.
  const MAX_FALLBACKS = 3;
  const keepSelector = (root, selector) => selector;
  function selectorPicker(tool) {
    const given = tool.action?.fallback_selectors;
    const map = isObject(given) && !needsApproval(tool) ? given : null;
    const used = [];
    const count = (root, selector) => { try { return fieldsOf(root, selector).length; } catch { return -1; } };   // a form field as planField finds it (#690)
    const pick = (root, selector) => {
      const list = map && typeof selector === "string" && Object.hasOwn(map, selector) && Array.isArray(map[selector]) ? map[selector] : [];
      if (list.length === 0 || count(root, selector) !== 0) return selector;
      const other = list.slice(0, MAX_FALLBACKS).find((f) => typeof f === "string" && f.length > 0 && f.length <= 1000 && count(root, f) > 0);
      if (other === undefined) return selector;
      if (!used.some((u) => u.selector === selector && u.fallback === other)) used.push({ selector, fallback: other });
      return other;
    };
    pick.used = used;
    return pick;
  }
  const withFallbacksUsed = (result, pick) => (isObject(result) && pick.used.length ? { ...result, fallbacks_used: [...pick.used] } : result);
  const formCall = (form, name) => HTMLFormElement.prototype[name].call(form);

  // A field a person cannot see is never filled. Two kinds: a trap (under aria-hidden, 1 px or smaller,
  // fully off screen to the left or top, or transparent: the usual spam trap, it will not change) and a
  // field that is not shown right now (display: none, visibility: hidden: a page may show it after
  // another choice, so it is waited for). Returns "trap", "later" or null.
  //
  // `settling`: the look happens during a run, after a step that may have set something moving. For a
  // moment a drawer that slides in is off screen and a dialog that fades in is transparent (#463, a
  // city site's filter drawer), so then only aria-hidden is a trap; the rest is waited for, and refused as
  // hidden when the wait ends. The first look, before any step runs, keeps the trap rule, so a spam
  // trap is refused before anything is typed.
  // Every wrapper counts, up through shadow roots to their hosts too (#560): one under aria-hidden is a trap. A transparent
  // wrapper (opacity is not inherited, so the element's own says nothing about it) is waited for: a dialog fades in, and
  // a field that stays in one is refused as hidden when the wait ends. A wrapper with no box (display: contents) draws no
  // opacity, so its own does not count.
  // A styled radio or checkbox is often a transparent or 1 px real input over or under the words a person sees and
  // clicks (a chain-store site's region buttons: an input of opacity 0 next to <label>North</label>), so it is no trap when a
  // label of its own shows text: one of its labels, or a <label> in a parent that holds no other control. Other words
  // around it (a form's heading) are not its label. A spam trap is a text box; one off screen stays a trap.
  function styledChoice(el) {
    if (!(el instanceof HTMLInputElement) || !["radio", "checkbox"].includes(el.type)) return false;
    const parent = el.parentElement;
    const alone = parent && parent.querySelectorAll("input, select, textarea, button").length === 1;
    // a sibling label that names another control (<label for="email">) is not this one's
    const near = alone ? [...parent.querySelectorAll(":scope > label")].filter((n) => !n.control || n.control === el) : [];
    // the label is judged as any element a person must see: its wrappers too (aria-hidden, transparent, off screen)
    return [...(el.labels || []), ...near].some((n) => hiding(n) === null && (n.innerText || "").trim() !== "");
  }
  function hiding(el, settling = false) {
    let faded = false;
    for (let node = composedParent(el); node; node = composedParent(node)) {
      if (attr(node, "aria-hidden") === "true") return "trap";
      const look = getComputedStyle(node);
      faded ||= look.display !== "contents" && Number(look.opacity) === 0;
    }
    if (attr(el, "aria-hidden") === "true") return "trap";
    if (el.getClientRects().length === 0) return "later";
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (rect.right <= 0 || rect.bottom <= 0
        || ((rect.width <= 1 || rect.height <= 1 || Number(style.opacity) === 0) && !styledChoice(el))) {
      return settling ? "later" : "trap";
    }
    return faded || style.visibility === "hidden" ? "later" : null;
  }

  // A fill fires what a person's typing would, in order (#39): into the box (focus, focusin), the value
  // through the native setter (so a framework that watches the value property still notices), input, a key
  // lifted (keyup; not for a list, which is chosen, not typed into) and change (typeInto); later, out of the
  // box (blur, focusout: leaveBox). So a page that checks or copies a field when the person leaves it (the
  // e-mail "is it free?" check, Angular's updateOn: "blur") or that turns its Send button on at keyup sees the
  // value. A form tool leaves each box at once; a DOM tool when the person would (see `leaving` in
  // runDomSimulation): a suggestion list the page opened for the box must stay open for a click on it.
  // The events are dispatched, never caused with el.focus() / el.blur(): real focus events can depend on the
  // window being in front, and this way the page neither scrolls nor takes the person's focus. No keydown:
  // a page's key handler (a phone mask) could act on a key that types nothing.
  // The value is read back right after input, when it has been typed: a value the browser threw away (a date
  // "next tuesday") or a framework put back is "refused", a box the page took off the page meanwhile is "gone"
  // (the value went nowhere), and a page that tidies it later (at keyup, change or blur: 0501234567 to
  // 050-123-4567) is not an error.
  // The events are composed as a real person's are (not change), so a listener outside a shadow root hears them (#560).
  function typeInto(el, value, kept, typed) {
    el.dispatchEvent(new FocusEvent("focus", { composed: true }));
    el.dispatchEvent(new FocusEvent("focusin", { bubbles: true, composed: true }));
    const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value")?.set;
    if (setter) setter.call(el, value);
    else el.value = value;
    el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
    const outcome = !el.isConnected ? "gone" : kept() ? "ok" : "refused";
    if (typed) el.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true, cancelable: true, composed: true, key: "Unidentified" }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return outcome;
  }
  function leaveBox(el) {
    el.dispatchEvent(new FocusEvent("blur", { composed: true }));
    el.dispatchEvent(new FocusEvent("focusout", { bubbles: true, composed: true }));
  }
  const FILL_FAILURE = { refused: "refused the value", gone: "was taken off the page while it was filled" };

  // #561: a rich-text box (a contenteditable element: Quill, ProseMirror, Lexical, a support form's message box) keeps its
  // own copy of the text and notices only typing, so writing its text by script is not enough. It is typed into the way a
  // person types. The box is the editing host that holds the element (a selector may point at a paragraph inside the
  // editor). It gets a real focus (the browser types only where the cursor is; the focus itself does not scroll the page,
  // the typing may bring the cursor into view), everything in it is selected, then `beforeinput` (insertText, cancelable)
  // goes to it: an editor that does its own typing takes it there. If nobody did and the box does not show the text yet,
  // the browser types it (execCommand insertText, which fires `input`; Chromium sends no `beforeinput` of its own for
  // it), and as a last resort the text is set and `input` dispatched. Then a key lifted (keyup); a rich-text box fires
  // no `change`. In a window that is not in front a real focus and blur fire no events, so they are dispatched then too.
  // It is left (a real blur) by the same rules as a text box, and the person's own focus and selection are put back.
  // The text is read back as the box shows the typed characters (no part marked not editable, such as a placeholder or a
  // chip, no zero-width characters, no white space: editors keep line breaks and spaces their own way), for up to
  // EDITOR_WAIT_MS: an editor may draw it a moment later.
  const EDITOR_WAIT_MS = 300;
  const EDITOR_TEXT_PARTS = "p, div, span, li, h1, h2, h3, h4, h5, h6, blockquote, pre";
  const editingHost = (el) => el.closest('[contenteditable]:not([contenteditable="false"])') ?? el;
  const NOT_TYPED = new RegExp("[" + String.fromCharCode(0x200b, 0x200c, 0x200d, 0xfeff) + "]|\\s", "g");
  const plainText = (text) => String(text).replace(NOT_TYPED, "");
  function editorText(host) {
    const copy = host.cloneNode(true);
    for (const part of copy.querySelectorAll('[contenteditable="false"]')) part.remove();
    return plainText(copy.textContent ?? "");
  }
  function typeIntoEditor(host, text, saved) {
    const selection = getSelection();
    saved.active = document.activeElement;
    // the focused element itself, down through open shadow roots (#560), not only the host of the root it is in
    for (let inner; saved.active instanceof Element && (inner = shadowRootOf.call(saved.active)?.activeElement);) saved.active = inner;
    saved.ranges = selection ? Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i)) : [];
    saved.quiet = !document.hasFocus();
    host.focus({ preventScroll: true });
    if (saved.quiet) {
      host.dispatchEvent(new FocusEvent("focus", { composed: true }));
      host.dispatchEvent(new FocusEvent("focusin", { bubbles: true, composed: true }));
    }
    const range = document.createRange();
    range.selectNodeContents(host);
    selection?.removeAllRanges();
    selection?.addRange(range);
    const want = plainText(text);
    const before = host.innerHTML;
    // not taken by the page's editor (cancelled), and not typed by a handler that did not cancel it either (the box changed)
    if (host.dispatchEvent(new InputEvent("beforeinput", { bubbles: true, cancelable: true, composed: true, inputType: "insertText", data: text }))
        && host.innerHTML === before) {
      let typed = false;
      try { typed = document.execCommand("insertText", false, text); } catch { typed = false; }
      if (!typed) {
        host.textContent = text;
        host.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "insertText", data: text }));
      }
    }
    host.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true, cancelable: true, composed: true, key: "Unidentified" }));
    return !host.isConnected ? "gone" : editorText(host) === want ? "ok" : "refused";
  }
  function leaveEditor(host, saved) {
    host.blur();
    if (saved.quiet) {                                    // the window was not in front: no real event came on entry either
      host.dispatchEvent(new FocusEvent("blur", { composed: true }));
      host.dispatchEvent(new FocusEvent("focusout", { bubbles: true, composed: true }));
    }
    // the person's own focus and selection, as they were before the box was entered (no selection: none, not ours)
    try {
      if (saved.active instanceof HTMLElement && saved.active !== document.body && saved.active !== host && saved.active.isConnected) {
        saved.active.focus({ preventScroll: true });
      }
      const selection = getSelection();
      if (selection) {
        selection.removeAllRanges();
        for (const range of saved.ranges ?? []) selection.addRange(range);
      }
    } catch { /* the page moved on: nothing to put back */ }
  }

  // A text box or a list. apply(leave) types the value in and, with `leave` (a form tool), leaves the box at once;
  // leave(look) leaves it later (a DOM tool). verify() is true when the value went in, why() says what went wrong
  // otherwise. emptied() is true when the page emptied the box after the value went in (at change, or when the
  // box was left): its own check said no, or a tag box turned the words into a tag. Not an error: the answer
  // names it (`emptied_by_page`), so the agent knows, and a tag box that works for a person is not blocked.
  // leave(false) does not look: a click ran in between (a suggestion widget clears its box after the choice).
  function fillPlan(el, value, kept, typed, risk, editor = false) {
    let outcome;
    let emptied = false;
    const saved = {};
    let left = false;
    const look = () => {
      if (outcome === "ok" && (editor ? plainText(value) !== "" && editorText(el) === "" : value !== "" && el.value === "")) emptied = true;
    };
    const plan = {
      el, risk,
      apply: (leave = true) => { outcome = editor ? typeIntoEditor(el, value, saved) : typeInto(el, value, kept, typed); look(); if (leave) plan.leave(); },
      leave: (check = true) => { left = true; if (editor) leaveEditor(el, saved); else leaveBox(el); if (check) look(); },
      // a rich-text box got a real focus: at the end of the call it is left, whatever happened, so the person's own focus
      // and selection come back (a text box needs nothing: it never takes the focus)
      finish: editor ? () => { if (!left && saved.ranges !== undefined) { left = true; leaveEditor(el, saved); } } : undefined,
      // a rich-text editor may draw the text a moment later: wait for it before the answer (#561)
      settle: editor ? async () => {
        const want = plainText(value);
        for (let waited = 0; outcome === "refused" && waited < EDITOR_WAIT_MS; waited += 25) {
          await sleep(25);
          outcome = !el.isConnected ? "gone" : editorText(el) === want ? "ok" : "refused";
        }
        look();
      } : undefined,
      verify: () => outcome === "ok",
      why: () => FILL_FAILURE[outcome] ?? FILL_FAILURE.refused,
      emptied: () => emptied,
    };
    return plan;
  }

  // Several matches for one selector: a page often has a hidden twin (a phone menu's copy, a closed
  // dialog's copy, #463). When exactly one of them is shown, it is the one a person would use. When none
  // is shown yet (a drawer still closed), it is waited for like a hidden element. Two or more shown stay
  // an error: the loader never guesses between things a person can see.
  // Matches that are all traps can never be shown, so they are refused at once.
  function oneShown(found, fail, failLater, settling) {
    const looks = found.map((el) => hiding(el, settling));
    const shown = found.filter((el, i) => !looks[i]);
    if (shown.length === 1) return shown[0];
    if (shown.length > 1) return fail(`matches ${found.length} elements`);
    if (looks.every((look) => look === "trap")) return fail(`matches ${found.length} elements, all hidden from people`);
    return failLater(`matches ${found.length} elements and none is shown yet`);
  }

  // #690: the scanner names a field inside a web component from the page ("promo-widget >>> [name=coupon]"), and a form
  // tool keeps that selector. In a form, a selector with ">>>" is first read from the page, and only a field the browser
  // sends with this form counts (its own form, read through the browser's getters, taken at the start). Else it is read
  // inside the form (#560), where a field of another form never counts (a nested component's form). When a script
  // before us replaced one of these getters (it no longer prints as the browser's), only the reading inside the form is
  // left, as before #690. The fallback check (`pick`) counts the same way.
  const formGetters = [HTMLInputElement, HTMLSelectElement, HTMLTextAreaElement]
    .map((kind) => [kind, Object.getOwnPropertyDescriptor(kind.prototype, "form")?.get]);
  const formsOwn = formGetters.every(([, get]) => isBrowsers(get, "get form"));
  const fieldForm = (el) => formGetters.find(([kind]) => el instanceof kind)?.[1].call(el) ?? null;
  const fieldsOf = (root, selector) => {
    const found = queryAll(root, selector);
    if (!formsOwn || !(root instanceof HTMLFormElement) || shadowParts(selector).length < 2) return found;
    const fromPage = queryAll(document, selector).filter((el) => fieldForm(el) === root);
    return fromPage.length ? fromPage : found.filter((el) => { const owner = fieldForm(el); return owner === null || owner === root; });
  };

  // Looks at one field and the value for it WITHOUT changing anything. Returns { apply, verify } or
  // throws a FormToolError. All fields are looked at first, then (after the person said yes) all
  // are filled, so a refused field never leaves a half-filled form behind.
  //
  // It serves a field of a form and a fill or select step of a DOM tool: `root` is where to look,
  // `label` starts every message ("field name", "step 2 (fill #q)"), `where` says where the element is
  // missing ("in the form", "on the page"), and `only` limits the kind ("text" or "choice").
  function planField(root, label, selector, value, where = "in the form", only = undefined, settling = false) {
    const fail = (why) => { throw new FormToolError(`${label} ${why}`); };
    const failLater = (why) => { throw new FormToolError(`${label} ${why}`, true); };
    let found;
    try { found = fieldsOf(root, selector); } catch { return fail("has a selector that is not valid"); }
    if (found.length === 0) failLater(`is not ${where}`);
    if (found.some((el) => userStep(el) === "interaction")) fail(ONLY_PERSON.interaction);   // #418
    // Several matches are fine only for a group of radios or of checkboxes with one name, all of one
    // form: a [name] selector must not reach a box that belongs to another form (form="pay", #240).
    // Anything else is one field, with hidden twins left out (#463).
    const isGroup = found.every((el) => el instanceof HTMLInputElement && el.name === found[0].name
      && el.type === found[0].type && (el.type === "radio" || el.type === "checkbox") && el.form === found[0].form);
    if (found.length > 1 && !isGroup) {
      const chosen = oneShown(found, fail, failLater, settling);
      // a hidden twin with the same name in the same form would be sent too, empty, beside the value
      // (a disabled twin is never sent, so it does not count)
      if (chosen.name && chosen.form && found.some((el) => el !== chosen && el.name === chosen.name && el.form === chosen.form && !el.disabled)) {
        fail(`matches ${found.length} elements, and a hidden one of the same name would be sent too`);
      }
      found = [chosen];
    }
    const first = found[0];
    const isInput = first instanceof HTMLInputElement;
    // #561: a rich-text box, for a DOM tool's fill step only (a form never sends one: the page copies it into a field)
    // (a field inside an editable area keeps its own rules: an input, a list, a text area or a button is never one)
    // (and only the editing host itself or a text element in it: a picture, a link or a frame inside an editor is not a box)
    if (only === "text" && root instanceof Document && first.isContentEditable === true
        && (first === editingHost(first) || first.matches(EDITOR_TEXT_PARTS))) {
      const host = editingHost(first);
      const hidden = hiding(host, settling);
      if (hidden === "trap") fail("is hidden from people");
      if (hidden === "later") failLater("is hidden from people");
      if (typeof value !== "string" && typeof value !== "number") fail("needs a text or a number");
      const wanted = String(value);
      if (wanted.length > MAX_RESULT_CHARS) fail("is too long");
      return fillPlan(host, wanted, undefined, true, undefined, true);
    }
    if (!isInput && !(first instanceof HTMLSelectElement) && !(first instanceof HTMLTextAreaElement)) {
      fail("is not a form field");
    }
    const type = isInput ? first.type : first instanceof HTMLSelectElement ? "select" : "textarea";
    if (isInput && !TEXT_FIELD_TYPES.has(type) && type !== "radio" && type !== "checkbox") fail(`type ${type} is never filled`);
    if (only === "text" && (type === "select" || type === "radio" || type === "checkbox")) fail("needs a text box");
    // a checkbox too (#240): one box takes true or false, a group of boxes a list of values, as in a form
    if (only === "choice" && type !== "select" && type !== "radio" && type !== "checkbox") fail("needs a list, a radio group or a checkbox");
    if (CSRF_KEY.test(first.name ?? "")) fail("looks like a csrf field and is never filled");
    if (/^cc-/i.test(first.autocomplete ?? "")) fail("is a card field and is never filled");

    if (type === "radio" || type === "checkbox") {
      // a styled radio or checkbox is often an invisible real input under its label, so no "hidden" rule here
      if (found.some((el) => el.disabled)) failLater("is disabled");
      // risk: the words on the boxes this call ticks or unticks, and on the radio it chooses, as for a click
      // (the person is asked first, #240, #265, #502). A box's words are mostly in its <label>s.
      const riskOf = (changed) => riskyWord(changed.flatMap((el) => [...labelsOf(el), ...[...(el.labels ?? [])].map((l) => l.innerText ?? l.textContent)]));
      if (type === "radio") {
        const target = found.find((el) => el.value === String(value));
        if (!target) fail(`has no option ${ownStringify(String(value))}`);
        return { apply: () => { if (!target.checked) target.click(); }, verify: () => target.checked,
          risk: riskOf(target.checked ? [] : [target]) };
      }
      if (found.length === 1 && !Array.isArray(value)) {   // a list: a group of one box (a [name] selector)
        if (typeof value !== "boolean") fail("needs true or false");
        return { apply: () => { if (first.checked !== value) first.click(); }, verify: () => first.checked === value,
          risk: riskOf(first.checked !== value ? [first] : []) };
      }
      if (!Array.isArray(value) || value.some((v) => typeof v !== "string")) fail("needs a list of values");
      const unknown = value.find((v) => !found.some((el) => el.value === v));
      if (unknown !== undefined) fail(`has no option ${ownStringify(unknown)}`);
      const wanted = (el) => value.includes(el.value);
      return {
        apply: () => found.forEach((el) => { if (el.checked !== wanted(el)) el.click(); }),
        verify: () => found.every((el) => el.checked === wanted(el)),
        risk: riskOf(found.filter((el) => el.checked !== wanted(el))),
      };
    }

    if (first.disabled) failLater("is disabled");
    if (first.readOnly) fail("is read-only");
    const hidden = hiding(first, settling);
    if (hidden === "trap") fail("is hidden from people");
    if (hidden === "later") failLater("is hidden from people");
    if (typeof value !== "string" && typeof value !== "number") fail("needs a text or a number");

    if (first instanceof HTMLSelectElement) {
      if (first.multiple) fail("is a multiple choice list, which a tool cannot fill");
      const option = [...first.options].find((o) => o.value === String(value));
      if (!option || option.disabled) failLater(`has no option ${ownStringify(String(value))}`);
      // risk: the words of the option this call chooses ("Cancel my subscription", #502); not the list's own
      // label, which asks the question ("What should happen next?"), and not an option already chosen
      return fillPlan(first, option.value, () => first.value === option.value, false,
        first.value === option.value ? undefined : riskyWord([option.text, option.label]));
    }
    const wanted = String(value);
    if (wanted.length > MAX_RESULT_CHARS) fail("is too long");
    const same = (a, b) => a.replace(/\r\n/g, "\n") === b.replace(/\r\n/g, "\n");     // a textarea keeps newlines as LF
    return fillPlan(first, wanted, () => same(first.value, wanted), true, undefined);
  }

  async function runDeclarativeForm(tool, input, manifest, client, hold = () => {}, pick = keepSelector) {
    const { form_selector: selector, fields } = tool.action;
    let forms;
    try { forms = queryAll(document, pick(document, selector)); } catch { return { ok: false, error: "form selector is not valid" }; }
    if (forms.length === 0) return { ok: false, error: "form not found on this page" };
    if (forms.length > 1) return { ok: false, error: `form selector matches ${forms.length} forms` };
    const form = forms[0];
    if (!(form instanceof HTMLFormElement)) return { ok: false, error: "the selector does not match a form" };

    // Where it goes: the loader's rule for requests (the page's own origin, or an allowlisted one).
    // A javascript: address has no origin, so it never passes.
    let target;
    try { target = new URL(attr(form, "action") ?? "", location.href); } catch { return { ok: false, error: "the form has no usable address" }; }
    if (!isAllowed(target, manifest)) {
      return { ok: false, error: `blocked: the form sends to ${target.origin}, which is not allowed for this site` };
    }
    const where = attr(form, "target") || document.querySelector("base[target]")?.getAttribute("target");
    if (where && where !== "_self") return { ok: false, error: "the form opens in another window or frame" };
    // A form tool always sends its form, so one the site marked for the person only is refused before
    // anything is filled or asked (#418). It is looked at again after the filling and before the send:
    // a page may add the mark on the way.
    if (sendMarked(form)) return { ok: false, error: formRefusal(form) };

    // The tool's own order of fields is the order they are filled in (the form's order), not the order
    // the agent happened to list the inputs in: a region must be chosen before its offices can be.
    const mapping = isObject(fields) ? fields : {};
    const given = isObject(input) ? input : ownCreate(null);
    const given_ = (name) => given[name] !== undefined && given[name] !== null;
    const ignored = Object.keys(given).filter((name) => given_(name) && !Object.hasOwn(mapping, name));
    const steps = Object.keys(mapping).filter((name) => Object.hasOwn(given, name) && given_(name));

    // Look at every field first, changing nothing: what can never work is reported now, before the
    // person is asked. A field that is only "not there yet" is left for the filling below. A box whose
    // label has a risk word ("Delete my account") and that this call would tick or untick is noted: it
    // asks first, as in a DOM tool (#240, #265).
    const boxRisks = [];
    for (const name of steps) {
      try {
        const plan = planField(form, `field ${name}`, pick(form, mapping[name]), given[name]);
        if (plan.risk && !boxRisks.includes(plan.risk)) boxRisks.push(plan.risk);
      } catch (error) {
        if (error instanceof FormToolError && error.later) continue;
        if (error instanceof FormToolError) return { ok: false, error: error.message };
        throw error;
      }
    }

    const what = `${tool.name} (${(attr(form, "method") || "get").toUpperCase()} ${target.pathname}${target.search})`;
    // The loader submits with requestSubmit() and no button, but the words a person reads on the form's
    // default button (its first submit button in page order, also one outside it with form="...")
    // say what sending it does, so they count
    const button = queryAll(rootOf(form), "button, input").find((el) => formItSubmits(el) === form);
    // Every reason is shown: a "remove" in the address must not hide a "Delete my account" box, nor one box another
    const reasons = [...new Set([riskyWord([addressWords(target), ...(button ? labelsOf(button) : [])]), ...boxRisks].filter(Boolean))];
    const risk = reasons.join("; and ") || undefined;
    if (needsApproval(tool) || risk) {
      const answer = await confirmWithUser(input, what, client, risk, tool);
      if (answer !== "yes") return notAllowed(answer);
    }
    // The box reasons the person has been shown: a box asks again for any reason not among them. Not the address's or
    // the button's (a "delete" in /photos/delete is not a "Delete my account" box), and never "too much to check"
    const named = new Set(boxRisks.filter((reason) => reason !== TOO_MUCH_TO_CHECK));
    if (wasCancelled(client)) return { ok: false, error: "cancelled" };

    const atStart = pageLines();                        // #3: the answer tells what the form's own check wrote on the page
    // Fill in order. A field that is not there yet (an option or a box the page adds after another choice)
    // is tried again after the others, until FIELD_WAIT_MS passes without any progress.
    const filled = [];
    const emptied = [];                                 // fields the page emptied after they were filled (see fillPlan)
    let pending = steps;
    let deadline = Date.now() + FIELD_WAIT_MS;
    while (pending.length) {
      const stillPending = [];
      let lastError;
      for (const name of pending) {
        if (wasCancelled(client)) return { ok: false, error: "cancelled" };
        // Looked up again: the page may have redrawn it (and a field filled before may have set something moving).
        // null: not there yet, tried in the next pass; {failed}: it can never work.
        const lookUp = (settling) => {
          try {
            return planField(form, `field ${name}`, pick(form, mapping[name]), given[name], "in the form", undefined, settling);
          } catch (error) {
            if (!(error instanceof FormToolError)) throw error;
            if (!error.later) return { failed: error.message };
            stillPending.push(name);
            lastError = error;
            return null;
          }
        };
        let plan = lookUp(filled.length > 0);
        // A risky box whose reason the person has not been shown (one the page added after the call started, or one
        // that changed): the person is asked now, before it is ticked (the fields before it are filled; a "no"
        // sends nothing), also after a plain "Allow?" that named no box. After the yes it is looked up again (the
        // page may have redrawn it while the question was open), asked about again if it now shows another
        // reason, and the wait starts again.
        while (plan && !plan.failed && plan.risk && !named.has(plan.risk)) {
          const answer = await confirmWithUser(input, `${what} at field ${name}`, client, plan.risk, tool);
          if (answer !== "yes") return notAllowed(answer);
          named.add(plan.risk);
          if (wasCancelled(client)) return { ok: false, error: "cancelled" };
          deadline = Date.now() + FIELD_WAIT_MS;
          plan = lookUp(true);
        }
        if (plan === null) continue;
        if (plan.failed) return { ok: false, error: plan.failed };
        plan.apply();                                   // a form tool leaves each box at once (see typeInto)
        if (!plan.verify()) return { ok: false, error: `field ${name} ${plan.why?.() ?? FILL_FAILURE.refused}` };
        if (plan.emptied?.()) emptied.push(name);
        filled.push(name);
      }
      if (stillPending.length === pending.length) {                    // no progress in this pass
        if (Date.now() >= deadline) return { ok: false, error: lastError.message };
        await sleep(100);
      } else {
        deadline = Date.now() + FIELD_WAIT_MS;
      }
      pending = stillPending;
    }
    if (wasCancelled(client)) return { ok: false, error: "cancelled" };

    if (!formCall(form, "checkValidity")) {
      formCall(form, "reportValidity");                       // the person sees the browser's own message
      const invalid = queryAll(form, ":invalid").filter((el) => el.willValidate && el.name)
        .map((el) => ({ name: el.name, message: String(el.validationMessage).slice(0, 120) }));
      return { ok: false, error: "form is not valid", invalid };
    }
    if (sendMarked(form)) return { ok: false, error: formRefusal(form) };

    const result = { ok: true, submitted: true, filled };
    if (ignored.length) result.ignored = ignored;
    if (emptied.length) result.emptied_by_page = emptied;
    const boxes = () => steps.flatMap((name) => { try { return queryAll(form, pick(form, mapping[name])); } catch { return []; } });
    const atLast = { lines: pageLines(), errors: fieldErrors(boxes()) };
    const leaving = watchLeaving();
    try {
      const said = submitToPage(form);
      if (said === "leaves") {
        // the tool stays busy until the form is sent, and while the page load that starts runs
        hold(sleep(SUBMIT_DELAY_MS).then(() => {
          if (!form.isConnected) return undefined;
          // Known limit: the answer (submitted: true) has already gone to the agent; only the console says so
          if (sendMarked(form)) { console.warn(LOG, `${tool.name}: not sent: ${formRefusal(form)}`); return undefined; }
          return holdWhileLeaving(() => {
            try { formCall(form, "submit"); } catch (err) { console.warn(LOG, `${tool.name}: could not submit the form:`, err); }
          });
        }));
      } else if (said === "left") {
        hold(sleep(FETCH_TIMEOUT_MS));
      } else {
        await waitForChange(atLast, CHANGE_WAIT_MS, callSignal(client), leaving, boxes);
        if (wasCancelled(client)) return { ok: false, error: "cancelled after the form was submitted", filled };
        Object.assign(result, pageReport(atStart, boxes(), "the form was submitted, but the page shows an error, so it may not be sent: see data.page_errors"));
      }
      return result;
    } catch (err) {
      console.warn(LOG, `${tool.name}: could not submit the form:`, err);
      return { ok: false, error: "the form could not be submitted" };
    } finally {
      leaving.stop();
    }
  }

  // Submits the form the way a person does, so the page's own code hears it once, and says what follows:
  // "handled": the page's code took it (preventDefault), so the page stays and can show an error or a thank-you.
  // "leaves": the browser would now open the form's address. It is stopped here, and the caller sends the form a moment
  // later with submit(), which tells the page nothing a second time. "left": the page's code kept the event from
  // getting here, so the browser is already on its way.
  function submitToPage(form) {
    const root = rootOf(form);
    const top = root instanceof ShadowRoot ? root : window;        // a submit does not come out of a shadow root
    let event = null;
    let answer = null;
    const first = (e) => { if (e.target === form || e.composedPath()[0] === form) event = e; };
    // The page's code can open an address and let the form go too: the browser then lets the form win. Stopped here and
    // sent later, the form would lose, so it is left alone ("left").
    let moving = false;
    const onNavigate = () => { moving = true; };
    const last = (e) => {
      if (e !== event || moving) return;
      answer = e.defaultPrevented ? "handled" : "leaves";
      if (answer === "handled") return;
      e.preventDefault();
      // a listener the page added during this very submit comes after this one: its preventDefault still counts
      Object.defineProperty(e, "preventDefault", { configurable: true, value: () => { answer = "handled"; } });
    };
    window.navigation?.addEventListener?.("navigate", onNavigate);
    top.addEventListener("submit", first, true);
    top.addEventListener("submit", last);
    try { formCall(form, "requestSubmit"); } finally {
      window.navigation?.removeEventListener?.("navigate", onNavigate);
      top.removeEventListener("submit", first, true);
      top.removeEventListener("submit", last);
    }
    return answer ?? (event && !event.defaultPrevented ? "left" : "handled");
  }

