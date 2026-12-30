# webmcp-forge-run: one folder and one page for a whole run

A run of the pipeline leaves files in many places: a site map here, a draft there, `review.html` somewhere else, the try report in `out/try/`. `webmcp-forge-run` puts them in **one folder** and builds **one page**, `run.html`, that shows the whole flow: five stage boxes (scan, draft, review, published, try) and one row per tool that follows it from the scan to the try result.

`new`, `collect` and `page` run no stage. No AI, no AWS, no browser, no network. They copy files and read JSON. They cost nothing and are safe to run again and again.

The one exception is `webmcp-forge-run ui` (#516): a small web page on your own machine where you type a site URL, press Start, and watch every stage of a whole run (scan, explore, draft, replay, review, try, run page) with its log. It types the same commands for you; each command still works alone. See "The web UI" below.

## A short example

Run these in `packages/` (you have a scan, a draft, a manifest and a try run already):

```
uv run webmcp-forge-run collect demostore --name run6 --site-map out/demostore-run6/demostore/site-map.json --draft out/demostore-run6/demostore/scan-result.json --review out/demostore-run6/review.html --manifest out/demostore-run6/manifest/demostore.json --try out/try/demostore/headless-v2
```

It prints:

```
wrote out/runs/demostore/run6/run.html
```

Open that file in a browser. You see: a line of five boxes at the top (each says present or missing, and what is in it), then a table with one row per tool. A red mark on the left of a row says where the tool's chain breaks, for example "published, but failed in try". `out/runs/index.html` lists every run, newest first.

## Step by step (for a person or an agent, from a fresh clone)

Every command is run from the folder `packages/` of the repo. Paths in the commands are relative to that folder. All the commands work in Git Bash and in PowerShell.

1. **Install** (once, a few minutes). Good result: no error, and the last line is like `Checked 93 packages` or `Installed 1 package`.
   ```
   uv sync
   ```
2. **Check that the command works.** Good result: it prints a usage line that starts with `usage: webmcp-forge-run`.
   ```
   uv run webmcp-forge-run --help
   ```
3. **Make the run folder and the page.** Choose one of the two ways below. A site id is lower-case letters, digits and dashes (`demostore`). A run name is letters, digits, `.`, `-`, `_` (`run6`); if you leave `--name` out, the date and time is used.
4. **Open the page.** Good result: the last line of step 3 was `wrote out/runs/<site_id>/<run_name>/run.html`. Open that file in a browser (double-click it, or `start out/runs/demostore/run6/run.html` in PowerShell, `open ...` on a Mac). It is one static file: no server needed. Also open `out/runs/index.html` to see all runs.

### Way 1: collect the files after the run

You already ran the stages. Give each file to `collect`. Every option is optional: give what you have, add the rest later.

```
uv run webmcp-forge-run collect <site_id> --name <run_name> [--site-map P] [--scanner-site-map P] [--draft P] [--review P] [--manifest P] [--try DIR ...] [--out-root DIR]
```

| Option | What to give | Where it goes in the run folder |
|---|---|---|
| `--site-map` | `site-map.json` (the scanner's, or the explorer's) | `scan/site-map.json` |
| `--scanner-site-map` | the scanner's map, when `--site-map` is the explorer's map merged with it | `scan/scanner-site-map.json` |
| `--draft` | `scan-result.json` (a `scan-result.original.json` next to it is copied too) | `draft/scan-result.json` |
| `--review` | `review.html` from `webmcp-forge-publish review` | `review/review.html` |
| `--manifest` | the published `<site_id>.json` | `manifest/<site_id>.json` |
| `--try DIR` | a whole folder that `webmcp-forge-try` wrote (it has `try.json`); repeat `--try` for more | `try/<name of the folder>/` |

`collect` **copies**. It never moves, changes or deletes your files. It checks every input first: a file that is missing or is not a JSON object stops it with exit code 2 and nothing is written. The last line it prints is the path of `run.html`.

Collecting into a run that exists adds or replaces only the files you give. Nothing else is touched.

**Make `review.html` before you collect it.** `webmcp-forge-publish review DRAFT` reads `site-map.json` from the same folder as the draft (the folder the drafter wrote). Run it there, then collect the result.

### Way 2: write each stage straight into the run folder

Every stage command has an output option. Point them all at the run folder and there is nothing to copy. `webmcp-forge-run new` makes the folder first (some stages need the folder to exist already):

```
uv run webmcp-forge-run new demostore --name run7
uv run webmcp-forge-scan https://www.demostore.example.com --site-id demostore --out out/runs/demostore/run7 --permission PERMISSION.json
uv run webmcp-forge-draft out/runs/demostore/run7/demostore/site-map.json --out out/runs/demostore/run7
uv run webmcp-forge-publish review out/runs/demostore/run7/demostore/scan-result.json --out out/runs/demostore/run7/review/review.html
uv run webmcp-forge-publish publish out/runs/demostore/run7/demostore/scan-result.json --manifest-dir out/runs/demostore/run7/manifest --approve
uv run webmcp-forge-try demostore --manifest out/runs/demostore/run7/manifest/demostore.json --plan PLAN.json --site https://www.demostore.example.com --permission PERMISSION.json --out out/runs/demostore/run7/try/first
uv run webmcp-forge-run page out/runs/demostore/run7
```

Read each line as: `new` prints `made out/runs/demostore/run7`; the scan prints `wrote .../site-map.json`; the agent prints `wrote .../scan-result.json`; `review` prints `Wrote ...review.html`; `publish` prints `Published ...demostore.json`; `webmcp-forge-try` prints its summary; `page` prints `wrote .../run.html`. (A real run needs the permission file for a real site, a model for the agent, and a person to read the review before `--approve`: see the READMEs of those tools.)

What each stage does with `--out`:

| Stage | Option | What lands in the run folder |
|---|---|---|
| `webmcp-forge-scan` | `--out RUN` | `RUN/<site_id>/site-map.json` |
| `webmcp-forge-explore` | `--out RUN` | `RUN/<site_id>/site-map.json` plus its logs. Do not use it in the same run folder as `webmcp-forge-scan` (same file name: use `collect` for one of them) |
| `webmcp-forge-draft` | `--out RUN` | `RUN/<site_id>/scan-result.json`, `scan-result.original.json`, `agent-transcript.json` (next to the site map: this is what `review` and `publish` want) |
| `webmcp-forge-publish review` | `--out FILE` | `RUN/review/review.html` (the folder must exist: `webmcp-forge-run new` made it) |
| `webmcp-forge-publish publish` | `--manifest-dir DIR` | `RUN/manifest/<site_id>.json` (the folder must exist) |
| `webmcp-forge-try` | `--out DIR` | `RUN/try/<name>/` (made by `webmcp-forge-try`) |

So a stage that wrote straight in puts the site map and the draft in `RUN/<site_id>/`, not in `RUN/scan/` and `RUN/draft/`. `webmcp-forge-run page` looks in both places (`scan/` and `draft/` first). Every stage can write straight in; none needs `collect`, except the merge of an explorer map with a scanner map (give `--scanner-site-map`).

You can mix the two ways: write some stages straight in and `collect` the others into the same run folder.

### Add a second try run later

```
uv run webmcp-forge-run collect demostore --name run6 --try out/try/demostore/second-run
```

The new run appears next to the first one on the page; the newest is shown first. If you wrote the try straight into the run folder (`--out out/runs/demostore/run6/try/second`), run `uv run webmcp-forge-run page out/runs/demostore/run6` instead.

### Build the page again

```
uv run webmcp-forge-run page out/runs/demostore/run6
```

It reads what is in the folder and writes `run.html`, `run.json` and `index.html` again. Use it after a stage wrote straight in, or after you changed a file by hand. The folder must have a `run.json`, which `webmcp-forge-run new` and `collect` write: `page` refuses any other folder, so it never writes an `index.html` next to an unrelated folder.

## The web UI: start a whole run from a URL (`webmcp-forge-run ui`)

Short story: instead of copying the ten commands of an internal note (not in this repo) one by one, you open a page, type the site URL, press **Start**, and watch each stage go from *waiting* to *running* to *done* or *failed*, with its live log. At the end the page links to `run.html`. The UI types the same commands a person types (Way 2 above); each one is shown under its stage, so you can copy it and run it yourself. It is an addition: every command works alone as before.

```
uv run webmcp-forge-run ui
```

On Windows, from the repo root: `.\webmcp-forge run ui` (it also loads `.env`, see below). It prints `webmcp-forge-run ui: open http://127.0.0.1:8400/ in a browser. ...`. Open that address. `--port N` picks another port; `--out-root DIR` another runs folder (default `out/runs`).

**It uses a model and costs money.** The draft stage always runs the drafter, and Explore (when ticked) runs the explorer. Both need the model settings (`WEBMCP_FORGE_MODEL`, AWS access or `OPENAI_API_KEY`). `.\webmcp-forge run ui` loads `packages/.env` for that, like `.\webmcp-forge agent` does. With `uv run webmcp-forge-run ui`, load it yourself first (`set -a; . ./.env; set +a` in Git Bash).

### The settings

| Field | Goes to | Notes |
|---|---|---|
| Site URL | every stage | `http://` or `https://`; no user name or password in it (the logs would keep them) |
| Site id | every stage | lower-case letters, digits and dashes (`demostore`) |
| Run name | the run folder `out/runs/<site_id>/<run_name>/` | empty: the date and time. A run name that exists already is refused, so two runs never mix |
| Permission file | `--permission` of scan, explore, draft, replay and try | needed for any site but localhost (the commands refuse without it) |
| Never touch | scan `--never-touch`, explore `--never-send` | one path per line, each starts with `/` |
| Allow mutations | scan `--allow-mutations` | off by default. Never on a real site. Needs write scope (see below) |
| Dry press, Dry auth, Dry irreversible | scan `--dry-press`, `--dry-auth`, `--dry-run-irreversible` | off by default. The scan presses those buttons with every write refused (the scanner README says what each one presses). Each one needs write scope (see below) |
| Max pages, Max depth | scan `--max-pages`, `--max-depth` | empty: the scanner's defaults (50 pages, depth 3), shown in the field. Pages must be 1 or more, depth 0 or more, as the scanner wants |
| Explore | adds the explore stage | the scan then writes into `R/scanner/` and seeds the explorer, as in the real-site READMEs |
| Provider, Model | `--provider` (bedrock, openai, anthropic, openai-compatible, claude-code), `--model` of explore and draft | empty: the tool's default (`WEBMCP_FORGE_PROVIDER`, `WEBMCP_FORGE_MODEL`). The keys, and `WEBMCP_FORGE_BASE_URL` for openai-compatible, come from `.env`. An empty Model with no `WEBMCP_FORGE_MODEL` is refused at Start, before the scan (the draft always needs a model); the sentence under Start also names an old name still set (`MANIFEST_CREATOR_MODEL`: rename it to `WEBMCP_FORGE_MODEL`, #594) |
| Explore token budget, Explore minutes | explore `--max-tokens`, `--max-minutes` | empty: the explorer's defaults (8000000 tokens, no time limit). Tokens may be 0 (no limit); minutes must be 1 or more, as the explorer wants |
| Explorer rules | explore `--rule`, one for each line | at most 10 rules of at most 200 characters, each on one line; a rule may not start with `-`. Empty lines and repeats are dropped. The explorer's model follows them, but no code checks them: put a path that must never be opened in Never touch |
| Try plan | adds the try stage (`webmcp-forge-try --plan`) | empty: no try |
| Second try | adds the second try stage (`--allow-writes --allow-write-path '^/__no_write__$'`, into `R/try/approved`) | off by default; needs a try plan. Step 7 of the real-site READMEs: the plan runs again and the loader's "Allow?" question gets "yes", but a write may go only to `/__no_write__`, a path a real site does not have, so every real write is still refused (a site that did answer at `/__no_write__` would get that write). The pattern is fixed in the code: no field changes it |

The Explore group (rules, token budget, minutes) is grey until you tick Explore: without Explore those fields are not sent.

**Write scope.** Allow mutations and the three dry options make the scan press buttons that write (the dry options refuse every write, but the scanner still asks for the owner's write permission). So, as the scanner does, they need `"scope": "write"` in the permission file. The UI checks this when you press Start, before anything runs: a file with read scope (or no `scope`, which means read) gives one sentence under Start, and no stage starts. On localhost without a permission file they are allowed, as in the scanner.

Every field is checked before anything starts. A wrong one comes back as one sentence under the Start button, and nothing runs. No value may start with `-`, so a field can never add an option such as `--allow-writes`. Paths are relative to the folder `webmcp-forge-run ui` was started in, and the stages run there too. Start it in `packages/` (the wrapper does that for you), so paths work as everywhere else in this README and the runs land in `packages/out/runs/`. The page and the line the UI prints at its start name that folder.

Not in the UI (run them from the command line, the real-site READMEs show how): a login (`--login-*`), the replay's `--repair`, a try with another `--allow-write-path`, and `webmcp-forge-golden score`.

### The stages

`R` is the run folder, `out/runs/<site_id>/<run_name>`.

| Stage | Command |
|---|---|
| Run folder | `webmcp-forge-run new <id> --name <run>` |
| Scan (no AI) | `webmcp-forge-scan <url> --site-id <id> [--permission P] [--allow-mutations] [--dry-press] [--dry-auth] [--dry-run-irreversible] [--max-pages N] [--max-depth N] [--never-touch X ...] --out R` (with Explore: `--out R/scanner`) |
| Explore (if ticked) | `webmcp-forge-explore <url> --site-id <id> [--permission P] --seed R/scanner/<id>/site-map.json [--never-send X ...] [--rule TEXT ...] [--provider ..] [--model ..] [--max-tokens N] [--max-minutes N] --out R`, then `webmcp-forge-run collect <id> --name <run> --scanner-site-map R/scanner/<id>/site-map.json` (so the page shows both maps) |
| Draft | `webmcp-forge-draft R/<id>/site-map.json [--permission P] [--provider ..] [--model ..] --out R` |
| Replay (no AI) | `webmcp-forge-replay R/<id>/scan-result.json [--permission P]` (without `--repair`, so no model) |
| Review page | `webmcp-forge-publish review R/<id>/scan-result.json --out R/review/review.html` |
| Try (if a plan is given) | the draft's own manifest is written to `R/try-manifest/<id>.json` (step 6 of the real-site READMEs: nothing is published), then `webmcp-forge-try <id> --manifest R/try-manifest/<id>.json --plan PLAN --site <scheme://host of the URL> [--permission P] --out R/try/first` (never `--allow-writes`) |
| Second try (if ticked) | the same `webmcp-forge-try` command with `--allow-writes --allow-write-path '^/__no_write__$' --out R/try/approved` (step 7 of the real-site READMEs); its log is `R/logs/try-approved.log` |
| Run page | `webmcp-forge-run page R` |

Each stage writes what it prints to `R/logs/<stage>.log`: the command first (`$ uv run ...`), then its output, then `exit code N after 12m 04s` (the time since the stage started; `1h 02m 05s` after one hour), so the time stays in the file after a restart of the UI. A stage that ends with no exit code (its command is not installed or cannot start, or Stop came before its next command started) gets the time on its last line too: `stopped before it started after 1m 05s`. Click a stage on the page to see its log; while the run goes, the page follows the running stage. A long log shows its last 64 KB on the page; the whole log is in the file. The page asks the UI for news once a second and redraws only what changed, so you can select and copy a command while a run goes. The log waits while you have text selected in it, and goes on when you click elsewhere.

**Timers (#591).** Each card shows how long its stage took: live while it runs (`mm:ss`, or `h:mm:ss` after one hour), and the final time when it ended (done, warning, failed or stopped). A stage that was skipped or did not start shows no time. Next to the run's state at the top, `total` is the time of the whole run, live while it goes. The UI server measures the times (`Runner` in `pipeline.py`, with `time.monotonic()`), not the browser, so a reload of the page shows the same times. `/status` sends `seconds` (whole seconds) for the run and for each stage; it is `null` before a stage starts. A tick of the timers does not redraw the cards, so a command you selected stays selected.

How the page looks: a dark theme, or a light one when your system asks for light (`prefers-color-scheme: light`). The settings are in groups (Site, Scan, Model, Explore, Try). Each stage is a card with a colored dot and its state: blue *running* (the dot pulses), green *done*, amber *warning*, red *failed* or *stopped*, grey *waiting* or *skipped*. A card keeps its place and fades to its new color. In the log, the command line (`$ ...`) is blue, `exit code 0` green and any other exit code red. A card can be chosen with the keyboard too (Tab, then Enter). With reduced motion on in your system, nothing fades or pulses. Everything is inside the page: no font or file from another place.

What the states mean:

- Exit code 0: *done*. Any other exit code: *failed*. The stages after it are *skipped*, but the run page is always built, so you see what is there.
- Two exit codes mean the stage wrote its output, so the run goes on, as *warning*: the agent's exit 3 (the draft was written, but validation errors remain; the review page shows them) and `webmcp-forge-try`'s exit 1 in both tries (a tool failed or was skipped; the try report says which).
- **Stop** (or Ctrl+C in the terminal of `webmcp-forge-run ui`) ends the running stage and every process it started (Chrome, npx, ...), marks it *stopped* and skips the rest. The run page is still built (Stop never cuts it; it takes about a second). *Stopped* means the stage was still running when Stop came, whatever exit code it then ended with; a stage that had already ended by itself keeps its own state.
  - On Linux and Mac, Stop sends Ctrl+C (`SIGINT`) to the stage's process group, so the explorer stops the way it does in a terminal (it closes its recorder and Chrome). It waits up to 10 seconds for the whole group to end, then kills what is left.
  - On Windows a program cannot send Ctrl+C to one child alone, so the Stop button kills the stage's process tree at once (`taskkill /T /F`). The explorer's step in progress is lost and its video may be cut, but its state is saved after every step (`explorer-state.sqlite`): a stopped explore can go on from the command line with `webmcp-forge-explore ... --resume` and the same options, from its last saved step. (`taskkill` finds the children through the stage's first process; if that one had just ended by itself, a child it left behind is not found.)
  - Ctrl+C in the terminal of `webmcp-forge-run ui` stops the UI too. On Windows the stage shares that terminal, so it gets the Ctrl+C itself and stops the way it does in a terminal; the UI starts no new stage, gives it 15 seconds, and only then kills what is left. On Linux and Mac it is stopped as with the Stop button.

**The try plan's tool names.** A plan from an earlier run uses that run's tool names, and a new draft may name its tools differently. The UI runs the plan as given: `webmcp-forge-try` skips a tool the manifest does not have, and its report says so. Fix the plan, run the try again from the command line (`--out R/try/second`), then `webmcp-forge-run page R`.

### Safety

- It listens on 127.0.0.1 only, and it answers only a request addressed to `127.0.0.1:<port>` or `localhost:<port>` (on port 80 also `127.0.0.1` and `localhost`, since a browser leaves out that port). A web page on another name gets 403, so DNS rebinding cannot reach it.
- Start and Stop need an `Origin` that is the UI itself (`http://` and one of those names) and a JSON body, so another web page you visit cannot start a run (403, or 415 for a form post). The UI page has a strict Content-Security-Policy: only its own script and style (by hash), it talks only to its own server, and no other page may put it in a frame.
- One run at a time: a second Start while a run goes gets 409.
- It adds no stage logic and no option beyond the settings: never `--approve`, `--repair` or `--resume`. The only `--allow-writes` is the second try's, always with the fixed `--allow-write-path '^/__no_write__$'`, so every real write is still refused. The commands keep all their own checks (permission file, `never_touch`, no writes without `--allow-writes`).
- It serves the files of the runs folder read only, at `/runs/...` (the link to `run.html`, and from there the review page and the try reports), with `Content-Security-Policy: sandbox allow-scripts allow-downloads`. Their text comes from a scanned site and from a model, so a script in them runs without any access to the UI. A path outside the runs folder gets 404.
- The state of a run lives in the UI process. After a restart the page starts empty; the run folder and its logs stay.

`webmcp-forge-run ui` exits with 0 after Ctrl+C, and with 2 when it cannot use the port (`webmcp-forge-run: cannot listen on 127.0.0.1:8400 (...)`: another program, or a second UI, uses it; pick another with `--port`).

## The run folder

```
out/runs/<site_id>/<run_name>/
  run.html                 the one page
  run.json                 for machines: every file, where it was copied from, when, its sha256
  scan/site-map.json       (+ scan/scanner-site-map.json when an explorer's map was merged with a scanner's)
  draft/scan-result.json   (+ draft/scan-result.original.json, the agent's untouched copy)
  review/review.html
  manifest/<site_id>.json
  try/<try_run_name>/      a whole webmcp-forge-try folder: report.html, try.json, shots/, video/, trace.zip
out/runs/index.html        every run, newest first, one line each
```

`run.json` has `site_id`, `run_name`, `created`, `updated`, a `summary` line, `code_version`, `code_history`, and `files`: each with `path`, `kind` (`file` or `folder`), `sha256` (of the file, or of `try.json` for a try folder), `copied_from` (an absolute path, or null if the stage wrote it there) and `copied_at`.

**Which code made the run.** `new`, `collect` and `page` write `code_version` into `run.json`: `commit`, `branch`, `dirty`, `behind_main` and `status` (`ok`, `behind` or `unknown`). It is the git checkout that `webmcp-forge-run` itself runs from, so a run made with an old checkout shows it (Lakeside run 1 ran 8 commits behind and missed two fixes). Example: `commit e652d9c on main, 8 commits behind origin/main (as of the last fetch)`. The stages stamp their own output too (#341): the scanner `scan.code`, the explorer `scan.explorer.code`, the agent the draft's `scan.code`. The Scan and Draft boxes show them (`code: aaaaaaa (scanner), ccccccc (explorer, tracked files changed)`; `changes unknown` when git could not tell). The stages are compared with each other, not with the checkout that builds the page (it may have moved on with a `git pull`): when they did not all run from the same code (another commit, an unknown one, or changed or unknown tracked files in one of them), the code lines are highlighted and the page says `Mixed code across stages: aaaaaaa (scanner), ccccccc (explorer, tracked files changed), aaaaaaa (agent).` The header's own "Mixed code" note is something else: `webmcp-forge-run` itself collected or built the run from more than one commit (`code_history`) A file from before #341 has no stamp and shows no code line. `code_version` takes its commit and tracked changes from the same `webmcp_forge_schema.code_stamp`.

- *Behind* uses the local `origin/main` ref only: no network call. If you have not run `git fetch` lately, the number is old. `git fetch` first for a true answer.
- *dirty* counts changes to tracked files only (untracked files are ignored, so `out/` never triggers it).
- No git, not a checkout, a shallow clone (its history is cut, so the count would be wrong), no `origin/main` ref, or a git command that fails or times out: `status` is `unknown` and nothing fails. A worktree works like any checkout.
- Every `new`, `collect` and `page` refreshes `code_version` (the last one wins). `code_history` is a short list of `{commit, seen_at}` that gains an entry only when the commit changes. More than one commit in it means the stages came from different code, and the page shows a "Mixed code" note.
- When `status` is `behind`, the command prints `webmcp-forge-run: warning: ...` on stderr (exit code stays 0). It prints nothing for `unknown`.

All links on the pages are relative, so you can move the folder or zip it and the pages still work. The default `--out-root` is `out/runs` (relative to the folder where you run the command, which is `packages/`). `out/` is never committed: the pages hold data from the scanned site.

## What is on the page

**The stage line.** Five boxes, left to right. Each is *present* or *missing*. A missing box shows the exact command that makes it. A present box shows facts taken from the files only:

| Box | What it says |
|---|---|
| 1. Scan | explorer or scanner, and the counts of pages, forms, actions and requests (and steps and flows for the explorer); the counts of a merged scanner map; and, in yellow, the explorer tasks that were planned but never ran (`not_explored` entries with reason `task_not_run`, #333): "3 explorer tasks never ran", shown open, one line per task with its goal, the stop reason and its start page (#340). The same task listed twice is shown once. The explorer keeps the `not_explored` list of a `--seed` map, so tasks a seed run never ran are listed too. A map with explorer meta (`scan.explorer`) or unrun tasks is labelled explorer, also when it has no steps or flows yet |
| 2. Draft | the number of tools by kind (`api_call`, `declarative_form`, `dom_simulation`) and how many review notes there are |
| 3. Review | the publisher's flags: how many tools need a check, how many `publish` would refuse, how many ask the visitor, change data, only read; and a link to `review.html` |
| 4. Published | the number of tools in the manifest, and the tools that are in the draft but not in the manifest |
| 5. Try | every try run, newest first: ok / failed / skipped, a link to its `report.html`, and the `playwright show-trace` command |

The review numbers are computed by the publisher's own code (`webmcp_forge_publish.review.load_draft`), not by a second copy of its rules.

**One row per tool.** Joined by tool name across the draft, the manifest and the try runs. Left to right:

- *Scan*: what the tool's `evidence` points to, looked up in the site map: pages (route), forms, actions, and requests (method and path). An id that the site map does not have is shown in red as missing.
- *Draft*: kind, short description, consequential or not, confidence, review notes.
- *Review*: the flags (`problem`, `asks`, `writes`, `read`, `login`, `low`, `no_evidence`, `note`, `loader_asks`) and the reasons publish would refuse it.
- *Published*: yes or no.
- *Try*: for each try run, the status, the short answer and a link to the tool's card in `report.html` (the cards have the anchors `#tool-<n>`).

A tool that is only in the manifest or only in a try run still gets a row. The first stage where the chain breaks is written under the tool name: not in the draft, evidence not in the site map, publish would refuse it, in the draft but not published, published but failed in try, published but not tried. Filter buttons: All, Failed in try, Not published, Review problems, Chain broken.

**The code line.** Under the title: the commit, the branch, how far behind `origin/main`, and the "Mixed code" note (see "Which code made the run"). It is highlighted when the checkout is behind, unknown or mixed. `index.html` has a Code column with the commit words (the "Mixed code" note is on the run page only).

**Safety.** The text on the page comes from a scanned site and from a model, so every piece is escaped. The page has a Content-Security-Policy that allows nothing from the network and no outside file (its own style and filter script run by hash). It has no images. A test checks this.

`index.html` shows one line per run: site, run name, date (UTC) and the stage line in short, for example `scan ok, draft 21 tools, published 21, try 16 ok / 9 failed` (`scan ok (3 tasks not run)` when explorer tasks never ran). The index reads the line each run saved when its page was last built, so an older run shows a new part of the line only after `webmcp-forge-run page <run_dir>`. It is rewritten every time a run page is built.

## Exit codes

| Code | Meaning | What to do |
|---|---|---|
| 0 | Done. The last line is the path of `run.html` (for `new`: `made <folder>`) | Open the page |
| 2 | Bad input. The message starts with `webmcp-forge-run:`. Nothing was written | Read the message: a path that does not exist, a file that is not valid JSON, a `--try` folder with no `try.json`, a site id or run name with bad characters, or, for `page`, a folder that does not exist or has no `run.json` (make it with `webmcp-forge-run new` first) |

(`argparse` itself also exits with 2 on a wrong option; `--help` shows the options.) A disk error while writing is reported as `webmcp-forge-run: cannot write (...)` with exit code 2. For `webmcp-forge-run ui`, see the end of "The web UI".

## Common mistakes

- **Relative paths are relative to `packages/`.** Run the commands from there. If `out/runs/...` ends up somewhere else, you ran from another folder.
- **Windows paths with spaces need quotes**: `--draft "D:\My Files\scan-result.json"`.
- **`out/` is never committed.** Do not `git add` a run folder.
- **`collect` copies and never moves.** Your originals stay where they are. To start clean, delete the run folder (it is only copies), or use a new `--name`.
- **`review` and `publish` want `site-map.json` next to the draft.** After `collect` it is not (it is in `scan/`, the draft is in `draft/`). Make the review and the manifest before you collect, or use Way 2.
- **`webmcp-forge-publish review --out` and `publish --manifest-dir` need an existing folder.** `webmcp-forge-run new` makes them.
- **The run name is the folder name.** Do not rename the folder by hand: the index skips a folder whose name no longer matches its `run.json`.
- **A "missing" box is not an error.** It means that stage's file is not in the folder yet. Run the command it shows, or collect the file.

## The files in `src/webmcp_forge_run/`

| File | What it does |
|---|---|
| `cli.py` | The `webmcp-forge-run` command: `new`, `collect`, `page`, `ui`; the exit codes |
| `pipeline.py` | For `ui`: `parse_settings` (checks every field), `plan_stages` (the command of each stage, from the settings), `command_text` (the command as a person types it), and `Runner` (starts each command as a child process, writes `logs/<stage>.log`, reads the exit code, measures the time of each stage and of the run, Stop with `kill_tree`) |
| `ui.py` | For `ui`: the local server on 127.0.0.1 (the Host and Origin checks, Start, Stop, the status and the logs, the run files at `/runs/...` in a sandbox) and the page with its script and style |
| `layout.py` | The fixed file names, name checks, where each file is looked for (the fixed layout first, then `<site_id>/`), JSON reading, sha256 |
| `collect.py` | `collect` (check everything, then copy), `new_run`, and `refresh_run_json` (writes `run.json`) |
| `model.py` | Turns the folder into plain data: one box per stage, one row per tool, the break marker, the stage line. Uses the publisher's `load_draft` for the flags |
| `page.py` | Turns that data into `run.html` and `index.html` (escaping, the Content-Security-Policy, the filter script) |
| `code_version.py` | The git commit of the checkout, tracked changes, and commits behind the local `origin/main`; never raises, never uses the network |
| `build.py` | `build_page` (run.json, run.html, index.html) and `build_index` |

It depends on `webmcp-forge-schema` and `webmcp-forge-publish` (for the review flags and a few page helpers). It never imports the scanner, the agent, the explorer or the drift check: their files are read as plain JSON, and `ui` starts them as commands (the program next to this Python, in the workspace's `.venv`).

## Test it

```
uv run pytest run -q
```

The tests (`tests/test_webmcp_forge_run.py`; the file name must stay unique in the workspace, `conftest.py` and `runs_support.py` hold the fixtures) are fast and need no browser: they build runs from the schema's restful-booker examples and a fake try folder. They check: `collect` copies and never touches the originals, `run.json`, a second collect adding a try run, bad input writing nothing, the stage boxes and missing-stage commands, the explorer tasks that never ran in the scan box and the stage line, each stage's code stamp and the mixed-stages note (also after the checkout moved on, and for an unknown stage), the join by tool name, evidence ids missing from the site map, hostile text being escaped, no network loads, every link pointing at a real file, the index, and the exit codes. The link to a try card relies on the `id="tool-<n>"` anchors of `webmcp_forge_drift.try_report`; a drift test checks them.

The test servers stop at once (`poll_interval=0.01`, see [../README.md](../README.md), "A test server stops at once").

The UI's tests (`tests/test_run_ui.py`, about 6 s, no browser, no model, no network) use tiny `python -c` commands as stages and call the server with `http.client` on 127.0.0.1. They check:

- every bad field is refused (a URL or a value that starts with `-`, a URL with a password, a bad site id, run name or never-touch path, a missing file, a negative number, explore minutes of 0), and an existing run name is refused;
- each setting goes to the flag of the README steps (the dry options, the scan limits, the explorer rules, the second try), and no combination ever adds `--approve`, `--repair` or `--resume`; `--allow-writes` comes only with the second try, always with `--allow-write-path '^/__no_write__$'`; Allow mutations and the dry options are refused before anything runs when the permission file has read scope; the try manifest is the draft's own;
- the command shown is quoted the same for bash and PowerShell, and an argument no quoting fits is marked;
- the runner writes each stage's log; a failed stage skips the rest but the page is built; exit 3 of the draft is a warning; a command that is not installed fails its stage;
- the times (#591, with a fake clock): live while a stage runs, fixed when it ended, none for a skipped stage, the whole run's total, and the `exit code N after ...` line (also after one hour);
- Stop ends the stage and a process it started (the test fails if only the first process is killed); Stop never cuts the run page; a stage that ended by itself just before Stop stays done, while its process group is still signalled; a stage cut by Stop is *stopped* even when it exits 0; after Ctrl+C a stage that ends by itself within the grace time is not killed (these use a stand-in process the test holds and releases, so they never depend on timing);
- the server answers only its own Host (and the port-80 names), Start needs its own Origin and JSON, one run at a time, the page has its strict policy (and nothing in it the policy would block: no `style=`, no `url(`), has every field, the two themes and the reduced-motion rule, and names its folder, the run page is linked and served in a sandbox, nothing outside the runs folder is served; and `ui` exits 2 on a port in use.

The page's script has no test of its own; check it in a browser after a change (start a run against a site that is down: the stages, the log, the link, the timers and a kept text selection).

## Change it

- A new fact in a stage box: add it in `model.py` (`_scan`, `_draft_and_review`, `_published`, `_tries`) and show it in `page.py` (`_box`). Take it from a file; never guess.
- A new filter: add its tag to `row["filters"]` in `model.py` and a button to `FILTERS` in `page.py`.
- If you change the page's script or style, the Content-Security-Policy follows by itself (it is a hash of the text).
- If a tool's try card changes its anchor, change the link in `page.py` (`_try_cell`) and the drift test together.
- A new setting in the UI: a field in `BODY` (`ui.py`), its check in `parse_settings` and its flag in `plan_stages` (`pipeline.py`), a test in `tests/test_run_ui.py`, and a row in "The settings" above. A value given to a command must never start with `-`.
- A stage command changed its options or its output folder: change `plan_stages` and the stage table above together.

## Planned, not built

- In the UI: a login, a pause before the try to fix the plan's tool names, and the golden score.
- The golden score (`webmcp-forge-golden`) and the drift report (`webmcp-forge-drift`) as extra boxes on the page.
