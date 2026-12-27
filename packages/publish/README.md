# webmcp-forge-publish

The step between a **reviewed draft** and **tools on a site**. The drafter writes `scan-result.json`, a draft that a
person has to read. This package shows the draft as one web page for that person, checks the draft again, and when
the person approves it, `export` writes the folder the site owner puts on their own site: the runtime, the tools
(`tools.json`), a list of the tools for a person (`tools.md`) and the deploy manual (`DEPLOY.md`). Nothing is loaded
from another server: the owner hosts every file.

`publish` runs the same checks and writes only the manifest to `manifests/<site_id>.json`, and `serve` serves that
folder next to the loader on this computer, so you can try the tools on a local page first. `build-loader` builds the
runtime file from its source in `loader/src/` (comment-only lines removed).

A short story. The agent finished `out/restful-booker-local/scan-result.json`. You want to read it, so:

```bash
cd packages
uv run webmcp-forge-publish review                                                       # writes out/review.html: open it in a browser
uv run webmcp-forge-publish export out/restful-booker-local/scan-result.json             # shows what you are approving, writes nothing
uv run webmcp-forge-publish export out/restful-booker-local/scan-result.json --approve   # writes out/restful-booker-local/export/
uv run webmcp-forge-publish publish out/restful-booker-local/scan-result.json --approve  # optional: the manifest alone, for serve
uv run webmcp-forge-publish serve                                                        # serves it at http://127.0.0.1:8300/
uv run webmcp-forge-publish build-loader                                                 # after a change in loader/src/: writes loader/webmcp-forge-loader.js
```

The first command builds one page with every draft under `out/`: each tool as a card, and on the left a "Check these"
list of the tools a person must look at. For a draft that would pass, the page also shows the exact
`export ... --approve --expect-sha256 ...` line to copy. The second prints the site, every tool (the ones that ask the
person first are marked `CONSEQUENTIAL`), the agent's review notes and what it skipped, and writes **nothing**. The
third writes the folder; open its `DEPLOY.md` next. The fourth and fifth are for a try-out on this computer: `serve`'s
home page (`http://127.0.0.1:8300/`) shows the script tag for a local page.

## `webmcp-forge-publish review`: the review page

```
webmcp-forge-publish review [PATH ...] [--out FILE]
```

Without the page, a reviewer opens a 36 KB `scan-result.json` and has to work out which of 17 tools place
an order, which ones the agent was unsure about, and whether publish will even accept the file. The page
answers those questions. It is one HTML file. Open it from disk (double-click it): no server, nothing to
install.

| Option | Meaning |
|---|---|
| `PATH` | A draft file, or a folder that is searched (with its subfolders) for `scan-result.json`. Several are allowed; a draft named twice is shown once. Default: `out/` |
| `--out` | Where to write the page. Default: `out/review.html`. With `--out`, the folder must exist |

**What it reads.** Each draft, and the `site-map.json` next to it (the drafter writes both into
`out/<site_id>/`). Nothing else: it never calls a site or a model.

**What the page shows**, per draft:

- The site, the file, when it was scanned, the model and its token use, the origins, the other origins
  the tools may call, the sites that may frame the site (`allow_in_frames_from`; only when there are any),
  and the draft's sha256.
- **Ready to publish** or **Publish would refuse it**. The page runs `check_draft`, the same checks as
  `publish` (below), so it cannot disagree with `publish`. A refused draft lists the reasons. A ready
  draft shows the command to approve it, with `--expect-sha256` set to the first 12 characters of its
  hash, so the approval names this exact file. The path is quoted so that bash and PowerShell both read
  it as one argument (`'out/my site/...'`, or `"..."` when it holds a `'`), and a path that starts with
  `-` gets `./` in front. A path that no quoting fits in both shells gets the flags to use and no command:
  one with a `"` (Windows PowerShell 5.1 drops it from a program's argument), or a `'` together with `$`,
  `` ` ``, `\` or `!`.
- **The automatic check (#374).** Each tool card shows `Check (webmcp-forge-replay): <status>: <reason>` from the
  draft's `checks`, with the badge **Checked** (passed) or **Not checked**. A failed check is a check
  error, so the tool is a **Problem** and the draft is "Publish would refuse it". A draft with no `checks`
  gets the line "No automatic check ran on this draft. Run webmcp-forge-replay on it ..." under **Good to know**.
  When the manifest changed after `webmcp-forge-replay` (#485: `checks_manifest_sha256` is not the hash of the
  manifest now, or is missing), every tool card shows **Old check: run webmcp-forge-replay again.** with the
  badge **Old check**, in place of "Checked" or "Not checked", and the draft is "Publish would refuse it".
  See the explorer README, "The check of each tool (#374)".
- **The "Allow?" box (#105).** A tool with an `approval` block shows the sentence the visitor will read (with its
  `{{placeholders}}`, and the terms after "then:"). A tool that asks the visitor first but has no block says that its
  box has no plain sentence. The loader fills the values; see "The Allow? box in plain words" in
  `../loader-tests/README.md`.
- **Check these**, in a list on the **left**: for each draft its name and status, then two groups, the most
  serious first. **Must check** is what could be wrong: a check error, a login pass, low confidence, no
  evidence, an agent note, a tool the loader will ask about although the draft says not to, and what is about the whole draft (publish would refuse it, other origins, sites
  in `allow_in_frames_from`, consequential tools on a site that sends no frame policy, an `auth` block). **Good to know** is normal but worth a look: a tool that asks the visitor first, a tool
  that changes data without asking, what the drafter skipped, and notes about the whole draft. Click a
  tool and the cards on the **right** scroll to it; the list on the left does not move. The two sides
  scroll on their own, and the page itself never scrolls (on a screen narrower than 900 px they stack).
- **Tick boxes.** Every tool in the list has one, and a line says `3 of 30 checked`. A ticked tool is
  greyed in the list and its card gets a green edge. The ticks are saved in this browser only
  (`localStorage`), under the draft's hash, so a changed draft starts clean and nothing is shared. They are
  only for keeping your place: **publish never reads them**, and approving is still `publish --approve`.
  If the browser will not store them, they still work until the page is closed.
- A second tab on the left, **By page**: the tools per page. First each page that some tools are limited to
  (their `available_on`, for example `/contact`) with the tools that work there; a tool limited to two
  pages is listed under both. Then "Registered on every page": the tools without `available_on`, each with
  the pages the scan saw it on (`seen on /menu`, from the site-map's route). A click scrolls the cards on the
  right, like the other tab.
- On the right, one card per tool: name, type (`api_call`, ...), badges, description, why to look, the check errors
  that name it, the agent's notes that name it, what it does (`POST /api/orders` with its body, the form
  and its fields, the DOM steps, or the bridge method), the fields it returns when the tool has `output` (#4: a table
  "New name / Site field", so a person sees what the agent gets), its safety flags (`consequential`,
  `requires_end_user_approval`, every annotation, the pages it is registered on), an inputs table (type,
  required, rules such as `one of ...` or `at most 40 characters`, description), the evidence (confidence,
  the reason for the type, and each page, request, form and button id turned into what the site-map says,
  such as `r5 POST /api/message → 200`), and the raw JSON.
- The owner's main jobs (the draft's `job_coverage`): each job and the tool that does it, or `none: <reason>`.
  Shown only when the draft has the field.
- **Rescans asked** (#56, the draft's `rescan_requests`): one row per request (id, kind, target, why,
  evidence) and its result from the site map's `rescans` log, joined by id, kind and the
  draft's list (not by target: ids are unique in one list, and the explorer logs a redacted path, #375) (`list_sha256` = the draft's `rescan_site_map_sha256`, so an older round's `r1` never shows
  as this one's): `done: 1 new requests, options 0 -> 2`, `skipped: ...`, or `not run yet`, plus a "good to know" line with the command to run
  (`webmcp-forge-scan --rescan`, see the scanner README; kind `explore` runs with `webmcp-forge-explore --rescan`, #375, and the explorer writes its `rescans` entry with the same keys). Shown only when the draft has requests. They are
  advice: `publish` never refuses a draft for them, and the manifest never carries them.
- What the drafter skipped, and its notes that name no tool.
- A search box (name, description, type, method, path) and filters: All tools, Must check, Asks
  first, Changes data, Problems. A link to a card the filter hides clears the filter. The search box and filters stay at the top of the right side.

**Approval level.** The Safety list of each `api_call` and `bridge_call` card shows its approval level
from its own request (#214, `approval_level` in `webmcp_forge_schema/approval.py`), for example
`approval level: person (it is a DELETE request)`: `person` (the loader asks whatever the draft says),
`agent` (another write) or `none` (a read, also a POST the owner lists in `read_posts`, read from the
explorer's copy of the record in the site map; with no site map, such a POST is `agent` and
`--allow-no-site-map` refuses it without approval). Today `person` and `agent` both mean the draft should say
`consequential` and `requires_end_user_approval`. A form or DOM tool has none: it is judged on the page.

**When a tool is listed, and where.** Plain rules in `review.py` (`_judge`), no model:

| Badge | When | Order in the list |
|---|---|---|
| Problem | A check error names the tool (its name as a whole word, or `$.manifest.tools[i]` for a schema error) | 1 |
| Loader asks | The draft does not say `consequential` and `requires_end_user_approval`, but the loader asks the visitor anyway (#123): a `DELETE`, a non-GET call with a delete/cancel word in its path, query or body, or a bridge method with one, or a call with `auth: true` to another origin than the draft's `manifest.origins` (the login pass would leave the site, #230). Only the path is %-decoded, as the loader does. Hebrew pay/buy words and vowel marks count as in the loader, and so does "too much text to read" (a text over 10000 characters, over 2000 texts, or nested over 32 levels). The words are the shared ones in `webmcp_forge_schema/get_verbs.py`, and the rule is `loader_asks_why` in `webmcp_forge_schema/approval.py`. A form or a DOM click is judged only on the page, so it is not listed | 2 |
| Uses login | `request.auth` is `true`: it sends the visitor's login pass | 2 |
| No evidence | The draft has no `evidence` entry for it | 3 |
| Low confidence | Its evidence `confidence` is below 0.7 (`LOW_CONFIDENCE`); 0.7 itself is fine | 4 |
| Changes data | It does not ask first, and it is not `readOnlyHint: true` or it is an `api_call` that is not `GET`. A `GET` marked not read-only gets its own reason: "check which is right" | 5 |
| Asks first | `consequential` or `requires_end_user_approval` is `true`: check that it really needs approval and that the description says what will happen | 6 |
| Agent note | A review note names it (`create_booking: ...`, or the name anywhere as a whole word; `get_room` does not match `get_room_dates`) | 7 |
| Read only | None of the write rules above: shown, but not a decision on its own | |

A tool with several badges takes the place of its most serious one. A read-only tool with confidence 0.7
or more and no note is not listed. **Must check** is a tool with the badge Problem, Loader asks, Uses login, No evidence,
Low confidence or Agent note (`MUST_CHECK` in `review.py`; `ToolReview.must_check`); a tool with only Changes
data or Asks first is **Good to know**. About the whole draft: publish would refuse it, other origins in
`endpoint_allowlist` (a tool on a sister host, #329; `publish` and `export` refuse an origin there that is not another host of the site, `check.allowlist_errors`), sites in `allow_in_frames_from` (the partners that may show the site in a frame and
still get its tools; check that each is trusted) and an `auth` block are Must check; what the drafter skipped and notes that name no
tool are Good to know.

**Safety.** The words on the page come from a scanned site and from a model, so they are untrusted. Every
piece is HTML-escaped. Only `http` and `https` addresses become links. The page loads nothing from the
network (no fonts, no images, no scripts), and its Content-Security-Policy (`default-src 'none'`) lets only
its own style and its own script run, named by their sha256. So even a mistake in the escaping cannot run a
script. The page holds site data, so it is written into `out/`, which is git-ignored. **Never commit it.**

**A bad draft does not stop the page.** A file that is not JSON gets a "Cannot read" box. A draft that
breaks the schema is shown as well as it can be, with its errors: a value of the wrong type, an address
that cannot be parsed (`https://[broken`, shown as text), a 500-digit confidence, or a lone UTF-16
surrogate in a string (`\ud800`, written as `?`). A draft without a site-map is "Publish would refuse it",
and its evidence shows only ids. And if the review code itself fails on one draft (a bug), that draft gets
a "Cannot read" or "Cannot show" box with the error, it is never called ready (not on the page, not in the
terminal), and the other drafts are still shown. A site id or path the terminal cannot print is printed
with escapes (`→`), not as a crash.

**How the page is written.** Into a new, uniquely named file next to `--out`, which is then renamed onto
it. So a browser never sees half a page, and no other file is overwritten.

| Exit code | Meaning |
|---|---|
| 0 | The page was written (also when drafts would be refused: the page shows why). It prints one line per draft and the `file://` address to open |
| 2 | Bad input: a path that does not exist, no `scan-result.json` found, an `--out` folder that does not exist, or the page cannot be written (one line `error: ...`) |

**Login pass evidence.** When the draft has `auth_evidence`, a small read-only table "Why the login pass is believed" lists, per header, the requests the pass was read from, the requests that sent it and the confidence (names and request ids only, all escaped). No table when the draft has none.

The page is read only. Approval stays where it is: `publish --approve`, best with `--expect-sha256`.

### Hand edits since the drafter wrote it

The agent saves an untouched copy, `scan-result.original.json`, next to `scan-result.json`. If it is
there, each draft on the page gets a "Hand edits since the drafter wrote it" box listing: tools
**Added**, **Removed**, **Renamed**, **Description changed**, **Changed** (any other field: `action`, `input_schema`, ... with old and new value), the skipped list, and **Safety changed** (`consequential`,
`requires_end_user_approval`, `annotations` such as `readOnlyHint` and `untrustedContentHint`, with the
old and new value). A removed tool and an added tool with the same `action` count as one rename. Without
the copy the page says "No agent original found" and shows nothing else.

### How to edit a draft

1. Open `out/<site_id>/scan-result.json` in an editor. Leave `scan-result.original.json` alone.
2. Change only the `manifest.tools` entries: fix a `description`, rename a tool (`name`; also rename its
   key in `evidence` and the tool name in any `review_notes`), set `consequential` / `requires_end_user_approval` / `annotations`, or delete a
   tool you do not want (also delete its `evidence` key; if it was the only tool for something the site-map
   recorded, add a `skipped` entry saying why).
3. Run `uv run webmcp-forge-publish review` and read the "Hand edits" box and the checks. Fix what is red.
4. Run the `publish ... --approve --expect-sha256 ...` command the page shows (the hash changes with
   every edit, so build the page again after the last edit).

## Why it exists

- A draft is a working file for people. The loader reads one thing only: the `manifest` part (`tools.json` in
  an export, `manifests/<site_id>.json` for `serve`). Before this package someone copied it out by hand, and the first end-to-end run
  used a throwaway server that **re-read the draft on every request**, so editing the draft silently changed
  live tools. Now the manifest is a fixed file, written once, on purpose.
- The export folder is a normal folder: a site owner can keep it in the git of their own site, as a record of what
  was approved and a chance for a second person to look. (This repo's `manifests/` is git-ignored: it holds try-outs.)

## `webmcp-forge-publish publish`

```
webmcp-forge-publish publish <scan-result.json> [--site-map P] [--allow-no-site-map] [--manifest-dir DIR] [--preview] [--approve] [--expect-sha256 HEX]
```

| Option | Meaning |
|---|---|
| `--site-map` | The site-map the draft was made from. Default: `site-map.json` next to the draft (the drafter writes both into `out/<site_id>/`) |
| `--allow-no-site-map` | Publish without the drafter's validator re-run: only the schema, the approval rule (`approval_errors`), the allowlist and the pattern rule (check 6) are checked. A note says so |
| `--manifest-dir` | Where to write. Default: `manifests/` of this repo (found by walking up from where you run it; made when it is missing, and git ignores it). A folder you name must exist |
| `--approve` | A person read the summary and approves. Without it nothing is written |
| `--preview` | Write `"preview": true` into the manifest (#319): the loader then gives the tools only to a visitor who opens a page of the site with `?webmcp-forge=preview` (that tab keeps it) or has the cookie `webmcp_forge_preview=1`, so the owner and we can try them on the real site first. Right after the summary it prints `Preview: on. Only visitors who open a page of the site with ?webmcp-forge=preview (or have the cookie webmcp_forge_preview=1) get the tools; publish again without --preview to give them to everyone.` Publishing again without it writes the manifest without the field, so the tools go to everyone, and when the manifest in the folder was in preview it says so: `Preview: off. The manifest in the folder is in preview now; this one gives the tools to every visitor of the site (add --preview to keep it in preview).` The flag decides: a `preview` the draft itself has is never written, and when it differs from the flag a note says so (`Note: the draft's own "preview": true is not used: --preview decides (it is off).`). `export --preview` works the same way. |
| `--expect-sha256` | The first 8 or more characters of the draft's sha256, which the summary prints (`Draft sha256: ...`). The draft is refused if its hash does not start with that, so an approval names one exact file: use it when the draft could change between reading the summary and publishing |

**The checks** (all must pass, or the draft is refused and nothing is written):

1. The file is a JSON object and valid against the scan-result schema.
2. The manifest's `site_id` is safe (1 to 63 lower-case letters, digits and dashes; it becomes a file name and a URL) and is the same as the scan's.
3. The draft has no `validation_errors` left over from the agent.
4. The manifest has at least one tool.
4b. No tool's automatic check failed (#374, `check.check_failed_errors`): `webmcp-forge-replay` writes `checks`
   into the draft, and a tool with `"status": "failed"` is refused with `get_room: its check failed
   (<reason>); fix or remove the tool, then run webmcp-forge-replay again`. A check that is `passed` or `not
   checked`, an entry for a tool that is not in the draft, and a draft with no `checks` are not refused.
4c. The checks are not old (#485, `check.checks_are_old`): a draft with `checks` must have
   `checks_manifest_sha256`, the hash of the manifest `webmcp-forge-replay` checked, and it must be the hash of
   the manifest now. A hand edit after the replay (a path, a description, a new name for a failed tool)
   is refused with `the checks are old: the manifest changed after webmcp-forge-replay checked it (or the draft
   does not say which manifest it checked); run webmcp-forge-replay again`.
5. The site-map is valid and the drafter's validator (`webmcp_forge_drafter.validate`) finds no error. This is what catches a hand edit that invents a path nobody observed. Without a site-map the draft is refused, unless you pass `--allow-no-site-map`; then only the approval rule (`approval_errors`) runs in its place, so a write that does not ask is still refused. If the validator itself crashes on the draft, the draft is refused too (it cannot be called checked).
6. No input pattern is one the loader will not run (#229, `check.pattern_errors`; the rule is `risky_pattern` in `webmcp_forge_schema/patterns.py`, the same as the loader's): a shape that can freeze the visitor's page, groups nested more than 50 deep, or syntax the check cannot read. Example: a tool whose `input_schema` has `"code": {"pattern": "^(a+)+$"}` is refused with `book: input code has a pattern the loader will not run (it repeats a part whose count can vary, like (a+)+, so it can freeze the page): '^(a+)+$'; rewrite it or remove it`. The other reasons read `it repeats a choice, like (a|ab)+, so it can freeze the page`, `it nests groups more than 50 deep, too deep to check` and `it uses syntax this check cannot read, so its shape cannot be checked`. Rewrite a repeated choice as a class (`[ab]+` for `(a|b)+`), or drop the pattern. This runs with or without a site-map.
7. No `extract` step reads an attribute whose name says it may hold a secret (#735). Example:
   `"attributes": ["data-id", "data-csrf-token"]` is refused with `list_models: step 1 reads the attribute
   data-csrf-token, whose name says it may hold a secret; read another attribute or remove it`. The rule is
   `secret_attribute_errors` in `webmcp_forge_schema/extract_attributes.py`: the drafter's validator runs it (check 5,
   so only with a site-map), and `check_manifest` runs it too. The loader refuses the same names in any case.

**The summary** (what a person reads before `--approve`): the site and its origins, other origins the tools may call, a line `Sites that may show this site in a frame and still get its tools: ...` when the manifest has `allow_in_frames_from` (the review page adds a warning for a listed `http:` site that is not localhost) (#126; the loader registers no tools in a frame of any site that is not the site itself or listed there), a line for an `auth` block, every tool with its safety flag, the agent's notes and what it skipped. The review page shows the same list entry under "Must check". The review page also warns, under "Must check", when the draft has a consequential tool and pages of the site map send no frame policy (#224): "This draft has consequential tools and the site sends no frame policy on 3 of 12 pages the scanner checked (for example /, /cart): any site could show them in a frame. Ask the owner to send Content-Security-Policy: frame-ancestors 'self' ...". It reads each page's `frame_policy` (the scanner records it, see `scanner/README.md`, "Frame headers"); a page with neither `X-Frame-Options` nor `frame-ancestors` counts, a page without `frame_policy` (an older site map, an explorer page seen only through a same-document change) is not counted; explorer pages count like scanner pages since #278, a page whose `status` is 4xx or 5xx (an error page such as a 429 "Too many requests", which often lacks the headers the real pages send; #276) is left out and the warning says how many (`... on 1 of 49 pages the scanner checked (1 error page (4xx or 5xx) left out) ...`), and a draft without a site map gets no warning. `webmcp-forge-publish publish` does not refuse such a draft: the header is the owner's setting, and the loader still keeps tools out of another site's frame.

**What is written:** `<manifest-dir>/<site_id>.json`, the manifest alone (no evidence, notes or scan block),
indented, with one trailing newline. It is written to a temporary file and then renamed, so a half-written
file is never served; the file is readable by others (mode 0644). Publishing again replaces the file and says what changed (`added`, `removed`,
`changed`, or `unchanged`). The published line repeats the draft's sha256, so the record says which draft was approved.

| Exit code | Meaning |
|---|---|
| 0 | Published (or already the same) |
| 2 | Bad input: an unreadable or invalid file, a missing `--site-map` file, a manifest folder that does not exist or cannot be written, a bad `--expect-sha256`, no repo folder found (one line `error: ...`) |
| 3 | The draft was refused by a check, or does not match `--expect-sha256`. The reasons are printed |
| 4 | Nothing was written because `--approve` was not given |

`publish` only writes the manifest, for `serve` and the test tools. The folder for a site is `export` (next
section); `publish` ends by printing that command.

## `webmcp-forge-publish export`: the folder for the site

```bash
uv run webmcp-forge-publish export out/golden-fork/scan-result.json --approve --expect-sha256 3f2a9c1b7d0e
```

It runs the checks of `publish` (below), prints the same summary, and with `--approve` writes
`out/<site_id>/export/` (or `--out DIR`):

```
export/
  webmcp-forge/                         upload this folder to the root of the site
    webmcp-forge.js                     the small first file: loads the runtime only in a browser with WebMCP
    webmcp-forge-loader.v<version>.js   the full runtime (a new version gets a new name, so no cache mixes them)
    tools.json                          the approved tools (the same text `publish` writes)
  tools.md                              each tool for a person: what it does, its pages, its risk
  DEPLOY.md                             the one tag, the steps for a developer, WordPress, Wix and Shopify, CSP, preview, turn off
```

The tag that `DEPLOY.md` gives:

```html
<script src="/webmcp-forge/webmcp-forge.js" data-site-id="golden-fork" data-tools="tools.json" defer></script>
```

- `data-tools` is read against the script's own address, so `tools.json` is the file next to it. The small first file
  passes it on to the full runtime. A value that is not an address registers nothing and writes one console error.
- The small first file has the runtime's file name and its `sha384` hash written in (`LOADER_FILE`,
  `LOADER_INTEGRITY`), so the browser runs only that exact runtime.
- The whole folder is written in a new place first and then put where `out` is, so an older export there is replaced
  whole: no tool of an older `tools.json` stays. Two renames do it: the older folder goes to a backup with a unique
  name, the new one takes its place. If the second rename fails, the backup goes back. If a run stops between the two,
  the next export puts the newest backup back first.
- It refuses a runtime that is not the build of `loader/src/` (run `build-loader`), a checkout without `loader/src/`,
  and a runtime with CRLF line ends (its hash would not match the file a site serves).
- In `tools.md` every word from the site or the model is escaped, so Markdown and HTML in a name or a description
  show as text, not as a link, emphasis or a tag. (A bare address such as `https://...` in a description can still
  show as a link in a Markdown viewer that makes links of bare addresses.)
- `tools.md` says a tool "asks the visitor first" when the manifest marks it, or when the runtime asks by its own rule
  (`loader_asks_why` from `webmcp_forge_schema/approval.py`, the same as the review page; for example a call that
  sends the login to another host). A form or DOM tool can also ask on the page, by what it finds there.
- `DEPLOY.md` has the cache headers (`no-cache` for `tools.json` and the small file, `immutable` for the versioned
  runtime; the runtime reads `tools.json` with `cache: "no-cache"` anyway), the `connect-src` hosts from the
  manifest's `endpoint_allowlist`, and the full runtime's tag with its `integrity` hash for Shopify (each uploaded
  file gets its own address there) and for a site that requires Trusted Types.
- `--preview` writes `"preview": true`: only visitors with `?webmcp-forge=preview` or the cookie
  `webmcp_forge_preview=1` get the tools. Export again without it for everyone.

To turn the tools off on the site: remove the tag, or set `"tools": []` in `webmcp-forge/tools.json`. It takes effect
at the next page load.

Exit codes: 0 written, 2 bad input, 3 refused by a check, 4 not approved (nothing written).

## `webmcp-forge-publish build-loader`: the loader file from its source (#719)

A short story. You add a risk word to the loader. You change `loader/src/03-risk.js`, where every rule has its
comment, and run the build. It writes `loader/webmcp-forge-loader.js`, the file that the tests, `serve`, drift, replay and
`export` use. That file has no comment-only lines: on 2026-12-01 it was 39,088 bytes gzipped, where
the same code with its comments was 67,789.

```bash
uv run webmcp-forge-publish build-loader            # wrote loader/webmcp-forge-loader.js from loader/src (18 parts, 141,311 bytes, 39,088 bytes gzipped)
uv run webmcp-forge-publish build-loader --check    # loader/webmcp-forge-loader.js is up to date (...); exit 1 when it is not, and nothing is written
```

What it does:

- It reads every `*.js` file in the source folder (`--src DIR`, default `loader/src/` of this repo) and joins them in
  name order: 18 parts since #721, `00-start.js` to `17-main.js` (the table is in "Change the loader: the source and
  the build" in `../loader-tests/README.md`). The files share one scope, so they are not modules.
- It removes each line that is only a comment (`//` after spaces), and keeps everything else as it is: a comment after
  code, blank lines, the indentation, the names. It does not minify, so a site owner can still read the file.
- It adds one first line: `// Built from loader/src/ by webmcp-forge-publish build-loader. Do not change this file: ...`.
- It writes the result with LF line ends to `--out FILE` (default `loader/webmcp-forge-loader.js`). When the file is already
  that build, it writes nothing and says "up to date".
- To know which lines are only a comment, it reads each file once the way JavaScript does (`_Reader` in
  `loader_build.py`): strings, template strings with their `${...}` parts, regular expressions and comments. A line
  that starts with `//` inside a template string or a block comment is text, not a comment. The reader is not a full
  JavaScript reader, so it refuses what it cannot be sure of. Where a `/` can be division or the start of a regular
  expression, it reads division unless a value cannot come before it (after `(`, `=`, `,`, `return`, ...): a wrong
  "division" makes it refuse, and a wrong "regular expression" could hide a backtick.
- It refuses (exit 2) a source it cannot strip safely, and names the file and the line: a template string, a block
  comment, a string (a backslash at the line end) or a regular expression that is still open at a line end, the
  characters U+2028 and U+2029 (JavaScript reads them as line breaks; write ` `), Windows line ends (CRLF) or a
  CR, a file that starts with a `#!` line (it would no longer be the first line), a file that does not end with a
  line end, no `*.js` file, no folder.
- `--check` writes nothing: exit 0 when the built file is the build of the source, exit 1 when it is not (or is
  missing), with the line `error: ... is not the build of ...: run uv run webmcp-forge-publish build-loader`.

Three places refuse a built file that is not the build of the source: the fast test
`tests/test_loader_build.py::test_the_repos_loader_is_the_build_of_its_source`, the loader's browser tests (they stop
at the start), and `export` (exit 2, before anything is written). Commit the source and the built file together.

Exit codes: 0 written or up to date, 1 `--check` found a built file that is not the build of the source, 2 bad input.

## `webmcp-forge-publish serve`

```
webmcp-forge-publish serve [--manifest-dir DIR] [--loader FILE] [--host 127.0.0.1] [--port 8300]
```

A tiny server (Python standard library) with the routes the loader needs (the runtime reads `manifests/<site_id>.json` one folder up from its own address when its tag has no `data-tools`):

| Path | What |
|---|---|
| `/loader/webmcp-forge-loader.js` | The loader file (default: `loader/webmcp-forge-loader.js`) |
| `/loader/webmcp-forge.js` | The small first file next to it (#570), for a local try-out: it loads `/loader/webmcp-forge-loader.js` from the same folder |
| `/manifests/<site_id>.json` | A published manifest, read from disk at every request |
| `/` | A text page listing each manifest, the origin its page must have, and the script tag to paste |

Every answer, **errors included**, has `Access-Control-Allow-Origin: *`, `Cache-Control: no-store` and
`X-Content-Type-Options: nosniff`. A page and the loader are on different origins, and without CORS on a 404
the browser shows a CORS error that hides the real status. Only `GET`, `HEAD` and `OPTIONS` are answered
(others get 405). Paths are matched exactly as written, so `/manifests/../x`, `%2e%2e` and the like are 404.

The loader checks that the page's origin is in the manifest's `origins`, so put the script tag on a page of
that origin.

## What is in `src/webmcp_forge_publish/`

| File | Job |
|---|---|
| `cli.py` | The `webmcp-forge-publish` command, its options and exit codes |
| `review.py` | `find_drafts` (which files to show), `hand_edits` (draft against the agent original), `load_draft` (reads a draft and its site-map, runs `check_draft`, gives each tool its errors, notes, badges and reasons) |
| `dashboard.py` | `render_page`: the review page as one HTML string (escaping, the CSP hashes, the style and the small script for search and filters); `shell_arg` quotes the path in the publish command |
| `check.py` | `check_draft` (the checks above), `approval_errors` (a tool whose request is not a read must ask first, #234), `pattern_errors` (an input pattern the loader will not run, #229), `check_manifest` (the part of them that needs the manifest alone, also `approval_text_errors` from `webmcp_forge_schema`, #105, and `secret_attribute_errors`, #735) and `summarize` (what a person reads) |
| `publish.py` | `write_manifest` (atomic write), `describe_change`, `tool_changes` (`added: ...; removed: ...; changed: ...`), `manifest_text` |
| `serve.py` | `make_server`: a local server for the loader and the manifests |
| `export.py` | `write_export` (the folder, written in a new place and then swapped in), `fill_stub` (the small first file with the runtime's name and hash), `integrity`, `runtime_version`, `tools_md`, `deploy_md` |
| `loader_build.py` | `build-loader` (#719): `source_parts` (the `*.js` files of `loader/src/` in name order), `_Reader` (one pass over a file the way JavaScript reads it: which lines are only a comment, and a refusal for what it cannot be sure of), `build_text` and `build` (the parts joined with those lines removed), `HEADER` (the built file's first line), `gzipped_size` |
| `paths.py` | Finds the repo (the folder with `loader/webmcp-forge-loader.js` or `loader/src/`): `default_loader`, `default_loader_src`, `default_manifest_dir` |

## Tests

```bash
uv run pytest publish -q                 # all of them, about 25 seconds
uv run pytest publish -m "not browser" -q
```

The test servers stop at once (`poll_interval=0.01`, see [../README.md](../README.md), "A test server stops at once").

- `tests/test_review.py`: finding drafts, every badge rule and its edge (0.7 is not low, `get_room` is not
  `get_room_dates`), errors and notes going to the right tool, the order of the decision list, a draft that
  is not JSON, a broken manifest, no site-map, wrong types, unparsable addresses, huge numbers, a bug on one
  draft not stopping the others, escaping of hostile text, links only for `http(s)`, the CSP hashes, the
  publish command and its quoting, the write that leaves no temporary file, and the command's exit codes and
  default paths.
- `tests/test_review.py` also checks the By page lists (pages from `available_on`, the every-page group, an unreadable draft).
- `tests/test_check.py`: the draft and manifest checks; #735: an extract that reads `data-csrf-token` is refused by `check_manifest`; #229: a pattern like `^(a+)+$` is refused by `check_manifest` and `check_draft` (with and without a site-map), a safe e-mail pattern passes.
- `tests/test_tool_checks_publish.py` (#374): a failed check is refused by `check_draft` and by `publish` (exit 3,
  nothing written), a check for a tool that is not in the draft is not, and the review page shows each check (badges, the
  card line, the "No automatic check ran" line). #485: checks of another manifest (a hand edit, or no hash) are old and
  refused, a renamed failed tool is refused, and the review page shows "Old check" on each tool.
- `tests/test_browser_review.py` (marked `browser`): the page opened from disk in Chromium: a click on the left list scrolls only the right side, the By page tab, the tick boxes (counted, marked on the card, kept after a reload), the script runs
  under its CSP with no console error, the filters and the search, the "no tool matches" line, and a link to
  a hidden card.
- `tests/test_review.py` also checks the Rescans asked list (#56): each request with its `rescans` result or `not run yet`, the draft stays ready, and no list without requests.
- `tests/test_review.py` also checks that the badge uses `webmcp_forge_schema.approval.loader_asks_why`, so they cannot drift from the loader (#206). The shared cases (`loader-tests/fixtures/risk-cases.json`) run in `schema/tests/test_approval.py` and in the loader's own browser test.
- `tests/test_review.py` also checks the "Allow?" box line of each card (#105): the sentence escaped, a tool that asks without one, none on a read. `tests/test_check.py` checks that `check_manifest` refuses a placeholder that is not an input.
- `tests/test_check.py`: every refusal, the summary, the approval rule (with and without a site-map), and `check_manifest` (the checked-in manifests pass it; `allow_no_tools` drops the "at least one tool" check and nothing else).
- `tests/test_loader_build.py` (#719): the comment-only lines go and code stays, the name order, the header, every
  source the build refuses (with the file and the line), the cases found in the Codex review (a backtick in a string
  before a template string, a `${` part over lines, an overlapping `/*/`, U+2028 and U+2029; in round 2 a private name
  `#return`, a `[` inside a class, a `#!` line), a `/` after a value read as division (fifteen kinds of value, numbers
  like `1.` and names after `.`, `?.` and `#` too), ten valid sources that build and print the same in `node` before and after the
  build (skipped without `node`), the command (writes, says "up to date", `--check` exit 0 and 1 and writes nothing, bad input exit 2), and
  that the repo's `loader/webmcp-forge-loader.js` is the build of `loader/src/`.
- `tests/test_export.py`: the layout, `tools.json` the same text as `publish` writes, the hash in the small file is the runtime's, a second export removes what the first wrote, `tools.md` escapes Markdown and HTML, `DEPLOY.md` has the tag and every section, no `--approve` writes nothing.
- `tests/test_publish.py`: no write without `--approve`, the manifest alone is written, replace and unchanged, unsafe ids never write outside the folder, the default folder, a missing or unwritable folder, the file mode, a crashing validator, the draft hash and `--expect-sha256`. Open rescan requests (#56) do not stop `publish` and never reach the manifest.
- `tests/test_serve.py`: headers on 200, 404, 405 and preflight, path tricks, the file is read at every request.
- `tests/test_browser_publish.py` (marked `browser`): publish a draft, serve it, and the real loader in Chromium reads it from another origin and registers the tool. A missing manifest shows as `manifest HTTP 404`, not as a CORS error. A tag with the runtime's `integrity` hash runs it, and with another file's hash the browser does not run it at all (#40). The whole chain: `export` writes the folder, a server for the site serves it with a page that has the tag from `DEPLOY.md`, the small file loads the versioned runtime with its hash, the runtime reads `tools.json` through `data-tools`, and a tool call works.
- Other parts call this one: `loader-tests/tests/draft_run.py` runs `main(["publish", ..., "--approve"])` and `make_server` on a real draft, and then calls the draft's tools through the real loader (see "A generated draft through the loader" in `../loader-tests/README.md`). Keep the `publish` arguments and the `/loader/...` and `/manifests/<site_id>.json` paths stable, or change that file too.

## Changing it

- A new check goes in `check.py` with a test in `tests/test_check.py` first. The review page shows it with
  no extra work (it calls `check_draft`). If the check needs only the manifest, put it in `check_manifest`
  too.
- A new review badge: a test in `tests/test_review.py` first, then the rule in `review.py` (`_judge`), its
  label and colour in `BADGES` and its place in `SEVERITY` (`dashboard.py`), and a row in the badge table
  above. A new filter button is one entry in `FILTERS`.
- The page's style and script are the `STYLE` and `SCRIPT` strings in `dashboard.py`. The CSP hashes are
  worked out from them, so edit them freely, but never add a `style="..."` attribute, an inline event
  handler or anything loaded from the network: the CSP blocks them (a test checks the page has no `style=`,
  `src=` or `<link>`).
- The id rule (`SITE_ID_RE`) is the same as the scanner's and the agent's; change all three together (moving it into `webmcp-forge-schema`, next to `csrf.py`, would stop the copies drifting; that touches the scanner and the agent, so it is a separate change).
- If the draft format gains a review marker (a `reviewed` status needs a schema change, which is a change of `packages/schema`), `--approve` is the place to read it.

## Not built (planned)

- A plugin for WordPress, Wix or Shopify that adds the tag and the files. Today `DEPLOY.md` gives the steps by hand.
- Checking that the site answers with the files after the owner puts them there (open the page and look for the
  `[webmcp-forge]` console lines).
- Recording who approved and when (git history does this for now).
- Recording decisions on the review page (it is read only on purpose: one place approves, `export --approve`).
- Writing the review page at the end of every agent run. The agent cannot call it: the publisher already
  imports the agent, so the agent importing the publisher would be a loop. Run `webmcp-forge-publish review` after
  the agent.
