"""The WebMCP tools a site registers itself (#320). Example: Shopify registers 12 tools (search_catalog,
get_cart, add_to_cart, ...) on every Liquid store page, and a tool of ours with the same name clashes.
A stub `document.modelContext` (and `navigator.modelContext`) records each tool the page registers;
it never runs one. The real loader is not used."""
from __future__ import annotations

import json
import re

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

MAX_TOOLS = 100
MAX_DESCRIPTION = 500
MAX_SCHEMA_CHARS = 8000

# Only when the browser has no modelContext of its own, on neither `document` nor `navigator` (a WebMCP
# browser keeps its real one: then the reader says null, and nothing is recorded). The stub saves the
# built-ins it uses before any page script runs, copies a tool by its own data properties only (a
# getter or `toJSON` would run page code), freezes what it keeps, and reads a page array by index.
# It never calls `execute`. The page still runs in the same window: what it registers is its claim.
SITE_TOOLS_JS = r"""
(() => {
  const MAX_TOOLS = __MAX_TOOLS__, MAX_DESC = __MAX_DESC__, MAX_CHARS = __MAX_CHARS__, MAX_DEPTH = 8;
  const O = Object, gopd = O.getOwnPropertyDescriptor, keysOf = O.keys, freeze = O.freeze;
  const define = O.defineProperty, isArray = Array.isArray;
  const cut = Function.prototype.call.bind(String.prototype.substring), stringify = JSON.stringify;
  const own = (o, k) => {
    const d = gopd(o, k);
    return d && "value" in d ? d.value : undefined;  // never a getter
  };
  const list = [], names = O.create(null);
  const copy = (v, depth, budget) => {
    if (v === null || typeof v === "number" || typeof v === "boolean") return --budget.n < 0 ? null : v;
    if (typeof v === "string") return (budget.n -= v.length + 1) < 0 ? null : v;
    if (typeof v !== "object" || depth > MAX_DEPTH || --budget.n < 0) return null;
    if (isArray(v)) {
      const out = [], n = own(v, "length");
      for (let i = 0; i < (typeof n === "number" ? n : 0) && i < 50; i++) out[i] = copy(own(v, "" + i), depth + 1, budget);
      return freeze(out);
    }
    const out = O.create(null);
    const ks = keysOf(v);
    for (let i = 0; i < ks.length && i < 100; i++) {
      const k = ks[i], x = own(v, k);
      if ((budget.n -= k.length) < 0) break;
      if (typeof x !== "function" && x !== undefined) out[k] = copy(x, depth + 1, budget);
    }
    return freeze(out);
  };
  const keep = (t) => {
    try {
      if (!t || typeof t !== "object") return;
      const name = own(t, "name");
      if (typeof name !== "string" || name.length > 128 || names[name] || list.length >= MAX_TOOLS) return;
      const desc = own(t, "description"), schema = own(t, "inputSchema");
      const budget = {n: MAX_CHARS};
      const text = typeof desc === "string" && desc.length <= MAX_CHARS ? desc : "";
      names[name] = true;
      list[list.length] = freeze({name, description: text.length > MAX_DESC ? cut(text, 0, MAX_DESC) : text,
        input_schema: schema && typeof schema === "object" ? copy(schema, 0, budget) : null});
    } catch (e) {}
  };
  const ctx = {
    registerTool(t) { keep(t); return {unregister() {}}; },  // `execute` is never called
    unregisterTool() {},
    provideContext(c) {
      try {
        const ts = own(c, "tools"), n = ts && isArray(ts) ? own(ts, "length") : 0;
        for (let i = 0; i < (typeof n === "number" ? n : 0) && i < MAX_TOOLS; i++) keep(own(ts, "" + i));
      } catch (e) {}
    },
    clearContext() {},
  };
  const native = "modelContext" in document || "modelContext" in navigator;
  let stub = false;
  if (!native) {
    for (const o of [document, navigator]) {
      try { define(o, "modelContext", {value: ctx, writable: true, configurable: true}); stub = true; } catch (e) {}
    }
  }
  // One JSON string of the frozen records (saved stringify: no page hook runs; a string crosses to
  // Python even when the page replaced the built-ins Playwright's own reader uses). null: none recorded.
  const read = () => (stub ? stringify(list) : null);
  try { define(window, "__webmcpForgeSiteTools", {value: read}); } catch (e) {}
})();
""".replace("__MAX_TOOLS__", str(MAX_TOOLS)).replace("__MAX_DESC__", str(MAX_DESCRIPTION)).replace(
    "__MAX_CHARS__", str(MAX_SCHEMA_CHARS))

_NAME = re.compile(r"[\w.-]{1,128}")


def clean_site_tools(raw: object) -> list[dict]:
    """What the page handed over, made safe to write: a name like a tool name, a description cut to
    MAX_DESCRIPTION characters, and an input schema only when it is a small JSON object."""
    out = []
    for t in (raw if isinstance(raw, list) else [])[:MAX_TOOLS]:
        if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not _NAME.fullmatch(t["name"]):
            continue
        schema = t.get("input_schema")
        try:
            if not isinstance(schema, dict) or len(json.dumps(schema)) > MAX_SCHEMA_CHARS:
                schema = None
        except (TypeError, ValueError):  # not JSON (a cycle)
            schema = None
        desc = t.get("description")
        out.append({"name": t["name"], "description": desc[:MAX_DESCRIPTION] if isinstance(desc, str) else "",
                    "input_schema": schema})
    return out


def read_site_tools(page: Page) -> list[dict] | None:
    """The tools the page in `page` registered so far, or None when they could not be recorded (the
    browser has a modelContext of its own, or the page cannot be read)."""
    try:
        raw = page.evaluate("typeof window.__webmcpForgeSiteTools === 'function' ? window.__webmcpForgeSiteTools() : null")
        return clean_site_tools(json.loads(raw)) if isinstance(raw, str) else None
    except (PlaywrightError, ValueError):
        return None
