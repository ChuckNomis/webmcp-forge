"""Dry runs (`_DryRuns`): submit or click with every write refused, then put the page and its
stores back.
"""

from __future__ import annotations

import json
from urllib.parse import urljoin

from playwright.sync_api import Error as PlaywrightError
from webmcp_forge_schema.sites import same_site

from .extract import live_fields
from .payloads import redact_url
from .crawl_shared import (_ACTION_TIMEOUT_MS, _HAS_PASSWORD_JS, _IS_PLAIN_BUTTON_JS, _LIVE_JS, _RAW_CARD,
                           _ScanStopped, _first_line, _not_for_a_dry_run, auth_press_ok)
from .guard import _SET_DRY_FLAG_JS, _strip_fragment


# Turns the native-form interception of the in-page blocker on in one frame ("on"), or only takes
# what it kept ("take"); returns the form requests it kept since the last call (see
# _DETACHED_BLOCKER_JS). There is no "off": the clicked document keeps it on until it is replaced.
_FORMS_SWITCH_JS = """([token, cmd]) => {
  try { return typeof window.__webmcpForgeForms === "function" ? window.__webmcpForgeForms(token, cmd) : []; } catch (e) { return []; }
}"""
# Web Storage of the origin, without the scanner's own keys. A dry run takes it before the click and
# puts it back after, so an order the page queued in storage is not sent by the reloaded page later.
_STORAGE_SNAPSHOT_JS = """() => {
  const take = (s) => { const o = {}; for (let i = 0; i < s.length; i++) { const k = s.key(i); if (!k.startsWith("__webmcp_forge_")) o[k] = s.getItem(k); } return o; };
  return { origin: location.origin, local: take(localStorage), session: take(sessionStorage) };
}"""
# Puts a snapshot back; true when the storage now equals it (false: another origin, or no access).
_STORAGE_RESTORE_JS = """(snap) => {
  if (location.origin !== snap.origin) return false;
  const put = (s, want) => {
    for (const k of Object.keys({ ...s })) if (!k.startsWith("__webmcp_forge_") && !(k in want)) s.removeItem(k);
    for (const [k, v] of Object.entries(want)) if (s.getItem(k) !== v) s.setItem(k, v);
  };
  put(localStorage, snap.local); put(sessionStorage, snap.session);
  return true;
}"""
# A fingerprint of the origin's IndexedDB and Cache Storage: for each database its version and, per
# object store, the record count and a hash of every record (key and value, a Blob by its bytes); for
# each cache a hash of every entry (request, status, headers, body). "unreadable" when the browser
# refuses, a step takes too long, a value cannot be read (a cycle), or there is too much to read
# (more than 5000 records in a store or entries in a cache, or 5 MB of Blobs or bodies);
# the caller treats "unreadable" as changed (fail closed). null when the page has no such store
# (Cache Storage needs a secure origin). Only names from the browser's own lists are opened.
_STORES_FINGERPRINT_FN = r"""async function __webmcpForgeStores() {
  const RECORDS = 5000, BYTES = 5 * 1024 * 1024, WAIT = 4000;
  const late = (p) => Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error("timeout")), WAIT))]);
  const done = (r) => new Promise((ok, no) => { r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error); });
  const mix = (h, s) => { for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0; return h; };
  const mixBytes = (h, buf) => { const b = new Uint8Array(buf); for (let i = 0; i < b.length; i++) h = (h * 31 + b[i]) | 0; return h; };
  let bytes = 0;
  const blobs = [];  // Blobs are hashed by their bytes after the cursor (reading them is async)
  // Throws on a value it cannot read (a cycle): the store is then "unreadable".
  const enc = (v) => JSON.stringify(v, function (k, x) {
    const raw = this[k];
    if (raw instanceof Date) return "Date:" + raw.getTime();
    if (x instanceof ArrayBuffer) x = new Uint8Array(x);
    if (ArrayBuffer.isView(x)) return "Bytes:" + Array.from(new Uint8Array(x.buffer, x.byteOffset, x.byteLength)).join(",");
    if (typeof Blob !== "undefined" && x instanceof Blob) { blobs.push(x); return "Blob:" + x.size + ":" + x.type; }
    if (x instanceof Map) return ["Map", Array.from(x.entries())];
    if (x instanceof Set) return ["Set", Array.from(x.values())];
    if (typeof x === "bigint") return "BigInt:" + x.toString();
    return x;
  });
  const hashBlobs = async (h) => {
    for (const b of blobs.splice(0)) {
      bytes += b.size;
      if (bytes > BYTES) throw new Error("too big");
      h = mixBytes(h, await late(b.arrayBuffer()));
    }
    return h;
  };
  const out = { idb: null, caches: null };
  try {
    if (typeof indexedDB !== "undefined") {
      const list = {};
      for (const info of await late(indexedDB.databases())) {
        if (!info.name) continue;
        const db = await late(new Promise((ok, no) => {
          const r = indexedDB.open(info.name);
          r.onsuccess = () => ok(r.result);
          r.onerror = () => no(r.error);
          r.onblocked = () => no(new Error("blocked"));
          r.onupgradeneeded = () => r.transaction.abort();  // it was deleted meanwhile: never create it
        }));
        try {
          const stores = {};
          for (const name of Array.from(db.objectStoreNames)) {
            const store = () => db.transaction(name, "readonly").objectStore(name);
            const count = await late(done(store().count()));
            if (count > RECORDS) throw new Error("too many records");
            let hash = await late(new Promise((ok, no) => {
              let h = 0;
              const c = store().openCursor();
              c.onsuccess = () => {
                const cur = c.result;
                if (!cur) { ok(h); return; }
                try { h = mix(h, enc(cur.key) + "=" + enc(cur.value) + ";"); } catch (e) { no(e); return; }
                cur.continue();
              };
              c.onerror = () => no(c.error);
            }));
            hash = await hashBlobs(hash);
            stores[name] = count + ":" + hash;
          }
          list[info.name] = { version: db.version, stores: stores };
        } finally { db.close(); }
      }
      out.idb = list;
    }
  } catch (e) { out.idb = "unreadable"; }
  try {
    if (typeof caches !== "undefined") {
      const list = {};
      for (const name of await late(caches.keys())) {
        const cache = await late(caches.open(name));
        const keys = await late(cache.keys());
        if (keys.length > RECORDS) throw new Error("too many entries");
        const entries = [];
        for (const req of keys) {
          const res = await late(cache.match(req));
          let h = 0;
          if (res) {
            h = mix(h, res.status + " " + JSON.stringify(Array.from(res.headers.entries())));
            const body = await late(res.arrayBuffer());
            bytes += body.byteLength;
            if (bytes > BYTES) throw new Error("too big");
            h = mixBytes(h, body);
          }
          entries.push(req.method + " " + req.url + " " + h);
        }
        list[name] = entries.sort();
      }
      out.caches = list;
    }
  } catch (e) { out.caches = "unreadable"; }
  return out;
}"""
_STORES_SNAPSHOT_JS = "async () => { " + _STORES_FINGERPRINT_FN + " return await __webmcpForgeStores(); }"
# Run in the script-free same-origin page after a dry run: delete the databases and caches that were
# not there before the click (an "outbox" the click made), then return the fingerprint again. A store
# that existed and changed is not put back; the caller compares and fails closed.
_STORES_PUT_BACK_JS = "async (before) => { " + _STORES_FINGERPRINT_FN + r"""
  const late = (p) => Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error("timeout")), 4000))]);
  const now = await __webmcpForgeStores();
  if (now.idb && typeof now.idb === "object" && before.idb && typeof before.idb === "object") {
    for (const name of Object.keys(now.idb)) {
      if (name in before.idb) continue;
      try {
        await late(new Promise((ok, no) => {
          const r = indexedDB.deleteDatabase(name);
          r.onsuccess = () => ok(); r.onerror = () => no(r.error); r.onblocked = () => no(new Error("blocked"));
        }));
      } catch (e) {}
    }
  }
  if (now.caches && typeof now.caches === "object" && before.caches && typeof before.caches === "object") {
    for (const name of Object.keys(now.caches)) {
      if (!(name in before.caches)) { try { await late(caches.delete(name)); } catch (e) {} }
    }
  }
  return await __webmcpForgeStores();
}"""
# A full copy of the origin's IndexedDB, taken in the live page just before a dry-run click and kept
# in Python memory only (it is the site's data: never written to the site-map or a log). For each
# database: name, version, and per store its keyPath, autoIncrement, indexes and every record as
# [key, value]. Values that JSON cannot carry are tagged: {"$date": ms}, {"$blob": base64, "type"},
# {"$bytes": base64, "kind": "Uint8Array"|"ArrayBuffer"|...}, {"$map": [[k, v]...]}, {"$set": [...]},
# {"$undef": 1}, {"$num": "NaN"|"Infinity"|"-Infinity"|"-0"}, {"$bigint": "12"}; a plain object
# with a key that starts with "$" is wrapped as {"$obj": {...}} so it is never read as a tag.
# {ok: false, why} (and no records) on anything it cannot copy exactly: a value it cannot tag
# (CryptoKey, File, RegExp, a sparse array, a cycle, one object used twice in a record...), more than 5000 records in a store, more
# than 5 MB in all, a step longer than 4 s, or a browser error. `why` is a fixed word, never data.
_IDB_COPY_JS = r"""async () => {
  const RECORDS = 5000, BYTES = 5 * 1024 * 1024, WAIT = 4000;
  const late = (p) => Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error("timeout")), WAIT))]);
  const done = (r) => new Promise((ok, no) => { r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error); });
  class Refused extends Error {}
  const refuse = (why) => { throw new Refused(why); };
  const KINDS = ["Int8Array", "Uint8Array", "Uint8ClampedArray", "Int16Array", "Uint16Array", "Int32Array",
                 "Uint32Array", "Float32Array", "Float64Array", "BigInt64Array", "BigUint64Array", "DataView"];
  let bytes = 0;
  const count = (n) => { bytes += n; if (bytes > BYTES) refuse("too big"); };
  const b64 = (view) => {
    const u = new Uint8Array(view.buffer, view.byteOffset, view.byteLength);
    let s = "";
    for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
    return btoa(s);
  };
  const blobs = [];  // [tag, Blob]: read after the cursor (reading is async)
  // Every object met in the record being copied. An object met twice (a cycle, or the same object
  // used as a value and as a Map key) would come back as two separate objects: refused.
  const seen = new Set();
  const tag = (x) => {
    if (x === null || typeof x === "string" || typeof x === "boolean") return x;
    if (x === undefined) return { $undef: 1 };
    if (typeof x === "number") {
      if (Number.isNaN(x)) return { $num: "NaN" };
      if (x === Infinity) return { $num: "Infinity" };
      if (x === -Infinity) return { $num: "-Infinity" };
      if (Object.is(x, -0)) return { $num: "-0" };
      return x;
    }
    if (typeof x === "bigint") return { $bigint: x.toString() };
    if (typeof x !== "object") refuse("cannot tag");
    if (seen.has(x)) refuse("cannot tag");  // used twice in this record (or a cycle)
    seen.add(x);
    {
      const proto = Object.getPrototypeOf(x);
      if (proto === Date.prototype) {
        const t = x.getTime();
        if (Number.isNaN(t)) refuse("cannot tag");
        return { $date: t };
      }
      if (typeof Blob !== "undefined" && proto === Blob.prototype) {
        count(x.size);
        const t = { $blob: null, type: x.type };
        blobs.push([t, x]);
        return t;
      }
      if (proto === ArrayBuffer.prototype) { count(x.byteLength); return { $bytes: b64(new Uint8Array(x)), kind: "ArrayBuffer" }; }
      for (const k of KINDS) {
        if (typeof globalThis[k] === "function" && proto === globalThis[k].prototype) {
          // A view of part of a larger buffer would come back as a buffer of its own size only.
          if (x.byteOffset !== 0 || x.byteLength !== x.buffer.byteLength) refuse("cannot tag");
          count(x.byteLength);
          return { $bytes: b64(x), kind: k };
        }
      }
      if (proto === Map.prototype) return { $map: Array.from(x.entries(), ([k, v]) => [tag(k), tag(v)]) };
      if (proto === Set.prototype) return { $set: Array.from(x.values(), (v) => tag(v)) };
      if (proto === Array.prototype && Array.isArray(x)) {
        if (Object.keys(x).length !== x.length) refuse("cannot tag");  // holes or extra properties
        return x.map((v) => tag(v));
      }
      if (proto === Object.prototype) {
        const o = {};
        let dollar = false;
        for (const k of Object.keys(x)) { if (k.startsWith("$")) dollar = true; o[k] = tag(x[k]); }
        return dollar ? { $obj: o } : o;
      }
      refuse("cannot tag");  // CryptoKey, File, RegExp, a wrapper object, ...
    }
  };
  const path = (p) => (Array.isArray(p) ? Array.from(p) : p);
  const dbs = [];
  try {
    if (typeof indexedDB === "undefined") return { ok: true, dbs: [] };
    for (const info of await late(indexedDB.databases())) {
      if (!info.name) continue;
      const db = await late(new Promise((ok, no) => {
        const r = indexedDB.open(info.name);
        r.onsuccess = () => ok(r.result);
        r.onerror = () => no(r.error);
        r.onblocked = () => no(new Error("blocked"));
        r.onupgradeneeded = () => r.transaction.abort();  // it was deleted meanwhile: never create it
      }));
      try {
        const out = { name: info.name, version: db.version, stores: [] };
        for (const name of Array.from(db.objectStoreNames)) {
          const shape = db.transaction(name, "readonly").objectStore(name);
          const s = { name: name, keyPath: path(shape.keyPath), autoIncrement: shape.autoIncrement, indexes: [], records: [] };
          for (const n of Array.from(shape.indexNames)) {
            const i = shape.index(n);
            s.indexes.push({ name: n, keyPath: path(i.keyPath), unique: i.unique, multiEntry: i.multiEntry });
          }
          const store = () => db.transaction(name, "readonly").objectStore(name);
          if (await late(done(store().count())) > RECORDS) refuse("too many records");
          await late(new Promise((ok, no) => {
            const c = store().openCursor();
            c.onsuccess = () => {
              const cur = c.result;
              if (!cur) { ok(); return; }
              try {
                if (s.records.length >= RECORDS) refuse("too many records");
                seen.clear();  // one record at a time: two records never share an object
                const rec = [tag(cur.key), tag(cur.value)];
                count(JSON.stringify(rec).length);
                s.records.push(rec);
              } catch (e) { no(e); return; }
              cur.continue();
            };
            c.onerror = () => no(c.error);
          }));
          out.stores.push(s);
        }
        dbs.push(out);
      } finally { db.close(); }
    }
    for (const [t, blob] of blobs.splice(0)) {
      const buf = await late(blob.arrayBuffer());
      t.$blob = b64(new Uint8Array(buf));
    }
    return { ok: true, dbs: dbs };
  } catch (e) {
    return { ok: false, why: e instanceof Refused ? e.message : "error", dbs: [] };
  }
}"""
# Rebuilds databases from _IDB_COPY_JS records, in the script-free same-origin page: deletes each
# one, opens it again at the same version, makes its stores and indexes in onupgradeneeded, then
# puts every record with its key (a store with a keyPath takes the key from the value). True when
# every step worked. An auto-increment store's next key then follows the highest key it holds.
_IDB_REBUILD_JS = r"""async (dbs) => {
  const WAIT = 4000;
  const late = (p) => Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error("timeout")), WAIT))]);
  const bytes = (s) => { const t = atob(s); const u = new Uint8Array(t.length); for (let i = 0; i < t.length; i++) u[i] = t.charCodeAt(i); return u; };
  const KINDS = ["ArrayBuffer", "Int8Array", "Uint8Array", "Uint8ClampedArray", "Int16Array", "Uint16Array", "Int32Array",
                 "Uint32Array", "Float32Array", "Float64Array", "BigInt64Array", "BigUint64Array", "DataView"];
  const untag = (x) => {
    if (x === null || typeof x !== "object") return x;
    if (Array.isArray(x)) return x.map(untag);
    const keys = Object.keys(x);
    const own = (o) => { const r = {}; for (const k of Object.keys(o)) r[k] = untag(o[k]); return r; };
    if (keys.length && keys[0].startsWith("$")) {
      const t = keys[0];
      if (t === "$obj") return own(x.$obj);
      if (t === "$date") return new Date(x.$date);
      if (t === "$blob") return new Blob([bytes(x.$blob)], { type: x.type });
      if (t === "$bytes") {
        if (!KINDS.includes(x.kind)) throw new Error("kind");
        const u = bytes(x.$bytes);
        return x.kind === "ArrayBuffer" ? u.buffer : new globalThis[x.kind](u.buffer);
      }
      if (t === "$map") return new Map(x.$map.map(([k, v]) => [untag(k), untag(v)]));
      if (t === "$set") return new Set(x.$set.map(untag));
      if (t === "$undef") return undefined;
      if (t === "$num") return Number(x.$num);
      if (t === "$bigint") return BigInt(x.$bigint);
      throw new Error("tag");
    }
    return own(x);
  };
  try {
    for (const db of dbs) {
      await late(new Promise((ok, no) => {
        const r = indexedDB.deleteDatabase(db.name);
        r.onsuccess = () => ok(); r.onerror = () => no(r.error); r.onblocked = () => no(new Error("blocked"));
      }));
      const conn = await late(new Promise((ok, no) => {
        const r = indexedDB.open(db.name, db.version);
        let made = false;
        r.onupgradeneeded = () => {
          made = true;
          for (const s of db.stores) {
            const os = r.result.createObjectStore(s.name, { keyPath: s.keyPath, autoIncrement: s.autoIncrement });
            for (const i of s.indexes) os.createIndex(i.name, i.keyPath, { unique: i.unique, multiEntry: i.multiEntry });
          }
        };
        r.onsuccess = () => { if (made) ok(r.result); else { r.result.close(); no(new Error("not new")); } };
        r.onerror = () => no(r.error);
        r.onblocked = () => no(new Error("blocked"));
      }));
      try {
        if (db.stores.length) {
          await late(new Promise((ok, no) => {
            const tx = conn.transaction(db.stores.map((s) => s.name), "readwrite");
            tx.oncomplete = () => ok();
            tx.onerror = () => no(tx.error);
            tx.onabort = () => no(tx.error || new Error("aborted"));
            try {
              for (const s of db.stores) {
                const os = tx.objectStore(s.name);
                for (const [k, v] of s.records) {
                  if (s.keyPath === null) os.put(untag(v), untag(k)); else os.put(untag(v));
                }
              }
            } catch (e) {
              try { tx.abort(); } catch (e2) {}  // nothing half-written is committed
              no(e);
            }
          }));
        }
      } finally { conn.close(); }
    }
    return true;
  } catch (e) { return false; }
}"""
_STORAGE_SAME_JS ="""(snap) => {
  if (location.origin !== snap.origin) return false;
  const same = (s, want) => {
    const keys = Object.keys({ ...s }).filter((k) => !k.startsWith("__webmcp_forge_"));
    return keys.length === Object.keys(want).length && keys.every((k) => s.getItem(k) === want[k]);
  };
  return same(localStorage, snap.local) && same(sessionStorage, snap.session);
}"""


def _stores_same(before: object, after: object) -> bool:
    """True when two IndexedDB / Cache Storage fingerprints are equal and both were fully read
    ("unreadable" twice is not "the same": the order may be in what could not be read)."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    readable = all(d.get(k) != "unreadable" for d in (before, after) for k in ("idb", "caches"))
    return readable and before == after


def _has_databases(stores: object) -> bool:
    """True when a fingerprint lists at least one IndexedDB database (then it is copied)."""
    return isinstance(stores, dict) and isinstance(stores.get("idb"), dict) and bool(stores["idb"])


# Why a copy failed, as said in `not_explored` (fixed words; never the site's data).
_COPY_WHY = {
    "too big": "the database is too big to copy, over 5 MB",
    "too many records": "a store has more than 5000 records",
    "cannot tag": "it holds a value that cannot be copied",
    "error": "the copy failed",
}


def _why_not_rebuilt(before: object, after: object, copy: object) -> str | None:
    """Why `_idb_to_rebuild` found nothing it could rebuild, in fixed words for `not_explored`."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    if "unreadable" in (before.get("idb"), after.get("idb")):
        return "IndexedDB could not be read fully: over 5000 records in a store, over 5 MB, or too slow"
    if before.get("caches") != after.get("caches") or "unreadable" in (before.get("caches"), after.get("caches")):
        return "Cache Storage changed, and a cache is never put back"
    if before.get("idb") != after.get("idb") and isinstance(copy, dict) and copy.get("ok") is not True:
        return _COPY_WHY.get(copy.get("why"), _COPY_WHY["error"])
    return None


def _idb_to_rebuild(before: object, after: object, copy: object) -> list[dict] | None:
    """The copies (from `_IDB_COPY_JS`, taken before the click) of the databases a dry run changed
    or deleted, when rebuilding them can make the fingerprint `after` equal `before` again. None when
    there is nothing to rebuild, or when a rebuild cannot help (fail closed): a fingerprint is missing
    or unreadable, Cache Storage differs, a database the click made is still there, or the copy
    failed or lacks a changed database. A database whose fingerprint did not change is never listed."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    if "unreadable" in (before.get("caches"), after.get("caches")) or before.get("caches") != after.get("caches"):
        return None
    was, now = before.get("idb"), after.get("idb")
    if not isinstance(was, dict) or not isinstance(now, dict) or set(now) - set(was):
        return None
    changed = [name for name in was if now.get(name) != was[name]]
    if not changed or not isinstance(copy, dict) or copy.get("ok") is not True:
        return None
    by_name = {d.get("name"): d for d in copy.get("dbs") or [] if isinstance(d, dict)}
    if any(name not in by_name for name in changed):
        return None
    return [by_name[name] for name in changed]


def _same_cookies(a: list, b: list) -> bool:
    """The same cookies, in any order."""
    return sorted(json.dumps(c, sort_keys=True) for c in a) == sorted(json.dumps(c, sort_keys=True) for c in b)


class _DryRuns:
    """A part of `_Crawler` (crawl_loop.py): its methods use the crawler's state."""

    def dry_run_form(self, form: dict, risk: str, page_rec: dict, page_url: str, depth: int) -> None:
        """Fill a JS-driven irreversible form (a checkout) and click its submit control while the
        guard refuses every write; keep the request the page tried to make (`not_sent: true`).
        A standard HTML form (`native`, one the browser sends itself) too: the in-page blocker
        catches its submit (see `forms_switch`) and the guard refuses it if that misses. Never for a
        password form (also one whose fill revealed a password field), a login or sign-up form, one
        with a raw card field, or one without a submit button. Just before the click the live fields
        are read again (`live_fields`): a card or password field the fill added stops it. The form stays
        `submitted: false` and in `not_explored` as `irreversible`.

        --dry-auth (#459): an `auth` form (log in, get a code, sign up) too, password fields filled
        with a fake password, while EVERY request is refused (`guard.dry_auth`), GET too; never a
        log-out or a form with a card field. It gets `dry_auth: true` once its submit was clicked."""
        auth = risk == "auth" and self.opts.dry_auth
        if not auth and (not self.opts.dry_run_irreversible or risk != "irreversible"
                         or form.get("kind_hint") == "login"):
            return
        if not form["submit_selector"] or (not auth and any(f["type"] == "password" for f in form["fields"])):
            return
        if _not_for_a_dry_run(form, True) if auth else any(
                f.get("sensitive") or _RAW_CARD.search(f"{f['name'] or ''} {f['label'] or ''} {f['placeholder'] or ''}")
                for f in form["fields"]):
            return
        container = self.page.locator(form["selector"])
        submit = self.page.locator(form["submit_selector"])
        try:
            if container.count() != 1 or submit.count() != 1:
                return
            if not submit.evaluate(_IS_PLAIN_BUTTON_JS):
                return
            if auth and not auth_press_ok(submit.evaluate(_LIVE_JS)):
                return
        except PlaywrightError:
            return
        if not self.dry_run_possible():
            return
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"form:{form['id']}")
        blocks: dict = {}

        def fill_and_click() -> None:
            self.fill_form(form, container, page_rec)
            if not auth and container.evaluate(_HAS_PASSWORD_JS):
                return  # the fill revealed a password field: never clicked (an error skips it too)
            if _not_for_a_dry_run(form, auth):
                return  # trying another choice showed a card or password field (it may be gone again)
            now = live_fields(self.page, container)  # without fill_dependent nothing read it again
            if now is None or _not_for_a_dry_run({**form, "fields": [*form["fields"], *now[0]]}, auth):
                return  # the fill added a card field (or the form is gone): never clicked
            self.mark_dry_click()
            if auth and not auth_press_ok(submit.evaluate(_LIVE_JS)):
                self._dry_click = None  # no click: the form gets no dry_auth mark
                return  # the fill turned the button into Pay or Log out: never clicked
            self.collect_in_page_blocks()
            blocks["start"] = len(self.in_page_blocks)
            submit.click(timeout=_ACTION_TIMEOUT_MS)
            self.settle(late=True)
            self.collect_in_page_blocks()  # the click's keepalive fetches and beacons, not the unload's
            blocks["end"] = len(self.in_page_blocks)

        self._dry_click = None
        self.guard.dry_auth = self.fake_password = auth
        try:
            self.protected(page_url, page_rec, fill_and_click)
        finally:
            self.fake_password = False
            self.guard.dry_auth = auth and self.guard.click_window  # stays on when the page could not be closed
        ids = self.keep_dry_runs(page_rec, self._dry_click)
        if auth and "end" in blocks:  # a keepalive fetch or beacon the in-page blocker refused (no body)
            for method, url in self.in_page_blocks[blocks["start"]:blocks["end"]]:
                if self.same_origin(url) or same_site(url, self.guard.start):
                    rid = self.recorder.record_not_sent(method, url, {}, None, f"form:{form['id']}")
                    if rid is not None:
                        ids.append(rid)
            self.take_requests(page_rec)
        self.note_submit(form, ids, create=False)
        if auth and self._dry_click is not None:
            form["dry_auth"] = True

    def dry_run_possible(self) -> bool:
        """False while a WebSocket is open: a message on it is not a request the guard can refuse
        (Playwright forwards it on its own), so the dry run is skipped, never risked."""
        return not self.guard.open_sockets

    def arm(self, on: bool) -> None:
        """Turn the in-page beacon/keepalive blocker on in every open document (each frame of each page:
        an embedded same-origin checkout frame unloads with its parent). Off only clears the flag a new
        document starts from: an armed document stays armed until it is replaced (#367)."""
        for page in list(self.page.context.pages):
            for frame in list(page.frames):
                try:
                    frame.evaluate(_SET_DRY_FLAG_JS, on)
                except PlaywrightError:
                    pass

    def protected(self, page_url: str, page_rec: dict, step) -> None:
        """Run `step` (a click, or fill and click) with every write refused, then make sure nothing
        the click started can write later. From the click until step 1, every navigation is refused
        too (`guard.click_window`), and a standard form's submit is caught in the page
        (`forms_switch`). All of this runs while writes are still refused:

        1. The document that ran the click is replaced by `about:blank` (its timers and retries die
           with it; its unload beacons are refused in the page, see `arm`).
        2. The Web Storage taken before the click is put back, in an empty same-origin page with no
           scripts (made by the guard, the site is not asked), so neither the clicked page's unload
           handlers nor the next page's start-up code can see an order the click queued there.
        3. The page is loaded again. If its storage still differs, steps 1 to 3 run once more.

        IndexedDB and Cache Storage are checked in step 2: a database or cache the click created is
        deleted; a database that existed and changed is rebuilt from a copy taken just before the
        click (`copy_idb`, `rebuild_idb`), then checked again. A cache that changed, or a database
        that could not be copied, rebuilt or checked, cannot be put back, so writes stay off (below).

        Only if `about:blank` really replaced the clicked document, and IndexedDB and Cache Storage
        are as they were, are writes allowed again; otherwise every write, and every GET with a
        deleting path, stays refused for the rest of the scan, and the in-page blocker stays on
        (`writes_off`, fail closed).

        If about:blank could NOT replace the clicked document, that page is still alive and may
        still navigate (a timer that loads `/results?commit=1`). Then the guard stays armed as during
        the click (`dry_run` and `click_window` stay on, so every write and every navigation is
        refused), writes go off, and the scan stops: `_ScanStopped` ends the crawl, the pages still
        in the queue are reported as `error`, and everything recorded so far is kept."""
        self.guard.dry_run = True
        killed = False
        self.stores_clean = True
        try:
            try:
                snap = self.page.evaluate(_STORAGE_SNAPSHOT_JS)
            except PlaywrightError:
                snap = None
            if snap is not None:
                try:
                    snap["stores"] = self.page.evaluate(_STORES_SNAPSHOT_JS)
                except PlaywrightError:
                    snap["stores"] = None  # unknown before the click: the check after it fails closed
                if _has_databases(snap["stores"]):
                    self.idb_copy = self.copy_idb()  # only here, just before a dry-run click
            cookies = self.cookie_snapshot() if self.guard.dry_auth else None
            try:
                self.arm(True)
                self.forms_switch("on")
                self.guard.click_window = True  # every navigation is refused until the page is replaced
                step()
            except PlaywrightError:
                pass
            self.settle()  # the callers that click wait for late timers themselves, once
            self.forms_switch("take")  # keeps the native form requests the page did not send; stays on
            mark = len(self.guard.dry_runs)
            if snap is None:
                self.stores_clean = False  # nothing to compare with: IndexedDB may hold the order
            killed = self.replace_document(page_url, snap, check_stores=True)
            # A cookie the press set that cannot be put back stops the scan here, before the real page
            # loads again (`killed` False: fail closed, as for a page that could not be closed).
            killed = killed and self.put_cookies_back(cookies, page_rec)
            if killed:
                self.restore(page_url, page_rec["id"])
                if snap is not None and not self.storage_is(snap):
                    killed = self.replace_document(page_url, snap) and self.put_cookies_back(cookies, page_rec)
                    if killed:
                        self.restore(page_url, page_rec["id"])
            del self.guard.dry_runs[mark:]  # the reload's own page-load writes (analytics) are not the click's
        finally:
            if not killed:
                # The clicked document is still there: the guard stays armed (dry_run and
                # click_window stay on), the in-page blocker stays on, and the scan stops below.
                self.guard.writes_off = True
                stuck = True
                self.skip(page_rec["url"], "error",
                          "dry run: the clicked page could not be closed; every write and navigation "
                          "is refused, and the scan stops here")
            else:
                stuck = False
                if self.guard.writes_off:
                    pass  # an earlier clean-up failed: the blocker stays on for the rest of the scan
                elif self.stores_clean:
                    self.arm(False)  # never leave the flag behind
                else:
                    self.guard.writes_off = True  # an order may wait in IndexedDB for the next page load
                    why = f" ({self.idb_why})" if self.idb_why else ""
                    self.skip(page_rec["url"], "error",
                              f"dry run: IndexedDB or Cache Storage changed and could not be put back{why}; "
                              "every write is refused for the rest of the scan")
                self.guard.dry_run = False
                self.guard.click_window = False
            self.idb_copy = None  # the site's data is not kept after the clean-up
            self.idb_why = None
        if stuck:
            self.keep_dry_runs(page_rec)  # what the click tried is still recorded
            raise _ScanStopped

    def cookie_snapshot(self) -> list | None:
        """--dry-auth (#459): the cookies before the press. None when they cannot be read (then
        `put_cookies_back` fails closed)."""
        try:
            return self.page.context.cookies()
        except PlaywrightError:
            return None

    def put_cookies_back(self, cookies: list | None, page_rec: dict) -> bool:
        """--dry-auth (#459): before the real page loads again, put back the cookies of before the
        press, so a cookie it set ("code pending") cannot make the page's start-up send the code. Only
        for --dry-auth (every request was refused, so only page code changed them). False when they
        could not be read or put back: then the caller stops the scan before the page loads again."""
        if not self.guard.dry_auth:
            return True
        try:
            if cookies is None:
                raise PlaywrightError("the cookies could not be read before the press")
            context = self.page.context
            if not _same_cookies(context.cookies(), cookies):
                context.clear_cookies()
                if cookies:
                    context.add_cookies(cookies)
                if not _same_cookies(context.cookies(), cookies):
                    raise PlaywrightError("the cookies differ after they were put back")
            return True
        except PlaywrightError as exc:
            self.skip(page_rec["url"], "error", f"dry auth: the cookies could not be put back ({_first_line(exc)}); "
                                                "the page is not loaded again and the scan stops here")
            return False

    def copy_idb(self) -> dict:
        """Copy every IndexedDB database of the page (`_IDB_COPY_JS`); {"ok": False} on error."""
        try:
            copy = self.page.evaluate(_IDB_COPY_JS)
        except PlaywrightError:
            copy = None
        return copy if isinstance(copy, dict) else {"ok": False, "why": "error", "dbs": []}

    def rebuild_idb(self, dbs: list[dict]) -> dict | None:
        """In the script-free page: rebuild the databases `dbs` (copies from `copy_idb`), copy them
        again and compare with what was rebuilt, then return the fingerprint for the caller's check.
        None (not the same, writes go off) when the rebuild or the comparison fails."""
        try:
            if not self.page.evaluate(_IDB_REBUILD_JS, dbs):
                self.idb_why = "the rebuild failed"
                return None
            fresh = self.copy_idb()
            now = {d.get("name"): d for d in fresh.get("dbs") or [] if isinstance(d, dict)}
            if fresh.get("ok") is not True or any(now.get(d["name"]) != d for d in dbs):
                self.idb_why = "the rebuilt database differs from the copy"
                return None
            return self.page.evaluate(_STORES_SNAPSHOT_JS)
        except PlaywrightError:
            self.idb_why = "the rebuild failed"
            return None

    def forms_switch(self, cmd: str) -> None:
        """Turn the in-page native-form interception on ("on") in every frame of the page, or only
        take what it caught ("take"; it stays on, so a late `form.submit()` of the clicked page is
        still caught until the page is replaced), and keep what it caught as refused dry-run writes
        (`guard.dry_runs`), like the guard's own. A form
        sent to another origin is reported as `off_origin`, never recorded; a non-http(s) action
        (javascript:) is dropped. If the interception misses a form, the browser sends it as a
        navigation and the guard refuses it (the backstop)."""
        for frame in list(self.page.frames):
            try:
                taken = frame.evaluate(_FORMS_SWITCH_JS, [self.guard.forms_token, cmd])
            except PlaywrightError:
                continue
            for rec in taken or []:
                try:
                    method = str(rec["method"]).upper()
                    url = urljoin(str(rec["doc"]), str(rec["url"]))
                    enctype = rec.get("enctype")
                    body = rec.get("body")
                except (TypeError, KeyError, AttributeError):
                    continue
                if not url.startswith(("http:", "https:")):
                    continue
                if not self.same_origin(url) and not (self.guard.dry_auth and same_site(url, self.guard.start)):
                    # (--dry-auth keeps a log-in form sent to a sister host too, #459)
                    self.guard.refused_off_origin += 1  # a refused send all the same (see `refusals`)
                    self.skip(redact_url(url), "off_origin", f"dry run of {self.guard.trigger}: the form sends there")
                    continue
                headers = {"content-type": str(enctype)} if enctype else {}
                self.guard.dry_runs.append(
                    (method, url, headers, body if isinstance(body, str) else None, self.guard.trigger))

    def storage_is(self, snap: dict) -> bool:
        try:
            return bool(self.page.evaluate(_STORAGE_SAME_JS, snap))
        except PlaywrightError:
            return False

    def replace_document(self, page_url: str, snap: dict | None, check_stores: bool = False) -> bool:
        """Replace the current document with about:blank (its timers die with it), then put the
        storage snapshot back in a script-free same-origin page. True when about:blank really
        replaced the document. With `check_stores` (the first clean-up after the click, before the
        page runs again), also delete the IndexedDB databases and caches the click created, rebuild
        the databases it changed from `self.idb_copy` (`_idb_to_rebuild`), and set `self.stores_clean`
        to False when IndexedDB or Cache Storage still differ (or cannot be read)."""
        self.arm(True)  # a document that started after the click (or cleared storage) gets it too
        timeout = max(self.opts.settle_timeout_ms, 10000)
        try:
            self.page.goto("about:blank", wait_until="load", timeout=timeout)
        except PlaywrightError:
            pass
        if self.page.url != "about:blank":
            return False
        self.guard.click_window = False  # the clicked document is gone; the crawler loads pages again
        if snap is not None:
            self.guard.blank_url = _strip_fragment(page_url)
            check = check_stores and "stores" in snap
            if check:
                self.stores_clean = False  # until the check below says otherwise
            try:
                self.page.goto(page_url, wait_until="load", timeout=timeout)
                if self.unload_blocks_at is None:
                    # the script-free page: what the clicked document refused as it unloaded is in the
                    # log now, and the real page's own start-up beacons are not yet (#367)
                    self.collect_in_page_blocks()
                    self.unload_blocks_at = len(self.in_page_blocks)
                self.page.evaluate(_STORAGE_RESTORE_JS, snap)
                if check and snap["stores"] is not None:
                    after = self.page.evaluate(_STORES_PUT_BACK_JS, snap["stores"])
                    if not _stores_same(snap["stores"], after):
                        dbs = _idb_to_rebuild(snap["stores"], after, self.idb_copy)
                        if dbs:
                            after = self.rebuild_idb(dbs)
                        else:
                            self.idb_why = _why_not_rebuilt(snap["stores"], after, self.idb_copy)
                    self.stores_clean = _stores_same(snap["stores"], after)
            except PlaywrightError:
                pass
            finally:
                self.guard.blank_url = None
        return True

    def keep_dry_runs(self, page_rec: dict, submit_from: int | None = None) -> list[str]:
        """Turn the writes the guard refused during a dry run into `not_sent` requests. Returns the
        ids of those refused from index `submit_from` of `guard.dry_runs` on (`mark_dry_click`: what
        the dry run's submit click tried); none without it."""
        ids = []
        for n, (method, url, headers, body, trigger) in enumerate(self.guard.dry_runs):
            self.recorder.set_trigger(trigger)
            rid = self.recorder.record_not_sent(method, url, headers, body, trigger)
            if rid is not None and submit_from is not None and n >= submit_from:
                ids.append(rid)
        self.guard.dry_runs.clear()
        self.take_requests(page_rec)
        return ids

    def mark_dry_click(self) -> None:
        """Right before a dry run clicks a form's submit: let what the fill set off finish, take the
        native submits the page caught so far, and remember where the click's refused requests
        start in `guard.dry_runs` (`self._dry_click`, for `keep_dry_runs`). A write refused while
        Playwright's click still waits for the button counts as the click's (the guard's refusals
        carry no start time)."""
        self.settle()
        self.quiet()
        self.forms_switch("take")
        self._dry_click = len(self.guard.dry_runs)
