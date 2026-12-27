// Injected into every page by the recorder (context.add_init_script). It watches what a person
// (or the agent) does and reports it to Python through two page bindings:
//   __webmcp_forge_step({kind, css_selector, label, value, doc})  kind: click | fill | select | check;
//                                                      doc: this document's random id
//   __webmcp_forge_card_field({selector})                    a card-like field got focus
//   __webmcp_forge_typed_secret({value})                     the real text of a password or card
//                                                      field (blank in its step), sent on EVERY
//                                                      input event (no debounce), so the recorder
//                                                      knows it before the page can send it
// No service workers: a worker sends its own background traffic (golden NOISE-04) and is never
// something a visitor does. register() fails as if the browser refused it.
(function () {
  try {
    var sw = navigator.serviceWorker;
    if (!sw) return;
    var refuse = function () {
      return Promise.reject(new DOMException('service workers are off while exploring',
                                             'SecurityError'));
    };
    Object.defineProperty(Object.getPrototypeOf(sw), 'register',
                          { value: refuse, configurable: true, writable: true });
  } catch (e) { /* never break the page */ }
})();

(function () {
  if (window.__webmcpForgeStepScript) return;
  window.__webmcpForgeStepScript = true;

  // Same words as RAW_CARD in scanner/src/webmcp_forge_scanner/extract.py (a test keeps them in sync).
  var RAW_CARD = /(?<![a-z])(?:card|credit|debit)|\bcc[-_ ]|cvv|cvc|csc|iban|expir|\bexp\b|\bpan\b/i;
  window.__webmcpForgeIsCard = function (text) { return RAW_CARD.test(text || ''); };

  var DEBOUNCE_MS = 300;
  var timers = new WeakMap();
  var lastSent = new WeakMap();
  var lastSecret = new WeakMap();
  // #161: a value a page script sets while a press or click is handled (a "+" button raising a
  // quantity) is not a fill: on demostore it became an empty fill that cleared the quantity when
  // the tool ran. Only an untrusted event in the same task as a pointerdown, mousedown or click
  // counts as the page's own: DevTools MCP sets a date, a time or a long text by script too
  // (Puppeteer's fill), in a task of its own, and that is a fill.
  var inClick = false;
  var setByPage = new WeakSet();
  // The element each step used -> every selector a step gave it, so __webmcpForgeRecheck can test them
  // again. At most MAX_USED elements (the oldest go first).
  var used = new Map();
  var MAX_USED = 200;
  // One id per document: the recorder only takes a re-check answer from the document of the step.
  var DOC = Math.random().toString(36).slice(2) + Date.now().toString(36);

  function sendSecret(el) {
    var v = el.value;
    if (!v || lastSecret.get(el) === v) return;
    lastSecret.set(el, v);
    var fn = window.__webmcp_forge_typed_secret;
    if (typeof fn === 'function') { try { fn({ value: String(v) }); } catch (e) {} }
  }

  function esc(s) { return (window.CSS && CSS.escape) ? CSS.escape(s) : String(s); }
  var BS = String.fromCharCode(92);
  function q(s) { return String(s).split(BS).join(BS + BS).split('"').join(BS + '"'); }

  function isUnique(sel, el) {
    try {
      var all = document.querySelectorAll(sel);
      return all.length === 1 && all[0] === el;
    } catch (e) { return false; }
  }

  // #536: a path with a position starts at the nearest parent (below <body>) with a stable id or
  // class (div.sort-menu > div:nth-of-type(2) > button); a path of bare tags only when no parent has one.
  function nthPath(el) {
    var parts = [];
    var node = el;
    var bare = null;
    while (node && node.nodeType === 1 && node !== document.documentElement) {
      var tag = node.tagName.toLowerCase();
      var same = 0, index = 0;
      var sib = node.parentElement ? node.parentElement.children : [];
      for (var i = 0; i < sib.length; i++) {
        if (sib[i].tagName === node.tagName) { same++; if (sib[i] === node) index = same; }
      }
      parts.unshift(same > 1 ? tag + ':nth-of-type(' + index + ')' : tag);
      var cand = parts.join(' > ');
      if (!bare && isUnique(cand, el)) {
        if (cand.indexOf(':nth-of-type') < 0) return cand;   // no position in it: as good as an anchor
        bare = cand;
      }
      var parent = node.parentElement;
      if (parent && parent !== document.body && parent !== document.documentElement) {
        var anchors = anchorsOf(parent);
        for (var j = 0; j < anchors.length; j++) {
          if (isUnique(anchors[j] + ' > ' + cand, el)) return anchors[j] + ' > ' + cand;
        }
      }
      node = parent;
    }
    return bare || parts.join(' > ');
  }

  function anchorsOf(node) {
    var tag = node.tagName.toLowerCase();
    var out = node.id && !GENERATED_ID.test(node.id) ? [tag + '#' + esc(node.id)] : [];
    return out.concat(stableClasses(node).map(function (c) { return tag + '.' + c; }));
  }

  // A data-* attribute is not used in a selector when it may hold a secret or typed text: its
  // name says token/csrf/session/auth/secret/key/nonce, its value equals what is typed in the
  // element, or the value looks random (16+ characters mixing letters and digits, or base64).
  var SECRET_ATTR = /token|csrf|xsrf|session|auth|secret|key|nonce|sig/i;
  function looksSecret(v) {
    if (v.length < 16) return false;
    if (/^[A-Za-z0-9+\/]{16,}={1,2}$/.test(v)) return true;
    var parts = v.split(/[-_.]/);
    return /^[A-Za-z0-9_\-.+\/=]+$/.test(v) && parts.some(function (p) {
      return p.length >= 8 && /[0-9]/.test(p) && /[A-Za-z]/.test(p);
    });
  }
  function dataUsable(el, a) {
    if (!a.value || SECRET_ATTR.test(a.name)) return false;
    var cur = (typeof el.value === 'string') ? el.value : '';
    if (cur && a.value.trim() === cur.trim()) return false;
    return !looksSecret(a.value);
  }

  // #364: a library counts these up as it draws (mat-expansion-panel-header-0, react-select-2-input,
  // React's :r1:), so on the next load they can name another element. A state class (is-active,
  // mat-expanded) moves to whatever element is in that state.
  var GENERATED_ID = /^(mat|cdk|ng|mui|radix|headlessui|react-select)-(.*-)?\d+(-|$)|:r[0-9a-z]*:/i;
  var STATE_CLASS = /^(is-.+|active|selected|current)$|-(active|selected|expanded|focused)$/;
  // #536: Angular puts these on an element as it draws, and the numbers change between loads
  // (Lakeside's button.ng-tns-c1234567890-3).
  var GENERATED_CLASS = /^ng-tns-c\d+-\d+$|^ng-star-inserted$/;
  function stableClasses(el) {
    return Array.prototype.filter.call(el.classList, function (n) {
      return /^[A-Za-z_][\w-]*$/.test(n) && !STATE_CLASS.test(n) && !GENERATED_CLASS.test(n);
    });
  }

  // #536: a link's own path, read as the browser reads it: http or https only (java<tab>script: is
  // javascript:), no user:password@, no query or fragment (they can carry a session or a search),
  // and no part that looks random. The recorder checks it again with the scanner's redact_url.
  function hrefUsable(href) {
    if (/[?#]/.test(href)) return false;
    var u;
    try { u = new URL(href, document.baseURI); } catch (e) { return false; }
    if ((u.protocol !== 'http:' && u.protocol !== 'https:') || u.username || u.password) return false;
    return !u.pathname.split('/').some(function (p) {
      try { return looksSecret(decodeURIComponent(p)); } catch (e) { return true; }
    });
  }

  // Stable attributes first, class names only when nothing else is unique, then :nth-of-type.
  // `plain` (#536) leaves out data-*, aria-label and href, which hold page text: the recorder uses
  // that selector when the first one holds typed text, a login secret or an unsafe href.
  function selectorFor(el, plain) {
    var tag = el.tagName.toLowerCase();
    var cands = [];
    if (el.id && !GENERATED_ID.test(el.id)) cands.push(tag + '#' + esc(el.id));
    var name = el.getAttribute('name');
    if (name) {
      cands.push(tag + '[name="' + q(name) + '"]');
      var type0 = el.getAttribute('type');
      if (type0) cands.push(tag + '[type="' + q(type0) + '"][name="' + q(name) + '"]');
    }
    for (var i = 0; i < el.attributes.length && !plain; i++) {
      var a = el.attributes[i];
      if (a.name.indexOf('data-') === 0 && dataUsable(el, a)) cands.push(tag + '[' + a.name + '="' + q(a.value) + '"]');
    }
    // #536: the aria-label (the same checks as a data-* value), and a link's own path (hrefUsable).
    var aria = plain ? null : el.getAttribute('aria-label');
    if (aria && dataUsable(el, { name: 'aria-label', value: aria })) cands.push(tag + '[aria-label="' + q(aria) + '"]');
    var href = tag === 'a' && !plain ? el.getAttribute('href') : null;
    if (href && hrefUsable(href)) cands.push(tag + '[href="' + q(href) + '"]');
    var type = el.getAttribute('type');
    var ph = el.getAttribute('placeholder');
    if (ph) {
      cands.push(tag + '[placeholder="' + q(ph) + '"]');
      if (type) cands.push(tag + '[type="' + q(type) + '"][placeholder="' + q(ph) + '"]');
    }
    if (type) cands.push(tag + '[type="' + q(type) + '"]');
    for (var c = 0; c < cands.length; c++) if (isUnique(cands[c], el)) return cands[c];
    var classes = stableClasses(el);
    for (var k = 0; k < classes.length; k++) {
      var cs = tag + '.' + classes[k];
      var inForm = el.closest('form') ? 'form ' + cs : null;
      if (inForm && isUnique(inForm, el)) return inForm;
      if (isUnique(cs, el)) return cs;
    }
    return nthPath(el);
  }

  function clean(s) { return (s || '').replace(/\s+/g, ' ').trim().slice(0, 80); }

  function labelFor(el) {
    var t = el.getAttribute('aria-label');
    if (t) return clean(t);
    if (el.id) {
      var l = document.querySelector('label[for="' + q(el.id) + '"]');
      if (l) return clean(l.textContent);
    }
    var tag = el.tagName.toLowerCase();
    if (tag === 'button' || el.getAttribute('role') === 'button' || tag === 'a' || tag === 'summary') {
      t = clean(el.textContent);
      if (t) return t;
    }
    if (tag === 'input' && /^(submit|button|reset)$/i.test(el.type)) return clean(el.value);
    var wrap = el.closest('label');
    if (wrap) {
      var copy = wrap.cloneNode(true);
      Array.prototype.forEach.call(copy.querySelectorAll('select,input,textarea,option'), function (n) { n.remove(); });
      t = clean(copy.textContent);
      if (t) return t;
    }
    return clean(el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '');
  }

  // #3: a click on one of several options (two ticket bundles, a list of dates): the elements beside it with the same
  // tag, each with its own text. {selector: the group, labels, selectors: one per option}, or null. The loader finds
  // an option by its text; the drafter checks what each of them does.
  function choicesOf(el, sel) {
    var group = sel.replace(/:nth-of-type\(\d+\)$/, '');
    if (group === sel || !el.parentElement) return null;
    var seen = {}, labels = [], selectors = [];
    var same = Array.prototype.filter.call(el.parentElement.children, function (n) { return n.tagName === el.tagName; });
    var isGroup = function (s) {   // finds these elements and no other one on the page
      var found = document.querySelectorAll(s);
      return found.length === same.length && same.every(function (n, i) { return n === found[i]; });
    };
    if (!isGroup(group)) group = selectorFor(el.parentElement, true) + ' > ' + el.tagName.toLowerCase();
    if (!isGroup(group)) return null;
    var all = same.filter(function (n) { return n.getClientRects().length > 0; });
    if (all.length < 2 || all.length > 50) return null;
    for (var i = 0; i < all.length; i++) {
      var text = (all[i].textContent || '').replace(/\s+/g, ' ').trim(), key = text.replace(/\s+/g, '').toLowerCase();
      if (!key || text.length > 80 || seen['=' + key]) return null;   // two with one text can not be told apart
      seen['=' + key] = true;
      labels.push(text);
      selectors.push(selectorFor(all[i], true));
    }
    return { selector: group, labels: labels, selectors: selectors };
  }

  function isCardField(el) {
    var ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (ac.split(/\s+/).some(function (t) { return t.indexOf('cc-') === 0; })) return true;
    var texts = [el.getAttribute('name'), el.id, el.getAttribute('placeholder'),
                 el.getAttribute('aria-label'), labelFor(el)];
    return texts.some(function (t) { return RAW_CARD.test(t || ''); });
  }

  function send(kind, el, value) {
    var fn = window.__webmcp_forge_step;
    if (typeof fn !== 'function') return;
    var blank = (el.type === 'password') || isCardField(el);
    var label = labelFor(el);
    // A label that shows what was typed (an aria-label copied from the value) is typed text.
    var typed = isTextLike(el) ? clean(el.value) : '';
    if (typed && label === typed) label = '';
    if (blank && kind === 'fill') sendSecret(el);   // a value set without an input event
    var sel = selectorFor(el);
    var plainSel = selectorFor(el, true);
    var sels = used.get(el) || [];
    used.delete(el);
    if (sels.indexOf(sel) < 0) sels.push(sel);
    if (sels.indexOf(plainSel) < 0) sels.push(plainSel);   // the recorder may keep this one instead
    used.set(el, sels);
    if (used.size > MAX_USED) used.delete(used.keys().next().value);
    try {
      fn({ kind: kind, css_selector: sel, label: label, value: blank ? '' : String(value), doc: DOC,
           tag: el.tagName, css_plain: plainSel, choices: kind === 'click' ? choicesOf(el, sel) : null });
    } catch (e) {}
  }

  // #161: content that arrives after a step (lazy recommendation cards) can make its selector
  // match more than one element; the loader then refuses the tool. The recorder calls this when a
  // flow ends: each step element still on this page whose selector no longer finds only it gets a
  // new one. Returns {doc, changed: [{old, new}]} and remembers the new selector.
  window.__webmcpForgeRecheck = function () {
    var out = [];
    used.forEach(function (sels, el) {
      if (!el.isConnected) { used.delete(el); return; }
      var fresh = null;
      var added = [];
      for (var i = 0; i < sels.length; i++) {
        if (isUnique(sels[i], el)) continue;
        // #536: also a new plain one, first choice second: the recorder takes the first it may keep
        fresh = fresh || [selectorFor(el), selectorFor(el, true)].filter(function (f, k, all) { return all.indexOf(f) === k; });
        var old = sels[i];
        fresh.forEach(function (f) {
          if (f !== old && isUnique(f, el)) { out.push({ old: old, new: f }); added.push(f); }
        });
      }
      sels = sels.filter(function (s) { return isUnique(s, el); }).concat(added);
      used.set(el, sels.filter(function (s, k) { return sels.indexOf(s) === k; }));
    });
    return { doc: DOC, changed: out };
  };

  // #487: the recorder opens a step's page once more on a new load and asks, for each recorded
  // {selector, label, tag}: 'stable' (it finds one element of its tag with that label), 'unstable' (it
  // does not, but exactly one element of its tag has that label: an id new on each load), {own: value}
  // (so, but the selector's id or attribute has another word in that element: the email box of the
  // other choice, maybe; the recorder asks on a second new load whether the value is fixed) or
  // 'not checked' (no such element: it appears only after an earlier step, or the page changed).
  var HOOK = /^[\w-]+(?:#((?:\\[0-9a-f]{1,6} ?|\\.|[^\s\\.:>\[])+)|(?:\[type="[^"]*"\])?\[([\w-]+)="((?:\\.|[^"\\])*)"\])$/;
  function otherHook(sel, el) {
    var m = HOOK.exec(sel);
    if (!m) return '';
    var v = el.getAttribute(m[2] || 'id') || '';
    var mask = function (s) { return s.replace(/\d+/g, '0'); };   // menu-1 and menu-2 are one counter's ids
    return mask(m[2] ? q(v) : esc(v)) === mask(m[2] ? m[3] : m[1]) ? '' : v;
  }
  window.__webmcpForgeProbe = function (items) {
    return (items || []).map(function (it) {
      var sel = String(it.selector || ''), label = String(it.label || ''), tag = String(it.tag || '').toUpperCase();
      if (!tag) return 'not checked';
      var found;
      try { found = document.querySelectorAll(sel); } catch (e) { return 'not checked'; }
      if (found.length === 1 && found[0].tagName === tag && (!label || labelFor(found[0]) === label)) return 'stable';
      if (!label) return 'not checked';
      var same = Array.prototype.filter.call(document.getElementsByTagName(tag), function (el) {
        return labelFor(el) === label;
      });
      if (same.length !== 1) return 'not checked';
      var own = otherHook(sel, same[0]);
      return own ? { own: own } : 'unstable';
    });
  };

  function isTextLike(el) {
    var tag = el.tagName;
    if (tag === 'TEXTAREA') return true;
    if (tag !== 'INPUT') return false;
    return !/^(checkbox|radio|submit|button|reset|file|image|range|color)$/i.test(el.type);
  }

  function flushFill(el) {
    var t = timers.get(el);
    if (t) { clearTimeout(t); timers.delete(el); }
    if (setByPage.has(el)) return;   // the page set it while a click was handled (#161)
    var v = el.value;
    if (lastSent.get(el) === v) return;
    lastSent.set(el, v);
    send('fill', el, v);
  }

  document.addEventListener('input', function (e) {
    var el = e.target;
    if (!(el instanceof Element) || !isTextLike(el)) return;
    // This listener runs in the capture phase, before the page's own input handlers: the
    // recorder hears the secret before the page can put it in a request.
    if (el.type === 'password' || isCardField(el)) sendSecret(el);
    if (inClick && !e.isTrusted) { pageSet(el); return; }
    setByPage.delete(el);
    var t = timers.get(el);
    if (t) clearTimeout(t);
    timers.set(el, setTimeout(function () { flushFill(el); }, DEBOUNCE_MS));
  }, true);

  document.addEventListener('change', function (e) {
    var el = e.target;
    if (!(el instanceof Element)) return;
    if (el.tagName === 'SELECT') send('select', el, el.value);
    else if (el.tagName === 'INPUT' && /^checkbox$/i.test(el.type)) send('check', el, el.checked ? 'true' : 'false');
    // a click on a radio only selects it (never clears it), so it is a plain click (#264)
    else if (el.tagName === 'INPUT' && /^radio$/i.test(el.type)) send('click', el, '');
    else if (isTextLike(el)) {
      if (el.type === 'password' || isCardField(el)) sendSecret(el);   // a value set without an input event
      if (inClick && !e.isTrusted) { pageSet(el); return; }
      flushFill(el);
    }
  }, true);

  // The page set the value while a press or click was handled. Typing still waiting for its
  // debounce is sent first, so it is not lost.
  function pageSet(el) {
    if (timers.has(el) && !setByPage.has(el)) flushFill(el);
    setByPage.add(el);
  }

  // A press or click is being handled from this capture listener on the window until the end of
  // its task: also a nested el.click(), and a page's own listener on the window.
  ['pointerdown', 'mousedown', 'click'].forEach(function (type) {
    window.addEventListener(type, function () {
      inClick = true;
      setTimeout(function () { inClick = false; }, 0);
    }, true);
  });

  document.addEventListener('click', function (e) {
    var raw = e.target;
    if (!(raw instanceof Element)) return;
    var el = raw.closest('button, a, summary, [role="button"], input[type="submit"], input[type="button"], input[type="reset"]');
    if (!el) return;
    send('click', el, '');
  }, true);

  document.addEventListener('focusin', function (e) {
    var el = e.target;
    if (!(el instanceof Element) || !/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) return;
    if (!isCardField(el)) return;
    var fn = window.__webmcp_forge_card_field;
    if (typeof fn === 'function') { try { fn({ selector: selectorFor(el) }); } catch (err) {} }
  }, true);
})();
