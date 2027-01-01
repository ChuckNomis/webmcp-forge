# `webmcp-forge`: every tool of the project in one command (Windows)

Short story: on Windows, scanning a site used to mean `cd packages`, turning on UTF-8,
loading `.env`, and (in Git Bash) setting `MSYS_NO_PATHCONV=1`, before `uv run webmcp-forge-scan ...`.
Forget one step and the command fails. `webmcp-forge` does those steps for you:

```
.\webmcp-forge scan https://www.demostore.example.com --site-id demostore --permission ../my-site/permission.json
```

## 1. How to call it

Always from the repo root (the folder with `webmcp-forge.cmd` in it):

| Your terminal | Type |
|---|---|
| PowerShell | `.\webmcp-forge <name> ...` |
| cmd | `webmcp-forge <name> ...` |
| Git Bash | `./webmcp-forge <name> ...` |

Optional: add the repo root to your PATH, then `webmcp-forge` works from any folder.

(The three files are `webmcp-forge.ps1`, `webmcp-forge.cmd` and `webmcp-forge`. The `.cmd` starts the `.ps1` with
`-ExecutionPolicy Bypass` for that one run; no setting of your machine changes. The Git Bash file sets
`MSYS_NO_PATHCONV=1` itself, so `/contact` stays a path.)

## 2. First time on a new machine

```
.\webmcp-forge setup        # installs the project's packages and the Chromium browser (needs uv)
.\webmcp-forge test         # the fast tests; ends with "... passed"
.\webmcp-forge help         # the list of names
```

No `uv`? `webmcp-forge` stops with exit 3 and prints how to install it. It never installs anything
by itself (only `setup` does, and only when you call it).

## 3. The names

| Name | What it runs | Costs money? |
|---|---|---|
| `scan` | `webmcp-forge-scan`: read a site into a site map | no |
| `explore` | `webmcp-forge-explore`: use a site in Chrome with a model | **yes** |
| `draft` | `webmcp-forge-draft`: write a draft of tools from a site map; `draft prompt`, `draft site` and `draft finish` are agent mode, where your own coding agent is the model (`skills/webmcp-forge/SKILL.md`) | **yes** (agent mode: no) |
| `replay` | `webmcp-forge-replay`: check each tool of a draft on the site (two calls or two page loads, written to `checks`); with `--repair N` the drafter repairs what failed and it checks again | only `replay --repair` |
| `review` | `webmcp-forge-publish review`: build the review page | no |
| `publish` | `webmcp-forge-publish publish`: check a draft, `--approve` writes the manifest | no |
| `export` | `webmcp-forge-publish export`: check a draft, `--approve` writes the folder for your site (runtime, `tools.json`, `tools.md`, `DEPLOY.md`) | no |
| `serve` | serve the manifests and the loader on `http://127.0.0.1:8300/` | no |
| `build-loader` | `webmcp-forge-publish build-loader`: build `loader/webmcp-forge-loader.js` from its source in `loader/src/` (comment-only lines removed, #719); run it after every change to the loader | no |
| `drift` | `webmcp-forge-drift`: check a manifest against its site | no |
| `try` | `webmcp-forge-try`: run the tools of a plan and show what they did | no |
| `run` | `webmcp-forge-run`: the run folder and its page (`new`, `collect`, `page`); `run ui` starts a whole run from a web page and shows each stage | only `run ui` (its draft stage, and explore if ticked) |
| `test` | the fast tests | no |

Everything after the name goes to the tool unchanged. `.\webmcp-forge scan --help` shows that
tool's own help with every option.

## 4. Common jobs

Paths are relative to `packages/` (the wrapper goes there first and prints
`running in packages\ (paths are relative to it)`). So a file in `my-site/` next to `packages/` is
`../my-site/...`, and output lands in `packages/out/`.

Run every tool of a draft and look at the report:

```
.\webmcp-forge try demostore --manifest out/runs/demostore/run8/try-manifest/demostore.json --plan ../my-site/try-plan.json --site https://www.demostore.example.com --permission ../my-site/permission.json --out out/runs/demostore/run9/try/first
```

Continue a draft that stopped (the plan's limit, no network, Ctrl+C): the same command with `--resume`.
The model is asked only for the parts that are missing. The site map, the model and the code must be the same
(see "Continue a stopped draft" in `packages/drafter/README.md`):

```
.\webmcp-forge draft out/demostore/site-map.json --model MODEL --resume
```

Start a whole run (scan, explore, draft, replay, review, try, run page) from a web page and watch
each stage with its log, then open the run page it links to (the draft uses a model; see
"The web UI" in `packages/run/README.md`):

```
.\webmcp-forge run ui
```

Then open `http://127.0.0.1:8400/`. Ctrl+C in that terminal stops the UI and the running stage.

Build the one page of a run folder again:

```
.\webmcp-forge run page out/runs/demostore/run8
```

## 5. What it does for you, and what it never does

Does:
- goes to `packages/`, turns on UTF-8 (and puts your console's code page back after);
- for `explore`, `draft`, `replay --repair` and `run ui`: loads `packages/.env` without
  printing it (only variables you have not set yourself; empty values are skipped) and prints
  "this uses a model and costs money";
- checks that the files after `--permission`, `--plan` and `--seed` exist, and names the missing one.

Never:
- adds a flag for you: `--approve`, `--allow-writes`, `--allow-mutations` and `--permission` are
  always yours to type;
- installs anything (except `setup`, when you call it).

## 6. Exit codes

| Code | Meaning |
|---|---|
| 0 | done |
| 2 | an unknown name, or a `--permission` / `--plan` / `--seed` file that does not exist (it is named) |
| 3 | `uv` is not installed |
| anything else | the tool's own exit code, unchanged (see that tool's README) |

## 7. When something goes wrong

- **"unknown name"**: run `.\webmcp-forge help` for the list.
- **A file "not found"** that is there: the path must be relative to `packages/`
  (`../my-site/...`, not `my-site/...`), or absolute.
- **An argument with a space or quotes** (for example a `--rule "Never send ..."`) can lose its
  quotes on the way through cmd and Windows PowerShell 5.1. Use Git Bash (`./webmcp-forge`), or run
  `uv run <tool> ...` yourself from `packages/`.
- **`/contact` turned into `C:/Program Files/Git/contact`**: you called `webmcp-forge.cmd` from Git Bash.
  Use `./webmcp-forge` there.

Tests of the wrapper: `.\webmcp-forge test` runs them with the rest; alone: `uv run pytest wrapper-tests -q`
from `packages/`.
