// The page side of read_text. One function expression, run by the recorder as
// `(<this file>)(starts, ends)` in an isolated world of the page (CDP Page.createIsolatedWorld):
// it sees the page's DOM but not the page's scripts, so a page cannot replace it or change the
// built-ins it uses. The explorer model never runs JavaScript.
//
// Finds the deepest visible element whose text holds `starts` (and `ends` after it), builds a
// selector for it that never depends on position or on a number, and proves the loader's extract
// step would read those words, in one of its texts. Answers {css_selector, text} (text: what the
// loader would answer, its texts joined by " | ") or {refused: why}. Never clicks, types or
// changes the page. Keep the extract loop and hiding() the same as in
// loader/webmcp-forge-loader.js.
(function (starts, ends) {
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

  // `tag#id` and `tag.class` with no digit in the name: a number names one item (job-536).
  function stable(node) {
    var tag = node.tagName.toLowerCase();
    var out = [];
    if (node.id && IDENT.test(node.id) && !/\d/.test(node.id)) out.push(tag + '#' + esc(node.id));
    Array.prototype.forEach.call(node.classList, function (c) {
      if (IDENT.test(c) && !/\d/.test(c)) out.push(tag + '.' + esc(c));
    });
    return out;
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

  try {
    starts = tidy(starts);
    ends = tidy(ends);
    if (!starts) return { refused: 'give the words to read (starts_with)' };
    var all = document.body ? document.body.querySelectorAll('*') : [];
    if (all.length > MAX_ELEMENTS) {
      return { refused: 'the page is too big to search (over ' + MAX_ELEMENTS + ' elements)' };
    }
    var el = deepest(starts, ends, all);
    if (!el) {
      return { refused: 'the words were not found in the visible text of the page' +
               (ends ? ' (ends_with must come after starts_with)' : '') + '; give them as the page shows them' };
    }
    var sel = readSelector(el);
    if (!sel) {
      return { refused: 'no stable selector for that text (the element is known only by its position or ' +
               'by a number); mark a larger block around it (starts_with its first words, ends_with its last)' };
    }
    var texts = extractTexts(sel);
    if (!texts.some(function (t) { return holds(t, starts, ends); })) {
      return { refused: holds(textOf(el), starts, ends)
        ? 'the loader reads only the first 2000 characters of a block; mark a smaller block'
        : 'the selector ' + sel + ' does not read those words back; mark a larger block around them' };
    }
    return { css_selector: sel, text: texts.join(' | ') };
  } catch (err) {
    return { refused: 'the page could not be read (' + String(err && err.message || err).slice(0, 80) + ')' };
  }
})
