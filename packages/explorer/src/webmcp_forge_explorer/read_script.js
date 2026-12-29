// The page side of read_text. One function expression, run by the recorder as
// `(<this file>)(starts, ends)` in an isolated world of the page (CDP Page.createIsolatedWorld):
// it sees the page's DOM but not the page's scripts, so a page cannot replace it or change the
// built-ins it uses. The explorer model never runs JavaScript.
//
// Finds the deepest visible element whose text holds `starts` (and `ends` after it), builds a
// selector for it that never depends on position or on a number, and proves the loader's extract
// step would read those words, in one of its texts. Answers {css_selector, text} (text: what the
// loader would answer, its texts joined by " | ") or {refused: why}; with `alike: N` when the block
// is one of N alike blocks. With `every`, the selector reads all the alike blocks ({..., count}). Never clicks, types or
// changes the page. Keep the extract loop and hiding() the same as in
// loader/webmcp-forge-loader.js.
(function (starts, ends, every) {
  var READ_SKIP = 'script, style, noscript, template, input, textarea, select, option';
  var MAX_EXTRACT = 100;            // the loader's MAX_EXTRACT
  var MAX_EXTRACT_TEXT = 2000;      // the loader's MAX_EXTRACT_TEXT
  var MAX_RESULT_CHARS = 100000;    // the loader's MAX_RESULT_CHARS
  var MAX_ELEMENTS = 20000;         // a bigger page is refused, not searched slowly
  var IDENT = /^[A-Za-z_][\w-]*$/;

  function esc(s) { return (window.CSS && CSS.escape) ? CSS.escape(s) : String(s); }
  function tidy(s) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim(); }

  // Copied from hiding() in the loader: what a person cannot see.
  function hiding(el) {
    if (el.closest('[aria-hidden="true"]')) return 'trap';
    if (el.getClientRects().length === 0) return 'later';
    var rect = el.getBoundingClientRect();
    if (rect.width <= 1 || rect.height <= 1 || rect.right <= 0 || rect.bottom <= 0) return 'trap';
    var style = getComputedStyle(el);
    if (Number(style.opacity) === 0) return 'trap';
    return style.visibility === 'hidden' ? 'later' : null;
  }

  function textOf(el) { return tidy(el.innerText != null ? el.innerText : el.textContent); }

  // An element's text without the text of the form fields, scripts and styles inside it: words found
  // only there (an option of a list, a shown <style>) are not something the page shows to read.
  function ownText(el) {
    var text = textOf(el);
    var skipped = el.querySelectorAll(READ_SKIP);
    for (var i = 0; i < skipped.length; i++) {
      var n = skipped[i];
      var part = tidy(n.innerText ? n.innerText : n.textContent);
      if (part) text = text.replace(part, ' ');
    }
    return tidy(text);
  }

  function holds(text, s, e) {
    var i = text.indexOf(s);
    if (i < 0) return false;
    return !e || text.indexOf(e, i + s.length) >= 0;
  }

  function visibleMatches(sel) {
    var all;
    try { all = document.querySelectorAll(sel); } catch (err) { return []; }
    return Array.prototype.filter.call(all, function (m) { return !hiding(m); });
  }

  // The loader's extract loop: visible matches, tidied, 2000 characters each, at most 100 texts
  // and 100000 characters in all.
  function extractTexts(sel) {
    var texts = [];
    var total = 0;
    var all = visibleMatches(sel);
    for (var i = 0; i < all.length; i++) {
      var text = textOf(all[i]).slice(0, MAX_EXTRACT_TEXT);
      if (texts.length >= MAX_EXTRACT || total + text.length > MAX_RESULT_CHARS) break;
      texts.push(text);
      total += text.length;
    }
    return texts;
  }

  // One pass from the last element to the first: an element with a matching element inside it
  // is not the deepest (and its text is not even read); the first deepest in page order wins.
  function deepest(s, e, all) {
    var hasInner = new Set();
    var best = null;
    for (var i = all.length - 1; i >= 0; i--) {
      var el = all[i];
      var inner = hasInner.has(el);
      var match = !inner && !el.closest(READ_SKIP) && !hiding(el) && holds(ownText(el), s, e);
      if (match) best = el;
      if ((inner || match) && el.parentElement) hasInner.add(el.parentElement);
    }
    return best;
  }

  // `tag#id` and `tag.class` with no digit in the name: a number names one item (job-412, item1).
  // `listClass`: a class every block of a list shares (alikeSelector) may hold one digit of a style name
  // (price_rowA1, photoB3_tile), never a number (two digits together, or a digit after - or _).
  function stable(node, listClass) {
    var tag = node.tagName.toLowerCase();
    var out = [];
    if (node.id && IDENT.test(node.id) && !/\d/.test(node.id)) out.push(tag + '#' + esc(node.id));
    Array.prototype.forEach.call(node.classList, function (c) {
      if (IDENT.test(c) && !(listClass ? /\d\d|[-_]\d/ : /\d/).test(c)) out.push(tag + '.' + esc(c));
    });
    return out;
  }

  // The block that holds the words (`el`) or one of its 4 nearest wrappers is one of 2 or more alike
  // blocks: children of one parent with the same tag and a class they all share (a list's li, tr or
  // article needs none). Answers the innermost such list: a selector whose visible matches are exactly
  // those blocks ({selector, count}), or null. The offers of a sales page, the rows of a price list. Four, not
  // two: a chain-store site's branch card is li > div > a > div.data, so its li is the fourth level up.
  // A block with text a person cannot see inside it (opacity 0, no size, aria-hidden): the loader's innerText
  // would read that text too. Checked only on the levels past the old two wrappers (lvl 3 and 4).
  function hidesText(node) {
    var inside = node.querySelectorAll('*');
    for (var i = 0; i < inside.length && i < 500; i++) {
      var k = inside[i];
      if (hiding(k) === 'trap' && tidy(k.textContent)) return true;
    }
    return false;
  }

  // One list first; then a list the page splits into sections (the models of each category, each in a box of one class).
  function alikeSelector(el) { return alikeIn(el, false) || alikeIn(el, true); }

  // `sections`: the visible matches may be in several parents, when these parents share a class with the block's own one.
  function alikeIn(el, sections) {
    var node = el;
    for (var lvl = 0; node && node.parentElement && node !== document.body && lvl < 5; lvl++, node = node.parentElement) {
      var parent = node.parentElement;
      var tag = node.tagName.toLowerCase();
      var cands = stable(node, true).filter(function (c) { return c.indexOf('.') > 0; });
      if (/^(li|tr|article)$/.test(tag)) cands.push(tag);
      var scopes = [''];
      for (var a = parent, up = 0; a && a !== document.body && up < 4; a = a.parentElement, up++) {
        Array.prototype.push.apply(scopes, stable(a));
      }
      for (var c = 0; c < cands.length; c++) {
        var alike = Array.prototype.filter.call(parent.children, function (k) {
          return k.matches(cands[c]) && !hiding(k);
        });
        if (alike.length < 2 || alike.indexOf(node) < 0) continue;
        if (lvl >= 3 && alike.some(hidesText)) continue;
        for (var s = 0; s < scopes.length; s++) {
          var sel = scopes[s] ? scopes[s] + ' ' + cands[c] : cands[c];
          var vm = visibleMatches(sel);
          if (vm.length === alike.length && vm.every(function (m) { return alike.indexOf(m) >= 0; })) {
            return { selector: sel, count: alike.length };
          }
          if (sections && vm.length > alike.length && alike.every(function (m) { return vm.indexOf(m) >= 0; }) &&
              !(lvl >= 3 && vm.some(hidesText)) && stable(parent, true).some(function (box) {
                return box.indexOf('.') > 0 && vm.every(function (m) { return m.parentElement.matches(box); });
              })) {
            return { selector: sel, count: vm.length };
          }
        }
      }
    }
    return null;
  }

  function readSelector(el) {
    var text = textOf(el);
    // 1. The element, or a wrapper with exactly its text, when every visible match shows that text.
    var nodes = [el];
    var up = el.parentElement;
    while (up && up !== document.body && textOf(up) === text) { nodes.push(up); up = up.parentElement; }
    for (var n = 0; n < nodes.length; n++) {
      var cands = stable(nodes[n]);
      for (var c = 0; c < cands.length; c++) {
        var ms = visibleMatches(cands[c]);
        if (ms.indexOf(nodes[n]) >= 0 && ms.every(function (m) { return textOf(m) === text; })) return cands[c];
      }
    }
    // 2. A stable ancestor (up to 5 levels up) and the tag, when every visible match is inside that
    //    same ancestor: the paragraphs of one description (`div.desc p`), one or several.
    var anc = el.parentElement;
    for (var lvl = 0; anc && anc !== document.body && lvl < 5; lvl++, anc = anc.parentElement) {
      var outer = stable(anc);
      for (var k = 0; k < outer.length; k++) {
        var sel = outer[k] + ' ' + el.tagName.toLowerCase();
        var vm = visibleMatches(sel);
        var block = outer[k];
        if (vm.indexOf(el) >= 0 && vm.every(function (m) { return m.closest(block) === anc; })) return sel;
      }
    }
    return null;
  }

  // Radios of one name outside any <form> (a region filter of a branch list): at most 3 groups of 8 labels.
  // Only a radio a person can reach (its wrapper shown, not under aria-hidden; a styled radio itself is often
  // invisible) and a label a person reads (its <label> or aria-label, never its value). Labels go whole (at most
  // 200 characters): the recorder scrubs typed values and secrets first, then cuts them.
  function looseChoices() {
    var groups = Object.create(null), order = [];
    var radios = document.querySelectorAll('input[type="radio"][name]');
    for (var i = 0; i < radios.length && i < 200; i++) {
      var r = radios[i];
      if (r.form || r.closest('form') || r.closest('[aria-hidden="true"]')) continue;
      if (!r.parentElement || hiding(r.parentElement)) continue;
      var lab = tidy((r.labels && r.labels[0] && r.labels[0].innerText) || r.getAttribute('aria-label'));
      if (!lab || lab.length > 200) continue;
      if (!groups[r.name]) { groups[r.name] = []; order.push(r.name); }
      if (groups[r.name].indexOf(lab) < 0 && groups[r.name].length < 8) groups[r.name].push(lab);
    }
    return order.filter(function (n) { return groups[n].length >= 2; }).slice(0, 3)
      .map(function (n) { return groups[n]; });
  }

  try {
    starts = tidy(starts);
    ends = tidy(ends);
    if (!starts) return { refused: 'give the words to read (starts_with)' };
    var all = document.body ? document.body.querySelectorAll('*') : [];
    if (all.length > MAX_ELEMENTS) {
      return { refused: 'the page is too big to search (over ' + MAX_ELEMENTS + ' elements)' };
    }
    var el = deepest(starts, ends, all);
    // ends_with equal to starts_with, or its last words, with no such range on the page: the agent named one
    // short block twice; the range is tried first, so a card that really ends with those words still wins
    if (!el && ends && starts.length >= ends.length && starts.slice(starts.length - ends.length) === ends) {
      ends = '';
      el = deepest(starts, ends, all);
    }
    if (!el) {
      return { refused: 'the words were not found in the visible text of the page' +
               (ends ? ' (ends_with must come after starts_with)' : '') + '; give them as the page shows them ' +
               '(the name of an image in the snapshot is not text of the page)' };
    }
    var alike = null;
    var whole = false;   // every items of the marked list: the words span them, so the joined texts hold them
    var kids = Array.prototype.filter.call(el.children, function (k) { return !hiding(k); });
    // the children are alike items (one tag; li, tr or article, or a class they all share) and no one of them holds
    // the words: the agent marked the whole list, not one card with a title and a text
    var kidsAlike = kids.length >= 2 && kids.every(function (k) { return k.tagName === kids[0].tagName; }) &&
      (/^(LI|TR|ARTICLE)$/.test(kids[0].tagName) || Array.prototype.some.call(kids[0].classList, function (c) {
        return kids.every(function (k) { return k.classList.contains(c); });
      }));
    var spans = every && kidsAlike && !kids.some(function (k) { return holds(textOf(k), starts, ends); });
    if (spans) {
      // the agent marked the whole list (its first item's first words, its last item's last words): its own items
      // first, so an outer list of such lists is not read instead
      var inner = alikeSelector(kids[0]);
      if (inner && visibleMatches(inner.selector).every(function (m) { return m.parentElement === el; })) {
        alike = inner;
        whole = true;
      }
    }
    if (!alike && !spans) alike = alikeSelector(el);   // a whole list with no selector of its own: refused, not an outer one
    if (every && !alike) {
      return { refused: 'no blocks like this one on the page (every reads a list: mark one whole item of it, ' +
               'its first and last words)' };
    }
    var sel = every ? alike.selector : readSelector(el);
    if (!sel) {
      return { refused: 'no stable selector for that text (the element is known only by its position or ' +
               'by a number); mark a larger block around it (starts_with its first words, ends_with its last)' };
    }
    var texts = extractTexts(sel);
    if (!(whole ? holds(texts.join(' '), starts, ends) : texts.some(function (t) { return holds(t, starts, ends); }))) {
      return { refused: holds(textOf(el), starts, ends)
        ? 'the loader reads only the first 2000 characters of a block; mark a smaller block'
        : 'the selector ' + sel + ' does not read those words back; mark a larger block around them' };
    }
    var answer = { css_selector: sel, text: texts.join(' | ') };
    if (every) answer.count = texts.length;
    else if (alike) answer.alike = alike.count;   // the agent may read them all with every
    var choices = looseChoices();
    if (choices.length) answer.choices = choices;   // a filter on this page: the agent may choose each option
    return answer;
  } catch (err) {
    return { refused: 'the page could not be read (' + String(err && err.message || err).slice(0, 80) + ')' };
  }
})
