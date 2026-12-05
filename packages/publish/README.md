# webmcp-forge-publish

The step between a **reviewed draft** and a **live manifest**. The drafter writes `scan-result.json`, a draft
that a person has to read. This package shows the draft as one web page for that person, checks the draft
again, and when the person approves it, puts just the manifest part where the loader finds it:
`manifests/<site_id>.json`. `serve` serves that folder next to the loader, the way the CDN
does, so you can try it on a page. `upload` puts the file on the CDN's S3 bucket, which makes it live for
real visitors, and the bucket keeps the last 10 versions of it. When a live tool misbehaves, `off` turns
tools off at once (all of them, or one) and `rollback` puts an earlier version back. `build-loader` builds the loader
file from its source in `loader/src/` (comment-only lines removed), and `upload-loader` puts the
loader itself on the CDN as versioned files that never change (the full loader, and the small first file that loads
it only in a browser with WebMCP), and prints the script tags with their `integrity` hashes.

A short story. The agent finished `out/restful-booker-local/scan-result.json`. You want to read it, so:

```bash
cd packages
uv run webmcp-forge-publish review                                                       # writes out/review.html: open it in a browser
uv run webmcp-forge-publish publish out/restful-booker-local/scan-result.json            # shows what you are approving
uv run webmcp-forge-publish publish out/restful-booker-local/scan-result.json --approve  # writes the manifest
uv run webmcp-forge-publish serve                                                        # serves it at http://127.0.0.1:8300/
uv run webmcp-forge-publish upload restful-booker-local --dry-run                        # checks it again, says what would go live, calls no AWS
uv run webmcp-forge-publish upload restful-booker-local                                  # puts it on the CDN: live now
uv run webmcp-forge-publish off restful-booker-local --tool create_booking               # a tool misbehaves: take just it off the live manifest
uv run webmcp-forge-publish rollback restful-booker-local                                # put the version before the live one back (also undoes an `off`)
uv run webmcp-forge-publish build-loader                                                 # after a change in loader/src/: writes loader/webmcp-forge-loader.js
uv run webmcp-forge-publish upload-loader --dry-run                                      # the loader's versioned name, its hash and the script tag
```



The first command builds one page with every draft under `out/`: each tool as a card, and on the left a "Check these"
list of the tools a person must look at. For a draft that would pass, the page also shows the
exact `publish ... --approve --expect-sha256 ...` line to copy. The second prints the site, every tool (the ones that
ask the person first are marked `CONSEQUENTIAL`), the agent's review notes and what it skipped, and writes
**nothing**. The third writes the manifest. The fourth serves the loader and the manifests; its home page
(`http://127.0.0.1:8300/`) shows the script tag to put on the site's page. The fifth and sixth are the last
step: see `webmcp-forge-publish upload` below for the bucket and the address they need. The last two are the undo
tools for a manifest that is already live; see `webmcp-forge-publish rollback` and `webmcp-forge-publish off`.

## `webmcp-forge-publish review`: the review page

```
webmcp-forge-publish review [PATH ...] [--record P] [--out FILE]
```

Without the page, a reviewer opens a 36 KB `scan-result.json` and has to work out which of 17 tools place
an order, which ones the agent was unsure about, and whether publish will even accept the file. The page
answers those questions. It is one HTML file. Open it from disk (double-click it): no server, nothing to
install.

| Option | Meaning |
|---|---|
| `PATH` | A draft file, or a folder that is searched (with its subfolders) for `scan-result.json`. Several are allowed; a draft named twice is shown once. Default: `out/` |
| `--record` | The site record. The publish command on the page then includes `--record <P>` (needed unless every origin is localhost). |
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
  and its fields, the DOM steps, or the bridge method), its safety flags (`consequential`,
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
`agent` (another write) or `none` (a read). Today `person` and `agent` both mean the draft should say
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
`endpoint_allowlist` (a tool on a sister host, #329; `publish` and `upload` refuse an origin there that is not another host of the site, `check.allowlist_errors`), sites in `allow_in_frames_from` (the partners that may show the site in a frame and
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

- A draft is a working file for people. The loader reads one thing only: the `manifest` part, at
  `manifests/<site_id>.json`. Before this package someone copied it out by hand, and the first end-to-end run
  used a throwaway server that **re-read the draft on every request**, so editing the draft silently changed
  live tools. Now the manifest is a fixed file, written once, on purpose.
- The folder `manifests/` is in git. A published manifest is a normal file in a pull request:
  a record of what was approved and a chance for a second person to look.

## `webmcp-forge-publish owner-page` and `sign-off`: the site owner approves

With the approval page, send the owner the site owner guide (#316; phase 2 writes it for each site as `DEPLOY.md`): what to paste, the
headers a strict site needs, preview, and how to turn it off. Fill in the site id, the CDN address, the site's addresses in
`origins` and the contact. Its step 7 promises that we can turn every tool or one tool off: send it to a pilot owner only after
`off` and `rollback` have been run once against the real CDN (#317), since they are code only so far.

The review page is for us. The owner gets a short plain page: "these N things an AI can do on your site
(each with a one-line example, the first sentence of the tool's description); these M ask the visitor
first; here is what our scans never touch" (the record's `never_touch` paths; this is about scanning; `publish --record` separately refuses an `api_call` tool aimed at them) and, separately, what the drafter left out or only partly covered (its `skipped` list).
Static HTML, no server, no script; every value from the draft is escaped.

```bash
uv run webmcp-forge-publish owner-page out/shop/scan-result.json --record site-record.json   # writes out/shop/owner.html
uv run webmcp-forge-publish sign-off out/shop/scan-result.json --record site-record.json --name "Dana Levi" --expect-sha256 <hash from the page>
uv run webmcp-forge-publish publish out/shop/scan-result.json --record site-record.json --approve
```

`owner-page [--record P] [--out FILE]` (default out: `owner.html` next to the draft). `sign-off --record P --name NAME --expect-sha256 HEX`
(the hash the page shows, 8 or more characters; a different draft is refused with exit 2) writes `signed_off_by`, `signed_off_date` (today) and `signed_off_sha256` (the draft's hash) into the site
record (see `schema/README.md`). The sign-off is for that exact draft: if the draft changes, sign again.

`publish --approve` refuses (exit 3) when any manifest origin is not localhost and there is no `--record`,
the record is for another site or invalid, it has no sign-off, or the sign-off hash is not this draft's.
A manifest whose origins are all localhost/127.0.0.1 needs no record (demo flows are unchanged). Without
`--approve` nothing is checked or written, as before.
With `--record`, `--approve` also checks the draft against the record as it is now (`check_record` in `owner.py`): every `main_jobs` entry of the record needs an entry in the draft's `job_coverage` (a tool of the manifest, or a skip), and no tool's `request.path` may be at or below a `never_touch` path (read with `schema/webmcp_forge_schema/paths.py`, so case, `%`-encoding and `..` do not hide it; the rule is `webmcp_forge_schema.permission.may_reach_never_touch`, which the drafter also uses, #352). Either one is exit 3 with the reasons; run the drafter again after the record changes. Exit codes of both new commands: 0 done, 2 bad input.


The owner page ends with "Trying it first" (#319): the tools can go live in preview, for people who open the site with `?webmcp-forge=preview`, before everyone gets them (`publish --preview`). The review page says the same next to the publish command.
## `webmcp-forge-publish publish`

```
webmcp-forge-publish publish <scan-result.json> [--site-map P] [--allow-no-site-map] [--manifest-dir DIR] [--record P] [--approve] [--expect-sha256 HEX]
```

| Option | Meaning |
|---|---|
| `--site-map` | The site-map the draft was made from. Default: `site-map.json` next to the draft (the drafter writes both into `out/<site_id>/`) |
| `--allow-no-site-map` | Publish without the drafter's validator re-run: only the schema, the approval rule (below, `upload` check 4), the allowlist and the pattern rule (check 6) are checked. A note says so |
| `--manifest-dir` | Where to write. Default: `manifests/` of this repo (found by walking up from where you run it) |
| `--record` | The site record with the owner's sign-off. Needed unless every origin is localhost (see above) |
| `--approve` | A person read the summary and approves. Without it nothing is written |
| `--preview` | Write `"preview": true` into the manifest (#319): the loader then gives the tools only to a visitor who opens a page of the site with `?webmcp-forge=preview` (that tab keeps it) or has the cookie `webmcp_forge_preview=1`, so the owner and we can try them on the real site first. Right after the summary it prints `Preview: on. Only visitors who open a page of the site with ?webmcp-forge=preview (or have the cookie webmcp_forge_preview=1) get the tools; publish again without --preview to give them to everyone.` Publishing again without it writes the manifest without the field, so the tools go to everyone, and when the manifest in the folder was in preview it says so: `Preview: off. The manifest in the folder is in preview now; this one gives the tools to every visitor of the site (add --preview to keep it in preview).` The flag decides: a `preview` the draft itself has is never written, and when it differs from the flag a note says so (`Note: the draft's own "preview": true is not used: --preview decides (it is off).`). `upload` says every time what goes live: `Preview: on. This file is in preview: ...` or `Preview: off. Every visitor of the site gets the tools of this file.` (it does not read the live file, so this is how a site leaving preview shows there). `rollback` says when the version it puts back changes it: `Preview: off. The live manifest is in preview; the one going live gives the tools to every visitor of the site.` (or `Preview: on. ...`). `off` keeps the field as the file has it |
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
5. The site-map is valid and the drafter's validator (`webmcp_forge_drafter.validate`) finds no error. This is what catches a hand edit that invents a path nobody observed. Without a site-map the draft is refused, unless you pass `--allow-no-site-map`; then only the approval rule (`approval_errors`, see `upload` check 4) runs in its place, so a write that does not ask is still refused. If the validator itself crashes on the draft, the draft is refused too (it cannot be called checked).
6. No input pattern is one the loader will not run (#229, `check.pattern_errors`; the rule is `risky_pattern` in `webmcp_forge_schema/patterns.py`, the same as the loader's): a shape that can freeze the visitor's page, groups nested more than 50 deep, or syntax the check cannot read. Example: a tool whose `input_schema` has `"code": {"pattern": "^(a+)+$"}` is refused with `book: input code has a pattern the loader will not run (it repeats a part whose count can vary, like (a+)+, so it can freeze the page): '^(a+)+$'; rewrite it or remove it`. The other reasons read `it repeats a choice, like (a|ab)+, so it can freeze the page`, `it nests groups more than 50 deep, too deep to check` and `it uses syntax this check cannot read, so its shape cannot be checked`. Rewrite a repeated choice as a class (`[ab]+` for `(a|b)+`), or drop the pattern. This runs with or without a site-map.

**The summary** (what a person reads before `--approve`): the site and its origins, other origins the tools may call, a line `Sites that may show this site in a frame and still get its tools: ...` when the manifest has `allow_in_frames_from` (the review page adds a warning for a listed `http:` site that is not localhost) (#126; the loader registers no tools in a frame of any site that is not the site itself or listed there), a line for an `auth` block, every tool with its safety flag, the agent's notes and what it skipped. The review page shows the same list entry under "Must check". The review page also warns, under "Must check", when the draft has a consequential tool and pages of the site map send no frame policy (#224): "This draft has consequential tools and the site sends no frame policy on 3 of 12 pages the scanner checked (for example /, /cart): any site could show them in a frame. Ask the owner to send Content-Security-Policy: frame-ancestors 'self' ...". It reads each page's `frame_policy` (the scanner records it, see `scanner/README.md`, "Frame headers"); a page with neither `X-Frame-Options` nor `frame-ancestors` counts, a page without `frame_policy` (an older site map, an explorer page seen only through a same-document change) is not counted; explorer pages count like scanner pages since #278, a page whose `status` is 4xx or 5xx (an error page such as a 429 "Too many requests", which often lacks the headers the real pages send; #276) is left out and the warning says how many (`... on 1 of 49 pages the scanner checked (1 error page (4xx or 5xx) left out) ...`), and a draft without a site map gets no warning. `webmcp-forge-publish publish` does not refuse such a draft: the header is the owner's setting, and the loader still keeps tools out of another site's frame.

**What is written:** `<manifest-dir>/<site_id>.json`, the manifest alone (no evidence, notes or scan block),
indented, with one trailing newline. It is written to a temporary file and then renamed, so a half-written
file is never served; the file is readable by others (mode 0644). Publishing again replaces the file and says what changed (`added`, `removed`,
`changed`, or `unchanged`). The published line repeats the draft's sha256, so the record says which draft was approved.

| Exit code | Meaning |
|---|---|
| 0 | Published (or already the same) |
| 2 | Bad input: an unreadable or invalid file, a missing `--site-map` file, a manifest folder that does not exist or cannot be written, a bad `--expect-sha256`, no repo folder found (one line `error: ...`) |
| 3 | The draft was refused by a check, the owner's sign-off is missing or not for this draft, or does not match `--expect-sha256`. The reasons are printed |
| 4 | Nothing was written because `--approve` was not given |

`publish` only writes the file in the repo. Putting it on the CDN is a separate step, `webmcp-forge-publish upload`
(next section); `publish` ends by printing that command.

## `webmcp-forge-publish upload`

```
webmcp-forge-publish upload <site_id> [--bucket B] [--cdn-url URL] [--profile P] [--region R] [--manifest-dir DIR] [--dry-run]
```

A short story. You published `restful-booker-local` and committed the file. Real visitors still get the old
manifest, because the loader reads it from the CDN, not from git. Sign in to AWS, say where the CDN is, and upload:

```bash
export WEBMCP_FORGE_CDN_BUCKET=my-forge-cdn-111122223333     # terraform output -raw bucket
export WEBMCP_FORGE_CDN_URL=d111111abcdef8.cloudfront.net       # terraform output -raw cdn_domain
aws login --profile personal
uv run webmcp-forge-publish upload restful-booker-local --profile personal
```

(In PowerShell set the variables with `$env:WEBMCP_FORGE_CDN_BUCKET = "..."`.) The command checks the file, prints the
tools that go live, puts the file in the bucket and prints the address the loader will read:

```
Uploaded s3://my-forge-cdn-111122223333/manifests/restful-booker-local.json
  version id: 3Lg.vnWz...   (the replaced file stays in the bucket as an older version; Terraform keeps the last 10 by default)
Live at https://d111111abcdef8.cloudfront.net/manifests/restful-booker-local.json
```

Run it with `--dry-run` first if you are unsure: it does the checks and prints what it would do, and makes **no
AWS call at all** (it does not even build an S3 client), so it needs no sign-in.

| Option | Meaning |
|---|---|
| `site_id` | The site to upload. It must be a safe id (the same rule as `publish`); the file is `<manifest-dir>/<site_id>.json` |
| `--bucket` | The CDN bucket. Default: the `WEBMCP_FORGE_CDN_BUCKET` variable. No default in the code, on purpose: nothing is uploaded unless you say where. Give the name only (not `s3://...`) |
| `--cdn-url` | The CDN's address, used to print the live URL. Default: the `WEBMCP_FORGE_CDN_URL` variable. A bare host is fine; it must be `https` and have no path |
| `--profile` | The AWS profile to use. Default: `AWS_PROFILE`, or boto3's usual lookup (environment keys, the default profile) |
| `--region` | The bucket's region. Default: `eu-north-1` |
| `--manifest-dir` | Where the published manifests are. Default: `manifests/` of this repo |
| `--dry-run` | Run the checks and say what would be uploaded; call nothing |

**The checks** run again on the published file (`check_manifest` in `check.py`; all must pass, or nothing is
uploaded). They are the part of `publish`'s checks that need the manifest alone:

1. The file is a JSON object and valid against the manifest schema.
2. Its `site_id` is safe and is the site you asked for (so a file that was renamed or copied by hand is refused).
3. It has at least one tool.
4. Every tool whose own request is not a read asks the visitor first (#234). Example: a tool that sends
   `POST /api/cart` with `consequential: false` is refused with `add_to_cart: it is a POST request, so it needs
   consequential and requires_end_user_approval`. The rule is `approval_level` in `webmcp_forge_schema/approval.py`
   (the same one the drafter's validator uses): a `DELETE`, a risk or money word, or any other non-GET `api_call`
   that is not a GraphQL query needs `consequential: true` and `requires_end_user_approval: true`. A GET, a
   GraphQL query, a form and a DOM tool pass (the loader and the validator judge those on the page). Without
   this, a hand edit or `publish --allow-no-site-map` could put a write live that nobody is asked about: the
   loader asks by itself only for its own risk words.
5. No input pattern is one the loader will not run (#229): the same check as `publish` check 6.

`publish` also checks that the draft has no `validation_errors` and runs the drafter's validator against the
site-map. Those need the draft and the site-map, which are not in the manifest folder, so `upload` cannot
repeat them: they were done when `publish --approve` wrote the file. If someone edits the published file by
hand after that, only the checks above catch a mistake. Read the summary `upload` prints.

**What goes up.** The manifest as `publish` writes it (indented, `\n` line ends, one newline at the end), not the
file's own bytes. So a Windows checkout (`\r\n`) or a hand-formatted file still gives the same bytes on every
machine. It prints the sha256 of those bytes, the same number `publish` printed when it wrote the file.

| Header | Value | Why |
|---|---|---|
| `Content-Type` | `application/json; charset=utf-8` | The same as `webmcp-forge-publish serve` sends |
| `Cache-Control` | `no-cache` | CloudFront keeps no copy of `/manifests/*` (the `CachingDisabled` policy), and `no-cache` makes a browser ask before it reuses its own copy. So a new manifest, or a manifest with no tools, reaches the next page load |

**Already live.** Before it uploads, the command asks S3 for the current object. If it holds the very same bytes
(the ETag is their md5) with the same two headers, it prints `Already live` and uploads nothing. This matters
because the bucket keeps only 10 versions: uploading the same file ten times would push every older version out.
The same bytes with wrong headers (for example an old hand upload) are put again, to fix the headers.
Looking is only a help, so if S3 will not answer it (a `403` for no permission, a bare `400` for an expired
sign-in, a `5xx`) the command goes on to the upload, which is the real call and explains its own failure, and it
prints a note that it could not tell whether the file was already live. (`--dry-run` never looks, so it cannot say
either.) The test relies on the ETag
being an md5, which is true for the bucket's default encryption (SSE-S3). If the bucket ever moves to a KMS key
the ETag is not an md5 any more, "Already live" stops matching, and every run uploads a new version: nothing
goes wrong, but the versions are used up faster.

**Versions.** The bucket has versioning on, and a lifecycle rule on the `manifests/` prefix keeps the live
file and the newest older ones, 10 versions in all, and removes the rest (an internal note (not in this repo),
`aws_s3_bucket_lifecycle_configuration.cdn`; the number is the Terraform variable `manifest_versions_to_keep`).
S3 removes an older version a day after it was replaced, so for a day after many uploads there can be a few
more than 10. The upload prints the new version's id. If S3 gives no version id, the bucket is not versioned: the
command warns that the manifest it replaced is gone. A person has to run `terraform apply` for the rule to exist
(this command does not touch Terraform). To see the versions, run `webmcp-forge-publish rollback <site_id> --list`; to
go back to one, `webmcp-forge-publish rollback <site_id>` (both are described below).

**Signing.** With `--sign-key` (or `WEBMCP_FORGE_SIGN_KEY`) the manifest is signed with that KMS key and its `.sig` is put next to it; see "Signed manifests" below.

**What AWS must allow.** On the bucket: `s3:PutObject` on `manifests/*`. To also skip a file that is already
live, `s3:GetObject` on `manifests/*` (to look at the current copy) and `s3:ListBucket` (without it S3 answers
`403` for an object that is not there). Without those two the command still uploads; it just cannot tell that
the file is already live. (`rollback` and `off` need more; see their "What AWS must allow".)

| Exit code | Meaning |
|---|---|
| 0 | Uploaded, or already live, or a dry run that passed |
| 2 | Bad input: an unsafe site id, no bucket or CDN address (or a wrong-looking one), no manifest for that site, a file that is not JSON, a manifest folder that does not exist, an AWS profile that does not exist or a region boto3 refuses, no repo folder found (one line `error: ...`) |
| 3 | The manifest was refused by a check. The reasons are printed. Nothing was uploaded |
| 5 | S3 or KMS refused or could not be reached: no or expired sign-in, access denied, no network, a KMS key that cannot sign manifests (one line `error: could not ... : <reason>`, with the way to sign in when that is the cause) |

(`4` is `publish`'s "not approved". `upload` has no approval flag: running it with a site id is the step.)

**How it is built, and tested without AWS.** `cdn.py` is the only file that talks to S3. Every function in it
takes the S3 client as an argument, and `cli.main(argv, s3_client=...)` passes one in, so the tests give it
botocore's `Stubber` (a real client that answers what the test queued and can reach nothing). Nothing in
the tests, or in `--dry-run`, calls AWS. Only `cdn.make_client` builds a real client, and only when you run
`upload` for real.

## `webmcp-forge-publish rollback`

```
webmcp-forge-publish rollback <site_id> [--to N | --list] [--bucket B] [--cdn-url URL] [--profile P] [--region R] [--manifest-dir DIR] [--dry-run]
```

A short story. You uploaded a new manifest at 10:00. At 10:20 a tool starts to fail on the real site. You
want the 09:00 manifest back, now:

```bash
uv run webmcp-forge-publish rollback restful-booker-local --list   # look at the history first: reads S3, changes nothing
uv run webmcp-forge-publish rollback restful-booker-local          # put back the version just before the live one
```

```
Live now:      version 3Lg.vnWz, 2026-11-03 10:00 UTC, 5 tools: search_rooms, get_room, ...
Going back to: number 1, version Zq.1aB, 2026-11-03 09:00 UTC, 3 tools: search_rooms, get_room, ...
What changes:  removed: create_booking, send_contact_message

Done: s3://my-forge-cdn-111122223333/manifests/restful-booker-local.json is now a copy of version Zq.1aB.
  was live: version 3Lg.vnWz
  live now: version Pf.9xK
This command deleted nothing: every older version, the one you left included, is still in the bucket (the bucket's own rule removes versions beyond the last 10, a day after they were replaced).
To undo this, run `webmcp-forge-publish rollback restful-booker-local` (number 1 is now the version you left).
```

(The command also prints where the manifest is live and a note about git. See "The live manifest and git" below.
Everything it prints from a manifest, such as a tool name, shows control characters as `?`, so a name cannot send
the terminal an escape code. The files in the bucket are not checked until a version is chosen.)

**What the number means.** `N` counts **back from the live version**. `--to 1` is the version just before the
live one, `--to 2` the one before that, and so on; `--list` prints the numbers. Without `--to` it is 1. Why not
"version 3 of 10": a number like that changes every time something is uploaded, while "one step back" is what
a person means in an emergency. It also makes a second `rollback` undo the first, because the copy that the
first one made is now the live version, and the version you left is number 1. So `rollback` twice goes back
and forth between two states.

**How it works.** It copies the chosen older version over the live key (`manifests/<site_id>.json`) with S3's
`CopyObject`. S3 stores the copy as a **new, newest version**, so the live file is the old content again, and
the history grows by one. **Nothing is deleted**, not the version you left and not the ones in between (the code
never calls a delete). The copy gets the manifest headers (`Content-Type`, `Cache-Control: no-cache`), which
also fixes a version that was once put by hand without them.

**What it checks first** (nothing is copied if one fails):

1. The chosen version is a JSON object that passes the manifest schema, and its `site_id` is the site you asked for
   (the same `check_manifest` as `upload`, **except** that it may have no tools, so you can go back to an
   "off" version). That includes the approval rule: an old version with a write that does not ask is refused
   too, and `off` is the way out in an emergency. If not, the command is refused: exit 3.
2. It is a file, not a delete marker (a manifest that was deleted has a delete marker as a version; it is
   listed, but there is nothing to put back). If not: exit 2.
3. It is not the same file as the live one (putting it back would change nothing and only use up a version).
   "Same" means the same bytes **and** the manifest headers; the same bytes put by hand without `Cache-Control`
   are put back, because the copy sets the headers right. If it is the same: exit 2.

If the manifest was deleted (the old emergency switch: a delete marker is the newest entry), `rollback` brings
back the file under it: the marker counts as the live entry, so number 1 is the last real file.

| Option | Meaning |
|---|---|
| `site_id` | The site. It must be a safe id (the same rule as everywhere) |
| `--to N` | Which version to put back: 1 (the default) is the one just before the live one. 0 and negative numbers are refused |
| `--list` | Print the history, newest first, with the numbers, the time (UTC), the version id and the tools of each version (it reads each file once). Changes nothing. Cannot be used with `--to` |
| `--bucket` | The CDN bucket. Default: `WEBMCP_FORGE_CDN_BUCKET` |
| `--cdn-url` | The CDN's address. Default: `WEBMCP_FORGE_CDN_URL`. **Optional** here (unlike `upload`): it only decides whether the live URL is printed, so in an emergency there is one thing less to look up. A wrong-looking one (not https, a path) is not used and is no reason to stop: the command says at the end that it did not show the address |
| `--profile`, `--region` | As in `upload` |
| `--manifest-dir` | Where the published manifests are. Only used to say whether git still matches what is live (default: `manifests/` of this repo). A folder that is missing does not stop the command |
| `--dry-run` | Say which version would come back and what would change. S3 is **read** (list and get), nothing is written |

Each rollback adds one version, and the bucket keeps 10 per manifest (see "Versions" above). So ten rollbacks or
turn-offs in a row push the oldest uploads out of the history, and "this command deleted nothing" is true of the
command, not of the bucket's rule that removes old versions a day later. To take several tools off, name them all in
one `off` (`--tool a --tool b`) instead of one command each. The full manifest in git always stays, so
`upload` can bring it back. `rollback` does not look at the file in git.

`--list` reads each file once (up to about 10 small reads, one after the other), to show its tools. A read that is
refused shows as `unreadable`; it does not stop the list. A history of more than 10 pages of 1,000 entries is
refused as an error (it means the lifecycle rule is not working) instead of being cut short.

**Known limit: two people at once.** `off` reads the live manifest and then puts its edited copy; `rollback` lists and then
copies. If someone else uploads or rolls back in those few milliseconds, the later write wins and the line "was live"
may not be true. Conditional writes (`If-Match`) would close this, but they cannot be tried here (no AWS), and a
kill switch that fails on a new S3 feature is worse than a rare race. Run one of these commands at a time.

**What AWS must allow.** On the bucket: `s3:ListBucketVersions` (the history), `s3:GetObject` and
`s3:GetObjectVersion` on `manifests/*` (read the live file and older versions), `s3:PutObject` on
`manifests/*` (the copy), and `s3:ListBucket` (so a missing file answers `404`, not `403`). This repo's
Terraform does not define a role for them; the person who signs in needs them.

| Exit code | Meaning |
|---|---|
| 0 | Rolled back, or `--list` / `--dry-run` printed |
| 2 | Bad input: an unsafe site id, no bucket (or a wrong-looking bucket name), `--to` below 1 or beyond the history, `--to` with `--list`, no versions at all for that site, a delete marker or the same file as the live one chosen, a profile or region that does not work |
| 3 | The chosen version was refused by a check (not JSON, schema errors, another site's id), or, with `--sign-key`, it has no good signature from that key (or a `--trusted-key`) in the bucket. Nothing was changed |
| 5 | S3 or KMS refused or could not be reached: no or expired sign-in, access denied, no network, a KMS key that cannot sign (one line `error: could not ... : <reason>`) |

## `webmcp-forge-publish off`

```
webmcp-forge-publish off <site_id> [--tool NAME ...] [--bucket B] [--cdn-url URL] [--profile P] [--region R] [--manifest-dir DIR] [--dry-run]
```

A short story. The booking tool charges the wrong price on the real site, and you do not have time to review
a new draft. Turn that one tool off:

```bash
uv run webmcp-forge-publish off restful-booker-local --tool create_booking     # just this tool (repeat --tool for more)
uv run webmcp-forge-publish off restful-booker-local                           # the kill switch: every tool
```

```
Live now: version 3Lg.vnWz, 2026-11-03 10:00 UTC, 5 tools: search_rooms, get_room, ...
After:    4 tools: search_rooms, get_room, get_room_unavailable_dates, send_contact_message

Done: turned off create_booking in s3://my-forge-cdn-111122223333/manifests/restful-booker-local.json.
  was live: version 3Lg.vnWz
  live now: version Pf.9xK
To turn it back on, run `webmcp-forge-publish rollback restful-booker-local` (number 1 is the version that was live before this).
```

**What it does.** It reads the **live** manifest from the bucket (not the file in git), changes only the
`tools` list (every tool removed, or just the ones named), and puts the result with the manifest headers. So
`origins`, `endpoint_allowlist`, `auth` and the rest stay as they were, and the loader (which registers the
tools it finds in the manifest) registers nothing, or one tool less. The loader's own test for this is
`test_a_manifest_with_no_tools_registers_nothing_and_logs_no_error` in `loader-tests`.

**Why from the live copy.** It is what visitors get. So `off --tool b` after `off --tool a` keeps `a` off, a
manifest that was rolled back is the one that is edited, and the command works from a machine that has no
checkout of this repo.

**It is not a review.** Removing a tool can only make the manifest smaller, so there is nothing new to
approve. That is why there is no `--approve`, and why `--tool` is the answer to "turn one tool off without a full
re-review". Turning a tool *on* again, or adding one, still goes through `review` and `publish`.

**The "at least one tool" check.** `publish` and `upload` refuse a manifest with no tools, because a draft
with none is almost always a mistake. `off` makes exactly that on purpose, so `check_manifest` has a keyword
`allow_no_tools`; only `off` and `rollback` pass it. The manifest schema itself allows an empty list (it has no
`minItems`), so no schema change was needed, and `publish` / `upload` are as strict as before (tests keep it so).
`rollback` still checks everything else about the version it puts back (the schema, a safe site id, that it is
for the site you asked for, and the approval rule). `off` only reports problems in the live manifest and does not stop for them: see
"A damaged live manifest" below.

| Option | Meaning |
|---|---|
| `site_id` | The site to turn off |
| `--tool NAME` | Turn off only this tool. Repeat it for several. A name that is not in the live manifest is refused, and the live tool names are listed (so a typo is easy to see); nothing is changed then. If the tools named are all that is left, the site is off |
| `--bucket`, `--cdn-url`, `--profile`, `--region`, `--manifest-dir` | As in `rollback` (`--cdn-url` is optional) |
| `--dry-run` | Print the live tools and what would be left. S3 is read, nothing is written |

Turning off a site that is already off says `Already off` and writes nothing (so it does not use up one of the
10 versions).

**When it takes effect.** At the next page load: CloudFront keeps no copy of manifests, and the browser checks
again (`Cache-Control: no-cache`). **A page that is already open keeps the tools it registered** until it is
reloaded, because the loader reads the manifest once when it starts. The command says so.

**To turn tools back on:** `webmcp-forge-publish rollback <site_id>` (number 1 is the version that was live before the
`off`), or fix the problem, `publish` a new reviewed draft and `upload` it. A test runs `off` and then
`rollback` against a fake bucket and checks that the exact same file is live again, and that no version was lost.

**A damaged live manifest.** The kill switch must work in a bad hour, so `off` (with or without `--tool`) does not
give up because of something else in the manifest: a broken tool, a missing `origins`, a wrong `site_id`, a stray
character that cannot be written as UTF-8 (it is written back escaped). It prints
`Note: the live manifest has these problems` with the list and keeps those fields as they are. Why that is safe:
the manifest is live with those problems already, and removing tools cannot make it worse (with no tools the loader
registers nothing whatever the other fields say). It is also why the checks that `publish` and `upload` run do not
block here. If the live file is not a JSON object at all, `off` refuses (exit 3): there is nothing to edit, the
loader cannot read it either and registers nothing from it, so use `rollback` or `upload` to put a good one live.
A wrong `--cdn-url` or `WEBMCP_FORGE_CDN_URL` is not a reason to stop either; `off` and `rollback` say at the end that they
did not show the address.

**What AWS must allow.** `s3:GetObject` and `s3:PutObject` on `manifests/*`, and `s3:ListBucket` (so "nothing
live" is a `404`).

| Exit code | Meaning |
|---|---|
| 0 | Turned off, already off, or a dry run |
| 2 | Bad input: an unsafe site id, no bucket (or a wrong-looking bucket name), nothing live for that site, a `--tool` that is not in the live manifest, a profile or region that does not work |
| 3 | Refused: the live file is not a JSON object, so there is nothing to edit; or, with `--sign-key`, it has no good signature from that key (or a `--trusted-key`). Nothing was changed |
| 5 | S3 or KMS refused or could not be reached (as in `rollback`) |

## `webmcp-forge-publish build-loader`: the loader file from its source (#719)

A short story. You add a risk word to the loader. You change `loader/src/03-risk.js`, where every rule has its
comment, and run the build. It writes `loader/webmcp-forge-loader.js`, the file that the tests, `serve`, drift, replay, the
bench and `upload-loader` use. That file has no comment-only lines: on 2026-12-01 it was 39,088 bytes gzipped, where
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
at the start), and `upload-loader` (exit 2, before any AWS call). Commit the source and the built file together.

Exit codes: 0 written or up to date, 1 `--check` found a built file that is not the build of the source, 2 bad input.

## `webmcp-forge-publish upload-loader`: the loader as files that never change (#40, #570)

A short story. A site's page loads our loader from the CDN. If the tag names `loader/webmcp-forge-loader.js`, the page
always gets the newest file: an upload (or anyone who can write to the bucket) changes the code on every customer
page at once. With a versioned file and its hash in the tag, the browser runs only that exact file. Two files go up:
the full loader, and the small first file `webmcp-forge.js` (#570), which loads the full loader only in a browser with
WebMCP, so most visitors download about 1.7 KB, not about 60 KB:

```bash
cd packages
uv run webmcp-forge-publish upload-loader --dry-run --cdn-url d111.cloudfront.net --bucket my-cdn-bucket   # names, hashes and tags; no AWS call
uv run webmcp-forge-publish upload-loader --cdn-url d111.cloudfront.net --bucket my-cdn-bucket --profile personal
```

```
Loader version 1.0.0 (D:/Projects/webMCP/loader/webmcp-forge-loader.js, 202,313 bytes; D:/Projects/webMCP/loader/webmcp-forge.js, 3,879 bytes)
integrity of the full loader:      sha384-TZh8rrHpMQbJOgTcSdp0C/hKM/gWOpe8RNXWf5aA4ZaTqoD7T9akrHslVYVSBOQK
integrity of the small first file: sha384-TwOZ3JqAUBDxJFaduo7aHHAlPr+6A1LurdAZ1CYEGY90yRqcpLmWPvey5zGjteDn

Dry run: nothing was uploaded and AWS was not called. It would put
  s3://my-cdn-bucket/loader/webmcp-forge-loader.v1.0.0.js   (never changes: Cache-Control: public, max-age=31536000, immutable; refused if that version holds other content)
  s3://my-cdn-bucket/loader/webmcp-forge.v1.0.0.js   (never changes: Cache-Control: public, max-age=31536000, immutable; refused if that version holds other content)
  s3://my-cdn-bucket/loader/webmcp-forge-loader.js   (the newest, for a tag with no version: Cache-Control: public, max-age=300)
  s3://my-cdn-bucket/loader/webmcp-forge.js   (the newest, for a tag with no version: Cache-Control: public, max-age=300)

The script tag for a site: the small first file, which loads the full loader only in a browser with WebMCP (#570).
The browser runs only these exact files (put the site's id in data-site-id):
  <script async src="https://d111.cloudfront.net/loader/webmcp-forge.v1.0.0.js" integrity="sha384-TwOZ3JqAUBDxJFaduo7aHHAlPr+6A1LurdAZ1CYEGY90yRqcpLmWPvey5zGjteDn" crossorigin="anonymous" data-site-id="YOUR-SITE-ID"></script>
For a site that requires Trusted Types (the small file cannot add a tag there): the full loader's tag.
  <script async src="https://d111.cloudfront.net/loader/webmcp-forge-loader.v1.0.0.js" integrity="sha384-TZh8rrHpMQbJOgTcSdp0C/hKM/gWOpe8RNXWf5aA4ZaTqoD7T9akrHslVYVSBOQK" crossorigin="anonymous" data-site-id="YOUR-SITE-ID"></script>
A tag with src="https://d111.cloudfront.net/loader/webmcp-forge.js" and no integrity gets the newest loader instead (within 5 minutes of an upload).
```

(The output of the dry run on 2026-11-29; the hashes change with every change to the files. A real run prints
`Uploaded ...` or `Already on the CDN ...` for each of the four keys instead of the dry-run lines.)

What it does:

- It reads the loader (`--loader FILE`, default `loader/webmcp-forge-loader.js` of this repo) and its version, the one line
  `const LOADER_VERSION = "X.Y.Z";` near the top of the file, and the small first file `webmcp-forge.js` next to it. It
  refuses (exit 2) a loader that is not the build of the `src/` folder next to it (#719: a file changed by hand, a
  source change that was not built, or no `src/` folder; see `build-loader` above), a loader without exactly one such line, a version that is not `X.Y.Z`, a missing small file, a small
  file without exactly one `const LOADER_FILE = "webmcp-forge-loader.js";` and one `const LOADER_INTEGRITY = "";` line, and a
  copy with Windows line ends (CRLF): the hash in a tag is for exact bytes, so every machine must upload the LF copy
  that git keeps (`.gitattributes`).
- It writes the full loader's versioned file name (`webmcp-forge-loader.v<version>.js`) and its hash into those two lines of
  the small file (`cdn.fill_stub`). The small file then loads that exact full loader, so a page that pins the small file
  with its hash runs only that exact chain. In the repo the two lines name `webmcp-forge-loader.js` with no hash, for a local
  try-out.
- It puts each file at `loader/<name>.v<version>.js` (`webmcp-forge-loader` first, then `webmcp-forge`, the one that names it) with
  `Content-Type: text/javascript; charset=utf-8` and `Cache-Control: public, max-age=31536000, immutable` (browsers and
  CloudFront keep it a year and never ask again). The put is S3's conditional write (`IfNoneMatch: *`): it works only
  when that key is empty, so two runs cannot race. When the key already holds this exact file (the same md5 and
  headers), nothing is put. When it holds other content, the command **refuses (exit 3)**, and no newest-file key is
  changed: raise `LOADER_VERSION` and run it again. A versioned file never changes, because every tag that pins it holds
  its hash. (The small file shares the full loader's version: a change to either one needs a new version.)
- Then it puts each file at `loader/<name>.js` with `Cache-Control: public, max-age=300`, unless that exact file is
  already there. Tags without a version keep working and get the newest files within 5 minutes. They can never have a
  hash, because the files change.
- It prints both hashes and the tags to copy, with `integrity` and `crossorigin="anonymous"` (a browser checks the hash
  of a file from another origin only in CORS mode; the CDN sends `Access-Control-Allow-Origin: *`): the small file's
  tag first, and the full loader's tag for a site that requires Trusted Types (there the small file cannot add a tag;
  see "The small first file" in `../loader-tests/README.md`).
- `--dry-run` prints the same names, hashes and tags and makes no AWS call. The bucket, the address and the sign-in are
  the options of `upload` (`--bucket` / `WEBMCP_FORGE_CDN_BUCKET`, `--cdn-url` / `WEBMCP_FORGE_CDN_URL`, `--profile`, `--region`).

**The bucket keeps the promise too.** The bucket policy (an internal note (not in this repo),
`DenyDeleteOfVersionedLoader` and `DenyUnconditionalPutOfVersionedLoader`) denies every delete of a
`loader/webmcp-forge-loader.v*` or `loader/webmcp-forge.v*` file and every put there without `If-None-Match`. Without it, a delete would leave a
delete marker, and S3's conditional put would then accept other content under the old name. A repair of a versioned
file needs a change to that policy first. The policy is in the code; a person must run `terraform apply`.

**What AWS must allow.** `s3:PutObject` and `s3:GetObject` on `loader/*`: the put, and the look at a file that is
already there (a second run of the same version needs it to answer "already on the CDN"; without it that run is
exit 5). `s3:ListBucket` on the bucket is optional: without it S3 answers `403` instead of `404` for a missing key,
and the command still works.

Known limits:

- `loader/webmcp-forge-loader.js` and `loader/webmcp-forge.js` are the **last upload**, not the highest version: a run of an older
  version puts that version back there (one way to roll back the newest loader; the pinned files never change).
- "The same file" is the md5 ETag of a single-part put (as for manifests). The bucket uses S3's own encryption, which
  keeps that; with SSE-KMS the ETag is not the md5, and a second run of the same version would be refused (exit 3).
- If the versioned puts work and a put of a newest-file key fails (exit 5), run the command again: the versioned
  files are then "already on the CDN" and only the newest-file keys are put.

Exit codes: 0 done (also "already on the CDN"), 2 bad input (also a file that cannot be read), 3 that version is
already on the CDN with other content, 5 an S3 call failed. Like `upload`, it is code only, tested with a fake S3 and never run against the real
bucket. Nothing trims `loader/` in the bucket (the lifecycle rule is for `manifests/` only), so every version stays
for the sites that pin it.

What changes for a release of the loader: raise `LOADER_VERSION` in `loader/src/` in the same PR as a
change to either file (and run `build-loader`), run `upload-loader` after the merge, and send each owner who pins a version the new tag (the site-owner
guide, an internal note (not in this repo), says how the two kinds of tag differ).

## Signed manifests (`--sign-key`, `signing-key`, #41)

Short story: someone gets write access to the CDN bucket and changes `manifests/golden-fork.json`. Every visitor of
that site would get their tools. With signing, the loader registers nothing for a manifest whose signature does not
check against a public key built into the loader, and only the KMS key can make one; its private key never leaves
AWS KMS.

```bash
uv run webmcp-forge-publish upload golden-fork --sign-key alias/my-forge-manifest-signing    # or WEBMCP_FORGE_SIGN_KEY
# ... Uploaded s3://.../manifests/golden-fork.json
# Signed: s3://.../manifests/golden-fork.json.sig (KMS key alias/my-forge-manifest-signing, key id 3f2a9c...)
uv run webmcp-forge-publish signing-key --sign-key alias/my-forge-manifest-signing
# key id:  3f2a9c...   and the line to add to MANIFEST_KEYS in loader/src/17-main.js
```

- **What is signed.** The exact bytes that go live, with ECDSA P-256 and SHA-256. KMS is asked to sign their sha256
  (`MessageType` DIGEST: it signs at most 4,096 bytes of raw message), answers in DER, and `sign.der_to_raw` turns
  that into r and s, the form the browser's WebCrypto checks. The file next to the manifest,
  `manifests/<site_id>.json.sig`: `{"alg": "ES256", "kid": "<key id>", "sig": "<base64url r||s>"}`, with the manifest
  headers (`no-cache`). The key id is the first 16 hex characters of the sha256 of the DER public key.
- **Who signs.** `upload`, `rollback` and `off`: every command that puts a manifest live (`upload-loader` signs
  nothing and has no `--sign-key`). The key is checked (a `ECC_NIST_P256` key for `SIGN_VERIFY` with
  `ECDSA_SHA_256`) and the signature made before anything changes, so a KMS problem stops the command with nothing
  changed (exit 5). The `.sig` is put after the manifest; if that put fails, the command says the manifest is live
  unsigned and to run it again (exit 5). `upload` of a file that is already live puts its signature again only when
  the live `.sig` does not check (an earlier upload went up unsigned, or with another key): every new `.sig` version
  pushes an older one out of the bucket, and `rollback` needs the older ones. A dry run says it would sign and calls
  no KMS.
- **Only what the key signed before is signed again.** `upload` signs the checked file from git. `rollback` and `off`
  start from a file in the bucket, which someone with bucket access but not the key may have put there; signing it
  would make it trusted. So both sign a file only if one of the `.sig` versions in the bucket (the live one first)
  holds a good signature of it by the signing key or a `--trusted-key` (after a rotation: the old key). KMS checks it
  (`kms:Verify`). Otherwise the command refuses (exit 3, nothing changed) and says how to go on: with `--sign-key ""`
  (an empty key also overrides `WEBMCP_FORGE_SIGN_KEY`) the file goes up unsigned, and a loader with a manifest key
  registers nothing for it, which is also a way to turn a site off at once. A version whose signature the bucket no
  longer keeps (about the last 10 versions of the `.sig`) is refused the same way.
- **Without a key** (`--sign-key` and `WEBMCP_FORGE_SIGN_KEY` unset) the manifest goes up unsigned, and the command says
  so. Today that is fine: the loader has no key built in, so it checks nothing (decision 2026-11-02).
- **Turning the check on.** Apply the Terraform key (`aws_kms_key.manifest_signing`, alias
  `alias/my-forge-manifest-signing`; `terraform output -raw manifest_signing_key` prints it), run
  `webmcp-forge-publish signing-key`, upload every live manifest with `--sign-key`, then add the printed line to
  `MANIFEST_KEYS` in `loader/src/17-main.js`, raise `LOADER_VERSION` in `loader/src/00-start.js`, run
  `webmcp-forge-publish build-loader` (in this order: a change after the build makes the built file stale, and
  `upload-loader` refuses it), and upload the loader (`upload-loader`). From then on a manifest without a good signature gets no tools. Rotation: add the new
  key's line next to the old one, sign with the new key, then remove the old line; until then `rollback` and `off`
  with the new key take `--trusted-key <old key>`. Local runs that serve manifests without a `.sig` (`serve`, drift
  or try with a file, the bench) will then need one too: not built yet.
- **What AWS must allow.** On the key: `kms:GetPublicKey`, `kms:Sign` and `kms:Verify` (`rollback` and `off` check
  that a file was signed before, and `upload` of a file that is already live checks its live `.sig`). On
  the bucket: `s3:PutObject` on `manifests/*` covers the `.sig` too, and `rollback` reads the `.sig` versions
  (`s3:ListBucketVersions`, `s3:GetObjectVersion`). The lifecycle rule on `manifests/` keeps its last versions like the
  manifest's.
- **Known gaps.** (1) Replay: a signature has no date or number, so a manifest and `.sig` that were ever live together
  stay valid. Someone with bucket access but not the key can put an older signed pair back, for example the one from
  before an `off`, and the loader accepts it. Closing it needs a signed expiry (and a job that signs again before it
  ends) or a number the loader remembers: not built. (2) Between the manifest's put and its signature's, a visitor can
  get the new manifest with the old signature: the loader (with a key) then registers nothing until the next page
  load. It fails closed. (3) Two people who publish the same site at the same moment can leave one's manifest with
  the other's signature: nothing makes the two puts one step, so the loader registers nothing until one of them
  uploads again. (4) The check is only as safe as the loader file: someone who can write to the bucket can also change
  `loader/webmcp-forge.js` and `loader/webmcp-forge-loader.js`, the newest files that a tag with no version loads. A site that
  pins a versioned loader with its `integrity` hash (#40) is not open to that. (5) `--sign-key ""` puts no new `.sig`,
  but it does not delete the one that is there; if that `.sig` happens to sign the bytes that go up, they count as
  signed.

  A signature that cannot be put after `rollback` or `off` is exit 5 with a message that says not to run the same
  command again (a second `rollback` would go one more version back, a second `off` would say "already off"): put
  the file from git live, signed, with `upload --sign-key`, and go on from there. The publisher reads a `.sig` only
  in the alphabet it writes (base64url with no padding), the same rule as the browser's `atob`, so a damaged `.sig`
  that the loader cannot read never counts as live and good. The `.sig` history is read over every page of S3's
  answer, as for the manifest.

`signing-key` exit codes: 0 printed, 2 no key given, 5 KMS refused or could not be reached. The tests use a fake KMS
with a real P-256 key (`tests/kms_fakes.py`), so each signature is checked the way the loader checks it.

## The live manifest and git

`rollback` and `off` change the **bucket only**. They do not write `manifests/<site_id>.json` and
they do not run git. So after either of them, **what is live differs from the file in git**, and the command
prints this at the end:

```
Git: what is live now is NOT the same as manifests/restful-booker-local.json. This command changed the CDN bucket only; it did not touch that file or git.
  - Do not run `webmcp-forge-publish upload restful-booker-local` until you have decided what should be live: it puts the file from git live again, and what you just changed comes back.
  - To make git match what is live, change that file to match and commit it: ...
  - To make the CDN match git again, run `webmcp-forge-publish upload restful-booker-local`.
```

If the live manifest happens to equal the file in git (for example you rolled back to the version that git still
has), it says `... is the same as what is live now, so git and the CDN agree`. If it cannot read the file (no repo
folder, no file, not JSON) it says it could not compare and tells you to treat it as different.

**Why the commands do not update the local file.** Good and bad:

- Good: an emergency command works from any machine with an AWS sign-in, with or without a checkout, a clean
  working tree or the right branch. It never changes a file behind your back (no merge conflict, no half-staged
  change, no accidental commit of an emergency state).
- Good: the file in git is "what a person reviewed and approved". `off` and `rollback` are not approvals.
  Writing their result there would blur that. And a manifest with no tools cannot be written there anyway:
  `publish` and `upload` refuse it, so git has no way to say "off".
- Bad: until a person fixes it, git and the CDN disagree, and the next `upload` of the git file puts the old
  tools back. That is why the output warns, and why this section is here.

What a person does:

| You ran | The file in git | What to do |
|---|---|---|
| `off` (everything) | still the old manifest | Git cannot hold "off", so the bucket is the only place that says so: tell the team. Do not `upload` this site until the problem is fixed. Then `publish` the fixed draft, commit it and `upload` it, or `rollback` to bring the old tools back |
| `off --tool x` | still has `x` | To keep `x` off for good, remove it from the file (edit it, or `publish` a draft without it), commit, and `upload` will say `Already live` because the bytes match. Or `rollback` to undo |
| `rollback` | newer than what is live | To keep the old version for good, restore that file from git history (`git log -- manifests/<site_id>.json`, then `git checkout <commit> -- manifests/<site_id>.json`), commit, and `upload` will say `Already live`. Or `rollback` again to go forward |

## `webmcp-forge-publish serve`

```
webmcp-forge-publish serve [--manifest-dir DIR] [--loader FILE] [--host 127.0.0.1] [--port 8300]
```

A tiny server (Python standard library) with the routes the loader needs, laid out like the CDN:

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
| `owner.py` | `render_owner_page` (the owner page; "ask the visitor first" counts a tool the draft marks and one the loader asks about anyway, the same `loader_asks_why` from `webmcp_forge_schema/approval.py` as the "Loader asks" badge), `sign_off` (writes the record), `check_sign_off` (what `publish --approve` asks) |
| `check.py` | `check_draft` (the checks above), `approval_errors` (a tool whose request is not a read must ask first, #234), `pattern_errors` (an input pattern the loader will not run, #229), `check_manifest` (the part of them that needs the manifest alone, also `approval_text_errors` from `webmcp_forge_schema`, #105; `upload` runs it, and `rollback` and `off` run it with `allow_no_tools=True`) and `summarize` (what a person reads) |
| `sign.py` | Signed manifests (#41): `Signer` (the KMS key: `public_key` checks it, `sign` gives r and s, `signature_file` the `.sig`, `checks` asks KMS whether a `.sig` is a good signature of some bytes), `der_to_raw` and `raw_to_der`, `key_id`, `put_signature`, `read_signature` and `signature_versions` (the `.sig` and its history, read for `rollback` and `off`), `loader_entry` (the line for the loader's `MANIFEST_KEYS`), `make_kms_client` (the only place that builds a KMS client) |
| `cdn.py` | The CDN bucket, the only file that talks to S3: `upload_manifest` (look at the live copy, then put the file with its headers), `put_manifest` (put with no look first; `off` uses it), `list_versions`, `read_object` and `copy_version` (the history, one file of it, and putting an older one back; `rollback` uses them), `manifest_key`, `live_url`, `make_client` (the only real S3 client), `CdnError`, and the constants for the prefix, headers and region. For the loader (#40, #570): `loader_version`, `pinned_loader_key` and `latest_loader_key` (per file name: `LOADER_NAME`, `STUB_NAME`), `integrity` (the `sha384-...` value of a tag), `fill_stub` (the full loader's versioned name and hash into the small first file), `upload_loader` (the conditional puts of the versioned files, then the newest-file keys) and `VersionTaken` |
| `switch.py` | The plain helpers behind `rollback` and `off`, with no S3 in them: `turn_off` (the manifest with all or some tools removed), `tools_text`, `when`, `parse_manifest`, and `git_note` (the lines that say how the live manifest relates to the file in git) |
| `publish.py` | `write_manifest` (atomic write), `describe_change`, `tool_changes` (`added: ...; removed: ...; changed: ...`), `manifest_text` |
| `serve.py` | `make_server`: the local CDN stand-in |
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
- `tests/test_check.py`: the draft and manifest checks; #229: a pattern like `^(a+)+$` is refused by `check_manifest` and `check_draft` (with and without a site-map), a safe e-mail pattern passes.
- `tests/test_tool_checks_publish.py` (#374): a failed check is refused by `check_draft` and by `publish` (exit 3,
  nothing written), a check for a tool that is not in the draft is not, and the review page shows each check (badges, the
  card line, the "No automatic check ran" line). #485: checks of another manifest (a hand edit, or no hash) are old and
  refused, a renamed failed tool is refused, and the review page shows "Old check" on each tool.
- `tests/test_browser_review.py` (marked `browser`): the page opened from disk in Chromium: a click on the left list scrolls only the right side, the By page tab, the tick boxes (counted, marked on the card, kept after a reload), the script runs
  under its CSP with no console error, the filters and the search, the "no tool matches" line, and a link to
  a hidden card.
- `tests/test_review.py` also checks the Rescans asked list (#56): each request with its `rescans` result or `not run yet`, the draft stays ready, and no list without requests.
- `tests/test_review.py` also checks that the badge and the owner count use `webmcp_forge_schema.approval.loader_asks_why`, so they cannot drift from the loader (#206). The shared cases (`loader-tests/fixtures/risk-cases.json`) run in `schema/tests/test_approval.py` and in the loader's own browser test.
- `tests/test_review.py` also checks the "Allow?" box line of each card (#105): the sentence escaped, a tool that asks without one, none on a read. `tests/test_check.py` checks that `check_manifest` refuses a placeholder that is not an input.
- `tests/test_owner.py`: the owner page (counts, one line per tool, escaping, never-touch list), the sign-off write, and publish refusing without a record, without a sign-off and after the draft changed; localhost needs none.
- `tests/test_check.py`: every refusal, the summary, the approval rule (with and without a site-map), and `check_manifest` (the checked-in manifests pass it; `allow_no_tools` drops the "at least one tool" check and nothing else).
- `tests/test_cdn.py`: `cdn.py` against botocore's `Stubber` (the `s3` fixture in `conftest.py`): the put and its headers, "already live", the same bytes with wrong headers, a refused look at the live copy (403, 400, 500: the upload goes on and says so), a bucket with no versions, a region boto3 refuses, every kind of AWS failure (including an expired sign-in), unsafe ids, bucket names and CDN addresses. One test reads an internal note (not in this repo) and checks that the lifecycle rule trims the prefix this module writes to, and that the Terraform default is the number of versions the code says.
- `tests/test_upload.py`: the `upload` command with a fake S3: what is put, options and environment variables, every bad input and refusal and its exit code, the dry run (no client built), "already live", the warning for a bucket with no versions, exit 5, and the repo's own published manifests passing a dry run. No test calls AWS.
- `tests/test_upload_loader.py`: the `upload-loader` command with `FakeBucket` (#40, #570): the four keys and their headers, the small file with the full loader's versioned name and hash written in, the printed tags (the small file's first) and hashes, a second run that changes nothing, an old version number with other content refused (exit 3, no newest-file key changed; for either file), a new version next to the old one, the dry run (no AWS call), and the files refused as bad input (CRLF, no version, not `X.Y.Z`, two versions, a file that cannot be read; a missing small file, or one without its two lines; a loader changed by hand or with no `src/` folder, #719). Each test
  writes a small source in `src/` and the loader built from it. The repo's files have their lines, and an internal note (not in this repo) has the two Deny statements for both versioned names.
- `tests/test_loader_build.py` (#719): the comment-only lines go and code stays, the name order, the header, every
  source the build refuses (with the file and the line), the cases found in the Codex review (a backtick in a string
  before a template string, a `${` part over lines, an overlapping `/*/`, U+2028 and U+2029; in round 2 a private name
  `#return`, a `[` inside a class, a `#!` line), a `/` after a value read as division (fifteen kinds of value, numbers
  like `1.` and names after `.`, `?.` and `#` too), ten valid sources that build and print the same in `node` before and after the
  build (skipped without `node`), the command (writes, says "up to date", `--check` exit 0 and 1 and writes nothing, bad input exit 2), and
  that the repo's `loader/webmcp-forge-loader.js` is the build of `loader/src/`.
- `tests/test_manifest_signing.py` (#41): the signature itself (DER to r and s and back, the key id, the `.sig` under
  the manifest prefix, the Terraform key), `upload`, `rollback` and `off` with `--sign-key` (what they sign, what they
  refuse, `--trusted-key` after a rotation, an already-live file, an empty key, the variable, a key that cannot sign,
  a `.sig` that cannot be put and the recovery message, a dry run), `signing-key`, the options that `upload-loader`
  and `upload` do not have, a `.sig` the browser cannot read, and the `.sig` history over two pages. `tests/kms_fakes.py`
  (helpers): `FakeKms`, a fake KMS with a real P-256 key, and `checks`, the check the loader makes.
- `tests/s3_fakes.py` (helpers, no tests): answers shaped like S3's (a Stubber checks them against S3's own description), `FakeBucket` (a small versioned bucket in memory for tests that follow a whole story, such as upload, off, rollback; a put with `IfNoneMatch="*"` on a key that holds a file answers 412, like S3), and the example manifests.
- `tests/test_cdn_versions.py`: the history calls of `cdn.py`: the versions newest first and only this manifest's key, delete markers, a long history read page by page, reading the live file or an older one, a file that is too big, the copy with its parameters (and that nothing is deleted), `put_manifest`, `is_live`, a history with too many pages (an error), the connection closed after a read, errors, unsafe ids.
- `tests/test_switch.py`: `turn_off` (all, one, several, a name that is not there, a damaged tool list), `tools_text`, `when`, `tool_changes`, and the three cases of `git_note` (same, different, could not compare).
- `tests/test_rollback.py`: the `rollback` command: one version back, `--to`, the whole history kept and nothing deleted, `--list`, `--dry-run`, **`rollback` undoing an `off`** (and undoing a single-tool `off`, and going to and fro), a deleted manifest (delete marker), refusals (not JSON, schema errors, another site's id, the same file as the live one, but not the same bytes with the wrong headers), a tool name with an escape code, every bad input, the file in git left alone, the git note, no CDN address, and the real client's calls checked by the Stubber (including exit 5).
- `tests/test_off.py`: the `off` command: all tools or the ones named, every other field kept, the published form of the file, headers, "already off" using up no version, `--dry-run`, nothing live, a damaged live manifest (every case goes on with a note, a lone surrogate included), a wrong CDN address that is only not shown, the git note, the file in git left alone, `publish` and `upload` still refusing an empty manifest, `upload` after `off` putting the tools back (why the output warns), a bucket without versions, and the Stubber-checked calls (including exit 5).
- `tests/test_publish.py`: no write without `--approve`, the manifest alone is written, replace and unchanged, unsafe ids never write outside the folder, the default folder, a missing or unwritable folder, the file mode, a crashing validator, the draft hash and `--expect-sha256`. Open rescan requests (#56) do not stop `publish` and never reach the manifest.
- `tests/test_serve.py`: headers on 200, 404, 405 and preflight, path tricks, the file is read at every request.
- `tests/test_browser_publish.py` (marked `browser`): publish a draft, serve it, and the real loader in Chromium reads it from another origin and registers the tool. A missing manifest shows as `manifest HTTP 404`, not as a CORS error. The tag that `upload-loader` prints (`integrity` and `crossorigin`) runs the loader, and with another file's hash the browser does not run it at all (#40). The whole chain (#570): the real files go through `upload-loader` into `FakeBucket`, a server on another origin serves those bucket files, the page has the small file's tag exactly as the command printed it (only the CDN's address and the site id changed), and the small file loads the full loader's versioned file with its hash; a tool call works.
- Other parts call this one: `loader-tests/tests/draft_run.py` runs `main(["publish", ..., "--approve"])` and `make_server` on a real draft, and then calls the draft's tools through the real loader (see "A generated draft through the loader" in `../loader-tests/README.md`). Keep the `publish` arguments and the `/loader/...` and `/manifests/<site_id>.json` paths stable, or change that file too.

## Changing it

- A new check goes in `check.py` with a test in `tests/test_check.py` first. The review page shows it with
  no extra work (it calls `check_draft`). If the check needs only the manifest, put it in `check_manifest`
  too, so `upload` runs it again.
- A new S3 action goes in `cdn.py`: it takes the client as an argument and turns AWS errors into `CdnError`;
  test it with the `s3` fixture (and `FakeBucket` for a story that has several steps), never with real AWS.
  If it changes where files go or how many versions are kept, change the Terraform and `MANIFEST_PREFIX` /
  `VERSIONS_KEPT` together (a test fails when they differ). Text and rules that need no S3 (what to print,
  which tools to keep) go in `switch.py`, so a test can call them directly.
- `rollback` and `off` must never delete anything and never write the file in git (see "The live manifest and
  git"). A test checks the first; if you add a command that does either, say why in this README.
- A new review badge: a test in `tests/test_review.py` first, then the rule in `review.py` (`_judge`), its
  label and colour in `BADGES` and its place in `SEVERITY` (`dashboard.py`), and a row in the badge table
  above. A new filter button is one entry in `FILTERS`.
- The page's style and script are the `STYLE` and `SCRIPT` strings in `dashboard.py`. The CSP hashes are
  worked out from them, so edit them freely, but never add a `style="..."` attribute, an inline event
  handler or anything loaded from the network: the CSP blocks them (a test checks the page has no `style=`,
  `src=` or `<link>`).
- The id rule (`SITE_ID_RE`) is the same as the scanner's and the agent's; change all three together (moving it into `webmcp-forge-schema`, next to `csrf.py`, would stop the copies drifting; that touches the scanner and the agent, so it is a separate change).
- If the draft format gains a review marker (a `reviewed` status needs a schema change, which is Nadav's area), `--approve` is the place to read it.

## Not built (planned)

- Running `upload`, `rollback`, `off` or `upload-loader` against the real bucket. All four are tested with a fake S3
  only (the project rule: cloud work is code only), so the first real run is also their first real test.
- A CI job that runs `upload-loader` after a merge that raised `LOADER_VERSION` (#40 asks for it; the CI does not run
  now, and the job needs AWS credentials in GitHub).
- A guard in `upload` for the "off" state: today `upload` of the file in git quietly puts the tools back after an
  `off` (the output of `off` and `rollback` warns about it, and so does this README).
- A command that writes the live manifest to the file in git (on purpose not built, see "The live manifest and git").
- A history longer than 10 versions, who changed what, and storage per customer (#42: today every site is one
  file under `manifests/` in one bucket, and a version has a time and an id, nothing else).
- Checking that the live URL answers after an upload, a rollback or an `off` (today the command prints it; open it or `curl` it).
- Recording who approved and when (git history does this for now).
- Recording decisions on the review page (it is read only on purpose: one place approves, `publish --approve`).
- Writing the review page at the end of every agent run. The agent cannot call it: the publisher already
  imports the agent, so the agent importing the publisher would be a loop. Run `webmcp-forge-publish review` after
  the agent.

Trust limits of the sign-off: it is an operator's record, not a cryptographic proof (someone who edits the
record by hand can write a name and the current hash). `publish --record` refuses an `api_call` tool whose request path is under a `never_touch` path (other action types are not checked), and a localhost-only exemption ignores `endpoint_allowlist` (planned).
