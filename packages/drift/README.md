# drift (`webmcp-forge-drift` and `webmcp-forge-try`)

Two commands on the same browser part: `webmcp-forge-drift check` (finds tools that went stale, never writes) and `webmcp-forge-try`
(runs the tools of a plan and shows what they did, see "Watching tools run: `webmcp-forge-try`").

A published manifest can go stale without anyone noticing. A short story: on Monday the site's newsletter form is
`<form id="newsletter">` and the manifest's `subscribe_newsletter` tool points at `#newsletter`. On Tuesday the owner
redesigns the page and the form becomes `<form id="signup">`. Nothing crashes. The tool is still registered, and the
first agent that uses it gets "form not found". The drift check finds this the same night:

```
$ uv run webmcp-forge-drift check golden-fork-local --manifest <manifest> --drift-file drift/examples/golden-fork-local.drift.json
Drift check for golden-fork-local (http://localhost:8090) at 2026-11-03T08:36:40Z: DRIFT
27 tools: 16 ok, 3 broken, 8 not checked

BROKEN (3)
  get_faq_entries (api_call) [/]: GET /api/faq-v2 failed: HTTP 404
  search_menu (declarative_form) [/menu]: field q: the selector matches 0 elements, it should match exactly 1 element
  check_reservation_availability (declarative_form) [/reserve]: form: the selector matches 0 elements, it should match exactly 1 element
...
```

(Output of 2026-11-03, with the frozen draft of that day and three things broken on purpose. Some tool names have changed
since: `get_faq_entries` is `get_faq_tab` in today's draft.)

It opens the live site in a headless Chromium **with the real loader** (`loader/webmcp-forge-loader.js`)
and the manifest, then looks at every tool. **It never runs anything that writes.** Exit code 0 = nothing broken,
1 = drift, 2 = bad input, 3 = it could not run. A person runs it by hand. Running it every night in the cloud is not
built (see "Not built: the nightly run").

```bash
cd packages
uv run playwright install chromium          # one-time
uv run webmcp-forge-drift check <site_id> --manifest <path or URL> --site <url> [--drift-file FILE] [--permission FILE]
uv run pytest drift -m "not browser" -q     # fast tests, a few seconds
uv run pytest drift -m browser -q           # browser tests on a tiny local site, about 20 seconds
```

## Watching tools run: `webmcp-forge-try`

`webmcp-forge-drift check` never runs anything that writes, so it can never show you a tool *working*. `webmcp-forge-try` is the other
half: you write a short plan (which tools, on which page, with which input), and it runs exactly those tools through the
real loader, then shows you what each one did to the page. A short story: the plan says "on a product page, run
`add_to_cart`". The report says: the tool answered ok, it sent `POST /cart/add 200`, the cart badge went `0 -> 1`, and
here are two pictures, before and after, with the changed parts boxed in red.

```bash
cd packages
uv run webmcp-forge-try golden-fork-local --manifest <path or URL> --plan drift/examples/golden-fork-local.try-plan.json \
    --site http://localhost:8090 --allow-writes
# 8 of 8 answered ok
# Report: out\try\golden-fork-local\20261104-120000\report.html    <- open this in a browser
# Trace:  uv run playwright show-trace out/try/golden-fork-local/20261104-120000/trace.zip
uv run webmcp-forge-try golden-fork-local --manifest <...> --plan <...> --site http://localhost:8090 --allow-writes --watch --step
```

It uses the same loader, the same manifest served from memory, the same stand-in `document.modelContext` and the same
browser session as the check (`browser.py`, `page_stub.js`), so what you see is what the loader does. No AI, no AWS.

### The plan file

A JSON list. Each entry runs one tool (example: `examples/golden-fork-local.try-plan.json`):

```json
[
  {"tool": "suggest_menu_items", "page": "/menu", "args": {"q": "pizza"}, "note": "a read that needs /menu"},
  {"tool": "join_waitlist", "page": "/", "args": {"name": "Sample Name", "phone": "0500000000", "party_size": 2}},
  {"tool": "clear_order_history", "page": "/lab/buttons", "cleanup": true}
]
```

| Key | Meaning |
|---|---|
| `tool` | the tool's name. Only tools named in the plan run. A name that is not in the manifest is a plan error (see "The plan check"), and that entry is not run |
| `request` | instead of `tool`: a plain fetch the page makes, `{"method": "GET", "path": "/cart.js", "body": {...}}`. The body is sent as JSON; with `"encoding": "form"` (#748, the same name as the manifest's `api_call`) it must be a flat object and is sent urlencoded (`action=shop_compare&ids=7`). For checks and clean-up that no tool does (is the cart empty? clear it). It goes through the same guard |
| `page` | a path (`/menu`) or a full address on the same site. Left out: the plan check picks one (see below) |
| `args` | the tool's input (default `{}`) |
| `note` | a sentence shown in the report |
| `reload` | `true`: open the page again first. Otherwise the page stays open between entries that name it, so a filled cart is still filled. A new document (#544): when the open page holds a new document since the last entry (the site loaded it by itself, or a step of an earlier tool did), the next entry first waits on it for its loader (as long as a page open waits, 15 s) and the settle time, and then runs there, so what the new document shows is kept; its card says so. Only when no loader starts within the wait is the page opened again (the card says that too), because a new document has no tools until its loader is ready; that open waits for its loader in the same way, so a page whose loader never starts costs up to twice the wait for that entry. Example: in Lakeside run 11 the city's home page loaded a new document by itself during entry 24 of 35; before #544, entries 25 to 35 all failed with `the tool is not registered on /` within 60 ms |
| `cleanup` | `true`: a clean-up step. **All clean-up entries run at the end, in file order, always**, even when a tool before them failed |

An unknown key is an error (a typo would silently change the run). `--site` can be left out when the plan has full
addresses. A failed tool does not stop the plan: the next entries still run.

### The plan check (before anything runs)

Every manifest tool has `available_on` (routes such as `/products/{id}`; missing means every page). The loader only registers a
tool on a page that fits, so a plan that runs `check_product_store_availability` on `/collections/dryers` could only say "not
registered". The plan check says it first and **does not run that entry** (status `skipped`):

- **wrong page:** the plan's page does not fit the tool's `available_on` (a query is ignored, like the loader's
  `location.pathname`; a form tool that the loader also offers on other pages since #467 would only open its page there, so a
  plan still runs it on its own page), shown as `wrong page: the plan's page /collections/dryers does not fit the tool's available_on ['/products/{id}']`;
- **unknown tool:** the name is not in the manifest;
- **no page:** the entry has no `page` and none can be found. A page is found in this order: the page of the entry before
  (when the tool is available there), the `pages` of the drift file (`--drift-file FILE`, a page for a route with a
  placeholder, as for `webmcp-forge-drift check`), the tool's first route without a placeholder, the home page when the tool
  has no `available_on`.

The problems are printed before the run, shown in a **Plan check** box at the top of `report.html` (and in `plan_check` of
`try.json`), and listed by `--dry-run` (exit 1 when there are any). A skipped entry counts as not ok (exit 1). The route
rules are the loader's own: `try_routes.py` is a copy of `route_matches` and `browser_path` of
`webmcp_forge_golden.loader_routes` (drift must not depend on the golden scorer); a test runs both on the same cases. A broken URL
(`https://[bad/x`) has the path `""` in both (#606).

### What it writes (under `--out`, default `out/try/<site_id>/<timestamp>/`)

- `report.html`: one static file, no server, no script. A **Plan check** box on top, then one card per entry:
  - **What the tool is:** its kind (`api_call`, `dom_simulation`, `declarative_form`, `bridge_call`), consequential or not,
    where it is available, the input schema (short), and for a DOM or form tool its steps (`click availability-modal-opener > div
    > button`); for an API tool the request template (`GET /products/{{productsid}}`), the request it actually sent
    (`GET /products/1234567890123`) and where each `{{value}}` came from (the input, or "not in the input": the page or the
    loader supplies it). A click tool can send a request the template does not show: the site's own script sends it after
    the click (see the lists below).
  - the tool and its input, its **answer** (ok or error, a short text) and **the full answer** in an expandable block (cut at
    20 KB), and **what the loader said** (its warnings and errors during the call). A read tool (a `GET` `api_call`, or a
    `POST` that the write guard let go as a read during the call, because its address as the browser sent it is in the
    site record's `read_posts`: the loader's own rules for the inputs decide that address, so `7.0` is `7`) whose answer is a whole web page (`web_page: true`, #581: a login page,
    or the site's own page for a path it no longer knows) is an error: `error: a read tool answered with a web page, not
    data, after a redirect to /… (HTTP 200): Log in to your account` (#688, `reads_only` in `try_run.py`). A write keeps
    its `ok`: a form POST that ends on a thank-you page did work. An answer that does not have a field that the tool's
    `output` picks (#4) is an error too: `error: the answer has no field date (HTTP 200)`;
    a DOM tool whose steps ran while the page shows an error (`page_errors`, #3) is `ok, but the page shows an error: ...`;
  - the **requests in three lists**: *sent by the tool* (the loader's own request for this call; a form's submit; a plan
    `request`), *the site's reaction* (same-site requests that followed the tool's click or fill), and *background* (other hosts:
    pixels, trackers, chat; collapsed, shown as a count). A POST the site record lists in `read_posts` gets `"read_post": true`
    in `try.json` (a read, not a lead). A refused request keeps its "refused" mark in its list, and the
    guard's refusals are listed with their reason;
  - **what changed on the page**, what the tool touched (`#qty: fill: 2`, `#add: click`), and the pictures **before | after**
    side by side. The pictures are in `shots/` next to the file (keep the folder together). Changes read like
    `#badge: "0" -> "2"`, `#qty: 1 -> 2`, `new text: "Added to cart" (in #toast)`; they come from a MutationObserver plus the
    values of the fields, are capped at 30 lines, and long text is cut. In the "after" picture the changed elements are boxed
    in red.
  - **A click that moved the page** (#337). A DOM tool whose click loads another page halfway through its steps cannot
    finish: the loader runs in the page that is gone. Instead of Playwright's "Execution context was destroyed" the answer
    says `error: a click moved the page to /event-board during step 1 (click "section > app-ui-button > a"), so the 5
    later steps did not run`. If a later step's element was still on the page being left, the loader may have run it there
    and answered. The card then keeps the loader's answer and gets a note: after an ok, `a click moved the page to /other
    during step 1 (click "#go"): the 1 later step was run on the page being left, so what it did or read is from that
    page, not from /other`; after an error (the loader stopped at some step, so no count), `...: the loader's answer is
    about the page being left, not about /other`. A page that did not open (the guard refused it, or it failed) shows as
    `an address that did not open (refused or failed: see the requests)`.

    *How the step is found:* `webmcp-forge-try` gives the page watcher (`try_page.js`) the selectors of the tool's click steps.
    A click counts for a step only when the element it was sent to matches that step's selector (the loader clicks the
    very element its selector found), so a label's second click on its box, a box the loader ticks for a fill, or a click
    inside a panel is not a step. The watcher remembers that step only while the loader's `el.click()` runs (until the
    next microtask). A submit button is a special case, because the browser starts a form's page load later: its step is
    named only when the page leaves for the form's own address (its `action`, path only) and the page's own handlers did
    not cancel the submit (checked at that moment, when they have all run). When the page starts to leave (the
    Navigation API's `navigate` event; not a `pushState` or `#hash` change, not a download), the watcher prints one
    console line with the remembered step, or `none`. The
    line reaches Python even when the page goes away. So a later click the loader runs on the page being left, a select
    whose script changes the address, or the page's own timer is never blamed on a click. With `none` (or an `api_call`
    tool) the answer says only `the page moved to /x before the tool answered`, and an answered call gets no extra note.
    The watcher keeps its own copy of `console.debug` from before the site's scripts run, so a site that switches the
    console off does not hide the line. The count of later steps is the manifest's: a step the loader would skip (no
    value) is counted too. Known limit: a link whose page script moves the page later (after a timer or an `await`)
    gets the plain `the page moved to /x before the tool answered`; naming no step is better than naming a wrong one.

  *How the three lists are made:* Chromium's DevTools protocol (`Network.requestWillBeSent`) tells which script started each
  request. If the first script frame with an address (the check's own fetch wrapper has none) is the loader's script, the
  request is the tool's. If the loader is only lower in the stack, the loader clicked and the site's handler sent it (the
  site's reaction), except for an `api_call` or bridge tool where a site wrapper around `fetch` sits between (still the tool's).
  A form tool's document request is the tool's. Other hosts are background. If the protocol gave no answer for a request, it
  lands in the site's reaction list.
- `try.json`: the same data for machines (the cards, the hashes of the manifest and loader, the options, the exit code).
- `video/*.webm`: Playwright's recording of the page, and `trace.zip`: Playwright's trace (screenshots and page snapshots
  of every step). Open the trace with `uv run playwright show-trace out/try/<site_id>/<timestamp>/trace.zip` (the exact
  line is printed at the end and written in the report).

Exit codes: 0 every planned entry answered ok, 1 a tool failed (or a clean-up step) or an entry was skipped by the plan check, 2 bad input (nothing is written),
3 the browser could not start, or you pressed Ctrl+C (the record of the entries that already ran is still written; the
clean-up steps are not run).

### Live: `--watch` and `--step`

- `--watch` opens a visible Chromium. A small panel in the top right corner of the page says
  `tool 3 of 12: add_to_cart {...} -> running` and then `ok` or `error` (amber, green, red bar). Each field or button the
  tool touches (found with capture listeners for focus, input, change and click) gets a red box with a short label
  (`fill: 2`, `click`, `select: ...`) that stays for about 3 x `--slow-ms`. `--slow-ms` (default 500) is the pause before
  and after each tool. **Limit:** the loader does a tool's own steps in a few milliseconds, so the boxes show *what* it
  touched, but you cannot watch the clicks happen one by one (that would need a step delay in the loader).
- `--step` waits before each tool: press Enter in the terminal, or click **Next** in the panel.
- The panel and the boxes live in **one element with a closed shadow root and `pointer-events: none`**. The site's CSS
  cannot reach in, a selector such as `div` or `button` (the loader's or a tool's) cannot match anything inside it, a click
  never lands on it (only the Next button takes clicks), and the page cannot read it. The element (`<webmcp-forge-try-panel>`)
  sits in `<html>` next to `<body>`, not inside it. A test checks this
  (`test_the_panel_never_matches_a_selector_and_never_takes_a_click`). The panel is hidden while a screenshot is taken.

### Safety: what a tool may write

1. **Only the planned tools run.** `--dry-run` prints what would run and opens nothing (no browser, no folder).
2. Reads (GET, HEAD, OPTIONS) always go. The loader's own `confirm` ("An AI agent wants to run X ... Allow?", or with an
   approval sentence "An AI agent wants to: Send a lead for "Dana". ... Allow?", #726; shown for a tool the manifest marks
   consequential; only a `confirm` in one of these two forms that ends in `Allow?` counts, `says_yes` in `try_run.py`) is
   answered **no** unless `--allow-writes`, and always with `--no-approval` (at once, so the loader answers
   `approval_unavailable`, a box nobody saw, #33; nothing is sent). The card then says `not run: the loader asked
   "Allow?" and no person answered (...)`, and for a DOM tool asked during its run how many steps ran before the
   question; with it the plan's answer is yes, but
   on a site that is not localhost not when the loader itself warns "this looks hard to undo". Any box the site opens is
   dismissed (and the card says so). `--no-approval` is for a run that may write (`--allow-writes`, for a read that is
   a POST) but must never fill a form that asks first. A yes does not open a closed path: a dry form test with
   `--allow-writes --allow-write-path '^/api/search$'` fills the form, and its send to another path is refused by rule 6.
3. A write is refused, even with `--allow-writes`, when its path or host is **checkout, contact, account, sign-up,
   register, newsletter, subscribe, payment or chat** (a path segment, so `contact-us` and `/Checkout` count, `accounting`
   does not; a host such as intercom or zendesk), or under a `never_touch` path of the site record.
4. On a site that is not localhost a write to an **order** path (`/orders`) is refused too: the command never places an
   order on a real site.
5. A POST the site record lists in `read_posts` (#386; a search sent as POST, such as the Lakeside event filter on the
   sister host `api2.`) is a read: it goes without `--allow-writes`, and a plan `request` entry to it needs no
   `--allow-writes` either (its path is read as the browser sends it: Hebrew `%`-encoded, `try_routes.browser_path`). The rule is the shared `is_read_post` (exact path, on the site's host or another host of the
   same site with the same scheme and port, POST only). Rules 3 and 4 still win. An entry that names a body field (#712,
   `{"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}}`, see `schema/README.md`) is matched against the
   request's body and `Content-Type` (`TrySession._refuses_write` gives them to `WritePolicy.check`), so the compare goes
   and `action=add_item_to_cart` to the same path is refused. A plan `request` entry to that path needs no
   `--allow-writes` when it has `"encoding": "form"` and its body holds the field (#748: the plan check reads the body
   as the page sends it, `try_plan.form_text`, and the path's query); a JSON body or the other action still needs it. A redirect hop is checked without its body, so it never matches a
   body entry (rule 9).
6. Every other write is refused unless `--allow-writes`. With it, a write goes only to **the site's own host** (never to an
   analytics or chat host), and with `--allow-write-path REGEX` (repeatable) only to a matching path, for example
   `--allow-write-path '^/cart/'`. (In Git Bash a pattern that starts with `/` is turned into a Windows path: set
   `MSYS_NO_PATHCONV=1` or use PowerShell.)
7. A site that is not localhost needs `--permission FILE` (the site record), as for the check; its `never_touch` paths are
   not opened or written to, and a plan that names one is refused with exit 2.
8. A page's `sendBeacon` or keepalive write is switched off as in the check and shown in the report (also to a
   `read_posts` path: the in-page switch does not read the list).
9. **Redirect hops.** Playwright's route sees only the first request of a redirect chain, so a POST that may go (a
   `read_posts` one, or any write with `--allow-writes`) that the server answers with 307 to `POST /contact` would reach
   `/contact` unseen. When a write may go, the session starts one DevTools (CDP) `Fetch` session on the browser
   (`TrySession._watch_hops`): it pauses every request and asks rules 3 to 6 again for each redirect hop. A refused hop is
   never sent and is in the card like any refusal. If the session cannot start, the run stops (exit 3) and closes what it opened. The session is on the whole
   browser, so it also checks the hops of another context in the same browser: the command starts a browser of its own. A run with no
   `read_posts` and no `--allow-writes` does not start it (every write is refused at its first request).

Every refusal is in the card ("refused by the guard") and the site never receives the request. What the guard cannot see: a
write hidden in a call to a harmless-looking path (a GraphQL mutation); use `--allow-write-path` on a real site. Leaving a
cart empty is the plan's job: end it with clean-up `request` entries (`GET /cart.js`, `POST /cart/clear.js`).

The browser window is 1366x900, the same as the explorer's (so a shop shows the layout the tool was recorded on; a test pins it). Other options: `--settle-ms` (wait after a page opens, default 1000), `--locale he-IL`, `--loader` and `--manifest` as in the
check, and `--trace snapshots|full|off`. The default `snapshots` records the page's DOM at every step (small). `full` adds
Playwright's screenshot filmstrip, which on a page with animations grew to **3 GB for a 7-minute run on a real shop**, so it
is off by default (the `video/` and the before/after pictures show the same thing).

If a page registers a WebMCP tool of its own with the same name as a manifest tool (a real shop did, for `get_cart` and
`add_to_cart`), the loader's tool is refused because the name is taken, and the tool that answers is the page's. The card then
says "the answer is not the loader's" and shows the loader's lines. (Chrome behaves the same way.)

A field that comes on the page during the call (the email box of a waitlist's "No account") is in "What changed on the page" when the
tool filled it: `#email: (none) -> a@example.com`. A box that the page replaces after the fill is found by its `id`
(without an `id` it is missing). A new field that nobody touched is not listed.

Known limits: a tool that makes the page load again (a form submit, a link) loses the watcher's changes on the old page;
the card says so and the "after" picture is the new page. Changed elements outside the picture are counted, not boxed.
Only the first 40 requests of a tool are listed.

## What it does with each tool

The check opens each page that a tool lives on once (`/` for a tool without `available_on`), waits for the loader,
then for each tool on that page:

| Tool | What the check does | Result |
|---|---|---|
| Any tool | Is it registered by the loader on that page, and is the page the visitor is on (its address when the tool is checked: a single-page app's router may have moved it after the load) one of the tool's `available_on` routes? (The loader decides from the page's address, so a moved page or a changed route shows here. Since #467 the loader offers a form tool with a fixed page on every page, only to open its page, so being registered on a page that `/reserve` now redirects to is not enough.) | not registered, or `it is not on its own page: /book is not one of ['/reserve'] ...`: `broken` |
| A **plain read**: a `GET` `api_call` that the manifest does not mark `consequential` or `requires_end_user_approval`, that has no `request.auth` and no `navigate_to`, and whose address and name do not say delete, cancel or log out | **Called once** with its saved sample (or with `{}` when it needs no input), 500 ms after the call before. If the loader says `rate_limited` (it allows 30 calls in 10 seconds), the check waits as long as it says and asks once more | answer `ok` and HTTP 2xx: `ok`. HTTP 4xx/5xx, a timeout, an error: `broken`. A whole web page where data was expected (`web_page: true`, #581: a login page, or the site's own page for a path it no longer knows): `broken`, also after a redirect, which the reason names (`GET /api/orders answered with a web page, not data, after a redirect to /…`, #688). The check has no login, so a read behind a cookie login is `broken` here, as an HTTP 401 is. A tool with `output` (#4) whose answer does not have a picked field: `broken` (`GET /api/shows answered, but it has no field name (shows: title): did the site rename it?`), also when the answer is too large to pick from. No sample for a tool that needs input: `not_checked` ("not called (no sample)") |
| A **form** (`declarative_form`) | Counts what its selectors match. **Never submitted.** | see "Selector rules" |
| A **DOM tool** (`dom_simulation`) | Counts what its steps' selectors match. **Never clicked or filled.** | see "Selector rules" |
| Everything else: a `POST`, `PUT`, `PATCH` or `DELETE`, a `GET` that is consequential or asks first, a `bridge_call` | **Never called** | `not_checked`, with the reason ("writes (POST /api/waitlist): never called") |

`ok` means the tool still looks right. `broken` means a person should look at it. `not_checked` is not a failure: it
says what the check chose not to do, and why. But a run where **nothing at all** was verified (every tool is
`not_checked`: a site behind a login, a manifest of only writers) is not reported as `ok`: its result is `error`
(exit 3), because a quiet "ok" must never mean "I looked at nothing". A manifest with no tools (what `webmcp-forge-publish
off` leaves) is fine.

If the page changes under one tool while the check looks at it (a script redirects the page), that tool is
`not_checked` ("the page changed while the tool was being looked at") and the check goes on with the next one.

**Time.** A site gets `--site-minutes` (10) in all. When it runs out, the rest of the tools are `not_checked` ("the time
limit for this site ran out") and, if nothing was found broken before, the result is `error` (exit 3): the report says it
did not finish, and the job goes on with the next site.

### What "never runs anything that writes" means

Four layers, each on its own enough to stop a write:

1. **The call gate** (`classify.call_blocker`): only a plain read is ever called. Everything that can write is refused
   there, whatever else the tool says, and whether or not the drift file has a sample for it. The one place that runs a
   tool (`view.call` in `check.py`) sits behind it; a test keeps it that way.
2. **The loader's own question:** if a tool the check does call still makes the loader ask "Allow?", the box is
   dismissed at once. Nobody says yes. The loader answers "user declined" or (#33) `approval_unavailable`, and the
   tool is `not_checked` either way.
3. **The network guard** (`browser.py`): only `GET`, `HEAD` and `OPTIONS` leave the browser. Any other request is
   refused and listed in the report (`blocked_requests`), whoever sent it. So even a page script that posts when the page
   loads (the golden site posts to `/api/track`) never reaches the site.
4. **Beacons on the way out:** a page can send a request while it is being closed (`pagehide`), which Playwright's
   network guard cannot see. `navigator.sendBeacon` and a `fetch` with `keepalive` that is not a GET are switched off in
   the page (`page_stub.js`). Checked on the golden site: 64 requests, all GET.

It also never lets a page reach the cloud's metadata addresses (`169.254.x.x`, `fe80::`, AWS's `fd00:ec2::254`), and it
fetches the manifest and the loader only over https (http for localhost) and follows a redirect only to such an address
(`addresses.py`, `sources.py`). A *name* that resolves to such an address (DNS rebinding) is not caught, because the browser
looks names up itself.

A `GET` that really changes things and is not marked or named as such is the one thing this cannot see. The agent's
validator (ticket #129) is where that should be caught; the check adds only the word rule (a `GET` with `delete`,
`remove`, `cancel`, `unsubscribe`, `deactivate`, `destroy`, `close account` or a log-out word in its address, query keys
or name is not called). The word lists are the shared ones in `webmcp_forge_schema/get_verbs.py`.

A tool on a sister host of the site (#329) has a full URL in its `request.path`; the check calls it through the loader like any read and reads `never_touch` against that URL's path (`webmcp_forge_schema.sites.split_target`).

## Selector rules

For a form or a DOM tool the check runs `querySelectorAll` on the page as it is (nothing is clicked or filled) and
compares the count with what the loader needs:

A selector with `>>>` goes into open shadow roots, as in the loader (#560): `promo-widget >>> form` looks for the form
inside the open shadow root of each `<promo-widget>`; a closed root finds nothing. The root is read through the
prototype, as the loader reads it, `>>>` inside quotes, brackets or a `/* comment */` is text, and every part is
checked (a broken one is not valid). When the page replaced the `shadowRoot` getter or a root's `querySelectorAll`
(they no longer print as the browser's), `>>>` finds nothing, as in the loader.

| Selector | Must match | Why |
|---|---|---|
| a form's `form_selector` | exactly 1 element, and it is a `<form>` | the loader refuses 0 ("form not found"), 2 or more, and a non-form |
| a form's field | exactly 1 element inside that form, or a group of radios (or checkboxes) with one name, or several of which exactly 1 is shown | what the loader fills |
| a DOM `fill`, `select` | exactly 1 element (or a radio/checkbox group), or several of which exactly 1 is shown | same |
| a DOM `click` | exactly 1 element, or several of which exactly 1 is shown | the loader refuses 0 and 2 or more shown; of several with one shown (a hidden twin: a phone menu's copy, a closed dialog's copy) it uses the shown one (#463) |
| a DOM `click` with a `value` | at least 1 element | the selector finds a group of options, and the value chooses one (#3) |

"Shown" is the loader's first look (`hiding()`): not under `aria-hidden` and not inside a transparent wrapper (also
across shadow roots, up to the host, #560; a `display: contents` wrapper has no box, so its opacity does not count), drawn, larger than 1 px, not off screen to the left or top, not
transparent, not `visibility: hidden`. A form field whose one shown match has a hidden twin of
the same `name` in the same form (not disabled) is `broken`: the loader refuses it, because the twin would be sent
too.
| a DOM `wait_for`, `extract` | at least 1 element | they read a list or wait for a thing. A real call of a tool whose extracts all come back empty is `ok: false` ("found nothing to read", after waiting 5 s, #330), so `webmcp-forge-try` shows it as an error |

Rules about *when* it looks:

- It keeps looking for `--wait-ms` (3 seconds) before it says a selector matches too few, because a page may draw its
  content a moment after load. A selector that is not valid CSS is `broken` at once.
- **Steps after the first `click` of a DOM tool are not looked at.** After a click the page may redraw (a wizard shows
  its next step), so they cannot be judged from the page as it is. They are listed in the report as `not_checked`, and the
  tool's reason says "N not looked at".
- If a form is not found, its fields are not reported as broken too: one cause, one finding.
- **Fallback selectors (#497).** When a selector finds nothing and the tool has `fallback_selectors` for it, the check
  tries them in order with the same rule, as the loader would. The first that fits makes the check a `warning`
  ("field q: works on a fallback: [name=q] (...); #old-q finds nothing"), not `broken`. The tool stays `ok`, its reason
  says "N only on a fallback (warning)", and the text report lists such tools on one line. The exit code does not
  change. A form found by its fallback is the one its fields are looked for in. Not on a tool that needs approval
  (the loader never uses a fallback there), and not when the selector finds two or more elements. The loader uses the first
  fallback that finds something, so when that one does not fit the check is `broken`. Fix the manifest soon: the
  selector itself failed, and the other fallbacks may drift too.
- A field that the page only adds after another choice would show as broken. The loader waits for such fields; the
  check does not. If a tool keeps flagging for this reason, list the selector in `ignore_selectors` of the drift file
  (see below): it is then reported as `not_checked` ("the drift file says to leave it out"), not as drift.

## The pages: which page does a tool live on?

- No `available_on`: the home page `/`.
- `available_on` with a plain path (`/menu`): that page.
- `available_on` with a placeholder (`/menu/{id}-{slug}`): the check cannot guess a real page, so the drift file must say
  one in `pages`. Without it the tool is `not_checked` and the reason shows the line to add.

The page address is compared the way the browser shows it: a trailing slash and percent-encoding do not make a redirect
(`/תפריט` and `/%D7%AA...` are the same page). A page that answers 4xx/5xx, or cannot be opened, makes its tools `broken`. A page that redirects to a log-in page
(`login`, `sign-in`, `sso`, `auth` in the address) makes them `not_checked` ("needs a login, which the check does not
have yet"). Any other redirect is not judged by itself (`/` moving to `/en/` can be harmless for a tool that is on every
page): each tool is judged by whether the loader registers it on the page the visitor lands on. If it does not, it is
`broken` and the reason says where the visitor landed ("the page now sends the visitor to /en/menu").

## The drift file: sample inputs, pages, permission

One small JSON file per site. Example (`examples/golden-fork-local.drift.json`):

```json
{
  "site_id": "golden-fork-local",
  "site": "http://localhost:8090",
  "pages": {"/menu/{id}-{slug}": "/menu/1-margherita"},
  "samples": {"suggest_menu_items": {"q": "pizza"}, "get_faq_tab": {"tab": "Ordering"}}
}
```

| Key | Needed? | What |
|---|---|---|
| `site_id` | yes | the manifest's site id (must equal the one on the command line) |
| `site` | yes (or `--site`) | the live site: scheme and host, no path |
| `manifest` | no | where to read the manifest, a path or an https address (for example the site's `https://your-site/webmcp-forge/tools.json`) |
| `permission` | for any site but localhost | the site record: `{"site", "approved_by", "date"}`, plus optional `scope`, `contact`, `main_jobs`, `never_touch` (see "Permission") |
| `pages` | no | route with a `{placeholder}` -> a real page |
| `samples` | no | tool name -> the input object to call that tool with |
| `ignore_selectors` | no | tool name -> labels to leave out, as the report names them (`"field city"`, `"form"`, `"step 3 (click)"`): for a field the page only adds after another choice |

Unknown keys are refused: a typo like `sample` would otherwise drop all your samples without a word.

**Where do sample inputs live, and why there?** The decision, with the options:

- *In the manifest's `input_schema` (`examples`).* Good: next to the tool. Bad: the manifest is public (every visitor
  and agent gets it), the agent does not write examples, and a sample is a value only the check needs.
- *From the draft's recorded values* (the scanner and explorer record what they typed). Good: nothing to write. Bad:
  the draft is not kept after publishing, and recorded values were typed into a real form, so they may be a real person's.
- *In a per-site drift file, kept with the site's record.* Chosen. Good: private, one place, a person decides each
  value, and it sits next to the site record (#142: the record is its `permission`). Bad: someone writes it, and must update it when the
  tool's inputs change (the check says so: "the saved sample no longer fits the tool").

A tool with no required inputs needs no sample: it is called with `{}`. A tool with required inputs and no sample is
`not_checked` ("not called (no sample): it needs q and the drift file has none for it"). A sample for a tool that is not
called (a `POST`) is ignored and listed in `notes`. **Never put a real person's details or a password in a sample.**

## Permission: the site record

A site other than `localhost` / `127.0.0.1` is opened only if there is a **site record** (the owner's permission, ticket
#142) for it: `{"site": "https://tickets.example.com", "approved_by": "Dana Levi", "date": "2026-10-22"}`, plus optional `scope`,
`contact`, `main_jobs` and `never_touch`. It is the same file the scanner and the explorer read, checked by the same code
(`webmcp_forge_schema.permission`; `permission.py` here only turns its refusals into this command's exit 2). Pass it with
`--permission FILE`, or put it in the drift file under `permission`. Without it the command exits 2.

- The check only reads, so any valid record is enough: `scope` (read or write) makes no difference to it.
- **`never_touch` is respected.** A page under one of those paths is not opened (its tools are `not_checked`: "the site
  record says never to touch /admin"), and a read tool whose address is under one is not called. Paths are read the way the
  scanner reads them (case, `%`-encoding, `..` ignored), so `/Admin` matches `/admin`.
- A record given for `localhost` is checked and used too.

## The report

`webmcp-forge-drift check` prints the text and writes both files to `out/drift/<site_id>/` (`--out` changes the folder;
never commit anything under `out/`):

- `drift-report.json`, for machines (the alerts, ticket #140, will read it):

```json
{
  "report_version": 1, "site_id": "golden-fork-local", "site": "http://localhost:8090",
  "checked_at": "2026-11-03T08:36:40Z", "result": "drift",
  "counts": {"ok": 16, "broken": 3, "not_checked": 8},
  "manifest": {"source": "...", "sha256": "...", "tools": 27},
  "loader": {"source": "...", "sha256": "..."},
  "tools": [{"name": "search_menu", "type": "declarative_form", "status": "broken", "page": "/menu", "how": "selectors",
             "reason": "field q: the selector matches 0 elements, it should match exactly 1 element",
             "checks": [{"kind": "selector", "status": "broken", "detail": "...", "selector": "[name=\"query\"]", "matches": 0}]}],
  "notes": [], "blocked_requests": ["POST localhost/api/track (x13)"]
}
```

- `drift-report.txt`, for people: broken first, then not checked, then ok, one line each.

`result` is `ok` (nothing broken, and at least one tool verified), `drift` (something is broken), `refused` (the permission
or the drift file was bad, so the site was not opened) or `error` (the check could not run, did not finish, or verified
nothing: the browser did not start, the time ran out, every tool is `not_checked`; `reason` says why).
Each tool has `status` (`ok`, `broken`, `not_checked`), `how` (`called`, `selectors`, or `null`), one `reason`, and the list
of `checks` behind it (`registered`, `call`, `selector`). A selector check may also be `warning`: it works only on a
fallback selector (#497, see "Selector rules"); its tool stays `ok`. `sha256` ties a report to the exact manifest and loader that were tested.

**Exit codes of `check`:** 0 no tool is broken and at least one was verified (`not_checked` tools are fine), 1 drift (at
least one tool is broken), 2 bad input (a bad file or address, no permission; one line `error: ...`, nothing is written),
3 the check could not run, did not finish or verified nothing (the report is still written, with `result: "error"`).

## Not built: the nightly run

The check runs when a person runs it. Running it every night in the cloud (a container on ECS Fargate started by
EventBridge Scheduler, a bucket for the drift files and the reports, a `nightly` command, and a CI job that builds the
image) was written in PR #228 and taken out again on 2026-11-04, so it costs nothing and waits until a site is live. To
bring it back, start from that PR: `webmcp-forge-drift nightly`, `store.py`, `nightly.py`, the `Dockerfile` and
an internal note (not in this repo).

## Files

| File | What |
|---|---|
| `src/webmcp_forge_drift/cli.py` | the `webmcp-forge-drift` command: `check`, `browser-check`; the permission gate |
| `src/webmcp_forge_drift/classify.py` | **the safety rule.** `call_blocker` (may this tool be called?) and `selector_checks` (what to look at). No browser |
| `src/webmcp_forge_drift/check.py` | one check of one site: pages, registered, call a read, count selectors. The only place that calls a tool |
| `src/webmcp_forge_drift/browser.py` | Chromium, the stand-in `document.modelContext`, serving the loader and manifest from memory, and the write guard |
| `src/webmcp_forge_drift/page_stub.js` | runs in every page first (its fetch guard says it is the browser's own fetch, so the loader's check of #128 does not warn on every site; a site's own wrapper is still seen): the session asks for preview mode (#319: a site published with `--preview` is checked with its tools, and the report adds the note `the manifest is in preview (#319): this check sees its tools, but a visitor gets them only after opening a page with ?webmcp-forge=preview ...`, and `webmcp-forge-try` prints `Preview (#319): this manifest is in preview. ...` after its summary and writes `"preview": true` in the options of `try.json`), no beacons, the stand-in, the loader's `<script>` tag |
| `src/webmcp_forge_drift/try_cli.py` | the `webmcp-forge-try` command: reads the plan, the permission, the manifest and the loader, runs, writes the record |
| `src/webmcp_forge_drift/try_plan.py` | reads and checks the plan file (`tool` or `request`, `page`, `args`, `note`, `reload`, `cleanup`); `form_text` writes a form `request` body as the page sends it (#748) |
| `src/webmcp_forge_drift/try_check.py` | the plan check: does each entry's page fit its tool's `available_on`, is the tool in the manifest, which page for an entry without one |
| `src/webmcp_forge_drift/try_routes.py` | the loader's route rules in Python (a copy of the golden scorer's `route_matches`) |
| `src/webmcp_forge_drift/try_tool.py` | what a tool is (kind, steps, request template, value sources, schema) and the three request lists |
| `src/webmcp_forge_drift/try_guard.py` | **the write rules of `webmcp-forge-try`**: the never list, orders, `read_posts`, `--allow-writes`, `--allow-write-path` |
| `src/webmcp_forge_drift/try_run.py` | runs the entries on one browser session: pages, screenshots, the watcher, the requests, the panel |
| `src/webmcp_forge_drift/try_page.js` | runs in every page: the change watcher, the touch listeners (and, during a call, one console line when the page starts to leave, with the click step that caused it, #337), the panel and boxes in a closed shadow root |
| `src/webmcp_forge_drift/try_changes.py` | turns the watcher's raw facts into short change lines and the red boxes |
| `src/webmcp_forge_drift/try_report.py` | `report.html`, `try.json`, the text summary |
| `src/webmcp_forge_drift/report.py` | the report: JSON, text, exit codes |
| `src/webmcp_forge_drift/drift_file.py` | reads and checks the drift file |
| `src/webmcp_forge_drift/permission.py` | the site record gate: the shared `webmcp_forge_schema.permission`, with its refusals turned into `InputError` (exit 2) |
| `src/webmcp_forge_drift/addresses.py` | the addresses the check never talks to (cloud metadata, link-local) |
| `src/webmcp_forge_drift/sources.py` | reads the manifest and the loader from a path or an https address |
| `examples/golden-fork-local.drift.json` | a drift file for the golden demo site |
| `examples/golden-fork-local.try-plan.json` | a plan for `webmcp-forge-try` on the golden demo site (reads, the waitlist, a quick order, a clean-up) |
| `tests/` | see below |

## How the loader and manifest get onto the page

The site may not have the loader tag at all (the golden demo site doesn't), and even one that does may point at another copy of the manifest. So
the check does what the loader tests do: a stand-in `document.modelContext` (Chromium has no WebMCP yet), and a `<script>`
tag for the **real loader file** added to the page. The browser's requests for the loader and the manifest are answered
from memory (Playwright `route`) at a made-up address (`https://webmcp-forge-drift.test/loader/webmcp-forge-loader.js`), so the page
loads exactly the manifest and loader the check was given. A loader tag the site already has is stopped. The site's
Content-Security-Policy is bypassed for this (it would block our script), so **a policy that blocks the runtime on the real
site is not seen here, and neither is a site that removed its loader tag**: the check adds its own tag, so it would still
register every tool. It does write one thing down: if a page had no `<script data-site-id="<site_id>">` of its own, the report's
`notes` say so ("2 of 9 pages have no ... loader tag of their own"). The golden demo site has none, so it always shows that
note; on a real site with the tag on every page it should never appear.

## Tests

```bash
cd packages
uv run pytest drift -m "not browser" -q     # 226 fast tests
uv run pytest drift -m browser -q           # 52 browser tests
```

| File | What it pins |
|---|---|
| `test_drift_classify.py` | **never call a writer**: only a plain `GET` passes the gate, for every method, flag, word and tool type; a tripwire that the one call sits behind the gate |
| `test_drift_check.py` | which page a tool is on; what each kind of answer of a call means (404, timeout, "asks first", login, a sample that no longer fits) |
| `test_drift_report.py` | the JSON, the text, the exit codes |
| `test_examples.py` | the two files in `examples/` still fit the frozen golden draft (`loader-tests/fixtures/golden-draft/scan-result.json`): the plan check finds no problem in the example plan (no unknown tool, no wrong page; checked without the drift file's `pages`, like the documented command); every plan input and drift-file sample is valid for its tool's `input_schema`; every sample is for a tool the check really calls (a plain read, not one marked consequential); every `pages` route is a route of the draft. When the frozen draft is replaced, this fails until the examples are updated (#400) |
| `test_drift_inputs.py` | the drift file, the permission record, the manifest and the loader |
| `test_drift_cli.py` | arguments, the permission gate, exit codes, the files written |
| `test_try_units.py` | `webmcp-forge-try` without a browser: the plan file, the "a click moved the page" sentence (which step, how many later steps, no click step seen) and the click steps the page watcher is given, the plan check (match, mismatch, missing page, unknown tool), the tool description and the request grouping, the write guard (the never list, orders, `read_posts`, allow-writes, allow-write-path), `--no-approval` reaches the policy, which boxes get yes (`says_yes`: the two loader forms, never a site's own alert, prompt or look-alike), a form plan `request` checked up front with its body (#748), a hop guard that cannot start, the change lines, the answer text, the report, the command line |
| `test_try_browser.py` | `webmcp-forge-try` on a tiny local site: fill and click change a badge and the report shows the change, the requests and two pictures; a field that a choice brings is reported when the tool fills it; a refused write shows as refused and never arrives; the "Allow?" box with an approval sentence gets yes with `--allow-writes` (its send to a path outside `--allow-write-path` is still refused) and no with `--no-approval` (#726); a `read_posts` POST goes without `--allow-writes` and its 307 hop to `/contact` is refused (#386); a body entry lets one action to a path go and refuses the other, from a tool (#712) and from a form plan `request` (#748); clean-up runs last; a click that moves the page halfway is named by step and page, also when the tool still answered ok, also after a label click (two click events) on a page that switched `console.debug` off, not for a later click on the page being left, for a submit button too (but not one the page cancelled), and never for a select that changes the address (#337); a page that loaded a new document is waited for and kept when its loader starts, and opened again when it does not (#544); the panel never matches a selector; the whole command writes the report, `try.json`, the trace and a video |
| `test_drift_browser.py` | the check on a tiny local site in a real Chromium with the real loader: a healthy site passes; a site in preview (#319) is checked with its tools; a form tool whose page moved is `broken` though the loader offers it on the new page (#467); a "redesign" is reported by tool and selector; writers are never called and the site never receives a write (also not from the page's own scripts or on page close); the command exits 1 on drift; selectors with `>>>` into open shadow roots, read as the loader reads them (#560) |
| `test_shadow_parts_parity.py` | the probe splits a `>>>` selector exactly as the loader does: both copies are cut out of their sources and run with node on one list of tricky selectors (quotes, brackets, comments, escapes, empty parts) (#560). Needs `node`; skipped without it |

The test servers stop at once (`poll_interval=0.01`, see [../README.md](../README.md), "A test server stops at once").

`tests/drift_support.py` is the tiny local site (`Site`: pages and API answers a test can change between runs, and `hits`,
everything it received) and the manifest builders. Browser tests share the workspace Chromium (`playwright_browser`, see
`packages/conftest.py`): `run_check` takes a `browser`, so a test passes the shared one; the command starts its own.

Tried by hand on 2026-11-03 against the golden demo site (`uv run python -m golden_site` in an internal note (not in this repo))
with the frozen draft of that day (the 2026-11-02 one in `loader-tests/fixtures/golden-draft/scan-result.json`, replaced on 2026-11-08; published to a temporary folder with
`webmcp-forge-publish publish ... --allow-no-site-map --approve --manifest-dir <folder>`): 27 tools, 19 ok, 8 not checked
(7 `POST` tools and 1 `GET` the draft marks consequential), exit 0. The site's own request log: 64 requests, all `GET`.
Then with three selectors and a path changed in a copy of the manifest: 3 broken, named, exit 1.

With the plan check and the three request lists (second round, same day): golden 8 of 8 ok, demostore 16 of 25 ok at 1366x900, the plan check found 0 problems in run 6's plan, the cart was empty at the end.

`webmcp-forge-try` was tried by hand on 2026-11-04. **Golden demo site** (no Docker, the 2026-11-02 frozen draft published to a temporary
folder, `drift/examples/golden-fork-local.try-plan.json`, `--allow-writes`): 8 of 8 answered ok in 21 s, including the
waitlist (`POST /api/waitlist 201`) and the quick order; a `--watch` run on three tools started the visible browser. **A real
shop, demostore.example.com** (run 6's manifest and 22 tools, the owner's site record, `--allow-writes --allow-write-path '^/cart/'
--allow-write-path '^/api/[0-9-]+/graphql'`, then clean-up `GET /cart.js`, `POST /cart/clear.js`, `GET /cart.js`): 16 of 25
ok at 1280x800 and 15 of 25 at 1366x900 (the explorer's window; the same 8 tools failed for the same reasons, and `get_product_recommendations` was registered in one run and not in the other, so it is flaky); the failures were real findings (a page that registers its own `get_cart` and `add_to_cart` so the loader's are
refused, fields "hidden from people", a 417 from the suggest endpoint). The cart was empty at the end (`item_count` 0). The
page's own analytics and tracking POSTs to other hosts (about 60) were all refused by the guard and listed in the report.

**The examples again, on 2026-11-18 (#400).** The frozen draft was replaced on 2026-11-08 (PR #326), and the plan check
had been quietly skipping 4 of the example plan's 8 entries since then: 3 tools had new names (`get_faq_tab`,
`find_locations_by_city`, `quick_order_usual`) and `join_waitlist` had moved to `/reserve`. Both example files now use the new
draft's tools, pages and inputs. Golden demo site without Docker, the frozen draft published to a temporary folder,
`--allow-writes`: **8 of 8 answered ok**, including the waitlist (`POST /api/waitlist 201`) and the quick order
(`POST /api/orders/quick 201`). `webmcp-forge-drift check` with the example drift file: 36 tools, 25 ok, 10 not checked (writes,
and GETs the draft marks consequential), and 1 broken: `clear_order_history`. That one is the draft's fault, not the
check's: it has no `available_on`, so the check looks for its `#clear-history` button on `/`, while the button is only on
`/lab/buttons`. `test_examples.py` now keeps both files in step with the frozen draft.

## Known limits and ideas (not built)

- `webmcp-forge-try`: a loader hook that waits between a tool's steps (for example a `window.__webmcpForgeStepDelayMs`) would let
  `--watch` show the clicks one by one. The loader is not changed by this tool.

- **No login.** A page behind a login (it sends the visitor to a log-in page) makes its tools `not_checked`, and so does
  a tool with `request.auth`. A plain read that is called and gets the log-in page as its answer (`web_page: true`) is
  `broken` (#688), as an HTTP 401 is. The test account (A3, #143) would let the check log in.
- **The answer's shape is checked only for a tool with `output` (#4).** Its picked fields must be there. Known limit: a
  small answer in which no item has an optional field (one show with no price) is reported as `broken`, although the
  site renamed nothing; choose a sample whose items have it. Any other read counts as `ok` when it answers 2xx with
  data (not a web page, #688), even if the JSON changed shape. An
  `expect` in the sample (keys the answer must have) would catch that.
- A bridge tool's method (`window.__toolBridge.<method>`) and a CSRF token's source (the cookie, meta tag or input) could be
  checked for existence without calling anything. Not built.
- The native browser WebMCP is not used (a stand-in, like the loader tests).
- A `GET` that changes things and does not say so is called (see above).
- The check visits every page once a night; the site's own analytics will count those visits (their writes are blocked, their
  page views are not). The browser does not yet say who it is in its user agent.
- Steps after a click are not looked at, and a field a page only adds later is flagged unless the drift file leaves it out
  (see "Selector rules").
- Adding a `navigate` step: a DOM tool's selectors are counted on the tool's own page, because the loader runs steps on the
  current page only and refuses a `navigate` to another one.
- A name that resolves to a cloud metadata address is not blocked (see "What never runs anything that writes means").
- The alerts (E2, #140) will read `reports/<site_id>/latest.json` or the failed task. Nothing sends a message yet.

## How to change it

- A new kind of check: add it to `check.py`; if it can call or click something, the rule goes in `classify.py` first, with a
  test in `test_drift_classify.py`.
- A new field in the drift file: `drift_file.py` (`KNOWN_KEYS`) and the table above.
- A new Playwright version: change `uv.lock` (the whole workspace shares one Playwright).
