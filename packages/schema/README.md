# webmcp-forge-schema

The **contract** between the scanner, the drafter and the loader. It holds the
JSON Schemas, worked examples and a validator. It has no crawling code and no AI.

Why it exists: the scanner and the agent never talk to each other directly. They pass files.
If both sides trust the same schema, a broken file is caught at the border instead of
three steps later.

## Start here

A one-page map of this long README.

- **Three files pass between the parts:** `site-map.json` (the scanner and the explorer write it), `scan-result.json`
  (the drafter's draft) and the manifest (what the loader reads). Each has a JSON Schema here:
  [The three documents](#the-three-documents).
- **The owner's permission file** (the site record): [The site record](#the-site-record-the-owners-permission-file).
- **Check a file:** `validate_doc("scan-result", doc)` returns `[]` when it is valid:
  [Using it from Python](#using-it-from-python).
- **Change a schema:** [Changing a schema](#changing-a-schema). A new field also goes in the README of the part that
  writes it. **Tests:** `uv run pytest schema -q`.

## What is in here

| Path | What it is |
|---|---|
| `webmcp_forge_schema/site-map.schema.json` | Shape of `site-map.json` (what the scanner writes) |
| `webmcp_forge_schema/scan-result.schema.json` | Shape of `scan-result.json` (the draft the drafter writes) |
| `webmcp_forge_schema/manifest.schema.json` | Shape of the **published** manifest (what the loader reads) |
| `webmcp_forge_schema/site-record.schema.json` | Shape of the site record (the owner's permission file) |
| `webmcp_forge_schema/bodies.py` | `multipart_pairs`, `post_text`, `media_type`, `MAX_BODY`: how a request body is read (moved here from the scanner's `capture.py` in #712, so the scanner's samples and every `read_posts` check read a body the same way) |
| `webmcp_forge_schema/paths.py` | `norm_path`, `url_paths`, ...: how a URL path is read so a refused path cannot hide behind another spelling (moved here from the explorer) |
| `webmcp_forge_schema/permission.py` | `load_permission`, `check_record`, `PermissionDenied`, `is_never_touch`, `may_reach_never_touch`, `is_read_post`, `PATH_AS_SENT` (how a path is spelled before a `read_posts` match, shared with `webmcp-forge-replay`, #484) (the site record loader and its path rules, used by the scanner, the explorer and the drift check; `may_reach_never_touch` by the publisher and the agent; `is_read_post` by the scanner and the explorer only) |
| `webmcp_forge_schema/__init__.py` | `validate_doc`, `load_schema`, `EXAMPLES_DIR` |
| `webmcp_forge_schema/sites.py` | `same_site(url, start)` (the public suffix rule of #327, moved here from the scanner; `from webmcp_forge_schema.sites import same_site`), `split_target(path)` and `endpoint_allowlist_for(tools)` (a tool on a host of the site, #329) |
| `webmcp_forge_schema/templating.py` | `path_template`, `dedupe_key`, `split_query` (shared route rules) |
| `webmcp_forge_schema/telemetry.py` | `TELEMETRY_HOST_SUFFIXES`, `TELEMETRY_HOST_PATHS` and `analytics_host(url)`: the beacon hosts (analytics, error and ad pings, #313), moved here from the scanner and the explorer (#552) so the scanner, the explorer (its recorder and `webmcp-forge-replay`) and the drafter's validator use one list |
| `webmcp_forge_schema/get_verbs.py` | `get_verb_risk` (shared "this GET changes state" word rules), and `IRREVERSIBLE_VERBS` / `IRREVERSIBLE_STEMS`, which the loader copies |
| `webmcp_forge_schema/approval.py` | `approval_level` (does a tool's own request need the visitor's approval: `person`, `agent` or `none`), `graphql_read`, `read_post_call` and `site_read_posts` (a POST the owner lists in `read_posts`), `loader_asks_why` (the loader's risk rule in Python) and `says_risky` (its word test on a control's words, for the drafter's check of a click the loader always asks about). Used by the drafter's validator and the publisher |
| `webmcp_forge_schema/extract_attributes.py` | `secret_attribute_errors(tool)` (#735): an `extract` step never names an attribute whose name says it may hold a secret (`token`, `secret`, `passw`, `passphrase`, `credential`, `csrf`, `xsrf`, `nonce`, `session`, `sessid`, `authoriz`, `apikey`, `cookie`, `privatekey`, `signature`, `jwt`, after `-`, `_`, `.` and `:` are taken out). Used by the drafter's validator and the publisher's `check_manifest`; the loader has the same words (`SECRET_ATTR` in `loader/src/11-dom.js`, kept equal by a test). Tests: `tests/test_extract_attributes.py` |
| `webmcp_forge_schema/approval_text.py` | `approval_text_errors` (#105): every `{{placeholder}}` of a tool's `approval.summary` and every name in `approval.terms` is an input of the tool. Used by the drafter's validator and the publisher's `check_manifest`. Tests: `tests/test_approval_text.py` |
| `webmcp_forge_schema/patterns.py` | `risky_pattern(source)` ("nested", "choice", "deep", "unreadable" or `None`: does an input pattern's shape risk freezing the visitor's page, #229), `risky_patterns(input_schema)` (each one where the loader would run it) and `REASONS`. Used by the publisher; the loader's `riskyPattern` is the same rule |
| `webmcp_forge_schema/rescan.py` | `rescan_errors`, `site_map_sha256`, `same_origin_url`, `KINDS`, `WRITE_KINDS`, `URL_KINDS`: the check of a draft's `rescan_requests` (#56), shared by the drafter's validator, `webmcp-forge-scan --rescan` and `webmcp-forge-explore --rescan` (#375) |
| `webmcp_forge_schema/code_stamp.py` | `code_stamp(repo=None)`: `{commit, dirty}` of the git checkout a stage tool runs from (local git only, nulls when unknown, never raises), written as `code` by the scanner, the explorer and the agent (#341); `git status` runs with `--no-optional-locks`, so it never takes the index lock while you run git yourself |
| `webmcp_forge_schema/model_env.py` | `with_old_names(message)`: adds to a "model id required" error one hint for each old name still set in the environment (`MANIFEST_CREATOR_MODEL` and `TOOL_CREATOR_MODEL`: "rename it to WEBMCP_FORGE_MODEL"; `MANIFEST_CREATOR_PROVIDER` and `TOOL_CREATOR_PROVIDER`: "rename it to WEBMCP_FORGE_PROVIDER"). It only looks if the name is set, it never reads the old value (#594). Used by the drafter, the explorer, `webmcp-forge-replay --repair`, `webmcp-forge-bench` and `webmcp-forge-run ui`. Tests: `tests/test_model_env.py` |
| `webmcp_forge_schema/csrf.py` | `CSRF_NAME` (shared "this cookie / meta / hidden input holds a CSRF token" name rule) |
| `webmcp_forge_schema/job-checklist.json`, `webmcp_forge_schema/checklist.py` | The default jobs for each site kind (#428; booking has `start_order`, up to the payment page, #609), and `job_checklist(kinds)`, `SITE_KINDS`: read by the agent (a review note per missing job) and the explorer (the plan when the owner gives no `main_jobs`) |
| `webmcp_forge_schema/units.py` | `build_units`, `request_families`, `form_key`, `action_key`, `graphql_ops` and `graphql_label` (a request's GraphQL operations, part of its key, #523), `body_action` and `body_action_label` (a form body's one `action` value, part of its key too), `unit_route` (the path of a request unit's label), `bundle_route_matches`, `form_submit_target`, `is_form_submit`, `is_recorded_submit`, `fills_a_list` (a request that sends only a choice of one list of a form, `val=27`, gets the choices of another list; it is not the form's Send, unless the form's own action names another address), `submit_list`, `method_fits`, `url_origin`, `same_origin` (shared "these are the same thing" rules) |
| `examples/site-map.restful-booker.json` | A hand-written site-map for the booking demo site |
| `examples/site-map-explorer.json` | A small site-map with the explorer's `steps`, `flows`, `role` and `scan.explorer` |
| `examples/scan-result.restful-booker.json` | The matching draft (five API tools) |
| `examples/scan-result.tiers.json` | One tool per non-API tier (form, DOM steps, bridge) |
| `tests/` | Tests that every example validates and every bad example is rejected |

## The site record (the owner's permission file)

One small file per customer site, passed as `--permission FILE` to `webmcp-forge-scan` and `webmcp-forge-explore`:

```json
{"site": "https://tickets.example.com", "approved_by": "Dana Levi", "date": "2026-10-22",
 "scope": "write", "contact": "dana@tickets.example.com",
 "main_jobs": ["order tickets", "buy a gift card"], "never_touch": ["/admin"]}
```

- `site`, `approved_by`, `date`: required, non-empty strings (the old three-field file).
- `scope`: `"read"` (default when missing) or `"write"`. A scan that writes needs `write`.
- `contact`: how to reach the owner (text, up to 200 characters).
- `main_jobs`: the owner's main jobs on the site, up to 20 short phrases (100 characters each).
  The drafter validator checks the draft covers each one (`job_coverage`, below).
- `site_kinds` (#428): what kind of site it is, one or more of `shop`, `booking`, `content`. It picks
  the default job checklist (`job-checklist.json`): the agent notes each job with no tool, and the
  explorer plans from it when there are no `main_jobs`. Without it, the agent guesses the kinds.
- `never_touch`: up to 100 paths that start with `/`, no query or fragment; the tools never visit
  or send to them or anything below them.
- `read_posts` (#339): up to 50 POST paths that only read, for example `["/api/EventBoard/he/search"]`
  (the Lakeside event filter is a search sent as POST to the sister host `api2`). In read scope the
  scanner, the explorer and `webmcp-forge-try` (#386, also without `--allow-writes`) send such a POST
  (`is_read_post` in `webmcp_forge_schema/permission.py`). The path, as the
  browser sends it, is exactly a listed path (no case folding, no decoding: `/API/search`,
  `/api/search;x`, `//api/search` and `/api/search/` are other paths, so list each spelling the site
  uses). A listed path with non-ASCII letters (Hebrew) is `%`-encoded first, as the browser sends it:
  `/api/אירועים` matches `/api/%D7%90...`, never the lower-case `%d7%90...`. The query is ignored, and the host is the site's own or
  another host of the same site with the same scheme and port. An allow rule is exact on purpose: the
  loose reading of `never_touch` makes a refusal wider, which is safe, but would make an allow wider.
  Never PUT, PATCH or DELETE, and `never_touch` and each tool's fixed refusals (checkout, payment,
  chat ...) still win. Beacons and keepalive requests: the scanner's in-page blocker
  does not read `read_posts`, so the scanner still refuses a beacon or keepalive request to such a
  path; the explorer decides every request in the browser (`_on_paused`), so it sends one. The
  owner names the paths, so writing them in the file is the sign-off: never add one to an owner's file
  yourself.
  An entry with a `body` may also list `public_answer_keys`: keys of the answer that hold no secret,
  though the scanner hides their value by the key's name. Example: a chain-store site's compare rows are
  `{"key": "screen", "label": "..."}`, and the scanner writes `"key": "REDACTED"`; with
  `"public_answer_keys": ["key"]` the drafter's validator (#610) lets the compare tool through. A key with
  a secret word (`token`, `secret`, `password`) or a JWT left visible in the sample still refuses it (a JWT the
  scanner hid is `REDACTED` too, so list only keys that never hold one). Only the owner adds these keys.

  **A path that holds a read and a write** (#712). Example: on the laptop shop `POST /wp-admin/admin-ajax.php`
  compares laptops with `action=shop_compare` and fills the cart with `action=add_item_to_cart`. A plain path
  would let both go. An entry can name one body field and its value instead:
  `{"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}}`. It matches only when all of
  these are true (`_body_has` in `permission.py`):
  - the path matches, by the same exact rule as a plain entry;
  - the body is `application/x-www-form-urlencoded` or `multipart/form-data`, with no `charset` or one
    `charset=utf-8` (the body is read as UTF-8; a server reads it in the charset it is told), at most
    2 MB (`MAX_BODY`), and it can be read (a multipart body is read by `webmcp_forge_schema/bodies.py`, the same
    reader as the scanner's samples, with `strict=True`: text after the close delimiter is no match,
    because PHP reads a part there; a file part never counts as a value);
  - the field is in the body exactly once, with exactly that value (no case folding);
  - no other field in the body, and no field in the query, has a name a server may read as the same name:
    PHP ends a name at a NUL byte, drops leading spaces, reads `action[]` as `action` and `.` or a space as
    `_`; ASP.NET ignores case and reads `%u0061` as `a`. So `action=shop_compare&ACTION=add_item_to_cart`,
    `action=shop_compare&action%00=add_item_to_cart` and `?action=x` with `action=shop_compare` do not match.

  Anything else is no match: no body, a JSON or `text/plain` body, a body that can not be read, and every
  redirect hop (the callers check a hop without its body, also a 307 or 308 that keeps it). A plain string and an object can be in one list.
  The schema allows exactly one field in `body`, a name of 1 to 100 characters and a value of 1 to 200.
  In the explorer a body entry also wins over `--never-send` (see `explorer/README.md`); `never_touch`
  and the other fixed refusals still win over it everywhere.
- `signed_off_by`, `signed_off_date`, `signed_off_sha256`: an older sign-off of a hosted service, all optional and
  read by nothing now (kept so an older record stays valid). In webmcp-forge the site owner runs the tool, so the
  owner's `export --approve` is the approval.
- No other keys (a typo is refused, not ignored).
- Read scope still allows a login (`--login-*`): it signs in, it does not change site data. Read scope
  means no writes: the scanner refuses the four write flags, and the explorer sets `--max-writes` to 0
  (it prints one line saying so).
- Paths are read with `webmcp_forge_schema/paths.py` (the one path reader of the scanner and the explorer):
  case, `%`-encoding (also several times), `//`, `;params`, a backslash and `..` are ignored, on the
  record's entries and on request paths alike, so `/Admin/`, `/%61dmin` and `/x/../admin` all match
  `/admin`. A path that cannot be read counts as a match.

`load_permission(path, site_url, needs_write=False)` returns the record with `scope` filled in, or
`None` for localhost without a file; it raises `PermissionDenied` when the file is missing, invalid,
for another site, or lacks `write` while `needs_write` is true. `check_record(data, site_url, needs_write=False)`
does the same checks on a record that is already read (it is what `load_permission` calls after reading the file;
the drift check uses it for the `permission` object inside a site's drift file). `is_never_touch(paths, url)` is the
shared path rule (case, `%`-encoding and `..` ignored); `may_reach_never_touch(paths, path)` reads a tool's
root-relative request path with it, a `{{template}}` as its fixed start (`/api/{{area}}` may reach `/api/admin`),
and refuses a path that is not root-relative (the publisher's owner check and the agent, #352); `is_read_post(read_posts, method, url, site_url, body=None, content_type=None)` is the
`read_posts` rule (#339; `body` and `content_type` for an entry that names a body field, #712). `webmcp_forge_schema/bodies.py`
reads request bodies for the scanner, the explorer and `webmcp-forge-try` (#712): `multipart_pairs(body, content_type)`
(the fields of a multipart body, a file part as `None`, `None` for a body it can not read safely), `post_text(request)`
(a Playwright request's body as text, also with a binary file part) and `media_type`. Validate with `validate_doc("site-record", doc)`. Tests: `tests/test_read_posts.py`.

## The three documents

### `site-map.json` (written by the scanner)

Top level: `kind: "webmcp-forge.site_map"`, `schema_version: "1"`, `scan`, `pages`, `forms`,
`actions`, `requests`, `bundle_endpoints`, `not_explored`, and the optional `csrf_sources`,
`auth_facts`, `bundle_routes`, `bundle_templates` and `site_tools`.

- `bundle_routes` (optional, #371): `[{"pattern": "events/:slug", "source_url": ".../main.js"}]`, the
  route patterns of the app's router table in its own scripts. Hints only.
- `bundle_templates` (optional, #371): `[{"path": "/api/EventBoard/{id}/search", "source_url": "..."}]`,
  API address templates from the app's scripts that match no recorded route (`{id}` for each value; a
  full URL on another host of the same site). They make no agent unit (`units.py` reads only
  `bundle_endpoints`). A template that matches a recorded route is in `bundle_endpoints` instead, so a
  `bundle_endpoints` path can also be a template or such a full URL.
- `site_tools` (optional, #320): `[{"name": "get_cart", "description": "...", "input_schema": {...} or null,
  "page_id": "p1"}]`, the WebMCP tools the site registers itself, recorded by the scanner with a stub
  `document.modelContext` (no tool was run). An empty list means the scan saw none; an older or
  explorer-only map has no key, nor a scan that could not record (the browser had a `modelContext` of its
  own). The agent refuses a draft tool with one of those names.

- `scan.options` (optional) says which scanner flags were on:
  `{"probe_limits": true, "dry_run_irreversible": false, "dry_press": false, "dry_auth": false, "fill_dependent": true, "retry_rejected": false, "login": false}`.
  Seven optional booleans, nothing else allowed (`dry_press`, #367: safe mode pressed `mutating` buttons
  with every write refused; such an action's `result` has `dry_press: true`. `dry_auth`, #459: log-in,
  get-code and sign-up buttons were pressed and their forms sent with fake values while every request
  was refused, GET too; such an action's `result` has `dry_auth: true`, such a form has
  `dry_auth: true`, and their requests are `not_sent`). `login` is true when the scanner logged in before the
  crawl (`webmcp-forge-scan --login-user`) or the explorer logged in before its agent (`webmcp-forge-explore
  --login-user`, which writes only this one key when there is no seed); the username, the password and the login URL are never in the
  site-map. A site-map without `scan.options` (an older one) means all were off.
  The golden scorer reads it so a trap can need a flag (see `golden/README.md`).
- Ids are short and typed: pages `p1…`, forms `f1…`, actions `a1…`, requests `r1…`.
- Every action has a `risk`: `safe`, `mutating`, `irreversible` or `auth`.
- A request may carry `not_sent: true` (optional boolean). It means the scanner's dry run
  (`--dry-run-irreversible`) clicked an irreversible control while every write was refused: the
  request was **never sent**, so its `status` is `0` and `response_sample` is `null`. The method,
  path and body are what the page tried to send. See [`../scanner`](../scanner/README.md).
  During a dry run a GET whose path says it changes something (`/delete-account`) is refused and
  kept the same way, so a `not_sent` request can also be a GET.
- A request may carry `fill_source` (optional, #670, written by the scanner while it fills a form):
  `{"field": "region", "filled": ["office"]}`. `field` is the name of the form field the scanner was changing
  when the request started (`""`: it has no name). `filled` (optional) are the names of the other lists of that
  form that got new options from this answer; each new option is in the JSON answer. No `filled`: the scan did not see it.
  No `fill_source`: no field set it off, or it is not known (an older site map). Names only, no values. The
  drafter's validator accepts a GET with `filled` as a read. See the scanner README, "Which field set off a
  request".
- A request may carry `sample_of: "r12"` (optional, #369): a short repeat written by the scanner. Only a
  page load's GET gets it, after the first 3 records with the same host, path template, status and
  JSON keys in its answer. The validator does not check that the id it names exists.
  It keeps its `id`, `method`, `url`, `query`, `status`, `triggered_by` and `auth_required`; its
  `request_headers` is `{}`, its samples are `null` and its `inferred_schema` is
  `{"request": null, "response": null}`. The headers, samples and schema are on the record it names.
- A form field may carry `sensitive: true` (written by the scanner): a field where a person types card
  data (by name, label, placeholder or a `cc-` autocomplete). The key is left out otherwise.
- A form may carry `toolname`, `tooldescription` and `toolautosubmit: true`, and its fields
  `toolparamtitle` and `toolparamdescription` (written by the scanner, #495): the WebMCP attributes the
  site owner set in the HTML (`<form toolname="book_table" tooldescription="Book a table">`). The browser
  registers such a form as a tool itself. Each key is left out when the attribute is not set or empty
  (`toolautosubmit` only with a `toolname`), and on a map from the explorer.
- A form may carry `submit_shown: false` (written by the scanner, #292): its submit was hidden from
  people when the page loaded (a "Remove all" link shown only once a filter is set). Absent: shown, no
  submit, or not checked (an older site map, the explorer, a JS-driven form).
- A form field (not a radio or a checkbox) may carry `shown: false` (written by the scanner): it was not on
  screen when the page was read, as in a closed popup. Absent: shown, or not checked (an older site map).
- A form may carry `own_method` and `own_action` (string or `null`, written by the scanner): the
  method a submit of the form really uses (`POST`, `DIALOG`, which sends no request, or `GET` for
  anything else: none, empty, or not a form method such as `put`) and its own action as an
  absolute URL (the page's own URL, `document.URL`, when it is missing, empty or only spaces, as in
  Chromium; never the `<base>` URL); both `null` for a JS-driven form. `method` and `action` may
  be the picked submit button's `formmethod` / `formaction` (a `formaction` that is there but empty
  makes `action` the page's own URL); `form.requestSubmit()` with no button (the loader) sends
  the own pair. Optional, so older site-maps still validate. A site-map written before this rule
  may hold the raw lower-case method (`"post"`, `"put"`) or `null`; readers treat it the same way
  (`null` and `"put"` are GET).
- A form may carry `submit_request_ids` (a list of request ids, written by the scanner): the requests
  the scanner saw as a result of **submitting** the form: started at or after the real click (or
  submit event; when the page could not report it, from the scanner's click call), before the page
  settled. Its answer may come later (#670). What filling or changing its fields set off is normally
  done before the click (the scanner waits for a quiet spell first), but a page timer that fires
  later can still land on it (see the scanner README).
  Example: Silver Desk's contact form `f8` posts natively; picking a region calls
  `GET /api/sales/offices` (`r3`) while the scanner fills it, so `r3` is not on the list:

  ```json
  { "id": "f8", "submitted": true, "submit_request_ids": [] }
  { "id": "f20", "submitted": true, "submit_request_ids": ["r35"] }
  ```

  - Absent: not known (an older site-map, or the scanner never submitted the form, for example
    without `--allow-mutations`). A dry run's click (`--dry-run-irreversible`, the `--probe-limits`
    dry probe) writes the list with the requests it tried and the guard refused (`not_sent: true`),
    and only when it tried one.
  - Present and empty: submitted, but no request was recorded (a native form whose submit is a page
    load: the scanner records only fetch/XHR calls).
  - Every id names a request in `requests` (ids are `r…`, each once). `validate_doc` checks the
    shape only; it does no cross-checks between parts of the document (by design), so the scanner
    writes only ids it keeps. A list that names a request the map does not have (a broken or
    hand-edited map) is read as **absent** (not known) by `units.py` (`submit_list`) and the
    drafter's validator: it is not trusted at all, and not filtered either, so the guess decides.
  - What counts as a submit request, and which submits add to it (the retry, the limit probe, a dry
    run's click), is in the scanner README, "Which requests were the submit".
- A form may carry `probe_messages` (at most 5 strings of at most 200 characters): texts the page showed
  after the scanner's short-text probe (`--probe-limits`) that were not there before.
- A form may carry `retry` (written by `webmcp-forge-scan --retry-rejected`): the form was rejected (400 or
  422) with a message that named one field, so the scanner sent it once more with another value in
  that field. Example: `{"field": "phone", "value": "0501234567", "status": 201, "request_ids": ["r17"],
  "accepted": true}`. All five keys are required. `status` is the retry's answer from the same method and
  endpoint that refused the form (`null` when the retry did not call it again), and `accepted` is
  `true` when that status is a 2xx. `value` is the scanner's own value from a fixed list, never text from
  the site.
- A form field may carry three more optional keys (all written by the scanner, see its README):
  - `option_labels`: what a person sees for each of `options`, same order (`["Tel Aviv", ...]` for
    `["tel-aviv", ...]`); only present when a label differs from its value.
  - `hidden: true`: a text box on the page that a person cannot see (off screen, no size,
    transparent, `aria-hidden`): the usual spam trap. The key is left out otherwise (`false` is invalid).
  - `disabled` (optional, only `true`): the page kept the field off after the scan filled the form, and the form has no
    choice that is on (a list, a radio, a box, a date), so the loader refuses to set it. Left out: the field is on, or the scan is not sure.
  - `loaded_by_page`: `{what: "options" | "field", after: [field names], request_ids: [r...]}`, written by
    `webmcp-forge-scan --fill-dependent` when the page's script added the options of a select or a field
    after the fields in `after` were filled. `request_ids` are the reads the page made for it.
    It may also have `more`: a list of `{when: {list name: value}, options: [...], option_labels?: [...],
    request_ids: [...]}`, the options the page gave this list for other choices (a second city, or
    another date: `{when: {date: "2030-01-16"}, ...}`).
    A field that is there for one choice of a list or a radio group only (Delivery shows Address) has
    `loaded_by_page.when`: `{"mode": "delivery"}`, the choice it is there for. A field of the first choice that goes
    away for **every** other one has it too (`{"mode": "pickup"}`). With three options or more, a field that appears can be there for
    two of them: `when` is then only the first one it was seen for. Optional (an object of strings), so older site-maps still validate.
- A form also has an optional `opener_selector` (string) and `opener_css_selector` (string or
  `null`): the form sits in a closed `<details>` drawer, so its fields stay hidden until a person
  clicks that `<summary>`, and these are the summary's selectors. Absent when the form is not in a
  closed drawer. A tool that fills such a form must open the opener first (an `open` step or a
  click; the drafter's validator checks it). `outer_opener_selectors` (optional list of strings, needs
  `opener_selector`) holds the summaries of closed drawers around that one, outermost first: open them
  first, in that order.
- A form has an optional `repeated` (#246): it stands for 3 or more copies of itself on the same
  page that differ only in their `>> nth=N` selector (the add-to-cart form in every product card).
  `{"count": 96, "examples": ["form:has-text(\"Add\") >> nth=1", ...]}`: `count` is the merged copies
  on the page, this one included (a copy with evidence, such as a submitted one, stays apart); `examples` the selectors of up to 3 other copies. The other copies
  are in neither `forms` nor the page's `form_ids`. Absent: not merged.
- A form **field** has the same three optional keys (#231): the field sits in a closed `<details>`
  section inside its form (a price section in a filter form), so a tool must open the form's openers,
  then the field's (`outer_opener_selectors` first, outermost first, then `opener_selector`), then fill.
- `forms[].checkbox_groups` (optional, #261) lists each group of checkboxes with one name in the
  form: `{"name": "filter.brand", "css_selector": "#Facets [name=\"filter.brand\"]", "values":
  ["Oakline", "Radius"]}`. The scanner keeps a group only when that selector matched exactly the form's
  boxes of that name on the live page, and writes the key on every form with a `css_selector`; `[]` =
  none passed (or no checkboxes); absent = not checked (an older site map, the explorer, or a form
  without a plain-CSS selector).
- Forms may carry `heading` (#608): the heading a person reads for the form, at most 120 characters (a
  shown heading or `legend` inside it before its first field, else the nearest shown heading before it, up
  to 5 levels up). Ticketshop:
  `"heading": "רשימת המתנה לנורית בגלריה"` on a form whose field ids say login. Absent: no heading found, or
  an older site map. (A password form with an option for people with no account gets `kind_hint:
  "unknown"`, its `risk` stays `auth`: scanner README.)
- Actions, forms and form fields may also carry `fallback_css_selectors` (#497), and forms
  `submit_fallback_css_selectors`: 1 to 3 other plain-CSS selectors (unique, at most 1000
  characters each) that the scanner found to find exactly the same element as `css_selector`.
  Absent: none found, not checked, or an older site map. See the scanner README, "Fallback selectors".
- Actions, forms and form fields also carry an optional `css_selector` (string or `null`), and
  forms an optional `submit_css_selector`. These are plain CSS that `document.querySelector`
  can run and that matched exactly one element when scanned; `null` means no such selector
  exists. The `selector` fields stay as they were (Playwright syntax is allowed there). The
  rule for "plain CSS" is `webmcp_forge_schema.selectors.is_pure_css`, shared by scanner and agent.
  `webmcp_forge_schema.selectors.is_position_path` (#530) is true for a selector made only of tag names
  and positions, such as `section > ul > li:nth-of-type(3) > a` (at least one `:nth-of-type(...)` or
  `:nth-child(...)`, such as `(3)`, `(odd)` or `(2n+1)`, in any case, one or more on a tag; no id,
  class or attribute, so `li:nth-child(1 of #checkout)` is not one). The drafter writes a review note for each DOM step
  with such a selector (see the drafter README, "A review note for each position-path step").
  It rejects these Playwright-only or positional forms (text inside quotes or `[...]` is
  ignored, so `[aria-label="Show text= here"]` is accepted):
  - text pseudos `:has-text(`, `:has-not-text(`, `:text(`, `:text-is(`, `:text-matches(`;
  - `:visible`, `:light`, and the `>>` chain;
  - any `:nth-*` pseudo (`:nth-child(`, `:nth-of-type(`, `:nth-last-child(`, `:nth-match(`, ...)
    and `nth=` / `:nth=`;
  - layout pseudos `:right-of(`, `:left-of(`, `:above(`, `:below(`, `:near(`;
  - engine prefixes `text=`, `css=`, `xpath=`, `id=`, `role=`;
  - XPath or parent paths (starting with `//` or `..`) and DOM paths (starting with `html`).

  A **manifest** selector (a `form_selector`, a field, a step's `selector`, a fallback) can also go into open shadow
  roots with `>>>` (#560): `promo-widget >>> input[name=coupon]` finds the input inside the open shadow root of each
  `<promo-widget>`. The loader and the drift check run it (see `loader-tests/README.md`, "Inside a web component").
  `is_pure_css` accepts it when every part between the `>>>` is plain CSS by the rules above, and no part is empty or
  starts with a combinator (`a >>>> b` is Playwright's `>>`); `split_shadow` cuts a selector into its parts as the
  loader does (inside quotes, brackets or a `/* comment */`, `>>>` is text). `is_position_path` is true when every
  part is only tag names and positions (the scanner's page path of an element in a root). Since #690 the scanner
  writes such selectors and the drafter's validator and `webmcp-forge-publish` accept them; teaching the drafter's prompt
  about them is #691.

  In the examples, the tiers tools cite only `css_selector`
  values that exist in `site-map.restful-booker.json` (`[data-testid="check-availability"]` and
  `[data-testid="room-card"]` replace `button.btn-primary` and `.room-card`; the site-map gained
  actions `a2`-`a4` for `#checkin`, `#checkout` and the room card).
- Secret **header names** are rejected by the schema itself. A request header may not be
  exactly `authorization`, `cookie`, `set-cookie` or `proxy-authorization`, and its name may
  not contain `token`, `secret`, `csrf`, `xsrf`, `auth`, `session`, `apikey` / `api-key`,
  `signature` or `password` (any case). So `X-CSRFToken`, `X-Auth-Token` and `X-Session-Id`
  make a site-map invalid. The scanner drops all of these (and also names containing `key`)
  before writing.
- Secret **values** are the scanner's job, not the schema's: it redacts query keys, body
  fields and secrets inside sample text (see the scanner README, "Safety rules"). The schema
  cannot see a secret under a neutral name, so "no secrets" means "none that these rules
  catch". Samples are cut at 2000 characters.
- `request_body_sample` of a **multipart** request (`content_type` `multipart/form-data; boundary=...`,
  a `FormData` POST) is written like an urlencoded body: its text fields, and a file part as
  `name=<file>` (`action=shop_compare&ids=2101%2C3202&cv=<file>`, #730). A file's name and content are
  never in a site map. Before #730 every multipart sample was `null`; a site map written then still is.
- `not_explored` lists what was skipped and why (`irreversible`, `auth`, `mutation_not_allowed`,
  `off_origin`, `page_load_mutation`, `not_visible` (a control a user cannot see or click),
  `limit_*`, `duplicate_route`, `error`, `never_touch` (the site record says never to touch the path), `login_lost` (the scan logged in, the login ended, and the
  scan stopped: this page was not visited), `scope` (a rescan request the permission or the
  flags did not allow, #56; or an explorer task that needs a write in a read-scope run: `target` is its start URL, `detail` is `needs write scope: <goal>`, #249), `task_not_run` (the explorer planned this task, `target` is its start URL and `detail` its goal, and the run stopped before it ran, #333), `robots_disallow` (the site's robots.txt asks robots not to visit the page; the scanner never requested it, #387)).
- `rescans` (optional, #56): the log of `webmcp-forge-scan --rescan` (and of `webmcp-forge-explore --rescan` for kind `explore`, #375), see "Rescan requests".
- `csrf_sources` (optional; `schema_version` stays `"1"`, so older site-maps without it are
  still valid) says where the site keeps its CSRF token, **by name only, never the value**:
  `[{"from": "cookie" | "meta" | "input", "name": "XSRF-TOKEN", "page_ids": ["p1"]}]`. One entry
  per `(from, name)`; `page_ids` are page ids (`^p\d+$`). Entries allow no other keys, so a
  `value` field makes the site-map invalid. Which names count is
  `webmcp_forge_schema.csrf.CSRF_NAME`, a case-insensitive pattern
  `csrf|xsrf|authenticity_token|__requestverificationtoken|^_token$` shared by the scanner (to
  find the sources) and the agent (to read the token at call time). It matches `csrf-token`,
  `XSRF-TOKEN`, `csrfmiddlewaretoken`, `authenticity_token`, `_token` and
  `__RequestVerificationToken`, not `token_count`, `first_name` or `csv`.
- `pages[].status` (optional, #276) is the HTTP status of the page's own response (`200`, `404`).
  A 4xx or 5xx page is an error page the site still showed; the review page leaves it out of the
  frame warning. Absent: not recorded (an older site map, or a page the explorer added).
- `pages[].frame_policy` (optional, #224) holds the frame headers of the page's response:
  `{"x_frame_options": "DENY", "frame_ancestors": "'self'"}`. `x_frame_options` is the
  `X-Frame-Options` value, `frame_ancestors` the sources of the `frame-ancestors` directive of
  `Content-Security-Policy` (several joined with `, `; `""` when the directive has none); `null` = not
  sent. Both `null`: any site may frame the page. Absent: not checked (an older site map, or a page
  the explorer saw only through a same-document change). The scanner and, since #278, the explorer
  write it. The review page warns about consequential tools on such a site.
- `auth_facts` (optional, `schema_version` stays `"1"`) says which secret headers the API calls
  sent and where the page got each value, **names only, never a value**. Example:
  `{"header": "authorization", "role": "pass", "prefix": "Bearer ", "sources": [{"from": "request",
  "method": "POST", "path": "/api/session", "read": {"json": "token"}, "request_id": "r3"}],
  "request_ids": ["r4"], "statuses": [200], "sent_to": ["http://localhost:8090"]}`.
  - Required: `header` (lowercase header name), `role` (`pass`, `csrf`, `signature`, `other`),
    `sources`, `request_ids` (`^r\d+$`), `statuses`, `sent_to` (`scheme://host[:port]`, no `@`).
    Optional: `prefix` (`Bearer `, `Token `, `Basic ` or `JWT `, any case, one space) and
    `sources_truncated: true`.
  - A source is `{"from": "request", "method", "path", "read": {"json": path} | {"header": name},
    "request_id"?}` or `{"from": "cookie" | "meta" | "local_storage" | "session_storage", "name",
    "json"?}`: the same shapes as the manifest's `auth_source`. At most 5. `[]` means unknown.
  - Facts and sources allow no other keys, so a `value` (or any other) field makes the site-map
    invalid.
  - Each `requests[]` item may also have `secret_headers` (lowercase names of the secret headers
    it sent) and `sent_cookies` (names of the cookies it sent). Names only.
  - A `requests[]` item may also have `graphql` (#496): one
    `{"operation_name": "cartLinesAdd" | null, "operation_type": "query" | "mutation" | "subscription" | null}`
    for each GraphQL call of the request (1 to 20, a batch in order). The name must be a GraphQL name
    (`^[_A-Za-z][_0-9A-Za-z]*$`, at most 128 characters). No other key, so the query text can never be
    written here. Absent: not GraphQL. See the scanner README, "GraphQL calls".
  - See the scanner README, "Auth facts", for how the scanner finds them.

### Explorer fields (optional; `schema_version` stays `"1"`)

The explorer (`webmcp-forge-explorer`) uses the site by hand instead of crawling, and adds to the same
file. Short example (full one: `examples/site-map-explorer.json`):

```json
"steps": [{"id": "s2", "page_id": "p1", "kind": "click", "css_selector": "button.send",
           "label": "Send", "value": "", "request_ids": ["r2", "r4"], "navigated_to": null}],
"flows": [{"id": "fl1", "name": "book_room", "why": "Books a room", "task": "t1", "start_page": "p1",
           "steps": ["s1", "s2"], "request_ids": ["r2", "r4"], "outcome": "stopped_at_payment",
           "stopped_by": "blocked pay.example.net",
           "tool": {"name": "book_room", "type": "api_call", "consequential": true,
                    "description": "Books a room.", "inputs": {"firstname": "s1"},
                    "fixed": ["s2"], "available_on": ["/"]}}]
```

Every field is optional at the top level, so old site maps stay valid.

- `steps[]`: `id` (`^s\d+$`), `page_id`, `kind` (`click`, `fill`, `select`, `check`, `navigate`,
  `press_key`, `extract`), `css_selector`, `label`, `value` (kept only for fake identity values and
  choices), `request_ids` (the requests the step caused), `navigated_to` (URL or null). An
  `extract` step is text the explorer read off the page (`read_text`), such as a job's title:
  `label` is the name it gave ("job title"), `value` a sample of the text (80 characters at most,
  emails, phone numbers and card numbers hidden), `request_ids` is `[]` (a read sends nothing) and
  `navigated_to` is null. Any step may also have `unstable` (optional, only `true`, #487): on a new
  load of its page the step's selector no longer found its element, while one element of its tag had
  its label (an id new on each load, such as `button#ui-id-17` then `#ui-id-23`); no tool may use it.
  A `click` step on one of several options may have `choices` (optional, #3): `selector` (the group),
  `labels` (the text of each option, 2 to 50, all different) and `selectors` (each option's own selector, same order).
  `navigated_to` is null.
- `flows[]`: `id` (`^fl\d+$`), `name`, `why`, `task`, `start_page`, `steps` (ids), `request_ids`,
  `outcome` (`completed`, `stopped_at_payment`, `stopped_before_send`, `failed`, `unfinished`;
  `stopped_before_send`: the explorer filled a form a visitor must send themselves, such as a job
  application with a CV box, and stopped before Send on purpose; nothing was sent), `stopped_by`, an
  optional `same_as` (`^fl\d+$`: the same task on another item of the same kind, such as a second
  product; the id of the flow that holds the tool, and this flow has no tool of its own), and an
  optional `tool`: `name`, `type` (`api_call` or `dom_simulation`), `consequential`,
  `description`, `inputs` (input name to step id), `fixed` (step ids), `available_on` (routes).
- `requests[]` gains `role` (`read`, `write`, `blocked`, `background`), and for `blocked` also
  `blocked_reason` and `blocked_how` (`request`: aborted before it left; `landed`: a redirect
  took the page there; `redirect`: a redirect hop, either to a payment host, which Chrome's resolver
  rules stop, or a write hop the explorer's guard refused, which never left: then `not_sent` is
  true). `triggered_by` also accepts `step:s<N>`.
- `requests[]` also gains `passive_ping: true` (#311), only on a write the explorer's recorder judged the
  page's own ping (the write cap's verdict: an analytics host, or the same method, host and exact path 3
  times while no step ran). It is `true` or absent, never `false`; absent means "not proven", also on
  every scanner map and every explorer map from before it. The validator reads it for `<summary>` steps.
- `scan.explorer`: `model`, `limits` (object), `permission` (the owner's permission record, or
  null for localhost), `stop_reason`, and optional `code` (see below).
- `code` (optional, #341), in a site map's `scan` (the scanner's), its `scan.explorer` (the explorer's) and a draft's
  `scan` (the agent's): `{"commit": "<git sha>" or null, "dirty": true/false or null}`, which checkout the tool ran
  from and whether tracked files were changed. Written by `webmcp_forge_schema.code_stamp`; `webmcp-forge-run` shows it per
  stage. A seed's `scan.code` stays when the explorer adds to it (it describes the scanner's part), as does the map's
  own after `webmcp-forge-scan --rescan`. Old files without it are valid.
- When the explorer adds to a scanner's map (`--seed`), `scan.site_id`, `scan.target_url`,
  `scan.started_at` and `scan.finished_at` are the explorer run's (`--site-id`, its URL, its
  times). `scan.limits`, `scan.options` and `scan.scanner_version` stay the seed's (they describe
  the crawl that made the seed's part); `scan.options.login` is set to true when the explorer
  logged in. The seed must be from the explorer's site (same scheme, host and port, `www.`
  ignored; one exception: for an `http` site on port 80 its `https` twin on port 443 counts too,
  not the other way round, see `guard.same_site`): the explorer refuses a seed from another
  site, so a merged map never mixes two sites.

Checked in `tests/test_explorer_fields.py`. Unknown step kinds and flow outcomes are rejected.
The explorer writes them with `build_site_map` (see the explorer README). The
`webmcp-forge-draft` reads `steps` and `flows` as the editor of the flows' tool designs (its
README, "Editor of the explorer's flows"); the units code (`webmcp_forge_schema.units`) still ignores
them and a `step:` trigger.

### `scan-result.json` (written by the agent, a **draft**)

`kind: "webmcp-forge.scan_result"`, `schema_version: "2"`, `status: "draft"`, plus:

- `scan`: which site, when, which model, token usage (including optional cache tokens).
- `manifest`: the proposed tools. This is the only part that is ever published.
- `evidence`: for every tool, which pages/forms/actions/requests justify it, why that tier,
  and a confidence from 0 to 1. Two optional lists cite an explorer's site map:
  `flow_ids` (`["fl1"]`, the flows the tool was built from) and `step_ids` (`["s1", "s3"]`, the
  steps it uses). Left out for a scanner's map, so older drafts stay valid. A `skipped` entry is
  free text, so it can already name a flow or step id (`"target": "flow fl2"`).
- `review_notes` and `skipped`: things a human should look at, and things left out.
- `job_coverage` (optional): one entry per `main_jobs` item of the site record, `{"job": "...", "tool": "<tool name>"}`
  or `{"job": "...", "skip": "<why no tool does it>"}`. The drafter's validator checks that each job has one
  (see the drafter README), and `publish` runs that validator again; the schema only checks the shape. Each entry has exactly one non-blank `tool` or `skip`. Absent when the record has no `main_jobs`. `scan.main_jobs` (optional, written by code) keeps the record's jobs in the draft so publish can check them again.
- `site_kinds` (optional, #428): the kinds the draft was checked against (`shop`, `booking`, `content`): the site record's, or else the agent's guess. Each job of their default checklist (`job-checklist.json`) with no tool of that name has a `code: ` review note.
- `validation_errors` (optional): the drafter's validator errors that were still there after its
  repair round, for example `["create_booking: path /api/bookings not observed"]`. It is absent
  when the draft passed, so older files stay valid. It is a separate field (not more review
  notes) so an error message that names a tool can never count as that tool's review note.
  A draft with `validation_errors` needs fixing before anything is published.
- `checks` (optional, #374): written by `webmcp-forge-replay`, never by the model. Tool name -> `{"status":
  "passed" | "failed" | "not checked", "reason": "<why>"}`, for example `{"get_room": {"status": "passed",
  "reason": "passed on two new page loads"}}`. No other key is allowed in an entry. `webmcp-forge-publish`
  refuses a tool whose check failed. How the check works: explorer README, "The check of each tool (#374)".
  The agent's `ScanResult` model has it too (`ToolCheck`), so a checked draft still loads there.
- `checks_manifest_sha256` (optional, #485): written by `webmcp-forge-replay` next to `checks`. The hash of the
  manifest it checked (`webmcp_forge_schema.rescan.site_map_sha256` of `manifest`), 64 hex characters.
  `webmcp-forge-publish` calls the checks old, and refuses the draft, when the hash is not the one of the
  manifest now or is missing. The agent's `ScanResult` model has it too.
- `rescan_requests` and `rescan_site_map_sha256` (optional, #56): see "Rescan requests" below.

### Rescan requests (#56)

The agent can ask for a small, closed list of rescans when a gap in the site map blocks a tool:

```json
"rescan_requests": [
  {"id": "r1", "kind": "form", "target": {"form_id": "f12"},
   "reason": "The branch select has no options; the tool cannot say which branches exist.",
   "evidence": [{"form_id": "f12"}, {"not_explored": 4}]}
],
"rescan_site_map_sha256": "<64 hex characters>"
```

- `kind` is one of five: `page` (target `{"url": "/path"}`, a page to load and read), `form`
  (read one form's lists again), `probe_limits` and `retry_rejected` (the two write kinds; target
  `{"form_id": "fN"}`), and `explore` (#375, target `{"url": "/path"}`: an experiment that
  `webmcp-forge-explore --rescan` does in a browser, with the `reason` as its goal, e.g. "apply the date
  filter and read the events left" on `/event-board`; the scanner skips it). Nothing else: no free
  text becomes a scanner flag.
- `evidence`: at least one `{"form_id"}`, `{"request_id"}`, `{"page": "<route or path>"}` or
  `{"not_explored": <index>}`. At most 10 items; ids `r1`, `r2`, ...
- `rescan_site_map_sha256` is `site_map_sha256(site_map)` of the map the agent read. Ids and
  indexes only mean something for that exact map.

The schema checks the shape. `webmcp_forge_schema/rescan.py` checks the rest, and both the agent's
validator, `webmcp-forge-scan --rescan` and `webmcp-forge-explore --rescan` call it, so they cannot disagree:

```python
from webmcp_forge_schema.rescan import rescan_errors, site_map_sha256
rescan_errors(doc, site_map)                    # [] or ["scan-result: rescan r1: form f9 is not in the site map", ...]
rescan_errors(doc, site_map, check_hash=False)  # the drafter's validator: its site map is the same one
```

It checks: the kind fits the target; every form, request, page and `not_explored` index is in that
site map; a form's own page is on the site map's origin (the scanner loads it); a `page` or `explore` URL is a path (`/rooms`) or a full URL on the site map's own origin (same scheme,
host and port; `//other-host`, a backslash, `user:pw@`, a control character a relative `rooms`, a URL that
cannot be parsed (`http://[oops`) and port 0 are refused); ids are unique; and (with `check_hash`) the hash matches.

The site map gets two matching parts, written by `webmcp-forge-scan --rescan` (see the scanner README;
for kind `explore`, `webmcp-forge-explore --rescan` writes the `rescans` entry, see the explorer README):
a `rescans` log (`{"rescan_id", "kind", "target", "status": "done" | "skipped", "detail", "at"}`,
plus an optional `list_sha256`, the draft's `rescan_site_map_sha256`: ids restart at `r1` with every
agent run, so a result is joined to its request by both; one entry per request run or skipped) and a new `not_explored` reason, `scope`, for a write request the
permission did not allow.

A tool with `consequential: true` must also have `requires_end_user_approval: true`.

### Manifest (the published file)

`schema_version`, `site_id`, `origins`, `endpoint_allowlist`, `tools`, and optionally `auth` and
`allow_in_frames_from`. Each tool has a
`name`, a `description` (under 500 characters), an `input_schema`, `annotations`,
`consequential` and an `action` of exactly one of four tiers. It may also have
`requires_end_user_approval`, `available_on`, `output_schema` and `approval`.

`approval` (optional, #105) is what the loader's "Allow?" box says in plain words, before the technical line:
`{"summary": "Book room {{roomid}} from {{checkin}} to {{checkout}}.", "terms": ["checkin", "checkout"]}`.
`summary` is one sentence of at most 200 characters, on one line and not blank, with `{{input}}` placeholders;
`terms` are 1 to 6 input names (ASCII letters, digits and `_`, at most 64 characters, like the loader's
placeholders), shown as `name: value` lines. One of the two is needed; no other key is allowed (#173 will add its own). The schema
checks the shape; `webmcp_forge_schema/approval_text.py` (`approval_text_errors`) checks that each placeholder and term is
a property of the tool's `input_schema`, and that no `{{` or `}}` is left that is not a placeholder (`Book {{dish_id.`) (the drafter's validator and `webmcp-forge-publish` run it). The loader fills the
values from the agent's input; see "The Allow? box in plain words" in `loader-tests/README.md`.

An `extract` step of a `dom_simulation` tool may name `attributes` (optional, #735) to read with the text of each
shown element. Example: a laptop shop's model cards show only the name, but the compare call needs the id:
`{"op": "extract", "selector": "a.model-card", "attributes": ["data-id"]}` answers
`{"selector": "a.model-card", "items": [{"text": "Ridge 500", "data-id": "3202"}, ...]}` (an extract without
`attributes` still answers `texts`). The schema allows 1 to 5 different names, each a lower-case `data-*` name or
`href`, and only on an `extract` step. A name that says it may hold a secret (`data-csrf-token`, `data-session-id`)
is refused by `webmcp_forge_schema/extract_attributes.py` (the drafter's validator and `webmcp-forge-publish`) and by the
loader; see "Extract with named attributes" in `loader-tests/README.md`.

`output_schema` (optional, an object, #678) is the shape of the data an `api_call` tool answers, for example
`{"type": ["object", "null"], "properties": {"rating": {"type": ["number", "null"]}}}`. The drafter writes it by
code from the answers the scanner recorded (`drafter/README.md`, "The shape of an answer: written by code"); the
model never writes it. The loader sends it to Chrome as the `data` part of the tool's `outputSchema`
(`loader-tests/README.md`, "What a tool answers"). Older manifests without the field stay valid.

`annotations` are hints, not rules. The loader keeps the manifest's `readOnlyHint` only on a tool that
can only read, and it sets `untrustedContentHint: true` itself on every tool that can return site text
(every `api_call` and `bridge_call`, and a `dom_simulation` with an `extract` step), whatever the
manifest says (#127): a manifest can turn the hint on for another tool, never off for these. The
schema keeps `annotations` a free object, and the drafter's validator accepts `untrustedContentHint`
(true or false); a validator rule that requires it on tools that read user content is not built yet
(Drafter board #47).

`available_on` (optional) lists the pages a tool belongs to, as route templates in the scanner's
single-brace form, for example `["/reservation/{id}"]`. Without it the tool is offered on every
page; the loader matches the routes against `location.pathname`. A `declarative_form` tool whose list has a fixed path
(`/reserve`, no `{...}`) is offered on every other page too: called there, the loader opens that page and the agent
calls the tool again (#467, `loader-tests/README.md`, "A form tool from any page"). Each route must start with one
`/` (pattern `^/(?![/\\])\S*$`, so not `//evil` or `cart`) and is at most 2048 characters (the
loader's own limit, `MAX_ROUTE_CHARS`: a percent-encoded Hebrew path is often past 256), the list has
at least one route (`[]` is rejected; leave the field out instead) and no route twice. Older
manifests without the field stay valid. The drafter's validator also checks that every route was
seen in the scan (only the `{id}` tokens count as "any value"; the fixed text around them must
match), or is a family route over 2 or more scanned item pages (`/jobs/{slug}/`), and that it is
within the loader's matcher limits (at most 4 tokens in a segment, 32 segments).

`preview` (optional, #319): `true` makes the loader give the tools only to a visitor who opened a page of the site
with `?webmcp-forge=preview` (kept for that tab) or has the cookie `webmcp_forge_preview=1`; every other visitor gets none
(mode `preview`, one info line). `webmcp-forge-publish publish --preview` writes it, and publishing again without it
drops it (`publish/README.md`). A boolean; the agent does not write it.

`allow_in_frames_from` (optional, #126) lists the other sites that may show this site in a frame (an
`<iframe>`) and still get its tools. A short example: the shop has a partner that embeds its booking page,
so the manifest says `"allow_in_frames_from": ["https://partner.example"]`. Without the list the loader
registers no tools in a frame of any site that is not in `origins` (it sets the mode `framed` instead): the
site itself and every origin in `origins` may frame it without being listed. Each entry is an origin written
the way a browser writes it, because the loader compares the text
exactly with what the browser reports: `http` or `https`, a lower-case host (or an IPv6 address in
brackets), a port from 1 to 65535 without a leading zero, and only when it is not the default of the scheme
(so not `:443` on `https`), no path, no trailing slash, no user name, no `*` and not `null`; no origin twice.
The pattern catches the usual slips, not every wrong spelling (the loader needs an exact match, and a
listed partner that never matches gets no tools and one console line). An empty list means the same as no list. Keep it out unless a partner really needs it: the
publisher's review page shows every entry under "Check these", and the customer must also let the partner
in with a `frame-ancestors` header (an internal note (not in this repo), "Frames: what to ask the customer to
send"). The agent does not write the field; a person adds it to a draft at review, and the draft's schema,
the drafter's validator and `publish` accept it (`publish` runs that validator again; tested in
`publish/tests/test_check.py`). Tests: `tests/test_frames_schema.py`. The loader's rule is
tested in `loader-tests/tests/test_loader_frames.py`.

The action tiers:

| `action.type` | What it does |
|---|---|
| `api_call` | `fetch()` a same-origin endpoint. May set `navigate_to` (a same-origin path) to move the tab afterwards, and `output` to pick the fields it returns |
| `declarative_form` | Fill and submit a native HTML form |
| `dom_simulation` | Ordered steps: `navigate`, `fill`, `select`, `click`, `open`, `wait_for`, `extract` |
| `bridge_call` | Call a method on `window.__toolBridge` (payments and other sensitive steps) |

### Output fields: what an `api_call` returns

A site's list of shows has internal names, image files and HTML. `output` (optional, #4) says which fields the tool
returns, and the new name of each one:

```json
"action": {
  "type": "api_call",
  "request": { "method": "GET", "path": "/api/shows" },
  "output": {
    "from": "data.shows",
    "fields": { "show_id": "id", "name": "title", "date": "schedule.date" }
  }
}
```

The site answers `{"data": {"shows": [{"id": 5001, "title": "<p>Sample band</p>", "img": "a.jpg", "schedule":
{"date": "2027-01-04"}}]}}`, and the tool returns `[{"show_id": 5001, "name": "Sample band", "date": "2027-01-04"}]`.

- `from` (optional) is the path to the list, or to the one object. Without it, the answer itself.
- `fields` has 1 to 40 entries. The key is the new name (small letters, digits and `_`, 64 characters maximum). The
  value is a dotted path from the item (`json_path`, the same as in `auth`).
- The rules of the validator (only a read tool, only fields that the scan saw) are in `drafter/README.md`. What the
  loader does with a field that is not in the answer is in `loader-tests/README.md`, "Output fields".
- A manifest without `output` works as before. An older loader ignores it and returns the whole answer.

### The request of an `api_call`

An `api_call` has `request` with `method`, `path`, and optional `query`, `body`, `encoding`,
`csrf` and `auth` (no other keys). Older manifests without `encoding`, `csrf` and `auth` stay valid.
`request.auth: true` opts the tool in to the manifest's top-level `auth` block (login pass); see "`auth`: the login pass" below and `examples/manifest.auth.json`. The schema does
not reject a `\` in `path` (nor after the first character of `navigate_to`); the drafter's validator
does (`path template contains a backslash`), and the loader splits a path at `\` like at `/`.

- `encoding` is `"json"` (the default when it is absent) or `"form"`, which sends the body as
  `application/x-www-form-urlencoded`. Anything else (`"xml"`) is rejected.
- `csrf` says where the loader reads the site's CSRF token at call time and how it sends it. All
  four keys are required; the manifest never holds the token value:

  | Key | Values |
  |---|---|
  | `from` | `cookie`, `meta` or `input` (the same kinds as the site-map's `csrf_sources`) |
  | `name` | the cookie, `<meta name>` or hidden `<input name>` holding the token (non-empty) |
  | `send_as` | `header` or `field` (a body field) |
  | `key` | the header name or body field name to send it as (non-empty) |

  For example `{"from": "meta", "name": "csrf-token", "send_as": "header", "key": "X-CSRF-Token"}`.
  The drafter's validator also checks that `(from, name)` is one the scan saw, that the method is
  not GET, and that a `field` token has an object `body` without a key of the same name. A
  `header` key must be a plain HTTP header name other than `Host`, `Cookie`, `Content-Type`,
  `Origin`, `Authorization` and the other standard ones (also `DNT`, `Via`, `TE`,
  `X-HTTP-Method-Override` and the like, and no `Sec-`, `Proxy-` or `Access-Control-Request-`
  prefix); a `field` key has no `.`, `[` or `]`. It also
  checks that `encoding` matches how the recorded request was sent (`form` when every recording was
  form-encoded, never when none was).

Each `dom_simulation` step must carry the fields its `op` needs, or the schema rejects it:

| `op` | Needs |
|---|---|
| `click`, `open`, `wait_for`, `extract` | `selector` |
| `open` also | the selector must be a `<summary>`; the loader opens its drawer only if it is closed |
| `click` with a `value` | the selector finds a group of options, and the loader clicks the one with that text (#3) |
| `fill`, `select` | `selector` and `value` |
| `navigate` | `url` |

A `declarative_form` and a `dom_simulation` action may also have `fallback_selectors` (#497): an object from a
selector the tool runs (the `form_selector`, a field's selector, a step's selector) to 1 to 3 other selectors of
the same element, for example `{"#old-q": ["[name=\"q\"]"]}`. At most 100 keys. The agent's code writes it from
the site map's `fallback_css_selectors`, and only on a tool that needs no approval; an `api_call` or `bridge_call`
with it is invalid. The loader tries the list when the selector finds nothing (see the loader tests README).

So `{"op": "click"}` or `{"op": "fill", "selector": "#q"}` is invalid. Because `action` is a
`oneOf`, `validate_doc` only says the action "is not valid under any of the given schemas"; the
agent's pydantic model (`DomStep`) gives the clear message (`a fill step needs value`).

## Using it from Python

```python
from webmcp_forge_schema import validate_doc, load_schema, EXAMPLES_DIR

errors = validate_doc("scan-result", doc)   # [] means valid
# every error looks like "<json path>: <message>"
```

`kind` is `"site-map"`, `"scan-result"` or `"manifest"`. Schemas that `$ref` each other
(scan-result embeds the manifest) are resolved offline, with no network.

### Route templating

`path_template("/api/room/1")` returns `/api/room/{id}`. Numbers, UUIDs, long hex and
mixed letter+digit ASCII segments (8+ characters) become `{id}`, `{id2}`, and so on. It lives here (not in the
scanner) because the scanner **and** the drafter's validator must agree on what a route is.

A segment that is a number followed by words keeps its shape, and its file extension:

| Path | Template |
|---|---|
| `/3-clothes` (a shop category) | `/{id}-{slug}` |
| `/1-1-hummingbird-printed-t-shirt.html` (a product) | `/{id}-{slug}.html` |
| `/men/3-clothes/1-1-shirt.html` | `/men/{id}-{slug}/{id2}-{slug2}.html` |

Why: the scanner visits one page per route. When categories and products both became `/{id}`,
the PrestaShop demo scan kept the first category and threw every product page away as a
duplicate. Two page types that both start with a number now stay two routes.

The drafter turns such a segment into **one** string input holding the whole segment
(`/p/{id}-{slug}.html` -> path `/p/{{p_slug}}`).

An id with a file ending keeps the ending (#160): the ending is a letter followed by up to four
letters or digits, and only the part before it must be an id.

| Path | Template |
|---|---|
| `/products/1234567890123.js` | `/products/{id}.js` |
| `/api/abc12345xyz.json` | `/api/{id}.json` |
| `/cart.js`, `/v/1.2` | the same (a word, or a number-only ending, is not an id) |
| `/products/abc12.js`, `/x/page2.html` | the same (`abc12` is too short to be an id; the whole segment is not judged) |

Why: on a Shopify shop `/products/<handle>.js` answers JSON while `/products/<handle>` is the HTML
page. Both used to become `/products/{id}`, so the drafter wrote a tool without the `.js` and it
fetched the page (demostore.example.com, 2026-11-02). The agent's `base_tool` writes the id as the input
and keeps the ending fixed (`/products/{{productsid}}.js`). The ending's pattern is
`templating.FILE_ENDING`; the agent's `base_tool` and validator import it. A site map written
before this change keeps its old routes.

`units.site_host(url)` is the host a URL goes to, read as "the same site": lower case, `www.` and a
default port (`:80`, `:443`) dropped, the scheme ignored; `""` for a path. The drafter's validator
uses it to tell the site's requests from another company's (#160).

**A tool on a sister host (#329).** Example: the page is `https://www.lakeside.example.com` and its data
comes from `https://api2.lakeside.example.com`. A tool for it writes the host in the path:
`request.path = "https://api2.lakeside.example.com/api/lookup/he"`; a plain `/path` is still the page's
own origin. The host must be `same_site` as the page (same registrable domain by the public suffix
list, same scheme) and its origin goes in the manifest's `endpoint_allowlist`, which the loader already
checks before it calls anything (`isAllowed`). `split_target(path)` returns `(origin, path)`;
`endpoint_allowlist_for(tools)` lists the origins the tools use, and code (never the model) writes
that into the draft. The loader keeps the page's csrf token and (unless `auth.send_to` lists it) the
login pass on the page origin. The manifest schema does not enforce this; the drafter's validator and the
publisher do.

A percent-encoded segment is judged decoded, then written back as it was (still encoded):

| Path | Template |
|---|---|
| `/he/%D7%AA%D7%A4%D7%A8%D7%99%D7%98` (the Hebrew word תפריט) | the same, unchanged |
| `/docs/hello%20world` | the same (`%20` is a space, not a digit) |
| `/3-%D7%91%D7%92%D7%93%D7%99%D7%9D` (3-בגדים) | `/{id}-{slug}` |
| `/o/%30%31%32%33` (0123) | `/o/{id}` |

Why: the encoded text `%D7%AA...` mixes letters and digits, so it used to become `{id}`, and
every Hebrew page of a site was one route (golden I18N-02; on jobs.example.com the about page and
the register page were one page). The letter+digit rule now counts only for ASCII segments: a
word in another script is never an id, even with a number in it. A site map written before this
change keeps its old `/{id}` routes; a new scan writes the new ones. The drafter's validator (and so
`webmcp-forge-publish`) also templates each page's URL again with today's rule, so a draft that
navigates to such a page by its exact (encoded) URL still counts as observed (see
`drafter/README.md`, navigate_to).

So five Hebrew job pages (`/jobs/<slug-1>/` ... `/jobs/<slug-5>/`) are five routes. A tool that
belongs on every job page does not list them: the drafter's validator accepts the family route
`/jobs/{slug}/` in `available_on` when the scan saw 2 or more such pages (see
`drafter/README.md`, "available_on, family routes"). The site map stays literal.

### State-changing GET verbs

```python
from webmcp_forge_schema.get_verbs import get_verb_risk

get_verb_risk("/logout")            # "auth"
get_verb_risk("/cart/remove-item")  # "irreversible"
get_verb_risk("/about")             # None
```

A GET should only read, but some sites log you out or delete something on a plain GET.
`get_verb_risk(text)` looks for those verbs in a link's text or a URL path: logout, log off,
sign out, sign off give `auth`; delete, remove, cancel, unsubscribe, deactivate, destroy and
close account give `irreversible`. CamelCase is split (`signOut`), punctuation counts as a space,
and Hebrew verbs match as stems (`התנתקות`, `ביטול הזמנה`), with exceptions for look-alike
words (`מחקר`, research, is not a delete).

Three parts use it, which is why it lives here:

- the **scanner** never follows a link whose text or path has such a verb;
- the agent's **validator** treats a GET tool on such a path as irreversible (it needs
  approval), or, for logout, as a step that belongs in `skipped`;
- the **loader** keeps a copy of the irreversible verbs and stems (`IRREVERSIBLE_VERBS`,
  `IRREVERSIBLE_STEMS`, exported for this) and asks the person before a call that has one, whatever
  the manifest says (#123; see `loader-tests/README.md`, "The loader decides what is risky"). It is
  JavaScript and cannot import them, so `loader-tests/tests/test_risk_words.py` checks the copy is the
  same. Change a verb here and in `RISK_VERBS` / `RISK_STEMS` in the loader together.

### Approval per operation (#214)

```python
from webmcp_forge_schema.approval import approval_level

approval_level({"type": "api_call", "request": {"method": "DELETE", "path": "/api/room/{{id}}"}})
# ("person", "it is a DELETE request")
approval_level({"type": "api_call", "request": {"method": "POST", "path": "/api/cart/increment"}})
# ("agent", "it is a POST request")
approval_level({"type": "api_call", "request": {"method": "POST", "path": "/graphql",
                "body": {"query": "query Balance { giftCard { balance } }"}}})
# ("none", "")
```

Does a tool need the visitor's OK? This answers from the tool's own action, never from what the
scanner guessed about the button that sent it:

- `person`: the loader asks whatever the manifest says (`loader_asks_why`): a `DELETE`, a delete, cancel
  or money word in a non-GET call's path, query or body, too much text to check, or a bridge method with
  such a word. Money and can't-undo steps. Also, when the caller passes the site's `origins`
  (`manifest.origins`), an `api_call` with `auth: true` whose path is on another origin: the loader always
  asks before the login pass leaves the site (#230). The path is read as the browser reads it (a backslash
  is a slash, `///host` and `https:////host` open the host), and a placeholder is tried with two values, so
  one in the host or port (`https://{{host}}.example`) counts as leaving; a path that is not a URL does not.
  With several origins, a call off any of them counts (the page may be on any). The review page, its
  Safety panel and the owner page pass them; the publish check and the validator do not (the loader asks
  anyway, so a draft need not say so).
- `agent`: any other non-GET `api_call`.
- `none`: a GET or HEAD; a GraphQL read (`graphql_read`: a POST with no URL query and no `?` or `#`
  in its path, a body of only `query`, `operationName` and `variables`, a fixed `query` that starts with
  `query` or `{` and has no `mutation` or `subscription` anywhere in it, and an `operationName`, if any,
  that opens the document (`query Name`) with the word `query` nowhere else in it, because some servers
  run what `operationName` says and ignore the text; anything else is not a read); a bridge
  method with no risk word; a `declarative_form` or `dom_simulation` (the loader and the validator's
  click rules judge those on the page); a POST the owner lists in `read_posts` (below).

**A POST the owner lists as a read.** Example: on the laptop shop the site search is
`POST /wp-content/themes/other/api/` with `action=search`, and the record lists
`{"path": "/wp-content/themes/other/api/", "body": {"action": "search"}}`. Then

```python
approval_level({"type": "api_call", "request": {"method": "POST", "path": "/wp-content/themes/other/api/",
                "encoding": "form", "body": {"action": "search", "keywords": "{{keywords}}"}}},
               None, read_posts, "https://laptops.example/")
# ("none", "")
```

`read_post_call(request, read_posts, site_url)` makes the request as the loader sends it and asks
`is_read_post`, the rule of the scanner, the explorer and `webmcp-forge-try`. It was `plain_read` of
`webmcp-forge-replay` (#749), which now calls it, so the replay and the approval rule are one rule. Each
input is a probe, a text of zeros longer than every value of the list, so an input never fills the listed
field; a fixed value is written as JavaScript writes it (`true`, `1`, not `True`, `1.0`); a csrf field is
the probe too (its token is not known). It is a read only when the path has no placeholder (the agent
could send `{{theme}}` to another path) and no `#` (the loader would put the query after it), and the
body is flat; a body entry needs `encoding: "form"`. The same path with `action=submit` (the lead form),
`action={{action}}`, `?action=submit` in the query, a JSON body, a csrf field of the same name, or another
method: `agent`. A risk word still makes it `person`. `site_read_posts(site_map)` gives
`(read_posts, site_url)`: the drafter's `--permission` copy (`scan.read_posts`, in memory only; the
site-map schema has no such field) when there is one, also an empty one, so a newer record takes a grant
back; else the explorer's copy of the record (`scan.explorer.permission`, which keeps `read_posts`). No site map (`publish --allow-no-site-map`, a manifest alone): no
`read_posts`, so such a POST asks again. The loader needs no change: it asks for a plain POST only when the
manifest says `consequential`. Tests: `schema/tests/test_approval.py`.

Today `agent` and `person` both mean `consequential: true` and `requires_end_user_approval: true`. The
names are those of #173 (planned: the agent asks in chat for `agent`, a person's click for `person`).
`loader_asks_why` is a copy of the loader's `riskOfRequest` / `riskOfTool`; both run the same cases in
`loader-tests/fixtures/risk-cases.json` (`schema/tests/test_approval.py` and the loader's browser test), so
change it in both places together. The publisher imports it (`publish/tests/test_review.py` checks that).

### Input patterns that can freeze the page (#229)

Example: a tool's `input_schema` says `"code": {"type": "string", "pattern": "^(a+)+$"}`. The loader checks the agent's
`code` against it in the visitor's page, and against `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa!` (30 a's and a `!`) the browser's
regex engine needs about 2^30 steps: the page is frozen meanwhile, and a regex cannot be stopped halfway.

`webmcp_forge_schema.patterns.risky_pattern(source)` says whether a pattern has such a shape. A group that repeats (`+`,
`*`, `{2,}`, `{3}`) is risky when:

- its top level is a choice: `(a|ab)+` gives `"choice"`;
- it holds a part whose count can vary (`+`, `*`, `?`, `{1,3}`, or a group with a choice in it): `(a+)+`,
  `(\w+\s?)*`, `(.*a){12}` give `"nested"`. Exception: the group starts or ends with one required plain character
  that no such part can match, so a text splits into rounds only one way: `([\w-]+\.)+` (e-mail domains),
  `(?:[0-9]{1,3}\.){3}` (IPv4) and `(\.[a-z]{2,})+` are fine.

A part it cannot read (a `\p{...}` class, a back-reference, a group inside) is taken as able to match any
character, so it errs on the side of "risky". Groups nested more than 50 deep (`MAX_GROUP_DEPTH`) are not read
at all and give `"deep"`: a reader that follows thousands of levels runs out of stack, and that must never make
a pattern look safe (anything else that goes wrong while reading counts as `"deep"` too). A pattern it cannot read gives `"unreadable"`:
the loader runs only what this check can read, so one with syntax it does not know is never run (it reads groups
with their own flags, `(?i:...)`, and follows unicode mode: a lone `{`, `}` or `]` cannot be read). Not caught: slow but not endless shapes (`\d+\d+$` on a very long text grows with the
square of its length).

`risky_patterns(input_schema)` lists `(path, pattern, reason)` for each risky pattern where the loader would run it:
the input itself (`input`), its `properties` (`address.street`) and `items` (`tags[]`), 8 levels deep.
`webmcp-forge-publish` refuses a manifest with one (`publish/README.md`), and the loader never runs one
(`loader-tests/README.md`, "Input check tests"). The cases both run are in `loader-tests/fixtures/pattern-cases.json`
(`schema/tests/test_patterns.py` and the loader's browser test), so change the rule in both places together.

### `auth`: the login pass (optional)

Some APIs want a login pass (a token) in a header. The manifest can say where the loader finds it and
how it shows it; a tool opts in with `request.auth: true`. Sites that need only the cookie need none of
this.

```json
"auth": {
  "token": {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "token"}},
  "send": {"header": "Authorization", "prefix": "Bearer "},
  "renew_on": [401],
  "extra_headers": [{"name": "X-Signature", "on_methods": ["POST"],
                     "value": {"from": "request", "method": "GET", "path": "/api/menu", "read": {"header": "X-Signature"}}}]
}
```

- `token` (and an extra header's `value`) is a **source**: `{"from": "request", ...}` (a `GET` or `POST`
  to a same-origin `path`, with an optional `csrf` block as in an `api_call`, a fixed `body` and
  `encoding`, and `read`: `{"json": "a.b"}` or `{"header": "X-Name"}`), or `{"from": "cookie" | "meta" |
  "local_storage" | "session_storage", "name": "...", "json": "a.b"}` (`json` only when the value is JSON).
- `send` is `{"header": ..., "prefix": ...}`; the prefix is plain printable ASCII (at most 32 characters; no line break, NUL or non-ASCII letter, which no header value can hold).
- `renew_on` (statuses 400 to 599, default `[401]`) says when the pass is dead: the loader reads a new one
  and repeats the request once. `send_to` lists other origins that may get the pass (each must also be in
  `origins` or `endpoint_allowlist`); without it only the page's origin does. (The agent does not draft a login pass for a tool on a sister host yet: planned.)
- `extra_headers` (at most 8) are more headers a site wants, read by their own source and sent only on
  `on_methods` (default `POST`, `PUT`, `PATCH`, `DELETE`).
- A tool opts in with `"auth": true` inside its `api_call` request. Only `api_call` tools can.

The schema checks the shape only: header names are real tokens and the prefix is printable ASCII. The
drafter's validator (`webmcp_forge_drafter/validate/auth.py`, `_auth_errors`) also refuses a reserved header name
(`Cookie`, `Host`, `Content-Type` ...; `Authorization` only as `send.header`), a placeholder in a pass
request's body, a `send_to` that the manifest does not allow, `request.auth` without an `auth` block, and an
`auth` block that no tool uses. A draft's `auth` must also cite `auth_evidence` (next section).
Example: `examples/manifest.auth.json`; tests: `tests/test_auth_schema.py`. Design and safety rules:
an internal note (not in this repo).

### `auth_evidence`: why the `auth` block is believed (optional, scan-result only)

A draft that has a manifest `auth` block says where it got it. One item for each header the block
sends (`send.header` and every extra header), pointing at the site-map's `auth_facts`:

```json
"auth_evidence": [
  {"header": "authorization", "source_request_ids": ["r3"], "protected_request_ids": ["r4", "r5"], "confidence": 0.9},
  {"header": "x-gf-signature", "source_request_ids": ["r4"], "protected_request_ids": ["r5"], "confidence": 0.7}
]
```

- `header`: lowercase; the `auth_facts` entry it rests on. `source_request_ids`: the requests the pass
  was read from (the fact's `sources[].request_id` of the source the manifest reads; `[]` only when that source has no request id: a cookie, meta tag or storage, or a request the scanner did not keep).
  `protected_request_ids`: requests that sent the header (the fact's `request_ids`; at least one).
  `confidence`: 0 to 1. No other keys, so a `value` makes the draft invalid. Names and ids only.
- The drafter's validator (`_auth_evidence_errors`) requires it when `auth` exists and checks it against the
  site-map: one item per sent header, none twice or for a header the block does not send, the header is in
  `auth_facts`, every id is a real request that the fact lists, and the manifest's source (method, path
  and `read`, or cookie/meta/storage name) is one of the fact's sources; `source_request_ids` must cite that source's request when it has one.
  **Migration:** a draft that has `auth` but no `auth_evidence` now fails the check; add the evidence. A person still checks the token
  endpoint, prefix, CSRF, signature headers, renewal and allowed origins.

### Units: each distinct thing once

```python
from webmcp_forge_schema.units import build_units

for unit in build_units(site_map):
    print(unit.id, unit.kind, unit.label)   # u5 request POST /api/cart/items
```

The scanner records every occurrence: the golden newsletter form is on 54 pages, so it is 54
forms. A **unit** is one distinct thing that could become a tool, with all its occurrence ids kept
(`request_ids`, `form_ids`, `action_ids`, `page_ids`, `bundle_paths`). The site-map is not changed.
On golden: 59 pages, 81 forms, 1,809 actions and 77 requests give 67 units.

| `kind` | One unit per ... | Also holds |
|---|---|---|
| `request` | method + path template (`POST /api/cart/items`, recorded 20 times), plus its GraphQL operations (#523: `POST /graphql (query Search)` and `POST /graphql (mutation cartLinesAdd)` are two units; `?` is an unknown name or type), plus its form body's one `action` (`POST /wp-admin/admin-ajax.php (action=shop_compare)`: one path, many actions), or one endpoint family (below) | the forms it is the submit of and the controls that sent it (`triggered_by`, see "A form and its submit" below), and the script paths that name it |
| `form` | a form shape (`form_key`: kind, method, native, risk, action, field names and types) with no recorded submit; the copies of one form that each post to their own page share a unit (below) | |
| `js_only` | a `bundle_endpoints` path (query dropped) that matches no recorded route | |
| `action` | a control (`action_key`) that sent no request but changed the page, navigated, or is risky and was not pressed (a Pay button) | |

- `action_key` is role + text with numbers made one token (`Details 17` -> `details #`) + risk +
  where the click led + which endpoints it called. The selector is left out on purpose: per-item
  buttons ("Add" on 20 dishes, "Details 1..300" on `/lab/big-table`) differ only in their selector.
  Good: 465 action rows become 68. Bad: two different buttons with the same text, risk and effect
  fold together (an Edit button for shipping and one for billing). Every id is kept, and the
  agent's `list_actions` lists each different `css_selector` of a folded row (`css_selectors`), so
  neither one is lost.
- Not units: links (pages are found through them), controls with no `css_selector` (no tool can
  use them), and buttons whose click changed nothing.
- `bundle_route_matches(path, route)`: the query is dropped; the same templated path matches
  (also a route recorded with its trailing `/`); a trailing `/` also matches the route without it (`/api/reviews/` -> `/api/reviews`) or the route with one more `{id}` segment
  (`/api/v2/menu/` -> `/api/v2/menu/{id}`), because scripts build URLs as `"/api/v2/menu/" + id`.
- **One form on sister pages is one unit (#240).** Example: a shop's filter form `#Facets` on
  `/collections/sofas` and `/collections/beds` sends to its own page, with other brands (and some
  extra filters) on each page, so `form_key` sees two forms. `build_units` puts them in one `form`
  unit (`_copy_keys`) when they have the same `css_selector`, native, risk, kind and methods, each
  sends to its own page (`action` and `own_action`: the same host and path as the page), and the pages
  differ only in their last segment, not the first (`/sofas` and `/beds` stay apart). On demostore:
  196 units became 67 (the 132 filter, sort and clear units became 3); on the job board the 27 job
  application forms became one (31 units became 5); golden stays at 67. Good: one model call sees
  every copy and writes one tool. Bad: a unit can now hold several form shapes; the agent's coverage
  check still looks at each shape.
- **One form that posts to its own page is one unit on any page (#17).** Example: a callback form in the
  footer has no `action`, so the scanner writes each page's own URL there: `/` on the home page and
  `/sales/` on the sales page. `form_key` holds the action, so it sees another form on each page.
  `build_units` puts the copies in one `form` unit (`_copy_keys`) when each sends to its own page and they
  have the same `css_selector`, `heading`, fields, kind, native, risk and methods. Another route, or
  another query than the page's (`?step=2`), keeps a form apart. (The sister-page rule above does not look
  at the heading or the query.) A form that is a copy of two units joins them into one. On a real site with 372 forms, 185 form
  units became 34. Good: one model call writes one tool. Bad: a form whose heading changes from page to
  page is still one unit for each heading. `form_key` itself did not change, so `list_forms` still has a
  row for each action and the coverage check still looks at each copy.
- **An endpoint family is one unit (#372).** Example: Lakeside calls
  `GET /api/orgUnit/museum/he`, `.../gallery/he`, `.../sports/he` and 19 more. `path_template`
  makes `{id}` only from numbers and hashes, so each word was a unit of its own, and the drafter wrote
  22 tools that do the same call. `request_families(site_map)` finds a family: 3 or more routes
  (`FAMILY_MIN`) with the same method and host, paths that differ in one segment, answers with the
  same top keys (`inferred_schema.response` is an object with the same `properties`), and two names
  before that segment (not a placeholder, not only a language code: `/api/{x}` would join
  `/api/Session` with `/api/Minutes`). Every recorded route of that method and host that
  fits the family must be in it (other placeholders read alike: `{id2}` is `{id}`): a sibling with another answer (`/api/room/voucher` next to
  `/api/room/single`), with an answer that is not an object, or in a bigger family keeps the family apart, because
  the family's route would reach it too. Families are tried biggest first (then in a fixed order).
  The family's route has `{id}` in that segment (`GET /api/orgUnit/{id}/he`; a file ending
  all values share stays: `{id}.json`). `build_units` makes one `request` unit with that label and
  puts the values it saw, decoded, in `path_values` (`["museum", "gallery", ...]`; for `{id}.json`
  the part before the ending). A script path of one member (`/api/room/single`) goes to the family's
  unit. The drafter's validator accepts an `api_call` on the family route too (drafter README, "The
  validator"). On run 5 of Lakeside: 100 units became 74 (three families: 22 org units, 3
  parks, 4 boards). **An answer the site map does not hold (#542)** (a 2xx with no
  `inferred_schema.response`: the body was not read, or the scanner shortened a repeated read, #369,
  `sample_of`) is no other answer. A route keeps the keys of its recorded answers, and a route with
  none joins the family it fits but does not count toward the 3 (or 2) routes a family needs.
  Example: Lakeside run 11 (100 pages) had 26 event routes with one set of keys, but one of them
  was loaded twice and the second answer was not recorded; before #542 that one request kept all of
  them apart, and the drafter wrote 22 tools for single events. The board family `/api/EventBoard//event-boards/{id}` (the empty segment is
  in the city's own URL) fell apart the same way: a second load of `makers` and of `seniors` had no
  recorded answer. An error
  with no answer (a 404), a request that was not sent (status 0), a recorded answer that is not
  JSON (a `response_sample` but no schema: an HTML sign-in page) and an unrecorded route with a
  logout or delete verb in its path (`get_verb_risk`: `/api/room/logout`, `/cancel`) still keep the
  family apart, so such a value never becomes one of the family's. Only recorded routes prove that
  a segment varies (an unrecorded `/api/unit/alpha/en` next to `/api/unit/{alpha,beta,gamma}/he`
  makes no two-segment family).
  Good: more pages no longer break a family. Bad: a sibling whose answer was never recorded and
  that is really another endpoint is joined too; its value is in the unit's `path_values`, which the agent and the reviewer see.
  Paths that differ in two segments are joined since #477 (next item). Good:
  one call writes one tool with the name as an input, and fewer units cost fewer tokens. Bad: two
  different endpoints whose answers have the same keys (a CMS that answers every page the same
  way) can become one unit; the two names before the segment keep the widest case out.
- **Two requests are a family when their pages name them (#460).** Example: Lakeside has only two
  profiles, `GET /api/People/he/anna-green` and `.../danbrook`, and every CMS page
  of the site answers with the same top keys, so two routes alone are weak proof. They are a family
  (`FAMILY_MIN_NAMED`, 2) when the page that loaded each request (`triggered_by: page_load:pN`) has
  each varying value as a segment of its URL (`/profiles/anna-green`), compared decoded and
  in lower case (`_named_by_pages`; the path is split before it is decoded, so `%2F` is no segment). All other rules above hold. A request that a click or a form sent
  is not proof. On run 9 of Lakeside this makes three more families: profiles, profile boards and
  event boards. Good: a family needs no third member when the pages show the names. Bad: two
  different endpoints that both take the name of their page are joined too.
- **Requests a page sends to its own path, on sibling pages (#592).** Example: on demostore.example.com
  the sort form of each collection page sends `GET /collections/garden-lamps?section_id=...&sort_by=...`
  to the page's own path, and the answer is HTML (a section of the page). The rules above never join
  them (one name before the segment, no object answer), and the drafter wrote one sort tool for each
  of 34 collections. `_page_families` runs after the rules above, on the requests they left: requests
  to the very path of a page the scan opened, on 2 or more such pages (`FAMILY_MIN_NAMED`) that differ
  in one word segment (not the first one, under a name that is not only a language code, read
  decoded), same method and host. The family's route must reach no other route of that method and
  host, as above. Its route has `{id}` there (`/collections/{id}`, so the path input is
  `collectionsid`). Never when a member path has a logout or delete word (`get_verb_risk`: `/cart/view`
  and `/cart/delete` stay apart, so no tool reaches the delete page with no approval), and only the
  requests of the group's own host are members. A bare page read is no request, so `/account/orders` and `/account/wishlist` are
  not joined. Checked on 21 real site maps of `out/`: only demostore run 1 changes (38 requests, one
  family); golden, silver and Lakeside keep their families. Tests: the `#592` tests in
  `drafter/tests/test_same_request_tools.py`.
- **A family can differ in two segments (#477).** Example: Lakeside calls
  `GET /api/TextPage/department-finance/text-pages/tax-header`,
  `.../department-health/text-pages/clinics` and 12 more. The same rules hold, with two
  segments that vary instead of one: the same two places for every member, each place with two or
  more values (else it is a one-segment family), and two names before the first place
  (`/api/{x}/he/{y}` is not joined). The route gets `{id}` and `{id2}`
  (`GET /api/TextPage/{id}/text-pages/{id2}`), and each `path_values` entry is the pair
  `"department-finance / tax-header"`. A two-segment family takes in a one-segment family its route
  reaches: `/api/orgUnit/{id}/he/section/parks` (6 calls) is part of
  `/api/orgUnit/{id}/he/section/{id2}` (15 calls). On a tie of size, one segment is tried first
  (`/api/room/a/x/{id}` wins over `/api/room/{id}/{id2}/common` when both have 3 routes).
  The family's route must also reach no other route of that method and host, through a placeholder
  on either side: members with a hash at a fixed place (`/api/room/single/{id}/sea`) and
  `/api/room/voucher/fixed/now` with another answer stay apart (this holds for one-segment families
  too). The route may have other placeholders; `path_values` gives the varying parts only, in path
  order. Run 5 of Lakeside (explorer site map): 74 units became 55 (four families: 28 org units, 15
  org units with a parent, 14 content pages, 6 boards). Not joined: paths that differ in three
  segments or more, and `/api/TextPage/parks/articles/...` (another fixed segment). Good: one tool
  for 14 content pages. Bad: the reach is wider, so a second varying place gives an unknown page one
  more way in; the rule that every fitting route must be a member is the guard.
- Ids are `u1`, `u2`, ... in a fixed order: requests, forms, script-only paths, controls.

**A form and its submit.** Example: on Silver Desk `/contact-sales`, the form `f8` posts to
`/contact-sales`. Picking a region makes the page call `GET /api/sales/offices` (`r3`,
`triggered_by: form:f8`) to fill the office list. `r3` is not the form's submit, so:

```
u2  request  GET /api/sales/offices   request_ids [r3]  form_ids []    page_ids [p7]
u5  form     form f8 (name, email, ...)                 form_ids [f8]  page_ids [p7]
```

A request with `triggered_by: form:<id>` takes the form (all its copies) into its unit only when it
is that form's submit (`is_recorded_submit`).

**When the form has `submit_request_ids`** (the scanner wrote down which requests its submit sent),
that list decides, for every kind of form (JS forms too): the request is the submit if and only if
its id is on the list **and**, when the form declares a `method`, the request has that method (any
case, `method_fits`). An empty list (a native post, a page load) means none of the form's requests
is its submit. No guessing from the path.

Why the method rule: the list holds everything the submit set off before the page settled, so a
read that follows the write is on it too. Golden's review form `f48` (`method: post`) lists
`r40 POST /api/reviews` and `r41 GET /api/reviews` (the page reloads the reviews after the POST);
only `r40` takes `f48`. A form with no declared method (a JS form) takes every listed request.
Limit: a form that declares `POST` but whose script really submits with a `GET` would be missed
(its GET does not take the form, which then gets its own `form` unit).

**Without the list** (a site-map from before the field, or a form the scanner never submitted) the
rule guesses from the method and the action (`is_form_submit`, `form_submit_target`), exactly as
before. The form's `action` is first read against its page's URL (`urljoin`), so a relative action
(`../api/waitlist`) and a query-only one (`?step=2`) work too.

- The form has a `method` and an `action`: the request has the same method (any letter case), the
  same origin, and its `path_template` equals the action's path template (query dropped; so
  `/api/orders/12/notes` matches `POST /api/orders/{id}/notes`). An action on another host
  (`https://other.example/api/waitlist`) never takes a request of the site. A request with no
  `url` is taken to be on the page's origin.
- The action is the form's own page: the same origin and the same path **as written** (a native
  form's empty or missing `action` attribute is this too: the scanner writes the page URL). Its
  script may send it anywhere, so any request with the **same method** to that origin counts. A
  `POST` form's `POST /api/contact` is its submit; its `GET /api/offices` is not. A form on
  `/jobs/12` that posts to `/jobs/13` is not "its own page" (same template, other page).
- No `method` (the scanner records only an explicit method attribute) or no `action` (a form-less
  JS group, `native: false`): its script may send anything, so any request it sets off is its
  submit, as before (golden gift cards: `POST /graphql`).

A request that is not the submit keeps the form's pages in `page_ids` (context), but not its
`form_ids`, and the form gets its own `form` unit. On the golden scan of 2026-10-30 the only change
is `GET /api/reviews`: it no longer holds the review form `f48`, which stays with its submit
`POST /api/reviews`.

Good: a helper request with another method or path no longer hides a form that declares where it
posts. Limits of the guess (only for site-maps without `submit_request_ids`; a form can still be
grouped with a request that is not its submit):

- A form on its own page joins any request of its method: a `GET` search box on its page still
  joins a `GET` autocomplete call it sets off.
- A JS form (no method or no action) joins every request it sets off.

The scanner now records the submit's own requests (`submit_request_ids`, see above), so a new scan
does not need the guess for any form it submitted. On the golden scan of 2026-10-31 (16 forms
submitted, 68 units) the units are the same as with the guess: `f48` stays with `POST /api/reviews`
only (the reload `GET /api/reviews` is on its list but has another method). Silver: no unit
changed; `f8`'s list is empty, so `GET /api/sales/offices` stays without it.

The agent's coverage check does not trust the grouping alone: every form, wherever it is, needs a
tool that can submit it or a skip (see the drafter README, "The validator", Coverage).

The agent's `list_forms` and `list_actions` group with the same `form_key` and `action_key`; one form
unit can hold several `list_forms` rows (the copies of an own-page form, above). Users: the agent's coverage check (every unit has a tool or a
skip; a `form` unit needs a tool that can submit it, see the drafter README, "The validator") and its
unit flow, see an internal note (not in this repo).
Tests: `tests/test_units.py`.

### CSRF token names

```python
from webmcp_forge_schema.csrf import CSRF_NAME

bool(CSRF_NAME.search("XSRF-TOKEN"))   # True
bool(CSRF_NAME.search("_token"))       # True (only as the whole name)
bool(CSRF_NAME.search("token_count"))  # False
```

The **scanner** uses it to fill the site-map's `csrf_sources` (cookie, meta and hidden-input
names); the **agent** uses the same pattern so both agree on which names hold a CSRF token
(`base_tool` drops a body field with such a name from the tool inputs, and the validator rejects
a tool input, body key or `{{placeholder}}` with such a name).

## Changing a schema

A schema change touches more than one place. Do all of these in the same change:

1. Edit the `.schema.json` file.
2. Update the examples so they still validate, and add a test for the new rule
   (good value accepted, bad value rejected).
3. Mirror it in the agent's pydantic models (`drafter/src/webmcp_forge_drafter/models.py`).
   A test checks that the models round-trip the examples exactly.
4. If it is a **manifest** change, check `loader/webmcp-forge-loader.js`
   and the "today's published manifest still validates" test.
5. Update this README and the scanner or drafter README if their behaviour changed.

Only add **optional** fields where you can. A required field breaks every old file.

## Tests

```bash
uv run pytest schema -q
```

## To do: found by the first full end-to-end run (2026-10-18)

Short story. The golden order API needs a login pass, but the draft had no `auth` block, so those tools answered 401. To let the drafter draft one safely, the draft needs a place for the evidence.

A Codex review (`gpt-6.1-sol`) of the first full run found these. Each item was checked against the code unless it says "check first". **None of this is built.**

| Priority | What | Why it matters |
|---|---|---|
| done | **Auth evidence in the draft** (#45): `auth_evidence`, see above. The agent does not write it yet (#46). | |
| low | Check first: the main request paragraph may say no other keys are allowed while `request.auth` and `manifest.auth` exist. If so, add both to the field list and link the auth example. | The README must match the schema. |

## The old name in saved files

Example: a site map from October has `kind: "webmcp.site_map"`. It is still read.

The project was named webMCP until 2026-11-14, and each `kind` started with `webmcp.`. The tools now write `webmcp-forge.site_map`, `webmcp-forge.scan_result`, `webmcp-forge.run` and `webmcp-forge.golden_control_snapshot`. They also read the old `webmcp.` kinds, so a saved file keeps its bytes (the rescan hash and the owner's sign-off depend on them). For the same reason the drift check and `webmcp-forge-replay` also know a loader with the old name on a page (`webmcp-loader.js`, `window.__webmcpLoaderLoaded`).
