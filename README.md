# WebMCP Forge

[![loader-tests](https://github.com/ChuckNomis/webmcp-forge/actions/workflows/loader-tests.yaml/badge.svg?branch=main)](https://github.com/ChuckNomis/webmcp-forge/actions/workflows/loader-tests.yaml?query=branch%3Amain)
[![secrets](https://github.com/ChuckNomis/webmcp-forge/actions/workflows/secrets.yaml/badge.svg?branch=main)](https://github.com/ChuckNomis/webmcp-forge/actions/workflows/secrets.yaml?query=branch%3Amain)

WebMCP Forge turns your website into a set of tools that an AI assistant in the visitor's browser can use, through the
browser's **WebMCP** API (`document.modelContext`). It is open source (Apache-2.0) and runs on your own machine.

A short story. A restaurant has a booking form. An AI assistant that only sees the page has to find the form, read it
and click through it, and often gets it wrong. With WebMCP Forge the page offers the assistant a tool,
`reserve_table(date, time, party_size, ...)`: one call, with the visitor's own session, and the visitor's browser asks
"Allow?" before anything is booked.

## How it works

```
your site ──▶ scanner / explorer ──▶ site-map.json ──▶ drafter (an AI) ──▶ draft tools ──▶ you review
               (no AI / an AI that                       then a strict        (scan-result.json)     │
                uses the site)                           plain-code check                             ▼
                                                                                   export ──▶ a folder for your site
                                                                                                      │
visitor's browser: the runtime script on your pages reads tools.json and registers the tools ◀───────┘
                   the AI assistant calls a tool ──▶ the runtime runs it on the page (fetch, a form, clicks)
```

Nothing is published by itself: every tool is a **draft** until you review it and approve it.

**What you get:** `webmcp-forge-publish export` writes one folder for your site: the runtime (`webmcp-forge.js` and
the full runtime it loads), `tools.json`, `tools.md` (each tool and its pages) and `DEPLOY.md` (the one tag to add,
and the steps for a developer, WordPress, Wix and Shopify). You host every file yourself; nothing is loaded from
another server.

**Model providers:** Claude Code (your own sign-in, no key), OpenAI, Anthropic, AWS Bedrock, or any OpenAI-compatible server (Ollama on your own
computer, OpenRouter): `--provider` and a key in the environment ([drafter](packages/drafter/README.md), "Model
providers").

**No API key?** Your own coding agent (Claude Code, Codex) can do the AI part with your own subscription: give it
the skill [`skills/webmcp-forge/SKILL.md`](skills/webmcp-forge/SKILL.md) (copy the folder `skills/webmcp-forge/` into
`~/.claude/skills/` for Claude Code, or into `~/.agents/skills/` for Codex) and ask it to make your site agent-ready. It scans, drafts, checks
and replays, then stops for your approval before the export ([drafter](packages/drafter/README.md), "Agent mode").
Or run each command yourself with `--provider claude-code --model sonnet`: the explorer, the drafter and the repair then
use your Claude Code sign-in ([drafter](packages/drafter/README.md), "Claude Code as the model").

**Planned:** Gemini.

## Try it

You need [uv](https://docs.astral.sh/uv/) (it installs Python 3.14 for you) and a site that runs on your machine; the
examples use `http://localhost:3000`. No API key? Run the two install lines, then use the skill (above) in place of
the `webmcp-forge-draft` line. With a key, put it in the environment (`OPENAI_API_KEY`) and write your model's id in
place of `MODEL`. On Linux, use `uv run playwright install --with-deps chromium`: it also installs the system
libraries of the browser, and it asks for the `sudo` password.

From `packages/`:

```bash
uv sync
uv run playwright install chromium
uv run pytest -m "not browser" -q          # the fast tests
uv run webmcp-forge-scan http://localhost:3000 --site-id my-site   # scan a site on your machine
uv run webmcp-forge-draft out/my-site/site-map.json --provider openai --model MODEL   # draft the tools (uses a model)
uv run webmcp-forge-publish review                                   # read the drafts: open out/review.html
uv run webmcp-forge-publish export out/my-site/scan-result.json --approve   # the folder: out/my-site/export/
```

Then put the tools on your site: copy `out/my-site/export/webmcp-forge/` into the folder that your site serves as is, and
add the one tag from `out/my-site/export/DEPLOY.md` to every page. To see them, open Chrome, turn on
`chrome://flags/#enable-webmcp-testing`, restart Chrome and open a page of your site. The developer console shows a line
such as `[webmcp-forge] native: 3 tools registered for my-site on /books/1`.

A site other than localhost needs a permission file, written by the site's owner (`--permission`; see
[the scanner README](packages/scanner/README.md)). The drafting step uses a model and costs money (a local model through Ollama costs
nothing but is weaker); see [drafter](packages/drafter/README.md).

On Windows, the wrapper `webmcp-forge` at the repo root (short name `wmf`) runs every tool from the right folder with
UTF-8 on and `.env` loaded for the model commands: `.\webmcp-forge scan http://localhost:3000 --site-id my-site`.
Its guide: [`WEBMCP_FORGE.md`](WEBMCP_FORGE.md).

## The parts

| Part | What it does | Read |
|---|---|---|
| Scanner (`webmcp-forge-scan`) | Crawls a site with Playwright, no AI: pages, forms, buttons and the requests they make | [scanner](packages/scanner/README.md) |
| Explorer (`webmcp-forge-explore`, `webmcp-forge-replay`) | Uses the site in a Chrome of its own, with an AI, to find flows a crawler misses; replays draft tools to check them | [explorer](packages/explorer/README.md) |
| Drafter (`webmcp-forge-draft`) | An AI reads the site map and drafts the tools; a plain-code validator checks every claim | [drafter](packages/drafter/README.md) |
| Schema | The JSON contracts between the parts (site map, draft, manifest) and their checks | [schema](packages/schema/README.md) |
| Publisher (`webmcp-forge-publish`) | The review page, the export folder for your site (with its deploy manual), and a local server for a try-out | [publisher](packages/publish/README.md) |
| Runtime (`loader/`) | The script on your pages: reads the manifest, registers the tools, runs them safely | [runtime tests and rules](packages/loader-tests/README.md) |
| Drift and try (`webmcp-forge-drift`, `webmcp-forge-try`) | Checks that a manifest still fits the site; runs the tools of a plan and shows what they did | [drift](packages/drift/README.md) |
| Run page (`webmcp-forge-run`) | One folder and one page for a whole run, and a local page that starts one | [runs](packages/run/README.md) |
| The whole workspace | The flow, the safety list and how the parts fit | [packages](packages/README.md) |

## License

Apache-2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

## Working on it

Every part has a README that says what it does and how; a change updates the README of each part it touches, in the
same commit. The rules for contributors (and for AI coding agents) are in [`CLAUDE.md`](CLAUDE.md). Never commit
anything under `out/`.
