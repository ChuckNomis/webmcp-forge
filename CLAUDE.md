# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Current state

WebMCP Forge turns a website into a draft set of WebMCP tools. It is open source (Apache-2.0); this repo is the public
one. WebMCP is the browser technology it uses (`document.modelContext`). The test sites, their answer keys, the golden
scorer and the bench live in a separate private repo (`webmcp-forge-testbed`); nothing here may import them or link
to them, and `packages/repo-tests` fails if a path into the private test sites or an `.il` host that is not on its short list comes in.
The list of real-site names that must not come back is in the testbed (its `packages/repo-tests` reads the files of this checkout):
never write such a name here. Use an invented name and an `example.com` host.
The testbed installs the packages of this checkout (editable, from the folder next to it) and loads the fixtures of
`packages/conftest.py` and `packages/loader-tests/tests/conftest.py` by path, so a change to a command, to
`webmcp_forge_publish.paths` or to those fixtures can break it: its nightly CI runs against this repo's `main`.

The design of the open-source form: the runtime (`loader/`) and `tools.json` are hosted by the site owner (no CDN, no
signing): `webmcp-forge-publish export` writes the folder and its deploy manual. Agent mode: the skill `skills/webmcp-forge/SKILL.md` lets a person's own coding agent do the model's work with `webmcp-forge-draft prompt|site|finish` (no key; `drafter/src/webmcp_forge_drafter/agent_mode.py`). The skill first asks the person who writes the draft (the agent, or a model they name with their key) and whether to run the explorer on a model they name. Keep the skill true when a command it names changes (`drafter/tests/test_agent_mode.py` runs each of its draft commands, with a scripted model in place of every model).

The code lives in `packages/`, a `uv` workspace (Python 3.14):

- `packages/schema/` (`webmcp-forge-schema`) — the JSON Schema contracts (`site-map`, `scan-result`, `manifest`), examples and `validate_doc`.
- `packages/scanner/` (`webmcp-forge-scanner`) — a Playwright crawler. No AI. Writes `site-map.json`. CLI: `webmcp-forge-scan`.
- `packages/drafter/` (`webmcp-forge-drafter`) — a LangChain agent on Bedrock, OpenAI, Anthropic, an OpenAI-compatible server or Claude Code (`--provider`, `--base-url`; `make_llm` in `drafter/src/webmcp_forge_drafter/cli.py` makes the model for draft, explore and replay). CLI: `webmcp-forge-draft`. Reads `site-map.json` through read-only tools, writes a draft `scan-result.json`, then a deterministic validator checks it.
- `packages/explorer/` (`webmcp-forge-explorer`) — scans a site by using it in a Chrome of its own (LangGraph agent). CLI: `webmcp-forge-explore`, `webmcp-forge-replay`.
- `packages/publish/` (`webmcp-forge-publish`) — `review` (one static HTML page for a person), `publish` (check a reviewed draft, write its manifest with `--approve`), `export` (the same checks, then the folder a site owner hosts: runtime, `tools.json`, `tools.md`, `DEPLOY.md`), `serve`, `build-loader`.
- `packages/drift/` (`webmcp-forge-drift`) — `check` (the drift check of a manifest, never writes) and `webmcp-forge-try` (run the tools of a plan and show what they did).
- `packages/run/` (`webmcp-forge-run`) — one folder and one page for a whole run, and a local web page (`ui`) that starts one.
- `packages/loader-tests/` — Playwright tests for the runtime `loader/webmcp-forge-loader.js` on a tiny local site with a stub `document.modelContext`.
- `packages/repo-tests/` — the guard of the public repo (no private path, no `.il` host outside a short list, no dead README link, the license).
- `loader/` — the runtime. Change its source in `loader/src/` (19 parts, one scope), then run `uv run webmcp-forge-publish build-loader`; commit both.
- `webmcp-forge.ps1`, `webmcp-forge.cmd`, `webmcp-forge` (and the short names `wmf*`) — the wrapper that runs every tool from `packages/`; its guide is `WEBMCP_FORGE.md`, its tests `packages/wrapper-tests/`.

How they relate: `scanner` (or `explorer`) -> `site-map.json` -> `webmcp-forge-draft` -> `scan-result.json` (draft) -> human review -> `webmcp-forge-publish export` -> the export folder -> the owner's own site.

## Commands

Windows shortcut: the wrapper `webmcp-forge` at the repo root (`.\webmcp-forge` in PowerShell, `webmcp-forge` in cmd, `./webmcp-forge` in Git Bash) runs every command below from `packages/` with UTF-8 on, `.env` loaded for `explore`, `draft`, `replay --repair` and `run ui`, and `MSYS_NO_PATHCONV=1` in Git Bash. The short name `wmf` works the same way. Short names: `setup`, `scan`, `explore`, `draft`, `replay`, `review`, `publish`, `export`, `serve`, `build-loader`, `drift`, `try`, `run`, `test` (fast tests), `help`. The rest of the line is passed unchanged; the wrapper never adds a flag. A new `[project.scripts]` command needs a short name in `webmcp-forge.ps1` and `webmcp-forge` (`packages/wrapper-tests` fails otherwise). Paths stay relative to `packages/`. Tests: `uv run pytest wrapper-tests -q`. How to use it, step by step: `WEBMCP_FORGE.md` at the repo root.

Run from `packages/`:

- `uv sync` — install everything.
- `uv run playwright install chromium` — one-time browser download for the scanner.
- `uv run pytest -q` — all tests (the browser tests take about an hour).
- `uv run pytest -m "not browser" -q` — fast tests only, no browser.
- `uv run pytest explorer -q` — the explorer's tests (browser tests included, about 110 s). `uv run pytest scanner explorer -m browser -q` runs both browser suites in one process on the shared Chromium. Its browser tests are in the nightly CI job.
- `uv run webmcp-forge-scan http://localhost:3003 --site-id restful-booker-local [--allow-mutations] [--never-touch PATH ...]` — scan a site into `out/<site_id>/site-map.json`. `--never-touch` adds a path to the permission file's `never_touch` list (it never removes one).
- `uv run webmcp-forge-scan --rescan out/<site_id>/scan-result.json [--only r1,r2] [--site-map P] [--allow-mutations] [--permission FILE]` — run the draft's `rescan_requests` (#56) and merge what they find into its site map in place (same ids; the old one kept as `site-map.before-rescan.json`), then run the drafter again. Every check runs before any network access. Exit 0 done (skips too), 2 bad input or a list for another site map, 3 site not reachable, 4 merged map invalid. See `packages/scanner/README.md`, "Rescan requests".
- `uv run webmcp-forge-draft out/<site_id>/site-map.json [--model ID] [--provider P] [--base-url URL] [--resume]` — (`--resume`, #18: continue a stopped `--flow units` run from `draft-progress.jsonl`, only the missing units; exit 2 when the site map, permission record, model or code changed) needs a model (`--model` or `WEBMCP_FORGE_MODEL`) and a provider (`--provider` or `WEBMCP_FORGE_PROVIDER`): `bedrock` (default, AWS sign-in, `eu-north-1`), `openai` (`OPENAI_API_KEY`), `anthropic` (`ANTHROPIC_API_KEY`), or `openai-compatible` (`--base-url` or `WEBMCP_FORGE_BASE_URL`, key `WEBMCP_FORGE_API_KEY`, never `OPENAI_API_KEY`), or `claude-code` (no key: one `claude -p` call per model step on the person's sign-in, `drafter/src/webmcp_forge_drafter/claude_code.py`).
- `uv run webmcp-forge-explore <url> --site-id ID [--model ID] [--provider P] [--base-url URL] [--permission FILE] [--seed SITE_MAP] [--rescan SCAN_RESULT] [--resume] [--max-tokens N] [--max-minutes N] [--login-url URL --login-user NAME] [--out DIR]` — explore a site in a Chrome of its own (needs `npx` for chrome-devtools-mcp and model access like the agent) into `out/<site_id>/site-map.json`. `--rescan` runs only the draft's experiments (rescan requests of kind `explore`, #375), one task each, 15 steps each. A host other than localhost needs `--permission`. `--max-tokens` defaults to 8000000 (`0` = no limit); the budget is printed at the start. Exit 0 finished (a budget stop too), 1 agent failed or Ctrl+C, 2 bad input (nothing written), 4 Chrome, DevTools MCP or recorder could not start, 5 the login failed (localhost only; the password comes from `WEBMCP_FORGE_LOGIN_PASSWORD`). Full options: `packages/explorer/README.md`.
- `uv run webmcp-forge-replay out/<site_id>/scan-result.json [--site URL] [--permission FILE] [--settle-ms N] [--repair 1|2 --model ID --provider P [--base-url URL]]` — replay each safe `dom_simulation` tool of a draft through the real loader (writes can not leave the tab; each page waits `--settle-ms`, default 1000, before the call, #529) and add one `review_notes` line per tool (passed / failed / not verified / not replayed); then write the check of every tool to the draft's `checks` (#374: two calls of a plain GET, or of a POST the permission file lists in `read_posts` (#484), with two inputs from the scan, two replays of a safe DOM tool on two new page loads; `passed`, `failed` or `not checked` with the reason). Tools are never removed; `webmcp-forge-publish` refuses a tool whose check failed. With `--repair N` (#486) the failed checks are sorted: a wrong selector, input or path goes to the agent (`webmcp_forge_drafter.repair`, only those tools, never a browser), an element not on the page or a selector that changes between loads becomes a rescan request of kind `explore`; then the whole draft is replayed again, at most 2 rounds; it needs the site map next to the draft and a model. Exit 0 done, 1 the agent failed, 2 bad input or no permission. See `packages/explorer/README.md`.
- `uv run webmcp-forge-publish review [PATH ...] [--out FILE]` — build `out/review.html` from every draft under `out/` (or the paths given): each tool, the same checks as publish, and a "Check these" list. Open it in a browser. Exit 0 written, 2 bad input.
- `uv run webmcp-forge-publish publish out/<site_id>/scan-result.json [--preview] [--approve]` — check a reviewed draft again and print the summary; with `--approve` write its manifest to `manifests/<site_id>.json` (`--preview`, #319: `"preview": true`, so only visitors who open a page with `?webmcp-forge=preview` or have the cookie `webmcp_forge_preview=1` get the tools; publish again without it for everyone). Exit 0 published, 2 bad input, 3 refused by a check, 4 not approved (nothing written). `uv run webmcp-forge-publish serve` serves the manifests and the loader on `http://127.0.0.1:8300/`.
- `uv run webmcp-forge-publish export out/<site_id>/scan-result.json [--site-map P] [--allow-no-site-map] [--out DIR] [--preview] [--expect-sha256 HEX] [--approve]` — the same checks as `publish`; with `--approve` write `out/<site_id>/export/` (an older export there is replaced whole): `webmcp-forge/` (the small first file `webmcp-forge.js` with the full runtime's name and sha384 hash filled in, the runtime `webmcp-forge-loader.v<LOADER_VERSION>.js`, `tools.json`), `tools.md` (each tool, its pages, its risk) and `DEPLOY.md` (the tag `<script src="/webmcp-forge/webmcp-forge.js" data-site-id="ID" data-tools="tools.json" defer>`, steps for a developer, WordPress, Wix, Shopify, CSP, preview, turn off). Refuses a runtime that is not the build of `loader/src/`. Exit 0 written, 2 bad input, 3 refused by a check, 4 not approved (nothing written).
- `uv run webmcp-forge-publish build-loader [--src DIR] [--out FILE] [--check]` — build `loader/webmcp-forge-loader.js` from the `*.js` files of `loader/src/` in name order, with each comment-only line removed and nothing else changed (#719); it reads each file the way JavaScript does to know which lines are only a comment, and refuses what it cannot be sure of (a template string, block comment, string or regular expression open at a line end; U+2028/U+2029). `--check` writes nothing. Exit 0 written or up to date, 1 `--check` found a stale built file, 2 bad input.
- `uv run webmcp-forge-drift check <site_id> --manifest PATH_OR_URL --site URL [--drift-file FILE] [--permission FILE] [--loader PATH_OR_URL] [--out DIR]` — open the site with the real loader and the manifest; call each plain read tool once with its saved sample (from the drift file); count what the selectors of each form and DOM tool match; never call or submit anything that writes (the browser also refuses every request that is not GET, HEAD or OPTIONS). Prints a summary and writes `out/drift/<site_id>/drift-report.json` and `.txt`. A site other than localhost needs `--permission` (or a `permission` in the drift file). Exit 0 nothing broken, 1 drift (a tool is broken), 2 bad input (nothing written), 3 the check could not run. `uv run webmcp-forge-drift browser-check` starts the browser as the check does. Tests: `uv run pytest drift -m "not browser" -q` (fast) and `uv run pytest drift -m browser -q` (about 30 s). Full options: `packages/drift/README.md`.
- `uv run webmcp-forge-try <site_id> --manifest PATH_OR_URL --plan PLAN.json [--site URL] [--permission FILE] [--loader PATH_OR_URL] [--out DIR] [--allow-writes] [--allow-write-path REGEX] [--no-approval] [--dry-run] [--watch] [--slow-ms N] [--step] [--trace snapshots|full|off] [--drift-file FILE]` — check the plan against the manifest (a page that does not fit a tool's `available_on`, an unknown tool: that entry is skipped), then run exactly the tools of a plan file (`[{"tool", "page", "args", "note", "cleanup"}]`, example `drift/examples/golden-fork-local.try-plan.json`) through the real loader and show what they did. Writes `out/try/<site_id>/<timestamp>/report.html` (per tool: what the tool is, answer, requests in three lists, what changed on the page, screenshots before and after with the changes boxed in red), `try.json`, `shots/`, `video/` and `trace.zip` (`uv run playwright show-trace <path>`). `--watch` opens a visible browser with a panel and red boxes, `--step` waits before each tool, `--dry-run` opens nothing. Writes are refused unless `--allow-writes` (a POST the permission file lists in `read_posts` is a read, and every redirect hop is checked again, #386) and never go to checkout, contact, account, sign-up, newsletter, payment or chat places (nor to orders on a real site); a site other than localhost needs `--permission`. Exit 0 every tool ok, 1 a tool failed, 2 bad input, 3 could not run. See the "Watching tools run" section of `packages/drift/README.md`.
- `uv run webmcp-forge-run collect <site_id> [--name NAME] [--site-map P] [--scanner-site-map P] [--draft P] [--review P] [--manifest P] [--try DIR ...] [--out-root DIR]` — copy the files given into `out/runs/<site_id>/<name>/` (layout: `scan/site-map.json`, `draft/scan-result.json`, `review/review.html`, `manifest/<site_id>.json`, `try/<try_run>/`), write `run.json`, build `run.html` and `out/runs/index.html`, and print `wrote .../run.html`. Copies only; a second `collect` into the same run adds or replaces only the files given (so a second `--try` can be added later). `uv run webmcp-forge-run page <run_dir>` builds the page again from a folder (also one the stages wrote into with `--out`); `uv run webmcp-forge-run new <site_id> [--name NAME]` makes an empty run folder with `review/`, `manifest/` and `try/`. Exit 0 done, 2 bad input (nothing written). `uv run webmcp-forge-run ui [--port 8400] [--out-root DIR]` (`.\webmcp-forge run ui` loads `.env`) serves `http://127.0.0.1:8400/`: type a URL and the settings (site id, run name, permission file, never touch, allow mutations, the dry options `--dry-press`, `--dry-auth`, `--dry-run-irreversible` (these and allow mutations need write scope, checked before anything runs), max pages, max depth, explore, provider, model, explorer rules, explore token and time budgets, try plan, second try), press Start, and each stage runs as its own command with its log in `R/logs/<stage>.log`; a failed stage skips the rest, the run page is always built; Stop kills the running stage's process tree. Exit 0 after Ctrl+C, 2 port in use. Tests: `uv run pytest run -q`. Full steps: `packages/run/README.md`.
- CI (`.github/workflows/loader-tests.yaml`): fast tests and `node --check` on every push (not on pull requests for now); browser tests nightly (03:00 UTC) and on manual dispatch (the nightly browser job includes the explorer's and the drift check's browser tests).
- `uv run pytest loader-tests -m browser -q` — the loader's browser tests (about 12 min; they load the built file, so run `build-loader` after a change in `loader/src/`); `node --check ../loader/webmcp-forge-loader.js` checks its syntax.
- `uv run pytest scanner explorer loader-tests publish drift -m browser -q` — every browser suite in one process (locally about 61 min on 2026-12-01: scanner 43, loader-tests 12, explorer 5, drift about 40 s, publish a few seconds). They share one Chromium, `playwright_browser` in `packages/conftest.py` (one sync Playwright per thread); new browser fixtures must reuse it, not call `sync_playwright()`.

Never commit anything under `out/`.

## Test on a real site

Test a real site only from the private repo `webmcp-forge-testbed`. Never write its name, URL, paths or answers here:
not in a file, a branch name, a commit message, an issue or a pull request.

The private repo has no copy of this code. It uses the folder `webmcp-forge` that is next to it, so it tests the
commit that is checked out **in that folder**. A change in another worktree is not tested until you do one of these steps:

- **The change is merged:** `git -C ../webmcp-forge switch main`, then `git -C ../webmcp-forge pull`.
- **The change is on a local branch:** `git -C ../webmcp-forge switch --detach <branch>`. After the test, switch back to `main`.

Run them from the root of the private repo. Its `CLAUDE.md`, "Before a test: get the latest code", has all the steps.

## Documentation rule: every feature updates its own README

Every part of `packages/` has a README that explains **what that part does and how**. A feature is not finished until the README of the part it changed says so.

The READMEs:

| Part | README |
|---|---|
| The whole workspace (flow, quick start, safety list) | `packages/README.md` |
| Contracts, examples, validator | `packages/schema/README.md` |
| Scanner | `packages/scanner/README.md` |
| Drafter (`webmcp-forge-draft`) | `packages/drafter/README.md` |
| Loader tests (and the loader they test) | `packages/loader-tests/README.md` |
| Publisher (`webmcp-forge-publish`) | `packages/publish/README.md` |
| Explorer (`webmcp-forge-explore`) | `packages/explorer/README.md` |
| Drift check (`webmcp-forge-drift`) | `packages/drift/README.md` |
| Run folder and page (`webmcp-forge-run`) | `packages/run/README.md` |
| The `webmcp-forge` wrapper (repo root) | `WEBMCP_FORGE.md` |

Rules, in the same change as the code (not "later"):

1. **Update the README of the part you changed.** Example: you add prompt caching to the drafter, so `drafter/README.md` gets a "Prompt caching" section with what it does, how to turn it off, and what it reports. A new CLI option, exit code, output field, safety rule, validator check or tool goes in that README.
2. **Keep each README complete.** It must still explain everything that part does and how: what it is for, how to run it, what it reads and writes, what each file in `src/` is for, how to test it, and how to change it. If you find something missing, add it.
3. **A change that crosses parts updates every README it touches.** Example: a new schema field updates `schema/README.md` **and** the README of the scanner or drafter that writes it.
4. **New part = new README.** A new package or subfolder under `packages/` gets its own README, and a row in `packages/README.md`.
5. **Also update the plan and the top-level README** (the plan of the change, when there is one, and `README.md`) when the change alters behaviour described there. The root README stays short: a new part gets one row in its table, the detail goes in the part's own README.
6. **Check the README is true.** Run the commands and flags you documented, or at least `--help`. Do not document something that was not built; mark ideas as "planned".
7. **Say so in the commit.** Put the README change in the same commit as the feature, and mention it in the message.

Write READMEs in plain words (the same rules as "How to communicate with the user" below): a short example first, then the detail.

## How to communicate with the user

The user is a junior engineer. Explain things in simple, plain terms:

- Use everyday words and short sentences. Avoid jargon, or explain it the first time it appears.
- Lead with a concrete example or a short story before the technical detail.
- Say what a thing is and why it matters, not just its name.
- When a design choice has trade-offs, state them as "good / bad" in one line each.
- Keep answers short unless the user asks for depth.
