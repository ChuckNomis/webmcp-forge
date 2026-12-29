  // 11a-page-changes.js: What a DOM tool did to the page (#3): the lines that are new after its steps, and the page's
  // errors, for a tool that fills or clicks and reads nothing itself (runDomSimulation), and for a form that the page's
  // own code took (runDeclarativeForm).
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  const MAX_CHANGES = 40;
  const MAX_CHANGE_TEXT = 300;
  const QUIET_MS = 500;
  // Code, and the boxes a person types or chooses in: what the tool filled in is not news
  const NO_LINES = "script, style, noscript, template, select, textarea, [contenteditable]:not([contenteditable=false])";
  // Not \b after the word: a Hebrew letter is no word character for it
  const LOADING = /^(?:loading|please wait|טוען|אנא המתינו?)(?!\p{L}).{0,20}$/iu;
  const ACTING = new Set(["fill", "select", "click", "open"]);
  const tidy = (text) => visible(String(text ?? "")).replace(/\s+/g, " ").trim();

  const reportsChanges = (tool) => {
    const { type, steps } = tool.action ?? {};
    if (type === "declarative_form") return true;
    return type === "dom_simulation" && Array.isArray(steps) && steps.some((s) => ACTING.has(s?.op)) && !steps.some((s) => s?.op === "extract");
  };

  const openRoot = (el) => (shadowsOwn ? shadowRootOf.call(el) : null);

  // The lines a person sees, in page order: the text of each block, with the bold and the links inside it in one line.
  // [{ text, alert, node }], alert: in an element that announces something (role="alert"), a line of its own
  function pageLines(top = document.body) {
    const looks = new Map();                                       // element -> its display: many texts share a block
    const display = (el) => {
      if (!looks.has(el)) looks.set(el, getComputedStyle(el).display);
      return looks.get(el);
    };
    const upTo = (el, passes) => { while (passes(display(el)) && composedParent(el)) el = composedParent(el); return el; };
    // element -> { x, y, gone }: how far it is scrolled, and if it sits in a hidden part or a closed panel (no height,
    // overflow hidden). Not hiding(): that one asks if a person can press it now, so text above the window is off screen for it.
    const places = new Map();
    const placeOf = (el) => {
      if (places.has(el)) return places.get(el);
      const up = composedParent(el);
      const from = up ? placeOf(up) : { x: 0, y: 0, gone: false };
      const style = getComputedStyle(el);
      const still = !up || style.position === "fixed";
      const box = el !== document.body && !["inline", "contents"].includes(style.display) && style.overflow !== "visible";
      const place = {
        x: still ? 0 : from.x + up.scrollLeft,
        y: still ? 0 : from.y + up.scrollTop,
        gone: from.gone || attr(el, "aria-hidden") === "true" || (box && (el.clientHeight <= 1 || el.clientWidth <= 1)),
      };
      places.set(el, place);
      return place;
    };
    const shown = (parent) => {
      if (matchesOf.call(parent, "details:not([open])")) return false;   // its own text; checkVisibility knows of its elements
      const el = upTo(parent, (d) => d === "contents");
      const { x, y, gone } = placeOf(el);
      const rect = el.getBoundingClientRect();
      return !gone && el.checkVisibility({ opacityProperty: true, visibilityProperty: true })
        && rect.width > 1 && rect.height > 1 && rect.right + x > 0 && rect.bottom + y > 0;
    };
    const lines = [];
    const add = (text, parent) => {
      if (!text.data.trim() || (openRoot(parent) && !text.assignedSlot)) return;
      if (!shown(parent)) return;
      const block = upTo(parent, (d) => d === "inline" || d === "contents");
      const alert = closestComposed(parent, '[role="alert"]') !== null;
      const last = lines.at(-1);
      if (last?.block === block && last.alert === alert) last.text += text.data;
      else lines.push({ block, text: text.data, alert, node: text });
    };
    const walk = (root) => {
      const nodes = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, (node) =>
        (node instanceof Element && matchesOf.call(node, NO_LINES) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT));
      for (let node = nodes.nextNode(); node; node = nodes.nextNode()) {
        if (node instanceof Text) add(node, parentOf.call(node) ?? hostOf.call(root));
        else if (openRoot(node)) walk(openRoot(node));
      }
    };
    walk(top);
    return lines.map(({ text, alert, node }) => ({ text: tidy(text), alert, node })).filter((line) => line.text);
  }

  const newLines = (before) => {
    const known = new Set(before.map((line) => line.text));
    const nodes = new Set(before.map((line) => line.node));
    return pageLines().filter((line) => !known.has(line.text) || (line.alert && !nodes.has(line.node)));   // the same error, said again
  };

  // What the page says is wrong with the fields the tool filled. `validity` only: checkValidity() fires an event.
  function fieldErrors(fields) {
    return fields.flatMap((el) => {
      if (attr(el, "aria-invalid") === "true") {
        const ids = `${attr(el, "aria-errormessage") ?? ""} ${attr(el, "aria-describedby") ?? ""}`.split(/\s+/).filter(Boolean);
        const said = ids.map((id) => rootOf(el).getElementById?.(id)).filter(Boolean).flatMap((of) => pageLines(of).map((line) => line.text));
        if (said.length) return said;
      }
      return el.willValidate && !el.validity.valid ? [tidy(el.validationMessage)] : [];
    }).filter(Boolean);
  }

  // The result's own part: { data, truncated, note }, or {} when nothing is new
  function pageReport(before, fields, errorNote = "the steps ran, but the page shows an error: see data.page_errors") {
    const lines = newLines(before);
    const errors = new Set([...fieldErrors(fields), ...lines.filter((line) => line.alert).map((line) => line.text)]);
    const changes = new Set(lines.map((line) => line.text).filter((text) => !errors.has(text)));
    const report = {};
    if (errors.size) report.note = errorNote;
    if (errors.size > MAX_CHANGES || changes.size > MAX_CHANGES) report.truncated = true;
    const cut = (texts) => [...texts].slice(0, MAX_CHANGES).map((text) => {
      if (text.length > MAX_CHANGE_TEXT) report.truncated = true;
      return shapeText(text, readableCookies()).slice(0, MAX_CHANGE_TEXT);   // masked first: a secret cut in two is not found later
    });
    if (errors.size || changes.size) {
      report.data = { ...(errors.size ? { page_errors: cut(errors) } : {}), ...(changes.size ? { page_changes: cut(changes) } : {}) };
    }
    return report;
  }

  // Waits until the page shows something new since `before` ({ lines, errors }) and then rests, at most `waitMs`. Never a failure: the
  // steps have run. True when something new shows. `leaving` ends it at once: a new page is loading, and the agent gets no answer after that.
  async function waitForChange(before, waitMs, signal, leaving, fields) {
    // innerText is quick, so the slow look at every line is taken only when the page rests
    const quick = () => [document.body, ...plainAll(document, "*").flatMap((el) => [...(openRoot(el)?.children ?? [])])]
      .map((el) => el.innerText ?? "").join("\n");
    const ready = () => {
      if (queryAll(document, '[aria-busy="true"]').some((el) => !hiding(el, true))) return false;
      if (newLines(before.lines).some((line) => !LOADING.test(line.text))) return true;
      return fieldErrors(fields()).some((error) => leaving.refused || !before.errors.includes(error));
    };
    const deadline = Date.now() + waitMs;
    let last = quick();
    let since = Date.now();
    while (Date.now() < deadline && !signal.aborted && !leaving.now) {
      await Promise.race([sleep(100), leaving.soon]);
      const text = quick();
      if (text !== last) { last = text; since = Date.now(); }
      else if (Date.now() - since >= QUIET_MS) {
        if (ready()) return true;
        since = Date.now();                                        // aria-busy can end with no new text: look again after the next rest
      }
    }
    return !leaving.now && ready();
  }

  // Hears that the page is about to be left. A click can start that before it returns, so it listens before the steps.
  // `refused`: the browser did not send a form because of a field ("invalid"), so nothing more comes.
  function watchLeaving() {
    const leaving = { now: false, refused: false };
    const refuse = () => { leaving.refused = true; };
    let tell;
    leaving.soon = new Promise((resolve) => { tell = () => { leaving.now = true; resolve(); }; });
    window.addEventListener("beforeunload", tell);
    document.addEventListener("invalid", refuse, true);
    leaving.stop = () => {
      window.removeEventListener("beforeunload", tell);
      document.removeEventListener("invalid", refuse, true);
    };
    return leaving;
  }
