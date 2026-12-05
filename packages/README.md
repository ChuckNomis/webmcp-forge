# packages

Turns a website into a **draft set of WebMCP tools** that a person can review and publish.

Think of it as a two-step assembly line:

1. A **scanner** walks the website like a careful tourist and writes down what it sees:
   pages, forms, buttons and the network calls they make. No AI. Same site in, same notes out.
2. A **drafter** (an LLM) reads those notes and proposes tools such as
   `search_rooms` or `create_booking`. Plain code then double-checks every claim the LLM made.

```
website --> scanner --> site-map.json --> drafter                --> scan-result.json (draft)
            (Playwright,                  (LangChain + Bedrock/OpenAI,|
             no AI)                        then a strict checker)    v
                                       human review (webmcp-forge-publish review) -> client approval -> publish

A gap the drafter cannot fill (#56):
scan-result.json (rescan_requests) --> a person runs webmcp-forge-scan --rescan --> site-map.json (same ids, more facts)
                                                                          --> drafter again
  kind explore (#375)             --> a person runs webmcp-forge-explore --rescan --> site-map.json (+ the experiments' flows)
```

Nothing is published automatically. The output is always a **draft**.

To see a whole run in one place, `webmcp-forge-run collect` copies a run's files (site map, draft, review page, manifest, try reports) into one folder, `out/runs/<site_id>/<run_name>/`, and builds `run.html`: the five stages in a line and one row per tool that follows it from the scan to the try result. To start a whole run from a URL and watch it, `webmcp-forge-run ui` serves a page on `http://127.0.0.1:8400/` that runs the same commands one by one. See [run/README.md](run/README.md).

## The parts

| Folder | Package | What it does | README |
|---|---|---|---|
| [`schema/`](schema/) | `webmcp-forge-schema` | The shared contract: JSON Schemas for each file, examples and a validator | [schema/README.md](schema/README.md) |
| [`scanner/`](scanner/) | `webmcp-forge-scanner` | Crawls a site and writes `site-map.json` (command: `webmcp-forge-scan`) | [scanner/README.md](scanner/README.md) |
| [`drafter/`](drafter/) | `webmcp-forge-drafter` | Reads `site-map.json`, writes the draft `scan-result.json` (command: `webmcp-forge-draft`). On an explorer's site map it is the editor of the flows: each completed flow's checked tool design becomes a tool | [drafter/README.md](drafter/README.md) |
| [`loader-tests/`](loader-tests/) | `webmcp-forge-loader-tests` | Browser tests for the real loader (`../loader/webmcp-forge-loader.js`): a tiny local site, a manifest and a stub `document.modelContext`; each tool is called and its request and result checked | [loader-tests/README.md](loader-tests/README.md) |
| [`explorer/`](explorer/) | `webmcp-forge-explorer` | Scans a site by using it. Built so far: a Chrome starter, the safety guard, the permission file, a fake identity, a step script, the recorder, `build_site_map` (writes what it saw into a site map, optional `steps`, `flows`, request `role`, `scan.explorer`), the agent graph with resume, the command `webmcp-forge-explore <url> --site-id ID`, and `webmcp-forge-replay` (replays a draft's safe `dom_simulation` tools through the real loader and notes in review_notes which ones fail, and writes the check of each tool to the draft's `checks`: two calls of a plain GET, two page loads of a DOM tool, #374; with `--repair N` the drafter repairs the failed tools, or an explore request is added for them, and the draft is replayed again, at most 2 rounds, #486) (tested with a scripted model; phase 3 ran it with a real model on golden and silver: scores lower than the scanner's, results in an internal note (not in this repo)) | [explorer/README.md](explorer/README.md) |
| [`drift/`](drift/) | `webmcp-forge-drift` | The drift check of a **live** manifest (E1 of the MVP design, #139), run by hand. `check` opens a site's pages in a headless Chromium with the real loader and the manifest, calls each plain read tool (a `GET`) once with a saved sample, counts what the selectors of each form and DOM tool match, and never runs anything that writes (a `POST`, a form, a click: never called, and any write the browser tries is refused). It writes a small JSON and a text summary per site and exits 0 (nothing broken), 1 (drift), 2 (bad input) or 3 (could not run). Running it every night in the cloud is not built (taken out until a site is live; PR #228 has it) (commands: `webmcp-forge-drift check`, `webmcp-forge-drift browser-check`). The same package has `webmcp-forge-try` (#239): it runs the tools of a plan file through the real loader and writes `report.html` (per tool: its answer, the requests, what changed on the page, a screenshot before and after with the changes boxed in red), `try.json`, a video and a Playwright trace; `--watch` opens a visible browser with a panel and red boxes, `--step` waits before each tool; writes are refused unless `--allow-writes` and never go to checkout, contact, account, sign-up, newsletter or chat places | [drift/README.md](drift/README.md) |
| [`run/`](run/) | `webmcp-forge-run` | One folder and one page for a whole run (#256). `collect` copies a run's site map, draft, review page, manifest and try folders into `out/runs/<site_id>/<run_name>/` (copy only) and builds `run.html`: five stage boxes (scan, draft, review, published, try) and one row per tool, joined by name through every stage, with the first place its chain breaks and a link to its card in the try report. `page` builds it again from a folder the stages wrote into, `new` makes an empty run folder, and `out/runs/index.html` lists every run. These run no stage: no AI, no AWS, no browser, no network (commands: `webmcp-forge-run collect`, `webmcp-forge-run page`, `webmcp-forge-run new`). `webmcp-forge-run ui` (#516) is a local web page that starts the same stage commands of a whole run from a URL and shows each stage with its log, a Stop button and a link to `run.html` | [run/README.md](run/README.md) |
| [`publish/`](publish/) | `webmcp-forge-publish` | `review` builds one HTML page that shows drafts to a person (each tool, its inputs and safety flags, the check results, and a "Check these" list with tick boxes; no server). `publish` checks a reviewed draft again and, when a person approves, writes its manifest to `manifests/<site_id>.json`; `serve` serves that folder next to the loader like the CDN; `upload` checks a published manifest again and puts it on the CDN's S3 bucket, which keeps the last 10 versions; `rollback` puts an earlier version back and `off` publishes the live manifest with no tools (or without some) as a kill switch; `build-loader` builds the loader file from its source in `loader/src/` (#719); `upload-loader` puts the loader and its small first file (#570) on the CDN as versioned files that never change and prints the script tags with their `integrity` hashes (#40) (commands: `webmcp-forge-publish review`, `webmcp-forge-publish publish`, `webmcp-forge-publish serve`, `webmcp-forge-publish upload`, `webmcp-forge-publish rollback`, `webmcp-forge-publish off`, `webmcp-forge-publish build-loader`, `webmcp-forge-publish upload-loader`) | [publish/README.md](publish/README.md) |

`scanner` and `drafter` never import each other. They only talk through files, and
`schema` defines what those files look like. That is why you can re-run the drafter on an old
site-map without scanning again.

## Quick start

On Windows, the wrapper `webmcp-forge` at the repo root (`webmcp-forge.ps1`, `webmcp-forge.cmd`, `webmcp-forge` for Git Bash) runs any command below from this folder with UTF-8 on and `.env` loaded for the model commands: `webmcp-forge scan <url> --site-id x` is `uv run webmcp-forge-scan <url> --site-id x`. Its guide is [`WEBMCP_FORGE.md`](../WEBMCP_FORGE.md); its tests are in `wrapper-tests/` (`uv run pytest wrapper-tests -q`).

The list below is the whole path, one command per part.

```bash
cd packages
uv sync                                  # install every package
uv run playwright install chromium       # one-time: the scanner's browser

# 1. scan a site of your own (here one that runs on your machine on :3003)
uv run webmcp-forge-scan http://localhost:3003 --site-id restful-booker-local --allow-mutations
#    optional: add --dry-run-irreversible (record the Place order request, nothing is sent),
#    --probe-limits (one extra short-text submit per accepted form, to learn a minimum length; a form
#    the scan does not send gets it as a dry run, nothing sent),
#    --retry-rejected (a form rejected with 400/422 whose message names one field is sent once more
#    with another value for that field, from a fixed list) and
#    --fill-dependent (fill forms round by round, so selects the page fills get their options)

# 2. turn the site-map into draft tools (needs AWS access to Bedrock, or an OpenAI key with `--provider openai` or `WEBMCP_FORGE_PROVIDER=openai`; see `drafter/README.md`)
uv run webmcp-forge-draft out/restful-booker-local/site-map.json --model "$WEBMCP_FORGE_MODEL"
#    by default one small call per distinct thing on the site, then a merge (--flow units);
#    --flow single is one long conversation, cheaper (see `drafter/README.md`, "The unit flow")

# 5. read the drafts as one page, then publish the one you approve (see publish/README.md)
uv run webmcp-forge-publish review          # writes out/review.html from every draft under out/; open it in a browser
uv run webmcp-forge-publish publish out/restful-booker-local/scan-result.json --approve --expect-sha256 <from the page>

# 6. put the published manifest on the CDN (needs AWS sign-in; --dry-run first calls nothing):
#    bucket and address: WEBMCP_FORGE_CDN_BUCKET / WEBMCP_FORGE_CDN_URL, or --bucket / --cdn-url
uv run webmcp-forge-publish upload restful-booker-local --dry-run

# 7. a live tool misbehaves? turn it off (or all tools), and put an earlier version back later
#    (these change the bucket only, not the file in git; the command says what to do about that):
uv run webmcp-forge-publish off restful-booker-local --tool create_booking
uv run webmcp-forge-publish rollback restful-booker-local --list
uv run webmcp-forge-publish rollback restful-booker-local

# 8. is a published manifest still right on the live site? (reads only; never runs anything that writes.
#    A site other than localhost needs the owner's permission record, see drift/README.md.)
uv run webmcp-forge-drift check golden-fork-local --manifest ../manifests/golden-fork-local.json \
    --drift-file drift/examples/golden-fork-local.drift.json

# 9. watch the tools of a plan run, with a report of what each did to the page (add --watch to see it live)
uv run webmcp-forge-try golden-fork-local --manifest ../manifests/golden-fork-local.json \
    --plan drift/examples/golden-fork-local.try-plan.json --site http://localhost:8090 --allow-writes
```

Files appear under `out/<site_id>/` (`site-map.json`, then `scan-result.json` and the agent's
conversation, `agent-transcript.json`;). `webmcp-forge-publish review` writes `out/review.html`.
`out/` is git-ignored. Never commit scan output: it can contain real URLs and sample data.

## Running the tests

```bash
uv run pytest -m "not browser" -q    # fast: no browser, no network, no LLM (seconds)
uv run pytest -q                     # everything, including real Chromium tests (about an hour)
```

The agent's tests use a scripted fake model, so they never call AWS.

The drift check (`drift/`) has fast tests (191: the rule that nothing which writes is ever called, the report, the files,
a fake S3, the Dockerfile and the Terraform text) and browser tests on a tiny local site with the real loader
(`uv run pytest drift -m browser -q`, about 20 seconds). See [drift/README.md](drift/README.md).

The loader (the script a client site loads to register the published tools) has its own browser
tests in `loader-tests/`. They run in the full run, or alone in about 12 minutes. Change the loader in
`loader/src/` and build it first (#719): the tests load the built `loader/webmcp-forge-loader.js`.

```bash
uv run webmcp-forge-publish build-loader        # loader/src/ -> loader/webmcp-forge-loader.js (comment-only lines removed)
uv run pytest loader-tests -m browser -q
node --check ../loader/webmcp-forge-loader.js   # syntax only; no output = OK
```

### CI

[`.github/workflows/loader-tests.yaml`](../.github/workflows/loader-tests.yaml) (workflow `loader-tests`, no secrets, no AWS):

- `fast` runs on every push (not on pull requests for now): `uv sync`, `uv run pytest -m "not browser" -q`, then `node --check` on the loader script.
- `browser` runs nightly (03:00 UTC) and on manual dispatch: installs Chromium and runs `uv run pytest scanner explorer loader-tests publish drift -m browser -q` (the explorer's, the drift check's, the bench's and the golden scorer's browser tests are included; the explorer's live `mcp` test stays off without `EXPLORER_MCP=1`). The live golden test stays off (`GOLDEN_E2E` unset). The frozen golden draft in `loader-tests/fixtures/` is checked by the publisher (fast job) and loaded by the real loader (nightly job); the draft-on-the-golden-site run stays off (`LOADER_DRAFT` unset).

### A test server stops at once

A test that starts a server itself passes `poll_interval=0.01`:

```python
threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
```

Without it, each `server.shutdown()` waits up to 0.5 s (Python's default). That adds up over
a suite: `publish/tests/test_serve.py` (23 tests) went from 13 s to 0.5 s (#699). One setting in
[`conftest.py`](conftest.py) would not reach a run of one package or one file (its rootdir is the package).

### Running every browser suite in one process

```bash
uv run pytest scanner explorer loader-tests publish drift -m browser -q   # locally about 61 minutes
```

Measured on 2026-12-01 (one Windows machine, 1,518 tests): scanner 43 minutes, loader-tests 12, explorer 5,
drift 41 s, publish 4 s.

```bash
# the explorer alone, fast and browser tests together: about 110 s
uv run pytest explorer -q
```

Playwright's sync API allows one `sync_playwright()` per thread, so the browser suites must not
each start their own. [`conftest.py`](conftest.py) (this folder) has one session-scoped fixture,
`playwright_browser`: a headless Chromium, closed when the session ends. The scanner's `browser`
fixture and the loader's `loader_browser` both return it. It imports Playwright only when a test
needs it, so `-m "not browser"` runs work without browsers installed. The scanner's own `crawl()`
starts a separate Playwright on a worker thread, so it runs fine beside the shared one.

That conftest is loaded only when `packages/` is pytest's rootdir: run pytest from here
with two or more packages (as above) or none (`uv run pytest -q`). `uv run pytest scanner` or a
run inside one package makes that package the rootdir; its `browser` / `loader_browser` fixture
then starts its own Chromium, which is fine because only that package runs. A new browser suite
should take `playwright_browser` the same way instead of calling `sync_playwright()` itself.

## Safety in one list

- Fallback selectors (#497): the loader tries a tool's `fallback_selectors` only when a selector finds nothing,
  and only on a tool that needs no approval, so a write never lands on an element a fallback found. Code writes
  them from the scan (each one found exactly the same element), never the model; the validator refuses any other.
  See `loader-tests/README.md`, "Fallback selectors".
- Rescan requests (#56): the agent only writes a closed list (five kinds, ids into the site map);
  it never starts a scan or an exploration. Kind `explore` (#375) is run by a person with
  `webmcp-forge-explore --rescan`, under the explorer's own guard and permission rules (see `explorer/README.md`). A person runs `webmcp-forge-scan --rescan`, which checks the list again before
  any network access (the same `webmcp_forge_schema.rescan` check, the site map hash, the site's own
  origin). The two read kinds only look (nothing submitted, every write refused); the two write kinds
  also need `--allow-mutations` and write scope, else they are skipped. See `scanner/README.md`.
- A host other than localhost needs the owner's permission file (the site record, `--permission`,
  scanner and explorer). A scan that writes (`--allow-mutations`, `--dry-run-irreversible`,
  `--probe-limits`, `--retry-rejected`) needs `"scope": "write"` in it, and both tools never touch
  the record's `never_touch` paths. In read scope a POST is a write and is refused, except a path the
  owner lists in `read_posts` (#339: a search sent as POST, exact path, on a host of the same site; #712: or
  that path with one named body field, such as `action=hb_compare`, when the path also holds a write);
  the scanner, the explorer and `webmcp-forge-try` send those (#386; each one checks every redirect hop again). See `schema/README.md`, "Site record".
- The scanner does not open a page the site's `robots.txt` refuses for `User-agent: *` (#387; it is
  listed as `robots_disallow`), unless `--ignore-robots` is given with a permission file. The
  request guard checks every page and frame the browser loads (#405): the start page, the login
  page, links, sitemap addresses, redirects, a page reached by a click or a GET form, the page a
  login submit lands on, and a page or frame the site loads by itself. The explorer does not read
  `robots.txt`. See `scanner/README.md`, "robots.txt page rules".
- The scanner never clicks or submits anything it classifies as `irreversible` or `auth`
  (pay, delete, log in, log out). Anything it cannot classify is treated as `mutating`. The one
  exception is the opt-in `--dry-run-irreversible`: it clicks a real button (never a link, never
  a form with a card field) while the guard refuses every write, to record the request the page
  would make. A standard HTML form is caught in the page before the browser sends it, and the
  guard still refuses it if that misses: during the click it refuses every navigation, a harmless
  GET too. Afterwards the page's storage is put back and the clicked page is thrown away before
  writes are allowed again; if that fails, writes stay off for the rest of the scan. The opt-in
  `--fill-dependent` fills such forms the same protected way but never clicks their submit. See
  `scanner/README.md` "Dry run of irreversible buttons" and "Filling a form round by round".
- A button with no words (only an icon) is looked at before an `--allow-mutations` scan presses it:
  it is clicked once while every request is refused, reads too, so nothing reaches the site. If a
  write it tried says order, pay or delete (or is a `DELETE`), it becomes `irreversible` and is never
  pressed. If the look cannot run, the button is not pressed. The real press is guarded the same way.
  See `scanner/README.md` "Look before pressing a button without words".
- A field a person cannot see (a spam trap, `hidden: true` in the site-map) is never filled by the
  scanner and never becomes a tool input.
- Form submits and other changing requests only happen with `--allow-mutations`. The opt-in
  `--retry-rejected` adds at most one more submit per form, only after a 400/422 that names one field;
  the new value comes from a fixed list, never from the site's text.
- The scanner contacts only the site: every request off the start URL's origin is refused, except a
  read (GET, HEAD, OPTIONS, never a page load) to another host of the same site (`api-m.example.co.il`
  for `www.example.co.il`, by the public suffix list, #327). A refused API call is listed in
  `not_explored` as `off_origin`. See `scanner/README.md` "Safety rules".
  The explorer's guard also counts a sister host as the site for a fetch, XHR or beacon, writes too
  (held to `--max-writes`), but not for a page load (`explorer/README.md` "Sister hosts", #334).
- A tool may call a host of the same site too (#329): its `request.path` is the full URL, code fills
  the manifest's `endpoint_allowlist`, and the page's csrf token and login pass stay on the page's own
  origin. See `schema/README.md` and `drafter/README.md`.
- Secrets (cookies, tokens, passwords, secret headers such as `X-CSRFToken`, tokens inside
  URLs in body samples) are redacted or dropped before anything is written. See the scanner
  README, "Safety rules", for exactly what is caught.
- To say *which* calls carried a pass, the scanner compares secret header values with values it
  saw in answers, cookies, meta tags and storage **in memory only**, then writes just names and
  paths (`auth_facts`, e.g. "`authorization`, `Bearer `, from `POST /api/session` → `token`") and
  forgets every value. See the scanner README, "Auth facts".
- Text from the scanned site never goes into the LLM's instructions, only into tool results.
- A login (`--login-user`, scanner and explorer) takes the password only from an environment
  variable or AWS Secrets Manager (`--login-secret`), tries it once, never records the login request, scrubs the username, password and
  session values from the output, and blocks logout requests. The explorer logs in by itself, so
  its model never sees the password, and only on localhost for now.
- The explorer's browser driver (chrome-devtools-mcp) runs with its usage statistics to Google
  turned off (`--no-usage-statistics`). See `explorer/README.md` "DevTools MCP".
- Tools may never ask for raw card numbers, CVV or expiry. Payments use a `payment_method_id`.
- **We never touch the card form.** No tool fills, wraps, replaces or submits the site's card form. A
  tool ends before the payment step; the site's own form takes the payment. See "Payments and agent
  wallets" below.
- The loader never changes an element the site marked `data-poppy-user-step="interaction"` and never
  sends a form it marked `"submission"`, whatever the manifest says (#418).
- Whether an `api_call` needs approval comes from its own request (method, path, query, body)
  (`webmcp_forge_schema/approval.py`, #214); a safe-looking button never frees a write. Its strictest level
  (`person`) is the loader's own rule, which the loader enforces whatever the draft says; the rest is
  enforced by the validator and by `webmcp-forge-publish` (`publish`, `upload` and `rollback`, also without a
  site map, #234) through `consequential` and `requires_end_user_approval`.
- A `consequential` tool (orders, payments, messages, deletes) needs end-user approval. Today the
  loader asks every time with a box (`window.confirm`). *Planned, not built (#173):* approval by
  risk. Medium-risk tools (send a message, book a table) are approved by the user in the agent's
  chat, with a one-time token the loader checks. Money and can't-undo steps (pay, delete) keep a
  person's click on the page: the site's own button, or an in-page box (#33).
- `webmcp-forge-publish review` only reads drafts and site-maps. Its page escapes every word from the site and
  the model, loads nothing from the network and lets only its own script run (a Content-Security-Policy
  with the script's hash). The page holds site data, so it goes in `out/` and is never committed.
- `webmcp-forge-publish upload` is the one command that changes something live. It checks the manifest again
  first, uploads nothing unless you name the bucket, never deletes anything (older versions stay in the
  bucket), and `--dry-run` makes no AWS call. Its tests use a fake S3 and never reach AWS.
- `webmcp-forge-publish upload-loader` changes the loader that customer pages run (#40), and its small first file (#570). It never changes a version that is
  already on the CDN (a conditional put, and it refuses other content under a version that is taken), so a page whose
  tag pins a version with its `integrity` hash keeps that exact file. `--dry-run` makes no AWS call. Its tests use a
  fake S3.
- `webmcp-forge-publish rollback` and `webmcp-forge-publish off` also change something live, and like `upload` they never
  delete anything: `rollback` copies an earlier version on top, `off` puts the live manifest back with its tools
  list emptied (or without the tools you named). Neither touches the file in git, so the live manifest then
  differs from it, and a later `upload` of the git file would undo the change; the commands say so. `--dry-run`
  reads S3 but writes nothing. Their tests use a fake S3 and never reach AWS.
- `webmcp-forge-drift` only reads. It calls a tool only if it is a plain `GET` that the manifest does not mark consequential,
  and never a `POST`, a form, a DOM step or a bridge tool (their selectors are only counted). The browser it starts
  refuses every request that is not a `GET`, `HEAD` or `OPTIONS`, switches off page beacons, and never reaches the cloud
  metadata addresses. A site other than localhost is opened only with the owner's permission record (a stand-in for the
  site record, #142). Its tests use a tiny local site and a fake S3 and never reach AWS; the Terraform and the container
  are code only and have not been applied. See `drift/README.md`.

## Payments and agent wallets

Short story: a person tells an agent "buy me this pizza". The agent uses our tools to find the dish,
fill the cart and give the address. Then it reaches the card form. There our tools stop. The agent's
wallet (or the person) fills the site's own card form, and a read tool of ours says if the order
went through.

```
find product -> cart -> address, delivery -> [ card form ] -> order status
\_________ our tools __________________/    the site's own     our tool
                                            form, not ours
```

**The rule: we never touch the card form.** Decided 2026-11-13.

Why:

- **Agent wallets are made for the normal form.** ChatGPT Wallet (OpenAI, 2026-11-13, with Visa,
  Mastercard and American Express) gives the agent a one-time card number after the person approves the
  purchase in ChatGPT (items, total, card, Face ID). The agent enters it in the site's existing checkout.
  OpenAI: it "works out of the box with existing checkout pages and payment forms", so the site builds
  nothing for the wallet.
- **A card tool would take the card number as an input.** Then the number passes through the AI model.
  The wallet exists so that this never happens.
- **We often can not reach the form.** Many sites show the card form in a frame from the payment
  company (Stripe and others). A script on the page can not read or fill that frame.
- **Card rules.** Code that handles card numbers falls under the card industry's security rules (PCI).

What is built today (nothing new was built for this decision; it was already how the parts behave):

| Part | What it does |
|---|---|
| Scanner | Marks card fields `sensitive: true` and never sends a form that pays (`scanner/README.md`, "Card fields") |
| Drafter's validator | Refuses a card field as an input or a fill step; a tool from a flow that stopped at payment must end before the payment step and be `consequential` (`drafter/README.md`, "Stopped at payment") |
| Loader | Asks the person before a call with a money word, whatever the manifest says (`loader-tests/README.md`) |
| Loader | Never changes what the site marked `data-poppy-user-step="interaction"` and never sends what it marked `"submission"` (Poppy 1.0), whatever the manifest says (#418, `loader-tests/README.md`, "Steps only the person may do") |
| `webmcp-forge-try` | Never writes to checkout or payment places (`drift/README.md`) |

A site's saved payment method (`payment_method_id`, the bullet above) is a different road: the card is
already stored on the site, the tool sends only its id, and the loader asks the person first.

*Planned, not built:*

- A tool that stops at payment tells the agent what is next: the payment page, the total, what is
  missing, in the shape of the UCP checkout object (#414).
- An order status read tool, so the agent can tell the person the order went through (#415).
- The approval box in an agent's own browser, where no person sees the page (#173). A first small
  step: when Poppy's `navigator.poppy.controller` says `agent`, open no box and say that the person
  must do the step (#419).
- The loader adds the `data-poppy-user-step` mark to a payment step the manifest knows (#418, part 2).
- `webmcp-forge-publish` writes a `poppy.json` for the owner to host (#417).
- Tool answers also carry `structuredContent` (#420), and shop actions use the common tool names (#421).
- The scan records the WebMCP tools a page already has, so we do not draft them again (#422).
- An optional Web Bot Auth signature on the scanner's and explorer's requests (#423).
- Golden gets a card form in a frame, user-step marks and a Poppy file (#424).
- Decide if we tell a site owner that the site blocks agent browsers (#416), and if we make a product
  feed for ChatGPT from a scan (#425).

How this fits the other projects (read 2026-11-13; all of them move fast):

| Project | What it is | For us |
|---|---|---|
| ChatGPT Wallet | The agent pays in the site's own form with a one-time card | The reason for the rule above. OpenAI's launch post lists "add WebMCP tools" as a step for a business |
| Shopify WebMCP | Shopify's own tools on every store (`update_cart`, `get_checkout`, `complete_checkout`) | The same split: no new card details through a tool, the buyer sees the total first. See goal #159 |
| UCP (Universal Commerce Protocol) | A common checkout language for shops (Google, Shopify and others): `/.well-known/ucp` and server endpoints | We can not add server endpoints with a script. We can borrow its checkout object and statuses for tool answers (#414) |
| AP2 mandates | A signed note "the person approved this total" | A page can not check one today. A possible proof for #173 later |
| Wix WebMCP | An app the owner adds: a script copies the tools of the site's MCP server into the page (generic tools such as `CallWixSiteAPI`) | The same split: the visitor pays on the checkout page. Same decision as Shopify (#159) |
| Personal Agent Protocol (Poppy 1.0, 2026-11-13) | A site publishes what an agent may do (`/.well-known/poppy.json`), sign-in with OAuth | Not about payment (its checkout is UCP). Sign-in and sessions need server code, so not for us. Three parts need none: a static file (#417), marks for steps only the person may do (#418) and the `controller` signal (#419) |
| Web Bot Auth | The agent signs its requests so a firewall knows it | A site that blocks the agent gets nothing from our tools (#416) |

Not known yet: how the ChatGPT agent finds and calls WebMCP tools (the partner playbook does not say),
and how the wallet handles a card form in a payment company's frame.

## Design decisions

These were agreed at the start and still hold:

- **Scanner is rules only, one pass.** No AI and no classifier in v1. Same site in, same notes out.
  Its risk check has two rule-based opinions: the word rules, and the names developers give a
  control (an icon `<use href="#icon-credit-card">`, a `fa-trash` class), which can only raise
  the risk (see "The risk rules" in [`scanner/README.md`](scanner/README.md)). No AI model may run
  in the scanner, not even as an opt-in, raise-only opinion (decided in ticket #96).
  The model's risk opinion lives in the agent, and it can only add approval on top of the
  validator's floor. A button with no words and no names that say anything gets a rule instead,
  "look before you press" (ticket #103, built): before pressing it the scanner clicks it once with
  every request refused and reads the write it tried (see "Look before pressing a button without
  words" in the scanner README).
- **The contract comes first.** The file formats in [`schema/`](schema/) were defined before any code.
- **Tools are atomic, one step per page, component or view** (`search_menu`, `add_to_cart`,
  `place_order`). There are no composite "do the whole journey" tools and no `flow` action type.
  The visiting AI agent strings steps together at runtime and sees each page's tools through
  WebMCP `toolchange` events.
- **Exactly four tiers:** `declarative_form`, `api_call`, `dom_simulation`, `bridge_call`.
- **Irreversible steps are never sent by the scanner.** They are marked `consequential: true`
  and `requires_end_user_approval: true`, so the end user must approve them.
- **The scanner never publishes.** A draft goes through our review, then client approval, then publish.
- **Patterns, not packages.** We did not import heavy Node/TypeScript tools (Stagehand,
  webmcp-forge-core). The scanner stays pure Python and borrows three proven ideas:
  1. strict deny-lists for network noise (analytics, APM, static files, framework prefetch);
  2. baseline JSON Schemas generated from real traffic with `genson`, so the LLM only refines
     descriptions and constraints and cannot invent fields;
  3. stable selectors first (`data-testid`, `name`, `aria-label`, human `#id`, role + text).
     Each control also gets a plain-CSS `css_selector` (or `null`) that `document.querySelector` can run.
- **The drafter runs locally** with LangChain, on OpenAI or Bedrock (`eu-north-1`). Bedrock is the default, but every
  real run so far used OpenAI (the first Bedrock run is #57). Moving it to AgentCore Runtime comes later.

## Not built yet

- A follow-up scan loop (the agent asking for extra scans).
- A model-based risk opinion (today: word rules plus code names, see the scanner README).
- Scanning behind a login: **built in the scanner** (2026-10-19, `webmcp-forge-scan --login-url /login
  --login-user NAME`, password from `WEBMCP_FORGE_LOGIN_PASSWORD`; see "Scanning behind a login" in
  `scanner/README.md`). Still open: a saved browser session
  (`--storage-state`) for two-factor or single sign-on logins.
- Drift detection (find a published tool that stopped working). **The check is built (2026-11-03, #139 and #44):** `webmcp-forge-drift check` (see `drift/README.md`) checks a live manifest when a person runs it. Not built: running it every night in the cloud (taken out until a site is live; PR #228 has it) and an alert (E2, #140). Who approves a change after drift is found: the same path as any change, a person reads the review page and runs `webmcp-forge-publish publish --approve`, then `upload`; the undo tools are `webmcp-forge-publish rollback` and `off` (#138). Still missing: a login for tools behind one and a check of the answer's shape.
- Per-page agent runs with a merge step, and a measured token budget (see the plan's follow-ups).

## Keeping the docs true

Each folder above has its own README that says what that part does and how. When a feature
changes a part, that part's README is updated in the same change. See the root `CLAUDE.md`.
