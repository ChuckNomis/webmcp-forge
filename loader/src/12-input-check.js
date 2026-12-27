  // 12-input-check.js: The agent's input against the tool's input_schema, before anything is asked or sent (#32),
  // input patterns that cannot freeze the page (#229), and which tools only read (onlyReads, toolAnnotations).
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // ---- input check: the agent's input against the tool's input_schema, before anything is asked or sent ----
  // Only keywords the loader understands are checked; any other keyword is ignored, so a schema it cannot
  // read never refuses a call. A `pattern` from the manifest is run only when its shape cannot freeze the page
  // (riskyPattern, #229). Nothing is changed or defaulted:
  // a string "2" is not turned into 2. Extra keys are not refused (the executors already ignore or report them).
  const MAX_INPUT_PROBLEMS = 10;
  const MAX_CHECK_DEPTH = 8;
  const MAX_CHECK_ITEMS = 1000;
  const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;
  const EMAIL_LIKE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

  const TYPE_WORDS = { string: "a string", integer: "a whole number", number: "a number", boolean: "true or false", array: "a list", object: "an object", null: "null" };

  const hasType = (value, type) =>
    type === "string" ? typeof value === "string"
      : type === "integer" ? Number.isInteger(value)
      : type === "number" ? typeof value === "number" && Number.isFinite(value)
      : type === "boolean" ? typeof value === "boolean"
      : type === "null" ? value === null
      : type === "array" ? Array.isArray(value)
      : type === "object" ? isObject(value)
      : true;                                                    // a type the loader does not know is not refused

  const describeValue = (value) =>
    value === null ? "nothing (null)"
      : Array.isArray(value) ? "a list"
      : isObject(value) ? "an object"
      : typeof value === "string" ? `the text ${ownStringify(value.length > 30 ? `${value.slice(0, 30)}...` : value)}`
      : `the ${typeof value} ${String(value)}`;

  const showValue = (value) =>
    typeof value === "string" ? ownStringify(value.slice(0, 30))
      : value !== null && typeof value === "object" ? ownStringify(value).slice(0, 30)
      : String(value);
  const same = (a, b) => (isObject(a) || Array.isArray(a) || isObject(b) || Array.isArray(b) ? ownStringify(a) === ownStringify(b) : a === b);
  // JSON Schema counts characters, not UTF-16 units; only a text with surrogate pairs needs the slow count
  const codePoints = (text) => (/[\uD800-\uDFFF]/.test(text) ? [...text].length : text.length);

  // #229: a pattern whose shape can freeze the visitor's page is never run. `^(a+)+$` checked against 30 a's and a
  // "!" takes the regex engine about 2^30 steps, and a regex cannot be stopped halfway. The rule is the one of
  // webmcp_forge_schema/patterns.py (webmcp-forge-publish refuses such a manifest), kept the same by
  // loader-tests/fixtures/pattern-cases.json. A group that repeats (+, *, {2,}, {3}) is risky when its top level is
  // a choice, (a|ab)+ ("choice"), or it holds a part whose count can vary, (a+)+ ("nested"), unless the group starts
  // or ends with one required plain character that no such part can match: ([\w-]+\.)+ splits into rounds one way.
  // A part it cannot read (a \p{...} class, a back-reference, a group inside) may match anything; groups nested more
  // than 50 deep are not read at all ("deep"), and a pattern this reader cannot read is never run ("unreadable"). Not caught: slow but not endless shapes (\d+\d+$ on a long text).
  const PATTERN_RISKS = {
    nested: "repeats a part whose count can vary, like (a+)+, so it can freeze the page",
    choice: "repeats a choice, like (a|ab)+, so it can freeze the page",
    deep: "nests groups more than 50 deep, too deep to check",
    unreadable: "uses syntax this check cannot read, so its shape cannot be checked",
  };
  const MODIFIERS = /^\?[ims]*(?:-[ims]+)?:/;
  // Groups nested deeper than this are not read at all: "deep" (a reader that follows thousands of levels runs out of
  // stack, and that must never make a pattern look safe)
  const MAX_GROUP_DEPTH = 50;
  const SHORTHAND = { d: /\d/u, D: /\D/u, w: /\w/u, W: /\W/u, s: /\s/u, S: /\S/u };
  const HEX = /^[0-9a-fA-F]+$/;
  class PatternUnreadable extends Error {}

  // A small reader of a unicode-mode pattern, by code points: just enough to see its groups and counts
  function parsePattern(source) {
    const s = Array.from(source);
    let i = 0;
    let depth = 0;
    const peek = (k = 0) => s[i + k] ?? "";
    const starts = (text) => s.slice(i, i + text.length).join("") === text;
    const skipPast = (ch) => { const end = s.indexOf(ch, i); if (end < 0) throw new PatternUnreadable(); i = end + 1; };
    const escapeChar = () => {
      const c = peek();
      i++;
      if (c === "u" || c === "x") {
        let text;
        if (c === "u" && peek() === "{") {
          const end = s.indexOf("}", i);
          if (end < 0) throw new PatternUnreadable();
          text = s.slice(i + 1, end).join("");
          i = end + 1;
        } else {
          const size = c === "u" ? 4 : 2;
          text = s.slice(i, i + size).join("");
          i += size;
          if (Array.from(text).length !== size) throw new PatternUnreadable();
        }
        if (!HEX.test(text) || parseInt(text, 16) > 0x10ffff) throw new PatternUnreadable();
        return String.fromCodePoint(parseInt(text, 16));
      }
      if (c === "c") {
        i++;
        return i <= s.length ? String.fromCodePoint(s[i - 1].codePointAt(0) % 32) : "";
      }
      return { t: "\t", n: "\n", r: "\r", v: "\v", f: "\f", 0: "\0" }[c] ?? c;
    };
    const charClass = () => {
      const negated = peek() === "^";
      if (negated) i++;
      const parts = [];
      for (;;) {
        const c = peek();
        if (c === "") throw new PatternUnreadable();
        i++;
        if (c === "]") return { kind: "set", parts, negated };
        let low;
        if (c === "\\") {
          const e = peek();
          if ("dDwWsS".includes(e) && e !== "") { i++; parts.push({ short: e }); continue; }
          if ((e === "p" || e === "P")) { i++; if (peek() === "{") skipPast("}"); parts.push({ unknown: true }); continue; }
          if (e === "b") { i++; low = "\b"; } else low = escapeChar();
        } else low = c;
        if (peek() === "-" && peek(1) !== "]" && peek(1) !== "") {
          i++;
          let high = peek();
          i++;
          if (high === "\\") {
            if ("dDwWsSpP".includes(peek()) && peek() !== "") { parts.push({ unknown: true }); i++; continue; }   // a range to a class: read loosely
            high = escapeChar();
          }
          parts.push({ low, high });
        } else parts.push({ low, high: low });
      }
    };
    const atom = () => {
      const c = peek();
      i++;
      if (c === "(") {
        if (++depth > MAX_GROUP_DEPTH) throw new RangeError("too deep");
        if (starts("?<=") || starts("?<!")) i += 3;
        else if (starts("?<")) skipPast(">");
        else if (peek() === "?" && ":=!".includes(peek(1)) && peek(1) !== "") i += 2;
        else if (peek() === "?" && MODIFIERS.test(s.slice(i, i + 9).join(""))) i += MODIFIERS.exec(s.slice(i, i + 9).join(""))[0].length;   // (?i:...): its own flags
        const group = { kind: "group", alts: alts() };
        if (peek() !== ")") throw new PatternUnreadable();
        i++;
        depth--;
        return group;
      }
      if (")*+?{}]".includes(c)) throw new PatternUnreadable();            // unicode mode: nothing to repeat, a lone bracket
      if (c === "[") return charClass();
      if (c === ".") return { kind: "set", parts: [{ line: true }], negated: true };
      if (c === "^" || c === "$") return { kind: "zero" };
      if (c === "\\") {
        const e = peek();
        if (e === "") throw new PatternUnreadable();
        if ("dDwWsS".includes(e)) { i++; return { kind: "set", parts: [{ short: e }], negated: false }; }
        if (e === "b" || e === "B") { i++; return { kind: "zero" }; }
        if (e === "p" || e === "P") { i++; if (peek() === "{") skipPast("}"); return { kind: "set", parts: [{ unknown: true }], negated: false }; }
        if (e === "k" || (e >= "1" && e <= "9")) {
          i++;
          if (e === "k" && peek() === "<") skipPast(">");
          while (peek() >= "0" && peek() <= "9" && peek() !== "") i++;
          return { kind: "unknown" };
        }
        return { kind: "char", char: escapeChar() };
      }
      return { kind: "char", char: c };
    };
    const count = (item) => {
      const c = peek();
      let lo = 1;
      let hi = 1;
      if (c === "*") [lo, hi] = [0, Infinity];
      else if (c === "+") [lo, hi] = [1, Infinity];
      else if (c === "?") [lo, hi] = [0, 1];
      else if (c === "{") {
        const end = s.indexOf("}", i);
        const body = end > 0 ? s.slice(i + 1, end).join("") : "";
        const m = /^([0-9]+)(,?)([0-9]*)$/.exec(body);
        if (!m) throw new PatternUnreadable();                             // unicode mode: a "{" that is not a count
        lo = Number(m[1]);
        hi = m[3] !== "" ? Number(m[3]) : m[2] ? Infinity : lo;
        i = end;
      } else { item.min = 1; item.max = 1; return; }
      i++;
      if (peek() === "?") i++;                                            // lazy: the same count
      item.min = lo;
      item.max = hi;
    };
    const seq = () => {
      const items = [];
      while (i < s.length && peek() !== "|" && peek() !== ")") {
        const item = atom();
        count(item);
        items.push(item);
      }
      return items;
    };
    function alts() {
      const out = [seq()];
      while (peek() === "|") { i++; out.push(seq()); }
      return out;
    }
    const tree = alts();
    if (i !== s.length) throw new PatternUnreadable();                    // a ")" with no "("
    return tree;
  }

  const varies = (item) => item.max > item.min;
  const varyingParts = (seq) => seq.flatMap((item) => (item.kind === "group"
    ? [...(varies(item) || item.alts.length > 1 ? [item] : []), ...item.alts.flatMap(varyingParts)]
    : varies(item) ? [item] : []));
  const canMatch = (item, ch) => {
    if (item.kind === "char") return item.char === ch;
    if (item.kind !== "set") return true;                                 // a group, a back-reference: anything
    if (item.parts.some((p) => p.unknown)) return true;
    const hit = item.parts.some((p) => (p.line ? !/./u.test(ch) : p.short ? SHORTHAND[p.short].test(ch) : p.low.codePointAt(0) <= ch.codePointAt(0) && ch.codePointAt(0) <= p.high.codePointAt(0)));
    return hit !== item.negated;
  };
  const separated = (seq, parts) => [seq[0], seq[seq.length - 1]].some((end) => end?.kind === "char" && end.min === 1 && end.max === 1
    && !parts.some((p) => canMatch(p, end.char)));
  function patternRisk(seq) {
    for (const item of seq) {
      if (item.kind !== "group") continue;
      if (item.max > 1) {
        if (item.alts.length > 1) return "choice";
        const parts = varyingParts(item.alts[0]);
        if (parts.length && !separated(item.alts[0], parts)) return "nested";
      }
      for (const alt of item.alts) {
        const found = patternRisk(alt);
        if (found) return found;
      }
    }
    return null;
  }
  // A key of PATTERN_RISKS for a pattern that must not run ("nested", "choice", "deep", "unreadable"), else null. It is
  // asked only about a pattern new RegExp compiled, so one this reader cannot read is syntax it does not know: never
  // run. Anything else that goes wrong while checking it counts as "deep": never as safe.
  function riskyPattern(source) {
    try {
      for (const alt of parsePattern(source)) {
        const found = patternRisk(alt);
        if (found) return found;
      }
      return null;
    } catch (error) {
      return error instanceof PatternUnreadable ? "unreadable" : "deep";
    }
  }

  function realDate(text) {
    const m = DATE_ONLY.exec(text);
    if (!m) return false;
    const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
    const date = new Date(0);
    date.setUTCFullYear(y, mo - 1, d);                 // not Date.UTC: it reads the years 0 to 99 as 1900 to 1999
    return date.getUTCFullYear() === y && date.getUTCMonth() === mo - 1 && date.getUTCDate() === d;
  }

  function checkValue(value, schema, path, problems, depth) {
    if (problems.length >= MAX_INPUT_PROBLEMS || depth > MAX_CHECK_DEPTH || !isObject(schema)) return;
    if (value === null && schema.nullable === true) return;            // OpenAPI 3.0's way to allow null (#580)
    const name = path || "input";
    const fail = (message) => { if (problems.length < MAX_INPUT_PROBLEMS) problems.push({ name, message }); };
    const types = [].concat(schema.type ?? []).filter((t) => typeof t === "string");
    if (types.length && !types.some((t) => hasType(value, t))) {
      fail(`${name} must be ${types.length === 1 ? (TYPE_WORDS[types[0]] ?? `a ${types[0]}`) : types.join(" or ")} (got ${describeValue(value)})`);
      return;
    }
    if (Array.isArray(schema.enum) && schema.enum.length <= 1000 && !schema.enum.some((e) => same(e, value))) {
      fail(`${name} must be one of: ${schema.enum.slice(0, 10).map(showValue).join(", ")}${schema.enum.length > 10 ? ", ..." : ""}`);
      return;
    }
    if (Object.hasOwn(schema, "const") && !same(schema.const, value)) {
      fail(`${name} must be ${showValue(schema.const)}`);
      return;
    }
    if (typeof value === "string") {
      const length = Number.isFinite(schema.minLength) || Number.isFinite(schema.maxLength) ? codePoints(value) : 0;
      if (Number.isFinite(schema.minLength) && length < schema.minLength) fail(`${name} must have at least ${schema.minLength} characters`);
      if (Number.isFinite(schema.maxLength) && length > schema.maxLength) fail(`${name} must have at most ${schema.maxLength} characters`);
      if (typeof schema.pattern === "string") {
        // JSON Schema patterns are unicode regexes. One the engine cannot read refuses the call (never skipped), and so
        // does one whose shape could freeze the page: it is never run (riskyPattern, #229).
        let pattern;
        try { pattern = new RegExp(schema.pattern, "u"); } catch { fail(`${name} has a pattern the loader cannot read, so it cannot be checked`); }
        const risk = pattern ? riskyPattern(schema.pattern) : null;
        if (risk) fail(`${name} has a pattern the loader will not run: it ${PATTERN_RISKS[risk]}`);
        else if (pattern && !pattern.test(value)) fail(`${name} must match the pattern ${schema.pattern}`);
      }
      if (schema.format === "date" && !realDate(value)) fail(`${name} must be a date like 2026-10-31 (YYYY-MM-DD)`);
      if (schema.format === "email" && !EMAIL_LIKE.test(value)) fail(`${name} must be an email address`);
    } else if (typeof value === "number") {
      if (Number.isFinite(schema.minimum) && value < schema.minimum) fail(`${name} must be at least ${schema.minimum}`);
      if (Number.isFinite(schema.maximum) && value > schema.maximum) fail(`${name} must be at most ${schema.maximum}`);
      if (Number.isFinite(schema.exclusiveMinimum) && value <= schema.exclusiveMinimum) fail(`${name} must be more than ${schema.exclusiveMinimum}`);
      if (Number.isFinite(schema.exclusiveMaximum) && value >= schema.exclusiveMaximum) fail(`${name} must be less than ${schema.exclusiveMaximum}`);
    } else if (Array.isArray(value)) {
      if (Number.isFinite(schema.minItems) && value.length < schema.minItems) fail(`${name} must have at least ${schema.minItems} items`);
      if (Number.isFinite(schema.maxItems) && value.length > schema.maxItems) fail(`${name} must have at most ${schema.maxItems} items`);
      if (isObject(schema.items)) {
        for (let i = 0; i < Math.min(value.length, MAX_CHECK_ITEMS); i++) checkValue(value[i], schema.items, `${name}[${i}]`, problems, depth + 1);
      }
    } else if (isObject(value)) {
      // A required input must be there: null counts as missing, unless the property's own schema allows null (allowsNull)
      const nullAllowed = (key) => allowsNull(schema.properties?.[key]);
      const missing = (key) => !Object.hasOwn(value, key) || value[key] === undefined || (value[key] === null && !nullAllowed(key));
      if (Array.isArray(schema.required)) {
        for (const key of schema.required) {
          if (typeof key !== "string" || !missing(key)) continue;
          const full = path ? `${path}.${key}` : key;
          if (problems.length < MAX_INPUT_PROBLEMS) problems.push({ name: full, message: `${full} is required` });
        }
      }
      if (isObject(schema.properties)) {
        for (const [key, sub] of Object.entries(schema.properties)) {
          if (!missing(key)) checkValue(value[key], sub, path ? `${path}.${key}` : key, problems, depth + 1);   // a null optional value counts as "not given"
        }
      }
    }
  }

  // An input's own schema allows null: OpenAPI 3.0's `nullable: true`, or a schema the check lets null through (no type
  // that leaves null out, no enum without null, no const that is not null: a type that leaves null out wins, as in the
  // check) and that says null is a value there: a type "null" (alone or in a list), an enum with null, const null, or an
  // anyOf or oneOf branch that allows it (how Pydantic and OpenAPI 3.1 write an optional value)
  function allowsNull(sub, depth = 0) {
    if (!isObject(sub) || depth > MAX_CHECK_DEPTH) return false;
    if (sub.nullable === true) return true;
    const types = [].concat(sub.type ?? []).filter((t) => typeof t === "string");
    if ((types.length && !types.includes("null")) || (Array.isArray(sub.enum) && !sub.enum.includes(null))
        || (Object.hasOwn(sub, "const") && sub.const !== null)) return false;
    return types.includes("null") || Array.isArray(sub.enum) || Object.hasOwn(sub, "const")
      || [sub.anyOf, sub.oneOf].some((list) => Array.isArray(list) && list.some((branch) => allowsNull(branch, depth + 1)));
  }

  // #580: a null the agent sent for an input the schema lists is "not given", as the check counts it, so no executor
  // sends it (before, a query got the text "null", and a JSON body and a bridge got null). Also inside an object input
  // and a list's items, as far as the check looks (the properties and items the schema describes, 8 levels, the first
  // 1,000 items). Unless that input's own schema allows null: the manifest says null is a value there ("clear the end
  // date"), so a JSON body or a bridge gets it (a query or a form body never does: they have no way to say null). What
  // the schema does not describe (a key it does not list, an object with no properties) is sent as it is, and so is a
  // null item of a list.
  function withoutNulls(value, schema, depth = 0) {
    if (!isObject(schema) || depth > MAX_CHECK_DEPTH) return value;
    if (Array.isArray(value)) {
      if (!isObject(schema.items)) return value;
      const list = [];
      for (let i = 0; i < value.length; i++) list[i] = i < MAX_CHECK_ITEMS ? withoutNulls(value[i], schema.items, depth + 1) : value[i];
      return list;
    }
    if (!isObject(value) || !isObject(schema.properties)) return value;
    const { properties } = schema;
    const kept = [];
    for (const key of ownKeys(value)) {
      const listed = Object.hasOwn(properties, key);
      if (listed && value[key] === null && !allowsNull(properties[key])) continue;
      kept[kept.length] = [key, listed ? withoutNulls(value[key], properties[key], depth + 1) : value[key]];
    }
    if (depth > 0) return ownFromEntries(kept);              // fromEntries defines each key, so a "__proto__" key stays a key
    const out = ownCreate(null);                             // the input itself keeps no prototype (#128)
    for (const [key, v] of kept) out[key] = v;
    return out;
  }

  // The problems found ([] = fine). Never throws: whatever goes wrong while reading a schema means "no problem found".
  function inputProblems(schema, input) {
    if (!isObject(schema)) return [];
    if (!isObject(input)) return [{ name: "input", message: `input must be an object (got ${describeValue(input)})` }];
    const problems = [];
    try { checkValue(input, schema, "", problems, 0); } catch { return []; }
    return problems;
  }

  // DOM steps that change nothing: a navigate step checks that this is the right page, or (as the only step) opens another
  const READING_OPS = new Set(["wait_for", "extract", "navigate"]);

  // Only two kinds of tool can only read: a GET api_call, and a DOM tool that only waits, reads or
  // opens a page of the site. A form, any other method, a click or a fill, and a bridge call (the site's own
  // code, which may change anything) can change something. So can a tool the manifest itself says
  // needs the person's yes (a GET that unsubscribes): it is never read-only beside consequentialHint.
  function onlyReads(tool) {
    if (needsApproval(tool)) return false;
    const action = tool.action ?? {};
    if (action.type === "api_call") return String(action.request?.method ?? "").toUpperCase() === "GET";
    if (action.type === "dom_simulation") {
      return Array.isArray(action.steps) && action.steps.every((s) => isObject(s) && READING_OPS.has(s.op));
    }
    return false;
  }

  // A tool that can hand the agent text the site (or a visitor of the site) wrote: any api_call (an
  // answer to a POST holds the site's words too), any bridge_call, and a DOM tool with an `extract`
  // step. A form or a DOM tool that only clicks answers with the loader's own words.
  function returnsSiteText(tool) {
    const action = tool.action ?? {};
    if (action.type === "api_call" || action.type === "bridge_call") return true;
    if (action.type === "dom_simulation") return Array.isArray(action.steps) && action.steps.some((s) => isObject(s) && s.op === "extract");
    return false;
  }

  function toolAnnotations(tool) {
    const annotations = isObject(tool.annotations) ? { ...tool.annotations } : {};
    // Decided from the action, whatever the manifest says (#127): it can turn the hint on for another
    // tool, never off for these. A host may show a warning, and an agent may handle the text with care.
    if (returnsSiteText(tool)) annotations.untrustedContentHint = true;
    // Read-only is decided from the action, whatever the manifest says: a host may skip its own
    // question for a read-only tool
    if (annotations.readOnlyHint === true && !onlyReads(tool)) annotations.readOnlyHint = false;
    // Chrome's own hint: a browser or an agent can insist on its own confirmation for such a tool. Also
    // for a tool the loader will ask about itself, as far as it can tell before the tool runs.
    if (needsApproval(tool) || riskOfTool(tool)) annotations.consequentialHint = true;
    return annotations;
  }

