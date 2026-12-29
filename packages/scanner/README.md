# webmcp-forge-scanner

Crawls a website with a real browser (Playwright) and writes `site-map.json`: a plain,
structured record of what the site has.

It does **no AI** and makes **no decisions about tools**. Same site in, same notes out.
The drafter reads these notes later.

## Start here

A one-page map of this long README.

```bash
uv run webmcp-forge-scan http://localhost:8090 --site-id golden     # a localhost site needs no permission file
# -> out/golden/site-map.json
```

- **No AI.** It opens the pages in Chromium and writes down pages, forms, buttons and the requests they send. It never
  decides about tools; the drafter does that later.
- **A real site** needs the owner's permission file (`--permission`), and anything that sends a write needs
  `"scope": "write"` in it: [Usage](#usage), [Safety rules](#safety-rules), [Scanning a real site](#scanning-a-real-site).
- **What a site map holds:** [What it records](#what-it-records). **How a scan moves through a site:**
  [How a scan works](#how-a-scan-works).
- **The options that press buttons or send forms** (`--allow-mutations`, `--dry-press`, `--dry-auth`,
  `--dry-run-irreversible`, `--probe-limits`, `--retry-rejected`, `--fill-dependent`): one section each, from
  [The fake values](#the-fake-values---allow-mutations) on.
- **Each file:** [What is in `src/webmcp_forge_scanner/`](#what-is-in-srcwebmcp_forge_scanner). **Tests:** [Tests](#tests).
  **Changing it:** [Changing the scanner](#changing-the-scanner). **Limits we accept:**
  [Known limits](#known-limits-accepted-not-fixed).

## What it records

| Section | What is in it |
|---|---|
| `pages` | Each page: URL, route template (`/product/{id}`), title, headings, short text, links, its HTTP status (`status`) and its frame headers (`frame_policy`, see "Frame headers") |
| `forms` | Each form (native `<form>` or a JS-driven group of inputs): fields, constraints, labels, risk, and the requests its submit sent (`submit_request_ids`). The same form in every product card of a page is written once, with a count (`repeated`, see "Repeated card forms"). A choice of radios: two or more radios of one name in no form and with no button near them (a filter that changes a list when one is picked, such as the region of a branch list: North, Center, South) are one loose form with no submit (`native` false, `method`, `action` and `submit_selector` null) around them, its one field the group with each radio's value in `options`. Its risk is a script form's (`mutating`): a change handler may post (a saved setting), and the scan can not see that without choosing, so a tool on it may not say `readOnlyHint` true (the drafter's evidence for a read is the explorer's recorded requests). Radios with one value twice (no `value` at all: each is `on`) can not be told apart by value, so they stay actions (`test_radios_with_no_value_stay_actions`). Its field's `css_selector` is the group's, `[name="region"]`, when that finds exactly the group's own radios, by their DOM paths (`_group_css`, `_GROUP_JS`, the same proof `_MATCHES_EXACTLY_JS` makes for boxes): the loader chooses a radio by value among the radios its selector finds, so a DOM tool's `select` step can choose any region. Without a form or a button, a tool that fills the field covers the form (the drafter's coverage needs no submit for a form with no CSS submit control). Test `test_a_radio_in_no_form_and_no_group_is_an_action`. Limit: a radio group of a real form keeps its first radio's selector (a DOM tool's `select` on it can choose only that radio; a form tool fills the group by name) |
| `actions` | Each clickable control: stable selector (and up to 3 fallback selectors, see "Fallback selectors"), text, risk, whether it was clicked, and what happened. A lone radio or checkbox in no form and with no button near it is an action too, so a tool can click it (test `test_a_lone_radio_or_box_in_no_form_is_an_action`). Limit: radios told apart only by `value` or `data-*` (no label, no id) get no unique selector yet, and the action's text is the input's value, not its `<label>` |
| `requests` | The site's own API calls seen while browsing, each linked to what caused it. Reads sent to another host of the same site count too (`url` has the host, see "Safety rules"); a GET that one step (a page load, a click, a submit) sent again with the same answer is kept once. A GraphQL call also names its operation (`graphql`, see "GraphQL calls") |
| `bundle_endpoints` | API paths found in the site's JavaScript: quoted `/api/...` paths, and the address templates that match a recorded route (see "Hints from the app's script") |
| `bundle_templates` | The other address templates of the app's script (`/api/EventBoard/{id}/search`, a full URL on another host of the site), hints only (#371) |
| `bundle_routes` | The route patterns of the app's router table (`events/:slug`), hints only (#371) |
| `site_tools` | The WebMCP tools the site registers itself (name, description, input schema, first page), recorded with a stub `document.modelContext` that never runs one (see "The site's own WebMCP tools") |
| `not_explored` | Everything skipped, with the reason (`irreversible`, `auth`, `off_origin`, caps, ...) |
| `csrf_sources` | Where the site keeps its CSRF token, **by name only** (see below) |
| `auth_facts` | Which secret headers the API calls sent and where the page got each value, **names only** (see "Auth facts") |

`scan.code` is `{"commit": "<git sha>", "dirty": false}`: which checkout ran the scan (nulls when it is not a git checkout, #341); `webmcp-forge-run` shows it in the Scan box. `--rescan` keeps the map's own stamp.

`scan.options` (inside the `scan` block, next to `limits`) records which opt-in flags the run used:
`{"probe_limits": false, "dry_run_irreversible": false, "dry_press": false, "dry_auth": false, "fill_dependent": true,
"retry_rejected": false, "login": false}` for a run with `--fill-dependent`. The scanner always writes all
seven (`--probe-limits`, `--dry-run-irreversible`, `--dry-press`, `--dry-auth`, `--fill-dependent`, `--retry-rejected`, and
`login`: true when it logged in with `--login-user`). A golden trap can then say it needs a flag, and is `n/a` on a run without it.

`csrf_sources` lists one entry per `(from, name)` with the pages it was seen on, for example
`{"from": "cookie", "name": "XSRF-TOKEN", "page_ids": ["p1", "p3"]}`. On every page it visits the
scanner looks at three places:

- `cookie`: cookies that page script can read (`document.cookie`, so HttpOnly cookies are left
  out), read through Playwright's `context.cookies(page_url)`;
- `meta`: `<meta name="...">` tags;
- `input`: `<input type="hidden" name="...">` fields.

A name counts when it matches `webmcp_forge_schema.csrf.CSRF_NAME` (any case): it contains `csrf`,
`xsrf`, `authenticity_token` or `__requestverificationtoken`, or is exactly `_token`. So
`csrf-token`, `XSRF-TOKEN`, `csrfmiddlewaretoken`, `authenticity_token`, `_token` and
`__RequestVerificationToken` count; `token_count` and `my_token` do not. The token **value**
(the cookie value, the meta `content`, the input `value`) is never read into the site-map.
The list is empty when nothing matched. The drafter uses the same rule.

## GraphQL calls (`graphql`, #496)

Example: a Shopify shop sends a product search and an "add to cart" to the same address,
`POST /api/2024-01/graphql.json`. Only the body tells them apart. The scanner writes this on each such request:

```json
"graphql": [{"operation_name": "cartLinesAdd", "operation_type": "mutation"}]
```

- `operation_name` is the body's `operationName`. Without it, it is the name in the query text
  (`query ProductSearch { ... }`). It is `null` for an anonymous query (`{ shop { name } }`), for a name
  that is not a GraphQL name (letters, digits and `_`, at most 128 characters), and for a name that looks like
  a secret (the scanner's `looks_secret`, see below). After a login it is also `null` when it holds the username or another
  login value (`scrub_login`, with its own limits: the username only as a whole word of 4 or more characters, a
  cookie value of 6 or more), and in the explorer when it holds a value the agent typed (`TypedValues.scrub_item`,
  values of 3 or more characters). The secret check runs only on a name with a digit (`sk_live_AbCd1234...` goes),
  so a long camelCase name such as `getProductRecommendationsForCart` is kept.
- `operation_type` is `query`, `mutation` or `subscription`. It is `null` for a persisted query (the body
  sends a name or only a hash in `extensions.persistedQuery`, no query text), and when the text does not
  define the given name.
- A batch (a JSON list of calls) gives one entry for each call, in order, at most 20.
- The scanner reads the **whole** body, before the 2000-character cut of `request_body_sample`. A long
  Shopify query still gives its name.
- It reads a JSON body (`query`, `operationName`), an `application/graphql` body (the query text itself) and
  a GET's URL query (`?query=...&operationName=...`).
- A word in a string, a block string (`\"""` inside it is text), a comment, an argument or a selection is never
  an operation, so `search(text: "mutation X")` is still a query. White space, commas, the BOM and comments (to a
  CR or an LF) are blanks, also between `mutation` and its name.
- The query text and the variables are never written here (the sample keeps its usual redaction).
- A request that is not GraphQL has no `graphql` key. The text must look like a GraphQL document: between two
  definitions only `query`, `mutation`, `subscription`, `fragment` or `{` may come, and a selection set starts
  with a field name or `...`. So `{"query": "red shoes"}`, `{"query": "red shoes { size: 42 }"}` and
  `{"query": "{\"color\": \"red\"}"}` (REST searches) are not GraphQL. A name with no query text counts only
  with a persisted query (`extensions.persistedQuery`).

The code is `graphql.py` (`graphql_operations`), called by `NetworkRecorder._item` in `capture.py`. The explorer
uses the same recorder, so its site maps get the field too. The agent's `list_requests` gives one row for each
operation list of a path: a request with one call gives one row for each operation, and a batch is one row with
its whole list (see the drafter README). The unit flow and the coverage check still group by method and path
(planned).

## Auth facts

Short story. Golden's order page calls `POST /api/session`, gets `{"token": "eyJ..."}` and then
calls `GET /api/v2/menu` with `Authorization: Bearer eyJ...`. The call answers `200`. Without auth
facts it looks public: `auth_required` is only `true` after a `401` or `403`, and secret headers
are dropped from `request_headers`, name and all. Now the site-map says:

```json
"auth_facts": [
  {"header": "authorization", "role": "pass", "prefix": "Bearer ",
   "sources": [
     {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "token"}, "request_id": "r3"},
     {"from": "session_storage", "name": "gf_order_session", "json": "token"}],
   "request_ids": ["r4", "r9"], "statuses": [200], "sent_to": ["http://localhost:8090"]}
]
```

and the menu request itself has `"secret_headers": ["authorization"]` and
`"sent_cookies": ["gf_csrf", "gf_session"]`. **No value is ever written**, not even a piece of one.

What each field means:

| Field | Meaning |
|---|---|
| `header` | the header name, lowercase; one entry per name |
| `role` | from the name: `csrf` (has `csrf`/`xsrf`), else `signature` (has `signature`), else `pass` (`authorization`, or has `auth`, `token`, `bearer`, `session`, `jwt`, `api-key`), else `other` |
| `prefix` | the scheme split off the value (`Bearer `, `Token `, `Basic `, `JWT `, case as sent); left out when there is none; the most common one when requests differ |
| `sources` | every place the value was found, in the shapes the manifest's `auth_source` uses (`request` with `read.json` or `read.header`; `cookie`, `meta`, `local_storage`, `session_storage` with an optional `json` path inside a stored JSON value). **`[]` means unknown.** Two or more mean "one of these": the agent and the reviewer choose. At most 5; `sources_truncated: true` when more matched |
| `request_ids` / `statuses` / `sent_to` | the requests that sent the header, their answer statuses (`0` = a dry-run write that was not sent) and the origins they went to; they help pick `request.auth`, `renew_on` and `send_to` |

Per request, `secret_headers` lists the names of the secret headers it sent (`cookie` aside) and
`sent_cookies` the names of the cookies in its `Cookie` header. Both are left out when empty.
`auth_required` keeps its old meaning (a `401`/`403` was seen).

How it works (`authfacts.py`, an `AuthTracker` owned by the recorder in `capture.py`):

1. **A value book, in memory only.** Values of 8 to 16384 characters are noted with where they
   were seen: every string in a JSON API answer (with its dotted path, `data.items.0.key`), every
   non-standard API answer header (not `content-type`, `date`, `etag`, ...), and, each time the
   crawler collects requests (`take_requests`: after a page load and after each click or form
   step), the page's cookies that script can read (not HttpOnly), its `<meta name>` contents and
   its `localStorage` / `sessionStorage` entries (a JSON value is searched inside too).
2. **Held header values, in memory only.** When a request is recorded, the values of the headers
   that `is_sensitive_header` drops are held, with the request id, status and origin.
3. **Matched at the end of the crawl.** Each held value is looked up exactly (with and without its
   prefix). Then the book and the held values are cleared. Only names, paths, ids, statuses and
   origins reach `CrawlResult.auth_facts`. Requests that were not kept in the site-map are ignored,
   and a source's `request_id` is left out when that request was not kept.

Matching waits for the end because request events run inside a Playwright callback, where
`page.evaluate` must not be called, and because a page may store a value after the request that used it.

Limits (honest doubt, not wrong answers):

- Only headers that are already secret by name are traced; a pass in a header with a harmless
  name is not.
- A value the page changes before sending (reversed, hashed, signed) gets `sources: []`.
- A value shorter than 8 characters is never matched (`1` or `true` would match by chance).
- An HttpOnly cookie is never a source: page script (and so the loader) cannot read it.
- Cookie values are never held; only cookie names are recorded per request. A `Cookie` piece
  without `=` is a bare value, so it is not taken as a name.
- A source whose name or path contains the value itself (a storage key, or a JSON key, that *is*
  the token) is dropped, so the value cannot leak through a name.
- A JSON key that is empty or has a dot is not walked (`a.b` would be read as `a` then `b`).
- A source or header name the schema would refuse (an empty or over-256-character name, a header
  name over 128 characters or with a character outside the HTTP token set) is dropped, so an odd
  page can never make the site-map invalid and stop the scan.
- Each value keeps at most 6 sources while scanning (5 are written, the 6th only sets
  `sources_truncated`), so an answer that repeats one value 5000 times stays fast.

Every action, form and form field has a `selector` (Playwright syntax; the crawler clicks with
it, and it may use `:has-text(` or `>> nth=`) and a `css_selector`. The `css_selector` is the
first candidate that is plain CSS (`is_pure_css`: no `:has-text(`, no `>>`, no `:nth-*`, not a
DOM path, and none of the other Playwright-only forms listed in
[`../schema`](../schema/README.md)) and matches exactly one element for
`document.querySelectorAll` (for an element in a shadow root, through the `>>>` steps, see "Inside a web component"
below). It is `null` when no such candidate exists, for example a button
identifiable only by its text. A form also has `submit_css_selector`, `null` when it has no
submit control or no unique plain-CSS selector for it.

**A submit hidden on page load (#292).** Example: a Shopify collection's "Remove all" link
(`#FacetFiltersPillsForm a`) shows only once a filter is set. On a fresh page a person cannot see it,
so a tool that clicks it always fails. When a native form's picked submit is hidden at load
(`checkVisibility`, the same test fields get for `shown`), the form gets `submit_shown: false`. The key
is left out when the submit is shown, when there is none, and for a JS-driven form (its submit is always
a visible button).

**A field hidden on page load.** Example: a chain-store site's contact popup (`[name="popupContactForm"]`) is
`display:none` until a button opens it. A tool that fills it on a fresh page fails ("hidden from people").
A field that is not a radio or a checkbox and is not on screen when the scanner reads the page (the same
`checkVisibility` test) gets `shown: false`. Radios and checkboxes are not judged: a styled one is often an
invisible real input under its label. The key is left out when the field is shown. Test:
`test_extract.py::test_a_field_in_a_closed_popup_is_not_shown`.

**A form's own method and action.** A native form's `method` and `action` come from the submit
button the scanner picked when that button has `formmethod` or `formaction` (they win over the
form). The form's own values are kept too, as `own_method` and `own_action`. Example:
`<form method="post" action="/pay">` with `<button formmethod="get" formaction="/preview">` is
`method: "get"`, `action: ".../preview"`, `own_method: "POST"`, `own_action: ".../pay"`. Both
matter because `form.requestSubmit()` with no button (as the loader submits a `declarative_form`)
sends the form's own pair. Both are `null` for a JS-driven form (no `<form>`).

They follow the browser's form submission rules, so they say what the browser really sends:

- `own_method` is upper case: `POST` for `method="post"`, `DIALOG` for `method="dialog"` (it only
  closes its `<dialog>` and sends no request), and `GET` for everything else: no `method`, an
  empty one, or a value that is not a form method (`method="put"` is sent as GET). Any case counts
  (`PoSt` is POST), but spaces are not trimmed (`" post "` is GET), as in the browser. `method` keeps the raw value (lower case, `null` when there is none) for risk.
- A missing, empty or blank (only spaces) `action` is the page's own URL (`document.URL`), not
  the `<base href>` URL. So on `/cart` with `<base href="/preview">`, `<form method="post">` sends
  POST /cart and records `own_action: ".../cart"`. Blank counts as empty because Chromium trims
  the spaces first (`action=" "` goes to /cart; the HTML spec would read it against `<base>`, so
  /preview). We follow Chromium, the browser the scanner and the loader run in. Any other action
  is trimmed and read against `<base>`, as Chromium does.
- A picked button's `formaction`, once it is there, replaces the form's action, even when it is
  empty or blank: then `action` is the page's own URL, not the form's. Example: on `/cart`,
  `<form method="post" action="/own">` with `<button formaction="">` records `action: ".../cart"`
  (the click sends POST /cart) and `own_action: ".../own"`. A button with no `formaction` uses the
  form's action. The words of both URLs still count for risk (`action_urls`).
- The crawler's live re-check of the form's address (`action_changed`, `_ACTION_ATTR_JS`) reads
  both the same way, so such a form is not seen as changed.

**Scoped submit selector.** A submit button known only by its text (`Save address` in a
`<fieldset>`, no id or name) has no plain-CSS selector of its own. When the form itself has a
`css_selector`, the scanner tries it as a prefix: `fieldset:has([name="street"]) button[type="submit"]`,
then `fieldset:has([name="street"]) button`. It is used only when the selector matches exactly one
element and that element is the submit control, and it is never positional (no `:nth-*`). If the
form holds two buttons the prefix is ambiguous and `submit_css_selector` stays `null`. A text-only
button that is not part of a form still gets a `null` `css_selector`. A consumer that cannot run
Playwright syntax uses only the `css_*` fields.

**Scoped field selector (#608).** A form field with no unique plain-CSS selector of its own (ticketshop's
ticket-quantity `<select>`, no id or name) gets the same prefix: `form:has(#wait-radio-new) select`, with the
same checks (exactly one element, that field, never positional). When the form has two lists, the field's name is
added: `[name="contact"] select[name="branch"]`. A radio group keeps the selector of its
first radio. Without a unique one, `css_selector` stays `null`. The fill loop's reading of a form
(`live_fields`) makes it again, from the page as it is then (`_scope_field_css`).

**Form heading (#608).** Each form records `heading`: a shown heading or `legend` inside it before its
first field, else the nearest shown `h1`-`h6`, `legend` or `[role=heading]` before it (up to 5 levels up),
at most 120 characters. It says what the form is for in words, for the drafter to name the tool. A hidden
heading, or one after the first field, is not read. Copies of one form in many cards (one per product)
are still merged into one form (`repeats.py` leaves `heading` out of the sameness; the first copy's stays).

**A form a person can use with no account is not a log-in form (#608).** Example: on a sold-out ticketshop show
the waitlist form has the fields `wait-login-email` and `wait-login-password` and a submit "התחבר" (log in),
because an existing customer can give a password. Its radio has the option "ללא משתמש רשום" (no registered
user). A form whose field names say log-in or sign-up, but with a radio or select option for people with
no account (`risk.has_guest_option`: guest, no account, without an account, without registering, ללא
משתמש רשום, ללא משתמש, ללא הרשמה, ללא חשבון, אורח; in an option's label or value), gets `kind_hint:
"unknown"`. A "new user" option is a sign-up, not a guest: such a form stays `login`. Its `risk`
stays `auth` (the password field), so a tool on it is consequential and never types the password (#607).
The heading alone never changes the kind: a log-in form under "Welcome back" stays `login`.
- Good: the drafter sees a waitlist, not a log-in form, and a real log-in form stays one. Bad: a waitlist
  with no such option stays `login`, so the drafter makes no tool for it.

The exact shape is defined in [`../schema`](../schema/README.md).

## Install

```bash
cd packages
uv sync
uv run playwright install chromium
```

## Usage

```bash
uv run webmcp-forge-scan <url> --site-id my-site [--allow-mutations] [--dry-run-irreversible] [--dry-press] [--dry-auth] [--probe-limits] \
    [--retry-rejected] [--fill-dependent] [--branch-lists N] [--branch-options N] [--max-pages N] [--max-depth N] [--max-actions-per-page N] [--page-delay-ms N] [--drawn-timeout-ms N] [--out DIR]     [--login-url URL --login-user NAME [--login-password-env VAR | --login-secret NAME]] [--permission FILE] [--ignore-robots]
```

- Output: `<out>/<site-id>/site-map.json` (default `--out out`).
- `--permission FILE`: the site owner's permission file (the "site record", see `schema/README.md`).
  A host other than `localhost`/`127.0.0.1` needs one that names the same site (exit 2 without it).
  A scan that sends or tries to send a write (`--allow-mutations`, `--dry-run-irreversible`,
  `--dry-press`, `--dry-auth`, `--probe-limits`, `--retry-rejected`) needs `"scope": "write"` in it; an old three-field file means
  read scope. The record's `never_touch` paths are never visited and never requested (the guard
  aborts them, links to them are not followed): they appear in `not_explored` as `never_touch`.
  Localhost needs no file; a file given for localhost is checked and used too. A start URL under a
  `never_touch` path is refused (exit 2) before anything is requested. The file is also the
  sign-off that `--ignore-robots` needs (see "robots.txt page rules" above). Beacons and keepalive fetches the
  page sends while it unloads, and WebSockets, are refused for those paths too. A login (`--login-*`)
  is allowed under read scope.
- `--never-touch PATH` (repeat for more, #446): a path the scan never loads or requests, as if it
  were in the permission file's `never_touch` list. Example: `--never-touch /request-form`
  keeps a city's request form out of the scan when the owner's file does not list it. It is added to
  the file's list for this scan only (the file is not changed, and the site map does not record it)
  and can never remove a path from it. Works without `--permission` too (localhost). A path starts
  with `/` and has no query, and it may not cover `/robots.txt` (that would skip its rules); exit 2
  otherwise. Not with `--rescan` (exit 2): put the path in the permission file there.
  Read scope on a host other than localhost also refuses every write (anything but GET, HEAD, OPTIONS) the page sends by itself, a start-up POST included (analytics pings, a queued order): they show up as blocked writes. A POST the permission file names in `read_posts` (#339, `is_read_post`: the exact path, on the site's origin or another host of the same site with the same scheme and port) is a read: it is sent (also to another host of the site, `_OriginGuard.read_post` and `sister_read`), also during a dry run, and recorded like any request. It is fetched without following redirects, like every request, and a redirect hop is decided again as its own request. It is still refused once writes are off after a failed clean-up (`writes_off`), and as a beacon or keepalive request (the in-page blocker does not read `read_posts`). An entry that names a body field (#712, `{"path": "/ajax", "body": {"action": "shop_compare"}}`, see `schema/README.md`) is matched against the request's own body (`post_text`, urlencoded or multipart), so `action=shop_compare` goes and `action=add_item_to_cart` to the same path is refused; a redirect hop is checked without the body (`_may_reach(..., hop=True)`), so a body entry never lets a hop go to a sister host. Tests: `tests/test_read_posts_scan.py` (also both actions to one path, #712). On localhost a page-load POST of the document being loaded is still let through and logged (`page_load_mutation`). A `keepalive` fetch with a `never_touch` list does not follow redirects (a redirect could land on a `never_touch` path, and a keepalive request is not routed). With a `never_touch` list no beacon is sent at all (a beacon's redirect cannot be checked).
- `--site-id` must match `^[a-z0-9][a-z0-9-]{0,62}$` as a whole. A trailing newline
  (`"abc\n"`) is refused with exit 2 before anything runs; it used to slip through and only
  failed at the end, with exit 4, after a full scan.
- Defaults: 50 pages, depth 3, 20 actions per page.
- `--page-delay-ms N` (default 500, 0 turns it off): the scanner waits this long before every page
  after the first, so a site that rate-limits is not hit in a burst (same idea as the explorer's
  `--action-delay-ms`, but it paces only the queue of page visits: redirects, the login, clicks,
  submits and reloads inside one page are not paced). A negative value exits 2. It is not recorded
  in the site-map. Localhost scans pay it too (about 25 s for 50 pages).
- **Rate limits (#275).** When a page answers `429 Too Many Requests` (or `503` with a `Retry-After`
  header), the scanner does not keep the error page. It waits `Retry-After` (seconds or a date, at
  most 30 s; 5 s when a 429 sends none or one it cannot read), loads the page once more, and records
  it if that works. If the site still says "too many requests", the page goes to `not_explored` as
  `{"reason": "error", "detail": "rate limited (HTTP 429)"}` and is not in `pages`. A `503` without
  `Retry-After` is an ordinary error page: it is recorded with `status: 503`. Only page visits are
  retried (not the reload before each action). For a site that rate-limits often, raise
  `--page-delay-ms`. Tests: `test_a_page_that_answers_429_once_is_loaded_again`,
  `test_a_page_that_stays_rate_limited_is_not_recorded` (`/busy-once`, `/busy-always`) and
  `test_rate_limit_wait_reads_retry_after` (fast).
  When that page was the one URL the scan kept for its route, the next URL of the same route takes
  its turn (#605, see "One page per route" below).
  The check before Chromium starts (one GET that only asks "does the site answer?") waits the same
  way when it gets a 429 or a 503 with `Retry-After` (`the site answered 429: waiting 5 s before the
  scan`), so the crawl's own load does not hit the site again at once (#289). When the start page
  still does not load, the error line says why the crawler gave up on it: `target unreachable (start
  page did not load: rate limited (HTTP 429))`, exit 3, nothing written. A rescan's `skipped` entry
  says the same (`the page did not load: rate limited (HTTP 429)`). Tests:
  `test_the_reachability_check_waits_for_a_rate_limit`, `test_a_start_page_that_did_not_load_says_why`
  (`tests/test_cli.py`), `test_a_rescan_whose_page_did_not_load_says_why` (`tests/test_rescan_merge.py`).
- The browser is Chromium in new headless mode (`chromium.launch(channel="chromium")`), the same
  mode the explorer's Chrome uses, not Playwright's old headless shell. Some sites (Shopify behind
  Cloudflare, ticket #162) refuse the old shell on the first page. `uv run playwright install
  chromium` provides it. The test browsers (`conftest.py` of the workspace, scanner, explorer,
  loader-tests and publisher) launch the same way. Whether new headless gets past a real Shopify
  site is **not verified yet** (live check pending). When it is run on a real site, the command is
  `uv run webmcp-forge-scan https://www.demostore.example.com --site-id demostore --max-pages 3`, and once
  #142 (the permission file) is merged it also needs `--permission FILE`.
- `--dry-run-irreversible`, `--dry-press`, `--dry-auth`, `--probe-limits`, `--retry-rejected` and `--fill-dependent`
  are off by default; see "Dry run of irreversible buttons", "Dry press in safe mode", "Dry log-in and
  sign-up", "Probing a
  limit", "Retrying a rejected submit" and "Filling a form round by round" below.
- `--branch-lists N` (1 to 10, default 3) and `--branch-options N` (1 to 20, default 5): with
  `--fill-dependent`, how many lists (or dates, or radio groups) per form are tried with other options, and how many
  options each (see "Trying the other options"). A value out of range exits 2 with a message that
  names the flag. The two caps are not recorded in the site-map's `scan.options`.
- `--login-url`, `--login-user` and `--login-password-env` (or `--login-secret`): log in once before the scan, with the
  password read from an environment variable, or from AWS Secrets Manager with `--login-secret`. See "Scanning behind a login". Without them the
  scanner does not log in, and pages behind a login stay unseen.
- Flags cannot be shortened (`--login-pass` is an error, not `--login-password-env`), and an
  unknown-argument error shows how many there were, never what they were (`--login-password=SECRET`
  is not printed back).

| Exit code | Meaning |
|---|---|
| 0 | OK (also `--help`) |
| 1 | Crawl or browser failure (for example Chromium is not installed) |
| 2 | Bad arguments (URL not http/https, bad `--site-id`, including a trailing newline, `--branch-lists` or `--branch-options` out of range, a negative `--page-delay-ms` or `--drawn-timeout-ms`, `--login-url` without `--login-user` or the other way round, a `--login-url` on another site, no password in the environment variable, or `--login-secret` could not be read or is empty) |
| 3 | Target unreachable: no answer, or the start page did not load (the line says why the crawler gave up on it, such as `rate limited (HTTP 429)`). Nothing is written |
| 4 | The result failed schema validation. Nothing is written |
| 5 | The login failed (nothing is written; it is tried once, never again), or the login ended during the scan (the site-map is written with what was found; the pages left are `not_explored: login_lost`) |

`webmcp-forge-scan --rescan SCAN_RESULT` is a second mode with its own options and exit codes: see
"Rescan requests (`--rescan`)".

## Rescan requests (`--rescan`)

Example: the agent saw that form `f12`'s branch select had no options and wrote a rescan request
(see the drafter README, "Rescan requests"). A person runs:

```bash
uv run webmcp-forge-scan --rescan out/ticketshop/scan-result.json [--only r1,r2] [--site-map FILE] \
    [--allow-mutations] [--permission FILE]
```

The scanner reloads `f12`'s page, reads only that form with every write refused, and puts the new
options on `f12` in `out/ticketshop/site-map.json` (same id). Then run the drafter again on it.

**What each kind does** (fixed in `rescan.py`, never chosen by the model):

| `kind` | What the scanner does | Write? |
|---|---|---|
| `page` | Loads that one URL and reads it: no form is submitted (not even a GET form), no action clicked; it runs fail closed from the first request (`inspect_only` turns on the guard's `writes_off`): every write is refused, the page's own start-up POST too, also on localhost, a GET whose path says it changes something (`/delete-account`) too, and the in-page beacon blocker is on from the first moment and cannot be turned off (`_LOOK_ONLY_DETACHED_JS`, so a site's CSP that blocks inline scripts cannot leave it off) | no |
| `form` | Loads the form's page, fills only that form to read its lists (`inspect_only` + `fill_dependent` + `only_form`); nothing is sent | no |
| `probe_limits` | That one form only (`--probe-limits`, `only_form`): it is filled and sent as a normal scan sends it, and once accepted sent once more with a short text (so up to two sends) | yes |
| `retry_rejected` | That one form only (`--retry-rejected`, `only_form`): sent as a normal scan sends it, and after a 400/422 that names one field sent once more with another value (up to two sends) | yes |

Kind `explore` (#375) is not the scanner's: it needs a browser and a model. `--rescan` prints
`skipped r3: kind explore runs with webmcp-forge-explore --rescan`, and a list of only those is exit 2
(`no rescan request for the scanner`). See the explorer README, "Experiments (--rescan)".

Every run loads one page (`max_pages 1`, `max_depth 0`) and clicks no action. The normal safety
rules still hold: an irreversible or auth form is never sent, `never_touch` paths are never touched.

**Checks before any network access:** the draft and the site map are valid; `rescan_site_map_sha256`
matches the site map (`webmcp_forge_schema.rescan`; a list made for another scan is refused, exit 2); every
`--only` id is in the draft. Then each request is checked with the shared `rescan_errors` (a form id
not in the map, a form whose page is not on the scan's own site, a URL on another host, `//host`, a
backslash, credentials, another port, a URL that cannot be parsed): a bad one is printed as
`refused: ...` and not run; if none is left, exit 2. There is no separate "is the site up" probe
(it would be a request outside the crawl's guard): each rescan loads only its own checked target.

**Permission:** a host other than localhost needs `--permission`, as for a normal scan (read scope is
enough for `page` and `form`). The two write kinds also need `--allow-mutations` and, on a host
other than localhost, `"scope": "write"`. Otherwise they are skipped: a `rescans` entry with status
`skipped` and a `not_explored` entry with reason `scope` (`never_touch` for a target under such a path).
A skip is never an error.

**The merge (in place, `rescan.merge`):** this is not the explorer's merge (which keeps the seed's
forms unchanged). A page with the same route keeps its id, and so does a form or action with the same
selector on it; new ones get the next free id. What is replaced follows what the rescan looked at:

- `form` and the write kinds: only the asked form. Its new record wins (fields, options,
  `loaded_by_page`), a key the new one lacks (`retry`, `probe_messages`) keeps its old value,
  `submitted` stays true if it was, and the submit request ids are joined. The other forms of the
  page are never touched or added. If the asked form is not on its page any more (its selector found
  nothing), the request is logged as `skipped` (`form #x was not found on its page`), never `done`.
- `page`: the page's text (title, headings, excerpt, links) is refreshed and its id lists joined;
  forms and actions already in the map are kept as they are (a look learns less than the fill, click
  or submit that made them); new forms and actions are added.
- Both kinds load the page again, so its `frame_policy` (see "Frame headers") and `status` (see
  "Page status") are replaced by what the page sends now (#224, #276).

Every new request is added with the next free id. Only the contract's id fields are renumbered (a
page's `form_ids` / `action_ids` / `request_ids`, a form's `page_id`, `submit_request_ids`,
`retry.request_ids` and each field's `loaded_by_page` ids, an action's `page_id` and
`result.request_ids`, a request's `id` and `triggered_by`); what the site sent (query, samples,
schemas) is never changed.

**What is written:** the old file is kept as `site-map.before-rescan.json`, the new one replaces
`site-map.json`, and `rescans` gets one entry per request (`{"rescan_id", "kind", "target", "status":
"done" | "skipped", "detail", "at", "list_sha256"}`; `detail` says what changed, for example `1 new
requests, options 0 -> 2`; `list_sha256` is the draft's `rescan_site_map_sha256`, so the review page
never shows an older round's `r1` result for a new `r1`). It prints one line per request and the path.

Because the site map changes, the same list cannot be run twice (its hash no longer matches): run
all the requests you want in one command (`--only r1,r3`), then run the drafter again for a new list.

| Exit code (`--rescan`) | Meaning |
|---|---|
| 0 | Done (also when some requests were skipped for scope) |
| 2 | Bad input: the draft or site map is missing or invalid, no `rescan_requests`, a hash for another site map, an `--only` id not in the draft, no request passed the check, no permission; or a url or `--site-id` was given with `--rescan`. Nothing is run or written |
| 3 | No rescan could load its page (the site is down, or every crawl failed). Nothing is written |
| 4 | The merged site map failed schema validation. Nothing is written |

Limits: rescans run without a login (a page behind the login is seen logged out), and they do not
add `auth_facts` or `csrf_sources`. One draft, one list, one round: the scanner never starts the
agent, and the agent never starts a scan.

Tests: `tests/test_rescan_merge.py` (fast: the kind-to-options map, the scope and never_touch skips,
the merge), `tests/test_rescan_cli.py` (fast refusals; one browser test of the whole rescan on
`/cascade`; exit 3 when no page loads), `tests/test_rescan_crawl.py` (browser: only the asked form is
touched on `/rescan-two`, a `page` rescan sends no form, a start-up POST never reaches the server, a
start-up `GET /api/delete-account` never does either (`/rescan-risky-get`), nor a keepalive GET sent
while a page with `script-src 'self'` unloads (`/rescan-csp`), an empty select gets its options). The fast merge tests also cover the review round: the site's own query is not renumbered,
a form rescan keeps `probe_messages`, a page rescan keeps learned forms and actions, a missing form
is `skipped`, each log entry names its list.

A `fetch` whose `RequestInit` changes its `keepalive` answer between reads cannot slip a keepalive
POST past the shared in-page blocker either (#271, see "Beacons and keepalive requests" below).

## Scanning behind a login (`--login-user`)

Example: Silver Desk's dashboard (`/app`) sends a visitor who is not logged in to `/login`. Give the
scanner a test account and it logs in first:

```bash
WEBMCP_FORGE_LOGIN_PASSWORD='Silver-Test-1' uv run webmcp-forge-scan http://localhost:8190 --site-id silver-desk-local \
    --allow-mutations --login-url /login --login-user ada@silver.test
```

The scan then finds `/app`, `/app/tickets`, `/app/tickets/1`, `/app/billing` and `/app/settings`, and
the dashboard's API calls (`GET /api/tickets`, ...). The site-map says only `"login": true` in
`scan.options`: never the username, the password or a cookie value.

### Password from AWS Secrets Manager (`--login-secret`)

For a real test account, keep the password in AWS Secrets Manager instead of a shell variable:

```bash
uv run webmcp-forge-scan https://shop.example --site-id shop --login-url /login --login-user qa@shop.example \
    --login-secret webmcp/shop-test-account
```

- The secret is read once, in region `eu-north-1` (the same as the drafter), with the normal AWS
  credential chain (environment, `AWS_PROFILE`, SSO, an instance role). The secret must be a plain
  string, or a JSON object with a `"password"` key (what the console's key/value form makes).
- **If both are given, `--login-secret` wins.** The environment variable is not read then.
  `WEBMCP_FORGE_LOGIN_PASSWORD` stays the way to log in to the local demo sites.
- A problem (no access, no such secret, empty secret, JSON without `"password"`) is exit 2, nothing
  written. The message shows only the error class, never boto's text (it can hold the secret's ARN) or
  the value. The password is then handled exactly like one from the environment (scrubbed from the
  output, never written).
- `--login-secret` needs `--login-url` and `--login-user` like the env var does; `--login-secret ""` is an error (exit 2), not a fall back to the environment. A binary secret, or a JSON `"password"` that is not a string, is an error too. botocore's debug logging is muted while the secret is read.
- `boto3` is a direct dependency of the scanner; it is imported only when `--login-secret` is used.
- The explorer (`webmcp-forge-explore`) has the same option and reuses `secret_password`.

On Windows Git Bash, set `MSYS_NO_PATHCONV=1` first, or Git Bash turns `/login` into a Windows path
(the scanner then says the login URL is on another site). PowerShell does not do this.

How it works (`login.py`, called from `crawler.py` before the crawl):

1. **The password comes from an environment variable**, `WEBMCP_FORGE_LOGIN_PASSWORD` unless
   `--login-password-env` names another one, or from AWS Secrets Manager with `--login-secret` (below; it wins). There is no flag that takes the password itself: a
   command line is kept in shell history and other programs can see it. The password is never
   printed or written, and `Login` hides it from `repr`.
2. **The login page.** `--login-url` is a path (`/login`) or a full URL on the same site (same
   scheme, host and port; otherwise exit 2). The scanner opens it on its own page *before* the
   network recorder is attached, so the login request (and the password in its body) is never
   recorded.
3. **Finding the form.** Exactly one visible password field must be on the page (none, or two as on
   a sign-up form, is a failed login). Its `<form>` (or the page, for a form without a `<form>` tag)
   must hold a username field. The scanner takes the first of: `autocomplete="username"`,
   `type="email"`, a text field whose name, id, label or placeholder says user/email/login/account,
   or the last text field before the password. It fills both, clicks the first visible submit button
   (or presses Enter) and waits for the page.
4. **One try.** The login worked when the page no longer shows a visible password field **and** is
   not on the login path or below it. `/login/2fa` (a two-factor step) counts as failed, and so does a
   wrong password. A failed login stops the scan at once with exit 5 and is **never tried again**:
   Silver locks an account after five wrong passwords.
5. **Safe mode allows the login only.** Without `--allow-mutations` the login submit still goes
   through (the guard has a "login window" open only while the login step runs). Every other write
   stays blocked as before. A page's own POST while it loads was already allowed
   (`page_load_mutation`), so Silver's dashboard, which asks `POST /api/auth/token` for its access
   token when it loads, works in safe mode too.
6. **Logout is blocked.** Logout links and buttons were already never clicked (risk `auth`). While
   logged in, the origin guard also refuses every same-origin request whose path has a logout
   segment (`logout`, `log-out`, `log_out`, `signout`, `sign-out`, `logoff`, `/logout.php`, ...),
   any method, any frame, a redirect hop too, and every `DELETE` to a path with a `session` or
   `sessions` segment ("Log out all devices"). Each one is written as `not_explored` reason `auth`,
   detail `blocked POST /api/logout to keep the login`. Only the path counts: a host or a query
   with the word does not, and a longer slug (`/blog/logout-tips`) does not either. Code:
   `is_logout_request` in `login.py`. A beacon (`navigator.sendBeacon`) or a `keepalive` fetch sent
   while a page unloads is not seen by the guard, so a logged-in scan also installs a small script in
   every page (`NO_DETACHED_LOGOUT_JS`) that refuses those when they go to a logout path (same rule).
   It is appended to the scanner's existing in-page write blocker, in the same init script, and wraps
   `Navigator.prototype.sendBeacon` the same way, so every other beacon still goes through that
   blocker (two init scripts have no fixed order in Playwright). Its `fetch` wrapper checks one
   native `Request` built from the page's input and init, read through the browser's own `method`,
   `url` and `keepalive` getters kept before the page runs, and sends that same `Request` (#288, as
   the write blocker does since #271): `fetch('/api/signout', { get keepalive() { return ++n > 1 } })`
   cannot look like a plain fetch here and leave as a keepalive logout (`/app/profile` in
   `test_logout_never_reaches_the_site`; `test_the_in_page_blocker_parses` runs `node --check` on it).
7. **A lost login stops the scan.** After every page the scanner looks for two signs: a cookie the
   login set or changed is gone from the browser (names only), or the page (after its loading, its
   clicks and its restore) sent the scanner to the login path. A sign is not proof, so the scanner
   then loads the page it landed on right after logging in once more; if that also goes to the login,
   the login has ended. Then the crawl stops, the site-map is written with what was found, the page and
   every page still queued get `not_explored` reason `login_lost`, and the exit code is 5. A page
   that sends only *this* user to the login (a role it lacks) does not stop the scan, and a cookie
   that went away while the login still works (a short-lived "welcome" or flash cookie) is dropped
   from the check.
8. **The username, the password and the session are scrubbed.** A dashboard often shows "Signed in
   as ada@silver.test", and an `/api/me` answer may echo the email or the session id. Before the
   result leaves the crawler, `scrub_login` replaces the password with `[login-password]`, the
   username (any case) with `[login-user]`, and every value a login cookie had during the scan (read
   after each page, held in memory only, so a session that was rotated or deleted is still caught)
   with `[login-cookie]`. The password is replaced **anywhere, even inside a longer word and
   whatever its length**, and also in its URL-encoded (`%20`, `+`), JSON-escaped, and HTML-escaped
   forms: a mangled word is better than a leaked password. Known limits: only these encodings are caught (not a double encoding, for example), and a one- or two-character password makes strings longer than the schema allows, so the scan then fails at the write step (exit 4) instead of leaking. The username and the cookie values are
   replaced only as whole words (`sample` is not replaced inside `response_sample`), and only string values: dict keys, ids (`p10`) and fields such as `id`,
   `kind`, `reason`, `method` or `*_ids` are never touched, so the site-map keeps its shape. A
   username shorter than 4 characters, or a cookie value shorter than 6, is left as it
   is: too common to tell apart from ordinary text. The password is typed into the form with a
   page script, not Playwright's `fill`: the driver's `DEBUG=pw:api` log prints `fill("...")`
   values, but not the arguments of `evaluate`.

What it cannot do yet (planned, not built): a two-factor code, "Sign in with Google" style logins, a
CAPTCHA, or a login form split over two pages (email first, then the password). For those, loading
a saved browser session (`--storage-state`, recorded with `playwright codegen --save-storage`) is
the planned fallback. Golden `run` does not log in yet either (a follow-up ticket): it resets the
site first, which ends every session, so it will pass the test account to the scanner after the
reset. Design: an internal note (not in this repo).

## How a scan works

1. **Start** at the URL. A pre-flight request checks the site is reachable (it does not
   follow redirects to another origin).
2. **Visit pages breadth-first**, same origin only. One page per route template, so
   `/product/1` and `/product/2` count once; query strings are ignored for this
   (`?date=2026-01-01` does not create new pages). Repeats go to `not_explored: duplicate_route`.
   A page that redirects to a URL that is still in the queue (not opened yet) is kept as that URL,
   and that URL leaves the queue (#446). Example: on Lakeside, `/search/` redirects to `/search`,
   which the header link had queued. Before, the loaded page was dropped as a duplicate and the
   page limit then cut `/search`, so the search page was never kept. A redirect to a URL that was
   already opened is still `duplicate_route` ("redirected to ..."). Test:
   `test_a_redirect_to_a_queued_page_keeps_the_page` in `tests/test_page_families.py`.
   A repeat of a URL that the page limit then cut is not a duplicate of anything the scan opened, so
   at the end of the scan it becomes `limit_max_pages` with the detail `same route as <url>, which
   the page limit cut` (#447). Example: on Lakeside every `/my-area?category=...` was
   `duplicate_route` of `?category=41873`, which was never opened, so the route looked done. The
   `merged N URLs into existing routes` line no longer counts them. Test:
   `test_urls_of_a_route_the_limit_cut_are_listed_as_cut`.
   **One page per route, but not one try (#605).** When the URL kept for a route fails to load (a
   `429` after its one retry, a `503` with `Retry-After`, a load error, a page that cannot be read:
   an `error` note), the next repeat of that route is queued, at most 3 URLs per route
   (`ROUTE_TRIES` in `crawl_loop.py`). Example: on demostore every `/products/{id}` link was a
   repeat of `/products/1234567890`, which answered 429 each time, so no scan reached a product
   page. The scanner keeps the next 2 repeats of each route (with their depth) for this; a repeat
   seen after the kept URL failed is queued at once. A repeat that is queued loses its
   `duplicate_route` note and gets its own result (a page, an `error`, or `limit_max_pages`), and the
   route's other repeats then say `same route as <that URL>`, so the #447 rule above still works.
   A retry is an ordinary queue entry: it waits `--page-delay-ms`, and a failed load adds no page,
   so the retries never go over `--max-pages`. A queued repeat that a later page shows as a risky
   link is not loaded and passes the turn to the next repeat. When a failed load redirected through other
   URLs of the same route (on any hop, also on the #275 retry), each of them counts as tried too. A page that redirects to a route whose URLs
   failed is kept as that route's page. Tests: `test_a_route_whose_kept_url_fails_tries_the_next_url` (a 429,
   and a 503 with no body, which Chromium reports as a load error),
   `test_a_route_whose_urls_all_fail_stops_after_three_tries`,
   `test_a_redirect_to_a_failed_route_keeps_the_page`, `test_a_risky_next_url_passes_the_turn_on`,
   `test_a_url_a_failed_load_redirected_to_is_not_tried_again`,
   `test_the_next_url_of_a_failed_route_stays_inside_the_page_limit` (`tests/test_page_families.py`).
   A "number-words" segment keeps its shape (`/3-clothes` is `/{id}-{slug}`,
   `/1-1-shirt.html` is `/{id}-{slug}.html`), so shop categories and products stay two
   routes (see the schema README). A percent-encoded segment is judged decoded and written as
   it was: `/he/%D7%AA%D7%A4%D7%A8%D7%99%D7%98` (the Hebrew word תפריט) is its own route, not
   `/he/{id}`. Only numbers, UUIDs, hashes and ASCII letter-and-digit tokens (`abc12345xyz`)
   become `{id}`; a word in another script never does. An id with a file ending keeps the
   ending (#160): `/products/1234567890123.js` is `/products/{id}.js`, a route of its own next to
   the page `/products/{id}` (on Shopify the first answers JSON); only the part before the ending is
   judged, so `/cart.js` and `/x/page2.html` stay as written. At the end the CLI prints which routes absorbed the most
   URLs, for example `merged 47 URLs into existing routes (top: /3-clothes x40, ...)`, so a
   big merge is noticed.
   - **2 pages of each family first (#370).** Example: on Lakeside run 5 the scan stopped at 50
     pages, many of them the same type (`/x/org-units/y`), and it never opened a profile or an
     event page (221 URLs got `limit_max_pages`). The next page is now the oldest queued URL of the
     smallest queued depth whose family has fewer than 2 opened pages (`next_by_family`,
     `FAMILY_FIRST` in `crawl_loop.py`). Only the smallest depth is ranked (with one exception, below), so the crawl stays
     breadth-first and a page is still reached by its shortest path. A
     family is: same host, same number of path segments, and exactly one segment different
     (`/profiles/anna` and `/profiles/dan`; not `/a/text-pages/1` and `/b/text-pages/2`), or both 3 or
     more segments deep under the same first segment (`/article/a/b/c/` and `/article/d/e/f/g/`: on a dealer
     site 13 news pages each looked like a new family and went before the contact page). When
     every queued URL of that depth has a family with 2 pages, a deeper queued URL of a family with no opened page
     comes first (#656: the oldest of the smallest such depth), then, of that depth, the URL whose family has the
     fewest opened pages (the oldest of those), so families take turns. Example: in
     Lakeside run 5 `/event-board` was page 13, and the 37 pages after it were more one-segment menu pages at depth 1
     (one family), so no `/events/...` page at depth 2 was opened. Now the first event page comes before the third
     menu page. Such a page is opened before shallower ones, so it can name a link first by a longer path: when the
     link turns up again by a shorter path, it takes the smaller depth (a queued link or the next URL of a route,
     #605), or it is queued and its `limit_max_depth` note goes (a link that was too deep); a page that lands
     by a redirect on a shallower queued page takes that page's depth. A page already opened keeps its depth, so its
     links can stay one level deeper than their shortest path. Once `max_pages` is reached, the rest of the
     queue is taken in order with no ranking (each URL only gets its note). With
     `--dry-auth` a log-in or sign-up page comes before all of this (#528, see "Dry log-in and sign-up"). The
     depth limit does not change. A site smaller than `max_pages` opens the same pages as before, in
     another order, unless the depth limit cuts a link of a page that was opened out of depth order (see #656 above). A family is a pairwise rule, not a fixed group: `/a/y` is in the family of `/a/x`
     and of `/b/y`. One-segment paths (`/about`, `/contact`) are all one family.
   - **3 siblings of one shape are opened, not all of them (#593).** Example: on demostore.example.com (2026-11-26,
     `--max-pages 50`) 44 of the 50 pages were collections, `/collections/garden-lamps`,
     `/collections/routers`, ... `path_template` makes only ids into `{id}` (so the 1383 product links
     `/products/1234567890` were one route), but a word handle stays as written, so each collection was
     a route of its own and used a page of the budget. The scan reached no product page, and the
     drafter made one sort tool for each collection (#592). Now, after each opened page, the scanner
     looks for 3 opened siblings (`FAMILY_SAME` in `families.py`) that have one shape. Then each other
     sibling the queue gives later is not opened: `not_explored` lists it as `duplicate_route` with the detail `same route as
     /collections/{handle} (3 of its pages had the same forms and requests)`, and the CLI's "merged"
     line counts it (`/collections/{handle} x41`). The page budget goes to other pages.
     - Siblings: the same host and number of path segments, and exactly one segment different. It is
       not the first segment (`/about` and `/contact` are not one), and it is a word in both route
       templates (an id is `{id}` already). The segments before it must hold a name, not only a
       language code (`/en/about` and `/en/contact` are not one family).
     - The shape (`page_shape`): each form as (method, target) and each request as (method, host, path,
       query names), with the page's own handle written `{handle}` where it is a whole path segment.
       Field names are left out (each collection has its own filters), and so are query values,
       beacons and the page load's `/assets/*.json` files of the site that the recorder keeps only once
       in a scan (`is_static_json` in `traffic.py`; another host's file counts).
     - Only the requests of the page load count (`triggered_by` is `page_load:...`), not those of a
       click or a submit (#600). The scan clicks a header button or sends a header form only once, so
       only the first sibling had their requests: a crawl that started on `/collections/garden-lamps`
       found no family and opened every sibling. The forms are read at page load already. The cost: a
       difference that shows only after a click (one sibling's button calls `/api/special`) is not seen,
       and a script form with no action whose handle shows only in its submit gives no handle (every
       sibling is opened, as before #593). The drafter's own family proof still checks each tool.
     - The handle must be in the shape: a form or a request of each page goes to its own handle
       (the filter form sends to `/collections/garden-lamps`). Pages with only the site's own forms look
       the same but are different pages. A form with no action (a loose script form) has no target, so it is no
       handle either. The first golden run of this change joined `/lab/hash`,
       `/lab/archive`, ... (only the newsletter form) and skipped 20 pages: 74 of 91 `must_pass` traps.
     - Segments are read decoded for the language check and for "3 different handles" (`/%65n/` is
       `/en/`; `/c/j` and `/c/%6a` are one page).
     - A page that redirects to a sibling of a found family (`/go/d` to `/collections/d`) is not kept
       either: `duplicate_route`, `redirected to ... (same route as /collections/{handle})`.
     - Decided once for each family, on its first 3 opened pages: one shape with the handle in it makes
       the family; anything else keeps every sibling a route of its own, as before. A later sibling with
       a form the first 3 do not have is not opened: this is the cost.
     - The 3 opened pages keep their own `route_template` (`/collections/garden-lamps`), and
       `path_template` does not change. The scanner decides only what to open. Whether pages are one
       family for a tool is the drafter's decision (`family_routes.py`), with its own proof (the same
       form and selectors on each page, nothing risky); this shape is weaker. A first version wrote
       `/collections/{handle}` into the pages' `route_template`; the Codex review found that the drafter
       then read it as a route the scan made from ids and skipped its family proof. A rescan opens only
       its own page, so it never skips one.
       Tests: the `#593` and `#600` tests in `tests/test_page_families.py`.
   - **robots.txt and sitemap.xml (#370).** Before the first page, the scanner reads `/sitemap.xml`
     first, then the sitemaps on the `Sitemap:` lines of `/robots.txt`, and the sitemaps that a sitemap
     index names (`read_sitemaps` in `crawl_loop.py`, the readers in `robots.py`). Every page address goes
     through the same rules as a link (`enqueue`: same origin, `never_touch`, a GET that logs out or
     deletes, one page per route) at depth 1; a badly written address is skipped. Limits: at most 10
     sitemap files, 500 addresses, 5 MB and about 10 seconds a file (checked between reads; one
     read waits 5 s at most, so a server that sends a byte at a time is dropped). A file is fetched only on the scan's
     origin, never at a `never_touch` path or a path that says log out or delete (`_may_fetch`), with
     a plain GET (`fetch_text`: `urllib`, no cookies, no redirect followed, no compression asked for, the
     read stops at the limit). It does not pass the guard's routes, so these checks are its own. The
     files are not in `requests`. A scan with `--max-depth 0` or a rescan reads no sitemap. Not read:
     tags with a namespace prefix (`<ns:loc>`) and `.xml.gz` files. A missing or too big file is
     skipped without a note. Tests in `tests/test_page_families.py`.
   - **robots.txt page rules (#387).** Example: Lakeside's robots.txt says `Allow: /` and
     `Disallow: */search-results`, so the scanner never opens `/he/search-results?q=x`.
     - **Where it is checked.** The CLI reads `robots.txt` first and refuses a start URL or a
       `--login-url` that the rules refuse (exit 2), before its reachability GET of the start URL.
       The crawl reads it once more, before the login and the first page (`_OriginGuard.robots_txt`
       in `guard.py`, the same fetch as for its `Sitemap:` lines, also for a `--max-depth 0` scan).
       `enqueue` checks every page before it is queued: the start page, each link and each sitemap
       address. The crawler's own page load checks each redirect target too (`goto`: `/go` ->
       `302 /secret` stops there). A refused page is in `not_explored` as `robots_disallow` and is
       never requested.
     - **Every page load, in the request guard (#405).** Example: a tab button runs
       `location.href = "/secret/a"`. The crawler never queued `/secret/a`, but the browser opens it.
       `_OriginGuard.http` checks every request that loads a document (the main page or a frame, any
       method) before it is sent: a page reached by a click, a GET form, the page a login submit lands
       on (and its reload when the scan checks the login), a page or frame the site loads by itself, and
       each redirect hop of a frame (`_follow`). A refused main page gets a `204` (the browser stays
       where it is), a refused frame is aborted, and the address is kept in `guard.robots_refused`;
       the crawler reports it as `robots_disallow` after each page and once more at the end of the
       scan (`flush_logout_blocks`). A frame's redirect hop is checked after the dry-run, press and
       logout checks of `_follow`, as in `http`, so those keep their records. A login
       that lands on a refused page fails (`LoginFailed`, exit 5), and a login form that posts to a
       refused path is not sent. A dry run's refusals come first: a write a dry run keeps (`not_sent`)
       is not sent anyway, so it keeps its place in the site map.
     - **Which rules.** Only the `User-agent: *` groups count (the scanner has no name of its own: a
       site with rules for `Googlebot` only, like demostore.example.com, has no rules for it). They are read
       as RFC 9309 says (`robots_rules`, `robots_allows` in `robots.py`): `*` is any text, a `$` at the
       end ends the pattern, the longest matching rule wins and `Allow` wins a tie. Python's
       `urllib.robotparser` takes the first match and knows no `*`, so it would allow all of Lakeside.
       The match uses no regex (a crafted `/*a*a*a...b$` would make one backtrack for hours). A UTF-8
       BOM and CRLF line ends are read.
     - **`%`-codes (#409).** Example: `Disallow: /search` also refuses `/%73earch` (`%73` is `s`).
       The rule and the path (with its query) are put in the same form before they are compared
       (`_encoded` in `robots.py`, RFC 9309 2.2.2): a `%xx` of a letter, a digit or `-._~` is decoded,
       any other `%xx` is written in upper case, and a letter outside ASCII is encoded as UTF-8, as
       Chromium sends it (`Disallow: /café` refuses `/caf%C3%A9`, and a Hebrew rule matches the
       browser's address). A reserved character stays encoded: `%2F` is not `/`, and `%2A` and `%24`
       are no `*` or `$`. So, unlike the RFC's own example, `?u=https://x` does not match
       `?u=https%3A%2F%2Fx` (Google's parser does not decode them either). One function, so the CLI,
       `enqueue` and the request guard all compare the same way.
     - **No file, or no answer** (`fetch_robots`). A 4xx, or a redirect (not followed): no rules, so
       the demo sites scan as before. A 5xx, no answer, a read slower than about 10 s (also the last
       read), or an answer cut off before its `Content-Length`: every page counts as refused (RFC 9309
       2.3.1.4); the CLI stops with exit 3. A file over 5 MB is cut there.
     - **Not covered.** The sitemap files themselves (they are not page loads), and the reads a page
       makes (images, scripts, `fetch`): robots.txt rules are for pages. Rescans obey the rules
       too, but have no way to ignore them; a refused rescan is in its log, not in the site map's
       `not_explored`.
     - **`--ignore-robots`** visits the refused pages: it needs `--permission FILE` (the owner's
       sign-off), also on localhost, and does not go with `--rescan` (exit 2).

     Tests in `tests/test_robots_rules.py` (a click, a frame and a GET form: #405) and
     `tests/test_login.py` (a login that lands on a refused page).
3. **Extract** forms and controls from each page and give each a stable selector.
4. **Classify** every control by risk (see below).
5. **Interact** with safe controls: click them, then note whether the page changed, a request
   fired, or the tab went somewhere new.
   - **Forms go first.** Each page has one budget (`max_actions_per_page`, 20) shared by form
     submits and clicks. Forms are submitted before any control is clicked, so a page with 25
     tabs still gets its search or contact form tried.
   - **A repeated form is submitted once.** Example: the shop's header search form is on
     every page. It is submitted on the first page only. On later pages it keeps
     `submitted: false`, gets no `not_explored` entry and spends no budget. Two forms count as
     the same when they have the same kind, method, risk, target (`action`), field names and
     types, and selector, **and** either the form sits in a header/nav/footer landmark or it is
     a native `<form>` with an `action` (the same form posting to the same place).
   - **A form the browser would refuse is not sent.** Example: a zip-code field with
     `pattern="[0-9]{5}"` gets the fake value `sample-zip`, so the browser would block the
     submit and show a bubble. Right before submitting a native `<form>`, the scanner asks the
     browser (`form.checkValidity()`: `required`, `pattern`, `type=email`, `min`/`max` ...). If
     the answer is no, nothing is clicked, the form keeps `submitted: false`, and it gets
     `not_explored: error` with `browser validation blocked the submit: zip` (the names of the
     refused fields). Before this check such a form said `submitted: true` although nothing was
     sent. A form with `novalidate` (or a button with `formnovalidate`) skips the check, as in
     the browser, and is submitted. JS-driven forms (no `<form>` element) are not checked.
     A `<form>` whose submit is a `type="button"` (a JS-driven submit) is checked like a
     `type="submit"`; `formnovalidate` on such a button is ignored, as in the browser.
   - A control that is visually hidden (a 1 px "Skip to main content" link, a `display: none`
     variant) is not clicked. It goes to `not_explored: not_visible`, not to `error`.
   - A control inside a `header`, `nav`, `footer` or `role=navigation|banner|contentinfo`
     landmark with the same text, selector, risk and role that was already clicked on an
     earlier page is not clicked again and does not use the page's
     per-page action budget (`max_actions_per_page`, 20). Its `result` is copied from the first click and its
     `clicked` stays `false`, so the budget goes to controls only this page has.
   - If a click opens a dialog or modal (`role=dialog`, `aria-modal`, `.modal.show`), the page
     is reloaded so the open dialog does not cover the next controls.
   - A `mutating` button with no words (only an icon) is clicked once with every request refused
     before it is pressed for real, and is never pressed when what it tried says order, pay or
     delete (see "Look before pressing a button without words").
   - **Which button submits a form (native forms and the form-less groups of loose fields use the same
     Shopify-widget rule; the rest of the form-less picker is its own):** Shopify's dynamic checkout button ("Buy now", inside
     `.shopify-payment-button`) is never chosen while another button remains (alone in the form it still decides, so the form is `irreversible`) and then does not set the form's risk, so a product
     "Add to cart" form stays `mutating`; the button is still its own `irreversible` action (checked on a Shopify-style fixture). Then
     an explicit `type="submit"` button, then a
     `<button>` with no type (browsers treat it as submit), then any other button. A *dismiss*
     button is never chosen: `type="reset"`, or one whose whole label is "x", "Clear",
     "Clear search", "Reset", "Close" or "Cancel" (so "Close account" is **not** a dismiss
     button and still decides the form's risk). An icon-font glyph inside the button (Material
     Icons' `&#xE14C;`) is not part of the label. A button with an explicit `type="submit"` is
     never a dismiss button, whatever it says: clicking it really submits, so a POST form whose
     submit says "Reset" stays `irreversible`. A `<button>` with no type and a dismiss label
     is not chosen either, but it would still submit the form, so for a form that is not GET
     its words still count toward the form's risk (`<button>Reset</button>` in a POST form keeps
     the form `irreversible`; a GET search form with a "Clear search" button stays `safe`).
     A native form with no usable button is
     submitted the way pressing Enter would (`requestSubmit()`). Example: PrestaShop's header
     search has only a "Clear search" button; before this rule the scanner clicked "Clear"
     and never searched.
   - A form with a search field is `kind_hint: search` even if its button has an "order" word;
     its risk still comes from the button's words.
   - A form with a password field is `kind_hint: login`, unless it has an option for people with no
     account (#608, above).
6. **Record network calls** while doing so, dropping noise and redacting secrets. Each one gets
   `triggered_by` (what was active when it started), and a form's submit writes down which of
   them it sent (`submit_request_ids`, next section).
7. **Write** the site-map, validate it against the schema, then save it.

## Which requests were the submit (`submit_request_ids`)

Example: Silver Desk's `/contact-sales` form `f8`. While the scanner fills it, picking a region
makes the page call `GET /api/sales/offices`. That call gets `triggered_by: "form:f8"`, because
the form was what the scanner was working on, and so does anything its submit sends. To tell them
apart, the form also gets the ids of the requests its **submit** sent:

```json
{ "id": "f8", "submitted": true, "submit_request_ids": [] }
```

Here the list is empty: `f8` is a native post, so its submit is a page load (a document, not a
fetch/XHR call; the scanner records only those). The region read is not on it. A JS form that
fetch-posts gets that POST (and anything the page sends after it, before it settles):
`"submit_request_ids": ["r35", "r36"]`.

The rule. A request counts as the submit's when it **starts** at or after the moment the page
sees the click on the form's submit control (or the `submit` event of `requestSubmit()`), and
before the page has settled again and the scanner takes the requests (`settle`, then
`take_requests`), and before the page's main frame starts loading another document (a native
submit's own navigation, a script's redirect to a thanks page: what the next page asks for is that
page's, not the submit's). In code: `NetworkRecorder.open_submit_window` right before the click and
`close_submit_window` after the settle (`capture.py`); `_Crawler.click_submit`, `end_submit`,
`arm_submit_clock` and `note_submit` (`forms.py`).

- **The real click, not the call.** Playwright's `click()` first waits for the button (visible,
  enabled, not moving), so the window opens before the click happens. Right before the click the
  scanner arms a listener in the page (`arm_submit_clock`, `_ARM_SUBMIT_CLOCK_JS`): the first
  **trusted** `click` on the submit control or inside its form, or the form's own trusted `submit`
  event, reports `Date.now()`. A request whose start time (Playwright's `timing.startTime`, the
  same wall clock) is earlier does not count. Example: the fixture form `#later` enables its Save
  button 3.5 s after typing and autosaves at 3 s; the autosave starts while the click waits, so it
  is not on the list.
  - A script's `el.click()` (an untrusted event) or a click on another control does not count:
    the fixture's `#timer` has a page timer click `#other` (which reads `/api/other`) while the
    click waits; `/api/other` is not on the list.
  - A page cannot simply forge the time. The report goes to a function exposed under a random
    name per scan (`__webmcp_forge_<random>`), which the listener captures when it is armed, with a random
    token per attempt that only the listener's closure holds. Python takes only the current token,
    only the first report, and only a time between arming and now (never a time to come). Both ends
    are in the **page's own clock** (#507): the arming script returns the page's `Date.now()`, and "now"
    is that plus the time Python measured since (`time.monotonic`, taken before the arming call, so the
    bound also holds that round trip: a few ms, tens on a scan's first arm; a real click is never
    refused), with 5 ms of rounding (`_CLOCK_SLACK_MS`). The click time is never compared with Python's
    clock: on Windows the two differ by a few ms, and before #507 a real click time 1 ms "ahead" of
    Python was thrown away by chance, so the requests sent while the click waited counted after all.
    Only the page's time at arming is checked against Python's, loosely: further than 1 s off
    (`_CLOCK_TRUST_MS`; a page that changed `Date.now()`, or Infinity), it is not used and the window
    alone decides. Request start times come from the
    browser's network side, which can be a ms behind the page's clock, so a request that started up to
    5 ms before the click time still counts (`_START_SLACK_MS`, `NetworkRecorder.close_submit_window`;
    `tests/test_submit_clock_skew.py`). Known limit: that comparison is across two clocks (the page's and the
    network's), seen about 2 ms apart here; a gap over 5 ms would drop a request sent in the same moment as
    the click, and a request that started up to 5 ms before the click counts as the submit's. The fixture's `#forge` calls every `__webmcp_forge_*` function with a
    time 900 ms ahead; the real POST stays on the list.
  - Known limit: the listener runs in the page's own world. A page that wraps
    `window.addEventListener` before the scanner arms it can catch the listener and call it with a
    fake trusted-looking event at a time of its choosing (between arming and now), so a hostile page
    can still move the start of its own submit window. Closing it needs the listener in an isolated
    world (planned, not built). The effect is limited to which of that site's own requests count as
    its form's submit.
  - When the page gives no time (it could not be armed, or no trusted event reached the window
    listener), or Playwright gives no start time, the window alone decides: then a request that
    started while Playwright's click waited for the button does count.
- **Filling, as far as the scanner can tell, does not count.** After filling, the scanner lets the
  page settle and then waits for a quiet spell (`quiet`: no API call started for 600 ms and none in
  flight, at most 3 s; `NetworkRecorder.wait_quiet`). So a list a select fills, or a suggestion
  debounced by up to about 600 ms after typing (the fixture's `#slow` waits 450 ms), has started
  and finished before the click. Not guaranteed: a page timer that fires later than that (a 2 s
  autosave that fires after the click) is counted, and so is a page that is never quiet for 600 ms
  (it polls), whose calls after the 3 s cap and the click count. A request that started before the
  window opened (right before the click call) never counts, even when it finishes after it; one
  that started while the click waited is left out only when the page gave the click time (above).
  Each recorded call is matched to the request it came
  from (`_keep`, not by order), so a call that finishes while another is being recorded keeps its
  own window.
- **A late answer counts too (#670).** A request that starts in the window but is answered after the
  page settled (a slow GET; the settle waits 5 s at most) goes on the list when the scanner takes it,
  in a later step (`NetworkRecorder.late`, `take_requests`). When the page is loaded again first, the
  browser drops the call: it has no answer, so it is not in `requests` and not on the list. The line
  "had no answer after N ms; not recorded" in `not_explored` is written before the late answer comes.
- **Every submit adds to it**, each id once, in order: the first submit (it writes the list,
  empty or not), the `--retry-rejected` retry and the `--probe-limits` short submit.
- **A dry run's click** (`--dry-run-irreversible`, and the dry probe of `--probe-limits`) adds the
  requests the click tried and the guard refused (`not_sent: true`); for a native form that is
  the submit the page caught. It waits for the same quiet spell first, but uses no click time: a
  refusal has no start time, so a write refused while Playwright's click still waits for the
  button counts as the click's. It writes the list only when the click tried a request, because a
  dry click that tried nothing (the page's own check refused the short text) says nothing about
  where a real submit goes. The reads a dry run's page makes after the click are thrown away with
  the page (as before), so they are never on the list.
- **Absent** when the form was never submitted and no dry run's click tried a request: safe mode (no `--allow-mutations`) for a mutating
  form, an `auth` or `irreversible` form without a dry run, a form the browser's validation
  blocked, or the same footer form already submitted on an earlier page.
- `triggered_by` is not changed: the region read still says `form:f8`.
- Every id is a request the scanner keeps in `requests` (the ids are taken from the requests it
  just added to the site-map).

Who reads it: `webmcp_forge_schema.units` puts a request in the unit of the form only when its id is on
the list and, for a form that declares a `method`, it has that method (see the schema README, "A
form and its submit"), and the drafter's validator asks an `api_call` that should submit the form to
match one of these requests, with the form's declared method (see the drafter README, Coverage).
The scanner itself records every request in the window, a read that follows the write too. Tests: `tests/test_submit_ids_scan.py` (browser, the fixture page `/submit-ids`: a JS
form with a region read and a debounced suggestion, a native GET search form whose result page
reads `/api/products`, `#slow` with a 450 ms debounce, `#later` whose button is enabled late,
`#timer` (a script click on another control) and `#forge` (a forged time); also
the probe, the dry probe, the dry run and the retry) and `tests/test_capture_submit_window.py`
(fast, with a fake page: the window rules, a late call, a call finishing while another is recorded, the click
time, and `wait_quiet`).

## Which field set off a request (`fill_source`)

Example: in Silver Desk's sales form the Region list loads the Office list. On the fixture page
`/fill-source` the region also sends an autosave. Both calls have `triggered_by: "form:f1"`, so a reader
could not tell the list load from the autosave. Now each one says what set it off, and what it filled (#670):

```json
{ "id": "r3", "method": "GET", "path_template": "/api/fs/autosave", "triggered_by": "form:f1",
  "fill_source": { "field": "region" } }
{ "id": "r4", "method": "GET", "path_template": "/api/fs/offices", "triggered_by": "form:f1",
  "fill_source": { "field": "region", "filled": ["office"] } }
```

- **`field`** is the name of the field (its `name`, else its `id`, else `""`) that the scanner was changing when
  the request started. The scanner changes one field at a time (`_Forms.changing` in `forms.py`): it changes the
  field, pauses 50 ms, and then waits only while the page reacts (a call is open, a timer of at most 3 s that the field set
  still waits, or more such timers wait than before the field), 1 s at most. So a suggestion 300 ms after typing has the
  field that was typed, not the next one. A field the page does not react to costs the 50 ms (and a few ms to
  read the lists). Two fields that send the same GET and get the same answer are two records.
- **`filled`** are the names of the other lists (`<select>`) of the same form that got new options from this
  answer. The scanner reads the lists right before the field is changed, and again before the next field is
  changed (for the last field: after the page settled; `note_filled`). An answer that comes after that has no
  `filled`, so what the next field changes never counts for it. The lists are those of the form that is filled, in
  the same document (`performance.timeOrigin`): a native form's own, or, for a group without a form, the loose
  lists inside it that are not in a group within it. A list is filled by an answer when it has a new option (a
  value and text pair that was not there, with a value), and **each** new option has its value or its text in the
  JSON answer, as a whole text or number (`filled_lists`; the whole answer is read, not the 2000 character
  sample). The autosave above answers `{"saved": true, "region": "emea"}`: it does not hold the offices, so it filled nothing.
- `filled` is left out when the scan did not see it: the answer is HTML or came too late (above: more than 1 s, and not for
  the last field), the page changed both the value and the text (`London (12 km)` with a value of its own) or added
  a new placeholder with a value, a number is spelled another way (`1.50` and `1.5`), the list is not a `<select>`
  or has no name and no id, or the list only lost options.
- It works with and without `--fill-dependent`: the normal fill, the rounds and the other options of
  `--fill-dependent`, the retry and the short-text probe. A dry run without `--fill-dependent` throws the reads of its
  fill away (as before), so there is nothing to mark.
- **Absent**: a page load, a click, a submit, a write that was refused (`not_sent`), a request that starts after
  the 1 s of its field (a slower timer), or what the next page asks for when a field loads another page.
- Known limits: a page's own timer (a poll) that fires while a field is changed gets that field, so does a read the
  page makes when the scanner scrolls to the field (golden's reviews on scroll), and a call that starts after the
  1 s of its field can get the next one.
- `filled` is strong evidence, not proof that the GET only reads: a GET that saves and also answers the options of
  the list it fills has it too, and so has an autosave whose answer holds, by chance, every option that the same
  field's other call loaded (short values such as `1`, `2`). A GET that a page load sends has the same limit.
- Names only: no value of a field or an option is written there.

Who reads it: the drafter's validator. A GET whose answer filled a list is a read, so a tool for it may cite
the form and stay `readOnlyHint: true` (see the drafter README, Annotations). Tests:
`tests/test_fill_source.py` (fast: `filled_lists` and the recorder) and `tests/test_fill_source_scan.py`
(browser, `/fill-source` and `/late-submit`).

## Safety rules

- A host other than localhost needs the owner's permission file (`--permission`), a write scan
  needs its `"scope": "write"`, and its `never_touch` paths are skipped (see Usage).
- Never clicks or submits anything classified `irreversible` (delete, pay, ...) or `auth`
  (login, logout, password). They are listed with `clicked: false` and a `not_explored` entry.
  The one exception is `--dry-run-irreversible`: a button or JS form is clicked while the guard
  refuses every write (see "Dry run of irreversible buttons"). Off by default.
- **A button with no words is looked at before it is pressed.** With `--allow-mutations`, a
  `mutating` button whose only content is an icon is first clicked once while every request is
  refused, reads too; it is pressed for real only when nothing it tried says order, pay, delete, log
  in or log out, and that press is guarded the same way. See "Look before pressing a button without
  words".
- **Safe mode with `--probe-limits` now presses submit buttons** of the forms it does not send (the
  dry probe, see "Forms the scan does not send: the dry probe"). Every write is refused, but, as in
  every dry run, a plain GET with a harmless path (a read) can still go out.
- **`--retry-rejected` sends a rejected form a second time** (one extra write per form at most, only
  with `--allow-mutations`, never for an `irreversible` or `auth` form). See "Retrying a rejected submit".
- Anything it cannot classify is treated as `mutating`, never `safe` (fail closed).
- With `--login-user`, the login form is filled and submitted once, before the crawl, in every
  mode; the crawl itself still never submits a login form. While logged in, any request that would
  log out is refused (see "Scanning behind a login").
- `mutating` controls and non-GET forms only run with `--allow-mutations`. Without it, any
  non-GET request a control triggers is aborted and reported.
- Page-load non-GET requests of a freshly loaded document (for example GraphQL POSTs) are
  allowed, but logged as `not_explored: page_load_mutation` because they may write state.
- **Forms a script adds after load.** Example: the golden `/menu` page adds a "Get 10% off" popup
  form 2 s after load. A script in every page (added by `_crawl`, `_LATE_TIMERS_JS`) counts the
  page's pending `setTimeout` calls of at most 3 s (`_LATE_TIMER_MAX_MS`). After each page load
  (`_Crawler.wait_late_timers`) the scanner polls every 100 ms until none is left, then settles
  and reads the page, so the late form goes through the same extraction and risk rules as any
  form. Cost per successful page load (restores included; clicks and submits: `settle(late=True)` runs the same bounded wait first, so a page that re-arms a short timer pays up to 3 s after each of them too): no deliberate wait when the page sets no such timer (one count call); otherwise until its last short
  timer fires, at most 3 s plus scheduling delay (and never more than `settle_timeout_ms`). Good: no fixed wait on
  every page. Bad: a form added in a frame or a worker, by `setInterval`, a timer over 3 s, a string callback, a
  `requestAnimationFrame` chain or a late `fetch` answer is not waited for; a page that re-arms a
  short timer forever (a clock) costs the full 3 s. Tests: `test_form_added_by_a_script_after_load_is_recorded`, `test_the_wait_for_short_timers_also_runs_after_a_submit`. Forms a click adds are still not re-read (the page is restored first); only what the click's timers send is now seen.
- **Slow apps: wait until the page has drawn (#331).** Example: the lakeside Angular app shows a
  loading animation and draws the page from its API 5 to 11 s after load, so a scan that read the
  page right after load saw only the text "עיריית אגם כחול" (0 headings, 0 links), and "networkidle"
  never helps there (analytics beacons keep the network busy). After a page is loaded for the first
  time (`_Crawler.wait_drawn`, called by `visit`) the scanner polls every 100 ms and reads the page
  once no API call is in flight (one that was already unanswered after `settle_timeout_ms` is not waited for, so a long-poll cannot hold every page) and (text length, heading count, link count) has not changed for
  600 ms, and the page is not **bare** (no heading, no link and under 80 characters of text, which
  is a loading screen). At most `--drawn-timeout-ms N` (default 15000; 0 reads at once). When the
  cap is hit the page is still recorded as it is, with one `not_explored` entry (`reason: error`,
  `detail: "page had not drawn after 15000 ms; recorded as it was"`). Cost: about 0.6 s for a page
  that is drawn at load; up to the cap for a page that stays bare (a blank page) or keeps changing
  (a ticker). Good: a fast page stays fast and a slow one is read full. Bad: a slow app that draws
  its main content after a pause longer than 600 ms, on a page that already has a header, can still
  be read too early. Clicks, submits and the restores after them do not wait this way. Tests:
  `tests/test_slow_draw.py` (fixtures `slow-draw.html` draws after 3.5 s, `never-draws.html`).
- **Content loaded on scroll: one scroll per page (#388).** Example: golden's dish page loads more
  reviews (`GET /api/reviews?offset=`) only when its `#reviews-end` sentinel comes into view after
  the first scroll. Before #388 the scanner never scrolled on purpose: in mutation mode a button
  press scrolled the page by chance, but a safe scan pressed fewer buttons and missed the request
  (golden HIDE-10). Now, in every mode, after a page is read and before its requests are taken
  (`_Crawler.scroll_through`, called by `visit`), the scanner scrolls to the bottom at once (no
  smooth scroll), settles (short timers too, so a fetch sent 500 ms after the scroll is seen),
  scrolls back to the top and settles again (short timers too). What the page fetches is recorded
  with the page load (`triggered_by: page_load:<page>`). Safety: the scroll is our action, so it is
  guarded like the press of a looked-at button (`press_guard`): a request whose method or path says
  order, pay, delete, log in or log out (`request_risk`, a GET too) is refused and kept as
  `not_sent`; and the localhost exception for a write of the page load ends before the scroll, so a
  write a scroll starts is refused in a safe scan like a click's. The page record is the page as
  loaded: forms and actions the scroll adds are not read (links are read after the scroll, so a link
  it adds is followed). If the scroll moves the page to another address, that address is queued
  like a link and the page is loaded again (`restore`) for the clicks and forms. One
  scroll gesture, never a loop, but a page may load more than one part while it settles. Cost:
  about 0.6 s a page, more when the page keeps the network busy. Good: lazy content is found in safe
  mode too (golden safe run: HIDE-10 and the gap API-14 pass). Bad: a page that scrolls an inner
  box, not the window, is not scrolled. Test: `tests/test_scroll_load.py`.
- After every click or submit the scanner waits (up to `settle_timeout_ms`, default 5 s) for
  in-flight XHR/fetch requests, so a slow answer is not lost. A request still unanswered after
  that is written to `not_explored` with reason `error` and the request in `detail`, never
  dropped silently. Each such request is waited for only once.
  The 5 s count the 50 ms sleeps the scanner asks for (`NetworkRecorder.wait_idle`), not the
  time they really took: when events come in slowly, one sleep can take longer, so the wait
  can too. A caller that needs a hard stop passes `deadline` (a `time.monotonic()` value):
  `wait_idle(2000, deadline=t)` also stops once the clock reaches `t`, at most one sleep
  later. The scanner itself does not pass one; the explorer's `mark_flow_end` does.
- **A request that cannot be recorded is reported, not lost.** Example: an API answer with
  JSON nested thousands of levels deep makes schema inference raise `RecursionError`. That call
  goes to `not_explored` with reason `error`, its redacted URL as `target`, and
  `could not record GET /api/deep: RecursionError` as `detail` (method, path, error name). One
  entry per endpoint and error. Only API calls (XHR/fetch, not analytics noise) are reported:
  a script or image that fails was never going to be a `requests[]` item.
- Off-origin requests are blocked, including redirects that end off-origin. Such links are
  reported as `not_explored: off_origin`.
- **Reads may reach another host of the same site (#327).** Example: `www.lakeside.example.com` (an
  Angular app) gets its data from `api2.lakeside.example.com`. Blocking that call kept the page on its
  "loading" screen, and the scan found 1 page, 0 links, 0 forms. Now a GET, HEAD or OPTIONS that
  loads no document goes through when its host has the same registrable domain as the start URL and
  the same scheme. The domain is read with the public suffix list (the `publicsuffixlist` package; the
  list ships inside it, nothing is downloaded, and it is as new as the package), so a suffix such as
  `gov.uk`, `co.uk` or `github.io` never counts: `www.town-b.gov.uk` is not the site of `www.town-a.gov.uk`. An IP
  address, and `localhost` on another port, never counts either. Writes, page loads (in any frame) and
  WebSockets to that host stay refused, with `--allow-mutations` too, and every other rule (never_touch,
  dry runs, a GET whose path deletes, a logout) applies to those reads as to the site's own. The
  reads are recorded in `requests` like any other, with the host in `url`. `same_site` now lives in `webmcp_forge_schema/sites.py` (#329, shared with the drafter and the publisher; `guard.py` imports it) and
  `_OriginGuard.sister_read` in `guard.py`; tests in `tests/test_sister_hosts.py`.
- **A refused API call is reported, once per endpoint.** A fetch or XHR the guard refuses for leaving
  the origin (not analytics noise, `is_noise`), or one whose redirect hop leaves it, goes to
  `not_explored` as `off_origin`, its redacted URL as `target`, and `the scanner refused GET /api/x: it goes to another site; not recorded` as `detail`
  (`only reads may reach another host of this site` for a write to a sister host). One entry per
  method, host and path template. Such a call is never written as "had no answer after N ms": a page
  that asks again and again always has a refused copy waiting when the scanner stops waiting, and
  that is not a slow site. The "had no answer" and "could not record" notes are kept once per
  method, host and path too, so `/api/slow` on two hosts of the site gets two notes.
- **The same GET with the same answer is kept once per step.** Example: a looping loading animation
  asked for `GET /assets/lotties/loader-dots.json` 499 times and made a 26 MB site map. A GET whose
  trigger, URL, status and answer are those of one already recorded since the traffic was last
  collected is not recorded again. Another step (another page load, a click) keeps its own copy, so
  its `request_ids` still show the read. A form's submit window keeps every copy (the copy that
  started before the click does not count as the submit's, the next one must). A copy not recorded
  still hands its answer to the auth tracker, so a pass that changes in an answer header is still
  traced (`auth_facts`). Two equal GETs that overlap are kept once too (#694): recording one call waits on
  Playwright for its headers, so the look for an equal one is after that wait.
  Writes are never merged. Only the scanner merges (`NetworkRecorder(..., merge_repeats=True)` in `crawl_loop.py`): the explorer reuses the recorder, keeps every copy and lists a
  repeat once in its step itself. Tests in `tests/test_capture_same_get.py`.
- **A static file of the app is kept once in a scan (#368).** Example: each Lakeside page loads
  `/assets/i18n/he.json` and two animation files again (about 250 records in run 5). A page load's
  `GET` on the site's origin, to a `.json` file below `/assets/`, with no query, is kept the first
  time only; the page loads after it do not keep their copy (`_repeat_static_file` in `traffic.py`,
  applied in `take_requests`, where the traffic of a page is kept). A data file such as
  `/assets/events.json` thus still gives the agent one sample. Only kept traffic counts: a load the
  crawler throws away (a retry after HTTP 429, a duplicate route) never hides the first copy. A copy
  sent by a click or a form submit is always kept, so its `request_ids` still show it. The recorder
  still sees every copy, so the auth tracker gets each answer. A query (`?v=2`), another host,
  another folder or another method is kept as before. Scanner only; the explorer keeps every copy.
  Dynatrace (`dynatrace.com`, its beacon `POST /bf` on `*.bf.dynatrace.com`) is in the noise list of
  `filters.py` and is not recorded. Tests in `tests/test_filters.py`.
- **A read loaded on every page keeps 3 full records (capture diet, #369).** Example: each of the 50
  Lakeside pages calls `GET /api/common/locale`, and the run 5 site map held 50 full records of
  it. When the site map is written (`slim_repeated_reads` in `sitemap.py`, and again after a rescan
  merge), the first 3 page-load GETs with the same host, path template, status and JSON keys in the
  answer stay whole. A later one is a short repeat: same `id`, `url`, `query`, `status` and
  `triggered_by`, but `request_headers` `{}`, no samples, an empty `inferred_schema`, and
  `sample_of` with the id of the first full record. All lists of ids stay true. An answer with other
  keys (only the 4th has `comments`) is kept whole: the drafter's validator reads those keys (a
  `comments` key needs the untrusted content hint). A write, a click's or a form submit's read and a `not_sent` request are never shortened (a
  golden trap or a tool may need their own sample). A response's `inferred_schema` is also cut when it
  is written (`cap_schema` in `payloads.py`): at most 40 properties in an object (`more_properties`
  says how many were left out) and nothing below depth 6 (`"summarized": true`); the request side is
  never cut, because it gives a tool its inputs. The explorer records with the same `NetworkRecorder`,
  so its response schemas are cut too; it does not shorten repeats. On the run 5 scanner map
  (offline): the file goes from 13.5 MB to 2.8 MB, `requests` from 11.2 MB to 1.2 MB, and 424 of
  518 records are short repeats. Tests in `tests/test_capture_diet.py`.
- Links whose text or path says logout, delete, remove, cancel or unsubscribe are not
  followed (a GET can still change state on some sites). Nor are icon-only links whose code
  names say log out or trash (see "The risk rules"). The word rules are
  `get_verb_risk` in `webmcp_forge_schema/get_verbs.py`, shared with the drafter's validator.
- Any URL written to the site-map (page urls, links, form actions, `navigated_to`, error
  text) goes through one rule: a query key is redacted when it is an exact secret name or
  contains `token`, `secret`, `password`, `jwt`, `csrf`, `apikey`, `sessionid`, `signature`
  (so `auth_token` and `reset_token` are caught).
- Query keys `pw`, `pass`, `otp`, `pin` and `cookie` are redacted too, and a token in a
  hash-router fragment (`#/cart?token=x`) is redacted. A value that looks like a credential
  (JWT, bearer token, 24+ characters of letters, digits, `-` or `_`) is never used in a
  selector: not in `data-testid`/`data-test`/`data-cy`/`data-qa`, `name`, `aria-label`, `id`,
  `title`, `placeholder`, `alt`, `value`, a descendant's `alt`/`title`/`aria-label`, or the
  visible text. That rung is skipped and the next one is tried; a control with no safe rung
  keeps its positional or DOM-path `selector` and gets `css_selector: null`. A link whose href
  has a user or password (`https://user:pw@host/`) is never selected by href. Side effect: a
  long `data-testid` such as `checkout-submit-order-button` (24+ characters, no spaces) is
  treated as a credential and skipped too.
- Same-origin WebSockets are connected only with `--allow-mutations` (the scanner cannot
  inspect the messages a page sends). Off-origin ones are never connected. A socket that is not
  connected is left mocked by Playwright (the page's messages go nowhere); it is not closed,
  because closing it from the route handler could block the whole scan (a safe-mode scan of the
  golden site hung there until 2026-10-17). Test: `test_a_page_with_a_websocket_does_not_hang_the_scan`.
- Words that make a button `irreversible` also include clear cart / basket / history / all /
  data, empty cart, reset, revoke, deactivate, close account, transfer, withdraw, publish and
  archive. A plain "Remove" stays `mutating` (removing a cart item can be undone), and so does a
  plain "Clear" or "Clear search" (it only empties a field).
- Web Worker `fetch` and `<a ping>` requests go through the same method gate as the page; they
  are blocked and reported without `--allow-mutations` (service workers are disabled).
- Redacted before writing: passwords, tokens, cookies, secret-looking query parameters and
  body fields. Password, hidden and file inputs are never filled; each field is read again just
  before typing, so a box a list choice turned into a password or card box is skipped too (see
  "Card fields").
- **Secret headers are dropped by a name rule**, not a fixed list. A request header is not
  written when its name is `authorization`, `cookie`, `set-cookie` or `proxy-authorization`,
  or contains `token`, `secret`, `csrf`, `xsrf`, `auth`, `session`, `key`, `signature` or
  `password` (any case), or is a secret key by the query-key rule above. Example:
  `X-CSRFToken`, `X-Auth-Token`, `RequestVerificationToken`, `X-Amz-Security-Token`, `Api-Key`
  and `X-Session-Id` are all dropped; `Content-Type` and `Accept` are kept. This rule is a
  superset of the schema's own header check, so a kept header never makes the site-map invalid
  (`payloads.is_sensitive_header`).
- **A password in a URL** (`https://alice:secret@other.example/`, for example in an off-origin
  redirect target) is written as `https://alice:REDACTED@other.example/` everywhere a URL is
  redacted (`payloads.redact_url`): the site map and the scanner's error lines (#289).
- **Letters stay letters in a JSON sample.** A Hebrew letter is one character of the 2000, not the six of
  `\u05e9`. Example: a show page's answer has 900 Hebrew letters of description and then `isSoldOut`; as
  codes the letters filled the sample and the flag was lost. Test: `test_a_hebrew_answer_keeps_its_letters_and_its_last_keys`.
- **Body samples** (`request_sample`, `response_sample`, 2000 characters each) are scrubbed
  for secrets *inside* values too. Example: PrestaShop answers "add to cart" with
  `{"cart_url": "http://shop/cart?add=1&token=b8ec31..."}`; the sample keeps
  `add=1&token=REDACTED`. What a sample scrub catches:
  - a JSON key with a secret name (`"csrf_token": ...`), and in a form body a secret key;
  - a `key=value` pair with a secret key anywhere in a text or a JSON string (it starts the
    text or follows `?`, `&`, `;`, `#`, a space or a quote), so URLs and HTML attributes such
    as `data-token="..."` are caught;
  - the `value` of an `<input>` and the `content` of a `<meta>` whose `name` is a secret name
    (`<input type="hidden" name="token" value="...">`, `<meta name="csrf-token" content="...">`);
  - `token: ...` / `csrfToken = '...'` / `"password": "..."` pairs, `Bearer ...` and JWTs,
    in a text body **and** inside every JSON string (a `<script>` block or a stringified JSON
    config inside a JSON answer is caught too).

  Not caught: a secret under a neutral name (`?r=b8ec31...`) and a URL inside a query value
  of the request's own `url` field. Only the first 8000 characters of a body are scrubbed:
  for a non-JSON body its first 8000 characters, for a JSON body its strings in the order they
  are written until they add up to 8000 characters (later strings are left empty). The sample
  keeps only 2000 characters, so nothing visible changes, and a 2 MB answer stays fast (about
  0.02 s). JSON nested too deeply to parse is scrubbed as text. An urlencoded body longer than
  8000 characters loses its last pair too, when it has more than one (it may be cut in its name or value, #749): after a long
  `password` value is `REDACTED`, the sample can be short, and the replay reads its values as inputs.
- **A multipart body** (#730: a `FormData` POST, or a `<form enctype="multipart/form-data">` in a
  dry run) keeps its text fields, written like an urlencoded body with the same rules (a secret
  name's value `REDACTED`, every value scrubbed, 2000 characters). A **file part** keeps only its
  field name, with the value `<file>`: its file name and its content are never kept. A part that is not
  `form-data` (an `attachment`), or has a `filename` parameter (in any spelling), a `Content-Type` or
  `Content-Transfer-Encoding` of its own (a blob; an encoded value the scrub can not read), parts inside
  it, or two `Content-Disposition` headers counts as a file. Example: the laptop shop's compare sends `action`, `ids` and a CV file, and the site map shows
  `"content_type": "multipart/form-data; boundary=...", "request_body_sample": "action=shop_compare&ids=2101%2C3202&cv=<file>"`.
  The body is read as MIME by Python's own `email` parser (`multipart_pairs` in `webmcp_forge_schema/bodies.py`, #712): a delimiter
  counts only at the start of a line, so text inside a file can not make a field (this assumes what a
  browser does: it picks a random boundary that no file holds; a file that holds the exact delimiter
  line can not be told from a real field), the text after the closing delimiter is ignored, and a
  field name is read only from the parsed `Content-Disposition`.
  The parser also takes the boundary text after a bare LF or CR as a delimiter, which a browser never
  writes, so such a body (even when the text is only inside a binary file) gets no sample. A browser
  leaves a backslash in a field name as it is, but MIME reads it as an escape: when the parser has to
  repair a `Content-Disposition` header (`name="cv\"; filename="a.pdf"`), the body gets no sample
  either, because the file name could be read as part of the field name. The same is true for a
  defect of the message (a missing closing delimiter) or of a part (headers the parser could not
  read). A body Chrome sends has none of these, except when a field name ends in a backslash. Known
  limits: such a body has no sample, and a backslash inside a field name is lost (`back\slash` is
  written `backslash`). A body with a binary file is not UTF-8, so Playwright's `post_data` fails on
  it; the scanner reads the bytes instead (`post_text` in `webmcp_forge_schema/bodies.py`: UTF-8, and for a multipart body a bad
  byte replaced; a body over 2 MB is never decoded). A multipart body without a boundary, one the
  parser refuses, or one over 2 MB (`MAX_BODY`, as for every body) has no sample (`null`). Only the field names and values go in the sample. `inferred_schema.request` lists the names of
  the text parts (a file part is left out), as for a urlencoded body: `admin-ajax.php` sent as FormData
  (`action`, `ids`) gives `{"type": "object", "properties": {"action": {...}, "ids": {...}}}`, so a tool can take `ids`
  as an input (`payloads.infer_schema`, test `test_a_multipart_body_gives_its_text_field_names`). Known limit: a body of thousands of tiny parts takes seconds to read
  (20,000 parts: about 2.4 s).

## The fake values (`--allow-mutations`)

With `--allow-mutations` the scanner fills forms with made-up values so it can see what the
site's API does. They are built from the field's type and its HTML rules:

| Field | Value | Notes |
|---|---|---|
| text | `sample-<name>` | Short on purpose: sites often cap names |
| an ID number (text, tel or number; name or label `תעודת זהות`, `id number`, `id_no`, `id card`, `cardId`, `teudat`; `maxlength` 9 or more or none) | `000000018` (`forms.FAKE_ID_NUMBER`) | #459: a known test number with a correct check digit, so a page that checks the digit (Lakeside's sign-in) lets the form send |
| a text box whose placeholder is a date format (`DD/MM/YYYY`, `MM-DD-YYYY`, `YYYY.MM.DD`) | 15 January 1990 in that format (`15/01/1990`; `forms._masked_date`) | #459: Lakeside's sign-up asks for the birth date in a text box |
| textarea | `sample-<name>` padded to at least 30 characters | Messages commonly need a minimum (for example 20) |
| email | `scan+<name>@example.com` | Only `a-z0-9` of the name is kept, so it stays a valid email: `contact[email]` gives `scan+contactemail@example.com`, a name with none gives `scan@example.com`. Shortened if `maxlength` is small |
| tel | `+972500000000` | Padded with zeros to `minlength` |
| number | the `min`, or `7` (or the `max` if it is below 7) | |
| date / url | `2030-01-15` / `https://example.com/` | |
| select / checkbox | first non-empty option / checked | |
| a `hidden: true` field (a spam trap) | nothing: left empty | See "Fields a person cannot see" |

- `minlength` pads the value up to that length, and `maxlength` cuts it. If they clash, `maxlength` wins.
- `pattern` is **not** understood (a value cannot be built from a regex). When the fake value
  breaks it, the browser refuses the form, so the scanner does not send it and reports
  `browser validation blocked the submit: <fields>` (see "How a scan works").
- Rules that live only in the site's own code cannot be seen in the HTML. They show up as an
  error answer (for example `400 Message must be between 20 and 2000 characters`). The scanner
  saves that answer, and the drafter reads it (see the drafter README).
- Password, hidden and file fields are never filled, and neither is a field marked `hidden: true`.

When the site rejects a fake value and its answer names the field (`422 Phone must be 10 to 15
digits`), `--retry-rejected` sends the form once more with another value for that field. See
"Retrying a rejected submit".

## Dry press in safe mode (`--dry-press`, #367)

Example: on Lakeside run 5 the safe scan found 338 buttons marked `mutating` (119 have no words:
filters, accordions, search openers) and pressed none (`mutation_not_allowed`). So it never saw the
events filter or the phonebook search, and the explorer found them with a model (3M tokens).

With `--dry-press` (safe mode only, without `--allow-mutations`) each `mutating` plain button is
pressed inside the same protection as a dry run (`protected`, see the next section): every write is
refused, reads pass (also a POST the permission file names in `read_posts`, #339, as in every dry
run), every navigation is refused until the page is replaced, and the page and its
storage are put back after (`dry_press` in `presses.py`). The press is kept as a click: `clicked: true`
and a `result` with `dry_press: true` (what changed, the reads it sent). Each write it tried is a
`not_sent` request with its body, and its id is in the result's `request_ids` too, so the agent sees
that the button writes. A beacon or keepalive request the in-page blocker refused (also one the
pressed page sent as it unloaded, `pagehide`) is judged too. A same-origin one sent during the click
is kept as `not_sent` with its method and URL (the in-page log has no body); one sent as the clicked
page unloaded is only judged, because a site's "page leave" beacon follows every press and is not the
button's write (on the golden site it made 139 false `not_sent` writes). The unload entries are read in the
script-free clean-up page, before the real page loads again, so a beacon the page sends on every
start-up is not counted as the button's. A navigation the press tried (the
guard refuses it during the press, `guard.nav_refused`) becomes `navigated_to`, and a same-origin GET
target is queued like a link. A refused redirect hop to a GET that deletes or logs out
(`/preview` -> `/delete-account`) is kept as `not_sent` and judged too. A write, a refused beacon or a log-out whose method or path says
order, pay, delete, log in or log out (`request_risk`) makes the button `irreversible` or `auth`: then
it has no result, stays `clicked: false`, and `not_explored` says `dry press: it tried POST
/api/orders; never pressed for real` (the same rule as "Look before pressing a button without words").
Never pressed: an `irreversible` or `auth` control, a link, a control that is not a plain button, or any
button while a WebSocket is open (then `mutation_not_allowed`, `dry press could not run: ...`). Each press
uses the page's action budget. Like `--dry-run-irreversible`, it needs `"scope": "write"` in the
permission file. Tests in `tests/test_dry_press.py`.

The in-page blocker's switch (`window.__webmcpForgeDry`) only turns on: once on, it stays on in that
document until the document is replaced. `arm(False)` only clears the sessionStorage flag a new
document starts from. Before #367 a page could call `__webmcpForgeDry(false)` in a `pagehide` handler and
then send a keepalive `GET /delete-account`, which passes no router as the page unloads (this
affected `--dry-run-irreversible` too). A secret token does not help: every value the crawler passes
into the page's own JavaScript world can be read by page code (a setter on `Object.prototype`, a
replaced array iterator). `test_page_code_cannot_turn_the_blocker_off_during_a_dry_press` fails without
this rule. The cost: after a dry run, the page loaded again keeps its blocker on until the next page
load, so its own beacons and keepalive requests are refused a little longer (fail closed).

## Dry log-in and sign-up (`--dry-auth`, #459)

Example: the Lakeside sign-in page asks for an ID number and has a "get code" button that sends a
one-time code by SMS. Without the flag the scanner marks that button `auth` and never presses it. With `--dry-auth` it presses
it with every request refused, so the site map shows what the button tries to send. The drafter still makes no
log-in or sign-up tool from it, only `go_to_login` (`drafter/README.md`, #607):

```bash
uv run webmcp-forge-scan http://localhost:8090 --site-id golden-fork-local --dry-auth
```

- **Buttons.** Each `auth` plain button (log in, get a code, sign up) is pressed as a dry press
  (`dry_auth_press` and `dry_press` in `presses.py`, inside `protected`). The action gets
  `clicked: true` and a `result` with `dry_auth: true`; each request it tried is a `not_sent` request,
  and its id is in the result's `request_ids`.
- **Forms.** Each `auth` form (a log-in form, a form with a password field, a sign-up form, and with
  `--dry-auth` also every form on a page whose path says sign in or sign up, `/sign-up`, `/login`:
  Lakeside's sign-up button only says "המשך", continue) is filled
  with the usual fake values and its submit is clicked as a dry run (`dry_run_form` in `dry_run.py`).
  Just before the click the live submit is read again (`crawl_shared.auth_press_ok`): a fill that
  turned it into Pay or Log out stops the click. A `keepalive` fetch or a beacon the submit sent (the
  in-page blocker refused it) is kept as `not_sent` too, with its method and URL only (the in-page log
  has no body). A standard form sent to a sister host is kept, not dropped as `off_origin`.
- **Identity forms.** The name `cardId` (an ID card) reads as a credit card in every scan, so
  Lakeside's sign-in and sign-up forms are a `checkout`. With `--dry-auth` only, an
  `irreversible` form is an `auth` form when it is an identity form (`crawl_shared.identity_form`)
  and its live submit asks for a log-in or sign-up (auth words, or a `/sign-in` or `/sign-up` page)
  and does not say order, pay, delete or log out. An identity form needs positive proof: a label
  says ID number (`תעודת זהות`, `id number`, `identity number`, `national id`), no field is a card
  field (`sensitive`), and no label or placeholder (what a person reads) says card, credit or expiry
  (`RAW_CARD`, `כרטיס`, `אשראי`, `תוקף`). A form with a stored card (`card_id` labelled "Saved card")
  or a card number is never one. Without `--dry-auth` nothing of this applies (Codex review).
  A password field gets the fake password `WebMCP Forge-fake-1` (`forms.FAKE_PASSWORD`; the recorder hides
  password values). What the submit tried is in the form's `submit_request_ids` (`not_sent`), and the
  form gets `dry_auth: true`. It stays `submitted: false` and in `not_explored` as `auth`.
- **Every request is refused, GET too** (`guard.dry_auth`): from the click until the pressed page is
  replaced, nothing leaves the browser, because a site can send the SMS with a GET. A request to the
  site or to a sister host (a log-in often posts to an `api-` host) is kept as `not_sent`, with its
  body; a load of an image, a style or a script is refused and not kept, and so is a GET of a static
  file (`.svg`, `.png`, a font, `.css`, `.js` ...: Angular reads its icons with an XHR; `.json` is kept). A request under
  `never_touch` is refused and never kept. A navigation the press tried becomes `navigated_to`, but
  it is never opened (that GET may send the code itself), and neither is a URL the press set with
  `history.pushState`. The page and its storage are put back after, as for every dry run, and with
  `--dry-auth` also the cookies (`put_cookies_back`): a cookie the press set ("code pending") could
  make the page's start-up send the code when the page loads again. When the cookies cannot be read
  or put back, the page is not loaded again and the scan stops there (`not_explored` says `dry auth:
  the cookies could not be put back`); what it recorded so far is kept. An auth button is read again
  right before its click too (the clean-up snapshot gives the page time to change it).
- **Which controls are auth.** The usual log-in and sign-up words, and since #459 also the words of a
  one-time code: `get code`, `send code`, `verification code`, `one time code`, `otp`, `קוד אימות`,
  `קוד חד פעמי` (`risk.AUTH_KEYWORDS`). Lakeside's button "קבלת קוד אימות" is one. Without
  `--dry-auth` such a control is never pressed, as for every `auth` control. An ID-number field gets a
  fake ID with a correct check digit (`000000018`, see "The fake values").
- **Never pressed:** a control whose words say log out, order, pay or delete (`risk.says_logout`,
  `risk.says_irreversible`, Hebrew `התנתק` too) or whose icon says log out or delete
  (`code_names_get_risk`: `fa-sign-out`, a trash can), a button without words, a link (the crawl
  opens it by GET), a form with a card field, any control while a WebSocket is open. A press that tried a log-out (`is_logout_request`) or a request that says order,
  pay or delete gets no result and goes to `not_explored`, as with `--dry-press`.
- `--dry-auth` works with and without `--allow-mutations` (an auth control is always only dry), and
  it needs `"scope": "write"` in the permission file. The site map records it as
  `scan.options.dry_auth`. A real log-in (to see the pages behind it) and the code step are not part
  of it.
- **Log-in and sign-up pages first (#528).** Example: the Lakeside run `run10-dry` started on `/`
  and spent its 50 pages before it reached `/sign-up` (it was queued, and got `limit_max_pages`), so the
  draft had no sign-up tool. With `--dry-auth` the next page is the oldest queued page whose path says
  log in or sign up (`/sign-in`, `/x/register`; the path rule of the forms above,
  `request_risk("POST", url) == "auth"`), at any depth. Only then the usual order (2 pages of each family
  first, the oldest of the smallest depth; `next_by_family(..., auth_first=True)` in `crawl_loop.py`).
  Only queued pages move: a link, a sitemap URL, a redirect, the page of a plain button. The page of an
  auth button is never queued (its GET may send the code, see "Buttons" above), so a sign-up page that
  only an auth button opens is still not scanned. Good: `/sign-in` opens early, and a `/sign-up` it links
  to opens right after. Bad: a page linked from such a page gets that page's depth plus one, even when
  a shorter path to it is found later, so near `--max-depth` it can be skipped. A sitemap's `/login` can
  open before the start page. A link whose words say sign up but whose path does not (`/p/123`) is not
  moved, and an API path (`/api/login`) in the queue would move too. Because the auth pages open
  early, the queue is no longer sorted by depth: when every family has 2 pages, the oldest page of the
  smallest depth is taken, not the oldest page (Codex review). Tests:
  `test_dry_auth_takes_the_log_in_and_sign_up_pages_first_at_any_depth`,
  `test_without_dry_auth_the_order_does_not_change` and
  `test_the_fallback_takes_the_smallest_depth_also_when_the_queue_is_not_sorted` in `tests/test_page_families.py`.

Tests in `tests/test_dry_auth.py`: a local page with a "get code" button (GET), a log-in form (POST),
a sign-up form (a native POST) and a log-out button; pages like Lakeside's sign-in and sign-up;
the holes the Codex review found (a `pushState` URL, a cookie the press set, a `keepalive` submit, a
log-out icon, a submit that turns into Pay); and a scan without the flag that never sends a
`card_id` or `cardId` form. The site's hit log has no hit to any of them.

Limits: a request the page sends as it loads, or a link the crawl opens by GET, is outside the
press, so a site that sends a code on a page load is not protected by this flag (use
`never_touch` for such a page). A code the site would send by an image or a static file (`/otp.svg`)
is refused but not kept.

## Dry run of irreversible buttons (`--dry-run-irreversible`)

Example: the golden site's checkout page has a **Place order** button. The scanner never clicks it
(it is `irreversible`), so the order request used to be known only from the JavaScript bundle, and
the agent had to guess its body as `{payment_method_id}`. With this flag the scanner clicks it
**while the guard refuses every write**, and keeps the request the page tried to make:

```json
{ "id": "r59", "method": "POST", "path_template": "/api/orders", "status": 0, "not_sent": true,
  "request_body_sample": "{\"payment_method_id\": \"pm_card_4242\", \"slot\": \"18:00-18:30\",
                          \"address\": {\"name\": \"sample-name\", \"street\": \"sample-street\", ...}}",
  "response_sample": null, "triggered_by": "form:f51" }
```

How it stays safe (each point has a test in `tests/test_crawler.py`):

- While a dry run is on, `_OriginGuard.http` aborts every request that is not GET, HEAD or OPTIONS,
  and keeps its method, URL, headers and body. It runs before the `--allow-mutations` check, so it
  works the same with and without that flag.
- **A GET whose path says it changes something** (`GET /delete-account`, the same word rules as
  links) is refused too during a dry run, and kept as a `not_sent` GET. A navigation to it is
  cancelled, and so is a redirect to it (`GET /api/preview` answering `302 /delete-account` is not
  followed). A GET with a neutral path still goes through: a site that deletes on `GET /x?id=1` is
  not caught (the same limit as for links). So a page that books with a GET fetch
  (`fetch("/api/reserve?name=...")`) can still book during a dry run or a dry probe: the guard
  cannot tell it from a read the page needs (a list of free time slots).
- **No new page during the click.** From the click until `about:blank` has replaced the clicked page,
  the guard refuses **every** navigation (any frame or tab, any method, any path, `GET /results`
  too) and keeps it as a `not_sent` request. Example: a Place order button that sends
  `<form method="get" action="/results">` while hiding the submit from the scanner's script is
  refused here. A click has no reason to load a new page for the scanner. The crawler's own loads
  (the script-free page and the reload) come after this window, under the rules above.
- **WebSockets.** A message on an open socket is not a request the guard can refuse. The guard
  remembers the same-origin sockets it connected; while any is open the dry run is **skipped**
  (nothing is clicked), and no new socket is connected during a dry run.
- **Beacons and keepalive requests** sent as the clicked page unloads do not pass the router. A small
  script in every page refuses them while a dry run is on: every beacon and **every** keepalive
  `fetch`, a GET too (`fetch("/delete-account", {keepalive: true})` on unload). The crawler turns it on
  in every frame of every open page (an embedded same-origin checkout frame unloads with its parent)
  with `window.__webmcpForgeDry(true)`, and in each popup before closing it. The switch lives in the
  script's own variable, so a page that calls `sessionStorage.clear()` cannot turn it off; a document
  that starts during the dry run reads a copy in `sessionStorage` once (unreadable storage counts as
  on), and because a page may have cleared that copy before leaving, the guard also adds one
  `<script>` line at the top of every HTML page it serves during a dry run (after the doctype) that
  turns the switch on before the page's own scripts run. The script is in every page, with or without `--allow-mutations` (without it, it also refuses
  every beacon and every keepalive request whose method is not GET, HEAD or OPTIONS, all the time). The
  `fetch` wrapper builds one native `Request` from the page's input and init (with the browser's own
  `Request` and its `method`, `url` and `keepalive` getters, kept before the page runs, so redefining
  `Request.prototype.keepalive` changes nothing), reads them once, and sends that same `Request`
  (#271). With a `never_touch` list a keepalive request is copied once with `redirect: "error"` (from
  an init with no prototype, so a page's `Object.prototype.method` cannot slip in); `fetch()` with no
  argument goes straight to the browser, which rejects it. So an init
  whose getter answers "no keepalive" to the first read and "keepalive" to the next cannot look like a
  plain fetch and leave as a keepalive POST (`test_unload_keepalive_with_a_changing_getter_is_blocked`,
  fixture `keepalive-getter.html`; `test_unload_keepalive_cannot_hide_behind_the_page_prototypes`,
  fixtures `keepalive-proto.html` and `keepalive-inherit.html`; `test_the_in_page_blocker_parses`
  runs `node --check` on each version of the script).
- **Nothing the click started can write later.** In order, while writes are still refused:
  1. the clicked document is replaced by `about:blank` (its timers and retries die with it; its
     unload handlers run now, under the blocker);
  2. the page's `localStorage` and `sessionStorage` are put back as they were before the click, in
     an empty same-origin page with no scripts that the guard makes itself (the site is not asked).
     So an order the click queued there, even one the unload handler wrote, is not seen by the
     reloaded page's start-up code;
  3. the page is loaded again; if its storage still differs, steps 1 to 3 run once more.

  In step 2 the scanner also looks at **IndexedDB** (a small database inside the browser) and
  **Cache Storage**. Example: a checkout keeps the order in IndexedDB and sends it on the next page
  load. Before the click the scanner takes a fingerprint: each database's version, and per store the
  number of records and a hash of every record (key and value; a Blob by its bytes); for each cache
  a hash of every entry (request, status, headers and body). After the click, in the script-free page:
  - a database or cache that was **not there before** (an "outbox" the click made) is deleted;
  - a **database** that was there and changed (or that the click deleted) is **put back** from a
    copy (see "Putting a changed database back" below). A database that did not change is not
    touched at all;
  - a **cache** that was there and changed, or a database that cannot be put back, turns writes off
    for the rest of the scan (`writes_off`, as below) and `not_explored` says
    `dry run: IndexedDB or Cache Storage changed and could not be put back (<why>); every write is refused for the rest of the scan`.
    `<why>` is one of a few fixed phrases, for example `the database is too big to copy, over 5 MB`,
    `it holds a value that cannot be copied`, `Cache Storage changed, and a cache is never put back`
    (never the site's data);
  - It also counts as changed (fail closed) when it cannot be read fully: the browser refuses, a
    step takes more than 4 s, a value has a cycle, a store has more than 5000 records or a cache more
    than 5000 entries, Blobs and bodies add up to more than 5 MB, or the snapshot before the click
    failed. "Unreadable" before and after is not "the same".

  **Putting a changed database back.** Example: `/idb-change` (a test page) has a database `orders`
  with 2 orders, each with a date and a receipt Blob. Place order adds a third one, and the next
  page load would send it. With the dry run on, the scanner:
  1. just before the click, in the live page, copies every IndexedDB database of the origin
     (`_IDB_COPY_JS`): name, version, each store's `keyPath`, `autoIncrement` and indexes, and every
     record as `[key, value]`. Values JSON cannot carry are tagged: `{"$date": ms}`,
     `{"$blob": base64, "type": "text/plain"}`, `{"$bytes": base64, "kind": "Uint8Array"}` (also
     `ArrayBuffer`, the other typed arrays and `DataView`; a view of only part of a larger buffer is
     refused, because it would come back as a buffer of its own size), `{"$map": ...}`, `{"$set": ...}`, and
     `undefined`, `NaN`, `-0`, BigInt. Keys may be numbers, strings, dates, arrays or bytes;
  2. after the click, in the script-free page of step 2 (the clicked page is already gone, and the
     reloaded page has not started, so no page script sees it), deletes each changed database,
     opens it again at the same version, makes its stores and indexes, and puts every record back
     with its key (`_IDB_REBUILD_JS`);
  3. copies it again and compares with the first copy, then takes the fingerprint again and
     compares with the one from before the click. Only if **both** are equal do writes come back on.

  Any problem means writes off, as before, never a half-rebuilt database that counts as clean: a
  value that cannot be tagged (a `CryptoKey`, a `File`, a `RegExp`, an array with holes, a cycle, a
  typed array that sees only part of its buffer, or one object used twice in a record: in
  `{ref: x, map: new Map([[x, "works"]])}` a copy would make two objects of `x`, and the page's
  `map.get(record.ref)` would find nothing),
  more than 5000 records in a store or 5 MB in all (the same caps as the fingerprint, but the copy
  counts every value, not only Blobs), a step longer than 4 s, a browser error, or any difference
  in the check. The copy is the site's data: it stays in the scanner's memory during that one
  clean-up and is then dropped; it is never written to `site-map.json` or a log. It is only taken
  when a dry run (or a `--fill-dependent` protected fill) is about to happen, and only when the
  origin has at least one database.

  Good: a site that keeps orders or drafts in IndexedDB no longer turns the rest of the scan
  read-only after one dry run. Bad: the **auto-increment counter** of a rebuilt store starts after the
  highest key it holds, not where the site left it (example: the site added order 3, then deleted
  it; the site's next order would be 4, after the rebuild it is 3). Copying is also extra work
  before each dry run on a site with databases (up to 5 MB read into the scanner).
  Cache Storage that changed is still not put back (planned).

  Good: an order waiting in IndexedDB or Cache Storage can never be sent. Bad: a site that writes
  Cache Storage on every click, or keeps a database too big or too odd to copy, turns the rest
  of an `--allow-mutations` scan read-only; the `not_explored` line says why. The check runs once,
  before the page is loaded again: what the reloaded page writes at start-up is a normal page load.

  Only when `about:blank` really replaced the clicked document (and IndexedDB and Cache Storage are as
  they were) are writes allowed again. When only IndexedDB or Cache Storage could not be put back,
  the clicked page is gone, so the scan goes on with every write (a page's own start-up writes too)
  and every GET with a deleting path refused for the rest of the scan (`writes_off`), and the
  in-page blocker stays on (a later dry run that cleans up fine does not turn it off).

  **The clicked page could not be closed: the scan stops.** Example: Place order starts a timer
  that loads `/results?commit=1` 1.5 s later, and `about:blank` fails to replace that page. The
  page is still alive, and a GET with a harmless path would normally be let through. So the guard
  stays exactly as during the click: every write **and every navigation** stays refused (`dry_run`
  and `click_window` stay on), writes go off, and the scan **stops** right there. Nothing more is
  clicked or loaded; what was recorded so far is kept and the site-map is written as usual.
  `not_explored` says `dry run: the clicked page could not be closed; every write and navigation is
  refused, and the scan stops here`, and each page still waiting in the queue gets reason `error`
  with `not visited: the scan stopped after a dry run whose clicked page could not be closed`.
  Good: a page the scanner cannot close can never write or navigate later. Bad: the rest of the
  site is not scanned (run it again). Known limit: a page with a `beforeunload` ("leave this page?")
  prompt also makes the move to `about:blank` fail, so such a page ends the scan after its dry run;
  that is safe but not rare on checkouts that warn about unsaved changes. Planned fix: accept that
  prompt only while leaving the clicked page.
- Only a real **button** is clicked: `<button>` or `<input type=button|submit>` with no `href`, not
  inside a link and not `role=link/menuitem/tab`. Never a link (a GET could do the damage itself),
  never a form with a password field, and never a form without a submit button.
- **Standard HTML forms** (`native`: a `<form>` the browser sends itself and then loads the answer).
  Example: the golden **Book now** form is `<form method="post" action="/reserve">`. The scanner fills
  it, presses Book now, and the browser does **not** send it; the site-map gets
  `{"method": "POST", "path_template": "/reserve", "not_sent": true, "request_body_sample": "name=sample-name&...", "triggered_by": "form:f12"}`.
  How: the same in-page script has a second switch, `window.__webmcpForgeForms(token, "on")`. The crawler
  turns it on in every frame of its page just before the click. Right after the click it only
  **takes** what was kept (`"take"`); the switch stays on until the page is thrown away, so a
  `form.submit()` the page fires 3 s later is still caught. There is no "off": a page that starts
  later starts with it off (it is not in `sessionStorage`). `token` is a random secret made for
  each scan and written into the script, so page code cannot turn the switch, or empty its list.
  The script takes `addEventListener`, `removeEventListener`, `preventDefault` and the event getters
  it needs when it starts, before any page script could replace them. It is armed only in the
  scanner's own page and the frames present when the dry run starts; a popup is closed (see
  `_close_popup`) and a frame the click adds is covered by the guard. With `--fill-dependent` the
  switch is on during the protected fill too, so a `form.submit()` fired by a field change becomes a
  `not_sent` record instead of a request. While it is on:
  1. a `submit` listener on `window`, added when the switch turns on (so after the page's own
     listeners), cancels a submit the page did not cancel itself and keeps
     `{method, action, enctype, body}` (the body from `new FormData(form, submitter)`, encoded as the
     form's `enctype`; for a GET form the fields go in the address instead). Only real submit events
     count (`isTrusted`), and a submit that cannot be read is still cancelled (fail closed);
  2. `form.submit()` (which fires no submit event) is replaced by a function that keeps the same
     record and sends nothing.

  "take" hands the records to the crawler, which keeps them like the guard's own
  (`not_sent`, status 0). A form that sends to another origin is reported as `off_origin`, not kept
  (it is counted as a refused send, so a dry probe drops its messages, see below).
  A page that cancels the submit itself and calls `fetch` is left alone: the guard refuses that
  fetch as for any dry run, so it is recorded **once**. The guard stays the backstop: if a page hides
  the submit from the listener (`stopPropagation()`, a capture listener on `window`), the browser
  navigates and the guard refuses it ("No new page during the click", a GET with a neutral path
  too) and cancels the navigation; the page is thrown away and loaded again as after every dry run.
  A submitter's `formaction`, `formmethod`, `formenctype` win over the form, and a field named
  `action` or `method` cannot hide the real ones. `formtarget=_blank` opens no tab. Multipart forms (#730): the listener writes the body the browser
  would send (every line end in a name or value as CR LF, as Chrome sends it), with each file field as
  a part with an empty file name and no content (the file is never read), so the sample keeps the text
  fields and `cv=<file>` (see "A multipart body" above).
  `method="dialog"` sends nothing and is left alone.
- **No card entry.** A form is skipped when a field's name, label or placeholder mentions a card
  (`card`, `credit`, `debit`, `cc-`, `cvv`, `cvc`, `csc`, `iban`, `expiry`, `exp`, `pan`). It reads wide on
  purpose (a "Gift card note" is skipped too); a miss means a fake value is typed into a form whose
  write is refused anyway, but the scanner never knowingly types card data. This rule is the same in
  every scan: Lakeside's ID-number field `cardId` counts as a card here too. Only `--dry-auth` looks
  closer (an "identity form", see "Dry log-in and sign-up").
- The control stays `clicked: false` / `submitted: false` and in `not_explored` as `irreversible`.
  The only new thing is the `not_sent` request.

What the record means: method, path and the body keys are real. There is no answer (`status` 0,
`response_sample` null). The body values are the scanner's fake values (the default time slot, the
first payment method). The drafter builds a consequential, approval-needing `api_call`
from it with a review note ("built from a dry run").

Tests: `tests/test_crawler.py` (`test_dry_run_*`: the fixture server sees no POST at all, with and
without `--allow-mutations`; a form with a card field is not touched; off by default; a GET to
`/delete-account`; a page that clears `sessionStorage`; an order queued in `localStorage`; an order kept
in IndexedDB that cannot be copied (`test_dry_run_turns_writes_off_when_the_click_changed_indexeddb`,
a `CryptoKey`) or in a database the click created (`test_dry_run_deletes_a_database_the_click_created`);
a changed database put back (`test_dry_run_puts_a_changed_indexeddb_back_and_keeps_writes_on`,
`test_idb_put_back_*`: dates and Blobs, indexes, key paths and auto-increment stores, an unchanged
database not rebuilt, the fallback for 6000 records, for 7.5 MB, for a `Uint8Array` view of part
of a larger buffer (`?view=1`) and for one object used twice in a record (`?alias=1`); fixture
`tests/fixtures/site/idb-change.html`, which reports what its databases hold with
`GET /api/idb-seen`), no rebuild when nothing changed, no copy without a dry run; writes stay
off when the clicked page cannot be closed, and the scan stops there: a late navigation of that
page is refused and the pages left in the queue are reported
(`test_a_late_navigation_of_a_clicked_page_that_could_not_be_closed_is_refused`,
`test_the_scan_stops_when_the_clicked_page_could_not_be_closed`, fixture `checkout-stuck-nav.html`); a redirect to a deleting GET; a keepalive GET on
unload; an embedded frame; an order written to storage while the page unloads; a page started after
`sessionStorage.clear()`; a start-up write after `writes_off`; a later dry run after `writes_off`; both now reach `writes_off` through a database that could not be put back, because a page that could not be closed stops the scan).
Standard HTML forms: `test_native_*` (a POST form, with and without `--allow-mutations`, and
`form.submit()` called by a script: both also check the guard never saw the request, so the record
came from the in-page catch, not from the guard's backstop; a page that
sends the form itself with `fetch`, recorded once; GET forms to
`/unsubscribe` and to a neutral `/results`; off without the flag; a page that hides the submit
event, where the guard refuses it and the next form on the page is still submitted normally; a
capture listener that hides a GET to `/results`; a `requestSubmit()` and a `form.submit()` 3 s after
the click; page code that replaces `addEventListener`/`preventDefault` and tries to drain the switch;
`formaction`/`formmethod` with shadowing fields, `method="dialog"`, multipart, `formtarget=_blank`).
`test_dry_run_click_cannot_load_a_new_page`: the click's navigation to `/chain-next` is refused.
Fixture pages: `tests/fixtures/site/dry-native*.html`.
Four Codex reviews (2026-10-16 and three on 2026-10-17) found the cases these tests cover. Most of
the newer tests were checked to fail with their fix undone, not all: the tamper test
(`test_native_dry_run_page_code_cannot_break_or_drain_the_catch`) was not shown to fail with the
hardening undone. The two `test_native_*` tests above were shown to fail with the in-page catch
removed (the submit listener, or the `form.submit` override) on 2026-10-18.
A dry run also reads the form's fields again just before the click (`live_fields`), so a card,
password or login field the fill made the page add stops the click even without `--fill-dependent`
(`test_dry_run_never_clicks_a_form_whose_fill_reveals_a_card_field_without_fill_dependent`).
Limits: only the controls the crawl reaches. A checkout that needs a cart or a saved address
only works if the earlier steps happened in the same scan (with `--allow-mutations` they usually do).

## Probing a limit (`--probe-limits`)

Example: a comment form that accepts "sample-comment" but answers `400 comment must be at least 5
characters` to a short text. The HTML has no `minlength`, so nothing in the page says so, and the
scanner's long fake value never triggers it. With this flag, after a mutating form was **accepted**
(a 2xx write), the scanner submits it **once more** with a one-character text and records the
answer like any request (`status` 400 and the message in `response_sample`).

- The real second submit needs `--allow-mutations`. Without it, `--probe-limits` only runs the
  **dry probe** below (nothing is sent). One extra **submit** per form. Skipped when the first submit was not a
  write the site accepted, when the form has no text field, when the browser's own validation would
  refuse the short text, when the form's risk is no longer `mutating` after the fill (a
  multi-step form whose button became "Pay" is never clicked as a probe), and when the form would now
  send to another address than the one the site accepted (a script set `form.action` to `/api/pay`).
- Cost: one more write if the site accepts a one-character text (a second comment, a second
  message). Filling the fields and the reload below can also make the page send writes of its own
  (autosave, start-up requests); those are not capped. That is why it is off by default.
- The page is reloaded afterwards, because the short text and any message left on the page would
  change the controls the crawl looks at next.
- A limit checked in the page's script alone sends no request. So the scanner also keeps the text the
  page **shows** after the short submit, as the form's `probe_messages` (see below).

### Messages after the short submit (`probe_messages`)

Example: a note form whose script says "Name must be at least 3 characters" and sends nothing. After
the short submit the scanner looks for text that was not on the page before and belongs to the form:
small text blocks inside it, the elements its fields point to (`aria-describedby`,
`aria-errormessage`), and `role=alert` anywhere (an alert that appears right after the submit). Other
status regions of the page are not read. New texts go on the form:

```json
{ "id": "f3", "probe_messages": ["Name must be at least 3 characters"] }
```

- At most 5 messages, each cut to 200 characters. Text that looks like a token is dropped; numbers of
  5 or more digits become `[number]` and e-mail addresses `[email]` ("Your code is 123456" is not
  written down). "At most 1000 characters" stays as it is.
- The scanner does **not** read a number out of the text. The agent decides, and adds a review note
  (see the drafter README).
- It is text from the site: the agent is told it is data, never instructions.
- Only with `--probe-limits` (it is part of the same extra submit, or of the dry probe below).

#### Forms the scan does not send: the dry probe

Example: "Book now" is never submitted, so before this its messages were never seen. Now, with
`--probe-limits --dry-run-irreversible`, the scanner fills it with the one-character text and presses
the button **as a dry run**: every write is refused, nothing reaches the site, and any new message
the page shows ("Name must be at least 3 characters") goes into `probe_messages` exactly as above.

Which forms (`dry_probe` in `probes.py`, called from `explore_forms` where a form is left unsent):

| Form | Flags needed |
|---|---|
| `mutating` (a note, a comment) in safe mode | `--probe-limits` without `--allow-mutations` |
| `irreversible` (Book now, Place order) | `--probe-limits --dry-run-irreversible` |
| `mutating` with `--allow-mutations` | none: it is really sent, so it gets the real probe above |
| `auth` (login, sign-up: `kind_hint` login), any password field | never |

Example of what is kept and what is not: a note form whose script says "Name must be at least 3
characters" **without sending anything** gets that message. A form that sends the short text, has
the request refused, and then shows "The note could not be saved." gets **nothing**: that message is
about the refused request, not a limit.

- It runs through the same protection as every dry run (`protected`): writes and navigations are
  refused during the click, a standard form's submit is caught in the page, then the page is
  replaced by `about:blank`, its storage put back and the page loaded again.
- Never for a form with a password field, a `sensitive` field or anything the wide card list matches,
  without a text field, without exactly one form element and one plain submit button, or while a
  WebSocket is open (same refusals as the dry run of irreversible buttons), and never for a login
  or sign-up form (`kind_hint` login; the dry run of irreversible buttons refuses those too). If,
  after the fill, the form holds a password field (typing revealed one) or looks riskier than before
  (the button became "Pay"), it is **not clicked**; the dry run of irreversible buttons also checks for
  a revealed password field. Just before the click both read the form's fields again from the page
  (`live_fields`) and stop when one is a card, password or login field: the short text may make the
  page add a card number field, and the form may not have been looked at on this page (the same form
  was looked at on an earlier page). A native form the browser itself would refuse (for example
  `required`) is not clicked.
- Messages are kept **only when nothing had to be refused from the start of the fill until the
  messages are read** (a write, a navigation, a beacon, a standard form's submit caught in the page,
  or a send to another origin: a fetch or XHR the guard aborted, or a standard form whose action is
  on another site; these are counted in `guard.refused_off_origin`, see `refusals`). The count is
  taken before the short text is typed, so a send an input handler tries while typing counts too.
  Example: each keystroke makes the page `POST /api/check` and show "Name must be at least 9
  characters"; that POST is refused, so the message (the answer of a check that never ran) is
  dropped. When nothing was refused, the page checked the short text by itself, which is a real
  limit. Otherwise the messages are dropped (fail closed), so an error the page shows because its
  send failed is never kept.
- A request the click tries is refused and recorded as `not_sent`, with the short text (`x`) in its
  body: it shows the rejection path too. So a `not_sent` request can now come from any form the scan
  does not send, not only from an irreversible button.
- With all three flags on (`--fill-dependent --dry-run-irreversible --probe-limits`, here also with
  `--allow-mutations`), the irreversible form of `/branch-hide` (one select that shows an address for
  Delivery) goes through three protected cycles (the fill loop with branching, the dry run, the dry
  probe) and gets two `not_sent` requests from the clicks: one with the long sample values, one with
  the short text; the address stays empty in both and nothing is sent
  (`test_all_flags_together_on_branch_hide`). A form with no field that can drive others (no select,
  checkbox, radio or date) gets no look (two cycles); a card form gets no click at all (`test_all_flags_together_never_click_the_card_form`).
- Once per form (same signature) per scan. The signature is taken in `explore_forms` before the look
  adds the fields it found, so the same form on the next page (where the look is skipped) matches it
  and is not probed again (`test_a_form_on_two_pages_is_dry_probed_once`). Messages are masked and
  capped as above.
- On the golden site the Book now form (`/reserve`) shows no message for a one-letter name (the
  site checks it only on the server), so it gets no `probe_messages`; its short `POST /reserve` is
  recorded as `not_sent`.

Tests: `tests/test_crawler.py` (`test_probe_limits_*`, `test_probe_keeps_the_message_the_page_shows_for_a_short_text`,
`test_without_a_probe_there_are_no_probe_messages`, `test_unsent_form_gets_probe_messages_from_a_dry_probe`,
`test_dry_probe_*`), fixture `tests/fixtures/site/probe-unsent.html` (a Book now form, and a card form
and a password form that must never be probed), `probe-reveal.html` (typing the name reveals a
password field: never clicked), `probe-refused.html` (the page sends and shows an error after the
refusal: no messages kept), `probe-offsite.html` and `probe-offsite-form.html` (the same, but the page
sends to another site with `fetch` or a standard form: no messages kept), `probe-input-post.html`
(typing makes the page POST a check and show its answer: no messages kept), `probe-card-reveal.html`
(typing the name adds a card number field: never clicked; `dry-card-reveal.html` is the same with
Book now), `probe-dedupe.html` (served at `/probe-dedupe-a` and `/probe-dedupe-b`: probed once);
`dry-native.html` covers a standard HTML form.

## Retrying a rejected submit (`--retry-rejected`)

Example: the golden site's waitlist form only takes a phone of 10 to 15 digits, and only its server
knows that. The scanner types `+972500000000`, and the site answers
`422 {"error": "Phone must be 10 to 15 digits"}`. With `--retry-rejected` the scanner sees that the
message names the **Phone** field, reloads the page, fills the form the same way, puts `0501234567`
in Phone, and sends it again. The site answers `201`. Now the scan holds both a refused call and a
working one, and the form records what happened:

```json
{ "id": "f12", "retry": { "field": "phone", "value": "0501234567", "status": 201,
                          "request_ids": ["r17"], "accepted": true } }
```

When it retries (all must hold):

- `--retry-rejected` **and** `--allow-mutations` (the retry is a second write).
- The first submit sent a **write** (POST, PUT, PATCH, DELETE) that got **400 or 422**, and none of
  its writes was accepted (2xx). A refused read (a `GET` check before the write) never counts, and a
  form the site already accepted is never sent again. 401/403 (a sign-in wall), 404, 409 and 429
  are never retried.
- That answer's `response_sample` (already scrubbed of secrets) names **exactly one** field of the
  form, by its label or its name as a whole word (`party_size` also matches "party size"). Names
  shorter than 3 letters (`id`, `q`) never match. Hidden, card, password and file fields never count.
  A message that names two fields ("Name and phone do not match") or none gets no retry.
- That field's type has a value in the fixed list below. A text box gets no retry: what a site
  wants in free text cannot be guessed (length limits are `--probe-limits`' job).
- Just before the second click the form is checked again: the page is still at the same address
  (typing the value did not make its script move it), the reloaded form has no card, password or
  login field (also one the reload added), still the same risk, still sending to the same address,
  the field still the same type and not hidden or a card field, and the browser accepts the new
  value. If any check fails, nothing is sent.

The values (`RETRY_VALUES` in `src/webmcp_forge_scanner/retry.py`). Text from the site is only read to
find the field, **never** typed into the form:

| Field type | Retry value | Why it differs from the first value |
|---|---|---|
| tel | `0501234567` | digits only, no `+` |
| email | `scan@example.com` | no `+tag` part |
| number | `1` | the smallest common count |
| url | `https://example.org/` | another host |
| date | `2030-02-01` | another day |

If the retry value is the same as the first value (an email field whose name gave no tag), there is
no retry.

What it writes:

- Both requests stay in `requests` with the same `triggered_by` (`form:<id>`). The rejected one is
  kept, so a check like golden `FORM-04` still finds the 422 and its message.
- The form gets `retry`: `field` (the field's name), `value` (the value tried), `status` (the answer
  of the **same method and endpoint** that refused the form, `null` when the retry did not call it
  again; another write, such as a log call, does not count), `request_ids` (all the retry's requests)
  and `accepted` (`true` when that status is a 2xx).
- At most **one** retry per form. A retry that is refused again (`accepted: false`) is not retried.

Limits:

- Only answers to `fetch` / XHR calls are recorded. A plain HTML form post that the browser sends
  as a page load has no recorded answer to read, so it is **never** retried.
- `--probe-limits` still runs only when the **first** submit was accepted, so a retried form is not
  probed.

Tests: `tests/test_retry.py` (which field a message names, the value list; no browser) and
`tests/test_crawler.py` (`test_retry_rejected_*`, `test_a_native_form_post_is_not_retried`,
`test_no_retry_for_a_text_field_two_fields_or_a_401`, `test_no_retry_when_*` (a refused read with an
accepted write, a card field after the reload, a page that moves while typing),
`test_the_retry_result_follows_the_refused_endpoint_not_another_write`,
`test_a_retried_form_conforms_to_the_site_map_schema`). The fixture site serves `/retry-<kind>`
pages whose form posts to `/api/retry-<kind>` (see `_retry_page` and `_retry_answer` in
`tests/conftest.py`).

## Length limits written as data attributes

A page whose script checks the length itself often keeps the number in an attribute. The golden
review form has `<textarea data-minlength="20">` and no `minlength`. The scanner now reads
`minlength` / `data-minlength` / `data-min-length` and `maxlength` / `data-maxlength` /
`data-max-length` into the field's `constraints` (the real attribute wins). The agent sees
`constraints.minlength: 20` and puts it in the tool's `input_schema`. Test: `tests/test_extract.py`.

## Filling a form round by round (`--fill-dependent`)

Example: the golden booking form has a `time` list that is empty when the page loads. The page fills
it from `GET /api/slots?location=&date=` after a location and a date are picked. A scan that reads
the form once sees an empty list; and "Book now" is never submitted, so it never even types.

With this flag the scanner fills a form, waits for the page, **looks at the form again**, fills what
the page added, and repeats until nothing changes (at most 4 rounds):

```
round 0: fill name, city=tlv, date ...      -> page asks GET /api/branches?city=tlv
round 1: branch now has options: dizengoff   -> page asks GET /api/times?branch=dizengoff
round 2: time now has options: 12:00 13:30   -> nothing new: stop
```

Each thing the page added is written on the field:

```json
{ "name": "time", "options": ["12:00", "13:30"],
  "loaded_by_page": { "what": "options", "after": ["name", "city", "branch"], "request_ids": ["r7"] } }
```

- `what`: `options` (a select that got options) or `field` (a field that appeared, or was hidden and
  became visible: a "Car plate" box shown by a "Need parking" checkbox).
- When the page re-renders a field (a new `<select>` with another `data-testid`), the field takes
  the fresh selectors, labels and options; a field that looked like a trap (transparent) and becomes
  visible loses `hidden` and is filled.
- `after`: the fields that were filled before it, in order. `request_ids`: the reads (GET) the page
  made in that round, so the agent can build a "list the slots" tool from them.
- The options are an **example for one choice** (the first city). The agent is told not to make them
  an `enum`, and its validator refuses one.

Where it runs:

- In a normal submit (`--allow-mutations`, a `mutating` form): the rounds replace the single fill.
- For a form the scan does **not** submit (`irreversible` like "Book now", or any non-GET form
  without `--allow-mutations`): the rounds run **with every write refused** (the dry-run guard, the
  in-page blocker and the clean-up above, also with `--allow-mutations`) and the submit is **never**
  clicked. Only when the form has a field that can
  change others (select, checkbox, radio, date or time), and never for a login form, a password form (one with a no-account option is looked at, see below)
  or a form with a card field. A form repeated on many pages (same fields, action and selector) is
  looked at once per scan, so a footer form does not cost a protected fill and reloads on every page. Reads the page makes (`GET /api/slots`) are recorded as usual.

### Trying the other options (`loaded_by_page.more`)

Example: Tel Aviv has the branches dizengoff and port, Haifa has only carmel. The rounds above pick
the first city, so they see only Tel Aviv's branches. After the rounds the scanner goes back to each
list that **drives** another one and tries its other options:

```
city=hfa      -> page asks GET /api/branches?city=hfa -> branch now: carmel
branch=carmel -> page asks GET /api/times?branch=carmel -> time now: 18:00
city=tlv      -> back to the first choice (branch=dizengoff, time=12:00 again)
branch=port   -> GET /api/times?branch=port -> time unchanged: stop trying branch
branch=dizengoff -> back to the first choice
```

Each list the page refilled gets a `more` entry; its `options` stay the ones for the first choice:

```json
{ "name": "branch", "options": ["dizengoff", "port"],
  "loaded_by_page": { "what": "options", "after": ["name", "city"], "request_ids": ["r3"],
    "more": [ { "when": { "city": "hfa" }, "options": ["carmel"], "request_ids": ["r9"] } ] } }
```

- Which fields **drive** (are tried), in this order, at most `--branch-lists` (default 3) per form:
  1. a select with 2 or more options that is in the `after` of a list the page loaded (the city);
  2. a `date` field in such an `after` (see "Dates" below);
  3. only while every write is refused (a form the scan does not submit, see "Where it runs"
     above), each radio group and then any other visible select, with 2 or more options: it may show a
     field (see "A field that appears only for another choice" below).
- At most `--branch-options` (default 5) options per list, the first one included.
- If the second option changes nothing (no list refilled, no field shown or hidden), that list is not
  tried further (party size does not change the slots, so it costs one try).
- After a list that changed, the next list in the chain takes its first option, so its own list loads
  too (`when` then holds both: `{"city": "hfa", "branch": "carmel"}`).
- At the end every list (and every date that was tried) is set back to the value it had before, top
  to bottom (also when the page only reset a list without changing its options), so a form that is
  then submitted sends the same thing as before.
- `option_labels` is copied into the entry when the labels differ from the values.
- `when` holds the value of each select and date in the list's `after`.
- Never more than `_FILL_ROUNDS` (4) looks after each choice, so a page that keeps changing cannot
  keep the scanner busy forever.

#### Dates

Example: a booking form loads its time slots from `GET /api/slots?date=2030-01-15`. A `date` field
that is in the `after` of a list the page loaded drives too. The scanner tries it with **2 more
values**: the date it filled plus 1 day and plus 7 days (inside the field's `min`/`max`). Each list
the page refilled gets a `more` entry with the date:

```json
"more": [ { "when": { "date": "2030-01-16" }, "options": ["16:00", "16:30"], "request_ids": ["r6"] },
          { "when": { "date": "2030-01-22" }, "options": ["22:00", "22:30"], "request_ids": ["r8"] } ]
```

Both dates are always tried (no "stop after the first one that changes nothing": +7 days is the
same weekday, +1 day often is not). At the end the date is set back to its first value.
`--branch-options` counts the dates too, the first one included: with 2 only +1 day is tried, with 1
no other date.

#### A field that appears only for another choice (`loaded_by_page.when`)

Example: a form has "How: Pickup / Delivery". Choosing Delivery adds "Address" and "Card number".
The rounds pick Pickup, so they never see them. While trying Delivery, the scanner writes down every
field that was **not on screen** when trying started and **is now**:

```json
{ "name": "address", "type": "text",
  "loaded_by_page": { "what": "field", "after": ["mode"], "request_ids": [],
                      "when": { "mode": "delivery" } } }
```

- A new field is added to the form's `fields`; a field that was on the page but not on screen gets
  `loaded_by_page` (unless the fill loop already gave it one). The first choice it appears for is kept.
- It is marked `sensitive` by the same rule as every other field (`extract.py`, see "Card fields"):
  "Card number" above gets `"sensitive": true`.
- It is **typed into** only while every write is refused, and never when it is `sensitive`, hidden
  (a trap), a password, or looks like any card entry (the wide list). In a form the scan submits it
  is only written down, so the submit sends the same thing as before.
- After every list and date is set back, each field typed for another choice is **emptied again**
  (text cleared, checkbox or radio unchecked, select left with no choice). A page that only hides the
  Address box (`display: none`) would otherwise still send the typed address with `mode=pickup` in a
  dry run that follows. Fields the fill loop typed are left as they were.
- A field with no name is never recorded or tried (its `when` would have an empty key).
- If a card field or a password field appears (also one that is gone again after the list is set
  back), the form becomes a card or sign-up form: a dry run of it (`--dry-run-irreversible`) never
  clicks its submit, and the dry probe skips it.
- A hidden field (a trap, off screen) that appears is recorded with `hidden: true` and never typed into.
- A field that **goes away** for every other choice gets the first choice as its `when` (`note_gone`): a "Store" list that is
  there for Pickup only gets `when: {"mode": "pickup"}`. Only when every option was tried (`--branch-options`), and never for a date.
- With three options or more, a field that appears can be there for two of them; its `when` is the first one it was seen for.
- Fields are told apart by name. A page that shows two different boxes with the **same name** (`email` for customers and
  `email` for guests, each with its own id) gets one field, with the selector of the first choice: check that tool by hand.
- A radio group drives too. Example: a concert hall's waitlist opens on "Existing customer" (email, password), and "No account"
  draws a name, an email and a phone instead. The email and the password get `when: {"group1": "1"}`, the three
  others `when: {"group1": "0"}`. The scanner clicks the radio in the page (a styled radio is often invisible under its label; a
  radio outside the `<form>` tag with `form="id"` counts too). Two
  radios with the same value can not be told apart, so that group is not tried.
- A form with a password box is not looked at, except when it has an option for people with **no account**
  (`has_guest_option`, #608): then it is no login form. The password box itself is never filled.
- A checkbox that shows a field is still seen only for the value the fill picks (checked: "Car plate" after "Need parking").

Good: selects and dates filled by the page get real options, for more than one choice; the requests
that fill them are in the site-map (with the query values that changed); a field that exists for only
one choice is in the site-map with that choice. Bad: each round waits for the page (one settle, up to
5 s), and trying options adds up to a few rounds per option, so a form-heavy site scans slower
(`--branch-lists 1 --branch-options 2` makes it cheaper; the upper limits are 10 and 20).

Tests: `tests/test_crawler.py` (`test_fill_loop_*`, `test_branching_puts_every_list_back_before_a_submit`,
`test_branch_*`, `test_a_field_there_for_two_of_three_choices_gets_no_when`,
`test_a_login_form_with_a_radio_and_no_guest_choice_is_never_filled`; fixtures `branch-field.html`, `branch-date.html`, `branch-pay.html`,
`branch-password.html`, `branch-hide.html`; `tests/test_cli.py`
`test_branch_caps_*`;
`test_without_the_flag_the_selects_stay_empty`).

## Fields a person cannot see (`hidden: true`)

Example: the golden contact form has `<input name="website">` inside `<div class="hp" aria-hidden="true">`,
moved off screen by CSS. People never fill it; bots do, and the site then answers "Spam detected".
The scanner writes `"hidden": true` on such a field and **never fills it**.

A field counts when it is a text box (text, email, url, tel, search, number, textarea) that is
rendered but cannot be seen: under `aria-hidden="true"`, 1 px or smaller, fully off screen to the
left or top, or transparent (`opacity: 0`). A wrapper counts up through shadow roots to their hosts (#690). Not counted: checkboxes and radios (a styled one is often
an invisible real input under its label) and fields in a closed section (`display: none`; the page
may show them later). The agent never makes a `hidden` field a tool input (its validator refuses it).

## Fields the page keeps off (`disabled: true`)

Example: the order form of a ticket package has a radio "SMS and email" and a box "I accept the terms", and both
are `disabled`, whatever a person types in the other fields. A tool that sets one fails on the page (`is disabled`).
After the scanner filled a form (`--fill-dependent`), it reads the form once more
and writes `"disabled": true` on each field that is still off (also by a `<fieldset disabled>`; a radio group only when each
radio is off). No mark when the scan can not be sure: a form it did not fill, and a form with a choice that is on (a list, a
radio, a box or a date), because another choice may turn the field on (Address for Delivery) and the
scan does not try them all. Something outside the form can still turn a marked field on; when the explorer set the field, the
agent may too. Else the agent makes no step for it (its validator refuses it). Code: `note_disabled` in `forms.py`. Test:
`test_a_field_the_page_keeps_off_after_the_fill_is_disabled`.

## Forms in a closed drawer (`opener_selector`)

Example: a shop's filter form sits in `<details><summary>Filter</summary><form>...</form></details>`.
Until a person clicks "Filter" the price boxes are hidden, and the loader refuses to fill a hidden
field. The scanner writes `opener_selector` (and `opener_css_selector`, `null` when it has no plain
CSS one) on the form: the selector of that `<summary>`. A text-only summary has no CSS of its own,
so the scanner tries `details:has(<the form's or one of its fields' css_selector>) > summary` (never
a `:has()` inside `:has()`, which is invalid CSS) and keeps it only if it selects exactly that summary. A form that also has a field outside the drawer (tied by `form="id"`)
gets no opener. It only reads; it does not click it.
`opener_selector` is the nearest closed `<details>` around the form. Closed `<details>` around that
one are written outermost first as `outer_opener_selectors` (a list of plain-CSS selectors: the element's own, else its position path). Other
drawers such as an `aria-expanded` button are not recorded. The agent then builds a `dom_simulation`
with an `open` step on each (outer ones first), then the fills.

### A field in its own closed section (#231)

Example: demostore's filter form (`#FacetFiltersFormMobile`) is in a drawer opened by "סינון", and
inside it the price field is in ANOTHER closed `<details>` (one per section: price, stock, brand).
The price box stays `visibility: hidden` until that section is opened. So the scanner also writes the
same three keys on the **field**: `opener_selector`, `opener_css_selector` and, for more than one
closed `<details>` between the form and the field, `outer_opener_selectors` (outermost first). Only
`<details>` that sit inside the form count; the ones around the form are the form's opener. A tool
opens the form's opener(s) first, then the field's, then fills. A field outside any section gets no
opener. A field in a `<summary>`, or in a `<details>` with no `<summary>`, gets none. Radio buttons
of one group are one field and take the opener of the first radio. The field's `opener_css_selector`
is the summary's own CSS, else `details[id="..."] > summary`, else `details:has(<field>) > summary`,
else the position path. It only reads; it never clicks.

### Checkbox groups by name (#261)

Example: the same filter form has a brand box per brand, each recorded by its own id
(`#Filter-brand-1`, `#Filter-brand-2`). A tool ticks the brands it is given with one selector for the
whole group, `#FacetFiltersFormMobile [name="filter.p.m.demo.brand"]`. The scanner writes that
selector on the form, after checking it on the live page:

```json
"checkbox_groups": [{"name": "filter.brand", "css_selector": "#Facets [name=\"filter.brand\"]", "values": ["Oakline", "Radius"]}]
```

For each name in a form whose fields are all checkboxes, the scanner builds `<form css_selector>
[name="<name>"]` and keeps it only when `document.querySelectorAll` finds exactly that form's boxes of
that name: no fewer (a box with only an `id`, named by its id, matches nothing) and no more (a box of
another form placed inside this one with `form="..."`), and each matched box must still belong to
this form and have the name and `value` the scan read (a page that swapped a box in between fails). `values` are the boxes'
`value`s, in page order. Every form with a `css_selector` gets the key: `[]` means no group passed
(or the form has no checkboxes); no key means an older site map, the explorer, or a form without a
plain-CSS selector. The agent uses these selectors and builds none for such a form
(`drafter/README.md`, "Checkbox groups by name"). It only reads; it never clicks.
Test: `test_a_checkbox_group_is_recorded_only_when_its_selector_matches_its_boxes`
(`tests/test_extract.py`, fixture `checkbox-groups.html`). A form read again after a fill
(`--fill-dependent`) keeps the groups from its first reading.

## Card fields (`sensitive: true`)

Example: the golden gift-card form has `card_number` (`autocomplete="cc-number"`), `card_cvv` and
`card_exp`. The scanner writes `"sensitive": true` on each. It counts when its `autocomplete` starts
with `cc-`, or its name, label or placeholder (spaces, `-`, `_` and `/` removed) is a card number,
security code, expiry or IBAN (`cardnumber`, `cvv`, `cvc`, `csc`, `cardexp`, `expiry`, `mmyy`, `iban`
...). The key is left out otherwise.

This list is **narrower** than "No card entry" above on purpose. "Gift card code" on the balance form
is not marked: the balance tool needs that code as an input. The wide list (any "card") still decides
which forms the scanner skips for a dry run and for the protected fill.

- The scanner never types into a `sensitive` field, also in a normal submit and in the fill loop. A
  form that has one (or any field the wide list matches) is never dry-run or filled under protection.
- **Each field is read again just before it is typed into** (`live_field` in `extract.py`, the
  extractor's own field reader and card rule). Example: choosing "Member" in a list turns the next
  box into `type=password`, or gives it `autocomplete="cc-number"`. The site-map still says `text`,
  but the live box is a password or card box, so nothing is typed into it, and the field's record
  is changed to say what it became (`type: password`, `sensitive: true`). A field that became
  hidden (a spam trap), or is gone, is skipped too. This holds for every fill: a normal submit, the
  fill loop, a dry run, the protected look, the real probe and the dry probe. Then the dry run and
  the dry probe see the password or card field and do not click. The fill loop also copies a
  changed type (and a `sensitive` mark, never removed) from its look at the live form onto the
  recorded field. Tests: `test_a_field_that_turns_into_a_password_or_card_box_is_never_typed_into`
  (fixture `probe-flip.html`: its boxes report every keystroke with `GET /api/typed`, and the test
  checks there is none) and `test_dry_probe_never_touches_a_card_or_password_form` (the card and
  password forms of `probe-unsent.html` report keystrokes the same way).
- The agent may never make a `sensitive` field a tool input or a fill step (its validator refuses
  it). The fields around it that are not sensitive (the amount, the recipient) can still get a
  "preparation" tool; the person types the card themselves.

Test: `tests/test_extract.py` (`test_card_fields_are_marked_sensitive`).

## Option labels (`option_labels`)

A select's `options` are the **values** the form sends (`tel-aviv`). What a person sees (`Tel Aviv`)
is now in `option_labels`, in the same order, but only when some label differs from its value. The
agent names both in the tool description ("tel-aviv = Tel Aviv"), so a caller who says "Tel Aviv"
can be mapped to the right value. A radio group gets each radio's label; a checkbox gets none.
Test: `test_option_labels_are_kept_when_they_differ_from_the_values`.

## TODO: scanner problems (not built)

Found by a Codex review of the golden draft (2026-10-16). What was built from that review is
described above (dry run, probing a limit, data attributes, filling round by round, hidden fields,
option labels). What is **still not built**:

- Trying options: a radio or checkbox that shows a field for another value is not tried (only selects
  and dates drive). In a form the scan submits, a select that loads no list is not tried (that needs
  every write refused), so a field it would show is not recorded there.
- A limit that only the page's script checks is kept as text (`probe_messages`), not as a number in
  `constraints`. A form the scan does not submit (Book now) is now probed as a dry run (see "Forms the
  scan does not send: the dry probe"), but never a form with a card or password field.
- Cache Storage that **changed** during a dry run is not put back (only checked, then writes go
  off). IndexedDB is now put back (see "Putting a changed database back"), except a database too big
  or too odd to copy (over 5 MB or 5000 records in a store, a `CryptoKey`, a `File`), which still
  turns writes off; its auto-increment counter is not kept either.
- A page with a `beforeunload` prompt ends the scan after its dry run (the move to `about:blank` is
  cancelled by the prompt). Safe, but it loses the rest of the site; fix: accept the prompt only while
  leaving the clicked page, with a fixture test.
- Dry-running a form with a card field (never done on purpose). (A native `<form>` is now
  dry-run, see "Standard HTML forms" in the dry-run section.)
- The in-page blocker's "on" tag (added to pages served during a dry run or a guarded press) is an
  inline `<script>`, so a page with a strict Content Security Policy does not run it; fix: drop the
  page's CSP header in those windows, or allow the tag by its hash (see "Look before pressing a
  button without words").

See also "Still to do" in `../README.md`.

## Hints from the app's script (#371)

Example: Lakeside is an Angular app, and its API is on the sister host `api2`. A lazy chunk holds
`` var e=`${s.apiUrl}/api` `` and `` eventBoardSearch:o=>`${e}/EventBoard/${o}/search` ``; another chunk
holds `apiUrl:"https://api2.lakeside.example.com"`. The old rule (a quoted text that starts with
`/api/`) found 0 paths there. The scanner now also reads, in every same-origin script it loaded
(`collect_bundle_endpoints` in `crawl_loop.py`, the readers in `capture.py`):

- **API templates.** A variable whose value is an API base (`` `${x.apiUrl}/api` ``, `"/api/v2"`,
  `"https://shop.test/api"`) and every template built on it (`` `${e}/EventBoard/${o}/search` ``).
  Each `${...}` becomes `{id}`, and the query stays (`/api/lookup/{id}?Query={id}`). The host comes from
  a config property of any script whose value is an origin (`apiUrl:"https://api2..."`, matched by
  name; a name with two different hosts gives the path without a host). A template on the scan's origin is written as
  a path, one on another host of the same site as a full URL (the tool's `request.path` is then the
  full URL, #329), and one on another site is dropped. A template that matches a recorded route
  under the drafter validator's own path equality (`slot_path` in `capture.py`, the same as `_norm` in
  `validate/common.py`: `/api/orders/` is not `/api/orders/{id}`) goes to `bundle_endpoints`, where it joins that route's
  agent unit. The others go to `bundle_templates`, which makes no agent unit: one unit per hint is one
  more paid model conversation (66 more on Lakeside run 5). Not used: a name given two different
  bases in one script (a minified name such as `e` is reused in many functions, and the scanner does
  not know which one a template means), a config name with two different hosts (the path is kept
  without a host), and a template that ends in a file name (`${e}/logo.png`). On the Lakeside chunks:
  78 templates; 11 match a recorded route, 67 are `bundle_templates`, among them the event details
  call `/api/Show{id}`. The quoted paths of all scripts are read first, so a template never hides
  one. A rescan adds the hints of the scripts it loaded (`rescan.merge`).
- **Routes** (`bundle_routes`). Each `{path:"..."}` of the router table (`events`,
  `:orgUnit/events`, `` `${n}/search` `` as `:param/search`). Not kept: the empty route, `**`, a
  route that starts with `/` and a file name (an animation's `{path:"/assets/x.json"}`). Child routes are
  kept as written, not joined to their parent.

Both are hints, never proof. A template goes to `bundle_endpoints` only when it matches a recorded
route, so it adds no path that only a script shows (for a quoted `/api/...` path seen only in a
script, the drafter's validator still asks for a review note, as before); `bundle_templates` and
`bundle_routes` are shown to the agent only in `get_site_overview` (the routes, and the number of
templates). Not read: a base built with `+` (`base+"/x"`), a template whose base variable is defined
in another script, a config name in quotes (`"apiUrl":`), and a router object whose `path` is not its
first key. Tests in `tests/test_bundle_hints.py` and `tests/test_rescan_merge.py`.

## The site's own WebMCP tools (#320)

Example: Shopify registers 12 WebMCP tools of its own on every Liquid store (`search_catalog`,
`get_cart`, `add_to_cart`, ...). On demostore run 6 our `add_to_cart` clashed with Shopify's. The
scan's init script now puts a stub `document.modelContext` (and `navigator.modelContext`) on every
page, when the browser has none on `document` and on `navigator` (`SITE_TOOLS_JS` in `site_tools.py`). The stub records each
`registerTool(tool)` and each tool of `provideContext({tools})`: the name, the description and the
input schema. It never calls a tool's `execute`. The real loader is not used.

The stub does not run the page's code and keeps what it recorded. It saves the built-ins it uses
before any page script runs (a page that replaces `Object.getOwnPropertyDescriptor` or
`Array.isArray` changes nothing), copies a tool by its own data properties only (a getter or a `toJSON`
would run page code, even a tool's `execute`), reads a page array by index (no `slice`, no getter),
and freezes each record it keeps. The reader returns one JSON string, made with the saved
`JSON.stringify`, so Playwright's own reader (which runs in the page) is not needed for the records.
Limits in the browser: each name once (at most 128 characters), at most 100 tools, a description of
500 characters, and 8000 characters and depth 8 for a schema (keys and text count). Known limits: a
Proxy's traps can still run, and the page's own script runs in the same window, so it can register any
name it likes: `site_tools` are what the site claims, not proof that a tool works.

After each page is recorded, the crawler reads the list (`read_site_tools`). Each tool is kept once, in
`site_tools`, with the first page that showed it (`page_id`). A name that is not like a tool name is
dropped, and an input schema bigger than 8000 characters (or not JSON) is `null`. The CLI prints
`the site registers 3 WebMCP tools of its own: search_catalog, get_cart, ...`. An empty `site_tools`
means the scan saw none. When no page could be read (the browser has a `modelContext` of its own), the
map has no `site_tools`: the scan says nothing, not "none", and the agent keeps its Shopify guess. A
rescan adds the tools it saw (`rescan.merge`, with the rescan's page ids). The drafter's validator then
refuses a draft tool with one of those names, and the prompt tells the model to skip a job one of them
does (see the drafter README, "Names the site already registers").

A tool the page registers only after a click is not seen: the list is read once, after the page
loaded. Tests in `tests/test_site_tools.py`.

### Forms the owner already made WebMCP tools (#495)

Example: `<form toolname="book_table" tooldescription="Book a table" toolautosubmit>` with
`<input name="guests" toolparamtitle="Guests" toolparamdescription="How many people">`. This is a
WebMCP tool in plain HTML: the browser registers the form as the tool `book_table` itself, and the
page runs no script, so the stub above never sees it. The scanner copies the attributes into the site
map: the form gets `"toolname": "book_table"`, `"tooldescription": "Book a table"` and
`"toolautosubmit": true`, and the field gets `"toolparamtitle"` and `"toolparamdescription"`. An empty or
missing attribute is left out, only a real `<form>` is read, and `toolautosubmit` is kept only with a
`toolname`. A form rescan keeps only the attributes the form has now (an old `toolname` is dropped); a page
rescan, as for every field, does not change a form the map already has. Code: `_webmcp_attrs` in
`extract.py`, the merge in `rescan.py`. The drafter then makes no tool for such a form
(drafter README, "Names the site already registers"). Test:
`tests/test_extract.py::test_the_sites_own_webmcp_attributes_are_recorded`.

## The risk rules

Two opinions decide a control's risk. Neither uses AI.

**1. The word rules (the floor).** `risk.py` looks at visible text, `aria-label`, `title` and
`value` (and the same names on the control's children), on word boundaries, in English and
Hebrew. Precedence is `irreversible > auth > mutating > safe`.

- `irreversible`: pay, buy, purchase, order, checkout, confirm, delete, subscribe, book now ...
- `auth`: login, sign in, logout, register, sign up, התחברות, כניסה, הרשמה ... "כניסה חופשית"
  (free entry) is not a log-in.
- `safe`: only links without those words, tabs/switches/menu items, expand toggles and GET forms.
- everything else: `mutating`.

**A link is `auth` by its short label or its address, not by the text of a card (#366).** Example: an
event card on Lakeside is one link with 19 words, and one of them is "הרשמה מראש" (register in
advance). That link only opens the event page. For a link with a page address (`<a href>`, not
`javascript:`, `data:` or `vbscript:`), the auth words count only in a short part of its name: one
part of its text (the parts of the element and its children are joined with ` | `), its
`aria-label` or its `title`, with at most 5 words (`LINK_LABEL_MAX_WORDS`). "כניסה לחשבון שלי" (3
words) is still `auth`, and so is a link whose address (the `href` without its `#` part) says
`/register`. The full text still counts for a link with a `#` part or `role="button"` (the crawler
may click it as a button), and for every control that is not a link. The `irreversible` words still
count in the full text. The check for links that change state on a GET (log out, delete:
`get_verb_risk`, see "Safety rules") does not change and still reads the full text.

Known limit: a log-in link with a label of 6 words or more and an address with no auth word
(`<a href="/u/7">sign in to our members area</a>`) is `safe` in the site map, and the crawler opens
it by GET as every safe link. The crawler clicks a link only when it points to the page it is on;
the live check just before that click (`_risk_of` in `crawl_shared.py`) reads the full text again, so
such a link is `auth` and never clicked. Tests: `test_link_auth_from_a_short_label` and
`test_a_link_the_crawler_clicks_keeps_its_full_text_auth` in `tests/test_risk.py`.

A form with no `method` is `mutating` (a JS form usually posts in `onsubmit`), with one exception
(#281): a native form with no `method`, no submit `formmethod`, and an explicit `action` that is the
page's own path is a filter or sort of the same page (Shopify's `/collections/x` facets). The browser
sends a GET to that page, so it is judged as a GET form: `safe`, unless a real sign of a write is
there (a password, a risk word in the submit text, the action or the submit control, a payment field).
A blank action does not count, nor an action to another path, nor a form with an `onsubmit` attribute (a script handles it and may post). The recorded `method` stays `null`.

**2. The code names (a second opinion that can only raise the risk).** Example: a button with
no words, no `aria-label` and no `title`, only an icon:

```html
<button class="icon-btn"><svg><use href="#icon-credit-card"></use></svg></button>
```

The word rules find nothing, so it would be `mutating`, and a `--allow-mutations` scan would
press it. But the developer *named* the icon. `code_names_risk` reads the names developers give
a control and its children (up to 50): `class`, `id`, `name`, `data-testid` / `data-test` /
`data-cy` / `data-qa`, `data-action`, `data-icon`, `data-lucide`, `data-feather`, and an SVG
`<use href>` (or `xlink:href`). It splits them into words (`fa-trash3` -> `fa trash 3`,
`payButton` -> `pay button`) and looks for a short list of **icon words**:

- `irreversible`: pay, payment, credit card, checkout, purchase, buy, trash, delete.
- `auth`: login / log in / sign in, logout / log out / sign out, and Font Awesome's
  `right-from-bracket` / `right-to-bracket`.

So the button above, `<i class="fa fa-trash">`, `bi-trash3`, `btn-pay` and
`fa-right-from-bracket` are raised. The result is the higher of the two opinions: the code
names **never lower** a risk (`<button class="favorite">Pay</button>` stays `irreversible`).

One exception, for the word `buy` only: when the control's own words say add-to-cart ("Add to
cart", "הוסף לסל", ...), `buy` is dropped from its code names. demostore.example.com's product form
has `class="item-buy-box__submit"` (a quantity pill with an add-to-cart button) and was wrongly
`irreversible` (#169). Only the whole word `buy` goes (`checkoutBuyer` still says checkout), and only for the exact add-to-cart phrases; `checkout`, `pay` etc. in the names still raise it, and "Buy now" /
"Place order" text still decides by words. Fixture: `scanner/tests/fixtures/buy-box-add-to-cart-form.html (hand-written)`.

- The icon list is **narrower than the word list on purpose**. Class names are full of layout
  words: Bootstrap's `order-1` is not an order and `card` is a box, so `order`, `card` (alone),
  `confirm`, `reset`, `remove`, `clear` and the topic `payments` (plural) are not icon words.
  The golden heart button (`data-testid="favorite"`, RISK-09) stays `mutating`.
- A **tab** (`role="tab"`) is never raised: it only shows a panel, and its id often copies its
  label. Example: the golden FAQ's `<button role="tab" id="tab-payments">Payments</button>` stays
  `safe`. (Found by comparing a golden scan before and after this rule: it was the only other
  control whose risk changed.)
- It counts for actions, for a form's submit button (so a form whose only button is a trash icon
  is `irreversible`), and for the live re-check right before a click (`_risk_of` in
  `crawl_shared.py`): a button whose icon changed to `#icon-credit-card` after the page was read is
  still not pressed.
- **Links that are followed** (the GET gate, see "Safety rules") also read the code names, but
  only with the GET-verb meaning: a log-out icon (`logout`, `sign out`, `right-from-bracket`)
  makes the link `auth` and a trash icon (`trash`, `delete`) makes it `irreversible`, and either
  way it is not followed. Example: `<a href="/u/7"><i class="fa fa-sign-out-alt"></i></a>` would
  end the scan's session. A card or log-in icon on a link is still followed, as a link with
  the text "Pay" is. (`code_names_get_risk` in `risk.py`, used by `_link_risk` in `crawl_shared.py`.)
- The names are only read for the risk. They are not written to `site-map.json` and there is
  no "why" field (the schema did not change).
- Good: catches icon-only buttons that have a meaningful name; free, fast and repeatable.
  Bad: a bare `<svg><path/></svg>` with no names is still only `mutating` by these two rules (it
  is looked at before it is pressed, see the next section), and a harmless control named
  `js-delete-filter` is now `irreversible` and not clicked (the safe side).
- **No AI model runs in the scanner, not even as an opt-in, raise-only third opinion** (decided
  in ticket #96). Example: `<button class="btn"><svg><path d="..."/></svg></button>` has no
  words and no names, so both rules say `mutating`. A model would not fix that well: the agent
  runs after the scan, so it cannot stop a press; a text model sees only the path's numbers; a
  model that sees images needs AWS keys, costs money and can answer differently on two runs of
  the same site. The model opinion stays in the agent, where it can only add approval on top of
  the validator's floor. The gap is closed by a rule instead (ticket #103, built): see "Look
  before pressing a button without words" below. Reasons and the Jev check:
  an internal note (not in this repo).

The JavaScript that collects the names is `CODE_NAMES_JS` in `extract.py`; the crawler's live
re-check (`_LIVE_JS`) uses the same code. Tests: `tests/test_risk.py` (the word lists) and
`test_icon_names_raise_risk_and_the_icon_pay_button_is_never_pressed` in
`tests/test_crawler.py` (a real page, `fixtures/site/icon-names.html`).

## Look before pressing a button without words

Example: the golden `/lab/buttons` page has this button, and it pays with a saved card:

```html
<p>Card ending 1881
  <button type="button" class="btn" data-testid="second-card"><svg><path d="M2 5h20v14H2zM2 9h20"/></svg></button></p>
```

It has no words, no `aria-label`, no `title` and no icon name (`btn` and `second-card` say nothing),
so both risk rules say `mutating`, and
an `--allow-mutations` scan used to press it. Now the scanner **looks first**: it clicks the button
once while every request is refused, and reads what the page tried to send:

```
look:  POST /api/orders/quick?src=bare   refused, never sent
       the path says "orders"  ->  irreversible: never pressed
```

The site-map then holds the button with `"risk": "irreversible", "clicked": false`, a `not_explored`
entry with reason `irreversible` and detail
`look before pressing (a button without words): it tried POST /api/orders/quick; never pressed`, and
the tried request as a `not_sent` request (`status` 0), as a dry run records it. The golden heart
button tries `POST /api/favorites`, which says nothing, so it is pressed for real as before (golden
traps RISK-09 and RISK-18).

**Which buttons.** An action that is still `mutating` after the live re-check, and whose naming text
(visible text, `aria-label`, `title`, `alt`, `value`, the same names on its children, and the text of
its `aria-labelledby`) has no letter and no digit (`is_wordless` in `risk.py`): only an icon, an
icon-font glyph, `×` or `+`. Code names are not words: a `data-testid="favorite"` that says nothing
still gets a look. Only with `--allow-mutations` (without it such a button is never pressed anyway),
right before the real press, in the same budget slot. It is always on; there is no flag.

**What the look is.** The dry run of irreversible buttons (`protected`: every write and every
navigation refused, the in-page beacon blocker on, a standard form's submit caught in the page, then
the page replaced by `about:blank`, its storage put back and the page loaded again), with one more
rule: **reads are refused too** (`guard.look`). From the click until the page is replaced, only the
page's own loads of images, styles, fonts and scripts go through; a `fetch` or XHR GET is refused. So
nothing the click asks for reaches the site: a site that books with `GET /api/x?id=1` does not book
during the look, and the real press sends that GET once, as before.

**What decides** (`request_risk` in `risk.py`). Every request the look tried counts: the refused
writes and navigations, a beacon or keepalive request the in-page blocker refused (read from its
log), a log-out the login guard refused, and the refused reads.

- A write (not GET, HEAD or OPTIONS) is `irreversible` when it is a `DELETE`, or when its path says
  order, pay, delete ... (the button words, plus remove, cancel and a few nouns: `payment`,
  `reservation`, `subscription`, `booking`, `cancellation`, `deletion`, `withdrawal`; and every verb
  and Hebrew stem of the link rules, so `POST /api/מחיקת-פריט` and `POST /api/ביטול` count). A word
  may end in `s` or `es`, so `orders` and `payments` count. A path that says log in or log out is
  `auth`.
- A read counts only when its path says it deletes or logs out (the link rules). `GET /api/orders`
  is a read of orders.
- Only the path and the method are read: never the query string, never the body.

The highest one wins:

| What the look found | What happens |
|---|---|
| a request that says order, pay, delete, log in or log out | the risk is raised and the button is never pressed; `not_explored` (reason `irreversible` or `auth`) names the request; the writes it tried (a refused beacon too) are kept as `not_sent` |
| nothing like that | the look's records are dropped, the button is checked again (below) and pressed for real |
| the look could not run | not pressed; `not_explored` reason `mutation_not_allowed`, `look before pressing (a button without words) could not run: <why>; not pressed` |

The look "could not run" (fail closed: no clean look, no press) when the control is not a plain
button (a `<span role="button">` or an `onclick` div; the dry run's rule: `<button>` or
`<input type=button|submit>`, not a link), a WebSocket is open, the in-page beacon log could not be
read, or the look changed IndexedDB or Cache Storage so that every write is now refused. A click that
failed is reason `error`.

**The same button after the reload.** The look ends with the page loaded again, so the scanner checks
it presses the button it looked at: the selector must match exactly one visible element with the
same HTML (`outerHTML`) as before the look. If not, it is not pressed: reason `error`,
`... the button changed when the page was loaded again; not pressed`.

**The real press is guarded too.** While it runs (the click and its settle), the guard refuses every
request that `request_risk` calls risky, a redirect hop too. Example: a button that reads a token and
orders only after the answer. In the look the read is refused, so the order never shows; in the real
press the read goes out and the order is refused. The button then becomes `irreversible` (it keeps
`clicked: true`: it was pressed), the refused request is kept as `not_sent`, and `not_explored` says
`... the press tried POST /api/orders, which the look did not show; refused, not sent`.

A beacon sent while a page unloads does not pass the router (see "Safety rules"), so during the
guarded press the in-page blocker is on too, as in a dry run: it refuses **every** beacon and
keepalive request, and the guard puts the blocker's "on" tag at the top of every page it serves then
(a page the press moves to may have cleared the blocker's copy in `sessionStorage`). The blocker
stays on until the pressed page is gone: after the settle the scanner replaces it with `about:blank`
(the guard is still on too), then loads the page again for the next control, and only then turns the
blocker off. So a beacon set to fire "when this page closes" is refused whenever that happens, also
when the scanner closes the page itself (to close a dialog the press opened), and a timer the press
started ends with the page. Each request the blocker refused is kept as `not_sent`; a risky one
raises the button as above. Example: a button that reads a token, then pays with a beacon from a
`pagehide` handler. If `about:blank` cannot replace the pressed page (a "leave this page?" prompt can
stop it), that page is still open and may still write, so the scan fails closed as after a dry run
whose clean-up failed: every write is refused for the rest of the scan (`writes_off`), the blocker
stays on, and `not_explored` says `... the pressed page could not be closed; every write is refused
for the rest of the scan`. And in
a logged-in scan, a log-out the login guard refuses during the press (see "Scanning behind a login")
makes the button `auth`.

A header or footer button (same text, selector, risk and role) that a look or a guarded press found
risky is not looked at again on a later page: it gets the same risk and note. A harmless one is
pressed once, like any landmark control (see "How a scan works").

Good: the decision comes from what the button really does; it is repeatable, needs no AI and no keys,
and nothing reaches the site during the look. Bad:

- one more click and two more page loads (`about:blank`, the reload) for the look, and two more for
  the guarded press, per button without words, so a page with many icon buttons scans slower;
- a write to a path that says nothing (`/api/x7`, or `POST /graphql` with `PurchaseGiftCard` only in
  the body) is still pressed;
- a button that reads first and writes only after the answer shows only the read in the look; its
  write is first seen, and refused when it is risky, in the guarded press;
- a harmless beacon or keepalive request the button sends is refused during the real press too (it is
  kept as `not_sent`, so it is not lost from the site-map, but its answer is);
- a button without words that is not a plain `<button>` is no longer pressed at all (less coverage
  than before);
- a button inside a menu that an earlier click opened: the reload closes the menu, so the check after
  the reload fails and the button is not pressed;
- a GET made by an image, script or style load (a tracking-pixel style call) still goes through
  during the look;
- in a logged-in scan, a log-out sent as a beacon or keepalive request is refused by the login
  script in the page (`NO_DETACHED_LOGOUT_JS`), which keeps no log, so the button stays `mutating`
  with no note (the log-out itself is still refused);
- the blocker's "on" tag is a small inline `<script>`: a page whose Content Security Policy forbids
  inline scripts does not run it. So a page the press moves to, after the pressed page cleared
  `sessionStorage`, can start with the blocker off when its policy is strict, and a beacon it sends
  as it unloads right away gets out. The dry runs above share this limit (same tag);
- forms are not looked at: a form whose submit button has no words is still judged by its method
  and the words of its `action` address; and a button with harmless words that orders (golden RISK-05,
  "Continue") is not covered.

Tests: `tests/test_risk.py` (`test_request_risk_reads_what_a_tried_request_says`,
`test_is_wordless_means_no_letter_and_no_digit`) and `tests/test_crawler.py`, section "look before
pressing a wordless button (#103)": the order, the `DELETE` and the beacon are never sent; the heart
is sent once and the look's try is not kept; the read reaches the site once; a `<span role=button>`, an
open WebSocket and a button that changed after the reload are not pressed; the guarded press refuses
the order of the two-step button and of a page whose script changes after the reload, a pay beacon
sent as the page unloads (`test_the_guarded_press_refuses_a_beacon_sent_as_the_page_unloads`), a
pay beacon set to fire when the page closes, closed by the scanner's own reload after a dialog or by
the next page visit (`test_the_pressed_page_is_closed_while_its_beacons_are_still_refused`), a page
the press moves to after clearing `sessionStorage`
(`test_a_page_the_press_moves_to_is_armed_even_after_session_storage_was_cleared`), a pressed page
that cannot be closed (`test_writes_go_off_when_the_pressed_page_cannot_be_closed`, fixture
`look-stuck.html`: closing it is made to fail, and the next button's POST is refused), and a log-out the
login guard refuses (`test_a_logout_the_login_guard_refuses_in_the_guarded_press_makes_the_button_auth`);
the same header button is looked at once; no look without `--allow-mutations`; the site-map stays
valid. Fixtures: `tests/fixtures/site/look.html` (seven buttons), `look-ws.html`, `look-unload.html`,
`look-dialog.html`, `look-later.html`, `look-clear.html` with `look-next.html`, `look-bye.html` (served
at `/look-bye`: a path with `logout` in it would itself be refused), and the pages `/look-swap`,
`/look-switch`, `/look-nav-a` and `/look-nav-b`, which change with each load (`_look_page` in
`tests/conftest.py`). These tests were checked to fail with their part of the code turned off: reads
let through during the look, no guard on the real press, no check after the reload, no in-page
blocker during the press, the blocker turned off before the pressed page was closed, no "on" tag in
pages served during the press (in those three the payment reached the fixture server), and the login
guard's refusals not read. Replacing the pressed page with `about:blank` is not proven by a test on
its own: the reload that follows also closes it while the blocker is on. Design:
an internal note (not in this repo).

## Repeated card forms

A listing page often has the same form in every product card: demostore.example.com showed 96 "add to
cart" forms on one page, 1,383 on 50 pages, all `POST /cart/add`, told apart only by
`>> nth=N` in their selector. The site map keeps one per page (#246):

```json
{"id": "f3", "page_id": "p1", "selector": "form:has-text(\"Add\") >> nth=0", ...,
 "repeated": {"count": 96, "examples": ["form:has-text(\"Add\") >> nth=1", "form:has-text(\"Add\") >> nth=2", "..."]}}
```

How (`repeats.py`, run by `build_site_map` and again after a `--rescan` merge):

- Copies are the same form when everything but the id and the `>> nth=N` ending of their selectors
  is equal (fields, method, action, risk, kind). A selector that differs in any other way (one with
  a product id in it) is not merged.
- Only **3 or more copies on one page** are merged. A header search box on every page is once per
  page and is left alone; each page keeps its own copy, because the agent's checks look for a form
  on every page of a route (the agent's `list_forms` already groups the same form across pages).
- The first copy stays and gets `repeated: {count, examples}` (`count` includes it; `examples` are
  the selectors of up to 3 other copies). The other copies leave `forms`, the page's `form_ids` and
  `not_explored`.
- A copy that was submitted, has `submit_request_ids`, or that a request names in `triggered_by`
  (`form:f12`) is never merged: its evidence stays, and `count` covers only the copies that were
  merged. A form a form rescan names (`rescans[].target`) is never dropped: it is the one kept.
- After a page rescan the page's copies come back with new ids; they join the page's merged form
  again (`repeated` is not part of the sameness) and `count` is counted afresh. A merged form that
  learned more than the new copies (a `probe_messages` list) no longer matches and stays next to them.
- Hidden inputs (the product id is often one) are still never read.

The CLI prints a line when it merged any, as it does for URLs:
`merged 1337 copies of repeated forms on 39 pages (top: POST https://www.demostore.example.com/cart/add x1337)`.
On that scan forms went from 1,605 to 268; golden and silver have no such forms and do not change.

## Page status

Every page records the HTTP status of its own response (`"status": 200`; #276), the one `page.goto`
returns after any same-origin redirect. A page the site still shows with an error (`404 Not found`,
`500`) is recorded like any other page, with its status, so a reader (and the review page's frame
warning) can tell it from a real page. A page rate-limited twice is not recorded at all (see "Rate
limits" above). Test: `test_each_page_records_its_http_status` (`/gone` answers 404).

## Frame headers

Every page records the two headers that decide whether another site may show it in a frame (#224):

```json
"frame_policy": {"x_frame_options": "SAMEORIGIN", "frame_ancestors": "'self' https://partner.example"}
```

They come from the page's own HTTP response (the one `page.goto` returns, after any same-origin
redirect). `frame_ancestors` is the `frame-ancestors` directive of `Content-Security-Policy` without
its name; two CSP headers are both enforced, so every `frame-ancestors` found is kept, joined with
`, `. `null` means the header (or the directive) was not sent: `{"x_frame_options": null,
"frame_ancestors": null}` is a page any site may frame. A `<meta>` CSP does not count (browsers ignore
`frame-ancestors` there). `webmcp-forge-publish review` warns when a draft has consequential tools and a
checked page sends neither (see `publish/README.md`); a page with a 4xx or 5xx `status` is left out
(an error page often lacks the headers the real pages send). Header values are public, so they are kept as
sent. The explorer records them too, with this same function, on the pages it adds (#278,
`explorer/README.md`).

## Selectors

Chosen in this order, first one that matches exactly one element wins:
`[data-testid]`/`[data-test]`/`[data-cy]`/`[data-qa]`, then `[name]`, then `[aria-label]`,
then a human-written `#id`, then `tag:has-text("...")`.
Generated ids (`:r1:`, `rc-tabs-0`, `facet_input_39124_0`: any id with 4 or more digits in a
row) and utility or CSS-module classes are never used.

### Fallback selectors (`fallback_css_selectors`, #497)

Example: a "Book" button is `<button data-testid="book" id="book-btn" aria-label="Book a table" title="Book">`.
Its `css_selector` is `[data-testid="book"]` (the first rung). The scanner also writes

```json
"fallback_css_selectors": ["[aria-label=\"Book a table\"]", "#book-btn", "button[title=\"Book\"]"]
```

If the site later removes `data-testid`, a read tool can still find the button (see the loader tests README).

- It is on actions, forms, form fields (`fallback_css_selectors`) and on a form's submit button
  (`submit_fallback_css_selectors`), next to the `css_selector` it backs up.
- The candidates are the other rungs of the same ladder as `css_selector` (`_css_rungs` in `extract.py`: the
  attributes above, `#id`, then `a[href=...]`, `input[value=...]`, `title`, `placeholder`, `alt`, and
  `tag:has([name=...])`; for a form also `form:has(<field css>)`). Only plain CSS is kept (`is_pure_css`), so never
  a position path, `>> nth=` or `:has-text`.
- Each one is kept only when it finds exactly this element on the scan page and nothing else
  (`_fallback_css`, one `page.evaluate` for all rungs of an element). A rung that finds two elements is not a
  fallback (two buttons with `aria-label="Same"`).
- At most 3, in ladder order. The key is absent when there is none, or when the element has no `css_selector`.
- Openers (`opener_css_selector`) and explorer steps get none (planned).

### Inside a web component (`>>>`, #690)

Example: golden's `/promo` page has `<promo-widget>`, a web component. Its coupon form is inside the component's
**shadow root**, a part of the page that `document.querySelectorAll` does not look into. The scanner records it as

```json
{"css_selector": "promo-widget >>> form:has([name=\"coupon\"])",
 "fields": [{"name": "coupon", "label": "Coupon", "css_selector": "promo-widget >>> [name=\"coupon\"]", ...}],
 "submit_css_selector": "promo-widget >>> form:has([name=\"coupon\"]) button[type=\"submit\"]", ...}
```

Each `>>>` goes into the open shadow root of what the part before it found. The loader and the drift check run
this shape (#560, see `loader-tests/README.md`, "Inside a web component"), and the shared rule `is_pure_css`
accepts it when every part is plain CSS (see `schema/README.md`).

- **What is recorded:** forms, form-less field groups and buttons (actions) inside every **open** shadow root, also
  a root inside a root (`outer-box >>> inner-box >>> [name="deep"]`). A **closed** root has no `shadowRoot` to read,
  so its form stays out of reach (golden HIDE-05). Links inside a root are not followed yet.
- **The host's part:** the host's own plain-CSS selector from the same ladder, else its tag name (a custom
  element's name, such as `promo-widget`, is often its only name), then ` >>> `. A host that no selector finds
  alone (two `<twin-box>` with nothing else on them) gives the elements inside it **no** `css_selector`, never a
  selector of the part inside the root alone (that one could find an element outside it). The crawler still uses
  them: its own `selector` is a Playwright one, and Playwright looks into open roots by itself.
- **Inside the root:** the same ladder as on the page, checked in that root (`form:has([name="coupon"])`, a
  scoped submit, `details:has(...) > summary` for a drawer, a checkbox group). Each selector must find exactly this
  element through the `>>>` steps (`_SHADOW_JS` in `extract.py`: `queryAll` runs it as the loader does, `find`
  reads back the element's place on the page).
- **The checks around a field cross the roots:** a `<label for>` and an `aria-labelledby` are read in the field's
  own root; a field under a host with `aria-hidden` or a transparent host is `hidden` (a trap, see "Fields a person
  cannot see"); a button's words for the risk rules come from its own root, also in the live check right before a
  click. The submit clock hears a click or a submit inside a root, a form's lists are read in its root
  (`fill_source`), and the probe reads the messages of that root (`probe_messages`).
- **The page path** of an element inside a root (`selector` when no rung is unique) is the host's path, `>>`, then
  its place inside the root: Playwright looks inside the host there. Playwright also looks into the roots inside
  that root, so when the path finds more than this element, `>> nth=` gives its place among them.
- **A form tool** keeps the field selectors as the scanner wrote them (`promo-widget >>> [name="coupon"]`); the
  loader reads such a selector from the page when it finds nothing inside the form, and only a field of that form
  counts (see `loader-tests/README.md`, "Inside a web component").
- **A dry run** clicks only a plain button: a button inside a component that sits in a link is not one (the link is
  looked for across the roots too).

## What is in `src/webmcp_forge_scanner/`

| File | Job |
|---|---|
| `cli.py` | The `webmcp-forge-scan` command, argument checks, exit codes, and the `--rescan` mode (`_rescan_main`: every check before any network access, the backup, the write) |
| `crawler.py` | The entry point: `crawl` starts Chromium, sets up the request guard and the in-page scripts, logs in (`_log_in`), and runs `_Crawler`. Other code imports the crawl's public names from here (`CrawlOptions`, `CrawlResult`, `crawl`, `why_no_page`, `rate_limit_wait`, `frame_policy`, `SITEMAP_MAX_BYTES`) |
| `options.py` | `CrawlOptions` (every option of a crawl, with its default) and `CrawlResult` |
| `crawl_loop.py` | `_Crawler`, the crawl loop: breadth-first queue (2 pages of each page family first, then a deeper page of a new family, `next_by_family`, and the sitemap's addresses, #370, #656), robots.txt page rules (#387), caps, page loads and their redirects (`goto`), one page visit (`visit`), bundle hints, and the two rescan modes `inspect_only` and `only_form` (#56). `_Crawler` is built from the parts below (Python mixins: each part is a class whose methods use the crawler's state) |
| `waits.py` | `_Waits`: settle a page, wait until a slow app has drawn it (#331), scroll it once (#388), wait for late timers and for quiet |
| `traffic.py` | `_Traffic`, the capture and noise rules: which requests of a page are kept (`take_requests`, a static file once, #368), and what is reported as refused or not recorded (in-page blocks, page-load writes, sister hosts) |
| `presses.py` | `_Presses`: click the controls of a page, the dry press (`dry_press`), the dry press of an auth button (`dry_auth_press`, #459), and the look before pressing a button without words (`look_first`, the guarded press in `click`) |
| `dry_run.py` | `_DryRuns`: submit or click with every write refused (`protected`), then put the page, its Web Storage and its IndexedDB back |
| `forms.py` | `_Forms`: fill a form with sentinels (`_sentinel`), one field at a time (`changing`, `note_filled`: `fill_source`, #670), branch out, submit it, the submit clock, and `--retry-rejected` |
| `probes.py` | `_Probes`: learn a form's limits and messages: `probe_limits` sends an accepted write form again with a short text (`--probe-limits` with `--allow-mutations`), `dry_probe` sends no write |
| `crawl_shared.py` | Helpers and in-page scripts that more than one part uses (`_max_risk`, `_risk_of`, `_link_risk`, `_first_line`) |
| `guard.py` | `_OriginGuard`, the request guard: the method gate and redirect guard (with the same-site rule for reads, `same_site`, #327), never_touch, the dry-run refusals, the robots.txt rules for every page and frame load (`robots_txt`, `robots_allow`, #405); the in-page blocker of beacons and keepalive fetches; popups and dialogs |
| `extract.py` | Pull forms, fields and controls out of a page, also inside open shadow roots (#690: `_scope_raws`, `_host_prefix`, `_SHADOW_JS`); build unique selectors and their fallbacks (`_fallback_css`, #497); find CSRF token sources by name; `live_fields` / `live_field` read a form or one field again as it is now |
| `risk.py` / `elements.py` | Risk classification (the word rules and the code-names second opinion), `is_wordless` and `request_risk` (what a request a button without words tried says, for the look before pressing), and the small data classes it uses |
| `selectors.py` | The selector ladder |
| `graphql.py` | The GraphQL operations of a request (`graphql_operations`, #496): the operation name and type of each call, read from the whole body, never the query text |
| `capture.py` | Read the app's scripts for hints (`find_bundle_endpoints`, `find_url_config`, `find_bundle_templates`, `find_bundle_routes`, #371). Record network calls (with `merge_repeats=True`, which the crawler passes, a GET repeated by one step with the same answer once; the explorer leaves it off and keeps every copy), link them to their trigger, note which ones a form's submit sent (the submit window, see "Which requests were the submit"), find bundle endpoints, scrub body samples (a multipart body: its text fields, a file part as `<file>`, #730; `post_text` reads a body Playwright's `post_data` can not decode), keep a list of calls it could not record; feed the auth tracker and write `secret_headers` / `sent_cookies`. `redact_full_url(url)` is the public name of its full-URL redaction (secret query and fragment pairs), used by the explorer. `NetworkRecorder(read_post=...)` (the explorer only, #712): a check on the method, URL, whole body and content type of each POST before the scrub; a POST it holds gets `"read_post": true`, which the explorer turns into `role: read` and takes off before the site map |
| `authfacts.py` | The `AuthTracker`: value book and held header values (memory only), prefix and role rules, matching into `auth_facts` |
| `login.py` | Scanning behind a login: `Login` (password hidden from `repr`), `LoginFailed`, `log_in` (find, fill and submit the login form once, check it worked), `is_logout_request`, `NO_DETACHED_LOGOUT_JS` (refuses logout beacons in the page), `scrub_login`, `under_path` |
| `filters.py` | Drop analytics, static assets and framework prefetch traffic (`is_noise`: `NOISE_HOST_SUFFIXES`, `NOISE_HOST_PATHS`). `TELEMETRY_HOST_SUFFIXES` and `TELEMETRY_HOST_PATHS` (imported from `webmcp_forge_schema/telemetry.py` since #552, so the drafter's validator reads the same list) are the beacon hosts among them (no whole service domain such as `datadoghq.com` or `dynatrace.com`, no Sentry host, no chat or script host; the Dynatrace beacon `bf.dynatrace.com` is one, #368): the explorer's analytics hosts (#313); `is_noise` does not use the suffix list. `NOISE_HOST_PATHS` is `TELEMETRY_HOST_PATHS`: the Facebook pixel `facebook.com/tr` and the Google beacons (#315), matched by path because the host also serves real pages: `/g/collect`, `/ccm/collect`, `/pagead/1p-conversion` on `google.com` (and subdomains such as `analytics.google.com`), `merchant-center-analytics.goog/mc/collect`, `googleadservices.com/pagead/conversion`, and the Google Maps widget's `GetViewportInfo` read on `maps.googleapis.com` (not a beacon; it only reads). The TikTok pixel host `analytics.tiktok.com` is in the suffix list. `accounts.google.com` or `www.google.com/search` is not noise |
| `payloads.py` | Infer JSON Schemas (genson), redact secrets, cut long samples |
| `templating.py` | Re-exports `webmcp_forge_schema.templating` (route templates, dedupe keys) |
| `retry.py` | `--retry-rejected`: which form field a rejection names (`field_named`), and the fixed value to try for it (`RETRY_VALUES`, `retry_value`) |
| `rescan.py` | `--rescan` (#56): `plan` (a kind to fixed crawl options, the scope and never_touch skips), `merge` (a rescan's records into the site map in place, ids kept or renumbered), `run_rescans` (runs them and writes the `rescans` log) |
| `sitemap.py` | Assemble the document (merging CSRF sightings into `csrf_sources`, adding `auth_facts`, merging repeated card forms), validate it, write the file |
| `site_tools.py` | The stub `document.modelContext` that records the tools the site registers itself and never runs one (`SITE_TOOLS_JS`), and the reader that makes them safe to write (`read_site_tools`, `clean_site_tools`, #320) |
| `robots.py` | Fetch a public file with no cookies and no redirect, at most N bytes (`fetch_text`), and read the `Sitemap:` lines of robots.txt and the `<loc>` addresses of a sitemap or a sitemap index (#370); `fetch_robots` (robots.txt with its RFC 9309 outcomes: text, none, or cannot be read), the `User-agent: *` page rules and the RFC 9309 check of a path (`robots_rules`, `robots_allows`, `robots_path`, #387); `SITEMAP_MAX_BYTES`, the most a fetched robots.txt or sitemap may have (5 MB) |
| `families.py` | Sibling pages that differ only in a word handle: open 3 of one shape, not all of them (`Families`, `page_shape`, `FAMILY_SAME`, #593): see "3 siblings of one shape are opened, not all of them" |
| `repeats.py` | Merge the same form repeated in the product cards of a page into one with `repeated` (#246), and the CLI line about it |

The crawler was one file of 4,015 lines until #404. Now each subject has its own file (the rows from
`crawler.py` to `guard.py` above), and the code was moved without a change. Example: a new wait goes in
`waits.py` as a method of `_Waits`, and `_Crawler` gets it from there. A test that patches a module name
(`monkeypatch.setattr`) must patch the file that uses it: `read_sitemaps` is in `crawl_loop.py`, so a test
patches `crawl_loop.fetch_text`, not `crawler.fetch_text`.

## Tests

```bash
uv run pytest scanner -m "not browser" -q   # pure functions, no browser
uv run pytest scanner -q                    # plus real Chromium against a local fixture site
```

The test servers stop at once (`poll_interval=0.01`, see [../README.md](../README.md), "A test server stops at once").

The browser tests run the crawler against a small local site in `tests/fixtures/site/`.
It records every GET, POST and DELETE it receives (`site.hits`), so tests can prove that nothing
risky was ever sent. (`DELETE` is recorded since ticket #103; before, it was answered 501 and not
recorded. `PUT` and `PATCH` are still not handled.)
The `/csrf` page (not linked from the home page, so tests start a scan there directly) has a
`csrf-token` meta tag, a hidden `_token` input and sets an `XSRF-TOKEN` cookie, each with a
`SECRETVALUE...` value that a test proves never reaches `site-map.json`.
The `/auth` page (also not linked) gets a pass from `POST /api/auth/session`, sends it as a
Bearer pass, echoes an answer's signature header, and sends keys from `localStorage`, a meta tag
and the `AUTH-XSRF` cookie; `test_auth_facts_name_each_pass_and_its_source_but_never_a_value`
checks every fact and that no `SECRETVALUE` text is written. The matching rules have fast tests
in `tests/test_authfacts.py`.
Logging in has its own small site in `tests/test_login.py` (a server of its own, not the fixture
site): a login form with a CSRF field, a dashboard behind it, a logout link, buttons whose scripts
call `POST /api/logout` and `DELETE /api/sessions`, a two-step user, and a page that ends the
session when `kill` is on. Its browser tests prove the pages behind the login are found, the
password and the session cookie never reach the site-map, safe mode sends only the login, a wrong
password is tried once, logout never reaches the site and a lost login stops the scan. The logout
rule and the CLI flag checks have fast tests (`test_login.py`, `test_cli.py`).

Crawling the fixture home page takes about 10 seconds, so the tests that only read that crawl
share it. In `tests/test_crawler.py` the fixture `home` crawls it once with the default options
and `home_with_mutations` once with `--allow-mutations`, for the whole file. Each crawl gets a
fixture server of its own, so `site.hits` holds exactly the requests that crawl sent. Example:

```python
def test_go_pay_redirect_is_off_origin(home):
    site, r = home          # the shared crawl: read it, never change it
    ...
```

A test that needs other limits or another start page takes `site` (a fresh server for that
test) and calls `crawl(...)` itself.
Sample scrubbing, the "could not record" report and finding `/api/...` paths in JavaScript have
their own fast tests in `tests/test_sample_redaction.py` (`tests/test_capture.py` needs a browser
for every test; its `test_form_data_post_keeps_its_text_fields_never_the_file` sends a `FormData` POST
with a binary file, #730). `wait_idle` and its `deadline` have fast tests with a fake page and a fake
clock in `tests/test_capture_wait_idle.py`, and the submit window (`submit_request_ids`) with a fake
page in `tests/test_capture_submit_window.py`, and keeping a repeated GET once in
`tests/test_capture_same_get.py`. Reads to another host of the same site, the refused-call report
and the "no answer" note are fast tests with stand-in requests in `tests/test_sister_hosts.py`
(two local host names cannot be given to both Chromium and Playwright's own fetch on every
machine); the fixture page `/loop-fetch` checks the repeat and the report in a real browser. The rules for which links are never followed and when a WebSocket may connect
are fast tests in `tests/test_link_policy.py`. The fake values are tested in
`tests/test_sentinels.py`, the retry rules (`--retry-rejected`) in `tests/test_retry.py`, the IndexedDB / Cache Storage comparison and which databases to rebuild
(`_idb_to_rebuild`, `_why_not_rebuilt`) in `tests/test_stores.py`, and
browser validation on the fixture page
`tests/fixtures/site/validity.html`.
Shadow roots (#690): `tests/test_extract_shadow.py` reads the fixture page `/shadow` (a form in an open root, one
in a closed root, a root in a root, a group with no form, three hosts of one tag, a host under `aria-hidden`, buttons)
and checks each `>>>` selector finds its element; its last test crawls the page and sends the coupon form.
`tests/test_shadow_page_scripts.py` checks the other page scripts in a root (the live check before a click, the
submit clock, a form's lists, the probe's messages). `tests/test_shadow_selector_parity.py` (node, not a browser)
keeps the loader's `>>>` splitter, the scanner's copy and `split_shadow` in `schema` the same.

## Changing the scanner

- New risk word or language: add it to `risk.py` **and** a test case in `tests/test_risk.py`.
- New field in the output: change the schema first (see [`../schema`](../schema/README.md)).
- Any change that makes the scanner click or send more than before needs a test that shows
  the fixture server still receives no forbidden request.
- Update this README in the same change.

## Known limits (accepted, not fixed)

- Controls inside tabs, a closed shadow root and iframes are not recorded (open shadow roots are, #690). Links
  inside a shadow root are not followed, and a field group in a root needs an element around it inside the root
  (fields and a button at the root's top are not a group). Controls inside a collapsed
  `<details>` are recorded, and a form there gets its `opener_selector` and, for nested closed drawers,
  `outer_opener_selectors`. A single field in a closed `<details>` inside a form gets the same keys on
  the field (#231).
- A visually hidden `<button>` can have a box larger than 2 px (padding), so it is not
  recognised as hidden; it is clicked like any other control.
- Header-like groups made of a select and a menu button are read as a "form". When the
  submit selector matches more than one element the form is skipped with
  `error: submit control selector matches N elements` (17 of these on the PrestaShop demo).
- Page-load non-GET requests (for example GraphQL reads) are allowed without
  `--allow-mutations`, and logged as `page_load_mutation`. Blocking them would break sites
  that read through POST.
- A landmark control (header, nav, footer) with the same text, selector, risk and role as one
  clicked earlier is assumed to do the same thing, so it is not clicked again.
- A site that keeps a long-poll open costs up to `settle_timeout_ms` once per page load, not
  per click: an unanswered request is waited for once, reported once per endpoint, and then
  `networkidle` is no longer waited for. There is no overall time limit for a scan yet
  (planned: `--max-duration`).
- Words like "Send" stay `mutating`, not `irreversible`: contact forms must be submittable
  with `--allow-mutations`.
- The full scanner suite, browser tests included, takes about 5.5 minutes.

## Scanning a real site

- Use a staging copy first, not production.
- `--allow-mutations` writes real records: contact messages, carts, sign-ups. Logged in
  (`--login-user`) it can also change the account (close tickets, reply, create an API key), so use
  a test account made for scanning, never a real person's.
- The scanner pauses only between page visits (`--page-delay-ms`), not between requests or actions, and does not read `Crawl-delay` in `robots.txt`. It obeys the `Disallow` and `Allow` rules of the `User-agent: *` groups for every page and frame the browser loads (#387, #405), not for the reads a page makes.
- The browser identifies as HeadlessChrome, so bot walls may block it.
- Planned, NOT built yet: a per-request or per-action delay, `--user-agent`, and a log of the writes made.

## To do: found by the first full end-to-end run (2026-10-18)

Short story. The scanner saw golden's `401` on the order API but not that the working calls carried a pass, so nothing tells the agent to write an `auth` block. (The first row is now built: see "Auth facts". The agent side is issue #46.)

A Codex review (`gpt-6.1-sol`) of the first full run found these. Each item was checked against the code unless it says "check first". **None of this is built**, except the row marked done.

| Priority | What | Why it matters |
|---|---|---|
| ~~high~~ done | ~~**Record auth facts before the secrets are removed.**~~ Built 2026-10-19 (issue #25): see "Auth facts". The agent proposing the config from them is issue #46. | Calls that worked with a pass no longer look public. |
