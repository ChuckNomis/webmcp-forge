  // 14-tool.js: One manifest tool as a WebMCP tool (toWebMcpTool): its outputSchema (#678), and execute(), which runs
  // the checks, the limits and the executor, then marks, cleans and scrubs the answer.
  // All parts share one scope: `webmcp-forge-publish build-loader` joins loader/src/*.js in name order into
  // loader/webmcp-forge-loader.js.
  // An answer that holds site text says so: `source: "site"` and `untrusted: true` stand before `data`,
  // which is where all of the site's words are (an API answer, a bridge result or error, the texts a
  // DOM tool read) and comes last, after everything the loader says itself (`ok`, `error`, `status`,
  // `steps`, ...). An answer without `data` (a refusal, a form, a call that never reached the site)
  // is left as it is. Known limit: a form that is not valid lists the page's validation messages in
  // `invalid`, short (120 characters) and unmarked; most are the browser's own words, a few are set by
  // the page (setCustomValidity). The marks are put on here, after the executor, so the site cannot
  // write them: whatever it sends stays inside `data`.
  function markSiteText(result) {
    if (!isObject(result) || !Object.hasOwn(result, "data")) return result;
    const { data, source, untrusted, ...ours } = result;
    return { ...ours, source: "site", untrusted: true, data };
  }

  // #678: Chrome 159's outputSchema. It describes the whole answer execute() returns (the spec: executeTool sends
  // the whole value). The root needs no key, so an agent that checks only structuredContent (as MCP does) finds no
  // fault either. The browser checks nothing (WebMCP issue #92) but an agent may, so it fits every answer, the
  // refusals too (a "no" from the person, {cancelled, reason}, has no `ok`, so no key is required). The manifest's
  // output_schema (the drafter's, from the scan) is the data of a successful answer that was not cut; a string is allowed there too (an answer that is not JSON, or one
  // replaced by a mask). shortcut: a number in the answer that holds a number-like secret becomes the mask text
  // and no longer fits; change it if a site's login pass or CSRF token is only digits.
  // The manifest's data schema with the schema of every secret-named key left open: scrubShapes masks such a
  // value whatever its type, so the schema says what the agent gets
  function maskedSchema(schema) {
    if (!isObject(schema)) return schema;
    const out = { ...schema };
    if (isObject(schema.properties)) {
      out.properties = Object.fromEntries(Object.entries(schema.properties).map(([k, v]) => [k, isSecretKey(k) ? {} : maskedSchema(v)]));
    }
    if (isObject(schema.items)) out.items = maskedSchema(schema.items);
    for (const k of ["anyOf", "oneOf", "allOf"]) if (Array.isArray(schema[k])) out[k] = schema[k].map(maskedSchema);
    return out;
  }

  function outputSchema(tool) {
    const answer = {
      type: "object",
      properties: {
        ok: { type: "boolean" }, error: { type: "string" }, status: { type: "integer" },
        source: { const: "site" }, untrusted: { const: true }, truncated: { type: "boolean" },
        missing_fields: { type: "array", items: { type: "string" } }, data: {},
      },
    };
    if (isObject(tool.output_schema)) {
      answer.if = { required: ["ok"], properties: { ok: { const: true } }, not: { required: ["truncated"] } };
      answer.then = { properties: { data: { anyOf: [maskedSchema(ownParse(ownStringify(tool.output_schema))), { type: "string" }] } } };
    }
    return {
      type: "object",
      properties: {
        content: { type: "array", items: { type: "object", properties: { type: { const: "text" }, text: { type: "string" } } } },
        structuredContent: answer,
        _meta: { type: "object" },
      },
    };
  }

  function toWebMcpTool(tool, manifest, runtime) {
    // Every result, of every tool type, is marked if it holds site text (#127), cleaned of characters
    // nobody sees (#127) and then scrubbed of what looks like a secret (#124): cleaned first, so a
    // secret of a known shape cannot hide behind a zero-width character. (The exact scrub of the CSRF
    // token and the login pass runs earlier, in the API executor, and does not see a copy split by one.)
    // The same cleaned data goes out twice (#420): as JSON text in `content`, for agents that read only
    // text, and as `structuredContent`, for agents that read the data as an object (as MCP servers and
    // Shopify's WebMCP tools answer). Both are made from one cleaned copy, so neither can hold more.
    // MCP wants `structuredContent` to be an object; every answer is one, but if it ever is not, the
    // field is left out rather than the call failing.
    const answer = (result) => {
      const clean = scrubShapes(withoutHidden(markSiteText(result)), readableCookies());
      const text = ownStringify(clean);
      return {
        content: [{ type: "text", text }],
        ...(isObject(clean) ? { structuredContent: ownParse(text) } : {}),
        _meta: { runtime, site_id: manifest.site_id },
      };
    };
    return {
      name: tool.name,
      description: tool.description,
      inputSchema: isObject(tool.input_schema) ? ownParse(ownStringify(tool.input_schema)) : tool.input_schema,
      outputSchema: outputSchema(tool),
      annotations: toolAnnotations(tool),
      execute: async (given = {}, client) => {
        // A call the agent already cancelled does nothing: no dialog, no request
        if (wasCancelled(client)) return answer({ ok: false, error: "cancelled" });
        // Too many calls, a paused tool or one already running: refused before anything else
        const refused = admit(tool);
        if (refused) return answer(refused);
        // An exclusive tool stays busy until its call ends and the work it left running (a page
        // function that outlived its timeout, a form submit a moment after the answer) has ended too
        const state = toolState(tool);
        const once = exclusive(tool);
        const holds = [];
        const hold = (work) => { holds.push(work); };
        if (once) state.busy++;
        let result;
        try {
          // No input at all is not a wrong kind of input. An object of input is copied into one with no prototype (#128),
          // so a key another script put on Object.prototype never fills a placeholder the agent left out
          const sent = given === null ? ownCreate(null) : isObject(given) ? NO_PROTOTYPE("", given) : given;
          // A call that cannot be valid is refused before anyone is asked and before anything is sent
          const problems = inputProblems(tool.input_schema, sent);
          if (problems.length) {
            result = { ok: false, error: `input is not valid: ${problems[0].message}`, invalid: problems };
            return answer(result);
          }
          // Every tool type sees a null the agent sent for an input as "not given" (#580), the "Allow?" box too
          const input = withoutNulls(sent, tool.input_schema);
          // #467: a form tool offered on another page opens its own page (looked at now: a single-page app may
          // have changed its route since the tool was registered)
          const page = belongsHere(tool) ? undefined : fixedPage(tool);
          if (page === undefined && tool.action.type === "declarative_form") forgetArrival();   // it runs on its own page
          result = page === undefined ? await EXECUTORS[tool.action.type](tool, input, manifest, client, hold) : openFormPage(tool, page, hold);
          return answer(result);
        } catch (err) {
          // #579: never a throw. Chrome's own WebMCP tells the agent only "Tool execution failed." for one, so the agent could
          // not tell what went wrong. What throws here is not a refusal (those are answers): it is logged for the site's
          // owner. Its message may be the page's own words (a getter the page put on an element can throw anything), so it
          // goes under `data`, marked as site text (#127). A tool that can change something may have done part of it.
          const before = onlyReads(tool) ? "" : " It may have done something before that, so check before calling it again.";
          result = { ok: false, error: `the loader could not run ${tool.name}: something went wrong inside the loader (its message is under data).${before}` };
          // Reading what the page threw can throw too (an object with no toString, a message getter that throws). Scrubbed
          // before the cut, so a secret cut in two is still found (#124), as for a bridge's error.
          try { result.data = shapeText(visible(String(err?.message ?? err)), readableCookies()).slice(0, 300); } catch { result.data = "(the error could not be read)"; }
          try { console.error(LOG, `${tool.name} failed:`, err); } catch { /* a page whose console throws: the answer still goes out */ }
          return answer(result);
        } finally {
          settle(tool, result);
          // never busy for good: a page function that never ends frees its tool after MAX_HOLD_MS
          if (once && holds.length) Promise.race([Promise.allSettled(holds), sleep(MAX_HOLD_MS)]).then(() => { state.busy--; });
          else if (once) state.busy--;
        }
      },
    };
  }

