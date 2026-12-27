# Phase 2: the owner hosts the runtime, and `export` writes the deploy folder

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person runs one command on a reviewed draft and gets a folder to put on their own site: the runtime, the
tools, a list of the tools for a person, and a deploy manual. No CDN, no signing, no owner sign-off file.

**Architecture:** The runtime reads the tools file named by a new `data-tools` attribute of its script tag (resolved
against the script's own address); with no attribute it keeps today's path, so `serve`, `try`, `drift`, `replay` and
the runtime tests do not change. A new `webmcp-forge-publish export` runs the same checks as `publish` and writes the
folder. The CDN commands, signing and the owner sign-off go away.

**Tech Stack:** Python 3.14 (`uv` workspace), the runtime in `loader/src/` (built by `build-loader`), Playwright tests.

**Spec:** the design of the open-source form (private repo, 2026-12-05), section "The output". The relevant part:
the output folder holds the runtime, `tools.json` (only approved tools), `tools.md` (each tool, what it does, its
pages, its risk, how to test it) and `DEPLOY.md` (developer steps, WordPress, Wix, Shopify, CSP headers, preview,
turn off). Turn off: remove the tag, or empty `tools`.

## Global Constraints

- The export folder: `out/<site_id>/export/` by default (`--out DIR` to change), with this layout:

```
export/
  webmcp-forge/            the folder the owner uploads to the site's root
    webmcp-forge.js        the small first file, with the full runtime's file name and sha384 hash filled in
    webmcp-forge-loader.js the full runtime (the built loader/webmcp-forge-loader.js, unchanged)
    tools.json             the manifest (the same text `publish` writes)
  tools.md
  DEPLOY.md
```

- The tag in `DEPLOY.md`: `<script src="/webmcp-forge/webmcp-forge.js" data-site-id="<site_id>" data-tools="tools.json" defer></script>`.
- `export` writes nothing without `--approve` (exit 4), and refuses a draft that `publish` refuses (exit 3); bad input exit 2.
- The guard (`packages/repo-tests`) stays green; every README the change touches is updated in the same commit.

## Review Focus

1. **A `data-tools` value that is not a URL** (`data-tools="http://["`; `::` is a valid relative path): the runtime warns and registers nothing; it never throws
   on the page. Pinned in Task 1.
2. **The small first file drops `data-tools`**: the full runtime then reads the old path and finds nothing. Pinned in Task 1.
3. **An export over an older export**: the folder is replaced as a whole, so no tool of the old `tools.json` survives.
   Pinned in Task 3.
4. **The hash in the small file does not fit the runtime next to it**: the browser refuses to run it. Pinned in Task 3.
5. **A tool name or description with Markdown or HTML in `tools.md`**: shown as text, not as a link or a tag. Pinned in Task 3.

---

### Task 1: The runtime reads `data-tools`; signing goes away

**Files:** `loader/src/00-start.js`, `loader/src/17-main.js`, `loader/webmcp-forge.js`, the built
`loader/webmcp-forge-loader.js`; tests in `packages/loader-tests/tests/` (the stub tests and a new
`test_data_tools.py`); remove the signing tests.

- [x] Write `test_data_tools.py` (browser): a page whose tag has `data-tools="custom/tools.json"` registers the tools of
  that file; `data-tools="http://["` registers nothing and logs a warning; the small first file passes `data-tools` on.
- [x] Run it: FAIL.
- [x] In `00-start.js` read `script.dataset.tools`; in `17-main.js` the manifest URL is `new URL(tools, script.src)` when
  it is set, else today's path. Remove `MANIFEST_KEYS`, `signatureProblem`, `reportUnsigned` and the `unsigned` mode.
  In `webmcp-forge.js` copy `data-tools` onto the new tag.
- [x] `uv run webmcp-forge-publish build-loader`, then the test: PASS; `uv run pytest loader-tests -m browser -q`: PASS.

### Task 2: Remove the CDN, signing and sign-off commands

**Files:** remove `publish/src/webmcp_forge_publish/{cdn,sign,switch,owner}.py` (keep `fill_stub` from `cdn.py`, moved to
the new `export.py`) and their tests (`test_cdn*`, `test_upload*`, `test_rollback`, `test_off`, `test_switch`,
`test_manifest_signing`, `test_owner`, `kms_fakes.py`, `s3_fakes.py`); in `cli.py` remove `upload`, `rollback`, `off`,
`signing-key`, `upload-loader`, `sign-off`, `owner-page` and every `--record`; the wrapper's short names for them.

- [x] Remove; `publish` no longer needs a sign-off, and its last lines point to `export`.
- [x] `uv run pytest -m "not browser" -q`: PASS (wrapper tests updated for the removed names).

### Task 3: `webmcp-forge-publish export`

**Files:** create `publish/src/webmcp_forge_publish/export.py`, `publish/tests/test_export.py`; modify `cli.py`.

**Interfaces:** `write_export(out: Path, manifest: dict, loader: Path, stub: Path) -> list[Path]`;
`tools_md(manifest: dict) -> str`; `deploy_md(manifest: dict) -> str`.

- [x] Tests: the layout above; `tools.json` equals `manifest_text(manifest)`; the small file's hash is the sha384 of the
  runtime next to it; a second export removes a file the first one wrote; `tools.md` lists every tool with its pages
  (`available_on`, or "every page"), its risk and whether it asks the person first, with Markdown in a name or
  description escaped; `DEPLOY.md` has the exact tag, the steps for a developer, WordPress, Wix and Shopify, the CSP
  lines, preview and turn off; no `--approve` exits 4 and writes nothing.
- [x] Run: FAIL. Implement. Run: PASS.

### Task 4: The docs

- [x] `publish/README.md` (export, removed commands), `loader-tests/README.md` (`data-tools`, no signing),
  `packages/README.md`, the root `README.md` (the export is built, not planned), `CLAUDE.md`, `WEBMCP_FORGE.md`.
- [x] `uv run pytest -m "not browser" -q` and the guard: PASS. Commit and push; CI green.
