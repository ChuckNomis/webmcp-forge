# Phase 4: agent mode (the skill)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** a person drafts the tools of a site with their own agent (Claude Code, Codex) and needs no API key.

**Architecture:** three new subcommands of `webmcp-forge-draft` give the agent what the drafter's model gets: the
instructions (`prompt`), the read-only tools on the site map (`site`), and the code fixes plus the validator (`finish`).
A skill file tells the agent the order of the commands. The skill adds no AI code.

**Tech stack:** Python 3.14, argparse, pydantic, pytest. No new dependency.

**Spec:** the open-source design (in the old private repo, not here), sections "Agent mode" and "Phases".

## Global constraints

- Write every message, comment and doc in ASD-STE100. Update the README of each part in the same commit.
- A fast test never calls the network or a model.
- No new `[project.scripts]` entry (so the wrappers do not change).
- The public repo never holds real-site data, the old project name, or a secret.

## Approaches

| Approach | Good | Bad |
|---|---|---|
| **A. Subcommands of `webmcp-forge-draft` (picked)** | Same instructions, read tools and checks as key mode; no wrapper change | Agent mode uses the single flow only, not the units flow |
| B. A new command `webmcp-forge-agent` | Clear name | Two wrapper scripts and their tests change |
| C. An MCP server with the read tools | The agent calls the tools natively | A server to install and run; more code |

## Design

```text
webmcp-forge-draft prompt SITE_MAP [--permission F]
webmcp-forge-draft site   SITE_MAP TOOL [ID_OR_TEXT] [--page-id P] [--risk R] [--include-quiet] [--offset N]
webmcp-forge-draft finish ANSWER --site-map SITE_MAP [--permission F] [--model NAME] [--out DIR]
```

- `main()` sends `argv[0]` in `{"prompt", "site", "finish"}` to `agent_mode.main`. A site map file with one of those
  names must be given as `./prompt`.
- `prompt` prints a header (how each tool name maps to `site`, and that the answer goes to a file and `finish`), then
  `system_prompt(site_map)`, the start message of `build_messages`, and `DraftResult.model_json_schema()`.
- `site` runs the same `StructuredTool` that `make_tools` gives the model (same 8000-character cap, same `offset`).
  An unknown tool, a missing id, or an option the tool does not take: exit 2.
- `finish` reads ANSWER as a `DraftResult` (pydantic errors: exit 3, nothing written), then runs the key-mode tail:
  `fix_draft`, `_with_scan` (model NAME, default `agent`; token usage 0), `validate_scan_result`,
  `refresh_shop_notes`, `refresh_checklist_notes`, then the CLI steps (fallback selectors, position path notes, id
  sources, output schemas, rescan hash) and writes `scan-result.json` and `scan-result.original.json`. Errors left: they
  go in `validation_errors`, the command lists them, exit 3. No `settle_leftovers`: the agent fixes the errors itself.
- Shared code: `read_site_map(path, permission)` (read, schema check, site id check, permission fields,
  `fill_array_items`) and `save_draft(doc, site_map, site_map_hash, site_dir)` move into `cli.py` and key mode uses them too.
- Skill: `skills/webmcp-forge/SKILL.md`: scan, prompt, read, write `answer.json`, finish until exit 0, replay, review,
  **stop and ask the person**, then export only after a yes.

## Review focus

1. A site map or answer with non-ASCII text on a Windows console: `prompt`, `site` and `finish` print UTF-8.
2. An answer that is the full `scan-result.json` (with `scan`): exit 3 with a clear message, not a crash.
3. `finish` twice: the second run replaces both files.
4. `site` with `--offset` past the end: an empty list, exit 0.
5. A site map path named like a subcommand: document `./prompt`.

## Tasks

1. `read_site_map` and `save_draft` in `cli.py`; key mode uses them; the old tests pass.
2. `agent_mode.py` with `prompt`, `site`, `finish`; tests in `drafter/tests/test_agent_mode.py` (prompt shows the
   schema and the header; `site get_form` equals the tool's output; bad tool exit 2; `finish` of the example answer exit 0
   and a valid `scan-result.json`; a broken answer exit 3 with errors; an answer with `scan` exit 3; a validator error
   exit 3 and `validation_errors` written).
3. The skill file, a repo test that each command the skill names exists (`--help` of each subcommand), READMEs
   (`drafter/README.md`, `packages/README.md`, root `README.md`, `WEBMCP_FORGE.md`, `CLAUDE.md`).
4. Fast tests, a manual run of the skill on a local site, Codex review, push.
